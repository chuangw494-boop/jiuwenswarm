# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Bounded, in-memory Office exports of a single verified local answer.

Only display fields are projected. Package parts, relationships and formatting
are fixed here. An answer cannot supply markup, fields, formulas or links.
"""

from __future__ import annotations

import io
import re
import sys
import unicodedata
import zipfile
from dataclasses import dataclass
from typing import Any

from lxml import etree

_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_X = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PKG = "http://schemas.openxmlformats.org/package/2006"
_TYPE = "application/vnd.openxmlformats-officedocument."
_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
_MAX_BYTES = 4 * 1024 * 1024
_INVALID = "文件分析结果不完整或超出导出范围。"
_INK, _ACCENT, _MUTED = "1C3148", "12675E", "465E72"
_CJK = "PingFang SC" if sys.platform == "darwin" else "Microsoft YaHei"
_PALE, _AMBER, _RED = "F2F7FA", "864B09", "992D33"
_BAD_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")
_SECRET = re.compile(
    r"""(?i)(?:["']?(?:api[_-]?key|(?:access|refresh|auth|session)[_-]?token|token|secret|client[_-]?secret|"""
    r"""password|passwd|authorization|cookie)["']?\s*[:=]\s*(?:"[^"\n]*"|'[^'\n]*'|[^\n\t,;&，；。]+)|"""
    r"""\b(?:Bearer\s+|sk-|gh[pousr]_)[A-Za-z0-9_./+~-]{8,}|(?:https?|ftp|postgres|mysql|redis)://[^\s/@]+:[^\s/@]+@)"""
)
_PRIVATE_KEY = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.S)
_MEMBER = re.compile(r"(包内 · )([^\t\n]{1,120}?)( · 第 \d+ 段)")
_ENTRY = re.compile(r"^([^\n\t]{1,1024}/[^\n\t/]{1,255})( \(\d+ B\))$", re.M)
_LOCAL = re.compile(
    r"""(?i)(?:file://+|(?<![a-z0-9_])(?:[a-z]:[\\/]|~[\\/]|\\\\)|(?<![a-z0-9_:/])//|"""
    r"""(?<![a-z0-9_/])/(?=(?:Users|home|private|Volumes|mnt|opt|var|tmp|etc|root)/)|"""
    r"""(?<![\w/])/(?=[^/\s<>"'|,;，；。]{1,255}/|[^\s/<>"']+\.[a-z0-9]{1,10}\b))"""
    r"""[^\r\n\t<>"'|,;，；。！？）)】》]+"""
)
_DETAIL = re.compile(r"(\[\d{1,2}\]) (.+)  ([+-]?\d+(?:\.\d+)?(?: [^\s]{1,12})?)")


@dataclass(frozen=True)
class _Report:
    question: str
    mode: str
    lines: list[str]
    rows: list[tuple[str, ...]]
    sources: list[tuple[str, ...]]
    warnings: list[str]
    english: bool

    def label(self, zh: str, en: str) -> str:
        return en if self.english else zh

    def evidence(self) -> list[tuple[str, ...]]:
        headers = ("Ref.", "File", "Location", "Excerpt") if self.english else ("引用", "文件", "位置", "原文摘录")
        return [headers, *self.sources]


def _basename(text: str) -> str:
    return text.replace("\\", "/").rsplit("/", 1)[-1]


def _mask_path(match: re.Match[str]) -> str:
    # Paths may contain spaces. Keep text and citation markers after the final filename.
    leaf = _basename(match[0])
    endings = re.finditer(r"\.[a-zA-Z][a-zA-Z0-9]{0,10}(?=\s|$)", leaf)
    end = max((suffix.end() for suffix in endings), default=len(leaf))
    return "[…]" + leaf[end:]


def _checked(value: Any, limit: int, *, optional: bool = False) -> str:
    if (not isinstance(value, str) or len(value) > limit or (not optional and not value.strip())
            or _BAD_XML.search(value)):
        raise ValueError(_INVALID)
    return value.replace("\r\n", "\n").replace("\r", "\n")


def _project(answer: dict[str, Any]) -> _Report:
    """Validate display bounds before creating any document XML or expanding line breaks."""
    if not isinstance(answer, dict):
        raise ValueError(_INVALID)
    citations = answer.get("citations", [])
    warnings = answer.get("warnings", [])
    if (not isinstance(citations, list) or len(citations) > 24 or any(not isinstance(x, dict) for x in citations)
            or not isinstance(warnings, list) or len(warnings) > 32):
        raise ValueError(_INVALID)
    ids = [answer.get("id"), *(item.get("fileId") for item in citations)]
    internal = {i for i in ids if isinstance(i, str) and re.fullmatch(r"[\da-fA-F]{32}", i)}
    redacted = False

    def visible(value: Any, limit: int, *, filename: bool = False, optional: bool = False) -> str:
        nonlocal redacted
        value = _checked(value, limit, optional=optional)
        result = _basename(value) if filename else value
        result = _MEMBER.sub(lambda m: m[1] + _basename(m[2]) + m[3], result)
        result = _ENTRY.sub(lambda m: _basename(m[1]) + m[2], result)
        result = _SECRET.sub("[…]", _PRIVATE_KEY.sub("[…]", result))
        result = _LOCAL.sub(_mask_path, result)
        if internal:
            result = re.sub(r"[\da-fA-F]{32}", lambda m: "[…]" if m[0] in internal else m[0], result)
        if result != value:
            redacted = True
        return result

    question = visible(answer.get("question"), 1600)
    mode = visible(answer.get("mode"), 120)
    text = _checked(answer.get("text"), 60000)
    if text.count("\n") > 6000:
        raise ValueError(_INVALID)
    language = unicodedata.normalize("NFKC", question)
    english = bool(re.search(r"\b[a-zA-Z]{2,}\b", language) and not re.search(r"[\u3400-\u9fff]", language))
    notes = [visible(item, 1024) for item in warnings]
    if mode in {"资料清单", "SHA-256 内容查重", "类型与关键词分类"}:
        # These reports use relative filenames. Strip directories before generic path masking
        # so a non-Latin folder name never survives in place of the actual filename.
        items = text.split("\n")
        if len(text) == 60000 and any("超过显示上限" in warning for warning in notes):
            # A clipped final row may end in a private folder name instead of a file.
            items.pop()
            notes.append("The incomplete final entry was omitted." if english else "末条记录不完整，未导出该条。")
        if mode == "资料清单":
            if not items or items[0] != "文件\t类型\t大小\t修改时间" or any(line.count("\t") != 3 for line in items):
                raise ValueError(_INVALID)
            public = [_basename(name) + "\t" + metadata for name, metadata in (row.split("\t", 1) for row in items)]
        else:
            public = [_basename(item) for item in items]
        redacted |= public != items
        text = "\n".join(public)
    sources = [
        (f"[{i}]", visible(item.get("name"), 512, filename=True), visible(item.get("location"), 512),
         visible(item.get("excerpt"), 1024, optional=True))
        for i, item in enumerate(citations, 1)
    ]
    lines = visible(text, 60000).split("\n")
    rows: list[tuple[str, ...]] = []
    if mode == "资料清单":
        if any(line.count("\t") != 3 for line in lines):
            raise ValueError(_INVALID)
        rows = [tuple(line.split("\t")) for line in lines]
        lines = []
    elif mode == "本地表格计算" and sources:
        count = len(sources)
        detail = [_DETAIL.fullmatch(line) for line in lines[-count:]]
        if len(detail) == count and all(m and m[1] == row[0] for m, row in zip(detail, sources)):
            rows = [("Ref.", "Location", "Value") if english else ("引用", "位置", "数值")]
            rows.extend(m.groups() for m in detail if m)
            lines = lines[:-count]
    if redacted:
        notes.append("Local paths or sensitive content were masked." if english else "已隐藏本机路径或敏感内容。")
    return _Report(question, mode, lines, rows, sources, notes, english)


def _xml(root: etree._Element) -> bytes:
    return etree.tostring(root, encoding="UTF-8", xml_declaration=True, standalone=True)


def _package(main: str, content: list[tuple[str, str, str, etree._Element]]) -> bytes:
    """Write a deterministic OPC package with internal relationships only."""
    folder, file = main.split("/")
    types = etree.Element("Types", nsmap={None: _PKG + "/content-types"})
    etree.SubElement(types, "Default", Extension="rels", ContentType="application/vnd.openxmlformats-package.relationships+xml")
    etree.SubElement(types, "Default", Extension="xml", ContentType="application/xml")
    manifest = etree.Element("Relationships", nsmap={None: _PKG + "/relationships"})
    etree.SubElement(manifest, "Relationship", Id="rId1", Type=_R + "/officeDocument", Target=main)
    links = etree.Element("Relationships", nsmap={None: _PKG + "/relationships"})
    parts = {}
    for index, (name, role, mime, root) in enumerate(content):
        target = folder + "/" + name
        etree.SubElement(types, "Override", PartName="/" + target, ContentType=_TYPE + mime + "+xml")
        if index:
            etree.SubElement(links, "Relationship", Id=f"rId{index}", Type=_R + "/" + role, Target=name)
        parts[target] = _xml(root)
    parts["[Content_Types].xml"] = _xml(types)
    parts["_rels/.rels"] = _xml(manifest)
    parts[f"{folder}/_rels/{file}.rels"] = _xml(links)
    if sum(map(len, parts.values())) > _MAX_BYTES * 4:
        raise ValueError(_INVALID)
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        for filename, payload in parts.items():
            archive.writestr(zipfile.ZipInfo(filename), payload, compress_type=zipfile.ZIP_DEFLATED)
    if output.tell() > _MAX_BYTES:
        raise ValueError(_INVALID)
    return output.getvalue()


# A4 in twips. Header tabs and table grids share exactly the usable body width.
_WIDTH = 11906 - 2 * 1320
_WORD_STYLES = (
    ("Normal", 23, _INK, False, 0, 105),
    ("Title", 36, _INK, True, 0, 160),
    ("Subtitle", 21, _ACCENT, True, 0, 210),
    ("Heading1", 28, _INK, True, 240, 120),
    ("Header", 20, _ACCENT, True, 0, 0),
    ("Footer", 18, _MUTED, False, 0, 0),
    ("Column", 20, "FFFFFF", True, 0, 0),
    ("Data", 20, _INK, False, 0, 0),
    ("Notice", 21, _AMBER, False, 0, 70),
    ("Added", 21, _ACCENT, False, 0, 50),
    ("Removed", 21, _RED, False, 0, 50),
    ("Context", 21, _MUTED, False, 0, 50),
    ("Amount", 24, _ACCENT, True, 0, 80),
)


def _w(node: etree._Element, name: str, value: str | dict[str, str] = "") -> etree._Element:
    child = etree.SubElement(node, "{" + _W + "}" + name)
    if isinstance(value, dict):
        for attr, content in value.items():
            child.set("{" + _W + "}" + attr, content)
    elif value:
        child.set("{" + _W + "}val", value)
    return child


def _word_styles() -> etree._Element:
    styles = etree.Element("{" + _W + "}styles", nsmap={"w": _W})
    for key, size, color, bold, before, after in _WORD_STYLES:
        style = _w(styles, "style", {"type": "paragraph", "styleId": key})
        if key == "Normal":
            style.set("{" + _W + "}default", "1")
        _w(style, "name", "heading 1" if key == "Heading1" else key)
        if key != "Normal":
            _w(style, "basedOn", "Normal")
        paragraph = _w(style, "pPr")
        if key in {"Title", "Heading1", "Subtitle", "Column"}:
            _w(paragraph, "keepNext")
        if key in {"Title", "Heading1", "Column"}:
            _w(paragraph, "keepLines")
        _w(paragraph, "widowControl")
        _w(paragraph, "wordWrap", "0")
        _w(paragraph, "spacing", {"before": str(before), "after": str(after), "line": "286", "lineRule": "auto"})
        if key == "Heading1":
            _w(paragraph, "outlineLvl", "0")
        runs = _w(style, "rPr")
        latin = "Consolas" if key in {"Added", "Removed", "Context"} else "Times New Roman"
        _w(runs, "rFonts", {"ascii": latin, "hAnsi": latin, "eastAsia": _CJK})
        if bold:
            _w(runs, "b")
        _w(runs, "color", color)
        _w(runs, "sz", str(size))
        _w(runs, "szCs", str(size))
        _w(runs, "lang", {"val": "en-US", "eastAsia": "zh-CN"})
    return styles


def _paragraph(parent: etree._Element, value: str, style: str, *, align: str = "") -> etree._Element:
    paragraph = _w(parent, "p")
    properties = _w(paragraph, "pPr")
    _w(properties, "pStyle", style)
    if style == "Header":
        _w(_w(properties, "tabs"), "tab", {"val": "right", "pos": str(_WIDTH)})
    if align:
        _w(properties, "jc", align)
    run = _w(paragraph, "r")
    for token in re.split(r"([\t\n])", value):
        if token in {"\t", "\n"}:
            _w(run, "tab" if token == "\t" else "br")
        elif token:
            content = _w(run, "t")
            content.set(_SPACE, "preserve")
            content.text = token
    return paragraph


def _word_table(
    parent: etree._Element, rows: list[tuple[str, ...]], widths: tuple[int, ...], *, right_from: int | None = None,
) -> None:
    table = _w(parent, "tbl")
    properties = _w(table, "tblPr")
    _w(properties, "tblW", {"type": "dxa", "w": str(_WIDTH)})
    borders = _w(properties, "tblBorders")
    for edge in ("bottom", "insideH"):
        _w(borders, edge, {"val": "single", "sz": "4", "color": "D3E1E6"})
    _w(properties, "tblLayout", {"type": "fixed"})
    margins = _w(properties, "tblCellMar")
    for side in ("top", "left", "bottom", "right"):
        _w(margins, side, {"w": "90", "type": "dxa"})
    grid = _w(table, "tblGrid")
    columns = [_WIDTH * percent // 100 for percent in widths]
    columns[-1] += _WIDTH - sum(columns)
    for width in columns:
        _w(grid, "gridCol", {"w": str(width)})
    for position, values in enumerate(rows):
        row = _w(table, "tr")
        options = _w(row, "trPr")
        if all(len(v) < width * 9 and v.count("\n") < 12 for v, width in zip(values, widths, strict=True)):
            _w(options, "cantSplit")
        if not position:
            _w(options, "tblHeader")
        for index, (value, width) in enumerate(zip(values, columns, strict=True)):
            cell = _w(row, "tc")
            props = _w(cell, "tcPr")
            _w(props, "tcW", {"w": str(width), "type": "dxa"})
            fill = _INK if not position else ("FFFFFF" if position % 2 else _PALE)
            _w(props, "shd", {"val": "clear", "fill": fill})
            _w(props, "vAlign", "top")
            align = "center" if index == 0 and widths[0] < 20 else "left"
            if right_from is not None and index >= right_from:
                align = "right"
            _paragraph(cell, value, "Data" if position else "Column", align=align)


def _role(report: _Report, line: str) -> str:
    if report.mode == "文本对比":
        if line.startswith("+"):
            return "Added"
        if line.startswith("-"):
            return "Removed"
        return "Context"
    if report.mode == "本地表格计算" and line.startswith(("合计 ", "Total ")):
        return "Amount"
    return "Normal"


def _docx(report: _Report) -> bytes:
    document = etree.Element("{" + _W + "}document", nsmap={"w": _W, "r": _R})
    body = _w(document, "body")
    header = etree.Element("{" + _W + "}hdr", nsmap={"w": _W})
    _paragraph(header, "JiuwenDive\t" + report.label("文件分析", "File analysis"), "Header")
    footer = etree.Element("{" + _W + "}ftr", nsmap={"w": _W})
    page = _paragraph(footer, "", "Footer", align="center")
    _w(page, "fldSimple", {"instr": "PAGE"})
    if len(report.question) <= 100:
        _paragraph(body, report.question, "Title")
    else:
        _paragraph(body, report.label("文件分析结果", "File analysis"), "Title")
        _paragraph(body, report.question, "Normal")
    _paragraph(body, report.mode, "Subtitle")
    for line in report.lines:
        _paragraph(body, line, _role(report, line))
    if report.rows:
        if len(report.rows[0]) == 4:
            _word_table(body, report.rows, (45, 14, 13, 28), right_from=2)
        else:
            _word_table(body, report.rows, (11, 58, 31), right_from=2)
    if report.warnings:
        _paragraph(body, report.label("注意事项", "Notes"), "Heading1")
        for note in report.warnings:
            _paragraph(body, note, "Notice")
    if report.sources:
        _paragraph(body, report.label("资料来源", "Sources"), "Heading1")
        _word_table(body, report.evidence(), (9, 24, 20, 47))
    section = _w(body, "sectPr")
    _w(section, "headerReference", {"type": "default"}).set("{" + _R + "}id", "rId2")
    _w(section, "footerReference", {"type": "default"}).set("{" + _R + "}id", "rId3")
    _w(section, "pgSz", {"w": "11906", "h": "16838"})
    _w(section, "pgMar", {
        "top": "1360", "right": "1320", "bottom": "1360", "left": "1320", "header": "645", "footer": "640",
        "gutter": "0",
    })
    return _package("word/document.xml", [
        ("document.xml", "", "wordprocessingml.document.main", document),
        ("styles.xml", "styles", "wordprocessingml.styles", _word_styles()),
        ("header1.xml", "header", "wordprocessingml.header", header),
        ("footer1.xml", "footer", "wordprocessingml.footer", footer),
    ])


# Role, font, fill, border, alignment. Every populated cell has the text format.
_XFORMATS = {
    "Normal": (0, 0, 0, "left"),
    "Title": (1, 0, 1, "left"),
    "Subtitle": (2, 0, 0, "left"),
    "Label": (2, 3, 0, "left"),
    "Column": (3, 2, 0, "center"),
    "Data": (0, 3, 0, "left"),
    "Value": (0, 0, 0, "right"),
    "AlternateValue": (0, 3, 0, "right"),
    "Notice": (4, 4, 0, "left"),
    "Added": (5, 5, 0, "left"),
    "Removed": (6, 6, 0, "left"),
    "Context": (7, 0, 0, "left"),
    "Amount": (2, 5, 0, "left"),
}
_STYLE_ID = {name: str(i) for i, name in enumerate(_XFORMATS)}


def _excel_styles(english: bool) -> etree._Element:
    styles = etree.Element("styleSheet", nsmap={None: _X})
    fonts = etree.SubElement(styles, "fonts", count="8")
    for i, color in enumerate((_INK, _INK, _ACCENT, "FFFFFF", _AMBER, _ACCENT, _RED, _MUTED)):
        font = etree.SubElement(fonts, "font")
        etree.SubElement(font, "name", val="Helvetica Neue" if english else _CJK)
        if i in {1, 2, 3}:
            etree.SubElement(font, "b")
        etree.SubElement(font, "color", rgb="FF" + color)
        etree.SubElement(font, "sz", val="14" if i == 1 else "10")
    fills = etree.SubElement(styles, "fills", count="7")
    for key in ("none", "gray125"):
        etree.SubElement(etree.SubElement(fills, "fill"), "patternFill", patternType=key)
    for color in (_INK, _PALE, "FFF4DF", "EAF8F3", "FFF0EF"):
        fill = etree.SubElement(etree.SubElement(fills, "fill"), "patternFill", patternType="solid")
        etree.SubElement(fill, "fgColor", rgb="FF" + color)
        etree.SubElement(fill, "bgColor", indexed="64")
    borders = etree.SubElement(styles, "borders", count="2")
    etree.SubElement(borders, "border")
    rule = etree.SubElement(etree.SubElement(borders, "border"), "bottom", style="thin")
    etree.SubElement(rule, "color", rgb="FFB5CFD2")
    defaults = etree.SubElement(styles, "cellStyleXfs", count="1")
    etree.SubElement(defaults, "xf", numFmtId="0", fontId="0", fillId="0", borderId="0")
    formats = etree.SubElement(styles, "cellXfs", count=str(len(_XFORMATS)))
    for font_id, fill_id, border_id, align in _XFORMATS.values():
        style = etree.SubElement(
            formats, "xf", numFmtId="49", fontId=str(font_id), fillId=str(fill_id), borderId=str(border_id),
            xfId="0", applyFont="1", applyFill="1", applyNumberFormat="1", applyBorder="1", applyAlignment="1",
        )
        etree.SubElement(style, "alignment", horizontal=align, vertical="center", wrapText="1",
                         indent="1" if align == "right" else "0")
    defaults = etree.SubElement(styles, "cellStyles", count="1")
    etree.SubElement(defaults, "cellStyle", name="Normal", xfId="0", builtinId="0")
    return styles


def _fragments(value: str, width: int) -> list[tuple[str, int]]:
    """Retain text exactly across rows without exceeding Excel's cell or row-height limits."""
    capacity = max(6, int((width - 2) * 0.78))
    start, used, lines = 0, 0, 1
    fragments = []
    for index, char in enumerate(value):
        size = 4 if char == "\t" else 2 if unicodedata.east_asian_width(char) in "WF" else 1
        if char == "\n" or used + size > capacity:
            if lines == 18:
                fragments.append((value[start:index], lines))
                start, lines = index, 1
            if index != start or char == "\n":
                lines += 1
            used = 0
        if char != "\n":
            used += size
    fragments.append((value[start:], lines))
    return fragments


def _cell(row: etree._Element, address: str, text: str, style: str) -> None:
    cell = etree.SubElement(row, "c", r=address, t="inlineStr", s=_STYLE_ID[style])
    inline = etree.SubElement(cell, "is")
    # Keep literal strings such as "_x000D_" out of the Excel escape grammar.
    pieces = re.split(r"(?<=_)(?=[xX][0-9A-Fa-f]{4}_)", text)
    for piece in pieces:
        parent = etree.SubElement(inline, "r") if len(pieces) > 1 else inline
        value = etree.SubElement(parent, "t")
        value.set(_SPACE, "preserve")
        value.text = piece


class _Sheet:
    def __init__(self, title: str, widths: tuple[int, ...]) -> None:
        self.widths = widths
        self.last = chr(65 + len(widths))
        self.data = etree.Element("sheetData")
        self.row_count = 0
        self.merged: list[str] = []
        self.filter = ""
        self.frozen = 3
        self._row([], 9)
        self._row([("JiuwenDive", "Title"), *[("", "Title")] * (len(widths) - 1)], 30)
        self._row([(title, "Subtitle")], 20)
        self._row([], 8)

    def _row(self, cells: list[tuple[str, str]], height: int) -> None:
        self.row_count += 1
        number = self.row_count
        if number > 8000:
            raise ValueError(_INVALID)
        row = etree.SubElement(self.data, "row", r=str(number), ht=str(height), customHeight="1")
        for i, (value, style) in enumerate(cells):
            _cell(row, chr(66 + i) + str(number), value, style)

    def note(self, label: str, value: str, style: str = "Normal") -> None:
        for index, (piece, lines) in enumerate(_fragments(value, sum(self.widths[1:]))):
            cells = [(label if not index else "", "Notice" if style == "Notice" else "Label"), (piece, style)]
            self._row(cells, 17 * lines + 9 if piece or label else 8)
            if len(self.widths) > 2:
                number = self.row_count
                self.merged.append(f"C{number}:{self.last}{number}")

    def table(self, rows: list[tuple[str, ...]], *, right_from: int | None = None) -> None:
        header = self.row_count + 1
        self._row([(item, "Column") for item in rows[0]], 27)
        if header <= 8:
            self.frozen = header
        single = True
        for index, values in enumerate(rows[1:]):
            fields = [_fragments(value, width) for value, width in zip(values, self.widths, strict=True)]
            length = max(len(field) for field in fields)
            if length > 1:
                single = False
            for offset in range(length):
                cells = []
                height = 1
                for column, field in enumerate(fields):
                    value, lines = field[offset] if offset < len(field) else ("", 1)
                    height = max(height, lines)
                    if right_from is not None and column >= right_from:
                        style = "AlternateValue" if index % 2 else "Value"
                    else:
                        style = "Data" if index % 2 else "Normal"
                    cells.append((value, style))
                self._row(cells, height * 17 + 9)
        if single and len(rows) > 1:
            self.filter = f"B{header}:{self.last}{self.row_count}"

    def xml(self) -> etree._Element:
        root = etree.Element("worksheet", nsmap={None: _X})
        etree.SubElement(etree.SubElement(root, "sheetPr"), "pageSetUpPr", fitToPage="1")
        etree.SubElement(root, "dimension", ref=f"A1:{self.last}{self.row_count}")
        views = etree.SubElement(root, "sheetViews")
        view = etree.SubElement(views, "sheetView", workbookViewId="0", showGridLines="0", zoomScale="100")
        first = f"A{self.frozen + 1}"
        etree.SubElement(view, "pane", ySplit=str(self.frozen), topLeftCell=first, activePane="bottomLeft", state="frozen")
        etree.SubElement(view, "selection", pane="bottomLeft", activeCell=first, sqref=first)
        etree.SubElement(root, "sheetFormatPr", defaultRowHeight="17")
        columns = etree.SubElement(root, "cols")
        for i, width in enumerate((2, *self.widths), 1):
            etree.SubElement(columns, "col", min=str(i), max=str(i), width=str(width), customWidth="1")
        root.append(self.data)
        if self.filter:
            etree.SubElement(root, "autoFilter", ref=self.filter)
        if self.merged:
            merged = etree.SubElement(root, "mergeCells", count=str(len(self.merged)))
            for address in self.merged:
                etree.SubElement(merged, "mergeCell", ref=address)
        etree.SubElement(root, "pageMargins", left="0.4", right="0.4", top="0.55", bottom="0.55",
                         header="0.25", footer="0.25")
        etree.SubElement(root, "pageSetup", paperSize="9", orientation="landscape", fitToWidth="1", fitToHeight="0")
        return root


def _xlsx(report: _Report) -> bytes:
    titles = (report.label("分析结果", "Results"), report.label("资料来源", "Sources"))
    workbook = etree.Element("workbook", nsmap={None: _X, "r": _R})
    etree.SubElement(etree.SubElement(workbook, "bookViews"), "workbookView", activeTab="0")
    sheets = etree.SubElement(workbook, "sheets")
    for index, title in enumerate(titles, 1):
        sheet = etree.SubElement(sheets, "sheet", name=title, sheetId=str(index))
        sheet.set("{" + _R + "}id", f"rId{index}")

    widths = (22, 94)
    if report.rows:
        widths = (53, 19, 17, 27) if len(report.rows[0]) == 4 else (21, 62, 33)
    result = _Sheet(titles[0], widths)
    result.note(report.label("问题", "Question"), report.question)
    result.note(report.label("分析方式", "Method"), report.mode)
    for index, line in enumerate(report.lines):
        result.note(report.label("结果", "Answer") if index == 0 else "", line, _role(report, line))
    for index, note in enumerate(report.warnings):
        result.note(report.label("注意事项", "Notes") if index == 0 else "", note, "Notice")
    if report.rows:
        result.table(report.rows, right_from=2)

    sources = _Sheet(titles[1], (19, 32, 29, 63))
    if report.sources:
        sources.table(report.evidence())
    else:
        sources.note(report.label("引用", "References"), report.label(
            "本次结果未附逐条引用。", "This result contains no individual citations.",
        ))
    return _package("xl/workbook.xml", [
        ("workbook.xml", "", "spreadsheetml.sheet.main", workbook),
        ("worksheets/sheet1.xml", "worksheet", "spreadsheetml.worksheet", result.xml()),
        ("worksheets/sheet2.xml", "worksheet", "spreadsheetml.worksheet", sources.xml()),
        ("styles.xml", "styles", "spreadsheetml.styles", _excel_styles(report.english)),
    ])


def export_office(answer: dict[str, Any], kind: str) -> bytes:
    """Encode one already verified file-studio result in a native Office container.

    Args:
        answer: The display record returned by Library.result for the selected assistant.
        kind: Either "docx" or "xlsx".

    Returns:
        A bounded, self-contained document as bytes. No files are opened or created.

    Raises:
        ValueError: The format is not supported, or the supplied record is malformed or too large.
    """
    if kind not in ("docx", "xlsx"):
        raise ValueError("仅支持 DOCX 或 XLSX。")
    report = _project(answer)
    return _docx(report) if kind == "docx" else _xlsx(report)
