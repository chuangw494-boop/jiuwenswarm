# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Exercise real table extraction, citations and spoken arithmetic with temporary user data."""

from __future__ import annotations

import csv
import zipfile
from pathlib import Path
from unittest.mock import Mock

import pytest

from jiuwenswarm.channels.desktop.electron import jiuwendive_documents as documents
from jiuwenswarm.channels.desktop.electron import jiuwendive_studio as studio

pytestmark = pytest.mark.unit


@pytest.fixture
def desk(tmp_path, monkeypatch):
    monkeypatch.delenv("OPENSKYDIVE_OPENAI_COMPATIBLE_BASE_URL", raising=False)
    monkeypatch.delenv("JIUWENDIVE_STUDIO_START", raising=False)
    item = studio.Studio(tmp_path / "tools", lambda *_: None, vectors=studio.LocalVectors(tmp_path / "no-model"))
    item.reader.complete = Mock(side_effect=AssertionError("calculation must not call a model"))
    try:
        yield item
    finally:
        item.close()


def load(desk, tmp_path, contents, name="费用表.csv"):
    path = tmp_path / name
    path.write_text(contents, encoding="utf-8")
    desk.dispatch("import", {"paths": [str(path)]})
    return path


def ask(desk, query):
    return desk.dispatch("ask", {"query": query})


@pytest.mark.parametrize(("query", "result"), [
    ("采购明细.csv 的金额合计是多少？", "合计 240 元"),
    ("总数量是多少？", "合计 28"),
    ("采购总金额是多少", "平均 120 元"),
    ("采购平均单价", "平均 10.5 元"),
    ("采购明细一共花了多少钱？", "合计 240 元"),
    ("采购明细的单价最大值是多少", "最大值 15 元"),
    ("按品项汇总金额", "活页纸 · 1 条 · 合计 120 元"),
    ("按“品项”分组计算平均单价", "文件夹 · 1 条 · 合计 6 元"),
])
def test_example_arithmetic(desk, query, result):
    desk.dispatch("example", {})
    answer = ask(desk, query)
    assert answer["mode"] == "本地表格计算" and result in answer["text"]
    assert [r["location"] for r in answer["citations"]] == ["第 2 行", "第 3 行"]
    assert all(r["name"] == "采购明细.csv" for r in answer["citations"])


def test_voice_query_uses_decimal_and_real_quoted_fields(desk, tmp_path):
    source = load(desk, tmp_path, '部门,说明,金额（元）\n行政,"报价 | 含税,折后","1,200.11"\n产品,采购,0.12\n行政,冲销,(50)\n')
    snapshot = source.read_bytes()
    state = desk.dispatch("voiceAsk", {"text": "在知识库里查一下按部门汇总金额"})
    answer = state["messages"][-1]
    assert "合计 1150.23 元" in answer["text"]
    assert "行政 · 2 条 · 合计 1150.11 元" in answer["text"]
    assert "产品 · 1 条 · 合计 0.12 元" in answer["text"]
    assert source.read_bytes() == snapshot
    assert answer["question"] == "按部门汇总金额"


def test_tsv_and_fractional_mean_do_not_round_the_sum(desk, tmp_path):
    load(desk, tmp_path, "Item\tAmount\nA\t0.1\nB\t0.2\nC\t0.01\n", "annual.tsv")
    result = ask(desk, "What is the average amount in annual.tsv?")
    assert "合计 0.31" in result["text"] and "约 0.103333" in result["text"]


def test_large_results_retain_citations_to_the_first_and_last_rows(desk, tmp_path):
    load(desk, tmp_path, "金额\n" + "\n".join(map(str, range(1, 101))))
    result = ask(desk, "金额合计")
    assert "合计 5050" in result["text"] and "100 条" in result["text"]
    assert len(result["citations"]) == 24 and result["citations"][-1]["location"] == "第 101 行"
    last = result["citations"][-1]
    view = desk.dispatch("preview", {"fileId": last["fileId"], "segmentId": last["segmentId"]})
    assert view["parts"][-1]["text"] == "100"


@pytest.mark.parametrize(("body", "query"), [
    ("金额,金额\n11,22\n", "金额合计"),
    ("品项,金额\n发票,10\n合同,\n", "金额合计"),
    ("品项,金额\n发票,10\n小计,10\n", "合计金额"),
    ("品项,金额\n发票,10\n总计,10\n", "合计金额"),
    ("金额\n¥20\n$21\n", "金额合计"),
    ("金额\n¥20\n21\n", "金额合计"),
    ("金额\n23\n=1+2\n", "金额合计"),
    ("金额\n123.456\n1e10000\n", "金额合计"),
    ("金额\n123\n", "2026年1月的金额合计"),
    ("金额\n123\n", "只计算产品部的金额合计"),
    ("金额\n123\n", "按不存在的列汇总金额"),
    ("金额,单价\n123,10\n", "金额和单价的合计"),
    ("部门,金额\n,123\n", "按部门汇总金额"),
    ("金额\n", "金额合计"),
    ("金额\n1,000\n1,001\n", "按部门汇总金额"),
    ("金额\n1,000\n1,001\n", "金额合计"),
    ("金额\n10\n99,2\n", "合计金额"),
])
def test_ambiguous_or_partial_calculation_never_returns_a_guess(desk, tmp_path, body, query):
    load(desk, tmp_path, body)
    with pytest.raises(studio.StudioError):
        ask(desk, query)
    assert desk.state()["messages"] == []


def spreadsheet(tmp_path: Path, *, formula=False, multi=False) -> Path:
    path = tmp_path / "项目.xlsx"
    expression = "<f>SUM(C1:C4)</f>" if formula else ""
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("xl/worksheets/sheet1.xml",
                         '<worksheet><cols><col min="2" max="2" hidden="1"/></cols><sheetData>'
                         '<row r="1"><c r="A1"><v>部门</v></c><c r="B1"><v>金额</v></c><c r="C1"><v>金额（元）</v></c></row>'
                         '<row r="2"><c r="A2"><v>产品</v></c><c r="B2"><v>99</v></c><c r="C2"><v>0.1</v></c></row>'
                         '<row r="3" hidden="true"><c r="C3"><v>888</v></c></row>'
                         f'<row r="4"><c r="A4"><v>产品</v></c><c r="C4">{expression}<v>0.2</v></c></row>'
                         '</sheetData></worksheet>')
        if multi:
            archive.writestr("xl/worksheets/sheet2.xml", "<worksheet/>")
    return path


def test_xlsx_uses_only_visible_coordinates_and_no_hidden_data(desk, tmp_path):
    source = spreadsheet(tmp_path)
    desk.dispatch("import", {"paths": [str(source)]})
    answer = ask(desk, "按部门汇总金额")
    assert "合计 0.3 元" in answer["text"] and "平均 0.15 元" in answer["text"]
    assert answer["citations"][-1]["location"].endswith("第 4 行")
    assert "888" not in answer["text"] and "99" not in answer["citations"][0]["excerpt"]


@pytest.mark.parametrize("option", ["formula", "multi"])
def test_no_formula_execution_or_silent_selection_of_first_sheet(desk, tmp_path, option):
    source = spreadsheet(tmp_path, **{option: True})
    desk.dispatch("import", {"paths": [str(source)]})
    with pytest.raises(studio.StudioError):
        ask(desk, "金额合计")


def test_changed_files_and_partial_indexes_are_not_summed(desk, tmp_path, monkeypatch):
    source = load(desk, tmp_path, "金额\n1\n2\n")
    source.write_text("金额\n1\n22\n", encoding="utf-8")
    with pytest.raises(studio.StudioError):
        ask(desk, "金额合计")
    desk.dispatch("refresh", {})
    monkeypatch.setattr(documents, "_MAX_PARTS", 2)
    with pytest.raises(studio.StudioError):
        ask(desk, "金额合计")


def test_multiple_tables_require_disambiguation(desk, tmp_path):
    load(desk, tmp_path, "金额\n40\n", "甲部.csv")
    load(desk, tmp_path, "金额\n60\n", "乙部.csv")
    with pytest.raises(studio.StudioError):
        ask(desk, "金额合计")
    assert "合计 40" in ask(desk, "甲部.csv 的金额合计")["text"]
    assert "合计 60" in ask(desk, "乙部的金额合计")["text"]


def test_csv_export_treats_user_labels_as_text(desk, tmp_path):
    path = tmp_path / "费.csv"
    with path.open("w", encoding="utf-8", newline="") as sink:
        csv.writer(sink).writerows([["部门", "金额"], ["A | B", "120"], ["A | B", "100"]])
    desk.dispatch("import", {"paths": [str(path)]})
    result = ask(desk, "按部门汇总金额")
    assert "A | B · 2 条 · 合计 220" in result["text"]
    assert desk.dispatch("exportResult", {"resultId": result["id"], "format": "csv"})
