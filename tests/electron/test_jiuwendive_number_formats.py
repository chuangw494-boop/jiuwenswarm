# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Check workbook cell formats as both displayed evidence and inputs to local arithmetic."""

from __future__ import annotations

import zipfile
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import Mock
from xml.etree import ElementTree as xml

import pytest

from jiuwenswarm.channels.desktop.electron import jiuwendive_documents as documents
from jiuwenswarm.channels.desktop.electron import jiuwendive_studio as studio

pytestmark = pytest.mark.unit


@pytest.fixture
def desk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[studio.Studio]:
    home = tmp_path / "home"
    home.mkdir()
    for key in ("HOME", "LOCALAPPDATA", "USERPROFILE"):
        monkeypatch.setenv(key, str(home))
    monkeypatch.delenv("JIUWENDIVE_STUDIO_START", raising=False)
    monkeypatch.delenv("OPENSKYDIVE_OPENAI_COMPATIBLE_BASE_URL", raising=False)
    service = studio.Studio(tmp_path / "tools", lambda *_: None, vectors=studio.LocalVectors(home / "absent"))
    service.reader.complete = Mock(side_effect=AssertionError("Arithmetic must not call a model."))
    try:
        yield service
    finally:
        service.close()


def _styles(formats: list[int | str]) -> bytes:
    styles = xml.Element("styleSheet")
    custom = xml.SubElement(styles, "numFmts")
    cells = xml.SubElement(styles, "cellXfs")
    xml.SubElement(cells, "xf", numFmtId="0")
    for idx, spec in enumerate(formats, 164):
        key = str(spec) if isinstance(spec, int) else str(idx)
        if isinstance(spec, str):
            xml.SubElement(custom, "numFmt", numFmtId=key, formatCode=spec)
        xml.SubElement(cells, "xf", numFmtId=key)
    return xml.tostring(styles, encoding="utf-8")


def _workbook(
    folder: Path, formats: list[int | str], records: list[list[tuple[str, int, str]]],
    *, epoch_1904: bool = False, placement: str = "cell", title: str = "金额",
) -> Path:
    path = folder / "明细.xlsx"
    sheet = xml.Element("worksheet")
    if placement == "column":
        xml.SubElement(xml.SubElement(sheet, "cols"), "col", min="1", max="1", style="1")
    rows = xml.SubElement(sheet, "sheetData")
    first = xml.SubElement(rows, "row", r="1")
    for column, header in zip("ABC", (title, "备注", "比率")):
        cell = xml.SubElement(first, "c", r=column + "1", t="inlineStr")
        xml.SubElement(xml.SubElement(cell, "is"), "t").text = header
    for offset, record in enumerate(records, 2):
        row = xml.SubElement(rows, "row", r=str(offset))
        if placement == "row":
            row.attrib.update(s="1", customFormat="1")
        for col, (value, style, kind) in zip("ABC", record):
            item = xml.SubElement(row, "c", r=col + str(offset), t=kind)
            if placement == "cell" or style != 1:
                item.set("s", str(style))
            xml.SubElement(item, "v").text = value
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("xl/workbook.xml", (
            f'<workbook xmlns:r="urn:rel"><workbookPr date1904="{int(epoch_1904)}"/>'
            '<sheets><sheet name="一月" r:id="data"/></sheets></workbook>'
        ))
        archive.writestr("xl/_rels/workbook.xml.rels", (
            '<Relationships><Relationship Id="data" Target="worksheets/sheet1.xml"/></Relationships>'
        ))
        archive.writestr("xl/worksheets/sheet1.xml", xml.tostring(sheet, encoding="utf-8"))
        if formats:
            archive.writestr("xl/styles.xml", _styles(formats))
    return path


def _sum(desk: studio.Studio, source: Path, header: str = "金额") -> dict:
    desk.dispatch("import", {"paths": [str(source)]})
    return desk.dispatch("ask", {"query": f"明细.xlsx 的{header}合计是多少"})


@pytest.mark.parametrize(("spec", "value", "expected", "epoch_1904"), [
    (14, "1", "1900-01-01", False),
    (14, "59", "1900-02-28", False),
    (14, "61", "1900-03-01", False),
    ("yyyy-mm-dd", "0", "1904-01-01", True),
    ('yyyy"年"m"月"d"日"', "46027", "2026-01-05", False),
    ("yyyy-mm-dd hh:mm:ss", "46027.5", "2026-01-05T12:00:00", False),
    (22, "0.25", "1904-01-01T06:00:00", True),
    (20, "0.75", "18:00:00", False),
    (46, "1.5", "36:00:00", False),
    (9, "0.3", "30%", False),
    ("0.000%", "-0.00125", "-0.125%", False),
])
def test_temporal_and_percentage_cells_display_correctly_but_are_never_added_as_serials(
    desk: studio.Studio, tmp_path: Path, spec: int | str, value: str, expected: str, epoch_1904: bool,
) -> None:
    source = _workbook(tmp_path, [spec], [[(value, 1, "n")]], epoch_1904=epoch_1904)
    doc = documents.read_document(source)
    assert doc.parts[1].text == "A2 " + expected and not doc.warnings
    with pytest.raises(studio.StudioError, match="日期|百分比"):
        _sum(desk, source)
    assert not desk.state()["messages"]


@pytest.mark.parametrize(("spec", "unit"), [
    (0, ""), (4, ""), (40, ""), ("#,##0.000", ""), ("#,##0.00;[Red](#,##0.00)", ""),
    (7, " USD"), ('"$"#,##0.00', " USD"), ("[$$-409]#,##0.00", " USD"),
    ("[$¥-804]#,##0.00", " 元"), ("￥#,##0.00", " 元"), ('#,##0.00"元"', " 元"),
    ('"€"#,##0.00;[Red]("€"#,##0.00)', " EUR"),
])
def test_number_format_does_not_round_or_remove_a_negative_sign(
    desk: studio.Studio, tmp_path: Path, spec: int | str, unit: str,
) -> None:
    source = _workbook(tmp_path, [spec, 14, 10], [
        [("1500.237", 1, "n"), ("46027", 2, "n"), ("0.02", 3, "n")],
        [("-50.12", 1, "n"), ("2026-01-06", 0, "d"), ("0.45", 3, "n")],
    ])
    original = source.read_bytes()
    answer = _sum(desk, source)
    assert f"合计 1450.117{unit}，" in answer["text"]
    assert f"最小值 -50.12{unit}，" in answer["text"]
    assert "2026-01-05" in answer["citations"][0]["excerpt"]
    assert "2026-01-06" in answer["citations"][1]["excerpt"]
    assert "45%" in answer["citations"][1]["excerpt"] and source.read_bytes() == original


@pytest.mark.parametrize("placement", ["row", "column"])
def test_implicit_cell_format_cannot_turn_an_inherited_date_into_an_amount(
    desk: studio.Studio, tmp_path: Path, placement: str,
) -> None:
    source = _workbook(tmp_path, [14], [[("46027", 1, "n")]], placement=placement)
    assert "2026-01-05" in documents.read_document(source).parts[1].text
    with pytest.raises(studio.StudioError):
        _sum(desk, source)


@pytest.mark.parametrize(("first", "second", "header"), [
    ('"$"#,##0.00', '"¥"#,##0.00', "金额"),
    ('"€"#,##0.00', 7, "金额"),
    (7, 0, "金额"),
    (7, 7, "金额（元）"),
])
def test_mixed_currencies_missing_units_and_conflicting_headers_are_rejected(
    desk: studio.Studio, tmp_path: Path, first: int | str, second: int | str, header: str,
) -> None:
    source = _workbook(tmp_path, [first, second], [[("10", 1, "n")], [("20", 2, "n")]], title=header)
    with pytest.raises(studio.StudioError, match="货币"):
        _sum(desk, source)
    assert not desk.state()["messages"]


@pytest.mark.parametrize(("spec", "value"), [
    ("0.00E+00", "2400"), ('0.00"万"', "3400"), ("#,##0,", "120000"),
    ('"$"0.00;("€"0.00)', "-10"), (14, "60"), (14, "1e100000"),
    (999, "400"), ("[>=1000]0.0;0", "400"), ("[$¥-411]#,##0", "400"),
])
def test_unsupported_or_ambiguous_formats_are_not_exposed_as_plain_numbers(
    desk: studio.Studio, tmp_path: Path, spec: int | str, value: str,
) -> None:
    source = _workbook(tmp_path, [spec], [[(value, 1, "n")]])
    doc = documents.read_document(source)
    assert doc.warnings and value not in doc.parts[1].text
    with pytest.raises(studio.StudioError):
        _sum(desk, source)
    assert not desk.state()["messages"]


def test_general_values_without_a_styles_part_still_use_decimal_arithmetic(
    desk: studio.Studio, tmp_path: Path,
) -> None:
    source = _workbook(tmp_path, [], [[("0.1", 0, "n")], [("0.2", 0, "n")]])
    assert "合计 0.3" in _sum(desk, source)["text"]
