# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Bundle exports using disposable indexes, synthetic local documents and no model or desktop access."""

from __future__ import annotations

import hashlib
import io
import os
import stat
import unicodedata
import zipfile
from collections.abc import Iterator
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from jiuwenswarm.channels.desktop.electron import jiuwendive_bundles as bundles
from jiuwenswarm.channels.desktop.electron.jiuwendive_library import Cancelled, Library, StudioError

pytestmark = pytest.mark.unit


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Library]:
    folder = tmp_path / "file-tools" / ("a" * 32)
    folder.mkdir(parents=True)
    home = tmp_path / "account"
    home.mkdir()
    for key in ("HOME", "USERPROFILE", "LOCALAPPDATA"):
        monkeypatch.setenv(key, str(home))
    vectors = SimpleNamespace(enabled=False, reason="offline")
    db = Library(folder, vectors, Mock(), Mock())
    try:
        yield db
    finally:
        db.close()


def _add(db: Library, path: Path, data: str | bytes = "本地资料") -> str:
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_bytes(data.encode() if isinstance(data, str) else data)
    db.ingest([path], ocr=False)
    return db.conn.execute("SELECT id FROM files WHERE path=?", (str(path),)).fetchone()[0]


def _assert_clean(path: Path) -> None:
    assert not path.exists()
    assert not list(path.parent.glob(".jiuwendive-*.part"))


def test_complete_bundle_groups_untouched_originals_and_indexed_text(library: Library, tmp_path: Path) -> None:
    sources = {
        tmp_path / "one" / "周报.md": "# 第一周\n周一会议。\n",
        tmp_path / "two" / "周报.md": "# 第二周\n本周外出。\n",
        tmp_path / "cost.csv": "日期,费用\n周二,90\n",
    }
    for path, text in sources.items():
        _add(library, path, text)
    before = {path: (path.stat().st_mtime_ns, path.read_bytes()) for path in sources}
    library.progress.reset_mock()
    target = tmp_path / "本月资料.zip"
    assert bundles.export_bundle(library, [], target, originals=True) == target.name
    with zipfile.ZipFile(target) as archive:
        assert not archive.testzip()
        names = archive.namelist()
        manifest = archive.read("清单.txt").decode()
        originals = [name for name in names if name.startswith("原件/")]
        texts = [name for name in names if name.startswith("文本/")]
        assert len(names) == 7 and len(originals) == len(texts) == 3
        assert {archive.read(item) for item in originals} == {text.encode() for text in sources.values()}
        assert {PurePosixPath(name).parts[1] for name in originals} == {"表格", "文本资料"}
        assert all(item in manifest for item in [*originals, *texts])
        assert all(hashlib.sha256(text.encode()).hexdigest() in manifest for text in sources.values())
        assert str(tmp_path) not in manifest and "library.sqlite3" not in manifest
        assert all(archive.read(item).decode().strip() for item in texts)
        assert all((item.external_attr >> 16) == stat.S_IFREG | 0o600 for item in archive.infolist())
    assert {path: (path.stat().st_mtime_ns, path.read_bytes()) for path in sources} == before
    if os.name != "nt":
        assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert library.progress.call_args.args[1:3] == (3, 3)
    assert all(str(tmp_path) not in str(call) for call in library.progress.call_args_list)
    assert library.check.call_count > 3


def test_selection_is_in_order_and_does_not_include_other_tool_data(library: Library, tmp_path: Path) -> None:
    first = _add(library, tmp_path / "a.txt", "first")
    second = _add(library, tmp_path / "b.txt", "second")
    _add(library, tmp_path / "private.txt", "should not travel")
    target = tmp_path / "pair.ZIP"
    bundles.export_bundle(library, [second, first], target, originals=True)
    with zipfile.ZipFile(target) as archive:
        assert archive.read("原件/文本资料/0001-b.txt") == b"second"
        assert archive.read("原件/文本资料/0002-a.txt") == b"first"
        assert all(b"should not travel" not in archive.read(item) for item in archive.namelist())
    sibling = library.folder.parent / ("b" * 32)
    sibling.mkdir()
    other = Library(sibling, library.vectors, Mock(), Mock())
    try:
        foreign = _add(other, tmp_path / "foreign.md", "other-tool")
        refused = tmp_path / "mixed.zip"
        with pytest.raises(StudioError):
            bundles.export_bundle(library, [first, foreign], refused, originals=True)
        _assert_clean(refused)
    finally:
        other.close()


def test_examples_are_authorized_sources_but_never_destinations(library: Library, tmp_path: Path) -> None:
    examples = library.folder / "examples"
    _add(library, examples / "说明.md", "示例文档")
    target = tmp_path / "示例.zip"
    bundles.export_bundle(library, [], target, originals=True)
    with zipfile.ZipFile(target) as archive:
        assert archive.read("原件/文本资料/0001-说明.md").decode() == "示例文档"
    with pytest.raises(StudioError):
        bundles.export_bundle(library, [], examples / "output.zip", originals=True)


@pytest.mark.parametrize("ids", [[], [""], ["x" * 32], ["1" * 32], [None], [1], None])
def test_empty_or_invalid_selections_are_not_published(library: Library, tmp_path: Path, ids: object) -> None:
    target = tmp_path / "invalid.zip"
    with pytest.raises(StudioError):
        bundles.export_bundle(library, ids, target, originals=True)
    _assert_clean(target)


def test_text_only_entries_for_scripts_secrets_and_unknown_formats(library: Library, tmp_path: Path) -> None:
    files = {
        "unknown.bin": b"\x00\xfeUNSUPPORTED", "program.exe": b"MZ\x00PAYLOAD", "note.txt": b"#!/bin/false\n",
        "script.py": "print('example')", "script.cmd": "@echo example", "unsafe.csv": "name,value\na,=TEST()\n",
        "worksheet.xlsm": b"not a workbook", "document.html": "<p>readable</p>",
        "redacted.txt": "api_key = secretVALUEdoNotCopy", "nonscript.txt": b"\x7fELF\x00fake",
    }
    for name, data in files.items():
        _add(library, tmp_path / name, data)
    target = tmp_path / "metadata.zip"
    bundles.export_bundle(library, [], target, originals=True)
    with zipfile.ZipFile(target) as archive:
        assert len(archive.namelist()) == len(files) + 1
        assert all(name.endswith(".txt") for name in archive.namelist())
        assert not any(name.startswith("原件/") for name in archive.namelist())
        all_text = "\n".join(archive.read(name).decode() for name in archive.namelist())
        assert "secretVALUEdoNotCopy" not in all_text
        assert "UNSUPPORTED" not in all_text and "PAYLOAD" not in all_text
        assert "仅含文本" in all_text and "print('example')" in all_text


@pytest.mark.skipif(os.name == "nt", reason="Windows does not use POSIX executable mode bits.")
def test_executable_permission_blocks_source_copy_even_with_a_text_extension(library: Library, tmp_path: Path) -> None:
    path = tmp_path / "executable.txt"
    path.write_text("example", encoding="utf-8")
    path.chmod(0o700)
    library.ingest([path], ocr=False)
    target = tmp_path / "result.zip"
    bundles.export_bundle(library, [], target, originals=True)
    with zipfile.ZipFile(target) as archive:
        assert not any(name.startswith("原件/") for name in archive.namelist())
    assert stat.S_IMODE(path.stat().st_mode) == 0o700


def test_all_index_sections_are_preserved_beyond_preview_limit(library: Library, tmp_path: Path) -> None:
    file_id = _add(library, tmp_path / "long.txt")
    with library.conn:
        library.conn.executemany(
            "INSERT INTO parts(file,location,body) VALUES(?,?,?)",
            [(file_id, f"line {i}", f"section-{i}") for i in range(2100)],
        )
    target = tmp_path / "long.zip"
    bundles.export_bundle(library, [], target, originals=True)
    with zipfile.ZipFile(target) as archive:
        text = archive.read("文本/0001-long.txt").decode()
        assert "section-2099" in text and "line 2099" in text


@pytest.mark.parametrize("name", [
    r"..\..\bad:name?.txt", "\x00\u202eexe.txt", "A／B：C.txt", " . ", "-hidden", "😀" * 100,
])
def test_portable_component_removes_traversal_and_display_controls(name: str) -> None:
    label = bundles._label(name)
    assert 0 < len(label.encode()) <= 132 and label.isprintable()
    assert ".." not in label and not bundles._UNSAFE_NAME.search(label)
    assert not label.startswith((".", "-", " "))


@pytest.mark.skipif(os.name == "nt", reason="Use POSIX names that would be illegal on Windows.")
def test_reserved_names_normalization_and_collisions_cannot_escape_the_zip(library: Library, tmp_path: Path) -> None:
    for index, name in enumerate(["CON.txt", "Ａ.txt", "a.txt", "a\\b.txt", "a:b.txt", "a?b.txt", "x\u202e.txt"]):
        _add(library, tmp_path / str(index) / name)
    target = tmp_path / "all.zip"
    bundles.export_bundle(library, [], target, originals=True)
    with zipfile.ZipFile(target) as archive:
        names = archive.namelist()
        assert len(names) == len({unicodedata.normalize("NFKC", name).casefold() for name in names}) == 15
        for name in names:
            assert not PurePosixPath(name).is_absolute()
            for part in PurePosixPath(name).parts:
                assert not bundles._DEVICE.match(part) and not bundles._UNSAFE_NAME.search(part)
                assert part not in {".", ".."}


@pytest.mark.parametrize("changed", ["missing", "size", "replaced", "digest", "other-text-only"])
@pytest.mark.parametrize("explicit", [False, True])
def test_changed_or_missing_selected_sources_abort_instead_of_silently_omitting(
    library: Library, tmp_path: Path, changed: str, explicit: bool,
) -> None:
    good = _add(library, tmp_path / "first.txt")
    path = tmp_path / ("source.unsupported" if changed == "other-text-only" else "source.txt")
    source = _add(library, path, "abc")
    if changed == "missing":
        path.unlink()
    elif changed == "size":
        path.write_bytes(b"different")
    elif changed == "replaced":
        new = tmp_path / "new.txt"
        new.write_bytes(b"abc")
        os.replace(new, path)
    else:
        # Force identical metadata in the index. The independent SHA-256 check must still detect a change.
        path.write_bytes(b"xyz")
        info = path.stat()
        with library.conn:
            library.conn.execute(
                "UPDATE files SET identity=?,stamp=? WHERE id=?", (bundles._identity(info), info.st_mtime_ns, source),
            )
    target = tmp_path / "out.zip"
    with pytest.raises(StudioError, match="刷新"):
        bundles.export_bundle(library, [good, source] if explicit else [], target, originals=True)
    _assert_clean(target)


@pytest.mark.skipif(os.name == "nt", reason="Link creation may require administrator privileges on Windows.")
@pytest.mark.parametrize("kind", ["source", "folder", "hardlink", "target", "target-folder"])
def test_links_are_never_followed(library: Library, tmp_path: Path, kind: str) -> None:
    original = tmp_path / "source" / "a.txt"
    _add(library, original)
    foreign = tmp_path / "foreign"
    foreign.mkdir()
    protected = foreign / "data.txt"
    protected.write_bytes(b"keep")
    target = tmp_path / "out.zip"
    if kind == "source":
        original.unlink()
        original.symlink_to(protected)
    elif kind == "folder":
        original.parent.rename(tmp_path / "moved")
        original.parent.symlink_to(foreign, target_is_directory=True)
    elif kind == "hardlink":
        os.link(original, tmp_path / "alias")
    elif kind == "target":
        target.symlink_to(protected)
    else:
        link = tmp_path / "link"
        link.symlink_to(foreign, target_is_directory=True)
        target = link / "out.zip"
    with pytest.raises(StudioError):
        bundles.export_bundle(library, [], target, originals=True)
    assert protected.read_bytes() == b"keep"
    assert not (foreign / "out.zip").exists()
    assert not list(tmp_path.glob(".jiuwendive-*.part"))



@pytest.mark.parametrize("name", [
    "out.txt", "CON.zip", "nul.ZIP", "bad:backup.zip", ".hidden.zip", "a\u202e.zip", "x?.zip", "x\\y.zip",
    "missing/target.zip", "nested/../export.zip",
])
def test_nonportable_and_invalid_destination_is_rejected(library: Library, tmp_path: Path, name: str) -> None:
    _add(library, tmp_path / "source.txt")
    (tmp_path / "nested").mkdir()
    target = tmp_path / name
    with pytest.raises(StudioError):
        bundles.export_bundle(library, [], target, originals=True)
    assert not list(tmp_path.rglob("*.zip"))


def test_private_tool_and_sibling_indexes_are_not_output_locations(library: Library, tmp_path: Path) -> None:
    _add(library, tmp_path / "source.txt")
    root = library.folder.parent
    sibling = root / ("c" * 32)
    sibling.mkdir()
    before = (library.folder / "library.sqlite3").read_bytes()
    for target in [
        Path("relative.zip"), library.folder / "output.zip", root / "output.zip", sibling / "output.zip",
    ]:
        with pytest.raises(StudioError):
            bundles.export_bundle(library, [], target, originals=True)
    assert (library.folder / "library.sqlite3").read_bytes() == before
    assert not list(root.rglob("*.zip"))


@pytest.mark.parametrize("timing", ["before", "during", "after"])
def test_an_existing_or_concurrently_created_destination_is_never_replaced(
    library: Library, tmp_path: Path, timing: str,
) -> None:
    _add(library, tmp_path / "a.txt")
    target = tmp_path / "output.zip"

    def progress(_stage: str, done: int, total: int, _detail: str) -> None:
        if (timing == "during" and done == 0) or (timing == "after" and done == total):
            target.write_bytes(b"other owner")

    if timing == "before":
        target.write_bytes(b"other owner")
    library.progress = progress
    with pytest.raises(StudioError, match="覆盖"):
        bundles.export_bundle(library, [], target, originals=True)
    assert target.read_bytes() == b"other owner"
    assert not list(tmp_path.glob(".jiuwendive-*.part"))


@pytest.mark.parametrize("stage", ["source", "text", "bundle"])
def test_budget_failures_remove_partial_artifacts(
    library: Library, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stage: str,
) -> None:
    _add(library, tmp_path / "example.txt", "data")
    variable = {"source": "MAX_FILE", "text": "_MAX_TEXT", "bundle": "_MAX_BUNDLE"}[stage]
    monkeypatch.setattr(bundles, variable, 3 if stage == "source" else 10)
    target = tmp_path / "too-large.zip"
    with pytest.raises(StudioError, match="上限"):
        bundles.export_bundle(library, [], target, originals=True)
    _assert_clean(target)


@pytest.mark.parametrize("late", [False, True])
def test_cancellation_during_read_or_final_confirmation_cleans_the_stage(
    library: Library, tmp_path: Path, late: bool,
) -> None:
    source = tmp_path / "a.txt"
    _add(library, source, "keep")
    target = tmp_path / "cancelled.zip"
    cancel = False

    def progress(_stage: str, done: int, total: int, _detail: str) -> None:
        nonlocal cancel
        assert not target.exists()
        if (done == total) == late:
            cancel = True

    def check() -> None:
        if cancel:
            raise Cancelled("已取消")

    library.progress = progress
    library.check = check
    with pytest.raises(Cancelled):
        bundles.export_bundle(library, [], target, originals=True)
    assert source.read_bytes() == b"keep"
    _assert_clean(target)


def test_a_source_modified_after_its_copy_invalidates_the_whole_bundle(library: Library, tmp_path: Path) -> None:
    source = tmp_path / "a.txt"
    _add(library, source, "first")
    _add(library, tmp_path / "b.txt", "second")
    target = tmp_path / "changed.zip"

    def progress(_stage: str, done: int, total: int, _detail: str) -> None:
        if done == total:
            source.write_bytes(b"modified")

    library.progress = progress
    with pytest.raises(StudioError, match="刷新"):
        bundles.export_bundle(library, [], target, originals=True)
    assert source.read_bytes() == b"modified"
    _assert_clean(target)


@pytest.mark.skipif(os.name == "nt", reason="Windows does not allow renaming a directory with open files.")
def test_replacing_the_destination_folder_does_not_redirect_the_archive(library: Library, tmp_path: Path) -> None:
    _add(library, tmp_path / "a.txt")
    parent = tmp_path / "destination"
    parent.mkdir()
    target = parent / "output.zip"
    moved = tmp_path / "moved"

    def progress(_stage: str, done: int, total: int, _detail: str) -> None:
        if done == total:
            parent.rename(moved)
            parent.mkdir()

    library.progress = progress
    with pytest.raises(StudioError):
        bundles.export_bundle(library, [], target, originals=True)
    _assert_clean(target)
    assert not list(moved.iterdir())


def test_a_disk_error_never_discloses_a_local_path_or_leaves_a_partial_zip(
    library: Library, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _add(library, tmp_path / "a.txt")
    target = tmp_path / "failure.zip"
    monkeypatch.setattr(bundles.os, "fsync", Mock(side_effect=OSError(str(target))))
    with pytest.raises(StudioError) as error:
        bundles.export_bundle(library, [], target, originals=True)
    assert str(target) not in str(error.value)
    _assert_clean(target)


@pytest.mark.parametrize(("extension", "content", "expected"), [
    (".pdf", b"%PDF-1.7\nhello\n%%EOF", True), (".pdf", b"%PDF-1.7\n/OpenAction 3 0 R\n%%EOF", False),
    (".pdf", b"MZbinary", False), (".png", b"\x89PNG\r\n\x1a\nimage", True),
    (".jpg", b"MZbinary", False), (".csv", b"name,value\nsample,=DANGER()\n", False),
    (".exe", b"Hello", False), (".svg", b"<svg/>", False),
])
def test_source_copy_requires_an_allowed_format_and_matching_signature(
    extension: str, content: bytes, expected: bool,
) -> None:
    assert bundles._can_copy(extension, bytearray(content)) == expected


@pytest.mark.parametrize("extra", [
    "", "word/vbaProject.bin", "word/embeddings/ole.bin", "../surprise.exe", "program.exe", "word/script.cmd",
])
def test_active_or_traversing_office_packages_are_text_only(extra: str) -> None:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("word/document.xml", "<document/>")
        if extra:
            archive.writestr(extra, b"x")
    assert bundles._can_copy(".docx", bytearray(output.getvalue())) == (not extra)



def test_studio_dispatch_bundles_examples_without_tool_files_or_indexes(
    library: Library, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from jiuwenswarm.channels.desktop.electron.jiuwendive_studio import Studio

    monkeypatch.delenv("JIUWENDIVE_STUDIO_START", raising=False)
    vectors = SimpleNamespace(enabled=False, installed=False, reason="offline")
    service = Studio(tmp_path / "trial" / "file-tools", Mock(), vectors=vectors)
    try:
        files = service.dispatch("example", {})["files"]
        target = tmp_path / "资料整理包.zip"
        assert service.dispatch("exportBundle", {"ids": [], "target": str(target), "originals": True}) == target.name
        with zipfile.ZipFile(target) as archive:
            names = archive.namelist()
            assert sum(name.startswith("文本/") for name in names) == len(files)
            assert sum(name.startswith("原件/") for name in names) == len(files)
            assert all(not name.endswith((".sqlite3", ".command", ".cmd", ".jiuwenagent")) for name in names)
            assert all(item["name"] in archive.read("清单.txt").decode() for item in files)
    finally:
        service.close()


def test_bundle_excludes_originals_by_default(library: Library, tmp_path: Path) -> None:
    _add(library, tmp_path / "index.txt", "Reconciliation instructions")
    target = tmp_path / "text-only.zip"
    bundles.export_bundle(library, [], target)
    with zipfile.ZipFile(target) as archive:
        assert not any(name.startswith("原件/") for name in archive.namelist())
        assert "原件副本 0 份" in archive.read("清单.txt").decode()
        assert b"Reconciliation instructions" in archive.read("文本/0001-index.txt")


@pytest.mark.parametrize("attach", [True, False])
def test_partially_indexed_source_never_leaks_the_unread_tail(
    library: Library, tmp_path: Path, attach: bool,
) -> None:
    marker = b"synthetic-private-tail-never-read"
    content = b"readable notes\n" + b" " * 1048576 + b"\nAPI_KEY=" + marker
    _add(library, tmp_path / "longnotes.txt", content)
    target = tmp_path / "limited.zip"
    bundles.export_bundle(library, [], target, originals=attach)
    with zipfile.ZipFile(target) as archive:
        assert not any(name.startswith("原件/") for name in archive.namelist())
        assert b"readable notes" in archive.read("文本/0001-longnotes.txt")
        assert all(marker not in archive.read(name) for name in archive.namelist())


@pytest.mark.parametrize("value", ["true", "false", 1, [], None])
def test_bundle_requires_a_real_boolean(library: Library, tmp_path: Path, value: object) -> None:
    target = tmp_path / "declined.zip"
    with pytest.raises(StudioError, match="附带原件"):
        bundles.export_bundle(library, [], target, originals=value)
    _assert_clean(target)
