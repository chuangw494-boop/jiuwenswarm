# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Resolve unambiguous speech locally, leaving open-ended tasks to the visual planner."""

from __future__ import annotations

import re
import sys
import unicodedata
from dataclasses import dataclass, field
from typing import Any

from openskydive import instant
from openskydive.act.mapping import Mapping
from openskydive.commands import Command, parse_line
from openskydive.types import Frame

if __package__:
    from . import jiuwendive_controls as controls
    from . import jiuwendive_editor as editor
    from .jiuwendive_browser import continuation, visual_target
else:
    import jiuwendive_controls as controls
    import jiuwendive_editor as editor
    from jiuwendive_browser import continuation, visual_target


@dataclass(frozen=True)
class Action:
    kind: str
    target: str = ""
    params: dict[str, Any] = field(default_factory=dict)


_QUOTED = re.compile(r'''("[^"]*"|“[^”]*”|「[^」]*」|‘[^’]*’|(?<!\w)'[^']*'(?!\w))''')
_POLITE = re.compile(r"^(?:你好[, ]*|麻烦你?|帮我|请你?|清(?=启动|打开)|给我|替我|先|please +|(?:could|can|would) you +)", re.I)


def _mask(text: str) -> str:
    # Preserve offsets into the original speech without treating literal text
    # as an action, a conjunction or the name of an application.
    return _QUOTED.sub(lambda match: "\ufffc" * len(match[0]), text)


def _literal(text: str) -> str:
    return text[1:-1] if _QUOTED.fullmatch(text) else text


def clean(speech: str) -> str:
    """Normalize spoken punctuation and polite prefixes outside quoted text."""
    fragments = _QUOTED.split(speech)
    for index in range(0, len(fragments), 2):
        normalized = unicodedata.normalize("NFKC", fragments[index])
        fragments[index] = re.sub(r"(?<=[\u3400-\u9fff]) +(?=[\u3400-\u9fff])", "", normalized)
    value = "".join(fragments).strip(" ,。!")
    if value.endswith(".") and not value.endswith(".."):
        value = value[:-1].rstrip()
    while True:
        match = _POLITE.match(value)
        if not match:
            return value
        value = value[match.end():].lstrip(" ,")


def app_name(spoken: str) -> str:
    """Translate aliases only. The operating system resolves all other installed names."""
    name = clean(spoken)
    if editor.is_vscode(name):
        return "Visual Studio Code"
    mac = sys.platform == "darwin"
    aliases = {
        "谷歌浏览器": "Google Chrome", "chrome": "Google Chrome", "safari浏览器": "Safari",
        "edge": "Microsoft Edge", "微软浏览器": "Microsoft Edge", "火狐": "Firefox", "火狐浏览器": "Firefox",
        "系统设置": "System Settings" if mac else "Settings", "计算器": "Calculator",
        "访达": "Finder", "访答": "Finder" if mac else name, "文件资源管理器": "File Explorer",
        "文本编辑": "TextEdit" if mac else "Notepad", "文本编辑器": "TextEdit" if mac else "Notepad",
        "记事本": "TextEdit" if mac else "Notepad", "终端": "Terminal" if mac else "Windows Terminal",
        "日历": "Calendar", "备忘录": "Notes", "预览": "Preview", "微信": "WeChat" if mac else "微信",
        "企业微信": "WeCom" if mac else "企业微信", "excel": "Microsoft Excel" if mac else "Excel",
        "word": "Microsoft Word" if mac else "Word", "ppt": "Microsoft PowerPoint" if mac else "PowerPoint",
    }
    return aliases.get(name.casefold().replace(" ", ""), name)


_DIGITS = "零一二三四五六七八九"
_NUMBER = r"(?:[0-9]{1,5}|[一二三四五六七八九十两百千万零〇]{1,10})"
_POSITION = {
    "中间": (.5, .5), "中央": (.5, .5), "中心": (.5, .5), "正中": (.5, .5), "正中间": (.5, .5),
    "左上角": (.05, .05), "右上角": (.95, .05), "左下角": (.05, .95), "右下角": (.95, .95),
    "左上": (.05, .05), "右上": (.95, .05), "左下": (.05, .95), "右下": (.95, .95),
    "左边": (.25, .5), "右边": (.75, .5), "上方": (.5, .25), "下方": (.5, .75),
    "center": (.5, .5), "centre": (.5, .5), "middle": (.5, .5), "top left": (.05, .05),
    "top right": (.95, .05), "bottom left": (.05, .95), "bottom right": (.95, .95),
}
_DELTA = {"左": (-1, 0), "右": (1, 0), "上": (0, -1), "下": (0, 1),
          "left": (-1, 0), "right": (1, 0), "up": (0, -1), "down": (0, 1)}


def _number(word: str) -> int:
    word = word.replace("两", "二").replace("〇", "零")
    if word.isdecimal():
        return int(word)
    total = digit = 0
    for char in word:
        if char in _DIGITS:
            digit = digit * 10 + _DIGITS.index(char)
        else:
            total += (digit or 1) * {"十": 10, "百": 100, "千": 1000, "万": 10000}[char]
            digit = 0
    return total + digit


_SCREEN_QUESTION = re.compile(
    r"^(?:(?:请问(?:一下)?|告诉我|解释(?:一下)?|描述(?:一下)?|读(?:一下|一读)|看(?:一下|一看|下|看)|总结(?:一下)?|"
    r"读出|解读(?:一下)?)?[, ]*(?:(?:当前|现在|这个|这张|目前|眼前)(?:的)?)*(?:屏幕|画面|窗口|页面|网页|对话框|弹窗)"
    r"(?:上|中|里|内|的|显示|提示|报|有|是|写|说|讲|[, ]|$)"
    r"|(?:当前|现在)(?:有没有显示|已(?:经)?显示|显示的|显示了|看到|提示的|弹出的)"
    r"|(?:(?:read|summari[sz]e|describe|explain) (?:what(?:'s| is) (?:on|in) )?|"
    r"(?:what|which|why|where|how|does|is|are|can you see)\b.{0,60}?)"
    r"(?:(?:my|this|the|current|on|on[- ]screen|visible|active) )*(?:screen|window|page|dialog|error)\b)", re.I,
)


def screen_question(text: str) -> bool:
    """Answer explicit questions about visible content without opening an action loop."""
    if not isinstance(text, str) or not 1 <= len(text) <= 600 or not text.isprintable():
        return False
    speech = _mask(clean(text))
    if not _SCREEN_QUESTION.match(speech):
        return False
    return bool(re.search(
        r"什么|为啥|为何|哪里|哪个|哪一|几个|几天|多少|怎么|了吗|了没|没有|是否|吗|能否|[?？]|"
        r"^(?:解释|描述|读|看一下|看看|看下|总结|解读|what|which|why|where|how|does|is |are |can you see|read |"
        r"summari[sz]e |describe |explain )", speech, re.I,
    ))


_BUTTON_VERB = re.compile(
    r"(?:(?P<double>双击(?:一下)?|double[ -]click\b)|"
    r"(?P<right>右击(?:一下)?|右键(?:点击|单击|点)?(?:一下)?|right[ -]click\b)|"
    r"(?P<select>选中|选择|select\b)|"
    r"(?:左键)?(?:点击|单击|轻点|点选|点开|点)(?:一下)?|(?:(?:single|left)[ -])?click\b)\s*(?P<target>.*)", re.I,
)
_UNCLEAR_CONTROL = re.compile(
    r"[,。!?;、]|如果|若是|假如|要是|除非|否则|前提是|是否|能否|的话|然后|再点|并且|之前|之后|或|还是|"
    r"(?:按钮|[左右](?:侧|边)|[上下]角)(?:和|与|并)|按钮(?:后|时|即可|用来)|\bbutton +to\b|"
    r"第 *[零〇一二两三四五六七八九十百千万\d]|(?:上|下)一(?:个|条|项)|\d+ *号(?:按钮|链接|结果)|"
    r"\b(?:button|item|result|link) +#? *\d+\b|"
    r"^(?:向|往)?[左右上下](?:边|侧)?(?:移|挪|滑|拖|滚)|"
    r"\b(?:if|unless|when|once|before|after|then|and|or|first|second|third|fourth|fifth|sixth|seventh|eighth|"
    r"ninth|tenth|last|next|previous|number +\d+|\d+(?:st|nd|rd|th))\b",
    re.I,
)


def _named_control(target: str, verb: str, *, selecting: bool) -> Action | None:
    """Keep the original name for the live hit test, but reject ambiguous instructions before dispatch."""
    if verb == "drag" or not 1 <= len(target) <= 80:
        return None
    masked = _mask(target)
    if masked.casefold() in _POSITION or visual_target(masked) or _UNCLEAR_CONTROL.search(masked):
        return None
    label, region = controls._positioned_name(target)
    if not label:
        return None
    quoted = "\ufffc" in masked
    if not quoted and label in {"it", "that", "this", "one", "there", "the", "on", "它", "这里", "那里", "这个", "那个"}:
        return None
    button = re.search(r"按钮$| button(?:$| (?:in|on|at) )", masked, re.I)
    if verb == "right" and not button and re.match(r"拖|移动|挪动|滑动|滚动|(?:drag|move|slide|scroll)\b", masked, re.I):
        return None
    if selecting and not (button or region and re.search(r"(?:列表|导航栏|工具栏|菜单|侧栏|边栏)(?:里|中|内|上)", masked)):
        return None
    return Action("control", verb, {"label": target})


def _pointer(text: str) -> Action | None:
    value = re.sub(r"^(?:把|将|法)?(?:我的|这个)?(?:鼠标指针|鼠标光标|鼠标|光标|指针)\s*", "", text, flags=re.I)
    value = re.sub(r"^(?:把|将)(?=.{1,10}移到)", "", value)
    moving = re.fullmatch(
        r"(移动|移|挪动|挪|拖动|拖拽|拖|move\b|drag\b)\s*(?:(?:the\s+)?(?:鼠标指针|鼠标光标|鼠标|光标|指针|mouse|cursor|pointer)\s*)?"
        r"(?:到|至|to\s+)?(.+)", value, re.I,
    )
    offset = re.fullmatch(
        rf"(?:向|往)?(上|下|左|右|up|down|left|right)(?:边|侧)?\s*(?:移动|移|挪动|挪|拖动|拖)?\s*"
        rf"({_NUMBER})\s*(?:个?像素?|项素|点|px|pixels?)?", moving[2] if moving else value, re.I,
    )
    if offset and (moving or value != text or re.search("移动|像素", value)):
        dx, dy = _DELTA[offset[1].lower()]
        distance = _number(offset[2])
        verb = "drag" if re.search("拖|drag", value, re.I) else "move"
        return Action("pointer", verb, {"offset": (dx * distance, dy * distance)})
    click = _BUTTON_VERB.fullmatch(value)
    hover = re.fullmatch(r"(?:悬停(?:在|到)?|(?:hover (?:over|on)|mouse over)\b)\s*(.+)", value, re.I)
    if moving or click or hover:
        if moving:
            verb = "drag" if moving[1].startswith("拖") or moving[1].lower() == "drag" else "move"
            target = moving[2]
        elif hover:
            verb, target = "move", hover[1]
        else:
            verb = "right" if click["right"] else "double" if click["double"] else "click"
            target = click["target"]
            if value[0].isascii():
                target = re.sub(r"^on +", "", target, flags=re.I)
        target = re.sub(r"^the +", "", target, flags=re.I).strip()
        target = re.sub(r"^screen +(?=top|bottom|left|right|center|centre|middle)", "", target, flags=re.I)
        target = re.sub(r"^(?:屏幕|窗口)(?:上的?|的)?(?=左|右|上|下|顶|底|中|正中)", "", target)
        target = re.sub(rf"^坐标 *(?=\(? *{_NUMBER})", "", target)
        target = re.sub(r"\s+(?:of (?:the )?screen|screen)$", "", target, flags=re.I)
        target = re.sub(r"""(?<=按钮)上(?:面)?$|(?<=["'”’」])上(?:面)?$""", "", target)
        if hover:
            target = re.sub(r"(?<=按钮)上方$", "", target)
        selecting = bool(click and click["select"])
        if not target or target.casefold() in ("这里", "当前位置", "一下", "here"):
            return Action("pointer", verb) if click and not selecting else None
        coords = re.fullmatch(rf"\(?\s*({_NUMBER})\s*[,、 ]\s*({_NUMBER})\s*\)?", target)
        if coords and not selecting and not hover:
            return Action("pointer", verb, {"position": tuple(map(_number, coords.groups()))})
        if target.casefold() in _POSITION and moving:
            return Action("pointer", verb, {"fraction": _POSITION[target.casefold()]})
        return _named_control(target, verb, selecting=selecting)
    scroll = re.fullmatch(rf"(?:页面)?(?:向|往)?([上下左右])(?:滚动|滑动|滑|翻|滚)(?:一下|({_NUMBER})[页野])?", value)
    if scroll:
        dx, dy = _DELTA[scroll[1]]
        pages = _number(scroll[2]) if scroll[2] else 0
        if scroll[2] and not 1 <= pages <= 5:
            return None
        return Action("instant", params={"intent": instant.Intent(
            "scroll", dx=dx * 400, dy=dy * 400, pages=dy * pages,
        )})
    return None


def command_for(
    action: Action, frame: Frame, cursor: tuple[float, float] | None, control: tuple[float, float] | None = None,
) -> Command | None:
    """Resolve points on the freshly observed display. Never clamp a bad target to an edge."""
    if action.kind not in ("instant", "pointer", "control"):
        return None
    if action.kind != "instant" and action.target not in ("move", "drag", "click", "double", "right"):
        return None
    mapping = Mapping.for_frame(frame)
    location = mapping.to_shot(*cursor) if cursor else None
    if action.kind == "instant":
        intent = action.params.get("intent")
        if not isinstance(intent, instant.Intent) or intent.kind not in ("scroll", "click", "press", "type"):
            return None
        if intent.kind in ("scroll", "click") and not location:
            return None
        try:
            line, = instant.plan(intent, frame.width, frame.height, pointer=location)
        except instant.InstantError:
            return None
    else:
        destination = cursor
        if action.kind == "control":
            destination = control
        elif "position" in action.params:
            x, y = action.params["position"]
            destination = (mapping.origin_x + x, mapping.origin_y + y)
        elif "fraction" in action.params:
            fx, fy = action.params["fraction"]
            destination = (mapping.origin_x + fx * mapping.width_pt, mapping.origin_y + fy * mapping.height_pt)
        elif "offset" in action.params and location is not None:
            dx, dy = action.params["offset"]
            destination = (cursor[0] + dx, cursor[1] + dy)
        point = mapping.to_shot(*destination) if destination else None
        if not point:
            return None
        x, y = point
        if action.target == "drag":
            if location is None:
                return None
            line = f"drag {location[0]} {location[1]} {x} {y}"
        elif action.target == "right":
            line = f"click {x} {y} right"
        else:
            line = f"{action.target} {x} {y}"
    result = parse_line(line, width=frame.width, height=frame.height)
    return result if isinstance(result, Command) else None


_VIEW_NAMES = {
    "资源管理器": "explorer", "文件管理器": "explorer", "资源管理": "explorer", "explorer": "explorer",
    "全局搜索": "search", "搜索面板": "search", "search": "search", "search view": "search",
    "扩展": "extensions", "插件": "extensions", "扩展中心": "extensions", "插件商店": "extensions",
    "扩展面板": "extensions", "extensions": "extensions", "插件面板": "extensions", "extensions view": "extensions",
    "源代码管理": "source_control", "版本管理": "source_control", "source control": "source_control",
    "运行和调试": "run_view", "运行面板": "run_view", "run view": "run_view",
    "终端": "terminal", "集成终端": "terminal", "terminal": "terminal", "新建文件": "new_file",
    "命令面板": "palette", "命令行面板": "palette", "command palette": "palette", "quick open": "quick_open",
    "快速打开": "quick_open", "打开文件夹": "open_folder", "问题面板": "problems", "problems": "problems",
    "build": "build", "构建": "build", "编译": "build", "运行": "run", "run": "run", "调试": "debug", "debug": "debug",
    "插件市场": "extensions", "扩展市场": "extensions", "插件中心": "extensions", "扩展商店": "extensions",
    "扩展视图": "extensions", "插件视图": "extensions", "extensions panel": "extensions",
    "extension marketplace": "extensions", "运行与调试": "run_view", "run and debug": "run_view",
    "运行和调试视图": "run_view", "运行和调试面板": "run_view", "run and debug view": "run_view",
    "open folder": "open_folder", "open a folder": "open_folder", "新文件": "new_file", "new file": "new_file",
    "格式化文档": "format", "格式化代码": "format", "格式化当前文件": "format", "format document": "format",
    "转到定义": "definition", "跳转到定义": "definition", "查看定义": "definition", "go to definition": "definition",
    "查找所有引用": "references", "查看引用": "references", "go to references": "references",
    "转到符号": "symbol", "查找符号": "symbol", "go to symbol": "symbol",
    "重命名符号": "rename_symbol", "rename symbol": "rename_symbol",
    "快速修复": "quick_fix", "quick fix": "quick_fix",
    "切换行注释": "toggle_comment", "toggle line comment": "toggle_comment",
    "切换自动换行": "word_wrap", "toggle word wrap": "word_wrap",
    "切换断点": "breakpoint", "toggle breakpoint": "breakpoint",
    "文件内查找": "find", "查找面板": "find", "find in file": "find",
    "转到行": "go_to_line", "跳转到行": "go_to_line", "go to line": "go_to_line",
}
_BROWSER = r"(?:(?:(?:系统)?默认的?)?浏览器|(?:(?:the|my) +)?(?:default +)?browser\b)"
_OPEN = r"(?:打开|启动|切换到|切到|唤起|进入|open +|launch +|switch to +)"
_CREATE = re.compile(
    r"^(新建|创建|生成|编写|写|开发|实现|制作|做(?=一?个)|create\b|make\b|write\b|implement\b|develop\b|new\b)", re.I,
)
_LANGUAGES = {
    "python": "py", "派森": "py", "爬森": "py", "java": "java", "javascript": "js", "typescript": "ts",
    "html": "html", "网页": "html", "c++": "cpp", "c语言": "c", "c#": "cs", "kotlin": "kt", "swift": "swift",
    "rust": "rs", "golang": "go", "go": "go", "dart": "dart", "ruby": "rb", "php": "php",
    "css": "css", "json": "json", "markdown": "md", "文本": "txt", "yaml": "yaml", "sql": "sql", "xml": "xml",
    "js": "js", "ts": "ts", "jsx": "jsx", "tsx": "tsx", "lua": "lua", "scala": "scala",
    "shell": "sh", "bash": "sh", "vue": "vue", "powershell": "ps1", "toml": "toml", "c": "c",
}
_LANGUAGES.update({extension: extension for extension in _LANGUAGES.values()})
_LANG = "|".join(re.escape(key) for key in sorted(_LANGUAGES, key=len, reverse=True))
_LANGUAGE = re.compile(rf"(?<![a-zA-Z0-9])({_LANG})(?![a-zA-Z0-9])", re.I | re.ASCII)
_FILE = re.compile(r"(?:[\w+-]+[\\/])*[\w+-]+(?:\.[a-zA-Z0-9_-]+)+|(?:Makefile|Dockerfile|README|LICENSE)\b")
_NAMED = re.compile(
    r"并?保存为|存为|文件名(?:叫做?|为|是)|名字叫|名叫|命名为?|名为|叫做?|取名为?|\b(?:called|named)\b", re.I,
)
_NAMED_FILE = re.compile(r"(?:[\w+-]+[\\/])*[\w+-]+(?: +[\w+-]+)*(?:\.[a-zA-Z0-9_-]+)+")
_SOURCE_FORMAT = rf"(?P<language>{_LANG}) *的? *(?:(?:代码|程序|源)?文件|(?:source +)?file\b)"
_SPOKEN_NAME = r"(?P<name>[\w-]{1,64}?(?:\.[a-zA-Z0-9_-]{1,16})?)"
_TYPED_NAMES = [
    re.compile(rf"^(?:(?:一个|一份|个|an?\b|new\b) *)?{body}(?: *[,;] *(?P<goal>.+))?$", re.I)
    for body in (
        rf"(?:{_NAMED.pattern}) *{_SPOKEN_NAME}(?: *的 *| +){_SOURCE_FORMAT}",
        rf"{_SOURCE_FORMAT} *,? *(?:{_NAMED.pattern}) *{_SPOKEN_NAME}",
    )
]
_FILE_DESCRIPTION = re.compile(
    r"^[\w+ -]{1,60}(?:页面|网页|脚本|示例|组件|样式表|程序|page|script|component|program) +", re.I,
)
_DESCRIBED_SOURCE = re.compile(
    rf"^(?P<goal>[\w+ -]{{1,92}}?)(?:的 *| +)(?P<language>{_LANG}) *(?:源|代码|程序)?文件 +"
    rf"(?P<name>[\w+-]+(?:\.[a-zA-Z0-9_-]+)+)$", re.I,
)
_FILE_PREFIX = re.compile(
    rf"(?:一个|一份|个|空白|新的|普通|空(?=文件)|的|"
    rf"\.?(?:{_LANG}) *(?=的?(?:源|程序|代码)?文件|格式|(?:source +)?file\b|$)|程序文件|源文件|代码文件|文件|格式的?|"
    r"(?:an?|new|blank|empty|source|file)\b(?![.\\/]))[ :]*", re.I,
)
_VIEW_PREFIX = re.compile(r"^(?:打开|显示|切换到|切到|进入|执行|启动|开始|show +|open +|switch to +)(?:the +)?", re.I)
_EXTENSION = r"(?:插件|扩展(?:程序)?|extensions?\b|plug-?ins?\b)"
_CHECK = re.compile(
    r"^(?:检查|确认|查看|有没有|是否|已安装|查一下|看一下(?=.+(?:是否|有没有|装没装|装好了没有))|check\b|verify\b|is +)", re.I,
)
_INSTALL = re.compile(r"^(?:安装|装上|装个|装一下|install\b)", re.I)
_FIND = re.compile(r"^(?:搜索|查找|找一下|搜一下|找|搜|search(?: for)?\b|find\b|look for\b)", re.I)
_QUERY = re.compile(
    r"^(?!搜索 *结果|search +results?\b)(?:搜索|搜一搜|搜一下|查一下|查找|搜|search(?: for)?\b)[ :]*", re.I,
)
_COMMAND_TAIL = re.compile(
    r"(?:一下|(?:这个|当前)?(?:文件|项目|程序|代码|工程)|它|"
    r" (?:it|(?:(?:the|this|current) +)?(?:project|file|code|program)))$", re.I,
)
_LOCAL_WIDGET = re.compile(
    r"计算器|计时器|倒计时|秒表|番茄钟|时钟|日历|记账本|[计记]分[板牌]|待办清单|待办列表|抽签器|"
    r"转换器|换算器|生成器|格式化器|计数器|加法器|减法器|乘法器|除法器|调色板|画板|便签板|"
    r"\b(?:calculator|stopwatch|countdown|timer|calendar|scoreboard|converter|counter|to[- ]?do list)\b", re.I,
)
_TOOL_KIND = re.compile(
    r"工具|应用(?:程序)?|软件|程序|助手|小游戏|游戏|页面|表单|看板|仪表盘|"
    r"\b(?:tool|utility|app|application|game|dashboard|page|form)\b", re.I,
)
_OTHER_REQUEST = re.compile(
    r"教程|步骤|说明|文档|文章|介绍|故事|小说|评论|方案|计划书|设计稿|需求书|使用方法|示例文字|邮件|文案|"
    r"是什么|是否|能否|原理|解释|告诉我|权限|安装|插件|扩展|终端|命令行|执行|运行|构建|调试|编译|发送|"
    r"提交|登录|密码|密钥|验证码|支付|转账|入账|汇款|付款|打款|代付|自动报销|自动报账|"
    r"自动点击|自动打开|控制电脑|打开(?:浏览器|应用|软件|网站)|后台|后端|服务端|数据库|服务器|脚本|函数|"
    r"源码文件|代码文件|手机|桌面应用|微信小程序|支付宝小程序|鸿蒙|安卓|原生应用|"
    r"联网|天气预报|查天气|网络请求|调用接口|网上查询|获取(?:最新|天气)|实时(?:行情|价格|天气|汇率|数据)|"
    r"\b(?:tutorial|instructions?|guide|story|essay|article|email|documentation|description|plan|review|"
    r"install|run|execute|submit|send|pay|login|password|terminal|plugin|extension|script|function|api|server|"
    r"backend|database|native|desktop|mobile|android|ios|harmonyos|forecast|weather|online|"
    r"live +(?:data|prices|rates)|real[ -]?time +(?:data|prices|rates))\b", re.I | re.ASCII,
)


def _edit(op: str, **params: Any) -> Action:
    return Action("editor", op, params)


def _strip_file_descriptors(value: str) -> str:
    """Consume complete descriptors only, never words from a filename."""
    for _ in range(8):
        match = _FILE_PREFIX.match(value)
        if not match or value[match.end():].startswith((".", "/", "\\")):
            break
        if _FILE.match(value) and match[0].strip() not in ("一个", "一份", "个"):
            break
        value = value[match.end():]
    return value


def _spoken_filename(value: str) -> str:
    """A spoken dot joins only a single basename and a known source suffix in a file slot."""
    match = re.fullmatch(
        r"([\w-]{1,80}) *(?:点| +dot +) *([A-Za-z](?: *[A-Za-z]){0,9})(?: *的? *(?:源|代码)?文件?)?",
        value, re.I,
    )
    if not match or "点" in match[1]:
        return ""
    name = match[1] + "." + match[2].replace(" ", "").lower()
    return name if editor.infer_language(name) and editor.valid_relative_path(name) else ""


def _entrypoint(extension: str) -> str:
    return {"html": "index.html", "java": "Main.java", "css": "style.css"}.get(extension, f"main.{extension}")


def _starter(name: str, extension: str) -> str:
    """Start a named, otherwise empty project without waiting for model generation."""
    if not re.fullmatch(r"[\w-]{1,64}", name):
        return ""
    if extension == "html":
        return (
            '<!doctype html>\n<html>\n<head>\n  <meta charset="utf-8">\n'
            '  <meta name="viewport" content="width=device-width, initial-scale=1">\n'
            f'  <title>{name}</title>\n</head>\n<body>\n  <h1>{name}</h1>\n</body>\n</html>\n'
        )
    return {
        "py": 'if __name__ == "__main__":\n    print("Hello, world!")\n',
        "js": 'console.log("Hello, world!");\n',
        "ts": 'console.log("Hello, world!");\n',
        "java": 'public class Main {\n    public static void main(String[] args) {\n'
                '        System.out.println("Hello, world!");\n    }\n}\n',
        "go": 'package main\n\nimport "fmt"\n\nfunc main() {\n\tfmt.Println("Hello, world!")\n}\n',
        "rs": 'fn main() {\n    println!("Hello, world!");\n}\n',
        "c": '#include <stdio.h>\n\nint main(void) {\n    puts("Hello, world!");\n    return 0;\n}\n',
        "cpp": '#include <iostream>\n\nint main() {\n    std::cout << "Hello, world!" << std::endl;\n}\n',
        "cs": 'System.Console.WriteLine("Hello, world!");\n',
        "swift": 'print("Hello, world!")\n',
        "kt": 'fun main() {\n    println("Hello, world!")\n}\n',
        "json": '{}\n',
        "md": f'# {name}\n',
    }.get(extension, "")


_PROJECT_NAME = r"(?P<folder>[\w-]{1,64}?)"
_PROJECT_LABEL = r"(?:名为|名叫|名称为|命名为|名字叫|项目名为|叫做?|named\b|called\b|call +it\b)"
_PROJECT_PREFIX = rf"(?:(?:用|使用) *(?P<first>{_LANG}) *)?(?:新建|创建|开发|create\b|make\b) *(?:一个|个|an?\b|new\b)? *"
_PROJECT_TAIL = r"(?: *[,;] *(?P<request>.+))?"
_PROJECT_PATTERNS = [
    re.compile(_PROJECT_PREFIX + body + _PROJECT_TAIL, re.I) for body in (
        rf"{_PROJECT_LABEL} *{_PROJECT_NAME} *的? *(?P<lang>{_LANG})? *(?:项目|工程)",
        rf"(?P<lang>{_LANG})? *(?:项目|工程|project\b) *(?:, *)?{_PROJECT_LABEL} *{_PROJECT_NAME}",
        rf"(?P<lang>{_LANG})? *(?:项目|工程|project\b) +{_PROJECT_NAME}",
    )
]


def _new_project(text: str) -> Action | None:
    """Create one explicitly named child with a single runnable source entry point."""
    for pattern in _PROJECT_PATTERNS:
        match = pattern.fullmatch(text)
        if not match:
            continue
        languages = {_LANGUAGES[word.lower()] for word in (match["first"], match["lang"]) if word}
        name = match["folder"]
        if len(languages) != 1 or not editor.valid_relative_path(name, folder=True):
            return Action("ask", "project")
        extension = languages.pop()
        entry = _entrypoint(extension)
        starter = _starter(name, extension) if not match["request"] else ""
        content = {"content": starter} if starter else {"generate": text}
        return _edit("create_project", path=name, entry=entry, **content)
    partial = re.fullmatch(_PROJECT_PREFIX + rf"(?P<lang>{_LANG})? *(?:项目|工程|project\b)", text, re.I)
    if partial:
        language = partial["lang"] or partial["first"] or ""
        return Action("ask", "project", {"language": language})
    return None


def project_answer(answer: str, language: str) -> list[Action]:
    """A reply can supply a name, never start a tool or revive an unrelated suffix."""
    if not language or language.lower() not in _LANGUAGES:
        return []
    name = re.fullmatch(rf"(?:就)?{_PROJECT_LABEL} *{_PROJECT_NAME}", clean(answer), re.I)
    if not name or _NEGATIVE.search(answer):
        return []
    project = _new_project(f"Create a {language} project named {name['folder']}")
    return [project] if project and project.target == "create_project" else []


def _standalone_tool(description: str) -> bool:
    """Choose a single-page implementation only for an explicit, concrete editor tool request."""
    value = _CONSTRAINT.sub("", _mask(description)).strip(" ,")
    value = re.sub(r"(?:支持|可以?|能够?)?(?:离线|本地)运行(?:的)?", "", value)
    if not value or _OTHER_REQUEST.search(value):
        return False
    if _LOCAL_WIDGET.search(value):
        return True
    if not _TOOL_KIND.search(value):
        return False
    # A generic "make an app" still needs a purpose. Never infer one from a
    # quoted payload, vague adjective or a reference to an earlier conversation.
    purpose = _TOOL_KIND.sub("", value)
    purpose = re.sub(
        r"简单|简易|实用|漂亮|便捷|好用|基本|基础|小型|通用|本地|离线|专用|多功能|刚才|那个|这个|之前|需要|支持|用于|"
        r"可以|能够|帮我|一款|一份|一个|[大小的个新我它]|"
        r"\b(?:a|an|the|simple|small|basic|useful|local|offline|new|this|that|my|for|me|please)\b",
        "", purpose, flags=re.I,
    )
    return len(re.findall(r"[a-z\u3400-\u9fff]", purpose, re.I)) >= 2


def offline_wish(speech: str) -> Action | None:
    """Recognize a self-contained tool outside an editor. Never infer an installation or a run."""
    if not isinstance(speech, str) or not 1 <= len(speech) <= 600 or not speech.isprintable():
        return None
    value = clean(speech)
    masked = _mask(value)
    # Explicit editor, file and project requests remain on their normal paths.
    if editor.mentions_vscode(masked) or re.search(
        r"文件|工程|项目|保存|重命名|覆盖|删除|粘贴|上传|下载|分享|目录|自动化|调用|接入|清理|"
        r"命名为|名字叫|叫做|名为|现在打开|然后打开|工作区|修改|现有|刚才|当前|联网|\.html?|\.\.|[\\/]|"
        r"\b(?:file|folder|project|save|update|upload|delete|send|rename|download|existing|current|named|called|"
        r"deploy|online|extension|replace|package|publish|clipboard)\b", masked, re.I,
    ):
        return None
    value = re.sub(r"^build (?:me )?(?=(?:a|an) )", "make ", value, flags=re.I)
    create = _CREATE.match(value)
    if not create or not _standalone_tool(value[create.end():]):
        return None
    plan = plan_speech(value, in_editor=True)
    if len(plan) != 1 or plan[0].kind != "editor" or plan[0].target != "create_file":
        return None
    if plan[0].params.get("path") != "index.html" or not plan[0].params.get("generate"):
        return None
    return Action("offline_tool", params={"request": value})


def _typed_name(body: str, text: str, verb: str) -> Action | None:
    """'A Python file called Demo' supplies a full type without spelling the suffix."""
    for pattern in _TYPED_NAMES:
        match = pattern.fullmatch(body)
        if not match:
            continue
        name = match["name"]
        goal = match["goal"] or ""
        if re.search(r"点|叫|命名|名为|然后|并|打开|删除|启动|运行|安装|执行|覆盖|替换|发送|粘贴|保存为|"
                     r"\b(?:open|run|install|execute|replace|overwrite|then|delete|send)\b", name + " " + goal, re.I):
            return Action("ask", "path")
        extension = _LANGUAGES[match["language"].lower()]
        if "." in name and name.rsplit(".", 1)[-1].casefold() != extension:
            return Action("ask", "path")
        path = name if "." in name else name + "." + extension
        if not editor.valid_relative_path(path) or _FILE.search(goal):
            return Action("ask", "path")
        if not goal and verb.casefold() in {"新建", "创建", "create", "new", "make"}:
            return _edit("create_file", path=path)
        return _edit("create_file", path=path, generate=text)
    return None


def _new_file(text: str) -> Action | None:
    masked = _mask(text)
    language_first = re.match(rf"^(?:用|使用) *({_LANG}) *(?=编写|写|制作|做|开发|实现|创建|新建|生成)", masked, re.I)
    start = language_first.end() if language_first else 0
    create = _CREATE.match(masked[start:])
    if not create:
        return None
    if re.search(r"文件夹|目录|项目|工程|\b(?:project|folder|directory)\b(?![./\\])", masked, re.I):
        return None
    body = text[start + create.end():].strip(" :")
    if re.search(r"覆盖|替换|overwrite\b", masked, re.I):
        return Action("ask", "path")
    named = _NAMED.search(_mask(body))
    if named and not language_first and (typed := _typed_name(body, text, create[0])):
        return typed
    lead = body[:named.start()].strip(" ,") if named else ""
    candidate = body[named.end():].strip(" :") if named else _strip_file_descriptors(body)
    described = None if named else _DESCRIBED_SOURCE.fullmatch(candidate)
    if described:
        # A complete, explicitly typed filename after a task description is unambiguous.
        # Refuse conflicting extensions and mixed requests rather than dropping part of the command.
        name = described["name"]
        if (not editor.valid_relative_path(name)
                or name.rsplit(".", 1)[1].casefold() != _LANGUAGES[described["language"].lower()]
                or re.search(r"新建|另建|命令|删除|运行|安装|打开|文件|编译|并且|然后|执行|发送", described["goal"])):
            return Action("ask", "path")
        return _edit("create_file", path=name, generate=text)
    spoken = _spoken_filename(candidate)
    if spoken:
        if create[0].casefold() in {"新建", "创建", "create", "new"} and not _strip_file_descriptors(lead):
            return _edit("create_file", path=spoken)
        return _edit("create_file", path=spoken, generate=text)
    if re.search(r"(?:点| +dot +) *[a-zA-Z](?: *[a-zA-Z]){0,9}(?: *的? *文件?)?$", _mask(candidate), re.I):
        return Action("ask", "path")
    description = _FILE_DESCRIPTION.match(candidate)
    if not named and description and _FILE.match(candidate[description.end():]):
        lead, candidate = description[0], candidate[description.end():]
    path = ""
    rest = candidate
    literal = _QUOTED.match(candidate)
    if literal:
        path = literal[0][1:-1]
        rest = candidate[literal.end():].strip()
        if not path:
            return Action("ask", "path")
    else:
        if re.search(r"(?:^|[ :])(?:[a-zA-Z]:|[~/\\])|\.\.|://|\x00", candidate):
            return Action("ask", "path")
        match = (_NAMED_FILE.match(candidate) if named else None) or _FILE.match(candidate)
        if match:
            path = match[0]
            rest = candidate[match.end():].strip()
            if rest.startswith(("/", ".", "\\", ":")) or _FILE.search(_mask(rest)):
                return Action("ask", "path")
        elif named or _FILE.search(_mask(candidate)):
            # A suffix fragment is not a filename. Ask rather than create a truncated name.
            return Action("ask", "path")
    if path and not editor.valid_relative_path(path):
        return Action("ask", "path")
    if not path:
        languages = {_LANGUAGES[match[1].lower()] for match in _LANGUAGE.finditer(masked)}
        if (candidate and not language_first and languages <= {"txt", "json", "xml", "md"}
                and not re.search(r"(?:文本|json|xml|markdown) *文件", masked, re.I)
                and _standalone_tool(body)):
            # Preserve the user's goal. Only the file contents go to the
            # generator. No launch, debugger, package or execution is inferred.
            requirement = (
                "\nImplement as one self-contained offline HTML file with inline CSS and JavaScript. "
                "Include usable controls and visible results. No external dependencies or network requests."
            )
            return _edit("create_file", path=_entrypoint("html"), generate=text + requirement)
        if len(languages) != 1:
            if not candidate and re.search(r"文件|\bfile\b", masked, re.I):
                return _edit("command", name="new_file")
            return None
        ext = next(iter(languages))
        path = _entrypoint(ext)
    simple = create[0].casefold() in {"新建", "创建", "生成", "create", "make", "new"}
    if simple and not _strip_file_descriptors(lead) and not _strip_file_descriptors(rest.strip(" ,")):
        return _edit("create_file", path=path)
    if re.search(r"\band +(?:explain|tell|show|open|delete|send|then)\b|并且?|后运行", _mask(rest), re.I):
        return None
    return _edit("create_file", path=path, generate=text)


_MICROSOFT_EXTENSIONS = {
    "python": "ms-python.python", "派森": "ms-python.python",
    "c/c++": "ms-vscode.cpptools", "c++": "ms-vscode.cpptools",
    "jupyter": "ms-toolsai.jupyter", "简体中文语言包": "ms-ceintl.vscode-language-pack-zh-hans",
    "chinese (simplified) language pack": "ms-ceintl.vscode-language-pack-zh-hans",
}


def _published_extension(query: str) -> str:
    """Only an explicit publisher AND an exact product can stand in for a spoken marketplace ID."""
    name = re.fullmatch(r"(?:微软(?:官方)?(?:的)?|microsoft(?:'s)?\b) *(.+)", query, re.I)
    return _MICROSOFT_EXTENSIONS.get(name[1].casefold(), "") if name else ""


def _extension_step(value: str) -> Action | None:
    masked = _mask(value)
    extension = editor.extension_id_in(value)
    if extension and _CHECK.match(masked):
        return _edit("check_extension", extension_id=extension)
    install = _INSTALL.match(masked)
    search = _FIND.match(masked)
    check = _CHECK.match(masked)
    if not (install or search or check):
        return None
    verb = install or search or check
    query = value[verb.end():].strip(" :")
    if check:
        query = re.sub(r"^一下 *", "", query)
        query = re.sub(r"^(?:是否)?(?:已经?|有)?安装(?:了)? *", "", query)
        query = re.sub(r" *(?:(?:是否)?(?:已经?)?安?装(?:好)?(?:了)?(?:没有)?|装没装)$", "", query)
    query = re.sub(r"^(?:一个|一下|个|the +|an? +) *", "", query, flags=re.I)
    query = re.sub(rf"^{_EXTENSION} *[: ]*", "", query, flags=re.I)
    query = re.sub(r"^(?:名为|叫做?|named +|called +) *", "", query, flags=re.I)
    query = re.sub(rf" *的? *{_EXTENSION}$", "", query, flags=re.I).strip()
    published = _published_extension(query)
    if install and published:
        return _edit("install_extension", extension_id=published)
    if check:
        return _edit("check_extension", extension_id=published) if published else None
    query = _literal(query)
    if not query:
        return None
    if query == "派森":
        query = "Python"
    # Framework names and filenames can also look like marketplace identifiers.
    ambiguous = editor.infer_language(extension) or re.search(r"\.(?:com|org|net|io|exe|app|zip|tar|gz)$", extension)
    if install and extension and editor.exact_extension_id(query) == extension and not ambiguous:
        return _edit("install_extension", extension_id=extension)
    if re.search(_EXTENSION, masked, re.I) or extension or (install and re.fullmatch(r"[\w+#. -]{1,160}", query)):
        return _edit("search_extension", query=query)
    return None


def _editor_step(text: str) -> Action | None:
    value = clean(re.sub(r"^(?:并且?|再|然后|接着|在里面|在这里|在其中|在里[面边])", "", text))
    masked = _mask(value)
    if re.search(r"卸载|移除|删除|\b(?:remove|uninstall|reinstall)\b", masked, re.I):
        return None
    if re.fullmatch(
        r"(?:打开|进入)(?:(?:我的|当前)?(?:项目(?:文件夹)?|工作区|工程)|当前文件夹)|"
        r"open (?:the )?(?:current folder|(?:current )?(?:workspace|project))", value, re.I,
    ):
        return _edit("open_folder", path=".")
    label = _VIEW_PREFIX.sub("", editor.command_phrase(value)).strip()
    command = _VIEW_NAMES.get(value.casefold()) or _VIEW_NAMES.get(label.casefold())
    if not command:
        command = _VIEW_NAMES.get(_COMMAND_TAIL.sub("", label).strip().casefold())
    if command:
        if command in ("run", "debug", "build") and re.match(r"打开|显示|切换到|进入|open |show ", value, re.I):
            return None
        return _edit("command", name=command)
    if _CHECK.match(masked) or _INSTALL.match(masked) or _FIND.match(masked):
        return _extension_step(value)
    folder = re.fullmatch(
        r"(?:(?:打开|进入) *(?:项目|工作区|文件夹|工程) *|open +(?:the +)?(?:folder|project|workspace) +)(.+)", value, re.I,
    )
    if folder:
        path = _literal(folder[1])
        if not editor.valid_relative_path(path, folder=True):
            return Action("ask", "path")
        if _QUOTED.fullmatch(folder[1]) or re.fullmatch(r"[\w+./\\-]+", path):
            return _edit("open_folder", path=path)
        return None
    verb = re.match(_OPEN, value, re.I)
    if not verb:
        return _new_project(value) or _new_file(value)
    opened = re.fullmatch(
        r"(?:文件 +|(?:a +|the +)?file\b(?: +named)? +)?(.+?)"
        r"(?: *的?第 *(\d+) *行(?:[, ]*第 *(\d+) *列)?| +(?:at +)?line +(\d+)(?:[, ]+column +(\d+))?)?",
        value[verb.end():].strip(), re.I,
    )
    if opened:
        filename = _spoken_filename(opened[1].strip()) or _literal(opened[1].strip())
        if filename.casefold().endswith((".app", ".exe")):
            return None
        if _FILE.fullmatch(filename) or _QUOTED.fullmatch(opened[1]):
            if not editor.valid_relative_path(filename):
                return Action("ask", "path")
            line, column = opened[2] or opened[4], opened[3] or opened[5]
            if any(number and not 1 <= int(number) <= 2147483647 for number in (line, column)):
                return None
            if column and line:
                return _edit("open_file", path=filename, line=int(line), column=int(column))
            return _edit("open_file", path=filename, line=int(line)) if line else _edit("open_file", path=filename)
        if re.search(r"[/\\]|\.\.|^~", filename):
            return Action("ask", "path")
        return None
    return None


def _editor_request(value: str) -> Action | None:
    parts = editor.split_vscode_reference(_mask(value))
    if not parts:
        return None
    before = value[:len(parts[0])].strip()
    after = value[len(value) - len(parts[1]):].strip()
    language = re.fullmatch(rf"(?:用|使用) *({_LANG}) *(?:在|通过|用)", before, re.I)
    if language:
        request = re.sub(r"^(?:里面|里|内|中|上) *", "", after)
        return _new_project(f"用 {language[1]} {request}")
    opening = re.fullmatch(
        r"(?:打开|启动|切换到|切到|唤起|进入)(?: *(?:一下|一个))?|(?:open|launch|switch to)(?: +the)?", before, re.I,
    )
    if opening or not before or re.fullmatch(r"在|用|使用|通过|从|让|in|using|with", before, re.I):
        rest = re.sub(r"^(?:编辑器|应用程序|应用|软件|editor\b|app\b) *", "", after, flags=re.I)
        rest = re.sub(r"^(?:(?:里面|里|内|中|上) *的?|来|的|,|并且?|然后|再|and\b|to\b) *", "", rest, flags=re.I)
        if not rest:
            return _edit("open") if opening else None
        return _editor_step(rest)
    if not _CONSTRAINT.sub("", after).strip() and re.search(r"\b(?:in|using|with) +(?:the +)?$|(?:在|使用|用)$", parts[0], re.I):
        request = re.sub(r" +(?:in|using|with)(?: +the)?$|(?:在|使用|用)$", "", before, flags=re.I)
        return _editor_step(request + after)
    if _CHECK.match(before) or _INSTALL.match(before) or _FIND.match(before):
        return _editor_step(before + " " + after.removeprefix("的").strip())
    return None


def _browser(value: str) -> Action | None:
    prefix = re.match(rf"^(?:{_OPEN}|在|用|使用|通过)? *{_BROWSER} *(?:里|中)?[, ]*", value, re.I)
    if not prefix:
        return None
    rest = value[prefix.end():]
    if not rest:
        return Action("browser") if re.match(_OPEN, value, re.I) else None
    rest = re.sub(r"^(?:帮我|然后|并且?|再|and\b) *", "", rest, flags=re.I)
    search = _QUERY.match(rest)
    if search:
        query = _literal(rest[search.end():].strip())
        if query:
            return Action("browser", query)
    return None


def _shortcut(value: str) -> Action | None:
    primary = "control" if sys.platform == "win32" else "cmd"
    shortcuts = {
        "下一个标签页": ("control", "tab"), "上一个标签页": ("control", "shift", "tab"),
        "新建标签页": (primary, "t"), "打开新标签页": (primary, "t"),
        "放大": (primary, "="), "缩小": (primary, "-"), "撤销": (primary, "z"), "全选": (primary, "a"),
        "按回车": ("return",), "按回车键": ("return",), "按下回车": ("return",),
        "按下空格": ("space",), "按下退出键": ("esc",),
    }
    label = re.sub(r"^(?:切换到|切到)(?=[上下]一个标签页$)", "", value)
    if label in shortcuts:
        return Action("instant", params={"intent": instant.Intent("press", keys=shortcuts[label])})
    return None


def _single(text: str, in_editor: bool) -> Action | None:
    value = clean(text)
    typing = re.match(r"^(?:输入|键入|打字|type\b)[ :]*", value, re.I)
    if typing:
        body = value[typing.end():]
        if _QUOTED.fullmatch(body) and len(body) > 2:
            return Action("instant", params={"intent": instant.Intent("type", text=_literal(body))})
        if not value.casefold().startswith("type ") or re.search(r'''[“”「」"']''', body):
            return None
    browser = _browser(value)
    if browser:
        return browser
    shortcut = _shortcut(value)
    if shortcut:
        return shortcut
    intent = instant.match(value, platform="windows" if sys.platform == "win32" else None)
    if intent and intent.kind in {"scroll", "press", "type"}:
        if in_editor and intent.kind == "press":
            command = editor.execution_shortcut(intent.keys)
            if command:
                return _edit("command", name=command)
        return Action("instant", params={"intent": intent})
    pointer = _pointer(value)
    if pointer:
        return pointer
    if editor.mentions_vscode(_mask(value)):
        return _editor_request(value)
    if in_editor:
        step = _editor_step(value)
        if step:
            return step
    elif not value.startswith(("查找", "查一下")):
        search = _QUERY.match(value)
        if search:
            # A bare follow-up is not permission to open a browser or export local search terms.
            query = _literal(value[search.end():].strip())
            if query and not re.search(
                r"在本页|页内|当前|文件夹|本地|项目|整个工程|密码|密钥|通讯录|剪贴板|选中|这段|这个|刚才|"
                r"\b(?:local|clipboard|password|selected|project|this page|current)\b", query, re.I,
            ):
                return Action("active_browser", query)
    opened = re.match(_OPEN, value, re.I)
    if opened:
        name = value[opened.end():].strip().removeprefix("一下").strip()
        name = re.sub(r"(?:应用程序|应用|软件)$", "", name).strip()
        if visual_target(name) or re.fullmatch(
            r"最近(?:打开|编辑)?的?(?:文档|文稿|表格|工作簿|演示文稿)|wps *(?:表格|文字|演示|writer|spreadsheets?|presentation)",
            name, re.I,
        ):
            return None
        if not 1 <= len(name) <= 100 or re.fullmatch(_BROWSER, name, re.I) or re.search(
            r'[\\/:<>"|?*.,，。;！!]|然后|再点|再搜|插件|扩展|并|搜索|查找|点击|文件(?!资源管理器)|页面|链接|'
            r"刚才|上一个|这个|标签页|了吗|教程|浏览器搜|浏览器查|菜单|输入|新建|创建|项目|命令|运行|调试|构建|"
            r"\b(?:then|in|and|search|for|file|tab|folder|it|my|this|that|view|to|with|from|about|on)\b",
            name.removesuffix(".app"), re.I,
        ):
            return None
        return Action("open", app_name(name))
    return None


_NEGATIVE = re.compile(
    r"不|别|无需|禁止|怎么|如何|为什么|停止|取消|[?？]|(?:了吗|么|吗) *$|"
    r"\b(?:not|never|don['’]t|how|why|instead|avoid|except|stop|cancel|unless|without)\b", re.I,
)
# An explicit trailing constraint may qualify code generation. It can never
# authorize a separate action, including execution of the generated program.
_CONSTRAINT = re.compile(
    r"[,;。] *(?:(?:不需要|不要|不用|不必|无需) *(?:运行|执行|构建|编译|调试)(?:它|程序|代码)?|"
    r"(?:不要|不用|不需要|无需|不引入|不使用)(?:任何)?(?:外部|第三方)(?:依赖|库)|"
    r"(?:do not|don't|no need to) (?:run|execute|build|debug)(?: it)?|"
    r"(?:no|without) (?:any )?(?:external|third[- ]party) dependencies)(?=$|[,;。])", re.I,
)
_NEXT_CN = r"打开|启动|切换到|切到|进入|创建|新建|构建|编译|运行|调试|安装|输入|点击|点一下|双击|右击|移动|拖动"
_NEXT_EN = r"open|launch|switch|create|make|write|build|run|debug|install|type|click|move|drag"
_FEATURE = re.compile(
    r"^(?:输入 *(?!.*(?:密码|验证码|密钥|账号|口令|确认|指令|命令|回车|打开|提交|登录|发送|删除|执行|运行|安装|点击))"
    r"[\u3400-\u9fffA-Za-z0-9 ()、]{1,45} *,? *(?:即可|自动|用来|来|并|后)?(?:计算|换算|显示|得出|求出|转换|统计).{1,40}$|"
    r"输入 *(?:[一二两三四五六七八九十\d]{1,3}个?)?(?:金额|数字|数值|数|文本|秒数|时间|日期|长度|温度|单价|数量)"
    r"(?=$|后|时|并|和|计算|显示|返回|输出)|"
    r"点击 *[^,;]{0,16}按钮(?:后|时|来|即可|计算|显示|更新|返回|输出)|"
    r"(?:显示|计算|输出|返回|更新)(?:计算结果|结果|总和|总数|金额|余额|总额|分数|得分|计数|倒计时)|"
    r"(?:click (?:the )?(?:[\w-]+ )?button to |(?:display|show|return) (?:the )?(?:result|total)\b))", re.I,
)
_TERMINALS = {"terminal", "windows terminal", "iterm", "iterm2", "powershell", "cmd", "command prompt", "命令提示符"}
_SEPARATOR = re.compile(
    rf"(?:[,;。] *)?(?:然后|之后再|接下来|接着|下一步|再帮我|最后(?={_NEXT_CN}))|[,;。] *再|"
    rf"(?:[,;。] *|并且? *|再 *|后 *)(?=(?:{_NEXT_CN}))|"
    rf"(?:[,;] *| )(?:and then|then) +|(?:[,;] *| and +)(?=(?:{_NEXT_EN})\b)", re.I,
)


def plan_speech(speech: str, in_editor: bool = False) -> list[Action]:
    """Resolve every clause before acting, or leave the whole utterance to visual planning."""
    if not isinstance(speech, str) or not 1 <= len(speech) <= 600 or not speech.isprintable():
        return []
    value = re.sub(rf"^再(?={_NEXT_CN})[, ]*", "", continuation(clean(speech)), count=1)
    masked = _mask(value)
    if not value or re.search(r'[“”「」"]', masked):
        return []
    constrained = _CONSTRAINT.sub("", masked)
    # In a scoring or calculation request “分别” means “separately”, not “don't”.
    phrasing = re.sub(r"分别(?=加分|减分|汇总|记录|计分|计算|显示|统计|计数)", "各自", constrained)
    if _NEGATIVE.search(phrasing):
        return []
    start = 0
    clauses = []
    for boundary in _SEPARATOR.finditer(masked):
        if masked[:boundary.start()].lower().endswith("run") and masked[boundary.start():].lower().startswith(" and debug"):
            continue
        clauses.append(value[start:boundary.start()])
        start = boundary.end()
    clauses.append(value[start:])
    if len(clauses) > 6:
        return []
    result = []
    terminal = False
    creation = ""
    for clause in clauses:
        # Input and button descriptions can belong to the tool being
        # requested. Reparse the complete specification as source only.
        if creation and _FEATURE.match(_mask(clean(clause))):
            creation += ", " + clause.strip()
            merged = _single(creation, in_editor)
            if (not merged or merged.kind != "editor" or merged.target != result[-1].target
                    or merged.params.get("path") != result[-1].params["path"] or not merged.params.get("generate")):
                return []
            result[-1] = merged
            continue
        creation = ""
        if result and result[-1].kind == "browser" and not result[-1].target:
            follow_up = clean(clause)
            search = _QUERY.match(follow_up)
            if search:
                query = _literal(follow_up[search.end():].strip())
                if not query:
                    return []
                result[-1] = Action("browser", query)
                continue
        item = _single(clause, in_editor)
        if item is None:
            return []
        if item.kind == "ask":
            return [item]
        if item.kind != "editor" and any(previous.params.get("generate") for previous in result):
            return []
        if terminal and item.kind == "instant" and item.params["intent"].kind in ("type", "press"):
            return []
        if item.kind == "editor":
            in_editor = True
            terminal = item.params.get("name") == "terminal"
            if item.target in {"create_file", "create_project"}:
                # Even a bare filename can be followed by a description of its UI behavior.
                creation = clause
        elif item.kind in ("browser", "open"):
            in_editor = False
            terminal = item.kind == "open" and item.target.casefold().removesuffix(".app") in _TERMINALS
        result.append(item)
    if constrained != masked:
        if not result or result[-1].kind != "editor" or result[-1].target not in ("create_file", "create_project"):
            return []
        if any(item.kind != "editor" or item.target != "open" for item in result[:-1]):
            return []
    return result


def extension_requested(speech: str, extension_id: str) -> bool:
    """Recheck the exact installation clause, without treating filenames elsewhere as extension IDs."""
    if not isinstance(extension_id, str) or not extension_id or editor.exact_extension_id(extension_id) != extension_id.lower():
        return False
    return any(
        item.kind == "editor" and item.target == "install_extension"
        and item.params.get("extension_id") == extension_id.lower()
        for item in plan_speech(speech, in_editor=True)
    )
