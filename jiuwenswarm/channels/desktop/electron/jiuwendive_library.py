# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""A per-tool local document index with bounded extraction, hybrid search and citations."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import stat
import sys
import time
import unicodedata
import uuid
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

if __package__:
    from . import jiuwendive_documents as documents
    from .jiuwendive_vectors import MODEL_ID, Check, LocalVectors, Progress
else:
    import jiuwendive_documents as documents
    from jiuwendive_vectors import MODEL_ID, Check, LocalVectors, Progress


MAX_DOCUMENTS = 4000
MAX_SEGMENTS = 80000
MAX_FILE = 64 * 1024 * 1024
MAX_BATCH = 1024 * 1024 * 1024
# Older indexes recorded the previous checkbox (0/1), including failed attempts.
# This distinct value denotes a complete cached result, never permission to run OCR.
_OCR_READY = 2
_MAX_VISITED = 24000
_SKIP = {
    "node_modules", "__pycache__", "venv", "site-packages", "pods", "vendor", "deriveddata", "keychains",
    "appdata", "windows", "system volume information", "$recycle.bin", "library", "proc", "dev", "sys",
}
_TOKEN = re.compile(r"[\u3400-\u9fff]+|[^\W_]+", flags=re.UNICODE)
_STOP = set("这那的了是和吗呢在有没有我能可以帮说下你们什么请把哪给跟个与及如何需要多少怎么从到")
_STOP_EN = {"is", "are", "a", "the", "of", "for", "how", "what", "with", "and", "to", "in", "can", "do"}
_SCHEMA = """
CREATE TABLE IF NOT EXISTS files(
    id TEXT PRIMARY KEY, path TEXT UNIQUE NOT NULL, relative TEXT NOT NULL, name TEXT NOT NULL,
    kind TEXT NOT NULL, size INTEGER NOT NULL, stamp INTEGER NOT NULL, fingerprint TEXT NOT NULL,
    warnings TEXT NOT NULL, ocr INTEGER NOT NULL, identity TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS parts(
    id INTEGER PRIMARY KEY AUTOINCREMENT, file TEXT REFERENCES files(id) ON DELETE CASCADE,
    location TEXT NOT NULL, body TEXT NOT NULL, vector BLOB, model TEXT
);
CREATE INDEX IF NOT EXISTS parts_by_file ON parts(file);
CREATE TABLE IF NOT EXISTS roots(path TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS excluded(path TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS answers(id TEXT PRIMARY KEY, created INTEGER NOT NULL, data TEXT NOT NULL);
"""


class StudioError(Exception):
    """A short message that is safe to present to a user."""


class Cancelled(StudioError):
    """A cancellation boundary inside a local transaction."""


_CHANGED = "资料已移除或发生变动，请刷新资料库后重试。"


@contextmanager
def database_access() -> Iterator[None]:
    """Report contention between file studios without exposing paths or raw SQLite errors."""
    try:
        yield
    except sqlite3.OperationalError as exc:
        if (getattr(exc, "sqlite_errorcode", 0) & 255) in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED}:
            raise StudioError("另一个工作台正在处理这份资料库，请稍后重试。") from exc
        raise


def local_database(path: Path) -> sqlite3.Connection:
    """Use SQLite's process locks only on regular files inside the verified tool directory."""
    if path.parent.is_symlink():
        raise StudioError("资料库路径异常，已暂停读写")
    for suffix in ("", "-journal", "-wal", "-shm"):
        try:
            info = Path(str(path) + suffix).lstat()
        except FileNotFoundError:
            continue
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise StudioError("资料库路径异常，已暂停读写")
    with database_access():
        return sqlite3.connect(path, timeout=1)


@dataclass(frozen=True)
class Evidence:
    file_id: str
    segment_id: int
    name: str
    location: str
    text: str
    score: float = 0.0

    def citation(self) -> dict[str, str | int]:
        return {
            "fileId": self.file_id, "segmentId": self.segment_id, "name": self.name,
            "location": self.location, "excerpt": self.text[:280],
        }


def _terms(value: str) -> list[str]:
    parts = _TOKEN.findall(unicodedata.normalize("NFKC", value).casefold())
    result = []
    for part in parts:
        if "\u3400" <= part[0] <= "\u9fff":
            result.extend(char for char in part if char not in _STOP)
            result.extend(part[i:i + 2] for i in range(len(part) - 1) if not set(part[i:i + 2]) <= _STOP)
        elif part not in _STOP_EN:
            result.append(part[:80])
    return result


def _chunks(parts: Sequence[documents.Part]) -> Iterator[tuple[str, str]]:
    """Prefer complete sentences. Keep exact source locations when splitting a long part."""
    for part in parts:
        value = part.text.strip()
        start = 0
        while start < len(value):
            end = min(len(value), start + 380)
            if end < len(value):
                end = max([i + 1 for i in range(start + 215, end) if value[i] in "\n。；！？.!? "] or [end])
            excerpt = value[start:end].strip()
            if excerpt:
                suffix = f" · 字符 {start + 1}–{end}" if len(value) > 380 else ""
                yield part.location[:180] + suffix, excerpt
            if end == len(value):
                break
            start = end - 42


def _identity(info: os.stat_result) -> str:
    return f"{info.st_dev}:{info.st_ino}:{info.st_size}:{info.st_mtime_ns}:{info.st_ctime_ns}"


def _check_source(path: Path) -> os.stat_result:
    if (not path.is_absolute() or str(path).startswith(("//", "\\\\")) or ".." in path.parts
            or documents.private_path(path)
            or any(p.casefold() in {".jiuwendive", ".jiuwenswarm", ".git", ".svn", ".hg"} for p in path.parts)):
        raise StudioError("已跳过私密、非本机或受保护的路径")
    if os.name == "nt" and (":" in str(path)[len(path.drive):] or path.is_reserved()):
        raise StudioError("已跳过不支持的系统路径")
    for item in (*reversed(path.parents), path):
        info = item.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            if sys.platform == "darwin" and item in {Path("/tmp"), Path("/var"), Path("/etc")}:
                if item.resolve() == Path("/private") / item.name:
                    continue
            raise StudioError("已跳过链接或重定向目录")
    if not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)):
        raise StudioError("仅支持本机普通文件和文件夹")
    if stat.S_ISREG(info.st_mode) and info.st_nlink != 1:
        raise StudioError("已跳过硬链接")
    return info


def _selected_path(path: Path, info: os.stat_result) -> Path:
    """Use the filesystem's spelling of an already checked selection for exclusions and tool boundaries."""
    if sys.platform == "darwin" and hasattr(os, "O_EVTONLY"):
        import fcntl

        # A metadata-only handle resolves case, Unicode and the system /var and /tmp aliases.
        # Calling resolve() alone would not recover actual names on case-insensitive APFS.
        fd = os.open(path, os.O_EVTONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            if not os.path.samestat(info, os.fstat(fd)):
                raise StudioError(_CHANGED)
            actual = Path(os.fsdecode(fcntl.fcntl(fd, fcntl.F_GETPATH, bytes(1024)).split(b"\0", 1)[0]))
        finally:
            os.close(fd)
    elif os.name == "nt":
        actual = path.resolve(strict=True)
    else:
        return path
    if str(actual) != str(path) and not os.path.samestat(info, _check_source(actual)):
        raise StudioError(_CHANGED)
    return actual


def _fingerprint(path: Path, info: os.stat_result, check: Check) -> str:
    if info.st_size > MAX_FILE:
        return ""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    digest = hashlib.sha256()
    with os.fdopen(os.open(path, flags), "rb") as stream:
        current = os.fstat(stream.fileno())
        if _identity(current) != _identity(info) or not stat.S_ISREG(current.st_mode):
            raise StudioError("文件在读取前发生变化，已跳过")
        remaining = MAX_FILE + 1
        while remaining > 0:
            check()
            block = stream.read(min(1024 * 1024, remaining))
            if not block:
                break
            remaining -= len(block)
            digest.update(block)
    if remaining == 0:
        raise StudioError("文件在读取中发生变化，已跳过")
    return digest.hexdigest()


def _quoted_terms(terms: list[str]) -> str:
    return " OR ".join('"' + term + '"' for term in dict.fromkeys(terms) if term)


def _evidence(row: sqlite3.Row, score: float = 0.0) -> Evidence:
    return Evidence(row["file"], row["id"], row["name"], row["location"], row["body"], score)


# Use whole words from the current source as corroboration, never as generated answer text.
_CLAIMS = {"报销", "报账", "reimbursement", "reimbursements", "reimburse"}
_BILLING = {"财务", "费用", "expense", "expenses", "accounting"}
_RECEIPTS = {"发票", "票据", "收据", "invoice", "invoices", "receipt", "receipts"}
_TRAVEL = {"出差", "差旅", "返程", "travel"}
_MEDICAL = {"医疗", "医保", "医药", "medical", "healthcare"}
_EQUIVALENTS = (_CLAIMS, _RECEIPTS, _TRAVEL, {"密码", "口令", "password", "passcode"})


class _SearchTerms:
    """Keep secondary search terms local to ranking, separate from the user's question."""

    def __init__(self, question: str) -> None:
        terms = list(dict.fromkeys(_terms(question)))[:96]
        phrases = [term for term in terms if len(term) > 1] or terms
        original = set(phrases)
        # Do not treat bigrams crossing a question particle as independent evidence.
        self.focus = {term for term in phrases if _STOP.isdisjoint(term)} or original
        self.claims = bool(original & _CLAIMS)
        self.scopes = [scope for scope in (_TRAVEL, _MEDICAL) if self.claims and scope & original]
        self.related: set[str] = set()
        for group in _EQUIVALENTS:
            if original & group:
                self.related.update(group)
        if self.claims:
            self.related.update(_BILLING, _RECEIPTS)
        self.related -= original
        self.lookup = phrases + sorted(self.related)

    def support(self, words: set[str], similarity: float) -> float | None:
        """Return lexical support, zero for semantic-only candidates or None for conflicting evidence."""
        if any(scope.isdisjoint(words) for scope in self.scopes):
            return None
        shared = words & self.focus
        related = words & self.related
        if self.claims and not words & _CLAIMS:
            # A certificate, a receipt or an isolated reference to finance is insufficient.
            if not words & _BILLING or not words & _RECEIPTS:
                return None
            qualifiers = self.focus - _CLAIMS - _BILLING - _RECEIPTS - {"凭证", "单据"}
            if qualifiers and not self.scopes and qualifiers.isdisjoint(words) and similarity < 0.43:
                return None
        coverage = len(shared) / max(1, len(self.focus))
        if len(shared) >= 2 or coverage >= 1 / 3 or (shared and similarity >= 0.50):
            return coverage * 0.4
        if related and (self.claims or len(self.focus) <= 3 or similarity >= 0.50):
            return min(len(related), 2) * 0.06
        return 0.0


def _semantic_cutoff(scores: dict[int, float], ranking: list[int]) -> float:
    """Require a clear lead for weak matches without independent keyword support."""
    if not ranking:
        return 1.0
    best = scores[ranking[0]]
    if best >= 0.55:
        return max(0.52, best - 0.07)
    if len(ranking) > 1 and best >= 0.43:
        lead = best - scores[ranking[1]]
        if lead >= (0.05 if best >= 0.50 else 0.10):
            return best
    return 1.0


class Library:
    """One database per generated file tool, shared by local clients of the same OS account."""

    def __init__(
        self, folder: Path, vectors: LocalVectors, progress: Progress, check: Check,
    ) -> None:
        db = folder / "library.sqlite3"
        self.folder = folder
        self.vectors = vectors
        self.progress = progress
        self.check = check
        self.conn = local_database(db)
        try:
            self._database_id = db.lstat()
            with database_access():
                self.conn.row_factory = sqlite3.Row
                self.conn.execute("PRAGMA foreign_keys=ON")
                self.conn.execute("PRAGMA trusted_schema=OFF")
                self.conn.execute("PRAGMA secure_delete=ON")
                self.conn.execute("PRAGMA temp_store=MEMORY")
                self.conn.executescript(_SCHEMA)
            with self.transaction(write=True):
                self.fts = self._prepare_fts()
        except BaseException:
            self.conn.close()
            raise
        self.warnings: list[str] = []

    @contextmanager
    def transaction(self, *, write: bool = False) -> Iterator[None]:
        """Reserve the writer before reading any input that determines a later mutation."""
        self.verify()
        if not write and self.conn.in_transaction:
            yield
            return
        with database_access(), self.conn:
            self.conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield
            self.verify()

    def verify(self) -> None:
        """Do not write through a detached connection after another client replaced the database."""
        try:
            current = (self.folder / "library.sqlite3").lstat()
        except OSError as exc:
            raise StudioError(_CHANGED) from exc
        if not os.path.samestat(self._database_id, current) or current.st_nlink != 1:
            raise StudioError(_CHANGED)

    def _prepare_fts(self) -> bool:
        """Index existing documents when moving a keyword-only profile to a newer SQLite."""
        exists = self.conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='words'").fetchone()
        supported = sqlite3.sqlite_version_info >= (3, 42, 0)
        if supported:
            try:
                self.conn.execute("CREATE VIRTUAL TABLE IF NOT EXISTS words USING fts5(name,body,tokenize='unicode61')")
                self.conn.execute("INSERT INTO words(words,rank) VALUES('secure-delete',1)")
            except sqlite3.OperationalError as exc:
                if "no such module: fts5" not in str(exc).lower():
                    raise
                supported = False
        if not supported:
            if exists:
                # Do not leave an orphaned, searchable copy when a user removes a source.
                try:
                    self.conn.execute("DROP TABLE words")
                except sqlite3.DatabaseError as exc:
                    raise StudioError("当前 SQLite 无法维护已有全文索引，请使用带 FTS5 的新版文件引擎") from exc
            return False
        if exists and self.conn.execute("PRAGMA user_version").fetchone()[0] >= 1:
            return True
        # Only the derived token index is repaired here. Source files, vectors and answers stay untouched.
        self.conn.execute("DELETE FROM words WHERE rowid NOT IN (SELECT id FROM parts)")
        rows = self.conn.execute(
            "SELECT p.id,f.name,p.body FROM parts p JOIN files f ON p.file=f.id "
            "WHERE NOT EXISTS (SELECT 1 FROM words WHERE rowid=p.id)"
        )
        try:
            for row in rows:
                self.check()
                self.conn.execute(
                    "INSERT INTO words(rowid,name,body) VALUES (?,?,?)",
                    (row[0], " ".join(_terms(Path(row[1]).stem)), " ".join(_terms(row[2]))),
                )
        finally:
            rows.close()
        self.conn.execute("PRAGMA user_version=1")
        return True

    def close(self) -> None:
        self.conn.close()

    def _warn(self, warning: str) -> None:
        if warning not in self.warnings and len(self.warnings) < 16:
            self.warnings.append(warning)

    def _ids(self, ids: Sequence[str]) -> list[str]:
        if not ids:
            return [r[0] for r in self.conn.execute("SELECT id FROM files ORDER BY relative")]
        result = list(dict.fromkeys(ids))
        if len(result) > MAX_DOCUMENTS or any(not re.fullmatch("[0-9a-f]{32}", x) for x in result):
            raise StudioError("文件选择无效")
        if not set(result) <= set(self._ids([])):
            raise StudioError("资料已移除，请刷新列表")
        return result

    def _delete_parts(self, file_id: str) -> None:
        if self.fts:
            self.conn.execute("DELETE FROM words WHERE rowid IN (SELECT id FROM parts WHERE file=?)", (file_id,))
        self.conn.execute("DELETE FROM parts WHERE file=?", (file_id,))
        # Generated answers may quote a removed or replaced source even without an explicit link.
        self.conn.execute("DELETE FROM answers")

    def _scan(self, paths: Sequence[Path], refresh: bool) -> dict[Path, str]:
        exclusions = {Path(row[0]) for row in self.conn.execute("SELECT path FROM excluded")}
        tools = _selected_path(self.folder.parent, self.folder.parent.lstat())
        examples = tools / self.folder.name / "examples"
        home = Path.home()
        home_info = home.stat() if home.exists() else None
        roots: set[Path] = set()
        if refresh:
            directories = [Path(row[0]) for row in self.conn.execute("SELECT path FROM roots")]
            # Old versions could register both a single file and a root at the same path.
            # Resolve this ambiguity in favor of the narrower selection.
            conflicts = set(paths).intersection(directories)
            if conflicts:
                self.conn.executemany("DELETE FROM roots WHERE path=?", [(str(path),) for path in conflicts])
                directories = [path for path in directories if path not in conflicts]
            roots = set(directories)
            paths = list(dict.fromkeys([*directories, *paths]))
        seen = set()
        selected = {}
        todo = [(path, path.parent, True) for path in reversed(paths)]
        while todo:
            self.check()
            path, base, explicit = todo.pop()
            if path in seen:
                continue
            if len(seen) >= _MAX_VISITED or len(selected) >= MAX_DOCUMENTS:
                self._warn(f"单次最多扫描 {_MAX_VISITED} 项、收录 {MAX_DOCUMENTS} 个文件。请分批处理。")
                break
            seen.add(path)
            if path in exclusions and (refresh or not explicit):
                continue
            if not explicit and (path.name.startswith((".", "~$")) or path.name.casefold() in _SKIP):
                continue
            try:
                info = _check_source(path)
                if explicit and not refresh:
                    actual = _selected_path(path, info)
                    if actual != path and actual in seen:
                        continue
                    path, base = actual, actual.parent
                    seen.add(path)
                if path.is_relative_to(tools) and not path.is_relative_to(examples):
                    if explicit:
                        self._warn("不会将智能体的配置、数据库或其他工具的内容作为来源")
                    continue
                directory = stat.S_ISDIR(info.st_mode)
                if refresh and explicit and directory != (path in roots):
                    # A previously selected file must never silently grant recursive access.
                    self.conn.execute("DELETE FROM roots WHERE path=?", (str(path),))
                    self._warn("来源类型已变化，请重新选择文件或文件夹")
                    continue
                if directory:
                    is_home = path == home or (home_info is not None and os.path.samestat(info, home_info))
                    if path == path.parent or is_home or len(path.relative_to(base).parts) > 30:
                        self._warn("请指定具体的资料文件夹，已跳过整盘、主目录或过深的目录")
                        continue
                    if path.suffix.casefold() in {".app", ".framework", ".bundle", ".photoslibrary"}:
                        self._warn("已跳过应用包或照片资料库")
                        continue
                    if explicit and not refresh:
                        self.conn.execute("INSERT OR IGNORE INTO roots VALUES(?)", (str(path),))
                    with os.scandir(path) as entries:
                        children = []
                        for entry in entries:
                            if len(children) + len(todo) + len(seen) >= _MAX_VISITED:
                                self._warn("目录过大，请分批选择子文件夹")
                                break
                            children.append(Path(entry.path))
                    todo.extend((p, base, False) for p in sorted(children, reverse=True))
                elif explicit or documents.supports(path):
                    selected[path] = str(path.relative_to(base))
                    if explicit and not refresh:
                        self.conn.execute("DELETE FROM excluded WHERE path=?", (str(path),))
                        self.conn.execute("DELETE FROM roots WHERE path=?", (str(path),))
            except (OSError, StudioError, ValueError):
                if explicit:
                    self._warn("有来源不可用、属于私密路径或为链接，已跳过")
        return selected

    def _put(self, path: Path, relative: str, ocr: bool, remaining: int, segments: int) -> tuple[int, int]:
        info = _check_source(path)
        if not stat.S_ISREG(info.st_mode):
            raise StudioError("文件类型已变更，请重新选择")
        existing = self.conn.execute("SELECT * FROM files WHERE path=?", (str(path),)).fetchone()
        # Older indexes recorded .xls as metadata only. Revisit these once on
        # refresh, preserving the file ID even when the file hasn't changed.
        legacy_xls = existing is not None and existing["kind"] == "legacy" and path.suffix.lower() == ".xls"
        new_audio = existing is not None and existing["kind"] == "unsupported" and documents._kind(path) == "audio"
        unchanged = existing is not None and not (legacy_xls or new_audio) and existing["identity"] == _identity(info)
        can_ocr = documents.supports_ocr(path) and info.st_size <= MAX_FILE
        if unchanged and (ocr is not True or not can_ocr or existing["ocr"] == _OCR_READY):
            return 0, 0
        if info.st_size <= MAX_FILE and info.st_size > remaining:
            raise StudioError("本次读取量已达 1 GiB，请分批导入")
        digest = _fingerprint(path, info, self.check)
        if can_ocr:
            result = documents.read_document(path, ocr=ocr is True, check=self.check)
        elif info.st_size <= MAX_FILE:
            result = documents.read_document(path, ocr=False, check=self.check)
        else:
            result = documents.Document("large", (), ("超过 64 MiB，只保留文件信息。",))
        if _identity(_check_source(path)) != _identity(info):
            raise StudioError("有文件在处理时发生变化，请重新刷新")
        self.check()
        pieces = list(_chunks(result.parts))
        warnings = json.dumps(result.warnings, ensure_ascii=False)
        ocr_state = _OCR_READY if can_ocr and not result.ocr_pending else 0
        if unchanged:
            previous = [tuple(row) for row in self.conn.execute(
                "SELECT location,body FROM parts WHERE file=? ORDER BY id", (existing["id"],),
            )]
            # Do not replace a better snapshot with an incomplete retry of the exact same source.
            if pieces == previous or (result.ocr_pending and not set(previous).issubset(pieces)):
                self.conn.execute(
                    "UPDATE files SET warnings=?,ocr=? WHERE id=?", (warnings, ocr_state, existing["id"]),
                )
                return info.st_size, 0
        prior = self.conn.execute("SELECT count(*) FROM parts WHERE file=?", (existing["id"],)).fetchone()[0] if existing else 0
        if len(pieces) > segments + prior:
            raise StudioError(f"资料库达到 {MAX_SEGMENTS} 段上限，请新建工具分库")
        file_id = existing["id"] if existing else uuid.uuid4().hex
        if existing:
            self._delete_parts(file_id)
        self.conn.execute(
            "INSERT OR REPLACE INTO files VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (file_id, str(path), existing["relative"] if existing else relative, path.name, result.kind, info.st_size,
             info.st_mtime_ns, digest, warnings, ocr_state, _identity(info)),
        )
        for location, value in pieces:
            self.check()
            self._add_part(file_id, path, location, value)
        return info.st_size if info.st_size <= MAX_FILE else 0, len(pieces) - prior

    def _add_part(self, file_id: str, path: Path, location: str, value: str) -> None:
        cursor = self.conn.execute(
            "INSERT INTO parts (file,location,body) VALUES(?,?,?)", (file_id, location, value),
        )
        if self.fts:
            self.conn.execute(
                "INSERT INTO words(rowid,name,body) VALUES (?,?,?)",
                (cursor.lastrowid, " ".join(_terms(path.stem)), " ".join(_terms(value))),
            )

    def _archive_indexed(self, file_id: str) -> bool:
        return self.conn.execute(
            "SELECT 1 FROM parts WHERE file=? AND location LIKE '包内 · %' LIMIT 1", (file_id,),
        ).fetchone() is not None

    def index_archive(self, file_id: str) -> None:
        """An explicit request applies to this exact version of one archive, never its folder."""
        self.warnings = []
        with self.transaction(write=True):
            row = self.selection([file_id])[0]
            path = self.source(file_id)
            if row["kind"] != "archive" or not documents.archive_supported(path.name):
                raise StudioError("请在资料库选择一份 ZIP 或 TAR 资料包。")
            if self._archive_indexed(file_id):
                return
            self.progress("读取压缩包内文本", 0, 0, path.name)
            try:
                contents = documents.archive_text(path, row["fingerprint"], self.check)
            except ValueError as exc:
                raise StudioError("无法读取包内文本。请确认文件未变更，且含未加密的普通文本资料。") from exc
            self._append_confirmed(file_id, path, row, contents)

    def index_recording(self, file_id: str, version: str) -> None:
        """Only the active, user-selected version may acquire transcript rows."""
        self.warnings = []
        with self.transaction(write=True):
            row = self.selection([file_id])[0]
            path = self.source(file_id)
            if row["kind"] != "audio":
                raise StudioError("请在资料库选择一份录音。")
            if not version or version != row["fingerprint"]:
                raise StudioError("录音已改变，请重新预览后再确认。")
            if self.conn.execute("SELECT 1 FROM parts WHERE file=? LIMIT 1", (file_id,)).fetchone():
                return
            self.progress("本机转写录音", 0, 0, path.name)
            try:
                contents = documents.recording_text(path, row["fingerprint"], self.check)
            except ValueError as exc:
                raise StudioError(str(exc)) from exc
            self._append_confirmed(file_id, path, row, contents)

    def _append_confirmed(self, file_id: str, path: Path, row: sqlite3.Row, contents: documents.Document) -> None:
        capacity = MAX_SEGMENTS - self.conn.execute("SELECT COUNT(*) FROM parts").fetchone()[0]
        for offset, (location, value) in enumerate(_chunks(contents.parts)):
            self.check()
            if offset >= capacity:
                raise StudioError("资料片段过多，请新建文件助手分批处理。")
            self._add_part(file_id, path, location, value)
        for warning in contents.warnings:
            self._warn(warning)
        if contents.warnings:
            warnings = json.loads(row["warnings"])
            merged = list(dict.fromkeys([*warnings, *contents.warnings]))
            self.conn.execute(
                "UPDATE files SET warnings=? WHERE id=?", (json.dumps(merged, ensure_ascii=False), file_id),
            )
        self.embed()
        self.check()
        self.source(file_id)

    def embed(self, rebuild: bool = False) -> None:
        if not self.vectors.enabled:
            self._warn(self.vectors.reason)
            return
        if rebuild:
            self.conn.execute("UPDATE parts SET vector=NULL, model=NULL")
        missing = "SELECT count(*) FROM parts WHERE vector IS NULL OR model IS NOT ?"
        total = self.conn.execute(missing, (MODEL_ID,)).fetchone()[0]
        done = 0
        while done < total:
            self.check()
            rows = self.conn.execute(
                "SELECT p.id, f.name, p.location, p.body FROM parts p INNER JOIN files f ON f.id=p.file "
                "WHERE p.vector IS NULL OR p.model IS NOT ? ORDER BY p.id LIMIT 8", (MODEL_ID,),
            ).fetchall()
            if not rows:
                break
            self.progress("生成本地向量", done, total, rows[0]["name"])
            try:
                vectors = self.vectors.encode([f"{r['name'][:64]}\n{r['body']}" for r in rows])
            except ValueError:
                if rebuild:
                    raise StudioError("向量生成失败，原索引保持不变") from None
                self._warn(self.vectors.reason)
                return
            self.conn.executemany(
                "UPDATE parts SET vector=?, model=? WHERE id=?",
                [(v, MODEL_ID, row["id"]) for row, v in zip(rows, vectors, strict=True)],
            )
            done += len(rows)
        self.check()

    def ingest(self, paths: Sequence[Path], *, ocr: bool, refresh: bool = False) -> None:
        self.warnings = []
        self.progress("扫描本机资料", 0, 0, "")
        with self.transaction(write=True):
            originals = {Path(row["path"]): row for row in self.conn.execute("SELECT id,path FROM files")}
            entries = self._scan(list(originals) if refresh else paths, refresh)
            remaining = MAX_BATCH
            review = originals.keys() if refresh else originals.keys() & set(paths)
            for path in review:
                if path in entries:
                    continue
                self.check()
                try:
                    if stat.S_ISREG(_check_source(path).st_mode):
                        continue
                except (OSError, StudioError):
                    pass
                self._delete_parts(originals[path]["id"])
                self.conn.execute("DELETE FROM files WHERE id=?", (originals[path]["id"],))
                self._warn("不再可读的资料已从本工具移除")
            capacity = MAX_SEGMENTS - self.conn.execute("SELECT count(*) FROM parts").fetchone()[0]
            count = self.conn.execute("SELECT count(*) FROM files").fetchone()[0]
            for number, (path, relative) in enumerate(entries.items(), 1):
                self.check()
                if path not in originals and count >= MAX_DOCUMENTS:
                    self._warn("文件数量已达上限，请分库导入")
                    continue
                self.progress("读取本机文件", number, len(entries), path.name)
                try:
                    size, chunks = self._put(path, relative, ocr, remaining, capacity)
                    remaining -= size
                    capacity -= chunks
                    if path not in originals:
                        count += 1
                except StudioError as error:
                    if isinstance(error, Cancelled):
                        raise
                    self._warn(str(error))
                except OSError:
                    self._warn("部分文件读取失败，已跳过")
            self.embed()
            self.check()

    def remove(self, file_id: str) -> None:
        with self.transaction(write=True):
            row = self.conn.execute("SELECT path FROM files WHERE id=?", (file_id,)).fetchone()
            if not row:
                raise StudioError("找不到这份资料")
            self.conn.execute("INSERT OR IGNORE INTO excluded VALUES(?)", (row[0],))
            self._delete_parts(file_id)
            self.conn.execute("DELETE FROM files WHERE id=?", (file_id,))
        self.warnings = ["已移除本工具中的资料和引用记录，原文件保留。"]

    def files(self) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT f.id, f.name, f.relative, f.kind, f.size, f.stamp, f.warnings, count(p.id) AS total,"
            "sum(CASE WHEN p.vector IS NOT NULL AND p.model = ? THEN 1 ELSE 0 END) AS embedded "
            "FROM files f LEFT JOIN parts p ON p.file=f.id GROUP BY f.id ORDER BY f.relative COLLATE NOCASE",
            (MODEL_ID,),
        )
        return [
            {
                "id": row["id"], "name": row["name"], "relative": row["relative"], "kind": row["kind"],
                "size": row["size"], "modified": row["stamp"] // 1_000_000, "segments": row["total"],
                "warnings": json.loads(row["warnings"]), "indexed": row["total"] > 0, "vectors": row["embedded"],
            } for row in rows
        ]

    def source(self, file_id: str) -> Path:
        row = self.conn.execute("SELECT path,identity FROM files WHERE id=?", (file_id,)).fetchone()
        if not row:
            raise StudioError("找不到这份资料")
        path = Path(row["path"])
        try:
            if _identity(_check_source(path)) == row["identity"]:
                return path
        except (OSError, StudioError):
            pass
        raise StudioError("原件已更新或不可用，请刷新资料库")

    def preview(self, file_id: str, segment: int = 0) -> dict[str, Any]:
        self.source(file_id)
        file = self.conn.execute("SELECT name,kind,fingerprint FROM files WHERE id=?", (file_id,)).fetchone()
        first = 0
        earlier = False
        if segment:
            hit = self.conn.execute("SELECT id FROM parts WHERE file=? AND id=?", (file_id, segment)).fetchone()
            if not hit:
                raise StudioError("原引用已更新，请重新查询")
            first = max(0, segment - 12)
            earlier = bool(self.conn.execute("SELECT 1 FROM parts WHERE file=? AND id<? LIMIT 1", (file_id, first)).fetchone())
        rows = self.conn.execute(
            "SELECT id,location,body AS text FROM parts WHERE file=? AND id>=? ORDER BY id LIMIT 121",
            (file_id, first),
        ).fetchall()
        return {
            "name": file["name"], "kind": file["kind"], "parts": [dict(row) for row in rows[:120]],
            "truncated": earlier or len(rows) > 120,
            **({"recordingVersion": file["fingerprint"]} if file["kind"] == "audio" else {}),
            "archiveText": self._archive_indexed(file_id) if file["kind"] == "archive"
            and documents.archive_supported(file["name"]) else None,
        }

    def selection(self, ids: Sequence[str]) -> list[sqlite3.Row]:
        """Require current, still authorized sources before generating or exporting analysis."""
        selected = set(self._ids(ids))
        if not selected:
            raise StudioError("请先导入资料或试用示例文件")
        rows = []
        for row in self.conn.execute("SELECT * FROM files ORDER BY relative COLLATE NOCASE"):
            if row["id"] not in selected:
                continue
            self.check()
            try:
                if _identity(_check_source(Path(row["path"]))) != row["identity"]:
                    raise StudioError("原件已变化，请先刷新资料库")
            except (OSError, StudioError):
                self._warn("有来源已变化或不可用，未引用。请刷新资料库。")
                if ids:
                    raise StudioError("所选资料有变动，请先刷新资料库") from None
                continue
            rows.append(row)
        if not rows or (ids and len(rows) != len(selected)):
            raise StudioError("原件发生变化或不可用，请先刷新资料库")
        if ids:
            positions = {key: i for i, key in enumerate(ids)}
            rows.sort(key=lambda row: positions[row["id"]])
        return rows

    def sections(self, file_id: str, limit: int = 2000) -> list[Evidence]:
        return [_evidence(row) for row in self.conn.execute(
            "SELECT p.id,p.file,f.name,p.location,p.body FROM parts p JOIN files f ON f.id=p.file "
            "WHERE p.file=? ORDER BY p.id LIMIT ?", (file_id, limit),
        )]

    def _lexical(self, terms: list[str], allowed: set[str]) -> list[int]:
        if not terms:
            return []
        if self.fts:
            match = _quoted_terms(terms[:96])
            if match:
                rows = self.conn.execute(
                    "SELECT w.rowid,p.file FROM words w JOIN parts p ON p.id=w.rowid "
                    "WHERE words MATCH ? ORDER BY bm25(words,2,1)", (match,),
                )
                result = []
                for key, doc in rows:
                    self.check()
                    if doc in allowed:
                        result.append(key)
                        if len(result) == 100:
                            break
                return result
        ranked = []
        wanted = set(terms)
        query = "SELECT parts.id, file, body, name FROM parts JOIN files ON files.id=parts.file"
        for item in self.conn.execute(query):
            self.check()
            if item[1] in allowed:
                count = len(wanted.intersection(_terms(item[2] + " " + Path(item[3]).stem)))
                if count:
                    ranked.append((count, item[0]))
        return [key for _, key in sorted(ranked, reverse=True)[:100]]

    def search(self, question: str, ids: Sequence[str] = (), limit: int = 7) -> tuple[list[Evidence], bool]:
        """Fuse BM25 and exact full-precision cosine rankings, preferring diverse original sources."""
        self.progress("检索资料", 0, 0, "")
        selected = self.selection(ids)
        allowed = {r["id"] for r in selected}
        terms = _SearchTerms(question)
        lexical = self._lexical(terms.lookup, allowed)
        vector_scores = {}
        if self.vectors.enabled and self.conn.execute(
            "SELECT 1 FROM parts WHERE model=? AND vector IS NOT NULL LIMIT 1", (MODEL_ID,),
        ).fetchone():
            try:
                rows = self.conn.execute(
                    "SELECT id, file, vector FROM parts WHERE model=? AND vector IS NOT NULL", (MODEL_ID,),
                )
                vector_scores = self.vectors.similarities(
                    question, ((r["id"], r["vector"]) for r in rows if r["file"] in allowed), self.check,
                )
            except (ValueError, ImportError):
                self._warn("向量检索未就绪，已使用关键词检索")
        semantic = sorted(vector_scores, key=vector_scores.get, reverse=True)[:100]
        ranks = {}
        for group, weight in ((lexical, 1.0), (semantic, 1.25)):
            for index, key in enumerate(group):
                ranks[key] = ranks.get(key, 0) + weight / (10 + index)
        hits = []
        cutoff = _semantic_cutoff(vector_scores, semantic)
        for key in ranks:
            self.check()
            row = self.conn.execute(
                "SELECT p.id,p.file,p.body,p.location,f.name FROM parts p JOIN files f ON f.id=p.file WHERE p.id=?",
                (key,),
            ).fetchone()
            if row is None or row["file"] not in allowed:
                raise StudioError(_CHANGED)
            words = set(_terms(Path(row["name"]).stem + " " + row["body"]))
            similarity = vector_scores.get(key, 0)
            support = terms.support(words, similarity)
            if support is None or (not support and similarity < cutoff):
                continue
            score = ranks[key] + support + similarity * 0.72
            hits.append(_evidence(row, score))
        results = []
        counts: dict[str, int] = {}
        seen = set()
        for hit in sorted(hits, key=lambda item: (-item.score, item.segment_id)):
            if hit.text in seen or counts.get(hit.file_id, 0) >= 4:
                continue
            seen.add(hit.text)
            counts[hit.file_id] = counts.get(hit.file_id, 0) + 1
            results.append(hit)
            if len(results) >= limit:
                break
        return results, bool(vector_scores)

    def _verify_answer(self, answer: dict[str, Any], checked: dict[str, str]) -> None:
        """A file ID can outlive its old segments. Verify both before publishing any text."""
        versions = dict(answer.get("_versions", {}))
        for citation in answer["citations"]:
            file_id = citation["fileId"]
            row = self.conn.execute(
                "SELECT p.location,p.body,f.name FROM parts p JOIN files f ON p.file=f.id "
                "WHERE p.file=? AND p.id=?", (file_id, citation["segmentId"]),
            ).fetchone()
            if (not row or row["location"] != citation["location"] or row["name"] != citation["name"]
                    or row["body"][:280] != citation["excerpt"]):
                raise StudioError(_CHANGED)
            versions.setdefault(file_id, "")
        for file_id, expected in versions.items():
            if file_id not in checked:
                self.check()
                row = self.conn.execute("SELECT path,identity FROM files WHERE id=?", (file_id,)).fetchone()
                checked[file_id] = ""
                try:
                    if row and _identity(_check_source(Path(row["path"]))) == row["identity"]:
                        checked[file_id] = row["identity"]
                except (OSError, StudioError):
                    pass
            if not checked[file_id] or (expected and checked[file_id] != expected):
                raise StudioError(_CHANGED)

    def save_answer(
        self, question: str, text: str, sources: list[Evidence], mode: str, warnings: Sequence[str] = (),
        *, records: Sequence[sqlite3.Row] = (),
    ) -> dict[str, Any]:
        self.check()
        if len(text) > 60000:
            self._warn("结果超过显示上限，仅保留前 60000 字，请缩小处理范围")
        answer = {
            "id": uuid.uuid4().hex, "question": question, "text": text[:60000],
            "citations": [hit.citation() for hit in sources[:24]], "mode": mode,
            "created": time.time_ns() // 1_000_000,
            "warnings": list(dict.fromkeys([*self.warnings, *warnings])),
        }
        # Catalogs, classifications and duplicate reports also depend on selected files,
        # even though those reports do not display individual text citations.
        stored = {**answer, "_versions": {row["id"]: row["identity"] for row in records}}
        with self.transaction(write=True):
            self._verify_answer(stored, {})
            self.check()
            self.conn.execute(
                "INSERT INTO answers VALUES (?,?,?)",
                (answer["id"], answer["created"], json.dumps(stored, ensure_ascii=False)),
            )
            self.conn.execute(
                "DELETE FROM answers WHERE rowid NOT IN (SELECT rowid FROM answers ORDER BY rowid DESC LIMIT 24)",
            )
        return answer

    def messages(self) -> list[dict[str, Any]]:
        messages = []
        checked: dict[str, str] = {}
        with self.transaction():
            for row in self.conn.execute("SELECT data FROM answers ORDER BY rowid"):
                answer = json.loads(row[0])
                try:
                    self._verify_answer(answer, checked)
                except Cancelled:
                    raise
                except StudioError:
                    self._warn("已隐藏来源发生变化的记录，请刷新资料库。")
                    continue
                answer.pop("_versions", None)
                messages.append(answer)
        return messages

    def result(self, result_id: str) -> dict[str, Any]:
        with self.transaction():
            row = self.conn.execute("SELECT data FROM answers WHERE id=?", (result_id,)).fetchone()
            if not row:
                raise StudioError("记录已过期或已清理")
            answer = json.loads(row[0])
            self._verify_answer(answer, {})
            answer.pop("_versions", None)
            return answer
