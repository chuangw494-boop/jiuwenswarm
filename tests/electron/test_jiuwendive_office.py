# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Native, passive Office exports of synthetic file-studio results."""

from __future__ import annotations

import io
import zipfile
from contextlib import closing
from copy import deepcopy
from pathlib import Path
from xml.etree import ElementTree as xml

import pytest

from jiuwenswarm.channels.desktop.electron import jiuwendive_documents as documents
from jiuwenswarm.channels.desktop.electron import jiuwendive_office as office
from jiuwenswarm.channels.desktop.electron import jiuwendive_studio as studio

pytestmark = pytest.mark.unit
_WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_EXCEL = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_FORMATS = ("docx", "xlsx")


def _result() -> dict:
    return {
        "id": "a" * 32, "question": "报销凭证有什么要求？", "mode": "关键词检索 · 原文",
        "text": "使用电子发票 [1]。", "warnings": ["以下结果只包含可读取的正文。"],
        "citations": [{
            "fileId": "b" * 32, "segmentId": 836691, "name": "报销凭证.docx",
            "location": "第 13 段", "excerpt": "请提交电子发票和出差审批记录。",
        }],
    }


def _unpack(content: bytes) -> dict[str, xml.Element]:
    assert 0 < len(content) <= 4 * 1024 * 1024
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        assert archive.testzip() is None
        assert all(name.endswith((".xml", ".rels")) for name in archive.namelist())
        return {name: xml.fromstring(archive.read(name)) for name in archive.namelist()}


def _text(parts: dict[str, xml.Element]) -> str:
    return "\n".join(node.text or "" for root in parts.values() for node in root.findall(".//{*}t"))


@pytest.mark.parametrize("kind", _FORMATS)
def test_two_formats_preserve_visible_provenance_only(kind: str) -> None:
    answer = _result()
    answer.update(path="/home/private-vault", _versions={"source": "secret-path"}, userId="internal-profile")
    answer["citations"][0]["path"] = "C:/internal-index/finance"
    original = deepcopy(answer)
    payload = office.export_office(answer, kind)
    assert answer == original
    assert office.export_office(original, kind) == payload
    parts = _unpack(payload)
    body = _text(parts)
    source = answer["citations"][0]
    for value in (answer["question"], answer["text"], answer["mode"], answer["warnings"][0],
                  source["name"], source["location"], source["excerpt"], "资料来源", "注意事项"):
        assert value in body
    full = b"".join(xml.tostring(node, encoding="utf-8") for node in parts.values())
    for private in ("private-vault", "internal-index", "secret-path", "internal-profile",
                    answer["id"], source["fileId"], str(source["segmentId"])):
        assert private.encode() not in full


@pytest.mark.parametrize("kind", _FORMATS)
def test_untrusted_text_remains_literal_and_all_relationships_are_internal(kind: str) -> None:
    lines = [
        '=HYPERLINK("https://invalid.test","name")', "+3+4", "-45", "@SUM(A1:A5)",
        '</t></is><f>42</f><is><t> & "报告"', "{ DDEAUTO invalid }",
    ]
    answer = _result() | {"text": "\n".join(lines)}
    parts = _unpack(office.export_office(answer, kind))
    assert all(line in _text(parts) for line in lines)
    for name, root in parts.items():
        if name.endswith(".rels"):
            for link in root:
                assert not link.get("TargetMode")
                assert not any(x in link.get("Target") for x in (":", "\\", ".."))
        assert not any(root.findall(".//{*}" + tag) for tag in ("f", "hyperlink", "instrText", "externalLink"))
    if kind == "docx":
        fields = [f.get(_WORD + "instr") for root in parts.values() for f in root.iter(_WORD + "fldSimple")]
        assert fields == ["PAGE"]
    else:
        cells = [c for root in parts.values() for c in root.iter(_EXCEL + "c")]
        assert cells and all(c.get("t") == "inlineStr" for c in cells)


@pytest.mark.parametrize("kind", _FORMATS)
def test_redacts_local_paths_secrets_and_internal_ids_even_in_display_fields(kind: str) -> None:
    answer = _result()
    answer.update(
        question="读取 /Users/private-client/收据明细.csv",
        text=("已核对 [1]。\n来源:/private/sensitive-dir/detail.csv\n" + "a" * 32 + "\n" +
              "令牌 token=not-for-publication\n-----BEGIN PRIVATE KEY-----\nmasked-key\n-----END PRIVATE KEY-----"),
        warnings=[r"\\server-nas\private-folder\report.docx", "api_key: somebody-secret"],
    )
    answer["citations"][0].update(name=r"C:\users\private-person\notes.md",
                                  excerpt="Bearer sample-test-token\n" + "b" * 32)
    text = _text(_unpack(office.export_office(answer, kind)))
    assert all(x in text for x in ("已核对 [1]。", "notes.md", "第 13 段", "已隐藏"))
    for value in ("private-client", "sensitive-dir", "not-for-publication", "masked-key", "server-nas",
                  "somebody-secret", "private-person", "sample-test-token", "a" * 32, "b" * 32):
        assert value not in text


@pytest.mark.parametrize("kind", _FORMATS)
@pytest.mark.parametrize("mode", ("资料清单", "SHA-256 内容查重", "类型与关键词分类"))
def test_keep_filenames_without_private_directories(kind: str, mode: str) -> None:
    names = ["客户保密资料/合同.docx", r"internal\files\invoice.xlsx"]
    text = "\n".join(names)
    if mode == "资料清单":
        text = "文件\t类型\t大小\t修改时间\n" + "\n".join(
            f"{name}\t附件\t15 KiB\t2025-04-03 12:22" for name in names
        )
    report = _result() | {"text": text, "mode": mode, "citations": []}
    parts = _unpack(office.export_office(report, kind))
    content = _text(parts)
    assert "合同.docx" in content and "invoice.xlsx" in content
    assert "客户保密资料" not in content and "internal" not in content
    if mode == "资料清单":
        assert "15 KiB" in content and "2025-04-03 12:22" in content
        if kind == "docx":
            assert len(parts["word/document.xml"].findall(".//" + _WORD + "tr")) == 3
        else:
            assert parts["xl/worksheets/sheet1.xml"].find(_EXCEL + "autoFilter") is not None


@pytest.mark.parametrize("kind", _FORMATS)
def test_export_verified_table_result_and_read_it_back_locally(
    kind: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    for key in ("HOME", "USERPROFILE", "LOCALAPPDATA"):
        monkeypatch.setenv(key, str(home))
    for key in ("JIUWENDIVE_STUDIO_START", "OPENSKYDIVE_OPENAI_COMPATIBLE_BASE_URL", "OPENSKYDIVE_PROVIDER"):
        monkeypatch.delenv(key, raising=False)
    csv = tmp_path / "差旅明细.csv"
    csv.write_text("部门,金额\n财务,220.55\n产品,110.2\n产品,-15.1\n", encoding="utf-8")
    with closing(studio.Studio(tmp_path / "tools", lambda *_: None, vectors=studio.LocalVectors(home / "none"))) as desk:
        desk.dispatch("import", {"paths": [str(csv)]})
        reply = desk.dispatch("ask", {"query": "按部门汇总金额"})
        answer = desk.db.result(reply["id"])
        assert answer["mode"] == "本地表格计算" and len(answer["citations"]) == 3
        payload = office.export_office(answer, kind)
    parts = _unpack(payload)
    if kind == "docx":
        tables = parts["word/document.xml"].findall(".//" + _WORD + "tbl")
        assert len(tables) == 2
        assert all(table.find(".//" + _WORD + "tblHeader") is not None for table in tables)
    else:
        for i in (1, 2):
            root = parts[f"xl/worksheets/sheet{i}.xml"]
            assert root.find(_EXCEL + "autoFilter") is not None
            assert root.find(".//" + _EXCEL + "pane").get("state") == "frozen"
    report = tmp_path / f"report.{kind}"
    report.write_bytes(payload)
    extracted = documents.read_document(report)
    text = "\n".join(part.text for part in extracted.parts)
    for expected in ("按部门汇总金额", "合计 315.65", "产品 · 2 条 · 合计 95.1", "[3]", "-15.1", "差旅明细.csv"):
        assert expected in text
    for citation in answer["citations"]:
        assert citation["location"] in text
        assert citation["fileId"] not in text


def test_word_independent_reader_preserves_diff_styles_text_and_page_layout() -> None:
    docx = pytest.importorskip("docx")
    text = "--- old.txt\n+++ new.txt\n-原文\t120\n+修订\t190"
    report = _result() | {"text": text, "mode": "文本对比"}
    document = docx.Document(io.BytesIO(office.export_office(report, "docx")))
    lines = {p.text: p.style.name for p in document.paragraphs}
    assert all(line in lines for line in text.splitlines())
    assert lines["-原文\t120"] != lines["+修订\t190"]
    assert document.sections[0].page_width.mm == pytest.approx(210, abs=0.1)
    assert document.sections[0].header.paragraphs[0].text == "JiuwenDive\t文件分析"
    source = report["citations"][0]
    assert [c.text for c in document.tables[0].rows[1].cells] == [
        "[1]", source["name"], source["location"], source["excerpt"],
    ]


def test_excel_independent_reader_preserves_long_text_literal_escapes_and_text_types() -> None:
    openpyxl = pytest.importorskip("openpyxl")
    text = '=_x000D_ "A&B"\t' + "报销📎" * 11000
    answer = _result() | {"question": "Which receipt is needed?", "text": text, "warnings": []}
    source = answer["citations"][0]
    source["excerpt"] = "中文引文\n" * 75 + "_x005F_"
    with closing(openpyxl.load_workbook(io.BytesIO(office.export_office(answer, "xlsx")))) as workbook:
        assert workbook.sheetnames == ["Results", "Sources"]
        result, sources = workbook.worksheets
        assert "".join(c.value or "" for c in result["C"][6:]) == text
        assert "".join(c.value or "" for c in sources["E"][5:]) == source["excerpt"]
        assert sources.auto_filter.ref is None
        for worksheet in workbook.worksheets:
            assert worksheet.freeze_panes and not worksheet.sheet_view.showGridLines
            assert all(row.height < 410 for row in worksheet.row_dimensions.values())
            for row in worksheet:
                for cell in row:
                    if cell.value:
                        assert cell.data_type == "s" and cell.number_format == "@"
                        assert not cell.hyperlink and cell.alignment.wrap_text


@pytest.mark.parametrize("kind", _FORMATS)
@pytest.mark.parametrize("invalid", [
    {"question": None}, {"question": " "}, {"question": "问" * 1601}, {"mode": []}, {"text": "a\0b"},
    {"text": "\ud800"}, {"text": "字" * 60001}, {"text": "a\n" * 6002}, {"warnings": "notice"},
    {"warnings": ["warning"] * 33}, {"citations": [None]}, {"citations": [{}] * 25},
    {"citations": [{"name": "a", "location": "b", "excerpt": "z" * 1025}]},
])
def test_reject_malformed_and_unbounded_results(kind: str, invalid: dict) -> None:
    with pytest.raises(ValueError):
        office.export_office(_result() | invalid, kind)


@pytest.mark.parametrize("kind", ["xlsm", "docm", "pdf", "xlsx/../docx", None])
def test_reject_unknown_or_macro_formats(kind: str) -> None:
    with pytest.raises(ValueError):
        office.export_office(_result(), kind)


@pytest.mark.parametrize("kind", _FORMATS)
def test_partial_last_catalog_item_does_not_publish_a_clipped_folder_name(kind: str) -> None:
    header = "文件\t类型\t大小\t修改时间\n"
    suffix = "合同.md\t文本\t24 B\t2026-07-01 08:00\nprivate-fragment"
    path = ("a/" * 30000)[:60000 - len(header) - len(suffix) - 1] + "/"
    report = _result() | {
        "text": header + path + suffix, "mode": "资料清单", "citations": [],
        "warnings": ["结果超过显示上限，仅保留前 60000 字，请缩小处理范围"],
    }
    content = _text(_unpack(office.export_office(report, kind)))
    assert "合同.md" in content and "private-fragment" not in content
    assert "末条记录不完整" in content and "结果超过显示上限" in content


@pytest.mark.parametrize("kind", _FORMATS)
def test_invalid_catalog_separators_do_not_expose_folder_names(kind: str) -> None:
    answer = _result() | {
        "text": "文件\t类型\t大小\t修改时间\nprivate\tname/file.md\t文本\t24 B\t2026-07-01 08:00",
        "mode": "资料清单", "citations": [],
    }
    with pytest.raises(ValueError):
        office.export_office(answer, kind)


@pytest.mark.parametrize("kind", _FORMATS)
def test_archive_citations_keep_member_and_paragraph_without_directories(kind: str) -> None:
    report = _result()
    report["text"] = "[1] 附件.zip · 包内 · 私人资料/文件.md · 第 12 段\n请提交报销凭证。"
    report["citations"][0].update(
        name="附件.zip", location="包内 · 私人资料/文件.md · 第 12 段", excerpt="private-folder/文件.md (422 B)",
    )
    text = _text(_unpack(office.export_office(report, kind)))
    assert "包内 · 文件.md · 第 12 段" in text and "文件.md (422 B)" in text
    assert "私人资料" not in text and "private-folder" not in text


@pytest.mark.parametrize("kind", _FORMATS)
def test_path_masking_retains_units_dates_and_trailing_citations(kind: str) -> None:
    visible = "2026/01/02 起差旅上限 350 元/人/日，餐饮 35 元/人/次。"
    answer = _result() | {
        "text": visible + "\nSee /Users/Private Person/My Reports/results.v1 Signed.xlsx for the total [1]."
                          "\n原件在/Users/test/acct.md",
    }
    text = _text(_unpack(office.export_office(answer, kind)))
    assert visible in text
    assert "for the total [1]." in text
    assert "Private Person" not in text and "My Reports" not in text and "/Users" not in text
    assert "Signed.xlsx" not in text
