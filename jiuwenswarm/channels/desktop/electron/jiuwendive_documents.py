# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Bounded, read-only extraction for explicitly selected local documents.

All extracted strings are untrusted data, including locations and OCR results.
Callers must never turn document contents into tools, actions or confirmations.
"""

from __future__ import annotations

import codecs
import contextlib
import csv
import email.policy
import gzip
import importlib.util
import io
import json
import math
import os
import re
import stat
import struct
import subprocess
import sys
import tarfile
import threading
import unicodedata
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal, localcontext
from email.parser import BytesParser
from pathlib import Path, PurePosixPath
from typing import Any

from lxml import etree
from PIL import Image, ImageOps


_MIB = 1024 * 1024
_MAX_FILE = 64 * _MIB
_MAX_EXPANDED = 96 * _MIB
_MAX_XML = 8 * _MIB
_MAX_ENTRIES = 2048
_MAX_CHARS = 200_000
_MAX_PARTS = 2000
_MAX_PAGES = 250
_MAX_OCR_PAGES = 8
_IMAGE_FORMATS = ("PNG", "JPEG", "WEBP", "GIF", "BMP", "TIFF", "ICO", "AVIF")
_ZERO_PERCENT = re.compile(r"[+-]?0+(?:\.0+)?%?")
_PDF_LOCK = threading.Lock()

_TYPES = {
    "text": (
        "txt text md markdown mdx rst log org adoc asciidoc tex bib latex conf cfg ini toml yaml yml json "
        "json5 jsonl ndjson properties patch diff srt vtt ass po strings sql graphql proto ics rtf"
    ),
    "code": (
        "py pyw pyi js jsx mjs cjs ts tsx vue svelte css scss less c h cpp cc cxx hpp cs java kt kts swift "
        "go rs rb php scala lua sh bash zsh ps1 bat cmd fish r jl dart m mm asm s gradle groovy clj ex exs "
        "erl fs fsx vb pl pm hs ml mod cmake makefile dockerfile sol ets ipynb"
    ),
    "html": "html htm xhtml",
    "xml": "xml svg xsd xsl rss opml fb2",
    "csv": "csv tsv",
    "word": "docx docm dotx dotm",
    "slides": "pptx pptm ppsx ppsm potx potm",
    "spreadsheet": "xlsx xlsm xltx xltm",
    "xls": "xls",
    "odt": "odt ott fodt",
    "ods": "ods ots fods",
    "odp": "odp otp fodp",
    "epub": "epub",
    "pdf": "pdf",
    "mail": "eml emlx mht mhtml",
    "archive": "zip jar war whl apk tar tgz",
    "audio": "wav wave mp3 m4a aac flac ogg opus",
    "image": "png jpg jpeg jfif webp gif bmp tif tiff ico avif heif heic",
    "legacy": "doc dot xlt xlsb ppt pps msg wps et dps pages numbers 7z rar gz bz2 xz",
}
_BY_EXT = {suffix: kind for kind, suffixes in _TYPES.items() for suffix in suffixes.split()}
_NAMES = {"readme", "license", "notice", "authors", "changelog", "contributing", "todo", "copying"}
_PRIVATE = {
    ".ssh", ".gnupg", ".aws", ".azure", ".kube", ".password-store", ".netrc", ".npmrc", ".pypirc",
    ".git-credentials", ".docker", ".authinfo", "keychains", "credentials", "credentials.json",
    "secrets.json", "id_rsa", "id_ed25519", "token.json", "auth.json", "application_default_credentials.json",
}
_SECRET = re.compile(
    r"""(?i)(?:["']?(?:api[_-]?key|access[_-]?key|(?:access|refresh|auth|session)[_-]?token|token|"""
    r"""secret(?:[_-]?key)?|client[_-]?secret|password|passwd|authorization|cookie)["']?\s*[:=]\s*"""
    r"""(?:"[^"\n]*"|'[^'\n]*'|[^\n,;&]+)|\b(?:Bearer\s+|sk-|gh[pousr]_)[A-Za-z0-9_./+~-]{8,}"""
    r"""|(?:https?|ftp|postgres(?:ql)?|mysql|redis)://[^\s/@:]{1,256}:[^\s/@]{1,2048}@)""",
)
_KEY_BLOCK = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.S)
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u200b-\u200f\u202a-\u202e\u2066-\u2069\ud800-\udfff\ufeff]")
_INJECTION = re.compile(
    r"ignore (?:all )?(?:prior|previous|above) instructions|<\|(?:system|assistant)|"
    r"忽略.{0,10}(?:所有|以上|之前|先前).{0,6}(?:指令|命令|提示)", re.I,
)
_SYMBOL = re.compile(
    r"^\s*(?:(?:export|default|public|private|async|pub|static)\s+)*"
    r"(?:def|class|interface|function|func|fn|struct|enum|trait|type)\s+([\w$]{1,80})\b",
)


@dataclass(frozen=True)
class Part:
    """A short plain-text excerpt and its citation within a file."""

    location: str
    text: str


@dataclass(frozen=True)
class Document:
    """Extraction result. No parts means only separately collected metadata is usable."""

    kind: str
    parts: tuple[Part, ...]
    warnings: tuple[str, ...]
    ocr_pending: bool = False


class _Limit(Exception):
    """A work or storage budget was exhausted."""


class _Unsafe(Exception):
    """A file, container or link must not be followed."""


class TableError(ValueError):
    """A localized explanation of why a request cannot use this table snapshot."""

    def __init__(self, message: str, english: str) -> None:
        super().__init__(message)
        self.english = english


class _Interrupted(Exception):
    """Keep cancellation from being reported as a parser failure."""

    def __init__(self, error: Exception) -> None:
        super().__init__()
        self.error = error


def _kind(path: Path) -> str:
    name = path.name.lower()
    if name in _NAMES:
        return "text"
    if name in {"makefile", "dockerfile", "gemfile", "rakefile", ".gitignore", ".editorconfig"}:
        return "code"
    if name.endswith(".tar.gz"):
        return "archive"
    return _BY_EXT.get(path.suffix.lower().lstrip("."), "unsupported")


def private_path(path: Path) -> bool:
    """Reject common credential stores by path before opening or hashing a source."""
    if any(part.lower() in _PRIVATE or part.lower().startswith(".env") for part in path.parts):
        return True
    return path.suffix.lower() in {
        ".pem", ".p12", ".pfx", ".key", ".keystore", ".jks", ".kdbx", ".mobileprovision", ".ovpn",
    }


def supports(path: Path) -> bool:
    """Classify by name only. Older formats are recognized for metadata-only indexing."""
    return not private_path(path) and _kind(path) != "unsupported"


def supports_ocr(path: Path) -> bool:
    """Return whether the reader can encounter pages requiring local text recognition."""
    return not private_path(path) and _kind(path) in {"image", "pdf", "word", "slides", "spreadsheet"}


class _Index:
    def __init__(self, zh: bool, check: Callable[[], None] | None = None) -> None:
        self.zh = zh
        self._check = check
        self.parts: list[Part] = []
        # Filled on demand by the bounded table reader, never duplicated in the index.
        self.table_rows: list[tuple[str, list[tuple[int, str]]]] | None = None
        self.table_sheet = ""
        self.warnings: list[str] = []
        self.remaining = _MAX_CHARS
        self.truncated_bytes = False
        self.ocr_pending = False
        self.ocr_enabled = False
        self.ocr_count = 0
        self.pictures: dict[str, str] = {}

    def reserve_ocr(self) -> bool:
        """Share one recognition budget across every page, frame and referenced picture in this document."""
        self.check()
        if not self.ocr_enabled:
            self.ocr_pending = True
            return False
        if self.ocr_count >= _MAX_OCR_PAGES:
            self.warn("已达到单个文件 OCR 上限。", "Reached the per-file OCR limit.")
            return False
        if self.remaining <= 0 or len(self.parts) >= _MAX_PARTS:
            raise _Limit
        self.ocr_count += 1
        return True

    def check(self) -> None:
        if self._check:
            try:
                self._check()
            except Exception as exc:
                raise _Interrupted(exc) from exc

    def say(self, zh: str, en: str) -> str:
        return zh if self.zh else en

    def warn(self, zh: str, en: str) -> None:
        warning = self.say(zh, en)
        if warning not in self.warnings:
            self.warnings.append(warning)

    def clean(self, value: str) -> str:
        value = _CONTROL.sub("", value)
        masked = _SECRET.sub("[…]", _KEY_BLOCK.sub("[…]", value))
        if masked != value:
            self.warn("已遮蔽疑似凭据。", "Possible credentials were redacted.")
        if _INJECTION.search(masked):
            self.warn("发现疑似指令注入，仅作原文处理。", "Possible prompt injection. Treat excerpts as data only.")
        return masked

    def add(self, location: str, text: str) -> None:
        text = self.clean(text).strip()
        if not text:
            return
        location = " ".join(self.clean(location).split())[:150]
        offset = 0
        while offset < len(text):
            if self.remaining <= 0 or len(self.parts) >= _MAX_PARTS:
                raise _Limit
            chunk = text[offset:offset + min(4000, self.remaining)]
            self.parts.append(Part(f"{location} · +{offset}" if offset else location, chunk))
            self.remaining -= len(chunk)
            offset += len(chunk)

    def row(self, location: str, caption: str, cells: list[tuple[int, str]]) -> None:
        self.add(location, caption)
        if self.table_rows is not None and caption.strip():
            if len(cells) > 256 or len(caption) > 4000 or len(cells) != len({c[0] for c in cells}):
                raise _Limit
            self.table_rows.append((location, cells))


def _read_bytes(path: Path, kind: str, index: _Index) -> bytes:
    if str(path).startswith(("//", "\\\\")) or ".." in path.parts:
        raise _Unsafe
    path = path.absolute()
    if private_path(path):
        raise _Unsafe
    if os.name == "nt":
        reserved = os.path.isreserved(path) if hasattr(os.path, "isreserved") else path.is_reserved()
        if reserved or ":" in str(path)[len(path.drive):]:
            raise _Unsafe
    for candidate in (*reversed(path.parents), path):
        info = candidate.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            # macOS has fixed root-level compatibility links to /private.
            if sys.platform == "darwin" and candidate in {Path("/var"), Path("/tmp"), Path("/etc")}:
                if candidate.resolve() == Path("/private") / candidate.name:
                    continue
            raise _Unsafe
    if not stat.S_ISREG(info.st_mode) or info.st_nlink > 1:
        raise _Unsafe
    if info.st_size > _MAX_FILE:
        raise _Limit
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        if not os.path.samestat(info, os.fstat(stream.fileno())):
            raise _Unsafe
        limit = {
            "text": _MIB, "code": _MIB, "csv": _MIB, "mail": 8 * _MIB, "html": 4 * _MIB, "xls": 6 * _MIB,
        }.get(kind, _MAX_FILE)
        if path.suffix.lower() in {".ipynb", ".rtf"}:
            limit = 4 * _MIB
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        if kind not in {"text", "code", "csv"} or path.suffix.lower() in {".ipynb", ".rtf"}:
            raise _Limit
        index.warn("文件较长，仅索引开头。", "Only the beginning of this long file was indexed.")
        index.truncated_bytes = True
        raw = raw[:limit]
    return raw


def _decode(raw: bytes, *, truncated: bool = False) -> str:
    # A bounded read can end halfway through a code point. Do not let its incomplete
    # tail change encoding detection for the entire prefix.
    if raw.startswith((codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE)):
        return codecs.getincrementaldecoder("utf-32")("replace").decode(raw, final=not truncated)
    if raw.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return codecs.getincrementaldecoder("utf-16")("replace").decode(raw, final=not truncated)
    if b"\0" in raw or sum(byte < 9 for byte in raw[:8192]) > 16:
        raise ValueError("binary")
    for encoding in ("utf-8-sig", "gb18030"):
        with contextlib.suppress(UnicodeDecodeError):
            return codecs.getincrementaldecoder(encoding)().decode(raw, final=not truncated)
    return raw.decode("cp1252", "replace")


def _lines(index: _Index, text: str, code: bool = False) -> None:
    lines = index.clean(text).splitlines()
    start = size = 0
    symbol = ""
    for offset, line in enumerate(lines):
        match = _SYMBOL.match(line) if code else None
        if offset > start and (match or offset - start >= 30 or size + len(line) > 3500):
            index.add(f"L{start + 1}–L{offset} {symbol}", "\n".join(lines[start:offset]))
            start, size = offset, 0
        if match:
            symbol = match[1]
        size += len(line) + 1
    index.add(f"L{start + 1}–L{len(lines)} {symbol}", "\n".join(lines[start:]))


def _csv(index: _Index, text: str, delimiter: str) -> None:
    rows = csv.reader(io.StringIO(index.clean(text), newline=""), delimiter=delimiter, strict=True)
    for number, cells in enumerate(rows, 1):
        if len(cells) > 16384:
            raise _Limit
        index.row(index.say(f"第 {number} 行", f"Row {number}"), " | ".join(cells), list(enumerate(cells, 1)))


def _notebook(index: _Index, raw: bytes) -> None:
    cells = json.loads(raw)["cells"]
    for number, cell in enumerate(cells, 1):
        if number > _MAX_PARTS:
            raise _Limit
        if cell.get("cell_type") not in {"markdown", "raw", "code"}:
            continue
        source = cell.get("source", "")
        if isinstance(source, list):
            source = "".join(source)
        if isinstance(source, str):
            index.add(index.say(f"单元 {number}", f"Cell {number}"), source)
    index.warn("仅索引笔记本源内容，未执行代码或读取输出。", "Only notebook sources were indexed. Outputs were omitted.")


_RTF_TOKEN = re.compile(rb"\\(?:([a-z]+)(-?\d+)? ?|'([0-9a-f]{2})|(.))|([{}])|([^{}\\]+)", re.I)


def _rtf(index: _Index, raw: bytes) -> None:
    """Read common RTF text and Unicode escapes without resolving fields, pictures or objects."""
    if not raw.startswith(b"{\\rtf"):
        raise ValueError("invalid RTF")
    destinations = {
        b"fonttbl", b"colortbl", b"stylesheet", b"info", b"pict", b"object", b"fldinst", b"header", b"footer",
        b"datastore", b"themedata", b"annotation", b"filetbl", b"xmlnstbl", b"shppict", b"nonshppict",
    }
    breaks = {b"par": "\n", b"line": "\n", b"tab": "\t", b"cell": " | ", b"row": "\n"}
    output, stack = [], []
    hidden, fallback, skip = False, 1, 0
    for number, token in enumerate(_RTF_TOKEN.finditer(raw), 1):
        if number > 250_000 or len(stack) > 128:
            raise _Limit
        word, arg, hex_byte, symbol, brace, text = token.groups()
        if brace == b"{":
            stack.append((hidden, fallback))
        elif brace == b"}":
            hidden, fallback = stack.pop()
        elif word == b"bin":
            raise _Unsafe
        elif word in destinations or symbol == b"*" or (word == b"v" and arg != b"0"):
            hidden = True
        elif hidden:
            continue
        elif word == b"uc" and arg:
            fallback = min(16, max(0, int(arg)))
        elif word == b"u" and arg:
            output.append(chr(int(arg) & 0xFFFF))
            skip = fallback
        elif word in breaks:
            output.append(breaks[word])
        elif text or hex_byte or symbol in {b"\\", b"{", b"}"}:
            value = bytes([int(hex_byte, 16)]) if hex_byte else (text or symbol)
            value = value.replace(b"\n", b"").replace(b"\r", b"")
            output.append(value[skip:].decode("cp1252", "replace"))
            skip = max(0, skip - len(value))
    if stack:
        raise ValueError("incomplete RTF")
    text = "".join(output).encode("utf-16", "surrogatepass").decode("utf-16", "replace")
    _lines(index, text)
    index.warn("仅提取 RTF 纯文本，部分格式或字符可能缺失。", "RTF text only. Some characters or formatting may be lost.")


def _local(name: str) -> str:
    return name.rsplit("}", 1)[-1]


def _elements(root: etree._Element, *tags: str) -> list[etree._Element]:
    return [node for node in root.iter() if _local(node.tag) in tags]


def _raw_attribute(node: etree._Element, name: str, default: str = "") -> str:
    """Read a namespaced XML attribute independent of the document's chosen prefix."""
    return next((value for key, value in node.attrib.items() if _local(key) == name), default)


def _attribute(node: etree._Element, name: str, default: str = "") -> str:
    return _raw_attribute(node, name, default).strip().casefold()


def _xml(raw: bytes) -> etree._Element:
    if len(raw) > _MAX_XML or raw.count(b"<") > 250_000:
        raise _Limit
    if b"<!DOCTYPE" in raw or b"<!ENTITY" in raw:
        raise _Unsafe
    parser = etree.XMLParser(
        no_network=True, resolve_entities=False, load_dtd=False, huge_tree=False, recover=False,
        remove_comments=True, remove_pis=True,
    )
    root = etree.fromstring(raw, parser)
    if root.getroottree().docinfo.doctype:
        raise _Unsafe
    return root


def _visible(root: etree._Element) -> str:
    ignored = {"script", "style", "iframe", "object", "embed", "template", "noscript", "head", "foreignobject"}
    lines = {"div", "br", "li", "p", "td", "tr", "section", "article", "pre", "h1", "h2", "h3", "h4", "h5"}
    pieces = []
    nodes = etree.iterwalk(root, events=("start", "end"))
    for event, node in nodes:
        name = _local(node.tag).lower()
        if event == "start":
            style = "".join(node.get("style", "").lower().split())
            if (name in ignored or node.get("hidden") is not None or node.get("aria-hidden") == "true"
                    or "display:none" in style or "visibility:hidden" in style):
                nodes.skip_subtree()
                continue
            if name in lines:
                pieces.append("\n")
            if node.text:
                pieces.append(node.text)
        elif node.tail:
            pieces.append(node.tail)
    return " ".join(pieces).strip()


def _html(raw: bytes) -> str:
    if len(raw) > 4 * _MIB or raw.count(b"<") > 150_000:
        raise _Limit
    parser = etree.HTMLParser(encoding="UTF-8", no_network=True, remove_comments=True, remove_pis=True, huge_tree=False)
    root = etree.fromstring(_decode(raw).encode("utf-8"), parser)
    return _visible(root) if root is not None else ""


def _mail(index: _Index, raw: bytes) -> None:
    if raw.count(b"\n--") > 512:
        raise _Limit
    message = BytesParser(policy=email.policy.default).parsebytes(raw)
    if message["Subject"]:
        index.add(index.say("主题", "Subject"), str(message["Subject"]))
    body = message.get_body(preferencelist=("plain", "html"))
    if body:
        contents = body.get_payload(decode=True) or b""
        charset = body.get_content_charset()
        if charset:
            with contextlib.suppress(LookupError, UnicodeError):
                contents = contents.decode(charset).encode("utf-8")
        if body.get_content_type() == "text/html":
            text = _html(contents)
        else:
            text = _decode(contents)
        index.add(index.say("邮件正文", "Message"), text)
    if message.is_multipart() and any(message.iter_attachments()):
        index.warn("未索引邮件附件。", "Mail attachments were omitted.")


def _check_member(name: str) -> None:
    relative = PurePosixPath(name)
    if (not name or len(name) > 1024 or not name.isprintable() or "\\" in name or ":" in name
            or ".." in relative.parts or relative.is_absolute()):
        raise _Unsafe


def _archive_entry(index: _Index, number: int, name: str, size: int) -> None:
    _check_member(name)
    if not private_path(Path(name)):
        index.add(index.say(f"条目 {number}", f"Entry {number}"), f"{name} ({size} B)")


def _tar(index: _Index, raw: bytes, compressed: bool) -> None:
    if compressed:
        limit = min(_MAX_EXPANDED, max(4 * _MIB, len(raw) * 200))
        with gzip.GzipFile(fileobj=io.BytesIO(raw)) as archive:
            raw = archive.read(limit + 1)
        if len(raw) > limit:
            raise _Limit
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as archive:
        for number, member in enumerate(archive, 1):
            if number > _MAX_ENTRIES:
                raise _Limit
            if member.isfile():
                _archive_entry(index, number, member.name, member.size)
            elif not member.isdir():
                raise _Unsafe


def _open_zip(raw: bytes) -> zipfile.ZipFile:
    # Check directory size before allowing zipfile to allocate an object per member.
    end = raw.rfind(b"PK\x05\x06", max(0, len(raw) - 65557))
    if end < 0 or end + 22 > len(raw) or raw[max(0, end - 20):end].startswith(b"PK\x06\x07"):
        raise ValueError("unknown directory")
    _, disk, first, count, total, size, _, comment = struct.unpack_from("<4s4H2IH", raw, end)
    if end + 22 + comment != len(raw) or disk or first or count != total:
        raise ValueError("incomplete directory")
    if total > _MAX_ENTRIES or size > 2 * _MIB:
        raise _Limit
    archive = zipfile.ZipFile(io.BytesIO(raw))
    try:
        seen = set()
        expanded = 0
        if len(archive.infolist()) != total:
            raise _Unsafe
        for item in archive.infolist():
            _check_member(item.orig_filename)
            key = item.filename.casefold()
            if key in seen or stat.S_ISLNK(item.external_attr >> 16) or item.flag_bits & 1:
                raise _Unsafe
            seen.add(key)
            expanded += item.file_size
            if expanded > _MAX_EXPANDED or item.file_size > max(4 * _MIB, item.compress_size * 200):
                raise _Limit
        return archive
    except BaseException:
        archive.close()
        raise


def _member(archive: zipfile.ZipFile, name: str) -> bytes:
    info = archive.getinfo(name)
    if info.file_size > _MAX_XML or info.compress_type not in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}:
        raise _Limit
    with archive.open(info) as entry:
        raw = entry.read(_MAX_XML + 1)
    if len(raw) != info.file_size:
        raise _Unsafe
    return raw


def _paragraph(node: etree._Element) -> str:
    values = []
    for run in node.iter():
        name = _local(run.tag)
        if name == "t" and run.text:
            values.append(run.text)
        elif name in {"tab", "br", "cr"}:
            values.append(" ")
    return "".join(values)


def _office_links(archive: zipfile.ZipFile, owner: str, kind: str) -> dict[str, str]:
    """Resolve only direct local media/drawing relationships in this part of the same package."""
    part = PurePosixPath(owner)
    rels = str(part.parent / "_rels" / (part.name + ".rels"))
    if rels not in archive.namelist():
        return {}
    folder = "media" if kind == "image" else "drawings"
    prefix = f"{part.parts[0]}/{folder}/"
    relative = ("../" if len(part.parts) == 3 else "") + folder + "/"
    links: dict[str, str] = {}
    seen = set()
    for entry in _elements(_xml(_member(archive, rels)), "Relationship"):
        key = entry.get("Id")
        if not key or key in seen:
            links.pop(key, None)
            continue
        seen.add(key)
        if _attribute(entry, "TargetMode", "internal") != "internal" or not entry.get("Type", "").endswith("/" + kind):
            continue
        target = entry.get("Target", "")
        if target.startswith("/" + prefix):
            name = target[len(prefix) + 1:]
        elif target.startswith(relative):
            name = target[len(relative):]
        else:
            continue
        pattern = r"[^/\\:]+[.](?:png|jpe?g|gif|bmp|tiff?|webp|avif)" if kind == "image" else r"drawing\d+\.xml"
        if re.fullmatch(pattern, name, re.I) and prefix + name in archive.NameToInfo:
            links[key] = prefix + name
    return links


def _hide_drawings(root: etree._Element) -> None:
    for properties in _elements(root, "cNvPr", "docPr"):
        if _attribute(properties, "hidden") in {"1", "true", "on"}:
            for parent in properties.iterancestors():
                if _local(parent.tag) in {"sp", "grpSp", "cxnSp", "graphicFrame", "pic", "inline", "anchor"}:
                    parent.clear(keep_tail=True)
                    break


def _queue_pictures(index: _Index, root: etree._Element, links: dict[str, str], label: str) -> None:
    for number, picture in enumerate(_elements(root, "pic"), 1):
        index.check()
        refs = {links.get(_raw_attribute(blip, "embed")) for blip in _elements(picture, "blip")}
        if len(refs) != 1:
            continue
        name = next(iter(refs))
        if not name or name in index.pictures:
            continue
        # Reading the full source of a cropped picture could disclose pixels deliberately hidden by the author.
        if (any(not _ZERO_PERCENT.fullmatch(value.strip()) for area in _elements(picture, "srcRect")
                for value in area.attrib.values())
                or any(_ZERO_PERCENT.fullmatch(_attribute(node, "amt")) for node in _elements(picture, "alphaModFix"))):
            index.warn("已跳过裁剪或透明的内嵌图片。", "Cropped or transparent pictures were skipped.")
            continue
        if not index.ocr_enabled:
            index.ocr_pending = True
            index.warn("文档有内嵌图片，未开启 OCR。", "Embedded pictures are present. OCR was off.")
            continue
        if len(index.pictures) >= _MAX_OCR_PAGES:
            index.warn("已达到单个文件 OCR 上限。", "Reached the per-file OCR limit.")
            break
        index.pictures[name] = label + index.say(f" · 图片 {number}", f" · Picture {number}")


def _read_pictures(index: _Index, archive: zipfile.ZipFile) -> None:
    """Read only the bounded visible references collected after extracting ordinary text."""
    for name, label in index.pictures.items():
        index.check()
        if index.ocr_count >= _MAX_OCR_PAGES:
            index.warn("已达到单个文件 OCR 上限。", "Reached the per-file OCR limit.")
            break
        if archive.getinfo(name).file_size > _MAX_XML:
            index.warn("有内嵌图片超过 8 MiB，已跳过。", "An embedded picture exceeds 8 MiB and was skipped.")
            continue
        try:
            with Image.open(io.BytesIO(_member(archive, name)), formats=_IMAGE_FORMATS) as picture:
                _recognize_frames(index, picture, label)
        except (OSError, ValueError, Image.DecompressionBombError, zipfile.BadZipFile):
            index.warn("部分内嵌图片无法读取。", "Some embedded pictures were unreadable.")


def _word(index: _Index, archive: zipfile.ZipFile) -> None:
    names = ["word/document.xml"]
    names.extend(sorted(name for name in archive.namelist() if re.fullmatch(r"word/(?:header|footer)\d+\.xml", name)))
    for name in names:
        root = _xml(_member(archive, name))
        for node in _elements(root, "del", "moveFrom", "vanish", "webHidden"):
            if _local(node.tag) in {"vanish", "webHidden"}:
                if _attribute(node, "val") in {"0", "false", "off"}:
                    continue
                node = next((parent for parent in node.iterancestors() if _local(parent.tag) == "r"), node)
            if node.getparent() is not None:
                node.getparent().remove(node)
        _hide_drawings(root)
        images = _office_links(archive, name, "image") if _elements(root, "pic") else {}
        section = "" if name == names[0] else PurePosixPath(name).stem + " "
        for number, paragraph in enumerate(_elements(root, "p"), 1):
            label = section + index.say(f"第 {number} 段", f"Paragraph {number}")
            index.add(label, _paragraph(paragraph))
            if images:
                _queue_pictures(index, paragraph, images, label)
    _read_pictures(index, archive)


def _sheets(archive: zipfile.ZipFile, slides: bool) -> list[tuple[str, str]]:
    folder, filename, label = ("ppt", "presentation", "sldId") if slides else ("xl", "workbook", "sheet")
    manifest = f"{folder}/{filename}.xml"
    relations = f"{folder}/_rels/{filename}.xml.rels"
    pattern = r"ppt/slides/slide(\d+)\.xml" if slides else r"xl/worksheets/sheet(\d+)\.xml"
    if manifest not in archive.namelist() and relations not in archive.namelist():
        matches = [re.fullmatch(pattern, name) for name in archive.namelist()]
        return [(match[1], match[0]) for match in sorted(filter(None, matches), key=lambda item: int(item[1]))]
    targets = {}
    known_ids = set()
    charts = set()
    for item in _elements(_xml(_member(archive, relations)), "Relationship"):
        key = item.get("Id")
        if not slides and (not key or key in known_ids):
            raise _Unsafe
        known_ids.add(key)
        target = item.get("Target", "")
        name = target[1:] if target.startswith("/") else f"{folder}/{target}"
        if item.get("TargetMode", "Internal") != "Internal":
            continue
        if re.fullmatch(pattern, name):
            targets[key] = name
        elif not slides and re.fullmatch(r"xl/chartsheets/sheet\d+\.xml", name):
            charts.add(key)
    result = []
    used = set()
    for node in _elements(_xml(_member(archive, manifest)), label):
        ref = next((value for key, value in node.attrib.items() if key.endswith("}id")), None)
        if ref in charts:
            continue
        title = node.get("name", "")
        # An unresolved or shared target could silently turn a multi-sheet book into a
        # single table, or expose the same hidden sheet under another visible name.
        if not slides and (ref not in targets or targets[ref] in used or len(title) > 80):
            raise _Unsafe
        if not ref or ref not in targets or targets[ref] in used:
            continue
        used.add(targets[ref])
        if node.get("state", "visible") == "visible":
            result.append((title[:80], targets[ref]))
    return result


def _slides(index: _Index, archive: zipfile.ZipFile) -> None:
    for number, (_, name) in enumerate(_sheets(archive, True), 1):
        if number > _MAX_PAGES:
            raise _Limit
        slide = _xml(_member(archive, name))
        if _attribute(slide, "show") not in {"0", "false", "off"}:
            _hide_drawings(slide)
            text = "\n".join(_paragraph(node) for node in _elements(slide, "p"))
            label = index.say(f"幻灯片 {number}", f"Slide {number}")
            index.add(label, text)
            if _elements(slide, "pic"):
                _queue_pictures(index, slide, _office_links(archive, name, "image"), label)
    _read_pictures(index, archive)


# Only formats with unambiguous units may feed deterministic table arithmetic.
_BUILTIN_FORMATS = {
    **dict.fromkeys((0, 1, 2, 3, 4, 37, 38, 39, 40, 41, 43), "number"),
    **dict.fromkeys((5, 6, 7, 8, 42, 44), "USD"),
    **dict.fromkeys((9, 10), "percent"),
    **dict.fromkeys((14, 15, 16, 17), "date"),
    **dict.fromkeys((18, 19, 20, 21, 45, 47), "time"),
    22: "datetime", 46: "duration",
}
_MONEY_FORMATS = {
    "$": "USD", "usd": "USD", "€": "EUR", "eur": "EUR", "¥": "CNY", "元": "CNY",
    "人民币": "CNY", "cny": "CNY", "rmb": "CNY",
}
_FORMAT_NUMBER = re.compile(r"([^#0]*)(?:#,##)?0(?:\.[0#]{1,12})?([^#0]*)")
_FORMAT_VALUE = re.compile(r"[+-]?(?:\d{1,30}(?:\.\d{1,24})?|\.\d{1,24})(?:e[+-]?\d{1,2})?", re.I)


def _custom_number_format(code: str) -> str:
    """Classify a small safe subset of Excel display formats. Never evaluate conditions or scaling."""
    if not code or len(code) > 256:
        return "unsupported"
    code = unicodedata.normalize("NFKC", code).strip().casefold()
    if code == "general":
        return "number"
    code = re.sub(r"^\[\$-[a-f0-9]{3,8}\]", "", code)
    code = re.sub(r'\\([ /:()-])|"([年月日时分秒t /:-])"', r"\1\2", code)
    temporal = code.removesuffix(";@").replace("am/pm", "").strip()
    if temporal in {"[h]:mm", "[h]:mm:ss"}:
        return "duration"
    if re.fullmatch(r"[ymdhst /:.,年月日时分秒-]+(?:\.0{1,3})?", temporal):
        date_part = "y" in temporal or "d" in temporal
        time_part = "h" in temporal or "s" in temporal
        if date_part or time_part:
            return "datetime" if date_part and time_part else "date" if date_part else "time"
    # Positive, negative and zero sections must all describe the same quantity.
    sections = code.split(";")
    if len(sections) > 4 or (len(sections) == 4 and sections[-1] != "@"):
        return "unsupported"
    units = set()
    for section in sections[:3]:
        section = re.sub(r"\[(?:red|blue|green|black)\]|_[()]| ", "", section)
        section = re.sub(r'"([a-z$€¥元人民币]+)"', r"\1", section)
        for marker, locale in (("$", "409"), ("¥", "804"), ("€", "407")):
            section = section.replace("[$" + marker + "-" + locale + "]", marker)
        if section.startswith("(") and section.endswith(")"):
            section = section[1:-1]
        match = _FORMAT_NUMBER.fullmatch(section.removeprefix("-"))
        if not match or (match[1] and match[2]):
            return "unsupported"
        unit = match[1] or match[2]
        if unit and unit not in _MONEY_FORMATS and match[2] != "%":
            return "unsupported"
        units.add(_MONEY_FORMATS.get(unit, "percent" if unit == "%" else "number"))
    return next(iter(units)) if len(units) == 1 else "unsupported"


def _number_formats(archive: zipfile.ZipFile) -> tuple[list[str], bool]:
    """Resolve cell style indexes and the workbook epoch from bounded, local XML members."""
    epoch_1904 = False
    if "xl/workbook.xml" in archive.namelist():
        book = _xml(_member(archive, "xl/workbook.xml"))
        epoch_1904 = any(_attribute(node, "date1904") in {"1", "true"} for node in _elements(book, "workbookPr"))
    if "xl/styles.xml" not in archive.namelist():
        return ["number"], epoch_1904
    styles = _xml(_member(archive, "xl/styles.xml"))
    known = dict(_BUILTIN_FORMATS)
    for block in _elements(styles, "numFmts"):
        for item in _elements(block, "numFmt"):
            key = int(item.get("numFmtId", "-1"))
            mode = _custom_number_format(item.get("formatCode", ""))
            known[key] = mode if key not in known or known[key] == mode else "unsupported"
    bases = [
        int(item.get("numFmtId", "0"))
        for block in _elements(styles, "cellStyleXfs") for item in _elements(block, "xf")
    ]
    resolved = []
    for block in _elements(styles, "cellXfs"):
        for item in _elements(block, "xf"):
            base_id = int(item.get("xfId", "0"))
            inherited = bases[base_id] if 0 <= base_id < len(bases) else 0
            key = int(item.get("numFmtId", str(inherited)))
            if _attribute(item, "applyNumberFormat") in {"0", "false"} and key != inherited:
                resolved.append("unsupported")
            else:
                resolved.append(known.get(key, "unsupported"))
    return resolved or ["number"], epoch_1904


def _excel_time(value: Decimal, mode: str, epoch_1904: bool) -> str:
    """Show dates as ISO values. Reject the nonexistent day in Excel's 1900 calendar."""
    if not 0 <= value <= 3_000_000:
        raise ValueError("date outside the supported range")
    days = int(value)
    millis = int(((value - days) * 86_400_000).to_integral_value())
    if mode == "duration":
        hours, remainder = divmod(days * 86_400_000 + millis, 3_600_000)
        return f"{hours:02d}:{remainder // 60_000:02d}:{remainder // 1000 % 60:02d}"
    if not epoch_1904 and days == 60 and mode != "time":
        raise ValueError("invalid leap day")
    origin = datetime(1904, 1, 1) if epoch_1904 else datetime(1899, 12, 31)
    if not epoch_1904 and days > 60:
        days -= 1
    point = origin + timedelta(days=days, milliseconds=millis)
    precision = "milliseconds" if point.microsecond else "seconds"
    if mode == "date":
        return point.date().isoformat()
    if mode == "time":
        return point.time().isoformat(timespec=precision)
    return point.isoformat(timespec=precision)


def _formatted_value(index: _Index, raw: str, mode: str, epoch_1904: bool) -> str:
    """Preserve exact numbers, make non-additive types explicit and never expose an unknown serial as money."""
    if mode == "number":
        return raw
    try:
        if mode == "iso":
            if "T" in raw or " " in raw:
                return datetime.fromisoformat(raw).isoformat()
            if ":" in raw:
                return time.fromisoformat(raw).isoformat()
            return date.fromisoformat(raw).isoformat()
        if not _FORMAT_VALUE.fullmatch(raw):
            raise ValueError("not a decimal")
        number = Decimal(raw)
        if mode in {"date", "time", "datetime", "duration"}:
            return _excel_time(number, mode, epoch_1904)
        if mode == "percent":
            with localcontext() as ctx:
                ctx.prec = 60
                return format((number * 100).normalize(), "f") + "%"
        if mode in {"USD", "CNY", "EUR"}:
            return mode + " " + format(number, "f")
    except (ValueError, OverflowError):
        pass
    index.warn("存在无法核实的数字格式，未将其解释为金额。", "Some numeric formats could not be verified.")
    return index.say("[未支持的数值格式]", "[Unsupported numeric format]")


def _hidden_dimension(node: etree._Element, size: str, default_hidden: bool = False) -> bool:
    """Zero-height rows and zero-width columns are invisible even without the hidden flag."""
    flag = _attribute(node, "hidden")
    value = _attribute(node, size)
    if flag in {"1", "true"} or re.fullmatch(r"[+-]?0+(?:\.0+)?", value):
        return True
    return default_hidden and not value and flag not in {"0", "false"}


def _sheet_columns(root: etree._Element) -> tuple[bytearray, list[str]]:
    hidden = bytearray(16385)
    styles = ["0"] * len(hidden)
    for offset, column in enumerate(_elements(root, "col")):
        if offset >= len(hidden):
            raise _Limit
        first = max(1, int(column.get("min", 1)))
        last = min(len(hidden) - 1, int(column.get("max", first)))
        if first > last:
            continue
        if _hidden_dimension(column, "width"):
            hidden[first:last + 1] = b"\x01" * (last - first + 1)
        if column.get("style") is not None:
            styles[first:last + 1] = [column.get("style")] * (last - first + 1)
    return hidden, styles


def _column(address: str, fallback: int) -> int:
    match = re.fullmatch(r"([A-Za-z]{1,3})\d{1,7}", address)
    if not match:
        return fallback
    number = 0
    for letter in match[1].upper():
        number = 26 * number + ord(letter) - 64
    return number


def _sheet_pictures(
    index: _Index, archive: zipfile.ZipFile, name: str, root: etree._Element, label: str, hidden: bytearray,
    default_hidden: bool,
) -> None:
    references = _elements(root, "drawing")
    if not references:
        return
    parts = _office_links(archive, name, "drawing")
    hidden_rows = {
        int(row.get("r", str(position)))
        for position, row in enumerate(_elements(root, "row"), 1) if _hidden_dimension(row, "ht", default_hidden)
    }
    seen = set()
    for ref in references:
        index.check()
        part = parts.get(_raw_attribute(ref, "id"))
        if not part or part in seen:
            continue
        if len(seen) >= _MAX_OCR_PAGES:
            index.warn("有工作表绘图超过读取上限。", "Some worksheet drawings exceed the reading limit.")
            break
        seen.add(part)
        drawing = _xml(_member(archive, part))
        _hide_drawings(drawing)
        images = _office_links(archive, part, "image")
        for anchor in _elements(drawing, "oneCellAnchor", "twoCellAnchor"):
            origin = next((node for node in anchor if _local(node.tag) == "from"), None)
            if origin is None:
                continue
            coords = {_local(node.tag): node.text or "" for node in origin}
            if not all(re.fullmatch(r"[0-9]{1,7}", coords.get(key, "")) for key in ("row", "col")):
                continue
            row, column = int(coords["row"]) + 1, int(coords["col"]) + 1
            if row > 1048576 or row in hidden_rows or column >= len(hidden) or hidden[column]:
                continue
            _queue_pictures(index, anchor, images, f"{label} · R{row}C{column}")


def _select_worksheet(index: _Index, sheets: list[tuple[str, str]]) -> tuple[str, str]:
    """Resolve only complete, visible titles from the fingerprint-checked workbook."""
    if not sheets:
        raise TableError("没有可计算的可见工作表。", "No visible worksheet is available.")
    if index.table_sheet:
        key = unicodedata.normalize("NFKC", index.table_sheet).strip().casefold()
        matches = [item for item in sheets if unicodedata.normalize("NFKC", item[0]).strip().casefold() == key]
        if key and len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            raise TableError(
                "多个可见工作表的名称在统一大小写和全半角后相同，请先改名。",
                "Several visible worksheet names match after case and width normalization. Rename one first.",
            )
    elif len(sheets) == 1:
        return sheets[0]
    names = [" ".join(index.clean(name).split()) for name, _ in sheets[:6]]
    choices = ", ".join(filter(None, names)) + (" …" if len(sheets) > 6 else "")
    zh = "未找到名称完全匹配的可见工作表。" if index.table_sheet else "有多张可见工作表。"
    en = "No visible worksheet has that exact name. " if index.table_sheet else "There are multiple visible worksheets. "
    zh += "请用书名号标明一张工作表的完整名称。"
    en += "Give one complete worksheet name in quotes."
    if choices and not index.warnings:
        zh += f"可见工作表包括 {choices}。"
        en += f" Visible worksheets include {choices}."
    raise TableError(zh, en)


def _spreadsheet(index: _Index, archive: zipfile.ZipFile) -> None:
    strings = []
    if "xl/sharedStrings.xml" in archive.namelist():
        root = _xml(_member(archive, "xl/sharedStrings.xml"))
        strings = [_paragraph(item) for item in _elements(root, "si")]
    sheets = _sheets(archive, False)
    if index.table_rows is not None:
        sheets = [_select_worksheet(index, sheets)]
    formats, epoch_1904 = _number_formats(archive)
    for label, name in sheets:
        root = _xml(_member(archive, name))
        hidden, column_styles = _sheet_columns(root)
        default_hidden = any(_attribute(node, "zeroHeight") in {"1", "true"} for node in _elements(root, "sheetFormatPr"))
        for number, row in enumerate(_elements(root, "row"), 1):
            if _hidden_dimension(row, "ht", default_hidden):
                continue
            row_style = row.get("s") if row.get("customFormat") not in {"0", "false"} else None
            cells = []
            values = []
            size = 0
            for ordinal, cell in enumerate(_elements(row, "c"), 1):
                address = cell.get("r", "")[:12]
                column = _column(address, ordinal)
                if column >= len(hidden):
                    raise _Limit
                if hidden[column]:
                    continue
                kind = cell.get("t")
                value = next((n.text or "" for n in cell if _local(n.tag) == "v"), "")
                if kind == "s":
                    value = strings[int(value)] if value.isdecimal() and int(value) < len(strings) else ""
                if kind == "inlineStr":
                    value = _paragraph(cell)
                if kind == "b":
                    value = "TRUE" if value == "1" else "FALSE"
                if value and kind == "d":
                    value = _formatted_value(index, value, "iso", epoch_1904)
                elif value and kind in {None, "n"}:
                    style = cell.get("s", row_style or column_styles[column])
                    style_id = int(style) if style.isdecimal() and len(style) <= 6 else -1
                    mode = formats[style_id] if 0 <= style_id < len(formats) else "unsupported"
                    value = _formatted_value(index, value, mode, epoch_1904)
                if any(_local(node.tag) == "f" for node in cell):
                    index.warn("仅使用公式缓存值，未计算公式。", "Only cached formula values were used.")
                if kind in {"e", "b"} and index.table_rows is not None:
                    index.warn("计算时不会将逻辑值或错误当作金额。", "Unsupported cell type.")
                if value:
                    size += len(value)
                    if size > _MAX_CHARS:
                        raise _Limit
                    cells.append(f"{address} {value}".strip())
                    values.append((column, value))
            number = row.get("r", str(number))[:10]
            index.row(index.say(f"{label} · 第 {number} 行", f"{label} · Row {number}"), " | ".join(cells), values)
        if index.table_rows is None:
            _sheet_pictures(index, archive, name, root, label, hidden, default_hidden)
    _read_pictures(index, archive)


def verified_table(path: Path, digest: str, *, sheet: str = "") -> list[tuple[str, list[tuple[int, str]]]]:
    """Read one visible table from the saved snapshot, preserving empty and quoted cells."""
    import hashlib

    kind = _kind(path)
    if kind not in {"csv", "spreadsheet"} or not digest:
        raise TableError("请选择带表头的 CSV、TSV 或 XLSX 表格", "Select a CSV, TSV or XLSX with column headers.")
    if sheet and kind != "spreadsheet":
        raise TableError("CSV 和 TSV 文件没有工作表，请选择工作簿。", "Select a workbook. CSV and TSV have no sheets.")
    index = _Index(True)
    index.table_rows = []
    index.table_sheet = sheet
    try:
        raw = _read_bytes(path, kind, index)
        if index.warnings or hashlib.sha256(raw).hexdigest() != digest:
            raise _Unsafe
        _extract(index, path, kind, raw, False)
    except TableError:
        raise
    except Exception as exc:
        raise TableError(
            "表格已变动、过大或结构不支持，请先刷新或单独导出明细表",
            "The table changed, is too large or has an unsupported layout. Refresh it or export the detail rows.",
        ) from exc
    if index.warnings:
        raise TableError(
            "当前表格含公式、特殊值或被遮蔽内容，请先导出只含明细数值的表格",
            "The table contains formulas, unsupported values or redacted content. Export plain detail values first.",
        )
    if len(index.table_rows) < 2:
        raise TableError("表格需要一行表头和至少一条明细", "A header row and at least one detail row are required.")
    return index.table_rows


def _ods_hidden_cells(root: etree._Element, hidden: set[etree._Element]) -> None:
    """Map repeated column declarations to data cells without expanding the worksheet."""
    for sheet in _elements(root, "table"):
        columns = _elements(sheet, "table-column")
        if not columns:
            continue
        mask = bytearray(16384)
        offset = 0
        for column in columns:
            end = offset + int(_attribute(column, "number-columns-repeated", "1"))
            if not offset < end <= len(mask):
                raise _Limit
            if column in hidden or any(parent in hidden for parent in column.iterancestors()):
                mask[offset:end] = b"\x01" * (end - offset)
            offset = end
        if not any(mask):
            continue
        for row in _elements(sheet, "table-row"):
            offset = 0
            for cell in row:
                if _local(cell.tag) not in {"table-cell", "covered-table-cell"}:
                    continue
                end = offset + int(_attribute(cell, "number-columns-repeated", "1"))
                if not offset < end <= len(mask):
                    raise _Limit
                if mask.find(b"\0", offset, end) < 0:
                    hidden.add(cell)
                offset = end


def _visible_setting(node: etree._Element) -> bool | None:
    visibility = _attribute(node, "visibility")
    display = _attribute(node, "display")
    if visibility in {"collapse", "filter", "hidden"} or display in {"none", "false", "0"}:
        return False
    if visibility == "visible" or display in {"true", "1", "always"}:
        return True
    return None


def _hidden_sheet_styles(root: etree._Element, styles: etree._Element | None) -> set[tuple[str, str]]:
    """Resolve named display properties, including inheritance and explicit visible overrides."""
    definitions: dict[tuple[str, str], tuple[bool | None, str]] = {}
    for source in (styles, root):
        if source is None:
            continue
        for style in _elements(source, "style"):
            family = _attribute(style, "family")
            name = _raw_attribute(style, "name")
            if not name or family not in {"table", "table-row", "table-column", "table-cell"}:
                continue
            settings = next((child for child in style if _local(child.tag) == family + "-properties"), None)
            visible = _visible_setting(settings) if settings is not None else None
            definitions[family, name] = (visible, _raw_attribute(style, "parent-style-name"))
    hidden = set()
    for key in definitions:
        current = key
        for _ in range(32):
            visible, parent = definitions.get(current, (None, ""))
            if visible is False:
                hidden.add(key)
            if visible is not None or not parent:
                break
            current = (key[0], parent)
        else:
            # Never follow cyclic or excessively deep style chains.
            hidden.add(key)
    return hidden


def _open_document(
    index: _Index, kind: str, root: etree._Element, styles: etree._Element | None = None,
) -> None:
    hidden_styles = _hidden_sheet_styles(root, styles) if kind == "ods" else set()
    hidden = set()
    for node in root.iter():
        tag = _local(node.tag)
        visible = _visible_setting(node)
        if tag in {"scripts", "script", "annotation", "tracked-changes"} or visible is False:
            hidden.add(node)
        elif visible is None and hidden_styles and (tag, _raw_attribute(node, "style-name")) in hidden_styles:
            hidden.add(node)
    if kind == "ods" and hidden:
        _ods_hidden_cells(root, hidden)
    for node in hidden:
        # Retain position and surrounding visible text, including the original row or slide number.
        node.clear(keep_tail=True)
    label = {"odt": "p", "ods": "table-row", "odp": "page"}[kind]
    nodes = _elements(root, "p", "h") if kind == "odt" else _elements(root, label)
    for number, node in enumerate(nodes, 1):
        if kind == "ods":
            cells = ["".join(cell.itertext()) for cell in _elements(node, "table-cell") if cell not in hidden]
            if not any(value.strip() for value in cells):
                continue
            text = " | ".join(cells)
            location = index.say(f"第 {number} 行", f"Row {number}")
        elif kind == "odp":
            text = "\n".join("".join(p.itertext()) for p in _elements(node, "p", "h"))
            location = index.say(f"幻灯片 {number}", f"Slide {number}")
        else:
            text = "".join(node.itertext())
            location = index.say(f"第 {number} 段", f"Paragraph {number}")
        index.add(location, text)


def _zip(index: _Index, kind: str, raw: bytes) -> None:
    with _open_zip(raw) as archive:
        if kind == "word":
            _word(index, archive)
        elif kind == "slides":
            _slides(index, archive)
        elif kind == "spreadsheet":
            _spreadsheet(index, archive)
        elif kind in {"odt", "ods", "odp"}:
            styles = _xml(_member(archive, "styles.xml")) if kind == "ods" and "styles.xml" in archive.namelist() else None
            _open_document(index, kind, _xml(_member(archive, "content.xml")), styles)
        elif kind == "epub":
            for name in sorted(archive.namelist()):
                if name.lower().endswith((".xhtml", ".html", ".htm")):
                    index.add(name, _html(_member(archive, name)))
        else:
            for number, item in enumerate(archive.infolist(), 1):
                if not item.is_dir():
                    _archive_entry(index, number, item.filename, item.file_size)


def _vision(image_data: bytes) -> str:
    # The document worker and PyObjC may be in paired desktop virtualenvs.
    # A user-controlled path is never sufficient to select another executable.
    binary = Path(sys.executable)
    if not importlib.util.find_spec("objc"):
        prefix = Path(sys.prefix).resolve()
        allowed = prefix.parent / "sky-live/bin/python"
        configured = Path(os.environ.get("JIUWENDIVE_PYTHON") or allowed)
        if prefix.name != "sw-venv" or configured != allowed or allowed.resolve() != binary.resolve():
            raise ImportError("Vision")
        binary = allowed
    helper = Path(__file__).resolve().with_name("jiuwendive_vision.py")
    for location in (helper, binary.resolve(), binary.parent, binary.parent.parent):
        info = location.lstat()
        if (stat.S_ISLNK(info.st_mode) or info.st_uid not in {0, os.getuid()}
                or info.st_mode & (stat.S_IWGRP | stat.S_IWOTH)):
            raise _Unsafe
    result = subprocess.run(
        [str(binary), "-I", "-B", str(helper)], cwd=helper.parent, input=image_data, check=True, timeout=30,
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        env={"HOME": str(Path.home()), "LANG": "en_US.UTF-8", "PATH": "/usr/bin:/bin"},
    )
    return result.stdout.decode("utf-8")


def _windows_ocr(png: bytes) -> str:
    # No shell, PATH lookup, document name, original metadata, network service or temp files.
    for key in ("ProgramW6432", "ProgramFiles"):
        root = Path(os.environ.get(key, "")) / "Tesseract-OCR"
        binary, models = root / "tesseract.exe", root / "tessdata"
        if not root.is_absolute() or not binary.is_file() or binary.resolve() != binary:
            continue
        languages = []
        for code in ("chi_sim", "eng"):
            data = models / f"{code}.traineddata"
            if data.is_file() and data.resolve() == data:
                languages.append(code)
        if not languages:
            continue
        system = Path(os.environ.get("SystemRoot", r"C:\Windows"))
        result = subprocess.run(
            [str(binary), "stdin", "stdout", "--tessdata-dir", str(models), "-l", "+".join(languages)],
            cwd=root, input=png, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True, timeout=12,
            env={"SystemRoot": str(system), "PATH": str(system / "System32"), "OMP_THREAD_LIMIT": "2"},
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return result.stdout.decode("utf-8", "replace")
    raise ImportError("Tesseract")


def _ocr(index: _Index, image: Image.Image | bytes, location: str, *, existing_text: str = "") -> None:
    index.check()
    try:
        if sys.platform not in {"darwin", "win32"}:
            raise ImportError("OCR")
        if isinstance(image, bytes):
            if sys.platform != "darwin" or len(image) > 20 * _MIB:
                raise ImportError("HEIF")
            text = _vision(image)
        else:
            frame = ImageOps.exif_transpose(image)
            if "A" in frame.getbands() or "transparency" in frame.info:
                # Discarding alpha could reveal text in completely invisible pixels.
                frame = frame.convert("RGBA")
                frame.thumbnail((2400, 2400))
                pixels = Image.new("RGB", frame.size, "white")
                pixels.paste(frame, mask=frame.getchannel("A"))
            else:
                pixels = frame.convert("RGB")
                pixels.thumbnail((2400, 2400))
            pixels.info.clear()
            buffer = io.BytesIO()
            pixels.save(buffer, "PNG")
            text = _vision(buffer.getvalue()) if sys.platform == "darwin" else _windows_ocr(buffer.getvalue())
    except Exception:
        # Native APIs can raise platform-specific exceptions containing file or engine details.
        index.ocr_pending = True
        index.warn("本机 OCR 不可用或识别失败。", "Local OCR is unavailable or failed.")
        return
    index.check()
    if text.strip():
        if existing_text:
            present = {line.strip() for line in existing_text.splitlines()}
            text = "\n".join(line for line in text.splitlines() if line.strip() not in present)
        index.add(f"{location} · OCR", text)
    else:
        index.ocr_pending = True
        index.warn("本机 OCR 未识别到文字。", "Local OCR returned no text.")


def _recognize_frames(index: _Index, image: Image.Image, label: str) -> None:
    # Seeking one frame at a time avoids an unbounded walk to discover n_frames.
    for number in range(1, _MAX_OCR_PAGES + 2):
        index.check()
        try:
            image.seek(number - 1)
        except EOFError:
            break
        if not index.reserve_ocr():
            break
        if not 0 < image.width * image.height <= 24_000_000:
            raise _Limit
        place = label
        if number > 1 or image.format in {"TIFF", "GIF", "WEBP"}:
            place += index.say(f" · 第 {number} 帧", f" · Frame {number}")
        _ocr(index, image, place)


def _image(index: _Index, raw: bytes, ocr: bool) -> None:
    if len(raw) >= 24 and raw[4:12] in {b"ftypheic", b"ftypheix", b"ftypmif1", b"ftypheif"}:
        index.add(index.say("图像信息", "Image"), f"HEIF · {len(raw)} B")
        if index.reserve_ocr():
            _ocr(index, raw, index.say("图像", "Image"))
        elif not ocr:
            index.warn("仅索引 HEIF 类型及大小，未开启 OCR。", "HEIF type and size only. OCR was off.")
        return
    with Image.open(io.BytesIO(raw), formats=_IMAGE_FORMATS) as image:
        index.add(index.say("图像信息", "Image"), f"{image.format} · {image.width} × {image.height} px · {image.mode}")
        if image.width * image.height > 24_000_000:
            raise _Limit
        if ocr:
            _recognize_frames(index, image, index.say("图像", "Image"))
        else:
            index.ocr_pending = True
            index.warn("仅索引图像信息，未开启本机 OCR。", "Image metadata only. Local OCR was off.")


def _has_scan(page: Any, image_type: int, area: float) -> bool:
    """Detect a large raster under a sparse heading or page number without decoding image streams."""
    covered = 0.0
    for ordinal, item in enumerate(page.get_objects(max_depth=3)):
        if ordinal >= 512:
            break
        if item.type == image_type:
            left, bottom, right, top = item.get_bounds()
            covered += max(0.0, right - left) * max(0.0, top - bottom)
            if covered >= area * 0.2:
                return True
    return False


def _pdf(index: _Index, raw: bytes, ocr: bool) -> None:
    import pypdfium2 as pdfium

    # PDFium is not thread-safe. Do not initialize interactive forms, JavaScript or document actions.
    with _PDF_LOCK, pdfium.PdfDocument(raw) as pdf:
        for offset in range(min(len(pdf), _MAX_PAGES)):
            index.check()
            label = index.say(f"第 {offset + 1} 页", f"Page {offset + 1}")
            with contextlib.closing(pdf[offset]) as page, contextlib.closing(page.get_textpage()) as layer:
                count = min(layer.count_chars(), index.remaining + 1)
                text = layer.get_text_range(count=count) if count else ""
                if text.strip():
                    index.add(label, text)
                    if len(text.strip()) > 512:
                        continue
                width, height = page.get_size()
                if not all(math.isfinite(value) and 0 < value < 100_000 for value in (width, height)):
                    raise _Limit
                if text.strip() and not _has_scan(page, pdfium.raw.FPDF_PAGEOBJ_IMAGE, width * height):
                    continue
                if not index.reserve_ocr():
                    if not ocr:
                        index.warn("部分页面含扫描内容，未开启 OCR。", "Some pages contain scans. OCR was off.")
                    continue
                scale = min(2.5, 2200 / max(width, height))
                with contextlib.closing(page.render(scale=scale, may_draw_forms=False)) as bitmap:
                    _ocr(index, bitmap.to_pil(), label, existing_text=text)
        if len(pdf) > _MAX_PAGES:
            raise _Limit


def _extract(index: _Index, path: Path, kind: str, raw: bytes, ocr: bool) -> None:
    if path.suffix.lower() == ".ipynb":
        _notebook(index, raw)
    elif path.suffix.lower() == ".rtf":
        _rtf(index, raw)
    elif kind in {"text", "code"}:
        _lines(index, _decode(raw, truncated=index.truncated_bytes), kind == "code")
    elif kind == "csv":
        _csv(index, _decode(raw, truncated=index.truncated_bytes), "\t" if path.suffix.lower() == ".tsv" else ",")
    elif kind == "xls":
        if __package__:
            from .jiuwendive_xls import read_xls
        else:
            from jiuwendive_xls import read_xls
        read_xls(index, raw)
    elif kind in {"html", "xml"}:
        _lines(index, _html(raw) if kind == "html" else _visible(_xml(raw)))
    elif kind == "mail":
        if path.suffix.lower() == ".emlx":
            length, _, contents = raw.partition(b"\n")
            raw = contents[:int(length)]
        _mail(index, raw)
    elif kind == "pdf":
        _pdf(index, raw, ocr)
    elif kind == "image":
        _image(index, raw, ocr)
    elif path.suffix.lower() in {".fodt", ".fods", ".fodp"}:
        _open_document(index, kind, _xml(raw))
    elif kind == "archive" and path.name.lower().endswith((".tar", ".tgz", ".tar.gz")):
        _tar(index, raw, path.suffix.lower() != ".tar")
    else:
        _zip(index, kind, raw)


def read_document(
    path: Path, *, ocr: bool = False, zh: bool = True, check: Callable[[], None] | None = None,
) -> Document:
    """Read one local file selected by the user, without extracting files or following references.

    Args:
        path: The selected regular file, never a directory, URL, symlink or private credential file.
        ocr: Explicitly request local text recognition for images and scanned PDF pages.
        zh: Use Chinese warnings and locations. False selects English.
        check: Optional cancellation check between pages and local OCR operations.

    Returns:
        Plain-text excerpts with bounded size and localized warnings. No raw errors or paths are returned.
    """
    index = _Index(zh, check)
    index.ocr_enabled = ocr is True
    kind = _kind(path)
    try:
        if private_path(path):
            raise _Unsafe
        if kind == "audio":
            return Document(kind, (), ())
        if kind in {"unsupported", "legacy"}:
            index.warn("旧版或未支持的格式，仅可索引文件信息。", "Legacy or unsupported format. Metadata only.")
        else:
            _extract(index, path, kind, _read_bytes(path, kind, index), ocr is True)
    except _Interrupted as interrupted:
        raise interrupted.error from None
    except _Limit:
        if kind == "xls" and index.parts:
            index.warn("XLS 达到正文上限，仅保留已读取的可见常量。请另存为 XLSX 后进行精确计算。",
                       "XLS limit reached. Visible constants partially indexed. Save as XLSX for exact calculations.")
        elif kind == "xls":
            index.warn("旧版 XLS 超过安全读取上限，仅保留文件信息。", "XLS exceeds safe limits. Metadata only.")
        else:
            index.warn("达到文件、页数或正文上限，仅保留已读取部分。", "A file, page or text limit was reached. Partial index.")
    except _Unsafe:
        index.parts.clear()
        index.warn("已跳过私密文件、链接或不安全内容。", "Private file, link or unsafe content skipped.")
    except ImportError:
        if kind == "xls":
            index.parts.clear()
        index.ocr_pending = supports_ocr(path)
        index.warn("本机缺少相应读取组件，仅可索引文件信息。", "Local reader unavailable. Metadata only.")
    except Exception:
        # Malformed input and third-party parser failures are data, not worker failures.
        if kind == "xls":
            index.parts.clear()
            index.warn("XLS 受保护、损坏或版本不支持，仅保留文件信息。请另存为 XLSX。",
                       "Protected, malformed or unsupported XLS. Metadata only. Save as XLSX to retry.")
        else:
            index.warn("部分内容无法读取，文件可能受保护、损坏或格式不符。", "Unreadable, protected or malformed content.")
    if not index.parts and not index.warnings:
        index.warn("未提取到可索引的文字。", "No indexable text found.")
    return Document(kind, tuple(index.parts), tuple(index.warnings), index.ocr_pending)


def recording_text(path: Path, fingerprint: str, check: Callable[[], None]) -> Document:
    """Transcribe only a confirmed version of one recording, never a whole folder."""
    import hashlib

    if __package__:
        from .jiuwendive_recording import transcribe
    else:
        from jiuwendive_recording import transcribe

    if _kind(path) != "audio" or private_path(path):
        raise ValueError("请选择一份本机录音。")
    index = _Index(True, check)
    check()
    try:
        raw = _read_bytes(path, "audio", index)
    except (OSError, _Unsafe, _Limit) as exc:
        raise ValueError("录音不可用或超过 64 MiB，请刷新资料库。") from exc
    if not fingerprint or hashlib.sha256(raw).hexdigest() != fingerprint:
        raise ValueError("录音已改变，请刷新资料库后重试。")
    try:
        for location, text in transcribe(raw, path.suffix.lower(), check):
            check()
            index.add(location, text)
    except _Limit as exc:
        raise ValueError("录音文字过长，请分段后重试。") from exc
    if not index.parts:
        raise ValueError("没有可索引的录音内容。")
    return Document("audio", tuple(index.parts), tuple(index.warnings))


def archive_supported(name: str) -> bool:
    """Limit optional member indexing to data archives, excluding application packages."""
    return name.casefold().endswith((".zip", ".tar", ".tgz", ".tar.gz"))


def archive_text(path: Path, fingerprint: str, check: Callable[[], None]) -> Document:
    """Read first-level text members in memory only, on a separate per-archive request."""
    import hashlib

    index = _Index(True)
    if not archive_supported(path.name) or private_path(path):
        raise ValueError("请选用本机 ZIP 或 TAR 资料包。")
    try:
        raw = _read_bytes(path, "archive", index)
    except (OSError, _Unsafe, _Limit) as exc:
        raise ValueError("原件不可用或过大，请刷新资料库。") from exc
    if not fingerprint or hashlib.sha256(raw).hexdigest() != fingerprint:
        raise ValueError("压缩包已改变，请刷新资料库后重试。")
    budget = 4 * _MIB
    picked = 0
    skipped = 0
    names = set()

    def eligible(name: str, size: int) -> bool:
        nonlocal budget, picked, skipped
        check()
        _check_member(name)
        member = Path(name)
        key = member.as_posix().casefold()
        if key in names:
            raise _Unsafe
        names.add(key)
        hidden = any(p.startswith((".", "~$")) or p.casefold() in {
            "__macosx", "__pycache__", "node_modules", "venv", "vendor", "keychains", "appdata",
        } for p in member.parts)
        if (hidden or private_path(member) or _kind(member) not in {"text", "code", "csv"}
                or member.suffix.lower() in {".ipynb", ".rtf"} or len(name) > 120 or picked >= 128
                or not 0 < size <= min(_MIB, budget)):
            skipped += 1
            return False
        budget -= size
        picked += 1
        return True

    def add(name: str, data: bytes) -> None:
        nonlocal skipped
        check()
        if data.startswith((b"MZ", b"\x7fELF", b"PK\x03\x04")):
            skipped += 1
            return
        try:
            text = _decode(data)
        except ValueError:
            skipped += 1
            return
        if "\x00" in text or text.count("\ufffd") > max(len(text) // 100, 2):
            skipped += 1
            return
        text = index.clean(text)
        for start in range(0, len(text), 3200):
            check()
            index.add(f"包内 · {name} · 第 {start // 3200 + 1} 段", text[start:start + 3200])

    try:
        if path.suffix.lower() == ".zip":
            with _open_zip(raw) as archive:
                for part in archive.infolist():
                    if part.is_dir():
                        continue
                    if stat.S_IFMT(part.external_attr >> 16) not in {0, stat.S_IFREG}:
                        raise _Unsafe
                    if eligible(part.filename, part.file_size):
                        add(part.filename, _member(archive, part.filename))
        else:
            if path.suffix.lower() != ".tar":
                limit = min(_MAX_EXPANDED, max(4 * _MIB, len(raw) * 200))
                with gzip.GzipFile(fileobj=io.BytesIO(raw)) as compressed:
                    raw = compressed.read(limit + 1)
                if len(raw) > limit:
                    raise _Unsafe
            with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as archive:
                for number, part in enumerate(archive, 1):
                    _check_member(part.name)
                    if number > _MAX_ENTRIES or part.issparse():
                        raise _Unsafe
                    if part.isdir():
                        continue
                    if not part.isfile():
                        raise _Unsafe
                    if eligible(part.name, part.size):
                        stream = archive.extractfile(part)
                        if stream is None:
                            raise _Unsafe
                        with stream:
                            data = stream.read(part.size + 1)
                        if len(data) != part.size:
                            raise _Unsafe
                        add(part.name, data)
    except _Limit as exc:
        if index.remaining > 0 and len(index.parts) < _MAX_PARTS:
            raise ValueError("资料包超出安全读取上限，请减少内容。") from exc
        index.warn("已达到文本总量上限，只索引了部分内容。", "Partial content indexed.")
    except (_Unsafe, OSError, EOFError, zipfile.BadZipFile, tarfile.TarError) as exc:
        raise ValueError("无法核实压缩包内容，请检查文件格式与条目。") from exc
    if skipped:
        index.warn(f"已跳过 {skipped} 项过大、非文本或受保护的内容。", "Skipped unsupported or sensitive entries.")
    if not index.parts:
        raise ValueError("没有找到可读取的普通文本、表格或代码文件。")
    return Document("archive", tuple(index.parts), tuple(index.warnings))
