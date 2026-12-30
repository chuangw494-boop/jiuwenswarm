# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Bounded recognition of visible pages, frames and local Office pictures in synthetic files."""

from __future__ import annotations

import hashlib
import io
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PIL import Image

from jiuwenswarm.channels.desktop.electron import jiuwendive_documents as docs
from jiuwenswarm.channels.desktop.electron import jiuwendive_studio as studio

pytestmark = pytest.mark.unit


@pytest.fixture
def engine(monkeypatch: pytest.MonkeyPatch) -> Mock:
    recognize = Mock(return_value="Receipt 2714")
    monkeypatch.setattr(docs, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(docs, "_vision", recognize)
    monkeypatch.setattr(docs.subprocess, "run", Mock(side_effect=AssertionError("No external tools")))
    return recognize


def _photo(frames: int = 1) -> bytes:
    buffer = io.BytesIO()
    image = Image.new("RGB", (120, 50), "white")
    if frames > 1:
        image.save(buffer, "TIFF", save_all=True, append_images=[image.copy() for _ in range(frames - 1)])
    else:
        image.save(buffer, "PNG")
    return buffer.getvalue()


def _archive(path: Path, contents: dict[str, str | bytes]) -> Path:
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for member, content in contents.items():
            archive.writestr(member, content)
    return path


def _rel(key: str, target: str, kind: str = "image", mode: str = "Internal") -> str:
    prefix = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    return f'<Relationship Id="{key}" Type="{prefix}/{kind}" TargetMode="{mode}" Target="{target}"/>'


def _pic(key: str, hidden: str = "false", crop: str = "0") -> str:
    return (
        f'<pic xmlns:r="urn:rel"><nvPicPr><cNvPr hidden="{hidden}"/></nvPicPr>'
        f'<blipFill><blip r:embed="{key}"/><srcRect r="{crop}"/></blipFill></pic>'
    )


def _mixed_pdf(path: Path, width: int) -> Path:
    # A small raster painted at page scale, plus a selectable footer. No PDF writer or application needed.
    content = f"q {width} 0 0 {width} 0 0 cm /Scan Do Q BT /F1 10 Tf 20 12 Td (Page 1) Tj ET".encode()
    objects = (
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 400] /Contents 5 0 R "
        b"/Resources << /Font << /F1 4 0 R >> /XObject << /Scan 6 0 R >> >> >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        f"<< /Length {len(content)} >>\nstream\n".encode() + content + b"\nendstream",
        b"<< /Type /XObject /Subtype /Image /Width 2 /Height 2 /ColorSpace /DeviceRGB "
        b"/BitsPerComponent 8 /Length 12 >>\nstream\n" + b"\xff" * 12 + b"\nendstream",
    )
    data = b"%PDF-1.4\n"
    offsets = []
    for i, body in enumerate(objects, 1):
        offsets.append(len(data))
        data += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
    start = len(data)
    data += b"xref\n0 7\n0000000000 65535 f \n"
    for pos in offsets:
        data += f"{pos:010} 00000 n \n".encode()
    data += f"trailer\n<< /Root 1 0 R /Size 7 >>\nstartxref\n{start}\n%%EOF\n".encode()
    path.write_bytes(data)
    return path


def test_mixed_pdf_preserves_text_layer_without_repeating_the_footer(tmp_path: Path, engine: Mock) -> None:
    pytest.importorskip("pypdfium2")
    source = _mixed_pdf(tmp_path / "scanned.pdf", 400)
    engine.return_value = "Receipt 2714\nPage 1"
    initial = docs.read_document(source)
    assert initial.ocr_pending and [part.text for part in initial.parts] == ["Page 1"]
    engine.assert_not_called()
    result = docs.read_document(source, ocr=True, zh=False)
    assert [(part.location, part.text) for part in result.parts] == [
        ("Page 1", "Page 1"), ("Page 1 · OCR", "Receipt 2714"),
    ]
    logo = docs.read_document(_mixed_pdf(tmp_path / "logo.pdf", 15), ocr=True)
    assert not logo.ocr_pending and [part.text for part in logo.parts] == ["Page 1"]
    engine.assert_called_once()


def test_multiframe_tiff_uses_separate_locations_and_an_overall_limit(
    tmp_path: Path, engine: Mock, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(docs, "_MAX_OCR_PAGES", 2)
    path = tmp_path / "scan.tif"
    path.write_bytes(_photo(3))
    assert docs.read_document(path).ocr_pending
    engine.assert_not_called()
    engine.side_effect = ["first", "second"]
    result = docs.read_document(path, ocr=True, zh=False)
    assert [(item.location, item.text) for item in result.parts[1:]] == [
        ("Image · Frame 1 · OCR", "first"), ("Image · Frame 2 · OCR", "second"),
    ]
    assert engine.call_count == 2 and any("limit" in warning for warning in result.warnings)


def test_word_ocr_reads_only_visible_referenced_uncropped_local_images(
    tmp_path: Path, engine: Mock, monkeypatch: pytest.MonkeyPatch,
) -> None:
    refs = "".join(_rel(key, "media/" + key + ".png") for key in ("first", "deleted", "cropped", "hidden"))
    refs += _rel("linked", "https://invalid.example/a.png", mode="External")
    refs += _rel("invalid", "../media/secret.png")
    source = _archive(tmp_path / "report.docx", {
        "word/document.xml": (
            '<document><p><r><t>Invoice</t></r></p><p>' + _pic("first") + _pic("first")
            + _pic("hidden", "1") + _pic("linked") + _pic("invalid") + _pic("cropped", crop="25000")
            + "<del>" + _pic("deleted") + "</del></p></document>"
        ),
        "word/_rels/document.xml.rels": "<Relationships>" + refs + "</Relationships>",
        **{f"word/media/{key}.png": _photo() for key in ("first", "hidden", "deleted", "cropped", "orphan")},
        "media/secret.png": _photo(),
    })
    reader = Mock(wraps=docs._member)
    monkeypatch.setattr(docs, "_member", reader)
    off = docs.read_document(source)
    assert off.ocr_pending and [part.text for part in off.parts] == ["Invoice"]
    assert not any(call.args[1].endswith(".png") for call in reader.call_args_list)
    active = docs.read_document(source, ocr=True, zh=False)
    assert [call.args[1] for call in reader.call_args_list if call.args[1].endswith(".png")] == ["word/media/first.png"]
    assert active.parts[-1].location == "Paragraph 2 · Picture 1 · OCR"
    engine.assert_called_once()


def test_slide_pictures_and_frame_sequences_share_the_same_budget(
    tmp_path: Path, engine: Mock, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(docs, "_MAX_OCR_PAGES", 2)
    contents = {}
    for pos, extension in enumerate(["png", "tiff", "png"], 1):
        target = f"image{pos}.{extension}"
        contents[f"ppt/slides/slide{pos}.xml"] = f'<sld show="{int(pos != 1)}">' + _pic("picture") + "</sld>"
        contents[f"ppt/slides/_rels/slide{pos}.xml.rels"] = _rel("picture", "../media/" + target)
        contents["ppt/media/" + target] = _photo(2 if pos == 2 else 1)
    result = docs.read_document(_archive(tmp_path / "slides.pptx", contents), ocr=True, zh=False)
    assert engine.call_count == 2 and len(result.parts) == 2
    assert all(part.location.startswith("Slide 2 · Picture 1 · Frame") for part in result.parts)
    assert any("limit" in warning for warning in result.warnings)


def test_cancellation_between_embedded_frames_propagates_instead_of_becoming_a_warning(
    tmp_path: Path, engine: Mock,
) -> None:
    source = _archive(tmp_path / "slides.pptx", {
        "ppt/slides/slide1.xml": "<sld>" + _pic("entry") + "</sld>",
        "ppt/slides/_rels/slide1.xml.rels": _rel("entry", "../media/image.tiff"),
        "ppt/media/image.tiff": _photo(3),
    })

    def check() -> None:
        if engine.called:
            raise studio.Cancelled("stop")

    with pytest.raises(studio.Cancelled):
        docs.read_document(source, ocr=True, check=check)
    engine.assert_called_once()


def test_spreadsheet_only_recognizes_visible_anchors_and_keeps_images_out_of_numeric_data(
    tmp_path: Path, engine: Mock,
) -> None:
    placements = (("visible", 3, 1), ("column", 3, 2), ("row", 2, 0), ("shape", 4, 0))
    anchors = []
    links = []
    for key, row, col in placements:
        picture = _pic(key, hidden="true" if key == "shape" else "false")
        anchors.append(
            f"<oneCellAnchor><from><row>{row}</row><col>{col}</col></from>{picture}</oneCellAnchor>"
        )
        links.append(_rel(key, f"/xl/media/{key}.png"))
    source = _archive(tmp_path / "report.xlsx", {
        "xl/worksheets/sheet1.xml": (
            '<worksheet xmlns:r="urn:r"><cols><col min="3" max="3" hidden="1"/></cols>'
            '<sheetData><row r="1"><c r="A1" t="inlineStr"><is><t>金额</t></is></c></row>'
            '<row r="2"><c r="A2"><v>17</v></c></row><row r="3" hidden="1"/></sheetData>'
            '<drawing r:id="images"/></worksheet>'
        ),
        "xl/worksheets/_rels/sheet1.xml.rels": _rel("images", "../drawings/drawing1.xml", "drawing"),
        "xl/drawings/drawing1.xml": "<wsDr>" + "".join(anchors) + "</wsDr>",
        "xl/drawings/_rels/drawing1.xml.rels": "<Relationships>" + "".join(links) + "</Relationships>",
        **{f"xl/media/{key}.png": _photo() for key, _, _ in placements},
    })
    assert docs.read_document(source).ocr_pending
    table = docs.verified_table(source, hashlib.sha256(source.read_bytes()).hexdigest())
    assert [values for _, values in table] == [[(1, "金额")], [(1, "17")]]
    engine.assert_not_called()
    result = docs.read_document(source, ocr=True, zh=False)
    assert [part.text for part in result.parts] == ["A1 金额", "A2 17", "Receipt 2714"]
    assert result.parts[-1].location == "1 · R4C2 · Picture 1 · OCR"
    engine.assert_called_once()


def test_named_ods_styles_honor_inherited_hidden_properties_and_explicit_visible_overrides(tmp_path: Path) -> None:
    namespaces = 'xmlns:s="urn:style" xmlns:t="urn:table"'
    styles = f"""
        <root {namespaces}>
          <s:style s:family="table" s:name="Hide"><s:table-properties t:display="false"/></s:style>
          <s:style s:family="table" s:name="Inherited" s:parent-style-name="Hide"/>
          <s:style s:family="table" s:name="Show" s:parent-style-name="Hide">
            <s:table-properties t:display="true"/>
          </s:style>
        </root>"""
    content = f"""
        <root {namespaces}>
          <s:style s:family="table-column" s:name="Private"><s:table-column-properties t:visibility="collapse"/></s:style>
          <s:style s:family="table" s:name="Private"><s:table-properties t:display="true"/></s:style>
          <t:table t:style-name="Inherited"><t:table-row><t:table-cell>hidden</t:table-cell></t:table-row></t:table>
          <t:table t:style-name="Show"><t:table-row><t:table-cell>shown</t:table-cell></t:table-row></t:table>
          <t:table t:style-name="Hide" t:display="true">
            <t:table-row><t:table-cell>override</t:table-cell></t:table-row>
          </t:table>
          <t:table t:style-name="Private"><t:table-column t:style-name="Private"/><t:table-column/>
            <t:table-row><t:table-cell>hidden</t:table-cell><t:table-cell>visible</t:table-cell></t:table-row>
          </t:table>
        </root>"""
    result = docs.read_document(_archive(tmp_path / "hidden.ods", {"content.xml": content, "styles.xml": styles}))
    assert [part.text for part in result.parts] == ["shown", "override", "visible"]


def test_office_picture_ocr_needs_a_current_request_and_survives_refresh(
    tmp_path: Path, engine: Mock, monkeypatch: pytest.MonkeyPatch,
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    for key in ("HOME", "USERPROFILE", "LOCALAPPDATA"):
        monkeypatch.setenv(key, str(home))
    monkeypatch.delenv("OPENSKYDIVE_OPENAI_COMPATIBLE_BASE_URL", raising=False)
    monkeypatch.delenv("JIUWENDIVE_STUDIO_START", raising=False)
    source = _archive(tmp_path / "invoice.docx", {
        "word/document.xml": "<document><p>" + _pic("r1") + "</p></document>",
        "word/_rels/document.xml.rels": _rel("r1", "media/scan.png"),
        "word/media/scan.png": _photo(),
    })
    service = studio.Studio(tmp_path / "tools", lambda *_: None, vectors=studio.LocalVectors(home / "absent"))
    try:
        first = service.dispatch("import", {"paths": [str(source)]})
        assert first["stats"]["segments"] == 0
        engine.assert_not_called()
        service.dispatch("refresh", {"ocr": True})
        answer = service.dispatch("ask", {"query": "Receipt"})
        assert "2714" in answer["text"] and "OCR" in answer["citations"][0]["location"]
        assert service.dispatch("refresh", {"ocr": True})["messages"] == [answer]
        assert service.dispatch("refresh", {"ocr": False})["messages"] == [answer]
        with zipfile.ZipFile(source, "a") as archive:
            archive.writestr("docProps/comment.xml", "<changed/>")
        assert service.dispatch("refresh", {})["stats"]["segments"] == 0
        engine.assert_called_once()
    finally:
        service.close()


def test_transparent_pixels_are_not_revealed_to_the_native_recognizer(tmp_path: Path, engine: Mock) -> None:
    image = Image.new("RGBA", (30, 18), "white")
    image.putpixel((3, 2), (0, 0, 0, 0))
    image.putpixel((4, 2), (0, 0, 0, 255))
    path = tmp_path / "transparent.png"
    image.save(path)
    docs.read_document(path, ocr=True)
    engine.assert_called_once()
    with Image.open(io.BytesIO(engine.call_args.args[0])) as clean:
        assert clean.getpixel((3, 2)) == (255, 255, 255)
        assert clean.getpixel((4, 2)) == (0, 0, 0)
