# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Small self-contained offline tools. The model describes data, not executable template code."""

from __future__ import annotations

import ast
import html
import json
import re
import secrets
from typing import Any

if __package__:
    from . import jiuwendive_offline as offline
else:
    import jiuwendive_offline as offline


def instruction(zh: bool) -> str:
    """Describe a constrained fast path. Unrepresented requests keep the free-form path."""
    intro = (
        "需要按要求创建一个离线工具。判断以下结构能否完整满足要求。如果可以，"
        "只返回一个用三个反引号包围的 json 代码块，使用中文标题和字段。示例结构按需选一个，"
        "字段名和表达式根据实际需求生成。把字段写成用户能读懂的名称。"
        "fields 只填一条数据所需的字段名字符串，清单默认只需一个字段，不要列出第几条任务。"
        "能用算术表达式表示的计算器必须选择 formula，表达式的变量必须按顺序用 a,b,c，不要换成其他名字。"
        "字段名保留需求中给定的单位，例如体重（千克）。结果没有单位时 unit 填空字符串。"
        "请严格遵照字段结构，不要增加额外功能或字段。"
        if zh else
        "Choose an offline tool only if one of the following schemas satisfies the full request. "
        "Return only a single fenced json block. Give it a short title and meaningful field labels in English. "
        "Adapt the example to the request. Fields are strings for one record. One field for a plain todo list. "
        "Include any input units requested in the labels. Use an empty string for a dimensionless output. "
        "Do not add unrelated features or object keys."
    )
    return intro + "\n" + (
        '1. 数字计算 / numeric form: {"kind":"formula","title":"面积","fields":["长","宽"],'
        '"expression":"a*b","button":"计算","unit":"m²"}. '
        '1-6 inputs in order a,b,c,d,e,f. Use numbers, parentheses and + - * / only.\n'
        '2. 待办清单或记录 / local list with add, edit, search, remove and persistence: '
        '{"kind":"records","title":"待办清单","fields":["任务"],"checkable":true}. '
        '1-6 text fields. Set checkable=false for records without a completed state.\n'
        '3. 倒计时 / adjustable countdown with pause and reset: '
        '{"kind":"countdown","title":"倒计时","seconds":0}. Initial seconds from request or 0.\n'
        '4. 计分牌或计数 / score counters with plus, minus and reset: '
        '{"kind":"counters","title":"记分牌","fields":["A","B"]}. 1-6 named counters.\n'
        '5. Only if no schema can represent every requirement, output {"kind":"custom"} with no other fields.'
    )


def _text(value: Any, limit: int = 45) -> str:
    if (not isinstance(value, str) or not value.strip() or len(value) > limit
            or not value.isprintable() or any(c in value for c in "<>")):
        raise ValueError("invalid label")
    return html.escape(value.strip())


def _formula(code: Any, count: int) -> list[Any]:
    """Compile a length-limited arithmetic expression into inert JSON for a fixed evaluator."""
    if not isinstance(code, str) or not re.fullmatch(r"[a-f0-9(). +*/-]{1,120}", code):
        raise ValueError("invalid expression")
    seen: set[int] = set()

    def visit(node: ast.expr) -> list[Any]:
        if isinstance(node, ast.Name) and len(node.id) == 1 and node.id in "abcdef"[:count]:
            position = ord(node.id) - ord("a")
            seen.add(position)
            return ["field", position]
        if isinstance(node, ast.Constant) and type(node.value) in {int, float} and abs(node.value) <= 1e12:
            return ["number", node.value]
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            return ["-", ["number", 0], visit(node.operand)]
        if isinstance(node, ast.BinOp):
            symbol = {ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.Div: "/"}.get(type(node.op))
            if symbol:
                return [symbol, visit(node.left), visit(node.right)]
        raise ValueError("unsupported arithmetic")

    try:
        root = ast.parse(code.strip(), mode="eval")
    except (ValueError, SyntaxError, RecursionError) as exc:
        raise ValueError("invalid expression") from exc
    tree = visit(root.body)
    if seen != set(range(count)):
        raise ValueError("unused input")
    return tree


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    record = dict(pairs)
    if len(record) != len(pairs):
        raise ValueError("duplicate fields")
    return record


def render(data: str, zh: bool) -> str:
    """Only write source. Neither templates nor generated code are run by the desktop controller."""
    try:
        if len(data) > 2048:
            raise ValueError("large template")
        spec = json.loads(data, object_pairs_hook=_unique)
    except RecursionError as exc:
        raise ValueError("deeply nested template") from exc
    if not isinstance(spec, dict) or not isinstance(spec.get("kind"), str):
        raise ValueError("invalid template")
    kind = spec["kind"]
    keys = {
        "formula": {"fields", "expression", "button", "unit"},
        "records": {"fields", "checkable"},
        "countdown": {"seconds"},
        "counters": {"fields"},
    }
    if kind not in keys or set(spec) - keys[kind] - {"kind", "title"}:
        raise ValueError("custom implementation required")
    title = _text(spec.get("title"))
    heading = f"<h1>{title}</h1>\n"
    if kind == "countdown":
        body, code = _countdown(spec, zh)
    else:
        raw = spec.get("fields")
        if not isinstance(raw, list) or not 1 <= len(raw) <= 6:
            raise ValueError("invalid field count")
        labels = [_text(item, 36) for item in raw]
        if kind == "records" and len(labels) > 1:
            numbered = [re.fullmatch(r"(.+?)\s*([0-9]+)", label) for label in labels]
            if (all(numbered) and len({m[1] for m in numbered if m}) == 1
                    and [int(m[2]) for m in numbered if m] == list(range(1, len(labels) + 1))
                    and numbered[0] and numbered[0][1].casefold() in {"任务", "待办", "事项", "task", "item", "todo"}):
                labels = [numbered[0][1]]
        if len(set(labels)) != len(labels):
            raise ValueError("duplicate field")
        if kind == "formula":
            body, code = _calculator(spec, labels, zh)
        elif kind == "records":
            body, code = _records(spec, labels, zh)
        else:
            body, code = _counters(labels, zh)
    content = heading + body + '\n<script>\n"use strict";\n' + _HELPERS + code + "\n</script>"
    return offline.render(content, zh)


_HELPERS = """
const byId = id => document.getElementById(id);
const zh = document.documentElement.lang.startsWith("zh");
const result = byId("result");
const fields = [...document.querySelectorAll("[data-field]")];
"""


def _calculator(spec: dict[str, Any], labels: list[str], zh: bool) -> tuple[str, str]:
    tree = _formula(spec.get("expression"), len(labels))
    button = _text(spec.get("button", "计算" if zh else "Calculate"), 20)
    raw_unit = spec.get("unit", "")
    if not isinstance(raw_unit, str):
        raise ValueError("invalid unit")
    unit = "" if raw_unit.strip().casefold() in {"", "无", "无单位", "none", "n/a"} else _text(raw_unit, 16)
    if all(label.casefold() == chr(ord("a") + i) for i, label in enumerate(labels)):
        labels = [f"数值 {i + 1}" if zh else f"Value {i + 1}" for i in range(len(labels))]
    inputs = "".join(
        f'<label>{name}<input data-field type="number" step="any" inputmode="decimal" placeholder="0"></label>'
        for name in labels
    )
    example = html.escape(spec["expression"].strip())
    expression = re.sub("[a-f]", lambda m: labels[ord(m[0]) - 97], example)
    body = (
        f'<p class="note">{expression}</p><form id="form"><div class="row">{inputs}</div>'
        f'<button type="submit">{button}</button></form><output id="result" aria-live="polite" data-unit="{unit}">—</output>'
    )
    return body, "const expression = " + json.dumps(tree, separators=(",", ":")) + ";\n" + _CALCULATOR


_CALCULATOR = """
function calculate(node, values) {
  const [op, a, b] = node;
  if (op === "field") return values[a];
  if (op === "number") return a;
  const left = calculate(a, values), right = calculate(b, values);
  if (op === "+") return left + right;
  if (op === "-") return left - right;
  if (op === "*") return left * right;
  return right === 0 ? NaN : left / right;
}
byId("form").addEventListener("submit", event => {
  event.preventDefault();
  const values = fields.map(el => el.valueAsNumber);
  if (!values.every(Number.isFinite)) {
    result.textContent = zh ? "请填写所有数字" : "Enter a number in every field";
    return;
  }
  const value = calculate(expression, values);
  result.textContent = Number.isFinite(value)
    ? (Number(value.toPrecision(14)) + " " + result.dataset.unit).trim()
    : (zh ? "请检查除数或数值范围" : "Check the divisor and numeric range");
});
fields.forEach(input => input.addEventListener("input", () => result.textContent = "—"));
"""


def _countdown(spec: dict[str, Any], zh: bool) -> tuple[str, str]:
    duration = spec.get("seconds", 0)
    if type(duration) is not int or not 0 <= duration <= 359999:
        raise ValueError("invalid duration")
    labels = ["小时", "分钟", "秒"] if zh else ["Hours", "Minutes", "Seconds"]
    initial = (duration // 3600, duration // 60 % 60, duration % 60)
    inputs = "".join(
        f'<label>{name}<input data-field type="number" min="0" max="{limit}" value="{value}"></label>'
        for name, limit, value in zip(labels, [99, 59, 59], initial)
    )
    start, pause, reset = ("开始", "暂停", "重置") if zh else ("Start", "Pause", "Reset")
    body = (
        f'<output id="result" class="clock" role="timer"></output><div class="row">{inputs}</div>'
        f'<div class="row"><button id="start">{start}</button><button id="pause" class="secondary">{pause}</button>'
        f'<button id="reset" class="secondary">{reset}</button></div><p id="status" role="status" class="note"></p>'
    )
    return body, _COUNTDOWN


_COUNTDOWN = """
const start = byId("start"), pause = byId("pause"), statusLabel = byId("status");
let phase = "ready", left = 0, deadline = 0, handle;
function read() {
  if (fields.some(el => !el.validity.valid || !Number.isInteger(el.valueAsNumber))) return NaN;
  return fields.reduce((count, el) => count * 60 + el.valueAsNumber, 0) * 1000;
}
function display() {
  const total = Math.ceil(left / 1000);
  result.textContent = Number.isFinite(total)
    ? [Math.floor(total / 3600), Math.floor(total / 60) % 60, total % 60].map(n => String(n).padStart(2, "0")).join(":")
    : "--:--:--";
}
function change(next, message = "") {
  phase = next;
  clearInterval(handle);
  fields.forEach(input => input.disabled = phase === "paused" || phase === "running");
  pause.disabled = phase !== "running";
  start.disabled = phase === "running";
  start.textContent = phase === "paused" ? (zh ? "继续" : "Resume") : (zh ? "开始" : "Start");
  statusLabel.textContent = message;
  display();
}
function tick() {
  left = Math.max(0, deadline - Date.now());
  if (!left) change("finished", zh ? "时间到" : "Time is up");
  else display();
}
start.addEventListener("click", () => {
  if (phase === "running") return;
  if (phase !== "paused") left = read();
  if (!Number.isFinite(left) || left <= 0) {
    change("ready", zh ? "请设置大于零的有效时长" : "Enter a positive duration");
    return;
  }
  deadline = Date.now() + left;
  change("running", zh ? "倒计时中" : "Counting down");
  handle = setInterval(tick, 125);
});
pause.addEventListener("click", () => {
  if (phase !== "running") return;
  tick();
  if (left > 0) change("paused", zh ? "已暂停" : "Paused");
});
function reset() {
  left = read();
  change("ready");
}
byId("reset").addEventListener("click", reset);
fields.forEach(input => input.addEventListener("input", reset));
reset();
"""


def _records(spec: dict[str, Any], labels: list[str], zh: bool) -> tuple[str, str]:
    checkable = spec.get("checkable", True)
    if type(checkable) is not bool:
        raise ValueError("invalid list configuration")
    controls = "".join(
        f'<label>{label}<input data-field type="text" maxlength="500" required autocomplete="off"></label>'
        for label in labels
    )
    add, search = ("添加", "搜索记录") if zh else ("Add", "Search entries")
    privacy = ("仅在当前浏览器中保存，清除网站数据会移除记录。" if zh else
               "This browser saves the list locally. Clearing site data removes entries.")
    body = (
        f'<form id="form"><div class="row">{controls}<button type="submit" id="add">{add}</button></div></form>'
        f'<input type="search" placeholder="{search}" aria-label="{search}" id="filter">'
        '<output id="result" aria-live="polite"></output><ul id="list"></ul>'
        f'<p class="note">{privacy}</p><p role="status" id="status"></p>'
    )
    settings = f'const checkable = {json.dumps(checkable)}, key = "jd-list-{secrets.token_hex(12)}";\n'
    return body, settings + _RECORDS


_RECORDS = """
const form = byId("form"), list = byId("list"), filter = byId("filter");
const statusLabel = byId("status");
let entries = [], editing = -1, writable = true;
try {
  const stored = JSON.parse(localStorage.getItem(key) || "[]");
  if (!Array.isArray(stored) || stored.length > 2000 ||
      !stored.every(row => row && typeof row.done === "boolean" && Array.isArray(row.values) &&
        row.values.length === fields.length && row.values.every(v => typeof v === "string" && v.length <= 500))) {
    throw new Error("Invalid records");
  }
  entries = stored;
} catch {
  writable = false;
  statusLabel.textContent = zh ? "本机记录无法读取，本次修改仅在当前页面保留。" : "Cannot read records. Changes last only until closing.";
}
function cancelEdit() {
  form.reset();
  editing = -1;
  byId("add").textContent = zh ? "添加" : "Add";
}
function commit() {
  if (writable) {
    try {
      localStorage.setItem(key, JSON.stringify(entries));
      statusLabel.textContent = "";
    } catch {
      statusLabel.textContent = zh ? "浏览器无法保存修改，请在关闭前复制重要记录。" : "Storage unavailable. Copy your changes before closing.";
    }
  }
  render();
}
function action(name, onClick) {
  const button = document.createElement("button");
  button.type = "button";
  button.textContent = name;
  button.className = "secondary";
  button.addEventListener("click", onClick);
  return button;
}
function render() {
  const needle = filter.value.trim().toLocaleLowerCase();
  list.replaceChildren();
  entries.forEach((row, index) => {
    const title = row.values.join(" · ");
    if (!title.toLocaleLowerCase().includes(needle)) return;
    const item = document.createElement("li");
    const label = document.createElement("label");
    if (checkable) {
      const check = document.createElement("input");
      check.type = "checkbox";
      check.checked = row.done;
      check.addEventListener("change", () => {
        row.done = check.checked;
        commit();
      });
      label.append(check);
    }
    const span = document.createElement("span");
    span.textContent = title;
    label.append(span);
    const edit = action(index === editing ? (zh ? "取消" : "Cancel") : (zh ? "编辑" : "Edit"), () => {
      if (editing === index) cancelEdit();
      else {
        editing = index;
        fields.forEach((field, col) => field.value = row.values[col]);
        byId("add").textContent = zh ? "保存" : "Save";
      }
      render();
      fields[0].focus();
    });
    const remove = action(zh ? "删除" : "Remove", () => {
      entries.splice(index, 1);
      if (editing === index) cancelEdit();
      else if (editing > index) editing--;
      commit();
    });
    item.append(label, edit, remove);
    list.append(item);
  });
  const complete = entries.filter(row => row.done).length;
  result.textContent = (zh ? "共 " + entries.length + " 项" : "Total " + entries.length) +
    (checkable ? (zh ? " · 已完成 " : " · Completed ") + complete : "") +
    (needle ? (zh ? " · 匹配 " : " · Matches ") + list.childElementCount : "");
}
form.addEventListener("submit", event => {
  event.preventDefault();
  const values = fields.map(field => field.value.trim());
  if (values.some(v => !v)) return;
  if (editing >= 0) entries[editing].values = values;
  else if (entries.length < 2000) entries.push({ values, done: false });
  else {
    statusLabel.textContent = zh ? "最多保留 2000 项" : "This list holds up to 2,000 entries";
    return;
  }
  filter.value = "";
  cancelEdit();
  commit();
  fields[0].focus();
});
filter.addEventListener("input", render);
render();
"""


def _counters(labels: list[str], zh: bool) -> tuple[str, str]:
    counters = "".join(
        f'<div class="row"><strong>{name}</strong><button class="secondary" aria-label="{name} −1">−</button>'
        f'<output aria-live="polite">0</output><button aria-label="{name} +1">+</button></div>'
        for name in labels
    )
    return counters + '<button id="reset" class="secondary">' + ("重置" if zh else "Reset") + "</button>", _COUNTERS


_COUNTERS = """
for (const row of document.querySelectorAll(".row")) {
  const [subtract, add] = row.querySelectorAll("button");
  const total = row.querySelector("output");
  function increment(step) {
    total.textContent = String(Math.max(0, Number(total.textContent) + step));
  }
  subtract.addEventListener("click", () => increment(-1));
  add.addEventListener("click", () => increment(1));
}
byId("reset").addEventListener("click", () => {
  document.querySelectorAll("output").forEach(total => total.textContent = "0");
});
"""
