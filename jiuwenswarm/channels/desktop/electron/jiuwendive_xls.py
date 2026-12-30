# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Read-only Excel 97–2003 text indexing. Never use this projection for arithmetic.

xlrd normally presents cached formula results as ordinary cell values. Give it
only passive BIFF8 records, at their original offsets, and bound the resources
it can use before asking it to materialize a worksheet.
"""

from __future__ import annotations

import io
import math
import struct

import xlrd
from xlrd import biffh as b
from xlrd import compdoc

if __package__:
    from .jiuwendive_documents import _BUILTIN_FORMATS, _MAX_CHARS, _Index, _Limit, _custom_number_format, _formatted_value
else:
    from jiuwendive_documents import _BUILTIN_FORMATS, _MAX_CHARS, _Index, _Limit, _custom_number_format, _formatted_value


class _Container(compdoc.CompDoc):
    """Constrain xlrd's directory recursion and short stream chains before it follows them."""

    def _get_stream(
        self, mem: bytes, base: int, sat: list[int], sec_size: int, start_sid: int,
        size: int | None = None, name: str = "", seen_id: int | None = None,
    ) -> bytes:
        if size is not None and not 0 < size <= len(mem):
            raise ValueError
        if seen_id is None:
            # The regular-sector reader detects cycles. The short-sector reader needs its own bound.
            if size is None or size >= 4096 or sec_size != 64:
                raise ValueError
            sid = start_sid
            for _ in range((size + 63) // 64):
                if not 0 <= sid < len(sat) or sid * 64 >= len(mem):
                    raise ValueError
                sid = sat[sid]
            if sid != compdoc.EOCSID:
                raise ValueError
        data = super()._get_stream(mem, base, sat, sec_size, start_sid, size, name, seen_id)
        if size is not None and len(data) != size:
            raise ValueError
        if name == "directory":
            if len(data) > 128 * 128 or len(data) % 128 or data[66] != 5:
                raise ValueError
            seen = {0}
            for pos in range(0, len(data), 128):
                if not data[pos + 66]:
                    continue
                for child in struct.unpack_from("<iii", data, pos + 68):
                    if child == -1:
                        continue
                    if child in seen or not 0 < child < len(data) // 128 or data[child * 128 + 66] not in (1, 2):
                        raise ValueError
                    seen.add(child)
        return data


def _workbook(raw: bytes) -> bytes:
    # Only ordinary 512-byte OLE2 containers with an inline FAT index.
    if (len(raw) % 512 or raw[:8] != compdoc.SIGNATURE or struct.unpack_from("<4H", raw, 26) != (3, 0xFFFE, 9, 6)
            or struct.unpack_from("<I", raw, 56)[0] != 4096
            or struct.unpack_from("<ii", raw, 68) not in {(-2, 0), (-1, 0), (0, 0)}):
        raise ValueError
    log = io.StringIO()
    source = _Container(raw, logfile=log)
    entries = [entry for entry in source.dirlist if entry.name.casefold() in {"workbook", "book"}]
    if len(entries) != 1 or entries[0].parent != 0 or entries[0].etype != 2:
        raise ValueError
    stream = source.get_named_stream(entries[0].name)
    if not stream or log.tell():
        raise ValueError
    return stream


def _check_strings(chunks: list[bytes]) -> None:
    """Check lengths before xlrd allocates shared strings and rich text run lists."""
    total, unique = struct.unpack_from("<II", chunks[0])
    if unique > total or unique > 50000 or sum(map(len, chunks)) > 2 * 1024 * 1024:
        raise _Limit
    sections = iter(chunks)
    block, pos = next(sections), 8
    for _ in range(unique):
        if pos == len(block):
            block, pos = next(sections), 0
        chars, flags = struct.unpack_from("<HB", block, pos)
        if flags & ~9 or chars > 32767:  # No phonetic overlays or undocumented extensions.
            raise ValueError
        pos += 3
        runs, units = 0, chars
        if flags & 8:
            runs = struct.unpack_from("<H", block, pos)[0]
            pos += 2
        while chars:
            step = 1 + (flags & 1)
            count = min(chars, (len(block) - pos) // step)
            chars -= count
            pos += count * step
            if chars:
                if pos != len(block):
                    raise ValueError
                block, pos = next(sections), 1
                flags = block[0]
                if flags not in (0, 1):
                    raise ValueError
        if runs > 256:
            raise ValueError
        previous = -1
        for _run in range(runs):
            if pos == len(block):
                block, pos = next(sections), 0
            offset, _font = struct.unpack_from("<HH", block, pos)
            if not previous < offset <= units:
                raise ValueError
            previous = offset
            pos += 4
    if pos != len(block) or next(sections, None) is not None:
        raise ValueError


# PROTECT, PASSWORD, WINDOWPROTECT, OBJECTPROTECT, SCENPROTECT and revision protection.
_PROTECTION = {0x12, 0x13, 0x19, 0x63, 0xDD, 0x1AF, 0x1BC}
_GLOBAL = {b.XL_BOUNDSHEET, b.XL_DATEMODE, b.XL_SST, b.XL_XF, b.XL_FONT, b.XL_FORMAT, b.XL_PALETTE}
_CELLS = {b.XL_LABELSST, b.XL_LABEL, b.XL_NUMBER, b.XL_RK, b.XL_MULRK, b.XL_BOOLERR, b.XL_BLANK, b.XL_MULBLANK}
_SHEET = _CELLS | {
    b.XL_COLINFO, b.XL_ROW, b.XL_DEFAULTROWHEIGHT, b.XL_DEFCOLWIDTH, b.XL_STANDARDWIDTH, b.XL_WINDOW2,
    b.XL_MERGEDCELLS,
}
_LENGTHS = {
    b.XL_BOF: (16,), b.XL_LABELSST: (10,), b.XL_NUMBER: (14,), b.XL_RK: (10,), b.XL_BOOLERR: (8, 9),
    b.XL_DEFCOLWIDTH: (2,), b.XL_STANDARDWIDTH: (2,), b.XL_DEFAULTROWHEIGHT: (4,), b.XL_COLINFO: (10, 12),
    b.XL_DATEMODE: (2,), b.XL_WINDOW2: (18,), b.XL_BLANK: (6,),
}


def _passive(index: _Index, stream: bytes) -> tuple[bytes, list[int], list[int]]:
    """Retain cell data and visibility metadata, excluding every formula, name, object and link."""
    out = bytearray(stream)
    pos = records = width_budget = merged = fonts = 0
    bounds: set[int] = set()
    visible: list[int] = []
    keys: list[int] = []
    formats: set[int] = set()
    sst: list[bytes] = []
    sheet = active = in_strings = False
    widths: dict[int, int] = {}
    occupied: set[int] = set()
    cols: set[int] = set()
    rows: set[int] = set()
    unique: set[int] = set()
    while pos < len(stream):
        if not active and pos and not bounds and not any(stream[pos:]):
            break
        if records % 512 == 0:
            index.check()
        records += 1
        code, length = struct.unpack_from("<HH", stream, pos)
        end = pos + 4 + length
        if records > 100000:
            raise _Limit
        if length > 8224 or end > len(stream):
            raise ValueError
        data = stream[pos + 4:end]
        if code in _LENGTHS and length not in _LENGTHS[code]:
            raise ValueError
        if code in {b.XL_FILEPASS, 0x5B, 0x86, 0x868} or (code in _PROTECTION and data != b"\0\0"):
            raise ValueError
        if code in {b.XL_DEFAULTROWHEIGHT, b.XL_DEFCOLWIDTH, b.XL_STANDARDWIDTH, b.XL_WINDOW2,
                    b.XL_DATEMODE, b.XL_PALETTE}:
            if code in unique:
                raise ValueError
            unique.add(code)
        keep = code in (_SHEET if sheet else _GLOBAL)
        in_strings = in_strings and code == b.XL_CONTINUE
        if code == b.XL_BOF:
            if active or struct.unpack_from("<HH", data) != (0x600, 0x10 if pos else 5):
                raise ValueError
            if pos:
                bounds.remove(pos)
                widths.clear()
                occupied.clear()
                cols.clear()
                rows.clear()
                unique.clear()
            sheet, active, keep = bool(pos), True, True
        elif not active:
            raise ValueError
        elif code == b.XL_EOF:
            if length or (not sheet and not bounds):
                raise ValueError
            active, keep = False, True
        elif not sheet and code == b.XL_BOUNDSHEET:
            offset, hidden, kind, size, wide = struct.unpack_from("<IBBBB", data)
            if (kind or hidden > 2 or offset in bounds or len(bounds) >= 64 or not 1 <= size <= 31
                    or wide > 1 or length != 8 + size * (1 + wide)):
                raise ValueError
            if not hidden:
                visible.append(len(bounds))
            bounds.add(offset)
        elif not sheet and code == b.XL_XF:
            if length != 20 or len(keys) >= 4096:
                raise ValueError
            keys.append(struct.unpack_from("<H", data, 2)[0])
        elif not sheet and code == b.XL_FONT:
            fonts += 1
            if fonts > 1024 or length > 1024:
                raise _Limit
        elif not sheet and code == b.XL_PALETTE:
            if length > 226 or length != 2 + 4 * struct.unpack_from("<H", data)[0]:
                raise ValueError
        elif not sheet and code == b.XL_FORMAT:
            fmt = struct.unpack_from("<H", data)[0]
            if fmt in formats or len(formats) >= 1024 or length > 1024:
                raise ValueError
            formats.add(fmt)
        elif not sheet and code == b.XL_SST:
            if sst:
                raise ValueError
            sst.append(data)
            in_strings = True
        elif in_strings:
            sst.append(data)
            keep = True
        elif sheet and code == b.XL_WSBOOL and struct.unpack_from("<H", data)[0] & 0x10:
            raise ValueError  # Dialog sheet, not a worksheet.
        elif sheet and code == b.XL_ROW:
            row = struct.unpack_from("<H", data)[0]
            if length != 16 or row in rows:
                raise ValueError
            rows.add(row)
        elif sheet and code == b.XL_COLINFO:
            first, last = struct.unpack_from("<HH", data)
            if not 0 <= first <= last <= 256 or not cols.isdisjoint(range(first, last + 1)):
                raise ValueError
            cols.update(range(first, last + 1))
        elif sheet and code == b.XL_MERGEDCELLS:
            if length != 2 + 8 * struct.unpack_from("<H", data)[0]:
                raise ValueError
            for top, bottom, left, right in struct.iter_unpack("<HHHH", data[2:]):
                if not top <= bottom < 20000 or not left <= right < 256:
                    raise ValueError
                merged += (bottom - top + 1) * (right - left + 1)
                if merged > 50000:
                    raise _Limit
        elif sheet and (code in _CELLS or code in b.XL_FORMULA_OPCODES):
            row, first = struct.unpack_from("<HH", data)
            last = first
            if code == b.XL_LABEL:
                count, wide = struct.unpack_from("<HB", data, 6)
                if wide > 1 or length != 9 + count * (wide + 1):
                    raise ValueError
            if code in {b.XL_MULRK, b.XL_MULBLANK}:
                last = struct.unpack_from("<H", data, length - 2)[0]
                if length != 6 + (last - first + 1) * (6 if code == b.XL_MULRK else 2):
                    raise ValueError
            if row >= 20000 or not first <= last <= 255:
                raise _Limit
            addresses = range(row * 256 + first, row * 256 + last + 1)
            if not occupied.isdisjoint(addresses):
                raise ValueError
            occupied.update(addresses)
            previous = widths.get(row, 0)
            widths[row] = max(previous, last + 1)
            width_budget += widths[row] - previous
            if width_budget > 500000 or len(occupied) > 100000:
                raise _Limit
            if code in b.XL_FORMULA_OPCODES:
                index.warn("已跳过公式及缓存结果。", "Formulas and cached results were skipped.")
        if not keep:
            out[pos:end] = struct.pack("<HH", b.XL_UNKNOWN, length) + bytes(length)
        pos = end
    if bounds or active or not sheet or not keys:
        raise ValueError
    if sst:
        _check_strings(sst)
    return bytes(out), visible, keys


def _visible_font(book: xlrd.book.Book, xf: xlrd.formatting.XF, font_index: int) -> bool:
    if not book.font_list and font_index == 0:
        return True
    if not 0 <= font_index < len(book.font_list):
        return False
    font = book.font_list[font_index]
    fill = xf.background
    bg = book.colour_map.get(fill.pattern_colour_index) if fill.fill_pattern else (255, 255, 255)
    fg = (0, 0, 0) if font.colour_index in {64, 32767} else book.colour_map.get(font.colour_index)
    return font.height > 0 and fg is not None and fg != bg


def _mode(book: xlrd.book.Book, key: int, xf: xlrd.formatting.XF, custom: dict[int, str]) -> str:
    # xlrd rewrites unknown format indexes to General. Compare the original XF key.
    if (key != xf.format_key or xf.protection.formula_hidden or xf.is_style
            or not _visible_font(book, xf, xf.font_index)):
        return "unsupported"
    parent = book.xf_list[xf.parent_style_index]
    if (not xf._format_flag and parent.format_key != key) or parent.protection.formula_hidden:
        return "unsupported"
    if key in custom:
        return custom[key]
    if key == 49:
        return "text"
    # An unqualified built-in currency format is locale-dependent.
    mode = _BUILTIN_FORMATS.get(key, "unsupported")
    return "unsupported" if mode == "USD" else mode


def _value(index: _Index, cell: xlrd.sheet.Cell, mode: str, sheet: xlrd.sheet.Sheet, epoch: bool) -> str:
    if mode != "unsupported":
        if cell.ctype == xlrd.XL_CELL_TEXT:
            return cell.value
        if cell.ctype == xlrd.XL_CELL_BOOLEAN and cell.value in (0, 1):
            return "TRUE" if cell.value else "FALSE"
        if (cell.ctype in (xlrd.XL_CELL_NUMBER, xlrd.XL_CELL_DATE)
                and mode not in {"text", "boolean"} and math.isfinite(cell.value)):
            if not cell.value and not sheet.show_zero_values:
                return ""
            raw = str(int(cell.value)) if cell.value.is_integer() else str(cell.value)
            text = _formatted_value(index, raw, mode, epoch)
            return "" if text.startswith("[") else text
    index.warn("已跳过错误值或显示格式不明确的单元格。", "Errors or cells with unverifiable formatting were omitted.")
    return ""


def _sheet(index: _Index, sheet: xlrd.sheet.Sheet, modes: list[str], epoch: bool) -> None:
    covered = set()
    for top, bottom, left, right in sheet.merged_cells:
        covered.update((r, c) for r in range(top, bottom) for c in range(left, right) if r != top or c != left)
    hidden = set()
    for col in range(sheet.ncols):
        info = sheet.colinfo_map.get(col)
        if (info and (info.hidden or not info.width)) or sheet.computed_column_width(col) == 0:
            hidden.add(col)
    for row in range(sheet.nrows):
        if row % 64 == 0:
            index.check()
        info = sheet.rowinfo_map.get(row)
        if info and (info.hidden or not info.height):
            continue
        if (not info or info.has_default_height) and (sheet.default_row_hidden or sheet.default_row_height == 0):
            continue
        values = []
        size = 0
        for col, cell in enumerate(sheet.row(row)):
            if col in hidden or (row, col) in covered or cell.ctype in (xlrd.XL_CELL_BLANK, xlrd.XL_CELL_EMPTY):
                continue
            runs = sheet.rich_text_runlist_map.get((row, col), ())
            if not 0 <= cell.xf_index < len(modes) or any(
                not _visible_font(sheet.book, sheet.book.xf_list[cell.xf_index], font) for _, font in runs
            ):
                index.warn("已跳过样式不明确的单元格。", "Cells with unverifiable styling were omitted.")
                continue
            value = _value(index, cell, modes[cell.xf_index], sheet, epoch)
            if value:
                size += len(value)
                if size > _MAX_CHARS:
                    raise _Limit
                values.append(xlrd.cellname(row, col) + " " + value)
        if values:
            label = index.say(f"第 {row + 1} 行", f"Row {row + 1}")
            index.add(f"{sheet.name} · {label}", " | ".join(values))


def read_xls(index: _Index, raw: bytes) -> None:
    """Index only visible, unprotected, non-formula values in one bounded BIFF8 workbook."""
    if len(raw) > 6 * 1024 * 1024:
        raise _Limit
    index.check()
    stream, visible, keys = _passive(index, _workbook(raw))
    log = io.StringIO()
    with xlrd.open_workbook(
        file_contents=stream, logfile=log, on_demand=True, formatting_info=True, ragged_rows=True,
    ) as book:
        if (book.biff_version != 80 or book.datemode not in (0, 1)
                or len({name.casefold() for name in book.sheet_names()}) != book.nsheets):
            raise ValueError
        labels = {"@": "text", '"TRUE";"TRUE";"FALSE"': "boolean"}
        custom = {item.format_key: labels.get(item.format_str) or _custom_number_format(item.format_str)
                  for item in book.format_list}
        modes = [_mode(book, key, xf, custom) for key, xf in zip(keys, book.xf_list, strict=True)]
        for number in visible:
            index.check()
            sheet = book.sheet_by_index(number)
            if sheet.visibility or log.tell():
                raise ValueError
            _sheet(index, sheet, modes, book.datemode == 1)
            book.unload_sheet(number)
    if index.parts:
        index.warn("旧版 XLS 仅供检索可见常量。请另存为 XLSX 后进行精确计算。",
                   "XLS search covers visible constants only. Save as XLSX for exact calculations.")
    else:
        index.warn("XLS 未找到可核实的可见常量，仅保留文件信息。", "No verifiable visible XLS constants. Metadata only.")
