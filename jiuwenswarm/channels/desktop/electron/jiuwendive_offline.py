# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Local presentation for small generated web tools. Source is written, never evaluated here."""

from __future__ import annotations

import base64
import hashlib
import html
import re
from html.parser import HTMLParser
from pathlib import Path

_MARKUP_TASK = re.compile(
    r"self-contained offline HTML|离线网页|单页(?:网页|应用|工具)|网页(?:应用|工具|版|小工具|计算器)|"
    r"\boffline (?:web|html)|\bsingle[- ]page (?:tool|app)", re.I,
)
_CUSTOM = re.compile(r"设计稿|自定义样式|配色|布局|CSS\s*文件|\b(?:custom style|layout|theme)\b", re.I)


def uses_template(request: str, path: str) -> bool:
    return (Path(path).suffix.lower() in {".html", ".htm"}
            and bool(_MARKUP_TASK.search(request)) and not _CUSTOM.search(request))


def instruction(zh: bool) -> str:
    if zh:
        return (
            "你在生成一个离线工具。宿主已提供完整 HTML 外壳和响应式样式。"
            "只输出一个用三个反引号包围的 html 代码块，第一行用 <h1> 写简短工具名，"
            "然后是中文标签、原生控件、结果，最后是一个 <script> 实现所有交互。"
            "只写 body 内部，不写 head、body、样式、注释、解释或外部依赖。"
            "表单用 label 包裹 input，可用 class=\"row\" 横排，结果用 <output>，主按钮无 class。"
            "只用 addEventListener 绑定，禁止内联事件、innerHTML、联网、eval 和 Function。"
            "校验空值，动态内容用 createElement 与 textContent。"
            "按键事件只绑定一次。每个操作改变状态后立即更新显示。"
            "如实现清单，须能增删、勾选、重开恢复，渲染时同步 checkbox.checked。"
            "令所有变更都执行同一个 commit() 函数，统一存入独立的 localStorage 键并立即 render()。"
            "如实现计时，设置输入只在全新开始时读取，继续必须从剩余进度开始。"
            "使用简洁的原生 JavaScript。不需要记录的工具避免存储。"
        )
    return (
        "Generate one offline tool inside an existing styled responsive page. Return only one fenced html "
        "block containing an h1 title, labelled controls, output and one final script with working interactions. "
        "Body contents only. No head, body, styling, comments or dependencies. Wrap inputs in labels. "
        "Use class=\"row\" for groups. Bind with addEventListener. Use explicit DOM lookups, validate input, "
        "createElement and textContent. For task lists support adding, completing, removing and restoring items "
        "with a dedicated localStorage key, and render checked states. Route every mutation through commit() "
        "to persist and render immediately. Bind each button once. On resume "
        "use remaining time, never the initial duration. Compact vanilla JS. "
        "No inline events, innerHTML, network, eval or Function."
    )


_STYLE = """
:root{color-scheme:light;--ink:#14213c;--dim:#536888;--line:#d8e1ef;--brand:#2254cb;
  font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif}
*{box-sizing:border-box}
body{margin:0;min-height:100vh;display:grid;align-content:center;justify-items:center;color:var(--ink);
  background:radial-gradient(ellipse at top left,#e5eefa,transparent 68%),#f4f7fb;
  padding:clamp(14px,4vw,48px);font-size:16px;line-height:1.55}
main{display:grid;gap:18px;width:min(100%,640px);min-width:0;padding:clamp(20px,5vw,46px);
  border:1px solid #e0e7f0;background:white;border-radius:24px;box-shadow:0 18px 58px #25385810;overflow-wrap:anywhere}
main>*{min-width:0}h1{margin:0 0 8px;font-size:clamp(24px,5vw,34px);line-height:1.25;letter-spacing:-.02em}
h2,h3,p,ul,ol{margin:0}.row{display:flex;align-items:end;gap:10px;flex-wrap:wrap}
.row>*{flex:1 1 110px;min-width:0}label{display:grid;gap:7px;font-weight:500;color:var(--dim);font-size:15px}
.row>label[for]{flex:0 1 auto}.row>input:not([type=checkbox],[type=radio]){flex:1 1 85px}
.row>input[type=checkbox],.row>input[type=radio]{flex:0 0 auto}
input,select,textarea,button{font:inherit;color:var(--ink);border:1px solid var(--line);
  padding:11px 14px;border-radius:10px;max-width:100%;background:#fcfdff}
input:not([type=checkbox],[type=radio]),textarea,select{width:100%}textarea{min-height:120px;resize:vertical}
input[type=checkbox],input[type=radio]{accent-color:var(--brand)}button{font-weight:600;background:var(--brand);
  color:white;cursor:pointer;border-color:transparent}button:hover:not(:disabled){filter:brightness(.94)}
button.secondary{color:#244171;background:#edf2fa}button:disabled{opacity:.53;cursor:default}
:focus-visible{outline:3px solid #568cfb99;outline-offset:2px}
output,#output,#result{display:block;padding:16px 18px;background:#edf4ff;color:#1847ad;border-radius:12px;font-size:1.15em;
  font-weight:600;font-variant-numeric:tabular-nums;white-space:pre-wrap}
ul,ol{padding-left:0;list-style:none}li{display:flex;align-items:center;gap:10px;border-top:1px solid var(--line);
  padding:11px 0;flex-wrap:wrap}li button{margin-left:auto;font-size:.9em;padding:6px 10px}
:is(div,section):has(>input[type=checkbox]):has(>button){display:flex;flex-wrap:wrap;align-items:center;
  gap:10px;padding:10px 0;border-top:1px solid var(--line)}
:is(div,section,li):has(>input[type=checkbox]:checked)>:is(label,span){text-decoration:line-through;color:var(--dim)}
:is(div,section):has(>input[type=checkbox])>button{margin-left:auto;background:#f1f4fa;color:#344962;padding:6px 10px}
label:has(>input:is([type=checkbox],[type=radio])){display:flex;align-items:center;flex-wrap:nowrap;gap:10px}
:is(div,section,li):has(>label>input[type=checkbox]):has(>button){display:flex;align-items:center;gap:10px;flex-wrap:wrap}
:is(div,section,li):has(>label>input[type=checkbox])>button{margin-left:auto;background:#fff;color:#334661;padding:6px 10px}
label:has(>input[type=checkbox]:checked)>span{text-decoration:line-through}
main>button+button{background:#edf2fa;color:#244171}
input:is([type=checkbox],[type=radio]){width:18px;height:18px;flex-shrink:0}
table{border-collapse:collapse;display:block;overflow-x:auto}th,td{padding:8px;border-bottom:1px solid var(--line)}
pre{overflow:auto}canvas,svg,img{max-width:100%}
.note{color:var(--dim);font-size:.92em}.clock{font-variant-numeric:tabular-nums;text-align:center;
  font-size:clamp(30px,9vw,64px);font-weight:600;letter-spacing:.035em;line-height:1.35}
form{display:grid;gap:16px}form .row>label{flex:1 1 160px}li>label{flex:1 1 190px;min-width:0;overflow-wrap:anywhere}
li>button+button{margin-left:0}#status:empty{display:none}#list:empty{display:none}
li label input[type=checkbox]{cursor:pointer}input[type=search]{font-size:.95em}
@media(max-width:540px){li>label{flex-basis:100%}button{min-height:40px}}
"""

_POLICY = ("default-src 'none'; script-src 'sha256-{digest}'; style-src 'unsafe-inline'; "
           "img-src data: blob:; media-src blob: data:; base-uri 'none'; form-action 'none'; object-src 'none'")


class _Fragment(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.title: list[str] = []
        self.in_title = False
        self.scripts = 0
        self.ends = 0
        self.code: list[str] = []
        self.in_script = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if any(key.startswith("on") for key, _ in attrs):
            raise ValueError("inline action")
        if tag in {"html", "head", "body", "base", "meta", "iframe", "object", "embed", "link", "frame"}:
            raise ValueError("unexpected document or external component")
        if tag == "script":
            if any(key == "src" for key, _ in attrs):
                raise ValueError("external script")
            self.scripts += 1
            self.in_script = True
        if tag == "h1":
            self.in_title = True

    def handle_endtag(self, tag: str) -> None:
        if tag == "h1":
            self.in_title = False
        if tag == "script":
            self.ends += 1
            self.in_script = False

    def handle_data(self, data: str) -> None:
        if self.in_title:
            self.title.append(data)
        if self.in_script:
            self.code.append(data)


def render(source: str, zh: bool) -> str:
    """Reject partial interactive fragments. A generated HTML file is still untrusted source."""
    source = source.replace("\r\n", "\n").replace("\r", "\n")
    fragment = _Fragment()
    fragment.feed(source)
    fragment.close()
    code = "".join(fragment.code)
    if not code.strip() or fragment.scripts != 1 or fragment.ends != 1:
        raise ValueError("incomplete web tool")
    # Catch common generation mistakes. This is a quality check, not a sandbox for model output.
    if re.search(r"\.(?:inner|outer)HTML\b(?!\s*=\s*(?:''|\"\"|\x60\x60)\s*(?:;|\n|$))|\.insertAdjacentHTML\b|"
                 r"\bdocument\.write(?:ln)?\b|\b(?:eval|Function|fetch|XMLHttpRequest|WebSocket)\s*\(", code):
        raise ValueError("unsafe web component")
    listeners = re.findall(r"^([a-zA-Z_$][\w$]*)\.addEventListener\(\s*['\"]click['\"]", code, re.M)
    if len(listeners) != len(set(listeners)):
        raise ValueError("multiple top-level handlers for one control")
    digest = base64.b64encode(hashlib.sha256(code.encode()).digest()).decode()
    policy = _POLICY.format(digest=digest)
    title = "".join(fragment.title).strip()[:96] or ("离线工具" if zh else "Offline tool")
    language = "zh-CN" if zh else "en"
    return (
        f'<!doctype html>\n<html lang="{language}">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width,initial-scale=1">\n'
        f'<meta http-equiv="Content-Security-Policy" content="{policy}">\n'
        f'<title>{html.escape(title)}</title>\n<style>{_STYLE}</style>\n</head>\n'
        f'<body>\n<main>\n{source.strip()}\n</main>\n</body>\n</html>\n'
    )
