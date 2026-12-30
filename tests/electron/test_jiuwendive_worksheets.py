# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Real workbook selection, deterministic arithmetic, and provenance through the file assistant."""

from __future__ import annotations

import hashlib
import zipfile
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import Mock
from xml.etree import ElementTree as xml

import pytest

from jiuwenswarm.channels.desktop.electron import jiuwendive_documents as documents
from jiuwenswarm.channels.desktop.electron import jiuwendive_studio as studio

pytestmark = pytest.mark.unit
_NAMES = ("差旅费", "一月", "Travel", "Travel Fees", "Compare", "查重", "费用", "公式", "隐藏资料", "Private")


@pytest.fixture
def desk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[studio.Studio]:
    home = tmp_path / "home"
    home.mkdir()
    for key in ("HOME", "USERPROFILE", "LOCALAPPDATA"):
        monkeypatch.setenv(key, str(home))
    monkeypatch.delenv("JIUWENDIVE_STUDIO_START", raising=False)
    monkeypatch.delenv("OPENSKYDIVE_OPENAI_COMPATIBLE_BASE_URL", raising=False)
    service = studio.Studio(tmp_path / "tools", lambda *_: None, vectors=studio.LocalVectors(home / "absent"))
    service.reader.address = ("127.0.0.1", 9000, "local-test")
    service.reader.complete = Mock(side_effect=AssertionError("A worksheet request must never call a model."))
    try:
        yield service
    finally:
        service.reader.complete.assert_not_called()
        service.close()


def _sheet(title: str, number: int) -> bytes:
    root = xml.Element("worksheet")
    columns = xml.SubElement(root, "cols")
    xml.SubElement(columns, "col", min="6", max="6", hidden="1")
    xml.SubElement(columns, "col", min="7", max="7", width="0")
    rows = xml.SubElement(root, "sheetData")
    for row_id, team in enumerate(("", "销售", "隐藏", "行政", "销售", "不可见"), 1):
        row = xml.SubElement(rows, "row", r=str(row_id))
        if row_id == 3:
            row.set("hidden", "true")
        if row_id == 6:
            row.set("ht", "0.00")
        values = [team, number, number * 10, {"销售": "Sales", "行政": "HR"}.get(team, "Private"), number, 9797, 8787]
        if row_id == 1:
            values = ["部门", "金额", "费用", "Department", "Amount", "金额", "Amount"]
        for column, value in zip("ABCDEFG", values):
            cell = xml.SubElement(row, "c", r=f"{column}{row_id}")
            if isinstance(value, str):
                cell.set("t", "inlineStr")
                xml.SubElement(xml.SubElement(cell, "is"), "t").text = value
                continue
            if column == "B" and row_id == 2:
                if title == "公式":
                    xml.SubElement(cell, "f").text = "100+100"
                elif title == "异常":
                    cell.set("t", "e")
                elif title == "样式":
                    cell.set("s", "300")
            xml.SubElement(cell, "v").text = str(value)
    return xml.tostring(root, encoding="utf-8")


def _book(desk: studio.Studio, path: Path, names: tuple[str, ...] = _NAMES) -> Path:
    manifest = xml.Element("workbook")
    sheets = xml.SubElement(manifest, "sheets")
    relations = xml.Element("Relationships")
    with zipfile.ZipFile(path, "w") as archive:
        for index, name in enumerate(names, 1):
            state = {"隐藏资料": "hidden", "Private": "veryHidden"}.get(name, "visible")
            sheet = xml.SubElement(sheets, "sheet", name=name, state=state)
            sheet.set("{urn:rel}id", f"ref{index}")
            # Deliberately make member order and manifest order disagree.
            target = f"worksheets/sheet{len(names) + 1 - index}.xml"
            xml.SubElement(relations, "Relationship", Id=f"ref{index}", Target=target)
            archive.writestr("xl/" + target, _sheet(name, index))
        archive.writestr("xl/workbook.xml", xml.tostring(manifest, encoding="utf-8"))
        archive.writestr("xl/_rels/workbook.xml.rels", xml.tostring(relations))
    desk.dispatch("import", {"paths": [str(path)]})
    return path


def _ask(desk: studio.Studio, query: str) -> dict:
    return desk.dispatch("ask", {"query": query})


@pytest.mark.parametrize(("query", "title", "expected"), [
    ("在《差旅费》工作表按部门汇总金额", "差旅费", "销售 · 2 条 · 合计 2"),
    ("汇总《一月》表的费用", "一月", "合计 60"),
    ("Sum Amount in sheet 'Travel'", "Travel", "Total 9"),
    ("Ｓｕｍ　Ａｍｏｕｎｔ　ｉｎ　ｓｈｅｅｔ　＇ｔＲａｖＥｌ＇", "Travel", "Total 9"),
    ("Please sum Amount on the “Travel Fees” worksheet group by Department", "Travel Fees", "Sales · 2 rows · Total 8"),
    ("在「查重」工作表里合计金额", "查重", "合计 18"),
    ("Sum Amount in worksheet named 'Compare'", "Compare", "Total 15"),
    ("汇总《费用》表的费用", "费用", "合计 210"),
    ("在《费用表.xlsx》的《一月》表里求和费用", "一月", "合计 60"),
    ("费用表.xlsx 的差旅费工作表按部门汇总金额", "差旅费", "行政 · 1 条 · 合计 1"),
    ("在工作表差旅费中汇总金额", "差旅费", "合计 3"),
    ("差旅费工作表按部门汇总金额", "差旅费", "合计 3"),
    ("汇总一月表的费用", "一月", "合计 60"),
    ("Sum Amount from the Travel sheet", "Travel", "Total 9"),
    ("Sum Amount by Department in sheet Travel", "Travel", "Sales · 2 rows · Total 6"),
])
def test_select_exact_visible_sheet_and_cite_only_its_rows(
    desk: studio.Studio, tmp_path: Path, query: str, title: str, expected: str,
) -> None:
    path = _book(desk, tmp_path / "费用表.xlsx")
    before = path.read_bytes()
    answer = _ask(desk, query)
    assert answer["mode"] == "本地表格计算"
    assert answer["question"] == " ".join(query.split())
    assert title in answer["text"].splitlines()[0]
    assert expected in answer["text"]
    citations = answer["citations"]
    assert [row["location"] for row in citations] == [f"{title} · 第 {i} 行" for i in (2, 4, 5)]
    for citation in citations:
        assert citation["name"] == path.name
        assert not any(secret in citation["excerpt"] for secret in ("9797", "8787", "隐藏", "不可见"))
    assert path.read_bytes() == before



@pytest.mark.parametrize(("query", "message"), [
    ("金额合计", "可见工作表"),
    ("Sum Amount", "visible worksheets"),
    ("Sum Amount in sheet 'Trav'", "exact name"),
    ("Sum Amount in sheet 'Private'", "exact name"),
    ("在《隐藏资料》工作表合计金额", "完全匹配"),
    ("汇总《一》表的费用", "完全匹配"),
    ("汇总《一月》表和《费用》表的金额", "一张可见工作表"),
    ("在《一月》和《差旅费》工作表按部门汇总金额", "一张可见工作表"),
    ("Sum Amount in sheet 'Travel' and worksheet 'Travel Fees'", "exactly one"),
    ("Sum Amount in sheet 'Travel', 'Amount'", "exactly one"),
    ("Sum Amount in sheet 'Travel' for Sales only", "filters"),
    ("Sum Amount in sheet '公式'", "formulas"),
    ("Sum Missing in sheet 'Travel'", "column header"),
    ("汇总工作表“”的金额", "一张可见工作表"),
    ("在《差旅费》工作表只合计销售的金额", "筛选"),
    ("在《差旅费》工作表按不存在的列汇总金额", "分组"),
    ("汇总《公式》表的金额", "公式"),
])
def test_missing_invisible_inexact_or_combined_sheets_never_guess(
    desk: studio.Studio, tmp_path: Path, query: str, message: str,
) -> None:
    _book(desk, tmp_path / "账本.xlsx")
    with pytest.raises(studio.StudioError, match=message) as error:
        _ask(desk, query)
    assert "Private" not in str(error.value) and "隐藏资料" not in str(error.value)
    assert desk.state()["messages"] == []


def test_multiple_workbooks_need_an_explicit_file_and_do_not_match_sheet_names(
    desk: studio.Studio, tmp_path: Path,
) -> None:
    _book(desk, tmp_path / "Travel.xlsx", ("Travel",))
    _book(desk, tmp_path / "Ledger.xlsx", ("Other", "Travel"))
    with pytest.raises(studio.StudioError, match="filename"):
        _ask(desk, "Sum Amount in sheet 'Travel'")
    reply = _ask(desk, "Sum Amount in sheet 'Travel' of Ledger.xlsx")
    assert "Total 6" in reply["text"]
    assert {row["name"] for row in reply["citations"]} == {"Ledger.xlsx"}
    with pytest.raises(studio.StudioError):
        _ask(desk, "Sum Amount in sheet 'Travel' of Missing.xlsx")


@pytest.mark.parametrize("other", ["AllLedger.xlsx", "Ledger.xlsxall", "Ledger.xlsx.unknown", '"All Ledger.xlsx"'])
def test_filename_substrings_never_resolve_to_a_different_workbook(
    desk: studio.Studio, tmp_path: Path, other: str,
) -> None:
    _book(desk, tmp_path / "Ledger.xlsx")
    with pytest.raises(studio.StudioError, match="filename"):
        _ask(desk, f"Sum Amount in sheet 'Travel' of {other}")
    assert desk.state()["messages"] == []


def test_old_excel_must_not_fall_through_to_a_different_workbook_or_a_model(
    desk: studio.Studio, tmp_path: Path,
) -> None:
    old = tmp_path / "费用表.xls"
    old.write_bytes(b"unsupported XLS")
    desk.dispatch("import", {"paths": [str(old)]})
    with pytest.raises(studio.StudioError, match="XLSX"):
        _ask(desk, "汇总金额")
    _book(desk, tmp_path / "费用表.xlsx", ("隐藏资料", "一月", "Private"))
    for query in ("汇总费用表.XLS 的费用", "汇总费用表.xls的《一月》表的费用", "汇总费用表的费用",
                  "Sum Amount from other.xls", "汇总费用表．ｘｌｓ的金额"):
        with pytest.raises(studio.StudioError, match="XLSX"):
            _ask(desk, query)
    assert "合计 60" in _ask(desk, "汇总费用表.xlsx 的费用")["text"]


def test_single_visible_workbook_and_csv_remain_distinct(desk: studio.Studio, tmp_path: Path) -> None:
    _book(desk, tmp_path / "费用表.xlsx", ("隐藏资料", "一月", "Private"))
    assert "合计 60" in _ask(desk, "汇总费用表.xlsx 的费用")["text"]
    with pytest.raises(studio.StudioError, match="完全匹配"):
        _ask(desk, "汇总《二月》表的费用")
    csv = tmp_path / "台账.csv"
    csv.write_text("费用\n80\n", encoding="utf-8")
    desk.dispatch("import", {"paths": [str(csv)]})
    assert "合计 60" in _ask(desk, "汇总《一月》表的费用")["text"]
    assert "合计 80" in _ask(desk, "汇总台账.csv 的费用")["text"]
    with pytest.raises(studio.StudioError, match="XLSX"):
        _ask(desk, "汇总台账.csv 的《一月》表的费用")
    with pytest.raises(ValueError, match="CSV"):
        documents.verified_table(csv, hashlib.sha256(csv.read_bytes()).hexdigest(), sheet="一月")


@pytest.mark.parametrize("title", ["公式", "异常", "样式"])
def test_only_the_selected_sheet_must_have_supported_cells(
    desk: studio.Studio, tmp_path: Path, title: str,
) -> None:
    _book(desk, tmp_path / "明细.xlsx", (title, "正常"))
    assert "合计 6" in _ask(desk, "汇总《正常》表的金额")["text"]
    with pytest.raises(studio.StudioError, match="公式|特殊值"):
        _ask(desk, f"汇总《{title}》表的金额")


def test_normalized_collision_is_not_an_exact_selection(desk: studio.Studio, tmp_path: Path) -> None:
    _book(desk, tmp_path / "Ledger.xlsx", ("Travel", "ＴＲＡＶＥＬ", "Other"))
    with pytest.raises(studio.StudioError, match="normalization"):
        _ask(desk, "Sum Amount in sheet 'Travel'")
    assert "Total 9" in _ask(desk, "Sum Amount in sheet 'Other'")["text"]


def test_partial_index_cannot_support_totals_for_a_later_sheet(
    desk: studio.Studio, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(documents, "_MAX_PARTS", 6)
    _book(desk, tmp_path / "账本.xlsx", ("差旅费", "一月"))
    with pytest.raises(studio.StudioError, match="未完整索引"):
        _ask(desk, "汇总《一月》表的费用")
    assert desk.state()["messages"] == []


def test_spoken_calculation_and_stale_workbook_are_checked_on_every_request(
    desk: studio.Studio, tmp_path: Path,
) -> None:
    path = _book(desk, tmp_path / "明细.xlsx")
    result = desk.dispatch("voiceAsk", {"text": "在知识库里查一下在差旅费工作表按部门汇总金额"})
    answer = result["messages"][-1]
    assert "销售 · 2 条 · 合计 2" in answer["text"]
    assert answer["citations"][-1]["location"] == "差旅费 · 第 5 行"
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    path.write_bytes(path.read_bytes() + b"modified")
    with pytest.raises(ValueError, match="变动"):
        documents.verified_table(path, digest, sheet="差旅费")
    with pytest.raises(studio.StudioError, match="变动|变化"):
        _ask(desk, "在《差旅费》工作表按部门汇总金额")



@pytest.mark.parametrize(("state", "reference", "target"), [
    ("hidden", "other", "worksheets/sheet1.xml"),
    ("visible", "other", "worksheets/sheet1.xml"),
    ("visible", "missing", "worksheets/sheet2.xml"),
    ("visible", "main", "worksheets/sheet2.xml"),
])
def test_broken_manifest_cannot_alias_hidden_rows_or_silently_remove_a_sheet(
    tmp_path: Path, state: str, reference: str, target: str,
) -> None:
    path = tmp_path / "mismatch.xlsx"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("xl/workbook.xml", (
            '<workbook xmlns:r="urn:rel"><sheets><sheet name="One" r:id="main"/>'
            f'<sheet name="Two" r:id="{reference}" state="{state}"/></sheets></workbook>'
        ))
        archive.writestr("xl/_rels/workbook.xml.rels", (
            '<Relationships><Relationship Id="main" Target="worksheets/sheet1.xml"/>'
            f'<Relationship Id="other" Target="{target}"/></Relationships>'
        ))
        archive.writestr("xl/worksheets/sheet1.xml", _sheet("One", 1))
        archive.writestr("xl/worksheets/sheet2.xml", _sheet("Two", 2))
    assert not documents.read_document(path).parts
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    with pytest.raises(ValueError):
        documents.verified_table(path, digest, sheet="One")
    with pytest.raises(ValueError):
        documents.verified_table(path, digest)


def test_implicit_hidden_rows_respect_explicit_visibility(tmp_path: Path) -> None:
    path = tmp_path / "height.xlsx"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("xl/worksheets/sheet1.xml", (
            '<worksheet><sheetFormatPr zeroHeight="1"/><sheetData>'
            '<row r="1" ht="12"><c r="A1"><v>金额</v></c></row>'
            '<row r="2"><c r="A2"><v>8000</v></c></row>'
            '<row r="3" hidden="0"><c r="A3"><v>25</v></c></row>'
            '<row r="4" ht="10"><c r="A4"><v>30</v></c></row>'
            '<row r="5" ht="12" hidden="1"><c r="A5"><v>9000</v></c></row>'
            '</sheetData></worksheet>'
        ))
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    rows = documents.verified_table(path, digest)
    assert [row[1] for row in rows] == [[(1, "金额")], [(1, "25")], [(1, "30")]]



def test_worksheet_title_does_not_override_response_language_or_row_position(
    desk: studio.Studio, tmp_path: Path,
) -> None:
    _book(desk, tmp_path / "workbook.xlsx", ("Total", "合计", "Travel · 字符 1–7"))
    assert "合计 3" in _ask(desk, "在《Total》工作表汇总金额")["text"]
    assert "Total 6" in _ask(desk, "In sheet '合计', sum Amount")["text"]
    reply = _ask(desk, "Sum Amount in sheet 'Travel · 字符 1–7'")
    assert "Total 9" in reply["text"]
    assert reply["citations"][0]["location"] == "Travel · 字符 1–7 · 第 2 行"
