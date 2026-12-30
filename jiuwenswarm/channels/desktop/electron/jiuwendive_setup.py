# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Single-tool environment setup over private pipes owned by the Electron host."""

from __future__ import annotations

import asyncio
import json
import os
import queue
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import BinaryIO

if __package__:
    from . import jiuwendive_environment as environment
else:
    # Isolated mode does not search the working directory. Import this sibling only.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    try:
        import jiuwendive_environment as environment
    finally:
        sys.path.pop(0)


_TOOLS = {"python", "node", "java", "go", "git", "rust"}
_Message = dict[str, object]


def _unique_fields(fields: list[tuple[str, object]]) -> _Message:
    result = dict(fields)
    if len(result) != len(fields):
        raise ValueError("Duplicate field")
    return result


class _Inbox:
    """Watch for EOF while an installer runs. One reply may arrive per prompt."""

    def __init__(self, source: BinaryIO) -> None:
        self.stopped = threading.Event()
        self.expecting = threading.Event()
        self.expecting.set()
        self.messages: queue.SimpleQueue[_Message | None] = queue.SimpleQueue()
        threading.Thread(target=self._watch, args=(source,), daemon=True).start()

    def _watch(self, source: BinaryIO) -> None:
        try:
            while not self.stopped.is_set():
                line = source.readline(257)
                if not line.endswith(b"\n") or len(line) > 256 or not self.expecting.is_set():
                    return
                self.expecting.clear()
                message = json.loads(line.decode("utf-8"), object_pairs_hook=_unique_fields)
                if not isinstance(message, dict):
                    return
                self.messages.put(message)
        except (ValueError, OSError, RecursionError):
            return
        finally:
            self.stopped.set()
            self.messages.put(None)

    async def receive(self, timeout: int) -> _Message | None:
        try:
            message = await asyncio.to_thread(self.messages.get, True, timeout)
            return None if self.stopped.is_set() else message
        except queue.Empty:
            self.stopped.set()
            return None


def _finish(result: environment.EnvironmentResult, emit: Callable[[_Message], None]) -> None:
    emit({"status": result.status, "detail": result.detail, "updates": result.updates})


async def _serve(inbox: _Inbox, emit: Callable[[_Message], None]) -> None:
    request = await inbox.receive(15)
    if not request or set(request) != {"tool", "zh"}:
        return
    tool, zh = request["tool"], request["zh"]
    if not isinstance(tool, str) or tool not in _TOOLS or not isinstance(zh, bool):
        return
    # Approved process variables arrive via the isolated child's environment,
    # never as message fields. Keep the original, non-serializable plan here.
    installed = False
    while not inbox.stopped.is_set():
        plan = await asyncio.to_thread(environment.plan_environment, tool, zh=zh)
        if inbox.stopped.is_set():
            return
        if installed and plan.action not in {"path", "ready"}:
            detail = (
                "安装后无法再次验证工具，未重试安装。"
                if zh else "Could not recheck the tool after installation. Installation was not retried."
            )
            _finish(environment.EnvironmentResult("uncertain", detail), emit)
            return
        if plan.action in {"ready", "unavailable"}:
            _finish(environment.EnvironmentResult(plan.action, plan.summary), emit)
            return
        if plan.action not in {"install", "path"}:
            return
        inbox.expecting.set()
        emit({"plan": plan.payload()})
        reply = await inbox.receive(185)
        if not reply or set(reply) != {"approved"} or inbox.stopped.is_set():
            return
        token = reply["approved"]
        approved = token if isinstance(token, str) and token == plan.id else None
        result = await environment.execute_environment(
            plan, approved_id=approved, stopped=inbox.stopped.is_set,
        )
        if inbox.stopped.is_set():
            return
        if result.status == "needs_path" and plan.action == "install" and approved and not installed:
            installed = True
            continue
        if installed and result.status == "denied":
            result = environment.EnvironmentResult(
                "denied",
                "已检测到新安装的工具，未调整环境变量。"
                if zh else "The installed tool was found. Environment variables were left unchanged.",
            )
        if result.updates and (not approved or plan.action != "path" or result.status != "ready"):
            return
        _finish(result, emit)
        return


def _emit(message: _Message) -> None:
    data = json.dumps(message, ensure_ascii=True, separators=(",", ":")).encode("ascii")
    sys.stdout.buffer.write(data + b"\n")
    sys.stdout.buffer.flush()


if __name__ == "__main__":
    # Use an unbuffered duplicate so a daemon waiting for EOF cannot hold a
    # buffered stdin lock while CPython is shutting down.
    stream = os.fdopen(os.dup(sys.stdin.fileno()), "rb", buffering=0)
    asyncio.run(_serve(_Inbox(stream), _emit))
