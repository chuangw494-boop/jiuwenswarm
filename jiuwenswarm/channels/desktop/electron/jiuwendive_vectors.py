# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Optional local BGE inference. Opening a library never downloads a model."""

from __future__ import annotations

import hashlib
import importlib.util
import os
import stat
import sys
import tempfile
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path
from typing import Any

REVISION = "75c43b069aac4d136ba6bc1122f995fedcfd2781"
MODEL_ID = "bge-small-zh-v1.5@" + REVISION + ":cls-v1"
MODEL_PAGE = "https://huggingface.co/Xenova/bge-small-zh-v1.5"
_FILES = (
    ("tokenizer.json", 439125, "48cea5d44424912a6fd1ea647bf4fe50b55ab8b1e5879c3275f80e339e8fae26"),
    ("onnx/model.onnx", 94851877, "69a0b846f4f116b5e6aabf9546ea6754d02264f3211a13a1bd69b31b8040749a"),
)
DIMENSIONS = 512
_VARIABLE = "JIUWENDIVE_EMBEDDING_DIR"
_CUSTOM = (
    "当前使用关键词检索。请将 JIUWENDIVE_EMBEDDING_DIR 设为本机绝对目录，"
    "目录下应直接包含校验通过的 tokenizer.json 和 model.onnx。也可取消该设置后重启工作台。"
)
_UNAVAILABLE = "当前使用关键词检索。请检查默认模型目录的访问权限、链接或已有文件的完整性。"
_NO_RUNTIME = "当前使用关键词检索。此 Python 环境缺少向量运行库，可切换至受支持的完整环境后重启工作台。"
Progress = Callable[[str, int, int, str], None]
Check = Callable[[], None]


def _default_dir() -> Path:
    return Path.home() / ".jiuwendive" / "models" / "bge-small-zh-v1.5"


def _location() -> Path:
    configured = os.environ.get(_VARIABLE)
    path = Path(configured) if configured is not None else _default_dir()
    if (not path.is_absolute() or ".." in path.parts or not str(path).isprintable()
            or (configured or str(path)).startswith(("//", "\\\\"))):
        raise ValueError("向量模型目录必须为本机绝对路径")
    return path


def _directory(path: Path) -> Path:
    """Reject redirected or remote roots and return the nearest existing parent without creating it."""
    if (not path.is_absolute() or ".." in path.parts or not str(path).isprintable()
            or str(path).startswith(("//", "\\\\"))):
        raise ValueError(_UNAVAILABLE)
    if os.name == "nt":
        import ctypes

        drive = ctypes.WinDLL("kernel32").GetDriveTypeW
        drive.argtypes = (ctypes.c_wchar_p,)
        drive.restype = ctypes.c_uint
        if drive(path.anchor) not in {2, 3, 6}:
            raise ValueError(_UNAVAILABLE)
    base = Path(path.anchor)
    for part in (*reversed(path.parents), path):
        try:
            info = part.lstat()
        except FileNotFoundError:
            break
        if not stat.S_ISDIR(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError(_UNAVAILABLE)
        base = part
    if sys.platform == "darwin":
        import ctypes
        import struct

        # Darwin statvfs omits MNT_LOCAL. Read f_flags from the public statfs64 layout.
        query = ctypes.CDLL("/usr/lib/libSystem.B.dylib").statfs64
        query.argtypes = (ctypes.c_char_p, ctypes.c_void_p)
        query.restype = ctypes.c_int
        fields = ctypes.create_string_buffer(4096)
        if query(os.fsencode(base), fields) != 0 or not struct.unpack_from("=II5Q2i3I", fields)[-1] & 0x1000:
            raise ValueError(_UNAVAILABLE)
    return base


def _regular(path: Path, size: int) -> os.stat_result:
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_size != size
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise ValueError("向量模型文件已变化")
    return info


def _valid(path: Path, size: int, expected: str) -> bool:
    try:
        info = _regular(path, size)
        with path.open("rb") as stream:
            if not os.path.samestat(info, os.fstat(stream.fileno())):
                return False
            return hashlib.file_digest(stream, "sha256").hexdigest() == expected
    except (OSError, ValueError):
        return False


def _verified_bytes(root: Path, spec: tuple[str, int, str]) -> bytes:
    """Check and load the same bytes even if another process replaces a file."""
    name, size, digest = spec
    path = root / Path(name).name
    _directory(root)
    info = _regular(path, size)
    with path.open("rb") as stream:
        if not os.path.samestat(info, os.fstat(stream.fileno())):
            raise ValueError("向量模型文件已变化")
        data = stream.read(size + 1)
    if len(data) != size or hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("向量模型校验失败")
    return data


class _ModelRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(
        self, req: urllib.request.Request, fp: Any, code: int, msg: str, headers: Any, newurl: str,
    ) -> urllib.request.Request | None:
        parsed = urllib.parse.urlsplit(newurl)
        host = (parsed.hostname or "").lower()
        if (parsed.scheme != "https" or parsed.username or parsed.password or parsed.port not in (None, 443)
                or not (host == "huggingface.co" or host.endswith((".huggingface.co", ".hf.co")))):
            raise ValueError("模型下载重定向目标不受支持")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _retrieve(path: Path, progress: Progress, check: Check) -> None:
    if _VARIABLE in os.environ or path != _default_dir():
        raise ValueError("仅允许向当前用户的本地模型目录下载，请检查模型目录设置")
    check()
    _directory(path)
    path.mkdir(parents=True, mode=0o700, exist_ok=True)
    _directory(path)
    opener = urllib.request.build_opener(_ModelRedirect())
    total = sum(item[1] for item in _FILES)
    done = 0
    for name, size, expected in _FILES:
        target = path / Path(name).name
        if _valid(target, size, expected):
            done += size
            continue
        if target.exists() or target.is_symlink():
            raise ValueError(f"{target.name} 校验失败，请先备份或移走原文件")
        url = f"{MODEL_PAGE}/resolve/{REVISION}/{name}"
        check()
        with tempfile.TemporaryDirectory(dir=path) as folder:
            temp = Path(folder) / target.name
            with opener.open(url, timeout=25) as response, temp.open("xb") as output:
                remaining = size
                while True:
                    check()
                    block = response.read(min(524288, remaining + 1))
                    if not block:
                        break
                    remaining -= len(block)
                    if remaining < 0:
                        raise ValueError("模型大小异常，未保存")
                    output.write(block)
                    progress("下载本地向量模型", done + size - remaining, total, target.name)
            if not _valid(temp, size, expected):
                raise ValueError("向量模型完整性校验失败，未保存")
            check()
            _directory(path)
            os.link(temp, target)
        done += size


class LocalVectors:
    """Use one bounded CPU session per process and normalized portable float32 vectors."""

    def __init__(self, directory: Path | None = None) -> None:
        self._custom = directory is not None or _VARIABLE in os.environ
        try:
            self.directory = directory if directory is not None else _location()
        except (OSError, RuntimeError, ValueError):
            # Invalid configuration must never fall back to a writable model directory.
            self.directory = None
        self.session = None
        self.tokenizer = None
        self.reason = ""
        self.installed = False
        self.can_download = False
        self.refresh()

    def refresh(self) -> None:
        """Inspect local files and optional dependencies without creating a directory or opening a network connection."""
        self.can_download = False
        self.installed = False
        self.reason = _CUSTOM if self._custom else _UNAVAILABLE
        try:
            if self.directory is None:
                return
            base = _directory(self.directory)
            missing = False
            for name, size, digest in _FILES:
                target = self.directory / Path(name).name
                try:
                    target.lstat()
                except FileNotFoundError:
                    missing = True
                    continue
                if not _valid(target, size, digest):
                    return
            self.installed = not missing
            if missing and self._custom:
                return
            self.reason = _NO_RUNTIME
            if not all(importlib.util.find_spec(dep) for dep in ("tokenizers", "onnxruntime", "numpy")):
                return
            if self.installed:
                self.reason = ""
                return
            self.reason = _UNAVAILABLE
            if (_VARIABLE in os.environ or self.directory != _default_dir()
                    or not os.access(base, os.W_OK | os.X_OK)):
                return
            self.can_download = True
            self.reason = "缺少已验证的 BGE 模型，当前可用关键词检索"
        except (AttributeError, ImportError, OSError, RuntimeError, ValueError):
            # Optional model failures must not prevent opening the keyword index.
            return

    def download(self, progress: Progress, check: Check) -> None:
        """Recheck the destination and runtime after the native confirmation."""
        self.refresh()
        if self._custom or _VARIABLE in os.environ:
            raise ValueError(self.reason or "自定义模型目录只读")
        if self.enabled:
            return
        if not self.can_download or self.directory is None:
            raise ValueError(self.reason)
        _retrieve(self.directory, progress, check)
        self.refresh()

    @property
    def enabled(self) -> bool:
        return self.installed and not self.reason

    def _start(self) -> None:
        if not self.enabled or self.directory is None:
            raise ValueError(self.reason)
        if self.session is not None:
            return
        import onnxruntime as ort
        from tokenizers import Tokenizer

        tokenizer = Tokenizer.from_buffer(_verified_bytes(self.directory, _FILES[0]))
        tokenizer.enable_truncation(max_length=512)
        tokenizer.enable_padding(pad_id=0, pad_token="[PAD]")
        options = ort.SessionOptions()
        options.intra_op_num_threads = max(1, min(4, (os.cpu_count() or 2) // 2))
        options.inter_op_num_threads = 1
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        self.session = ort.InferenceSession(
            _verified_bytes(self.directory, _FILES[1]), options, providers=["CPUExecutionProvider"],
        )
        self.tokenizer = tokenizer

    def encode(self, texts: Sequence[str]) -> list[bytes]:
        """Encode one short batch. A runtime failure must never invalidate keyword search."""
        if not 1 <= len(texts) <= 12:
            raise ValueError("向量批次大小超出限制")
        try:
            self._start()
            import numpy as np

            encodings = self.tokenizer.encode_batch(list(texts))
            inputs = {
                "input_ids": np.asarray([e.ids for e in encodings], dtype=np.int64),
                "token_type_ids": np.asarray([e.type_ids for e in encodings], dtype=np.int64),
                "attention_mask": np.asarray([e.attention_mask for e in encodings], dtype=np.int64),
            }
            states = self.session.run(["last_hidden_state"], inputs)[0][:, 0, :]
            lengths = np.linalg.norm(states, axis=1, keepdims=True)
            if states.shape != (len(texts), DIMENSIONS) or not np.all(np.isfinite(lengths) & (lengths > 0)):
                raise ValueError("向量模型输出无效")
            return [row.tobytes() for row in (states / lengths).astype("<f4")]
        except Exception as exc:
            self.reason = "本机向量计算中断，已保留原索引和关键词检索"
            raise ValueError(self.reason) from exc

    def similarities(self, question: str, rows: Iterator[tuple[int, bytes]], check: Check) -> dict[int, float]:
        """Compare in small blocks so large libraries do not need a second in-memory vector index."""
        from itertools import islice

        import numpy as np

        prefix = "为这个句子生成表示以用于检索相关文章："
        target = np.frombuffer(self.encode([prefix + question])[0], dtype="<f4")
        scores = {}
        while True:
            check()
            block = [(key, data) for key, data in islice(rows, 512)]
            if not block:
                break
            valid = [(key, data) for key, data in block if isinstance(data, bytes) and len(data) == DIMENSIONS * 4]
            if valid:
                vectors = np.frombuffer(b"".join(row[1] for row in valid), dtype="<f4").reshape((-1, DIMENSIONS))
                values = np.einsum("ij,j->i", vectors, target)
                scores.update({item[0]: float(value) for item, value in zip(valid, values) if np.isfinite(value)})
        return scores
