# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Opt in per version of a local data archive; nothing is extracted onto the filesystem."""

from __future__ import annotations

import hashlib
import io
import stat
import tarfile
import zipfile
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from jiuwenswarm.channels.desktop.electron import jiuwendive_documents as docs
from jiuwenswarm.channels.desktop.electron import jiuwendive_library as library
from jiuwenswarm.channels.desktop.electron.jiuwendive_library import Cancelled, Library, StudioError

pytestmark = pytest.mark.unit

_SAMPLE = {"项目/报销政策.txt": "出差交通补贴限额为千八百元。".encode(), "notes.md": b"MAJESTICULIP 500", "code.py": b"total = 90"}


@pytest.fixture
def db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Library]:
    home = tmp_path / "home"
    home.mkdir()
    for key in ("HOME", "USERPROFILE", "LOCALAPPDATA"):
        monkeypatch.setenv(key, str(home))
    folder = home / "file-tools" / ("a" * 32)
    folder.mkdir(parents=True)
    reader = Library(folder, SimpleNamespace(enabled=False, reason="offline"), Mock(), Mock())
    try:
        yield reader
    finally:
        reader.close()


def _make(path: Path, files: dict[str, bytes]) -> Path:
    if path.suffix == ".zip":
        with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
            for name, body in files.items():
                bundle.writestr(name, body)
    else:
        with tarfile.open(path, "w" if path.suffix == ".tar" else "w:gz") as bundle:
            for name, body in files.items():
                info = tarfile.TarInfo(name)
                info.size = len(body)
                bundle.addfile(info, io.BytesIO(body))
    return path


def _read(path: Path) -> docs.Document:
    return docs.archive_text(path, hashlib.sha256(path.read_bytes()).hexdigest(), lambda: None)


def _add(db: Library, path: Path) -> str:
    db.ingest([path], ocr=False)
    return db.conn.execute("SELECT id FROM files WHERE path=?", (str(path),)).fetchone()[0]


@pytest.mark.parametrize("ext", [".zip", ".tar", ".tgz", ".tar.gz"])
def test_explicit_content_search_and_no_disk_extraction(db: Library, tmp_path: Path, ext: str) -> None:
    path = _make(tmp_path / ("资料" + ext), _SAMPLE)
    file = _add(db, path)
    original = path.read_bytes()
    preview = db.preview(file)
    assert preview["archiveText"] is False
    assert not any("MAJESTICULIP" in row["text"] for row in preview["parts"])
    assert not db.search("MAJESTICULIP")[0]
    db.index_archive(file)
    assert db.preview(file)["archiveText"] is True
    values = list(db.preview(file)["parts"])
    assert len([v for v in values if v["location"].startswith("包内 · ")]) == 3
    hits, _ = db.search("MAJESTICULIP")
    assert hits[0].file_id == file and "notes.md" in hits[0].location
    assert db.search("出差交通补贴")[0][0].text == _SAMPLE["项目/报销政策.txt"].decode()
    db.index_archive(file)
    assert db.preview(file)["parts"] == values
    db.ingest([path], ocr=False)
    assert db.preview(file)["parts"] == values
    db.remove(file)
    with pytest.raises(StudioError, match="导入"):
        db.search("MAJESTICULIP")
    assert db.conn.execute("SELECT COUNT(*) FROM parts").fetchone()[0] == 0
    assert path.read_bytes() == original and not (tmp_path / "项目").exists()
    assert not (tmp_path / "notes.md").exists()


def test_read_only_current_bytes_and_scope_to_one_version(db: Library, tmp_path: Path) -> None:
    path = _make(tmp_path / "资料.zip", _SAMPLE)
    file = _add(db, path)
    other = _add(db, _make(tmp_path / "others.zip", _SAMPLE))
    old = hashlib.sha256(path.read_bytes()).hexdigest()
    db.index_archive(file)
    assert db.preview(other)["archiveText"] is False
    _make(path, {"change.txt": b"WINTERHAWK 67"})
    with pytest.raises(ValueError, match="改变"):
        docs.archive_text(path, old, Mock())
    with pytest.raises(StudioError):
        db.index_archive(file)
    current = _add(db, path)
    assert db.preview(current)["archiveText"] is False
    assert not db.search("WINTERHAWK")[0] and not db.search("MAJESTICULIP")[0]
    db.index_archive(current)
    assert "67" in db.search("WINTERHAWK")[0][0].text
    path.unlink()
    with pytest.raises(StudioError):
        db.index_archive(current)


@pytest.mark.parametrize("ext", [".zip", ".tgz"])
def test_binary_private_hidden_oversize_nested_and_masked(tmp_path: Path, ext: str) -> None:
    path = _make(tmp_path / ("资料" + ext), {
        "hidden/.env.dev": b"NO-CONTENT",
        ".folder/file.txt": b"NO-CONTENT",
        "bin.txt": b"X\0NO-CONTENT",
        "script.txt": b"MZNO-CONTENT",
        "bytes.csv": b"\x7fELFNO-CONTENT",
        "__MACOSX/test.md": b"NO-CONTENT",
        "sub.zip": b"NO-CONTENT",
        "node_modules/a.json": b"NO-CONTENT",
        "nested.md": b"PK\x03\x04NO-CONTENT",
        "long.txt": b"Z" * (1024 * 1024 + 1),
        "data.csv": "名称,金额\n纸张,10".encode("gb18030"),
        "rules.txt": "文具采购".encode("utf-16"),
        "doc.md": b"notes\n-----BEGIN PRIVATE KEY-----\nNO-CONTENT\n-----END PRIVATE KEY-----\n",
    })
    read = _read(path)
    texts = "\n".join(part.text for part in read.parts)
    assert all(term in texts for term in ("纸张", "文具采购", "notes"))
    assert "NO-CONTENT" not in texts and "ZZZZ" not in texts and read.warnings


@pytest.mark.parametrize("ext", [".zip", ".tar"])
@pytest.mark.parametrize("danger", ["../outside.txt", "C:/path.txt", r"dir\slash.md", "/etc/sample.txt", "NOTES.MD"])
def test_invalid_member_rejects_entire_read(tmp_path: Path, danger: str, ext: str) -> None:
    archive = _make(tmp_path / ("unsafe" + ext), {**_SAMPLE, danger: b"unsafe"})
    with pytest.raises(ValueError):
        _read(archive)
    assert not (tmp_path / "outside.txt").exists()


def test_no_links_or_special_entries(tmp_path: Path) -> None:
    archive = tmp_path / "link.zip"
    with zipfile.ZipFile(archive, "w") as f:
        f.writestr("readme.txt", "safe")
        symlink = zipfile.ZipInfo("bad.txt")
        symlink.external_attr = (stat.S_IFLNK | 0o777) << 16
        f.writestr(symlink, "../outside.txt")
    with pytest.raises(ValueError):
        _read(archive)
    archive = tmp_path / "link.tar"
    with tarfile.open(archive, "w") as f:
        link = tarfile.TarInfo("link")
        link.type = tarfile.SYMTYPE
        link.linkname = "outside"
        f.addfile(link)
    with pytest.raises(ValueError):
        _read(archive)


def test_archive_limit_and_empty_or_unsupported_types(db: Library, tmp_path: Path) -> None:
    path = tmp_path / "only.png"
    path.write_bytes(b"not an archive")
    with pytest.raises(StudioError):
        db.index_archive(_add(db, path))
    bad = _make(tmp_path / "empty.zip", {"pictures/x.png": b"PNG"})
    file = _add(db, bad)
    with pytest.raises(StudioError):
        db.index_archive(file)
    assert not db.preview(file)["archiveText"]
    archive = _make(tmp_path / "long.zip", {f"{i}.txt": b"ok" for i in range(140)})
    doc = _read(archive)
    assert len(doc.parts) == 128 and doc.warnings


@pytest.mark.parametrize("mode", ["cancel", "changed", "capacity"])
def test_partial_inserts_rollback(db: Library, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str) -> None:
    path = _make(tmp_path / "test.zip", _SAMPLE)
    file = _add(db, path)
    before = db.preview(file)["parts"]
    with monkeypatch.context() as scoped:
        _rollback_probe(scoped, db, before, file, path, mode)
    assert not db._archive_indexed(file)
    assert db.conn.execute("SELECT COUNT(*) FROM parts").fetchone()[0] == len(before)
    if mode != "changed":
        assert db.preview(file)["parts"] == before and not db.search("MAJESTICULIP")[0]
        db.index_archive(file)
        assert db.preview(file)["archiveText"] is True


def _rollback_probe(monkeypatch: pytest.MonkeyPatch, db: Library, before: list, file: str, path: Path, mode: str) -> None:
    if mode == "capacity":
        monkeypatch.setattr(library, "MAX_SEGMENTS", len(before) + 1)
    elif mode == "cancel":
        def cancel() -> None:
            assert db._archive_indexed(file)
            raise Cancelled()
        monkeypatch.setattr(db, "embed", cancel)
    else:
        monkeypatch.setattr(db, "embed", lambda: path.write_bytes(b"changed"))
    with pytest.raises(Cancelled if mode == "cancel" else StudioError):
        db.index_archive(file)
