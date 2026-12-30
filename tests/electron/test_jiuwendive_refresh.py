# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Regression coverage for local file selection, bounded decoding and explicit OCR on refresh."""

from __future__ import annotations

import zipfile
from collections.abc import Iterator
from email.message import EmailMessage
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PIL import Image

from jiuwenswarm.channels.desktop.electron import jiuwendive_analysis as analysis
from jiuwenswarm.channels.desktop.electron import jiuwendive_documents as documents
from jiuwenswarm.channels.desktop.electron import jiuwendive_studio as studio
from jiuwenswarm.channels.desktop.electron import jiuwendive_vectors as vectors

pytestmark = pytest.mark.unit


@pytest.fixture
def desk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[studio.Studio]:
    home = tmp_path / "home"
    home.mkdir()
    for key in ("HOME", "USERPROFILE", "LOCALAPPDATA"):
        monkeypatch.setenv(key, str(home))
    for key in ("JIUWENDIVE_STUDIO_START", "OPENSKYDIVE_PROVIDER", "OPENSKYDIVE_OPENAI_COMPATIBLE_BASE_URL"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("JIUWENDIVE_EMBEDDING_DIR", str(home / "no-model"))
    monkeypatch.setattr(analysis.http.client, "HTTPConnection", Mock(side_effect=AssertionError("no network")))
    monkeypatch.setattr(vectors.urllib.request, "build_opener", Mock(side_effect=AssertionError("no download")))
    service = studio.Studio(tmp_path / "account" / "tools", lambda *_: None)
    try:
        yield service
    finally:
        service.close()


@pytest.fixture
def recognize(monkeypatch: pytest.MonkeyPatch) -> Mock:
    local = Mock(return_value="Readback417")
    monkeypatch.setattr(documents, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(documents, "_vision", local)
    return local


def _import(desk: studio.Studio, path: Path, ocr: bool = False) -> dict:
    return desk.dispatch("import", {"paths": [str(path)], "ocr": ocr})


def _write(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


def test_refresh_old_xls_metadata_once_without_replacing_its_id(
    desk: studio.Studio, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = _write(tmp_path / "旧表.XLS", "fixture")
    read = Mock(side_effect=[
        documents.Document("legacy", (), ("Old index",)),
        documents.Document("xls", (documents.Part("表1 B3", "newvalue417"),), ()),
    ])
    monkeypatch.setattr(documents, "read_document", read)
    original = _import(desk, path)["files"][0]
    assert original["kind"] == "legacy"
    for _ in range(2):
        refreshed = desk.dispatch("refresh", {})["files"][0]
        assert refreshed["id"] == original["id"] and refreshed["kind"] == "xls"
        assert [part.text for part in desk.db.sections(original["id"])] == ["newvalue417"]
    assert read.call_count == 2
    assert callable(read.call_args.kwargs["check"])


def test_selected_file_never_grants_recursive_access_to_a_replacement_folder(
    desk: studio.Studio, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    chosen = _write(tmp_path / "chosen.txt", "originalrecord")
    initial = _import(desk, chosen)["files"][0]
    assert desk.dispatch("ask", {"query": "originalrecord"})["citations"]
    chosen.unlink()
    chosen.mkdir()
    child = _write(chosen / "not-selected.txt", "newdata")
    scan = Mock(side_effect=AssertionError("A file selection cannot authorize a recursive scan"))
    with monkeypatch.context() as patch:
        patch.setattr(studio.os, "scandir", scan)
        for _ in range(2):
            state = desk.dispatch("refresh", {})
            assert not state["files"] and not state["messages"]
    scan.assert_not_called()
    with pytest.raises(studio.StudioError):
        desk.dispatch("preview", {"fileId": initial["id"]})
    assert [item["name"] for item in _import(desk, chosen)["files"]] == [child.name]
    _write(chosen / "another.txt", "next")
    assert len(desk.dispatch("refresh", {})["files"]) == 2


def test_selected_folder_keeps_tracking_descendants_but_does_not_authorize_a_replacement_file(
    desk: studio.Studio, tmp_path: Path,
) -> None:
    folder = tmp_path / "collection.md"
    folder.mkdir()
    entry = _write(folder / "item.txt", "original")
    _import(desk, folder)
    entry.unlink()
    entry.mkdir()
    child = _write(entry / "nested.md", "newdata")
    state = desk.dispatch("refresh", {})
    assert [row["name"] for row in state["files"]] == [child.name]
    child.unlink()
    entry.rmdir()
    folder.rmdir()
    _write(folder, "replacement")
    assert not desk.dispatch("refresh", {})["files"]
    assert _import(desk, folder)["files"][0]["name"] == folder.name
    folder.unlink()
    folder.mkdir()
    _write(folder / "private.txt", "notselected")
    assert not desk.dispatch("refresh", {})["files"]


@pytest.mark.parametrize(("name", "encoding", "unit", "count", "prefix"), [
    ("policy.txt", "utf-8", "合同", 180_000, "合同合同"),
    ("policy.md", "gb18030", "合同", 270_000, "A合同合同"),
    ("notes.py", "utf-8-sig", "说明", 180_000, "说明说明"),
    ("labels.csv", "utf-8", "合同,代号\n", 80_000, "合同 | 代号"),
], ids=["utf8", "gb18030", "source-bom", "table"])
def test_byte_cutoff_preserves_the_original_encoding_of_the_prefix(
    tmp_path: Path, name: str, encoding: str, unit: str, count: int, prefix: str,
) -> None:
    path = tmp_path / name
    body = ("A" if encoding == "gb18030" else "") + unit * count
    data = body.encode(encoding)
    path.write_bytes(data)
    assert len(data) > 1024 * 1024
    result = documents.read_document(path)
    assert result.warnings and result.parts[0].text.startswith(prefix)
    assert sum(len(item.text) for item in result.parts) <= 200_000
    assert path.read_bytes() == data


def test_ocr_toggle_does_not_reparse_text_or_invalidate_prior_citations(
    desk: studio.Studio, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = _write(tmp_path / "report.txt", "agreements")
    _import(desk, source)
    answer = desk.dispatch("ask", {"query": "agreements"})
    reader = Mock(side_effect=AssertionError("No text changes"))
    monkeypatch.setattr(documents, "read_document", reader)
    assert desk.dispatch("refresh", {"ocr": True})["messages"] == [answer]
    assert _import(desk, source, ocr=True)["messages"] == [answer]
    reader.assert_not_called()


@pytest.mark.parametrize("failure", [OSError("unavailable"), ""])
def test_explicit_retry_after_failed_recognition_is_cached_only_when_complete(
    desk: studio.Studio, tmp_path: Path, recognize: Mock, failure: object,
) -> None:
    photo = tmp_path / "sample.png"
    Image.new("RGB", (80, 30), "white").save(photo)
    recognize.side_effect = [failure, "Readback417"]
    initial = _import(desk, photo, ocr=True)
    assert initial["files"][0]["warnings"] and recognize.call_count == 1
    assert desk.dispatch("refresh", {})["files"] == initial["files"]
    assert recognize.call_count == 1
    assert not desk.dispatch("refresh", {"ocr": True})["files"][0]["warnings"]
    assert recognize.call_count == 2
    answer = desk.dispatch("ask", {"query": "Readback417"})
    assert answer["citations"] and "OCR" in answer["citations"][0]["location"]
    for enabled in (False, True):
        assert desk.dispatch("refresh", {"ocr": enabled})["messages"] == [answer]
    assert recognize.call_count == 2


@pytest.mark.parametrize("options", [{}, {"ocr": False}])
def test_previous_recognition_does_not_authorize_new_pixels_after_restart(
    desk: studio.Studio, tmp_path: Path, recognize: Mock, options: dict,
) -> None:
    photo = tmp_path / "sample.png"
    Image.new("RGB", (80, 30), "white").save(photo)
    _import(desk, photo, ocr=True)
    assert desk.db.search("Readback417")[0]
    desk.close()
    Image.new("RGB", (100, 35), "black").save(photo)
    restarted = studio.Studio(desk.projects.root, lambda *_: None)
    try:
        state = restarted.dispatch("refresh", options)
        assert state["files"][0]["warnings"] and not restarted.db.search("Readback417")[0]
        assert recognize.call_count == 1
        recognize.return_value = "Replaced832"
        assert not restarted.dispatch("refresh", {"ocr": True})["files"][0]["warnings"]
        assert restarted.db.search("Replaced832")[0] and recognize.call_count == 2
    finally:
        restarted.close()


def test_cancelled_recognition_preserves_the_metadata_only_snapshot(
    desk: studio.Studio, tmp_path: Path, recognize: Mock,
) -> None:
    photo = tmp_path / "sample.png"
    Image.new("RGB", (80, 30), "white").save(photo)
    original = _import(desk, photo)

    def cancel(pixels: bytes) -> str:
        desk.cancel()
        return "discardthis"

    recognize.side_effect = cancel
    with pytest.raises(studio.Cancelled):
        desk.dispatch("refresh", {"ocr": True})
    desk.close()
    restarted = studio.Studio(desk.projects.root, lambda *_: None)
    try:
        assert restarted.state()["files"] == original["files"]
        assert not restarted.db.search("discardthis")[0]
    finally:
        restarted.close()


def test_ambiguous_legacy_file_and_folder_records_never_extend_authorization(
    desk: studio.Studio, tmp_path: Path,
) -> None:
    selected = _write(tmp_path / "selection.txt", "ordinary file")
    _import(desk, selected)
    selected.unlink()
    selected.mkdir()
    _write(selected / "notes.txt", "never selected")
    with desk.db.conn:
        desk.db.conn.execute("INSERT INTO roots(path) VALUES(?)", (str(selected),))
    for _ in range(2):
        assert desk.dispatch("refresh", {})["files"] == []


def test_old_ocr_request_flag_is_neither_authorization_nor_a_successful_cache(
    desk: studio.Studio, tmp_path: Path, recognize: Mock,
) -> None:
    photo = tmp_path / "scan.png"
    Image.new("RGB", (80, 40), "white").save(photo)
    _import(desk, photo)
    with desk.db.conn:
        desk.db.conn.execute("UPDATE files SET ocr=1")
    desk.dispatch("refresh", {"ocr": False})
    recognize.assert_not_called()
    desk.dispatch("refresh", {"ocr": True})
    recognize.assert_called_once()
    assert desk.db.search("Readback417")[0]


def test_incomplete_pdf_retry_preserves_successful_pages_and_their_existing_citations(
    desk: studio.Studio, tmp_path: Path, recognize: Mock,
) -> None:
    pytest.importorskip("pypdfium2")
    source = tmp_path / "two-pages.pdf"
    page = Image.new("RGB", (120, 70), "white")
    page.save(source, save_all=True, append_images=[page.copy()])
    recognize.side_effect = [
        "FirstPage417", OSError("missing"),
        OSError("temporarily unavailable"), OSError("temporarily unavailable"),
        "FirstPage417", "SecondPage418",
    ]
    initial = _import(desk, source, ocr=True)
    assert initial["files"][0]["warnings"]
    answer = desk.dispatch("ask", {"query": "FirstPage417"})
    assert "OCR" in answer["citations"][0]["location"]
    retry = desk.dispatch("refresh", {"ocr": True})
    assert retry["messages"] == [answer] and retry["files"] == initial["files"]
    final = desk.dispatch("refresh", {"ocr": True})
    assert not final["files"][0]["warnings"]
    assert [p.text for p in desk.db.sections(initial["files"][0]["id"])] == ["FirstPage417", "SecondPage418"]
    assert desk.dispatch("refresh", {"ocr": True})["files"] == final["files"]
    assert recognize.call_count == 6


def test_cancel_on_first_pdf_page_prevents_further_local_recognition(
    desk: studio.Studio, tmp_path: Path, recognize: Mock,
) -> None:
    pytest.importorskip("pypdfium2")
    source = tmp_path / "scans.pdf"
    page = Image.new("RGB", (120, 70), "white")
    page.save(source, save_all=True, append_images=[page.copy(), page.copy()])

    def interrupt(pixels: bytes) -> str:
        desk.cancel()
        return "discarded"

    recognize.side_effect = interrupt
    with pytest.raises(studio.Cancelled):
        _import(desk, source, ocr=True)
    recognize.assert_called_once()
    assert desk.state()["files"] == []


def _package(path: Path, member: str, xml: str) -> documents.Document:
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(member, xml)
    return documents.read_document(path, zh=False)


@pytest.mark.parametrize("value", ["false", "off", "0"])
def test_word_hidden_flags_respect_explicit_false_values(tmp_path: Path, value: str) -> None:
    result = _package(tmp_path / "notes.docx", "word/document.xml", f"""
        <w:document xmlns:w="urn:word">
          <w:p>
            <w:r><w:rPr><w:vanish/></w:rPr><w:t>hidden</w:t></w:r>
            <w:r><w:rPr><w:webHidden w:val="1"/></w:rPr><w:t>hidden</w:t></w:r>
            <w:r><w:rPr><w:vanish w:val="{value}"/></w:rPr><w:t>visible</w:t></w:r>
            <w:r><w:rPr><w:webHidden w:val="{value}"/></w:rPr><w:t> text</w:t></w:r>
          </w:p>
        </w:document>""")
    assert [part.text for part in result.parts] == ["visible text"]


def test_presentation_skips_hidden_shapes_and_hidden_groups_only(tmp_path: Path) -> None:
    result = _package(tmp_path / "sample.pptx", "ppt/slides/slide1.xml", """
        <p:sld xmlns:p="urn:slides" xmlns:a="urn:drawing" show="true">
          <p:sp><p:nvSpPr><p:cNvPr hidden="0"/></p:nvSpPr><a:p><a:t>first</a:t></a:p></p:sp>
          <p:sp><p:nvSpPr><p:cNvPr hidden="1"/></p:nvSpPr><a:p><a:t>hidden</a:t></a:p></p:sp>
          <p:grpSp><p:nvGrpSpPr><p:cNvPr hidden="true"/></p:nvGrpSpPr>
            <p:sp><p:nvSpPr><p:cNvPr hidden="false"/></p:nvSpPr><a:p><a:t>hidden</a:t></a:p></p:sp>
          </p:grpSp>
          <p:sp><p:nvSpPr><p:cNvPr hidden="false"/></p:nvSpPr><a:p><a:t>last</a:t></a:p></p:sp>
        </p:sld>""")
    assert [part.text for part in result.parts] == ["first\nlast"]


def test_open_document_visibility_preserves_visible_siblings_and_original_slide_number(tmp_path: Path) -> None:
    note = _package(tmp_path / "note.odt", "content.xml", """
        <root xmlns:text="urn:text">
          <text:section text:display="none"><text:p>hidden</text:p></text:section>
          <text:section text:display="true">
            <text:p>first <text:span text:display="none">hidden</text:span>last</text:p>
          </text:section>
        </root>""")
    assert [part.text for part in note.parts] == ["first last"]
    slides = _package(tmp_path / "slides.odp", "content.xml", """
        <root xmlns:draw="urn:draw" xmlns:presentation="urn:presentation" xmlns:text="urn:text">
          <draw:page presentation:visibility="hidden"><text:p>hidden</text:p></draw:page>
          <draw:page presentation:visibility="visible"><text:p>visible</text:p></draw:page>
        </root>""")
    assert [(part.location, part.text) for part in slides.parts] == [("Slide 2", "visible")]


def test_open_sheet_handles_repeated_hidden_columns_and_preserves_row_numbers(tmp_path: Path) -> None:
    sheet = _package(tmp_path / "sheet.ods", "content.xml", """
        <root xmlns:table="urn:table" xmlns:text="urn:text">
          <table:table>
            <table:table-column table:visibility="visible"/>
            <table:table-column table:visibility="collapse" table:number-columns-repeated="2"/>
            <table:table-column/>
            <table:table-row table:visibility="collapse"><table:table-cell>hidden</table:table-cell></table:table-row>
            <table:table-row table:visibility="filter"><table:table-cell>hidden</table:table-cell></table:table-row>
            <table:table-row table:visibility="visible">
              <table:table-cell>first</table:table-cell>
              <table:table-cell table:number-columns-repeated="2">hidden</table:table-cell>
              <table:table-cell>last</table:table-cell>
            </table:table-row>
          </table:table>
        </root>""")
    assert [(part.location, part.text) for part in sheet.parts] == [("Row 3", "first | last")]


@pytest.mark.parametrize("subtype", ["plain", "html"])
def test_mail_uses_declared_character_set_before_guessing(tmp_path: Path, subtype: str) -> None:
    message = EmailMessage()
    body = "東京情報" if subtype == "plain" else "<p>東京情報</p>"
    message.set_content(body, charset="shift_jis", subtype=subtype)
    path = tmp_path / "notice.eml"
    path.write_bytes(message.as_bytes())
    assert [part.text for part in documents.read_document(path).parts] == ["東京情報"]
