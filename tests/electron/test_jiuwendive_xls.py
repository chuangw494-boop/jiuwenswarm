# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Offline BIFF8 fixtures: no spreadsheet app, file downloads or binary samples required."""

from __future__ import annotations

import hashlib
import importlib.util
import os
import struct
import subprocess
import sys
import zipfile
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock

import pytest

from jiuwenswarm.channels.desktop.electron import jiuwendive_documents as documents
from jiuwenswarm.channels.desktop.electron import jiuwendive_studio as studio

pytestmark = pytest.mark.unit
_NEEDS_XLRD = pytest.mark.skipif(importlib.util.find_spec("xlrd") is None, reason="optional XLS reader")


def _record(code: int, body: bytes = b"") -> bytes:
    return struct.pack("<HH", code, len(body)) + body


def _start(kind: int) -> bytes:
    return _record(0x809, struct.pack("<HHHHII", 0x600, kind, 3515, 1996, 0, 6))


def _string(text: str) -> bytes:
    raw = text.encode("utf-16-le")
    return struct.pack("<HB", len(raw) // 2, 1) + raw


def _label(row: int, col: int, text: str, style: int = 1) -> bytes:
    return _record(0x204, struct.pack("<HHH", row, col, style) + _string(text))


def _numeric(row: int, col: int, value: float, style: int = 1) -> bytes:
    return _record(0x203, struct.pack("<HHHd", row, col, style, value))


def _row(row: int, *, hidden: bool = False, height: int = 256) -> bytes:
    return _record(0x208, struct.pack("<H4xH4xI", row, height, 0x20 if hidden else 0))


def _col(column: int, *, hidden: bool = False, width: int = 1500) -> bytes:
    return _record(0x7D, struct.pack("<6H", column, column, width, 1, int(hidden), 0))


def _style(key: int, *, parent: bool = False, hidden: bool = False) -> bytes:
    flags = 0xFFF5 if parent else 3 if hidden else 1
    return _record(0xE0, struct.pack("<HHH3xB10x", 0, key, flags, 4))


def _workbook(body: bytes, *, extra: bytes = b"", visibility: int = 0, version: int = 0x600) -> bytes:
    styles = _style(0, parent=True) + _style(0) + _style(14) + _style(9) + _style(164) + _style(0, hidden=True)
    globals_ = _start(5) + _record(0x41E, struct.pack("<H", 164) + _string(";;;")) + styles + extra
    sheets = [("差旅", visibility, body), ("私有一", 1, _label(0, 0, "HIDDEN")),
              ("私有二", 2, _label(0, 0, "VERY_HIDDEN"))]
    end = _record(10)
    offset = len(globals_) + sum(12 + 2 * len(name) for name, _, _ in sheets) + len(end)
    bounds = contents = b""
    for name, hidden, data in sheets:
        bounds += _record(0x85, struct.pack("<IBBBB", offset, hidden, 0, len(name), 1) + name.encode("utf-16-le"))
        sheet = _start(0x10) + data + end
        contents += sheet
        offset += len(sheet)
    return globals_[:4] + struct.pack("<H", version) + globals_[6:] + bounds + end + contents


def _ole(stream: bytes) -> bytes:
    """A standard OLE2 workbook, two directory entries and one inline FAT sector."""
    def entry(name: str, kind: int, child: int, sector: int, size: int) -> bytes:
        raw = (name + "\0").encode("utf-16-le")
        return struct.pack("<64sHBBiii36xiQ", raw, len(raw), kind, 1, -1, -1, child, sector, size)

    size = max(8, (len(stream) + 511) // 512)
    header = bytearray(512)
    header[:8] = bytes.fromhex("d0cf11e0a1b11ae1")
    struct.pack_into("<5H", header, 24, 0x3E, 3, 0xFFFE, 9, 6)
    struct.pack_into("<8i", header, 44, 1, size, 0, 4096, -2, 0, -2, 0)
    struct.pack_into("<109i", header, 76, size + 1, *([-1] * 108))
    directory = entry("Root Entry", 5, 1, -2, 0) + entry("Workbook", 2, -1, 0, size * 512)
    fat = struct.pack("<128i", *range(1, size), -2, -2, -3, *([-1] * (126 - size)))
    return bytes(header) + stream.ljust(512 * size, b"\0") + directory.ljust(512, b"\0") + fat


def _source(tmp_path: Path, data: bytes) -> Path:
    path = tmp_path / "费用.XLS"
    path.write_bytes(data)
    return path


@_NEEDS_XLRD
def test_desktop_script_can_import_lazy_readers_in_isolated_mode(tmp_path: Path) -> None:
    """Exercise the packaged -I entry point without importing the application package in the child."""
    file = _source(tmp_path, _ole(_workbook(_row(0) + _label(0, 0, "EXCEL-CONTENT"))))
    recording = tmp_path / "invalid.wav"
    recording.write_bytes(b"invalid recording")
    # An unrelated name in the selected folder must not be used as a module.
    (tmp_path / "jiuwendive_recording.py").write_text("raise RuntimeError('untrusted')", encoding="utf-8")
    program = """
import runpy,sys
from pathlib import Path
from types import SimpleNamespace
ns = runpy.run_path(sys.argv[1])
studio = ns['Studio'](Path.cwd() / 'tools', lambda *_: None, vectors=SimpleNamespace(enabled=False, reason='offline'))
try:
    studio.db.ingest([Path(p) for p in sys.argv[2:]], ocr=False)
    ids = {r['kind']:r['id'] for r in studio.db.conn.execute('SELECT id,kind FROM files')}
    assert 'EXCEL-CONTENT' in str(studio.db.preview(ids['xls']))
    audio = ids['audio']
    try:
        studio.dispatch('indexRecording', {'fileId': audio, 'version': studio.db.preview(audio)['recordingVersion']})
    except ns['StudioError'] as exc:
        assert 'PCM WAV' in str(exc)
    else:
        raise AssertionError('invalid recording should not decode')
finally:
    studio.close()
"""
    env = {key: os.environ[key] for key in ("PATH", "WINDIR", "SYSTEMROOT", "TMP", "TEMP", "LANG") if key in os.environ}
    subprocess.run(
        [sys.executable, "-I", "-B", "-c", program, studio.__file__, str(file), str(recording)],
        cwd=tmp_path, env={**env, "HOME": str(tmp_path), "USERPROFILE": str(tmp_path)},
        timeout=20, check=True,
    )


@_NEEDS_XLRD
def test_visible_constants_only_with_sheet_and_cell_addresses(tmp_path: Path) -> None:
    body = (
        _row(0) + _row(1, hidden=True) + _row(2, height=0) + _row(3)
        + _col(1, hidden=True) + _col(3, width=0)
        + _label(0, 0, "财务") + _label(0, 1, "隐藏列") + _numeric(0, 2, -235.5) + _label(0, 3, "零宽度")
        + _label(1, 0, "隐藏行") + _label(2, 0, "零高度")
        + _numeric(3, 0, 45292, 2) + _numeric(3, 2, .05, 3)
        + _numeric(3, 4, 65537, 4) + _label(3, 5, "不可见单元格", 5)
    )
    data = _ole(_workbook(body))
    file = _source(tmp_path, data)
    result = documents.read_document(file, ocr=True)
    assert documents.supports(file) and not documents.supports_ocr(file) and not result.ocr_pending
    assert result.kind == "xls"
    assert result.parts == (
        documents.Part("差旅 · 第 1 行", "A1 财务 | C1 -235.5"),
        documents.Part("差旅 · 第 4 行", "A4 2024-01-01 | C4 5%"),
    )
    assert any("XLSX" in note for note in result.warnings)
    assert file.read_bytes() == data
    with pytest.raises(documents.TableError):
        documents.verified_table(file, hashlib.sha256(data).hexdigest())


@_NEEDS_XLRD
def test_no_cached_formulas_external_names_links_or_comments_reach_xlrd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import xlrd

    cached = struct.pack("<d", 987651.25)
    private = b"private-embedded-data"
    cell = struct.pack("<HHH", 0, 1, 1)
    formula = _record(6, cell + cached + bytes(8) + private)
    body = _label(0, 0, "可见数据") + formula + _record(0x207, private) + _record(0x1B8, private) + _record(28, private)
    extra = _record(0x18, private) + _record(0x1AE, private) + _record(0x17, private) + _record(0xD3, private)
    path = _source(tmp_path, _ole(_workbook(body, extra=extra)))
    reader = Mock(wraps=xlrd.open_workbook)
    monkeypatch.setattr(xlrd, "open_workbook", reader)
    result = documents.read_document(path, zh=False)
    reader.assert_called_once()
    passive = reader.call_args.kwargs["file_contents"]
    assert cached not in passive and private not in passive
    assert result.parts == (documents.Part("差旅 · Row 1", "A1 可见数据"),)
    assert any("cached" in note for note in result.warnings)


@_NEEDS_XLRD
def test_visible_shared_string_split_across_records_and_one_merged_anchor(tmp_path: Path) -> None:
    first = _string("审批凭证")
    strings = _record(0xFC, struct.pack("<II", 2, 2) + first[:-4])
    strings += _record(0x3C, b"\x01" + first[-4:] + _string("token=private-string"))
    body = (
        _record(0xFD, struct.pack("<HHHI", 0, 0, 1, 0)) + _label(0, 1, "被合并单元格遮住")
        + _record(0xFD, struct.pack("<HHHI", 1, 0, 1, 1))
        + _record(0xE5, struct.pack("<5H", 1, 0, 0, 0, 1))
    )
    result = documents.read_document(_source(tmp_path, _ole(_workbook(body, extra=strings))))
    assert [part.text for part in result.parts] == ["A1 审批凭证", "A2 […]"]
    assert any("凭据" in note for note in result.warnings)


@_NEEDS_XLRD
@pytest.mark.parametrize("raw", [
    b"<html>pretend XLS</html>", b"PK\x03\x04", _ole(_workbook(_label(0, 0, "secret"), version=0x500)),
    _ole(_workbook(_label(0, 0, "secret"), extra=_record(0x2F, b"\x01\0"))),
    _ole(_workbook(_label(0, 0, "secret"), extra=_record(0x12, b"\x01\0"))),
    _ole(_workbook(_label(0, 0, "secret") + _record(0x12, b"\x01\0"))),
    _ole(_workbook(_label(0, 0, "secret") + _record(0x868))),
    _ole(_workbook(_label(0, 0, "secret") + _row(0) + _row(0, hidden=True))),
    _ole(_workbook(_label(0, 0, "secret") + _col(0, hidden=True) + _col(0))),
    _ole(_workbook(_label(0, 0, "secret") + _label(0, 0, "untrusted"))),
    _ole(_workbook(_label(0, 0, "secret"), visibility=2)),
    _ole(_workbook(_label(0, 0, "secret") + _record(0x225, struct.pack("<HH", 2, 256)))),
    _ole(_workbook(_label(0, 0, "secret") + _record(0x99, b"\0\0"))),
    _ole(_workbook(_label(0, 0, "secret") + _record(0xE5, struct.pack("<5H", 1, 0, 65535, 0, 255)))),
    _ole(_workbook(_label(65535, 255, "secret"))),
    _ole(_workbook(_label(0, 0, "secret"), extra=_record(0xFC, struct.pack("<II", 2**31, 2**31)))),
    _ole(_workbook(_label(0, 0, "secret"), extra=_record(0xFC, struct.pack("<IIHBi", 1, 1, 0, 4, -20)))),
], ids=[
    "html", "zip", "old-biff", "encrypted", "protected-book", "protected-sheet", "protected-range",
    "conflicting-rows", "conflicting-cols", "duplicate-address", "no-visible-sheets", "default-hidden-rows",
    "default-zero-cols", "huge-merge", "sparse-end-cell", "unbounded-strings", "bad-phonetic-size",
])
def test_protected_hidden_malformed_or_unbounded_is_metadata_only(tmp_path: Path, raw: bytes) -> None:
    report = documents.read_document(_source(tmp_path, raw), zh=False)
    assert not report.parts
    assert any("Metadata only" in note for note in report.warnings)
    assert "secret" not in str(report) and str(tmp_path) not in str(report)


def test_missing_reader_never_falls_back_to_plain_text(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, documents.__package__ + ".jiuwendive_xls", None)
    report = documents.read_document(_source(tmp_path, _ole(_workbook(_label(0, 0, "不应读取")))))
    assert not report.parts
    assert any("缺少" in warning for warning in report.warnings)


def _miniature(stream: bytes, *, cyclic: bool = False) -> bytes:
    """Move this small workbook into a short stream, as written by LibreOffice."""
    raw = bytearray(_ole(stream))
    count = (len(stream) + 63) // 64
    struct.pack_into("<ii", raw, 60, 7, 1)
    struct.pack_into("<128i", raw, 8 * 512, *range(1, count), 0 if cyclic else -2, *([-1] * (128 - count)))
    directory = 9 * 512
    struct.pack_into("<iQ", raw, directory + 116, 0, 7 * 512)
    struct.pack_into("<Q", raw, directory + 128 + 120, len(stream))
    struct.pack_into("<i", raw, 10 * 512 + 6 * 4, -2)
    return bytes(raw)


@_NEEDS_XLRD
def test_short_stream_with_split_font_runs_and_an_explicit_visible_zero(tmp_path: Path) -> None:
    sst = struct.pack("<IIHBH", 1, 1, 3, 9, 2) + "费12".encode("utf-16-le") + struct.pack("<HH", 0, 0)
    extra = _record(0xFC, sst) + _record(0x3C, struct.pack("<HH", 1, 0))
    body = _record(0xFD, struct.pack("<HHHI", 0, 0, 1, 0)) + _numeric(0, 1, 0)
    data = _miniature(_workbook(body, extra=extra))
    result = documents.read_document(_source(tmp_path, data))
    assert result.parts == (documents.Part("差旅 · 第 1 行", "A1 费12 | B1 0"),)


@_NEEDS_XLRD
@pytest.mark.parametrize("damage", ["short-chain", "normal-chain", "directory", "oversized", "bad-shift"])
def test_bad_container_is_skipped_without_a_workbook_read(tmp_path: Path, damage: str, monkeypatch: pytest.MonkeyPatch) -> None:
    import xlrd

    stream = _workbook(_label(0, 0, "不可暴露"))
    raw = bytearray(_ole(stream))
    if damage == "short-chain":
        raw = _miniature(stream, cyclic=True)
    elif damage == "normal-chain":
        struct.pack_into("<i", raw, 10 * 512 + 7 * 4, 0)
    elif damage == "directory":
        struct.pack_into("<i", raw, 9 * 512 + 128 + 68, 1)
    elif damage == "bad-shift":
        struct.pack_into("<H", raw, 30, 0)
    file = _source(tmp_path, raw)
    if damage == "oversized":
        with file.open("r+b") as stream_file:
            stream_file.truncate(6 * 1024 * 1024 + 1)
    reader = Mock(side_effect=AssertionError("corrupt compound file reached the workbook reader"))
    monkeypatch.setattr(xlrd, "open_workbook", reader)
    assert not documents.read_document(file).parts
    reader.assert_not_called()


@_NEEDS_XLRD
def test_cancellation_is_forwarded_and_output_is_bounded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = _source(tmp_path, _ole(_workbook(b"".join(_numeric(row, 0, row) for row in range(80)))))
    check = Mock(side_effect=[None, None, None, RuntimeError("cancelled")])
    with pytest.raises(RuntimeError, match="cancelled"):
        documents.read_document(path, check=check)
    monkeypatch.setattr(documents, "_MAX_PARTS", 12)
    partial = documents.read_document(path)
    assert len(partial.parts) == 12
    assert any("上限" in note for note in partial.warnings)


@_NEEDS_XLRD
def test_one_bad_book_cannot_stop_the_batch_and_originals_stay_out_of_bundles(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    for key in ("HOME", "USERPROFILE", "LOCALAPPDATA"):
        monkeypatch.setenv(key, str(home))
    for key in ("JIUWENDIVE_STUDIO_START", "OPENSKYDIVE_OPENAI_COMPATIBLE_BASE_URL", "OPENSKYDIVE_PROVIDER"):
        monkeypatch.delenv(key, raising=False)
    bad = tmp_path / "bad.xls"
    bad.write_bytes(b"not-an-excel-file")
    path = _source(tmp_path, _ole(_workbook(_label(2, 0, "差旅审批编号") + _numeric(2, 1, 79625))))
    with closing(studio.Studio(tmp_path / "tools", lambda *_: None, vectors=studio.LocalVectors(home / "absent"))) as desk:
        state = desk.dispatch("import", {"paths": [str(bad), str(path)]})
        assert len(state["files"]) == 2
        good = next(item for item in state["files"] if item["name"] == path.name)
        assert good["kind"] == "xls"
        reply = desk.dispatch("ask", {"query": "差旅审批编号"})
        assert "79625" in reply["text"] and reply["citations"][0]["location"] == "差旅 · 第 3 行"
        bundle = tmp_path / "资料.zip"
        desk.dispatch("exportBundle", {"target": str(bundle), "ids": [good["id"]], "originals": True})
        with zipfile.ZipFile(bundle) as exported:
            assert not any(name.startswith("原件/") for name in exported.namelist())
            assert any(b"79625" in exported.read(item) for item in exported.namelist() if item.startswith("文本/"))


@_NEEDS_XLRD
def test_uncertain_values_and_suppressed_zeros_are_not_published(tmp_path: Path) -> None:
    extra = _record(0x41E, struct.pack("<H", 177) + _string('"TRUE";"TRUE";"FALSE"')) + _style(5) + _style(177)
    body = (
        _record(0x23E, bytes(18))
        + _numeric(0, 0, 0) + _numeric(0, 1, float("nan")) + _numeric(0, 2, 60, 2) + _numeric(0, 3, 98765, 6)
        + _record(0x205, struct.pack("<HHHBB", 0, 4, 1, 7, 1))
        + _record(0x205, struct.pack("<HHHBB", 0, 5, 7, 1, 0))
        + _label(0, 6, "确认通过")
    )
    result = documents.read_document(_source(tmp_path, _ole(_workbook(body, extra=extra))))
    assert result.parts == (documents.Part("差旅 · 第 1 行", "F1 TRUE | G1 确认通过"),)


@_NEEDS_XLRD
def test_format_override_cannot_turn_hidden_cells_into_general_style(tmp_path: Path) -> None:
    data = _workbook(_label(0, 0, "hidden"), extra=_record(0x41E, struct.pack("<H", 0) + _string(";;;")))
    result = documents.read_document(_source(tmp_path, _ole(data)))
    assert not result.parts and result.warnings
