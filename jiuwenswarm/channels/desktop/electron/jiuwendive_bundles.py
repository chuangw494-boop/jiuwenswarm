# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Create a private, non-overwriting archive of one file tool's verified selection."""

from __future__ import annotations

import contextlib
import ctypes
import hashlib
import json
import os
import re
import secrets
import sqlite3
import stat
import time
import unicodedata
import zipfile
import zlib
from collections.abc import Iterator
from pathlib import Path
from typing import BinaryIO

if __package__:
    from . import jiuwendive_documents as documents
    from .jiuwendive_library import MAX_DOCUMENTS, MAX_FILE, Cancelled, Library, StudioError, _check_source, _identity
else:
    import jiuwendive_documents as documents
    from jiuwendive_library import MAX_DOCUMENTS, MAX_FILE, Cancelled, Library, StudioError, _check_source, _identity


_MAX_BUNDLE = 512 * 1024 * 1024
_MAX_TEXT = 4 * 1024 * 1024
_BLOCK = 1024 * 1024
_REFRESH = "原件已变化、缺失或无法核实，未生成压缩包。请刷新资料库后重试。"
_TOO_BIG = "所选文件或索引文本超出打包上限，请减少选择后分批导出。"
_DESTINATION = "请选择工具目录之外的本机文件夹，并使用新的 .zip 文件名。"
_CONFLICT = "同名文件已存在，未覆盖。请另选文件名。"
_UNSAFE_NAME = re.compile(r'[\\/:*?"<>|\x00-\x1f\x7f-\x9f\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]')
_DEVICE = re.compile(r"(?:con|prn|aux|nul|com[1-9]|lpt[1-9]|conin\$|conout\$)(?:[ .]|$)", re.I)
_CATEGORY = {
    "audio": "录音",
    "text": "文本资料", "code": "源代码", "html": "网页", "xml": "结构化文档", "csv": "表格",
    "word": "文档", "slides": "演示文稿", "spreadsheet": "表格", "odt": "文档", "ods": "表格", "odp": "演示文稿",
    "epub": "电子书", "pdf": "PDF", "mail": "邮件", "archive": "压缩包", "image": "图片", "xls": "表格",
}
# Never reproduce arbitrary executables, scripts, nested archives or macro-enabled
# formats. These documents still get a labelled, inert text entry in the bundle.
_TEXT = {".txt", ".text", ".md", ".markdown", ".rst", ".log", ".srt", ".vtt", ".json", ".jsonl", ".csv", ".tsv"}
_OFFICE = {".docx": "word/document.xml", ".pptx": "ppt/presentation.xml", ".xlsx": "xl/workbook.xml"}
_IMAGE = {
    ".png": (b"\x89PNG\r\n\x1a\n",), ".jpg": (b"\xff\xd8\xff",), ".jpeg": (b"\xff\xd8\xff",),
    ".gif": (b"GIF87a", b"GIF89a"), ".bmp": (b"BM",), ".tif": (b"II*\x00", b"MM\x00*"),
    ".tiff": (b"II*\x00", b"MM\x00*"),
}
_ALLOWED = _TEXT | _OFFICE.keys() | _IMAGE.keys() | {".pdf", ".webp"}
_OFFICE_FILES = (".xml", ".rels", ".vml", ".webp", *_IMAGE)
_ACTIVE_PDF = re.compile(rb"/(?:OpenAction|JavaScript|JS|Launch|EmbeddedFile|RichMedia|SubmitForm|AA)\b", re.I)
_CSV_FORMULA = re.compile(rb'(?:^|[\r\n,;\t])[ "]*[=+@-]')


def _caption(name: str) -> str:
    # A plain text manifest can retain localized punctuation from the source.
    return "".join(char if char.isprintable() else "_" for char in _UNSAFE_NAME.sub("_", name))


def _label(name: str) -> str:
    # Keep every entry a single component under the fixed category, including
    # on case-insensitive or normalization-insensitive extraction targets.
    value = _caption(unicodedata.normalize("NFKC", name))
    value = re.sub(r"\.{2,}", "_", value).strip(" .-")
    return value.encode("utf-8")[:132].decode("utf-8", "ignore").rstrip(" .") or "资料"


def _local(path: Path) -> bool:
    if not path.is_absolute() or ".." in path.parts or str(path).startswith(("//", "\\\\")):
        return False
    if os.name == "nt":
        kernel = ctypes.WinDLL("kernel32")
        kernel.GetDriveTypeW.argtypes = [ctypes.c_wchar_p]
        kernel.GetDriveTypeW.restype = ctypes.c_uint
        return kernel.GetDriveTypeW(path.anchor) in {2, 3, 6}
    return True


def _destination(library: Library, target: Path) -> os.stat_result:
    name = unicodedata.normalize("NFKC", target.name)
    if (
        not _local(target) or target.suffix.casefold() != ".zip" or not name.isprintable()
        or _UNSAFE_NAME.search(name) or _DEVICE.match(name) or name.startswith((".", " ", "-"))
        or name.endswith((" ", ".")) or documents.private_path(target)
    ):
        raise StudioError(_DESTINATION)
    try:
        parent = _check_source(target.parent)
        tools = _check_source(library.folder.parent)
        if not stat.S_ISDIR(parent.st_mode) or any(os.path.samestat(ancestor.stat(), tools) for ancestor in target.parents):
            raise StudioError(_DESTINATION)
        try:
            target.lstat()
        except FileNotFoundError:
            return parent
    except (OSError, ValueError, StudioError):
        raise StudioError(_DESTINATION) from None
    raise StudioError(_CONFLICT)


@contextlib.contextmanager
def _output(library: Library, target: Path, rows: list[sqlite3.Row]) -> Iterator[BinaryIO]:
    """Stage privately in the chosen directory and publish only after verification."""
    parent = _destination(library, target)
    temporary = target.with_name(".jiuwendive-" + secrets.token_hex(16) + ".part")
    directory = None
    created = None
    flags = os.O_RDWR | os.O_EXCL | os.O_CREAT | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    if os.name != "nt":
        directory = os.open(target.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    staging = temporary if directory is None else temporary.name
    try:
        if directory is not None and not os.path.samestat(parent, os.fstat(directory)):
            raise StudioError(_DESTINATION)
        with os.fdopen(os.open(staging, flags, 0o600, dir_fd=directory), "w+b") as stream:
            created = os.fstat(stream.fileno())
            yield stream
            if stream.tell() > _MAX_BUNDLE:
                raise StudioError(_TOO_BIG)
            stream.flush()
            os.fsync(stream.fileno())
        sealed = _identity(os.stat(staging, dir_fd=directory, follow_symlinks=False))
        library.check()
        # Even the first source must still belong to this tool and have its
        # original identity after writing, flushing and the final progress event.
        if library.selection([row["id"] for row in rows]) != rows:
            raise StudioError(_REFRESH)
        current = os.stat(staging, dir_fd=directory, follow_symlinks=False)
        if (
            not os.path.samestat(parent, _destination(library, target))
            or not os.path.samestat(created, current) or current.st_nlink != 1 or _identity(current) != sealed
        ):
            raise StudioError(_DESTINATION)
        if directory is None:
            # Windows rename fails if the destination already exists.
            os.rename(temporary, target)
        else:
            # A POSIX rename would replace an existing file. link is atomic and
            # fails if another application has claimed the name in the meantime.
            os.link(staging, target.name, src_dir_fd=directory, dst_dir_fd=directory, follow_symlinks=False)
    except FileExistsError:
        raise StudioError(_CONFLICT) from None
    finally:
        if created is not None:
            with contextlib.suppress(FileNotFoundError):
                current = os.stat(staging, dir_fd=directory, follow_symlinks=False)
                if os.path.samestat(created, current):
                    os.unlink(staging, dir_fd=directory)
        if directory is not None:
            os.close(directory)


def _office_copy(extension: str, data: bytearray) -> bool:
    if not data.startswith(b"PK\x03\x04"):
        return False
    try:
        with documents._open_zip(data) as archive:
            names = set(archive.namelist())
            if _OFFICE[extension] not in names or "[Content_Types].xml" not in names:
                return False
            blocked = ("activex/", "embeddings/", "externallinks/", "vbaproject", "macrosheets/")
            for name in names:
                key = name.casefold()
                if any(marker in key for marker in blocked) or not key.endswith(("/", *_OFFICE_FILES)):
                    return False
            types = documents._member(archive, "[Content_Types].xml").lower()
            return b"macroenabled" not in types and b"vbaproject" not in types
    except (
        documents._Limit, documents._Unsafe, KeyError, ValueError, OSError, RuntimeError, zipfile.BadZipFile, zlib.error,
    ):
        return False


def _can_copy(extension: str, data: bytearray) -> bool:
    if extension in _TEXT:
        if b"\x00" in data or data.startswith((b"MZ", b"#!", b"\x7fELF", b"PK\x03\x04")):
            return False
        if extension in {".csv", ".tsv"} and _CSV_FORMULA.search(data):
            return False
        try:
            data.decode("utf-8-sig")
        except UnicodeError:
            return False
        return True
    if extension in _OFFICE:
        return _office_copy(extension, data)
    if extension == ".pdf":
        return data.startswith(b"%PDF-") and b"%%EOF" in data[-2048:] and not _ACTIVE_PDF.search(data)
    if extension == ".webp":
        return data.startswith(b"RIFF") and data[8:12] == b"WEBP"
    return extension in _IMAGE and data.startswith(_IMAGE[extension])


def _source(library: Library, row: sqlite3.Row, warnings: list[str], originals: bool) -> bytearray | None:
    """Hash the same bytes we return, including verification of text-only fallbacks."""
    path = Path(row["path"])
    if not _local(path) or path.name != row["name"] or row["size"] > MAX_FILE:
        raise StudioError(_REFRESH)
    if path.is_relative_to(library.folder.parent) and not path.is_relative_to(library.folder / "examples"):
        raise StudioError(_REFRESH)
    extension = path.suffix.casefold()
    try:
        previous = _check_source(path)
        if (
            not stat.S_ISREG(previous.st_mode) or _identity(previous) != row["identity"]
            or previous.st_size != row["size"] or previous.st_mtime_ns != row["stamp"]
        ):
            raise StudioError(_REFRESH)
        executable = os.name != "nt" and previous.st_mode & 0o111
        # Opt in for each export. A partial or redacted index cannot vouch for the rest of a source.
        may_copy = originals and extension in _ALLOWED and not executable and not warnings
        data = bytearray() if may_copy else None
        digest = hashlib.sha256()
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(path, flags), "rb") as stream:
            if _identity(os.fstat(stream.fileno())) != row["identity"]:
                raise StudioError(_REFRESH)
            remaining = previous.st_size
            while remaining:
                library.check()
                block = stream.read(min(_BLOCK, remaining))
                if not block:
                    raise StudioError(_REFRESH)
                remaining -= len(block)
                digest.update(block)
                if data is not None:
                    data.extend(block)
            if stream.read(1) or _identity(os.fstat(stream.fileno())) != row["identity"]:
                raise StudioError(_REFRESH)
        if digest.hexdigest() != row["fingerprint"] or _identity(_check_source(path)) != row["identity"]:
            raise StudioError(_REFRESH)
    except Cancelled:
        raise
    except (OSError, ValueError, StudioError):
        raise StudioError(_REFRESH) from None
    return data if data is not None and _can_copy(extension, data) else None



class _Archive:
    """Budget uncompressed payloads as well as the final on-disk archive."""

    def __init__(self, library: Library, archive: zipfile.ZipFile) -> None:
        self.library = library
        self.archive = archive
        self.remaining = _MAX_BUNDLE
        self.seen: set[str] = set()

    def add(self, name: str, data: bytes | bytearray) -> None:
        key = unicodedata.normalize("NFKC", name).casefold()
        if key in self.seen:
            raise StudioError("压缩包内的文件名冲突，未生成压缩包。")
        self.seen.add(key)
        self.remaining -= len(data)
        if self.remaining < 0:
            raise StudioError(_TOO_BIG)
        info = zipfile.ZipInfo(name, time.localtime()[:6])
        info.create_system = 3
        info.external_attr = (stat.S_IFREG | 0o600) << 16
        info.compress_type = zipfile.ZIP_DEFLATED
        with self.archive.open(info, "w") as output:
            content = memoryview(data)
            for offset in range(0, len(data), _BLOCK):
                self.library.check()
                output.write(content[offset:offset + _BLOCK])


def _text(library: Library, file_id: str, heading: str, warnings: list[str]) -> bytearray:
    data = bytearray((heading + "\n").encode())
    for warning in warnings:
        data.extend(("提示　" + warning + "\n").encode())
    # Library.sections intentionally defaults to a preview-sized page. A
    # bundle must not silently lose the final sections of a long document.
    parts = library.conn.execute("SELECT location,body FROM parts WHERE file=? ORDER BY id", (file_id,))
    present = False
    for location, body in parts:
        library.check()
        present = True
        data.extend(f"\n【{location}】\n{body}\n".encode())
        if len(data) > _MAX_TEXT:
            raise StudioError(_TOO_BIG)
    if not present:
        data.extend("\n未提取到可索引的正文，仅保留资料信息。\n".encode())
    return data


def _write(library: Library, rows: list[sqlite3.Row], stream: BinaryIO, originals: bool) -> None:
    manifest = [
        "资料清单", f"共 {len(rows)} 份资料，按编号对应原件与纯文本。",
        "纯文本来自本机索引。较长的资料可能仅有节选，相邻段落可能重叠。",
        ("原件副本保留原始内容和元数据，分享前请核对。仅含文本的条目已单独标明。"
         if originals else "此次未选择附带原件，仅包含已索引文本和资料信息。分享前请核对。"),
    ]
    copies = 0
    with zipfile.ZipFile(stream, "w", allowZip64=False) as archive:
        writer = _Archive(library, archive)
        for number, row in enumerate(rows, 1):
            library.check()
            path = Path(row["path"])
            label = _caption(path.name)
            library.progress("核对并打包本机资料", number - 1, len(rows), label)
            warnings = json.loads(row["warnings"])
            if not isinstance(warnings, list) or not all(isinstance(warning, str) for warning in warnings):
                raise StudioError(_REFRESH)
            data = _source(library, row, warnings, originals)
            kind = _CATEGORY.get(row["kind"], "其他")
            title = f"{number:04d}　{label}　{kind}　{row['size']} 字节"
            stem = f"{number:04d}-{_label(path.stem).replace('.', '_')}"
            plain = f"文本/{stem}.txt"
            if data is None:
                status = "仅含文本或资料信息。" + ("此格式、权限或内容不适合直接复制。" if originals else "")
            else:
                member = f"原件/{kind}/{stem}{path.suffix.casefold()}"
                writer.add(member, data)
                status = "原件副本　" + member
                copies += 1
            del data
            writer.add(plain, _text(library, row["id"], title + "\n" + status, warnings))
            manifest.extend(["", title, status, "纯文本　" + plain, "原件 SHA-256　" + row["fingerprint"]])
        manifest.insert(2, f"原件副本 {copies} 份，纯文本 {len(rows)} 份。")
        writer.add("清单.txt", ("\n".join(manifest) + "\n").encode())
    library.progress("复核打包结果", len(rows), len(rows), "")


def export_bundle(library: Library, ids: list[str], target: Path, *, originals: bool = False) -> str:
    """Write an all-or-nothing ZIP archive for the current tool.

    Args:
        library: The active tool's local index with cancellation and progress callbacks.
        ids: Selected file identifiers, or an empty list for the complete inventory.
        target: A new absolute ZIP path returned by the native save dialog.
        originals: A one-time request to attach eligible source copies, off by default.

    Returns:
        The destination filename, without any parent directory.

    Raises:
        StudioError: The selection, source identity, size, or destination is invalid.
        Cancelled: The host cancelled before publication.
    """
    library.check()
    if not isinstance(ids, list) or len(ids) > MAX_DOCUMENTS or any(
        not isinstance(item, str) or not re.fullmatch("[0-9a-f]{32}", item) for item in ids
    ):
        raise StudioError("文件选择无效，请重新选择。")
    if not isinstance(originals, bool):
        raise StudioError("请重新选择是否附带原件。")
    if not isinstance(target, Path):
        raise StudioError(_DESTINATION)
    # An empty selection normally permits search to omit unavailable files.
    # Resolve the full ID set first so packaging always uses strict selection.
    selected = library._ids(ids)
    if not selected:
        raise StudioError("请先导入资料或试用示例文件。")
    rows = library.selection(selected)
    if len(rows) != len(selected) or len(rows) > MAX_DOCUMENTS:
        raise StudioError(_REFRESH)
    if any(row["size"] > MAX_FILE for row in rows) or sum(row["size"] for row in rows) > _MAX_BUNDLE:
        raise StudioError(_TOO_BIG)
    try:
        with _output(library, target, rows) as stream:
            _write(library, rows, stream, originals)
    except (OSError, ValueError, RuntimeError, OverflowError, zipfile.LargeZipFile):
        raise StudioError("无法写入压缩包，请检查目标文件夹、写入权限和可用空间。") from None
    return target.name
