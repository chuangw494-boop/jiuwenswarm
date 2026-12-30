# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Local file studio. The native parent owns file selection, save dialogs and cancellation."""

from __future__ import annotations

import argparse
import base64
import json
import os
import queue
import re
import sys
import threading
import time
from pathlib import Path
from typing import Any, BinaryIO, Callable

if __package__:
    from .jiuwendive_analysis import Analyst, LocalReader, export_text
    from .jiuwendive_bundles import export_bundle
    from .jiuwendive_file_voice import studio_query
    from .jiuwendive_library import Cancelled, Library, StudioError, database_access
    from .jiuwendive_office import export_office
    from .jiuwendive_recipes import Projects, clean_text, design, parse_template, serialize
    from .jiuwendive_vectors import LocalVectors, Progress
else:
    # In isolated script mode Python omits the bundle directory. Keep that one
    # trusted path for late imports (including optional XLS and recording readers).
    # Never add cwd, the selected files' directories or their parent projects.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from jiuwendive_analysis import Analyst, LocalReader, export_text
    from jiuwendive_bundles import export_bundle
    from jiuwendive_file_voice import studio_query
    from jiuwendive_library import Cancelled, Library, StudioError, database_access
    from jiuwendive_office import export_office
    from jiuwendive_recipes import Projects, clean_text, design, parse_template, serialize
    from jiuwendive_vectors import LocalVectors, Progress


def profile_root() -> Path:
    """Keep desktop indexes local even if the main enterprise agent uses a shared data volume."""
    user = Path.home()
    if sys.platform == "darwin":
        base = user / "Library" / "Application Support"
    elif os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or user / "AppData" / "Local")
    else:
        base = user / ".local" / "share"
    local = base / "JiuwenDive" / "Local"
    if not local.is_absolute() or str(local).startswith(("//", "\\\\")):
        raise StudioError("需要本地用户数据目录")
    for item in (*reversed(local.parents), local):
        if item.is_symlink() or getattr(item, "is_junction", lambda: False)():
            raise StudioError("用户目录重定向，无法安全创建本地知识库")
    # This function runs only inside the isolated stdio process. Do not alter the host or system environment.
    os.environ["JIUWENSWARM_DATA_DIR"] = str(local)
    try:
        from jiuwenswarm.common.paths import get_profile_data_dir
    except ImportError:
        # A standalone file runtime may not include the complete JiuwenSwarm Python distribution.
        profile = local / "profile"
    else:
        profile = get_profile_data_dir()
        if profile != local / "profile":
            raise StudioError("本地资料目录与账号不符，未打开其他目录")
    if profile.is_symlink() or getattr(profile, "is_junction", lambda: False)():
        raise StudioError("资料目录不可用")
    return profile / "file-tools"


def _expect(data: dict[str, Any], key: str, maximum: int = 64) -> str:
    value = data.get(key)
    if not isinstance(value, str) or len(value) > maximum:
        raise StudioError("请求字段无效")
    return value


def _ids(data: dict[str, Any]) -> list[str]:
    ids = data.get("ids")
    if not isinstance(ids, list) or len(ids) > 4000 or any(
        not isinstance(i, str) or not re.fullmatch(r"[0-9a-f]{32}", i) for i in ids
    ):
        raise StudioError("请重新选择资料")
    return ids


class Studio:
    """Manage one serialized native file session. No shell or model tools are exposed."""

    def __init__(
        self, root: Path, progress: Progress, *, selected: str = "", vectors: LocalVectors | None = None,
    ) -> None:
        self.progress = progress
        self.interrupt = threading.Event()
        self.projects = Projects(root)
        self.vectors = vectors or LocalVectors()
        self.reader = LocalReader(self.check)
        self.library: Library | None = None
        self.active_id = ""
        self.select(self.projects.active(selected))

    def select(self, agent_id: str) -> None:
        if agent_id == self.active_id:
            return
        if agent_id not in self.projects.index:
            self.projects.load()
        if agent_id not in self.projects.index:
            raise StudioError("工具不存在，请重新打开工作台")
        self.projects.verify(agent_id)
        target = Library(self.projects.root / agent_id, self.vectors, self.progress, self.check)
        try:
            self.projects.choose(agent_id)
        except Exception:
            target.close()
            raise
        if self.library:
            self.library.close()
        self.library = target
        self.active_id = agent_id

    @property
    def db(self) -> Library:
        if not self.library:
            raise StudioError("资料库已关闭")
        return self.library

    def check(self) -> None:
        if self.interrupt.is_set():
            raise Cancelled("任务已取消，原件未改动")

    def cancel(self) -> None:
        self.interrupt.set()
        self.reader.cancel()

    def close(self) -> None:
        if self.library:
            self.library.close()
            self.library = None

    def state(self) -> dict[str, Any]:
        self.projects.load()
        self.projects.verify(self.active_id)
        meta = self.projects.index
        with self.db.transaction():
            files = self.db.files()
            messages = self.db.messages()
        return {
            "agent": {**meta[self.active_id], "id": self.active_id},
            "agents": [{"id": k, "name": r["name"]} for k, r in meta.items()],
            "files": files, "messages": messages,
            "stats": {
                "files": len(files), "segments": sum(r["segments"] for r in files),
                "vectors": sum(r["vectors"] for r in files),
            },
            "model": {
                "vector": self.vectors.enabled, "available": self.vectors.installed,
                "canDownload": getattr(self.vectors, "can_download", False) is True,
                "local": bool(self.reader.address),
                "description": self.vectors.reason or "BGE-small-zh-v1.5 · 512 维 · 本地向量与关键词检索",
            },
            "warnings": self.db.warnings.copy(),
        }

    def dispatch(self, method: str, args: dict[str, Any]) -> Any:
        with database_access():
            return self._dispatch(method, args)

    def _dispatch(self, method: str, args: dict[str, Any]) -> Any:
        if not isinstance(args, dict):
            raise StudioError("请求格式无效")
        self.check()
        self.projects.verify(self.active_id)
        self.db.verify()
        if method == "state":
            return self.state()
        if method == "create":
            goal = clean_text(_expect(args, "wish", 600), 600)
            self.progress("设计文件智能体", 0, 0, "")
            recipe, hints = design(goal, self.reader)
            self.check()
            self.select(self.projects.create(recipe))
            self.db.warnings = hints
        elif method == "select":
            self.select(_expect(args, "agentId"))
        elif method == "rename":
            self.projects.rename(self.active_id, _expect(args, "name", 40))
        elif method == "exportTemplate":
            self.projects.load()
            self.projects.verify(self.active_id)
            return serialize(self.projects.index[self.active_id])
        elif method == "importTemplate":
            recipe = parse_template(_expect(args, "content", 16384))
            self.select(self.projects.create(recipe))
        elif method == "example":
            self.db.ingest(self.projects.examples(self.active_id), ocr=False)
        elif method in {"import", "refresh"}:
            ocr = args.get("ocr", False)
            if type(ocr) is not bool:
                raise StudioError("OCR 参数无效")
            paths = args.get("paths", [])
            if not isinstance(paths, list) or len(paths) > 4000 or any(
                not isinstance(p, str) or not 0 < len(p) <= 8192 or "\0" in p for p in paths
            ):
                raise StudioError("文件选择超出上限，请分批导入")
            if method == "import" and not paths:
                raise StudioError("未收到可导入的本机文件")
            self.db.ingest([Path(p) for p in paths], ocr=ocr, refresh=method == "refresh")
        elif method == "remove":
            self.db.remove(_expect(args, "fileId"))
        elif method == "indexArchive":
            self.db.index_archive(_expect(args, "fileId"))
        elif method == "indexRecording":
            self.db.index_recording(_expect(args, "fileId"), _expect(args, "version"))
        elif method in {"reindex", "downloadModel"}:
            if method == "downloadModel":
                self.vectors.download(self.progress, self.check)
            if not self.vectors.enabled:
                raise StudioError(self.vectors.reason)
            self.db.warnings = []
            with self.db.transaction(write=True):
                self.db.embed(rebuild=method == "reindex")
        elif method == "preview":
            segment = args.get("segmentId", 0)
            if type(segment) is not int or not 0 <= segment < 2 ** 63:
                raise StudioError("段落位置无效")
            with self.db.transaction():
                return self.db.preview(_expect(args, "fileId"), segment)
        elif method == "reveal":
            return str(self.db.source(_expect(args, "fileId")))
        elif method == "revealAgent":
            path = self.projects.root / self.active_id
            if not path.is_dir() or path.is_symlink():
                raise StudioError("工具目录不可用")
            return str(path)
        elif method == "exportBundle":
            return export_bundle(
                self.db, _ids(args), Path(_expect(args, "target", 8192)), originals=args.get("originals", False),
            )
        elif method in {"ask", "analyze", "voiceAsk"}:
            agent = Analyst(self.db, self.reader, self.projects.index[self.active_id]["goal"])
            if method == "voiceAsk":
                query = studio_query(_expect(args, "text", 600))
                if not query:
                    raise StudioError("请先说“在知识库里查一下”，然后说出问题")
                agent.ask(query)
                return self.state()
            if method == "ask":
                return agent.ask(clean_text(_expect(args, "query", 1600), 1600))
            return agent.analyze(_expect(args, "operation"), _ids(args))
        elif method == "exportResult":
            kind = _expect(args, "format", 8)
            answer = self.db.result(_expect(args, "resultId"))
            if kind in {"docx", "xlsx"}:
                try:
                    data = export_office(answer, kind)
                except ValueError as exc:
                    raise StudioError("无法生成办公文档，请缩小选择范围或改用纯文本。") from exc
                if not data or len(data) > 4 * 1024 * 1024:
                    raise StudioError("办公文档超过本机导出上限，请缩小选择范围。")
                self.check()
                return {"format": kind, "base64": base64.b64encode(data).decode("ascii")}
            return export_text(answer, kind)
        else:
            raise StudioError("工作台不支持此命令")
        return self.state()


def _serve(source: BinaryIO, emit: Callable[[dict[str, Any]], None], root: Path, selected: str = "") -> None:
    """Accept a single live operation. Cancellations must match it and never target the next request."""
    inbox: queue.Queue[dict[str, Any] | None] = queue.Queue(maxsize=2)
    closing = threading.Event()
    lock = threading.Lock()
    current = 0
    last_update = 0.0
    stage = ""

    def progress(label: str, done: int, total: int, detail: str) -> None:
        nonlocal stage, last_update
        now = time.monotonic()
        if label != stage or now - last_update >= 0.085 or done == total:
            emit({"id": current, "progress": {"stage": label, "done": done, "total": total, "detail": detail[:250]}})
            last_update = now
            stage = label

    # A busy database at first open must produce a normal, retryable response,
    # not a dead engine that the parent mistakes for a missing Python runtime.
    service: Studio | None = None
    interrupted = threading.Event()

    def read() -> None:
        nonlocal current
        try:
            while True:
                line = source.readline(2097152)
                if not line.endswith(b"\n"):
                    break
                data = json.loads(line.decode("utf-8"))
                if not isinstance(data, dict) or type(data.get("id")) is not int or data["id"] <= 0:
                    break
                with lock:
                    if set(data) == {"cancel", "id"} and data["cancel"] is True:
                        if data["id"] == current:
                            interrupted.set()
                            if service:
                                service.cancel()
                        continue
                    if (current or set(data) != {"method", "args", "id"} or not isinstance(data["method"], str)
                            or len(data["method"]) > 32 or type(data["args"]) is not dict):
                        break
                    interrupted.clear()
                    if service:
                        service.interrupt.clear()
                    current = data["id"]
                    inbox.put_nowait(data)
        except (OSError, RecursionError, ValueError, queue.Full):
            pass
        finally:
            closing.set()
            if service:
                service.cancel()
            inbox.put_nowait(None)

    thread = threading.Thread(target=read, daemon=True)
    thread.start()
    try:
        while not closing.is_set():
            request = inbox.get()
            if request is None:
                break
            try:
                if service is None:
                    service = Studio(root, progress, selected=selected)
                    if interrupted.is_set() or closing.is_set():
                        service.cancel()
                output = {"id": current, "result": service.dispatch(request["method"], request["args"])}
            except StudioError as error:
                output = {"id": current, "error": str(error)[:260]}
            except (ValueError, OSError, RuntimeError, ImportError, OverflowError):
                output = {"id": current, "error": "本机文件或运行组件不可用，请检查后重试"}
            except Exception:
                output = {"id": current, "error": "处理失败，原件未修改。请重试或缩小范围。"}
            with lock:
                current = 0
                if not closing.is_set():
                    emit(output)
    finally:
        if service:
            service.close()


def _interactive(selected: str) -> None:
    service = Studio(profile_root(), lambda *_: None, selected=selected)
    try:
        name = service.state()["agent"]["name"]
        print(f"{name} · 输入本机文件或目录的绝对路径以导入，也可直接提问。输入 /exit 退出。")
        while True:
            line = input("> ").strip()
            if not line or line in {"/exit", "/quit"}:
                break
            try:
                if Path(line).is_absolute():
                    result = service.dispatch("import", {"paths": [line]})
                    print(f"已索引 {result['stats']['files']} 份资料。")
                else:
                    print(service.dispatch("ask", {"query": line})["text"])
            except StudioError as error:
                print(error)
    finally:
        service.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="jiuwendive local files")
    parser.add_argument("--agent", default="")
    parser.add_argument("--interactive", action="store_true")
    args = parser.parse_args()
    os.umask(0o077)
    if args.interactive:
        _interactive(args.agent)
        return

    def emit(payload: dict[str, Any]) -> None:
        line = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        sys.stdout.buffer.write(line.encode("utf-8") + b"\n")
        sys.stdout.buffer.flush()

    _serve(sys.stdin.buffer, emit, profile_root(), args.agent)


if __name__ == "__main__":
    main()
