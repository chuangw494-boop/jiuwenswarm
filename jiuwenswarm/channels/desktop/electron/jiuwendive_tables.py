# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Checked single-table arithmetic. Never execute cells, guess a filter or add hidden rows."""

from __future__ import annotations

import re
import unicodedata
from decimal import Decimal, localcontext
from pathlib import Path
from typing import Any

if __package__:
    from .jiuwendive_documents import TableError, verified_table
    from .jiuwendive_library import Evidence, Library, StudioError
else:
    from jiuwendive_documents import TableError, verified_table
    from jiuwendive_library import Evidence, Library, StudioError

_CALC = re.compile(
    r"求和|合计|汇总|总计|总和|一共|总金额|总数量|金额总额|总额|加起来|平均值?|最高|最低|最大值|最小值|"
    r"\b(?:sum|total|mean|average|maximum|minimum)\b", re.I,
)
_SCOPE = re.compile(
    r"^(?:(?>请问|请告诉我|请|帮我|给我|麻烦你?|算一下|计算一下|算算|计算|统计一下|统计|查询|查一下|"
    r"表格里|表格中|表格|所有|全部|采购明细|采购|订单|文件中|明细|本表|数据表|这份|当前|的|中|里|"
    r"列|这一列|每行|金额|费用|总价|花费|花了|价钱|钱|元|多少|是多少|是|为|共有|有|等于|"
    r"please|what|is|the|in|this|of|all|calculate|compute|column|table|amount|cost|price|values?|"
    r"[\s，,。.、？！!?“”‘’\"'()（）：:])+)$", re.I,
)
_MONEY = re.compile(r"金额|合价|总额|总价|费用|开支|花了|花费|多少钱|amount|cost", re.I)
_UNITS = re.compile(r"^(.+?)(?:\s*[\[(（]([^\])）]{1,8})[\])）])?$")
_NUMBER = re.compile(r"[+-]?(?:\d{1,24}|\d{1,3}(?:,\d{3}){1,7})(?:\.\d{1,10})?")
_ROLLUP = re.compile(r"^(?:合计|总计|小计|累计|汇总|本页合计|总额|subtotal|grand total|total)[:：]?$", re.I)
_TABLE_SUFFIX = r"\.(?:xlsx|xlsm|xltx|xltm|csv|tsv)"
_NOT_FILE = rf"(?!{_TABLE_SUFFIX})"
_SHEET = rf"(?:工作表|工作页|页签|\b(?:sheet|worksheet|tab)\b){_NOT_FILE}"
_QUOTED = (
    r"""(?:《[^《》\r\n]{1,80}》|“[^“”\r\n]{1,80}”|‘[^‘’\r\n]{1,80}’|「[^「」\r\n]{1,80}」|"""
    r"""『[^『』\r\n]{1,80}』|"[^"\r\n]{1,80}"|'[^'\r\n]{1,80}')"""
)
_QUOTED_SHEET = re.compile(
    rf"(?:{_SHEET}|表)\s*(?:名为|named\b|called\b)?\s*:?\s*({_QUOTED})|"
    rf"({_QUOTED})\s*(?:{_SHEET}|表(?!格))"
)
# Speech may contain no quotation marks. Consume one complete name at a grammatical boundary.
_SPOKEN_SHEET = re.compile(
    r"\b(?:in|on|from)\s+(?:the\s+)?([\w-]{1,80})\s+(?:sheet|worksheet|tab)\b|"
    r"\b(?:sheet|worksheet|tab)\s+(?:(?:named|called)\s+)?([\w-]{1,80})\b|"
    r"^(?!在|从|于|按|请|汇总|合计|求和|平均|计算|工作表|页签)([\w-]{1,80}?)(?:工作表|页签)(?=中|里|的|按|汇总|合计|求和)|"
    r"(?:工作表|页签)\s*(?:名为)?\s*([\w-]{1,80}?)(?=中|里|的|按|汇总|合计|求和|$)|"
    r"(?:(?<=[在从于的])|(?<=汇总)|(?<=合计)|(?<=求和)|(?<=平均))\s*(?!(?:本|数据|工作)表|页签)"
    rf"([\w-]{{1,80}}?)(?:工作表|页签|表(?!格)){_NOT_FILE}"
)
_SHEET_LIST = re.compile(rf"{_QUOTED}\s*(?:和|与|及|或|、|,|\band\b|\bor\b)\s*{_QUOTED}")


def _normalize(value: str) -> str:
    return unicodedata.normalize("NFKC", value).strip().casefold()


def sheet_calculation(query: str) -> bool:
    """Give explicit worksheet calculations priority over a title that resembles another intent."""
    text = _normalize(query)
    return bool(_CALC.search(text) and _mentions_worksheet(text))


def _mentions_worksheet(text: str) -> bool:
    return bool(re.search(_SHEET, text) or _QUOTED_SHEET.search(text) or _SPOKEN_SHEET.search(text))


def _worksheet_request(text: str, english: bool) -> tuple[str, str]:
    """Remove one worksheet selector before matching workbook names, columns or grouping."""
    quoted = _QUOTED_SHEET.search(text)
    match = quoted or _SPOKEN_SHEET.search(text)
    if not match and not re.search(_SHEET, text):
        return "", text
    if match:
        token = next(group for group in match.groups() if group)
        sheet = token[1:-1].strip() if quoted else token
        prefix = re.sub(r"(?:[在从于]|\b(?:on|from|in)\s+(?:the\s+)?)\s*$", "", text[:match.start()])
        rest = prefix + " " + text[match.end():]
        if sheet and not _mentions_worksheet(rest) and not _SHEET_LIST.search(text):
            return sheet, rest
    raise StudioError(
        "Specify exactly one visible worksheet, for example “Sum Amount in sheet 'Travel'”." if english
        else "请明确指定一张可见工作表，例如“在《差旅费》工作表按部门汇总金额”。"
    )


def _worksheet_files(text: str, files: list[dict[str, Any]], english: bool) -> list[dict[str, Any]]:
    """Never treat a short filename embedded in a different name as an explicit selection."""
    if not re.search(_TABLE_SUFFIX, text):
        return []
    quoted = [m[0][1:-1] for m in re.finditer(_QUOTED, text) if re.search(_TABLE_SUFFIX, m[0])]
    start = r"(?:^|[^\w.-]|[在从于]|汇总|求和|合计|计算|平均)"
    end = r"(?=$|[^\w.-]|[的在中里内按]|汇总|求和|合计|计算|平均|\.(?:\s|$))"
    matches = []
    for row in files:
        name = _normalize(row["name"])
        if name not in text or not re.search(_TABLE_SUFFIX + "$", name):
            continue
        if (quoted and name in quoted) or (not quoted and re.search(start + re.escape(name) + end, text)):
            matches.append(row)
    if not matches or len(re.findall(_TABLE_SUFFIX, text)) != 1:
        raise StudioError(
            "Specify one exact workbook filename from this library." if english
            else "请写明资料库中一个完全匹配的工作簿文件名。"
        )
    return matches


def _column(query: str, headers: list[tuple[int, str]], english: bool) -> tuple[int, str, str]:
    # Only unambiguous named columns or a single obvious amount column are valid.
    named = []
    amounts = []
    for key, raw in headers:
        parsed = _UNITS.fullmatch(_normalize(raw))
        if not parsed:
            continue
        label = parsed[1].strip()
        if not label or len(label) > 64:
            continue
        field = (key, label, parsed[2] or "")
        if re.search(r"(?<![a-z])" + re.escape(label) + r"(?![a-z])", query):
            named.append(field)
        if re.fullmatch(r"(?:金额|总金额|合价|总价|费用|开支|amount|cost|total price)", label):
            amounts.append(field)
    if not named and _MONEY.search(query):
        named = amounts
    named = [x for x in named if not any(x[1] != y[1] and x[1] in y[1] for y in named)]
    if len(named) != 1:
        raise StudioError(
            "Specify one unique numeric column header, for example “Sum Amount”." if english
            else "请在问题里指定一个不重复的数值列名，例如“采购明细.csv 的金额合计是多少”"
        )
    return named[0]


def _check_scope(query: str, label: str, english: bool) -> None:
    rest = query.replace(label, " ") if len(label) > 1 else re.sub(r"(?<![a-z])" + re.escape(label) + r"(?![a-z])", " ", query)
    rest = _CALC.sub(" ", rest)
    rest = re.sub(r"总(?=\s|$)|均值|数字|多少[个件条张份]|钱", " ", rest)
    if rest.strip() and (len(rest) > 160 or not _SCOPE.fullmatch(rest)):
        raise StudioError(
            "Use a whole column or group by one header. For filters, export the selected rows first." if english
            else "可以汇总整列或按一个表头分组。若要筛选，请先导出需要的明细再计算。"
        )


def _value(cell: str, location: str, unit: str, english: bool) -> tuple[Decimal, str]:
    clean = _normalize(cell).replace("−", "-")
    if clean.endswith("%"):
        raise StudioError(f"{location} is a percentage. Convert it first." if english
                          else f"{location} 是百分比，请先明确换算规则后再计算")
    if re.match(r"^(?:\d{4}-\d{2}-\d{2}(?:[t ]|$)|\d+:\d{2}:\d{2})", clean):
        raise StudioError(f"{location} is a date or time and cannot be added as a number." if english
                          else f"{location} 是日期或时间，不能直接作为数值计算")
    sign = -1 if clean.startswith("(") and clean.endswith(")") else 1
    if sign < 0:
        clean = clean[1:-1].strip()
    marker = re.match(r"^(?:¥|人民币|cny|rmb|\$|usd|€|eur)", clean)
    denomination = ""
    if marker:
        denomination = marker[0]
        clean = clean[marker.end():].strip()
    if clean.endswith("元"):
        if denomination in {"usd", "$", "eur", "€"}:
            raise StudioError("Use one unambiguous currency." if english else "币种不明确，请统一为一种单位后再计算")
        denomination = "元"
        clean = clean[:-1].strip()
    if unit and clean.endswith(unit) and unit not in {"%", "元"}:
        clean = clean[:-len(unit)].strip()
    if (not _NUMBER.fullmatch(clean)) or (sign < 0 and clean[0] in "+-"):
        raise StudioError(f"{location} has a missing or nonnumeric value, or an inconsistent unit." if english
                          else f"{location} 有非数值、空白或单位不一致的单元格，未给出不完整的结果")
    return Decimal(clean.replace(",", "")) * sign, _currency(denomination)


def _currency(value: str) -> str:
    if value in {"元", "人民币", "¥", "cny", "rmb"}:
        return "元"
    return {"$": "USD", "usd": "USD", "€": "EUR", "eur": "EUR"}.get(value, value)


def _display(number: Decimal) -> str:
    return format(number.normalize(), "f")


def _average(values: list[Decimal], english: bool) -> str:
    average = sum(values, Decimal(0)) / Decimal(len(values))
    rounded = average.quantize(Decimal("0.000001"))
    return (("≈ " if english else "约 ") if rounded != average else "") + _display(rounded)


def _grouping(request: str, header: list[tuple[int, str]], english: bool) -> tuple[str, int, str]:
    if english:
        request = re.sub(r"\b(?:group(?:ed)?\s+)?by\b", "group by", request)
    if not re.search(r"按|\bgroup by\b", request):
        return request, 0, ""
    matches = []
    for column, name in header:
        if not 0 < len(name) <= 64:
            continue
        pattern = r'(?:按(?:照)?|\bgroup by\b)\s*[“‘"]?' + re.escape(_normalize(name))
        pattern += r'[”’"]?\s*(?:分组)?'
        result, count = re.subn(pattern, " ", request)
        if count == 1:
            matches.append((result, column, name))
    if len(matches) != 1:
        raise StudioError("Group by one header, for example “Sum Amount by Department”." if english
                          else "请按一个表头名称分组，例如“按品项汇总金额”")
    return matches[0]


def _location(raw: str, english: bool) -> str:
    return re.sub(r" · 第 (\d+) 行$", r" · Row \1", raw) if english else raw


def _source_row(location: str) -> str:
    # A worksheet title itself may contain the word used for a text-chunk suffix.
    return re.sub(r" · 字符 \d+–\d+$", "", location)


def _compute(
    db: Library, question: str, request: str, file: dict[str, Any], rows: list[tuple[str, list[tuple[int, str]]]],
    *, english: bool,
) -> dict[str, Any]:
    header = rows[0][1]
    headings = {col for col, _ in header}
    request, group_by, group_title = _grouping(request, header, english)
    key, label, unit = _column(request, header, english)
    _check_scope(request, label, english)
    if re.search(r"(?:日期|时间戳|\b(?:date|datetime|timestamp))$", label):
        raise StudioError("Choose a numeric column. Dates and timestamps cannot be added." if english
                          else "日期和时间戳不能直接作为数值计算，请选择数值列")
    if unit in {"%", "万元", "千元"} or label.endswith("%"):
        raise StudioError("Convert the column to a common numeric unit first." if english
                          else "请先将该列换算为统一的明细数值")
    values = []
    bare = False
    groups: dict[str, list[Decimal]] = {}
    units = {_currency(unit)} if unit else set()
    locations = []
    for raw, cells in rows[1:]:
        db.check()
        where = _location(raw, english)
        if any(_ROLLUP.fullmatch(value.strip()) for _, value in cells):
            raise StudioError(f"{where} contains a subtotal or total. Export detail rows without totals first." if english
                              else f"{where} 含合计行，请先导出不含小计或合计的明细，避免重复计算")
        fields = dict(cells)
        if not headings.issuperset(fields) or (file["kind"] == "csv" and len(fields) != len(header)):
            raise StudioError(f"{where} does not match the headers. Check the columns first." if english
                              else f"{where} 与表头列数不符，请检查表格分隔符和明细")
        value, currency = _value(fields.get(key, ""), where, unit, english)
        if group_by:
            group = fields.get(group_by, "").strip()
            if not group or len(group) > 80 or not group.isprintable():
                raise StudioError(f"{where} has an empty, too long or unsupported grouping value." if english
                                  else f"{where} 的分组值为空、过长或格式不支持，未计算")
            groups.setdefault(group, []).append(value)
            if len(groups) > 100:
                raise StudioError("Filter the table first. Up to 100 groups are supported." if english
                                  else "分组过多，单次最多 100 组，请先筛选表格")
        if currency:
            units.add(currency)
        else:
            bare = True
        if len(units) > 1:
            raise StudioError("The column mixes currencies or units." if english
                              else "同一列出现多种货币或单位，不能直接计算")
        values.append(value)
        locations.append(raw)
    shown = {loc: i for i, loc in enumerate(locations)}
    if len(shown) != len(values):
        raise StudioError("Duplicate row numbers. Check the worksheet." if english else "表格行号不唯一，请检查工作表结构")
    evidence: list[Evidence] = []
    for section in db.sections(file["id"], 80000):
        loc = _source_row(section.location)
        if loc in shown and (not evidence or _source_row(evidence[-1].location) != loc):
            evidence.append(section)
    if [_source_row(e.location) for e in evidence] != locations:
        raise StudioError("The table is only partly indexed. Check the rows and refresh the library." if english
                          else "表格原文未完整索引，请检查表头与明细后刷新再试")
    title = dict(header)[key].strip()
    suffix = (" " + next(iter(units))) if units else ""
    if not unit and units and bare:
        raise StudioError("Specify the same currency in the header or in every row." if english
                          else "部分单元格缺少货币，请在表头或每行注明同一单位")
    count = len(values)
    total = sum(values, Decimal(0))
    source = file["name"]
    if file["kind"] == "spreadsheet":
        source += " · " + rows[0][0].rsplit(" · 第 ", 1)[0]
    average = _average(values, english)
    lines = [
        f"{source} · {title} · {count} visible rows",
        f"Total {_display(total)}{suffix}, average {average}{suffix}.",
        f"Minimum {_display(min(values))}{suffix}, maximum {_display(max(values))}{suffix}.",
    ] if english else [
        f"{source} · {title} · {count} 条可见明细",
        f"合计 {_display(total)}{suffix}，平均 {average}{suffix}。",
        f"最小值 {_display(min(values))}{suffix}，最大值 {_display(max(values))}{suffix}。",
    ]
    if groups:
        lines.append(f"\nGrouped by {group_title}" if english else f"\n按{group_title}分组")
        for group, records in groups.items():
            subtotal = _display(sum(records, Decimal(0)))
            mean = _average(records, english)
            lines.append(
                f"{group} · {len(records)} rows · Total {subtotal}{suffix} · Average {mean}{suffix}" if english
                else f"{group} · {len(records)} 条 · 合计 {subtotal}{suffix} · 平均 {mean}{suffix}"
            )
    if count > 24:
        lines.append("All visible rows included. Showing the first and last 12." if english
                     else "已计算全部可见明细，以下展示首尾各 12 条。")
    picks = list(range(count)) if count <= 24 else [*range(12), *range(count - 12, count)]
    for idx, item in enumerate(picks, 1):
        location = _location(locations[item], english)
        lines.append(f"[{idx}] {location}  {_display(values[item])}{suffix}")
    return db.save_answer(question, "\n".join(lines), [evidence[i] for i in picks], "本地表格计算")


def arithmetic(db: Library, query: str, files: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Only use this route when the user explicitly asks for a numerical aggregation."""
    cleaned = _normalize(query)
    operation = _CALC.search(cleaned)
    if not operation:
        return None
    english = operation[0].isascii()
    # An XLS index only contains selected visible constants. Do not total its
    # snippets, or silently substitute an XLSX/CSV with a matching stem.
    legacy = [row for row in files if row["kind"] == "xls"]
    if re.search(r"\.xls(?![a-z0-9_])", cleaned) or (
        legacy and not any(row["kind"] in ("spreadsheet", "csv") for row in files)
    ):
        raise StudioError(
            "XLS is indexed for search only. Save as XLSX and import it for exact calculations." if english
            else "旧版 XLS 仅支持检索。请先另存为 XLSX 并导入，再进行精确计算。"
        )
    if legacy and not re.search(_TABLE_SUFFIX, cleaned) and any(
        len(Path(row["name"]).stem) >= 2 and _normalize(Path(row["name"]).stem) in cleaned for row in legacy
    ):
        raise StudioError(
            "Specify the full .xlsx or .csv filename. Convert XLS to XLSX before calculating." if english
            else "请指定完整的 .xlsx 或 .csv 文件名。旧版 XLS 请先另存为 XLSX 并导入。"
        )
    sheet, cleaned = _worksheet_request(cleaned, english)
    operation = _CALC.search(cleaned)
    if not operation or re.search(r"不要|不用|如何|怎么做|为什么|解释|[不别]要?计算|\bwhy\b", cleaned):
        return None
    english = operation[0].isascii()
    named = _worksheet_files(cleaned, files, english) if sheet else [
        r for r in files if r["kind"] != "xls" and _normalize(r["name"]) in cleaned
    ]
    kinds = {"spreadsheet"} if sheet else {"csv", "spreadsheet"}
    choices = [r for r in (named or files) if r["kind"] in kinds]
    if not choices:
        if sheet:
            raise StudioError(
                "Select an indexed XLSX workbook before specifying a worksheet." if english
                else "请先选择已导入的 XLSX 工作簿，再指定工作表。"
            )
        return None
    candidates = [] if sheet else [
        r for r in choices if len(Path(r["name"]).stem) >= 2 and _normalize(Path(r["name"]).stem) in cleaned
    ]
    if candidates:
        choices = candidates
    topical = _MONEY.search(query) or re.search(
        r"表|合计|求和|平均|总数|数量|最高|最低|总计|最[大小]值|按.+汇总|(?:total|average|mean|sum|maximum|minimum)\b",
        query, re.I,
    )
    if not (sheet or named or candidates or topical):
        return None
    if len(choices) != 1 or len(named) > 1:
        raise StudioError(
            "Specify one complete filename to calculate." if english else "当前有多张表，请在问题里写明要计算的完整文件名"
        )
    target = db.selection([choices[0]["id"]])[0]
    name = _normalize(target["name"])
    request = cleaned
    if named:
        token = re.escape(name)
        request = re.sub(rf"(?:[在从于]|\b(?:on|from)\s+)?\s*(?:《{token}》|{token})", " ", cleaned)
    elif candidates:
        request = cleaned.replace(Path(name).stem, " ")
    db.progress("核对表格明细", 0, 0, target["name"])
    path = db.source(target["id"])
    try:
        rows = verified_table(path, target["fingerprint"], sheet=sheet)
    except TableError as exc:
        raise StudioError(exc.english if english else str(exc)) from exc
    db.check()
    db.source(target["id"])
    with localcontext() as ctx:
        ctx.prec = 55
        return _compute(db, query, request, target, rows, english=english and bool(sheet))
