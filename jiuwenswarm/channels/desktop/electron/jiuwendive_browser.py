# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Plan explicit browser operations and verify their native targets. No events are sent here."""

from __future__ import annotations

import ipaddress
import os
import re
import sys
import unicodedata
from dataclasses import dataclass
from pathlib import PureWindowsPath
from typing import Any, Callable
from urllib.parse import quote, unquote, urlsplit

if __package__:
    from . import jiuwendive_controls as controls
else:
    import jiuwendive_controls as controls


@dataclass(frozen=True)
class BrowserAction:
    """One operation. Empty browser means the already focused browser only."""

    op: str
    browser: str = ""
    text: str = ""
    new_tab: bool = False


@dataclass(frozen=True)
class ResultRequest:
    """A position (1–99 or -1 for last) or a title on a verified search results page."""

    index: int = 0
    title: str = ""
    explicit: bool = False


@dataclass(frozen=True)
class _Browser:
    """Identity returned by Launch Services or a specific installed Windows executable."""

    name: str
    aliases: tuple[str, ...]
    bundle: str
    executable: str
    family: str = "chromium"
    windows_name: str = ""

    @property
    def label(self) -> str:
        return self.windows_name if self.windows_name and sys.platform == "win32" else self.name


_BROWSERS = (
    _Browser("Google Chrome", ("Chrome", "谷歌浏览器", "谷歌 Chrome"), "com.google.Chrome",
             r"Google\Chrome\Application\chrome.exe"),
    _Browser("Microsoft Edge", ("Edge", "微软 Edge", "微软浏览器", "微软边缘浏览器"), "com.microsoft.edgemac",
             r"Microsoft\Edge\Application\msedge.exe", "edge"),
    _Browser("Firefox", ("Mozilla Firefox", "火狐", "火狐浏览器"), "org.mozilla.firefox",
             r"Mozilla Firefox\firefox.exe", "firefox"),
    _Browser("Safari", ("苹果浏览器", "苹果 Safari"), "com.apple.Safari", "", "safari"),
    _Browser("Brave Browser", ("Brave",), "com.brave.Browser", r"BraveSoftware\Brave-Browser\Application\brave.exe",
             windows_name="Brave"),
    _Browser("Chromium", (), "org.chromium.Chromium", r"Chromium\Application\chrome.exe"),
    _Browser("Vivaldi", (), "com.vivaldi.Vivaldi", r"Vivaldi\Application\vivaldi.exe"),
    _Browser("Google Chrome Canary", ("Chrome Canary",), "com.google.Chrome.canary",
             r"Google\Chrome SxS\Application\chrome.exe"),
    _Browser("Google Chrome Beta", ("Chrome Beta",), "com.google.Chrome.beta",
             r"Google\Chrome Beta\Application\chrome.exe"),
    _Browser("Microsoft Edge Dev", ("Edge Dev",), "com.microsoft.edgemac.Dev",
             r"Microsoft\Edge Dev\Application\msedge.exe", "edge"),
)


def _fold(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


_ALIASES = {
    _fold(alias): browser
    for browser in _BROWSERS for alias in (browser.name, *browser.aliases)
}
_APPS = "|".join(re.escape(name).replace(r"\ ", r" *") for name in sorted(_ALIASES, key=len, reverse=True))
_DEFAULT = r"(?:系统)?(?:默认的?)?浏览器|(?:(?:the|my) +)?(?:(?:system +)?default +)?browser"
_NAME = rf"(?P<app>{_APPS}|{_DEFAULT})(?: *浏览器| +browser)?(?![a-z0-9_.-])"
_PREFIX = re.compile(
    rf"^(?P<verb>切换到|切到|启动|唤起|进入|打开|在|使用|用|通过|把|将|(?:open|launch|start|switch to|use|in|using|with) +)?"
    rf" *(?:一下 *)?{_NAME}", re.I,
)
_SUFFIX = re.compile(rf" +(?:in|with|using|on) +{_NAME}$", re.I)


def spoken_browser_names() -> dict[str, str]:
    """Official product names only, for utterances explicitly ending in ‘browser’."""
    return {
        _fold(name).replace(" ", ""): name
        for item in _BROWSERS
        if sys.platform == "darwin" or item.executable
        for name in (item.name, *item.aliases)
        if re.fullmatch(r"[a-zA-Z ]{4,32}", name)
    }


def _lookup(name: str) -> _Browser | None:
    label = _fold(name)
    if label in _ALIASES:
        return _ALIASES[label]
    return next((item for key, item in _ALIASES.items() if key.replace(" ", "") == label), None)


def _running_browser(pid: int) -> _Browser | None:
    if sys.platform == "darwin":
        from AppKit import NSRunningApplication, NSWorkspace

        app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        if not app or not app.bundleURL():
            return None
        identifier = app.bundleIdentifier()
        match = next((item for item in _BROWSERS if item.bundle == identifier), None)
        if match:
            installed = NSWorkspace.sharedWorkspace().URLForApplicationWithBundleIdentifier_(identifier)
            if installed and installed.path() == app.bundleURL().path():
                return match
    elif sys.platform == "win32":
        path = controls._process_image(pid)
        if path and path.is_absolute():
            for key in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432", "LOCALAPPDATA"):
                root = PureWindowsPath(os.environ.get(key, ""))
                if root.is_absolute():
                    for item in _BROWSERS:
                        if item.executable and path == root / item.executable:
                            return item
    return None


def foreground_browser(focus: Any) -> str:
    """Identify the observed process from its registered app or exact executable, never its title."""
    try:
        if focus.window and focus.pid and not focus.secure:
            installed = _running_browser(focus.pid)
            if installed:
                return installed.label
            default = controls.default_browser()
            if default and controls.browser_focused(focus, default):
                return default
    except Exception:
        pass
    return ""


def browser_focused(focus: Any, name: str) -> bool:
    """Revalidate a captured foreground focus against a selected browser or the HTTPS handler."""
    if not name:
        return False
    if name == "default":
        name = controls.default_browser()
    if not name:
        return False
    selected = _lookup(name)
    try:
        if not focus.window or not focus.pid or focus.secure:
            return False
        if selected and _running_browser(focus.pid) == selected:
            return True
        return controls.browser_focused(focus, name)
    except Exception:
        return False


def address_field(focus: Any, windows: Callable[[], Any]) -> bool:
    """Require a native location field outside every webpage before typing."""
    return controls.search_field(focus, windows)


def address_matches(focus: Any, windows: Callable[[], Any], text: str) -> bool:
    """Verify the address field and its exact value before the caller submits it."""
    return controls.query_matches(focus, windows, text)


def _find_label(labels: tuple[Any, ...], identifier: str) -> bool:
    if _fold(identifier or "") in {
        "findbar-textbox", "findstring", "findtext", "find-in-page", "findfield", "findbannersearchfield",
    }:
        return True
    return any(
        isinstance(raw, str) and _fold(raw).strip(" :….") in {
            "find", "find in page", "find in this page", "find on page", "find on this page", "search in page",
            "查找", "查找内容", "在页面上查找", "在网页中查找", "在页面中查找", "在本页中查找", "页内查找", "在本页查找",
        } for raw in labels
    )


def find_field(focus: Any, windows: Callable[[], Any]) -> bool:
    """Check the browser's native find bar without accessing the query."""
    return controls.search_field(focus, windows, match=_find_label)


def find_matches(focus: Any, windows: Callable[[], Any], text: str) -> bool:
    """Compare only a verified find bar's value to the literal just entered."""
    return controls.query_matches(focus, windows, text, match=_find_label)


def shortcut_for(action: BrowserAction, browser: str) -> tuple[str, ...]:
    """Resolve one native shortcut for a verified app. Unsupported operations need visual planning."""
    item = _lookup(browser)
    mac = sys.platform == "darwin"
    if not item or (not mac and (sys.platform != "win32" or not item.executable)):
        return ()
    if action.browser and action.browser != "default" and _lookup(action.browser) != item:
        return ()
    main = "cmd" if mac else "control"
    if action.op == "tab":
        # The ninth shortcut selects the last tab regardless of the actual count.
        if action.text == "last":
            return main, "9"
        if re.fullmatch("[1-8]", action.text):
            return main, action.text
        return ()

    safari = item.family == "safari"
    firefox = item.family == "firefox"
    edge = item.family == "edge"
    keys = {
        "new_tab": (main, "t"), "close_tab": (main, "w"), "reopen_tab": (main, "shift", "t"),
        "new_window": (main, "n"), "private_window": (main, "shift", "p" if firefox else "n"),
        "next_tab": ("control", "tab"), "previous_tab": ("control", "shift", "tab"),
        "address_bar": (main, "l"),
        "back": ("cmd", "[") if mac else ("option", "left"),
        "forward": ("cmd", "]") if mac else ("option", "right"),
        "refresh": (main, "r"), "hard_refresh": (main, "option" if safari else "shift", "r"),
        "home": ("cmd", "shift", "h") if mac and not firefox else ("option", "home"),
        "zoom_in": (main, "="), "zoom_out": (main, "-"), "zoom_reset": (main, "0"),
        "find": (main, "f"), "find_next": (main, "g"), "find_previous": (main, "shift", "g"),
        "bookmark": (main, "d"), "bookmark_all": (main, "shift", "d"),
        "bookmarks": (main, "shift", "o"), "bookmark_bar": (main, "shift", "b"),
        "history": ("cmd", "y") if mac else ("control", "h"),
        "downloads": ("cmd", "shift", "j") if mac else ("control", "j"),
        "devtools": ("cmd", "option", "i") if mac else ("control", "shift", "i"),
        "view_source": ("cmd", "option", "u") if mac else ("control", "u"),
        "fullscreen": ("control", "cmd", "f") if mac else ("f11",),
        "print": (main, "p"), "save_page": (main, "s"),
    }
    if mac:
        keys["settings"] = ("cmd", "comma")
        if not firefox:
            keys["bookmarks"] = ("cmd", "option", "b")
        if safari or edge:
            keys["downloads"] = ("cmd", "option", "l")
    if safari:
        # Safari's Cmd-Shift-D adds one page to Reading List.
        del keys["bookmark_all"]
        keys.update(
            bookmarks=("control", "cmd", "1"), reading_list=("control", "cmd", "2"),
            add_reading_list=("cmd", "shift", "d"), reader=("cmd", "shift", "r"),
        )
    if firefox:
        keys["reader"] = ("f9",)
        if mac:
            keys.update(
                downloads=("cmd", "j"), history=("cmd", "shift", "h"), view_source=("cmd", "u"),
                next_tab=("cmd", "option", "right"), previous_tab=("cmd", "option", "left"),
            )
        else:
            keys.update(next_tab=("control", "pagedown"), previous_tab=("control", "pageup"))
    if edge:
        keys["reader"] = ("f9",)
        if mac:
            keys["devtools"] = ("f12",)
        else:
            keys["duplicate_tab"] = ("control", "shift", "k")
    return keys.get(action.op, ())


# Exact utterances only. A label inside a longer instruction may belong to a webpage.
_OPERATIONS = {
    "new_tab": r"(?:新建|新开|打开|添加|开)(?:一?个)?(?:新的?)?标签页?|新标签页?|(?:open |create )?(?:a )?new tab",
    "next_tab": r"(?:切换?[到回]|转到|跳到|去|打开)?(?:下一?个|下一|右[边侧](?:的|那个|的那个)?)标签页?|"
                r"(?:switch to |go to )?(?:the )?next tab",
    "previous_tab": r"(?:切换?[到回]|转到|跳到|去|打开)?(?:上一?个|上一|左[边侧](?:的|那个|的那个)?)标签页?|"
                    r"(?:switch to |go to )?(?:the )?previous tab",
    "close_tab": r"(?:关闭|关掉|关)(?:当前|这个|本|该)?标签页?|(?:把|将)?(?:当前|这个|本|该)标签页?(?:关闭|关掉)|"
                 r"close (?:the )?(?:(?:current|this) )?tab",
    "reopen_tab": r"(?:恢复|重开|重新打开|还原)(?:(?:刚刚?|刚才|最近|上一个|最后一个)(?:关闭|关掉)?的?(?:那个)?|"
                  r"(?:关闭|关掉)?的?)标签页?|"
                  r"(?:把|将)?(?:刚刚?|刚才|最近)(?:关闭|关掉|关)的(?:那个)?标签页?(?:恢复|还原|重新打开)(?:一下)?|"
                  r"(?:reopen|restore) (?:the )?(?:(?:last|recently) )?(?:closed )?tab|undo close tab",
    "duplicate_tab": r"(?:复制|克隆)(?:当前|这个)?标签页?|duplicate (?:this |current )?tab",
    "new_window": r"(?:打开|开|新建|创建)(?:一?个)?新?窗口|新窗口|(?:open |create )?(?:a )?new window",
    "private_window": r"(?:打开|开|新建|创建|进入)?(?:一?个)?新?(?:隐身|无痕|隐私|私密|无痕浏览|inprivate)(?:模式|窗口|浏览)?|"
                      r"(?:open |create )?(?:a |an )?(?:new )?(?:incognito|private|inprivate)(?: window| mode)?",
    "address_bar": r"(?:定位到|跳到|选中|聚焦|切换到|打开|点击)?(?:网址栏|地址栏)|"
                   r"(?:(?:go to|focus|select|open) )?(?:the )?(?:address|location|url) bar",
    "back": r"(?:返回|后退)(?:一页|一步)?|(?:返回到?|退回到?|回到|后退到?)?上(?:一?页|一个(?:页面|网页))|"
            r"(?:go |navigate )?back(?: one page)?",
    "forward": r"前进(?:到?下一?页|一步|一页)?|(?:go |navigate )?forward(?: one page)?",
    "refresh": r"(?:刷新|重新加载|重载)(?:一下)?(?:当前|这个|本)?(?:网页|页面|页|标签页)?|"
               r"(?:把|将)?(?:当前|这个|本)?(?:网页|页面|标签页)刷新(?:一下)?|(?:refresh|reload)(?: (?:this |the )?page)?",
    "hard_refresh": r"(?:强制刷新|强制重新加载|忽略缓存刷新)(?:网页|页面)?|hard (?:reload|refresh)|reload without cache",
    "home": r"(?:打开|返回|回到|转到)(?:浏览器)?主页|(?:go to |open )(?:the |my )?home ?page",
    "zoom_in": r"(?:放大|调大)(?:当前)?(?:网页|页面)?|(?:把|将)?(?:当前的?|这个)?(?:网页|页面)放大(?:一点|一下|一些)?|zoom in",
    "zoom_out": r"(?:缩小|调小)(?:当前)?(?:网页|页面)?|(?:把|将)?(?:当前的?|这个)?(?:网页|页面)缩小(?:一点|一下|一些)?|zoom out",
    "zoom_reset": r"(?:重置|恢复|还原)(?:网页|页面)?(?:缩放|默认缩放|原始大小|比例|到100%)|缩放到100%|reset zoom|actual size",
    "bookmark": r"收藏(?:一下)?(?:它|(?:当前|此|这[个张]?|本|该)?(?:页面|网页|网站|网址|页|标签页))?|"
                r"(?:把|将)?(?:它|(?:当前|此|这[个张]?|本|该)?(?:页面|网页|网站|网址|页|标签页))?收藏(?:起来|一下)|"
                r"添加(?:当前|此|这个|本)?(?:页面|网页|网址|页|标签页)到(?:收藏夹|书签)|"
                r"(?:把|将)?(?:它|(?:当前|此|这[个张]?|本|该)?(?:页面|网页|网站|网址|页|标签页))?"
                r"(?:添加|加入|保存|收藏|加)(?:到|进)?(?:我的)?(?:收藏夹|书签|收藏)(?:里面|里|中)?|"
                r"(?:bookmark|favorite)(?: it|(?: (?:this|the|current))?(?: page| tab| site)?)|"
                r"add (?:this |the |current )?(?:page |tab |site )?to (?:my )?(?:favorites|bookmarks)|add bookmark",
    "bookmark_all": r"收藏(?:所有|全部)(?:打开的)?标签页?|(?:把|将)?(?:全部|所有)(?:打开的)?标签页?"
                    r"(?:添加|加入|保存)到?(?:收藏夹|书签)|bookmark all (?:open )?tabs|add all tabs to favorites",
    "bookmarks": r"(?:(?:打开|查看|看)(?:一下)?|看看|显示|进入|管理|整理)?(?:我的)?(?:收藏夹|书签|收藏)(?:管理器|管理|列表)?|"
                 r"(?:(?:open|show|view|manage) )?(?:my |the )?(?:bookmarks?|favorites?)(?: manager| library)?",
    "bookmark_bar": r"(?:显示|隐藏|切换|打开|关闭|切换显示)?(?:收藏夹|收藏|书签)栏|"
                    r"(?:(?:toggle|show|hide) )?(?:the )?(?:bookmarks?|favorites?) bar",
    "history": r"(?:(?:打开|查看|看)(?:一下)?|看看|显示|进入)?(?:我的)?(?:浏览器)?(?:浏览历史(?:记录)?|浏览记录|历史记录)|"
               r"(?:打开|查看)历史|"
               r"(?:(?:open|show|view) )?(?:my |the )?(?:browsing |browser )?history",
    "downloads": r"(?:打开|显示|查看|进入)?(?:我的)?下载(?:管理器|管理|列表|记录|内容|页面|页)|(?:打开|查看)下载|"
                 r"(?:(?:open|show|view) )?(?:my |the )?downloads",
    "find": r"(?:打开|启动)?(?:页内查找|在本页查找|查找栏|查找框)|find(?: (?:in|on) (?:this )?page)?",
    "find_next": r"查找下一个|下一个匹配(?:项|结果)?|find next(?: match)?|next match",
    "find_previous": r"查找上一个|上一个匹配(?:项|结果)?|find previous(?: match)?|previous match",
    "devtools": r"(?:打开|启动|显示|切换)?(?:开发者工具|开发人员工具|开发工具|devtools|开发者控制台)|"
                r"(?:(?:open|show|toggle) )?(?:the )?(?:dev ?tools|developer tools)",
    "view_source": r"(?:查看|打开|显示)(?:本页|当前页|页面|网页)?源(?:代)?码|view (?:page )?source",
    "fullscreen": r"(?:切换|进入|退出|打开)?全屏(?:模式)?|(?:(?:toggle|enter|exit) )?full ?screen",
    "print": r"打印(?:当前|这个|本|此)?(?:网页|页面|页)|print (?:this |the |current )?page",
    "save_page": r"(?:保存|另存为?)(?:当前|这个|本|此)?(?:网页|页面|页)|save (?:this |the |current )?page(?: as)?",
    "settings": r"(?:打开|显示|进入)?(?:浏览器)?(?:设置|偏好设置)|(?:(?:open|show) )?(?:browser )?(?:settings|preferences)",
    "reader": r"(?:切换|进入|退出|打开)?(?:沉浸式)?阅读(?:器|模式)|(?:toggle |open )?(?:reader view|reader mode|immersive reader)",
    "reading_list": r"(?:打开|显示|查看)?阅读列表|(?:open |show )?reading list",
    "add_reading_list": r"(?:把|将)?(?:当前|此|这[个张]?|本)?(?:页面|网页|页)?(?:添加|加入|保存)到?阅读列表|"
                        r"add (?:this page )?to reading list",
}
_COMMANDS = tuple((op, re.compile(pattern, re.I)) for op, pattern in _OPERATIONS.items())
_TAB = re.compile(
    r"(?:切换?到|跳到|转到|打开|选择|去)?(?:第?([1-8一二三四五六七八])|最[后末]一)个?标签页?|"
    r"(?:switch to |go to |select )?(?:the )?(?:tab ([1-8])|(1st|2nd|3rd|[4-8]th|last) tab)", re.I,
)
_PAGE_FIND = re.compile(
    r"^(?:在?(?:当前页(?:面)?|当前网页|本页|这个页面|这个网页|此页|网页|页面|页)(?:里面|里|内|中|上)?(?:查找|搜索|搜)(?:一下)?|"
    r"查找|find(?: (?:in|on) (?:the |this )?page)?\b)[：: ]*", re.I,
)
_SEARCH_CN = r"(?!搜索 *(?:输入框|框|栏|记录|历史|结果))(?:搜索|搜一搜|搜一下|搜|查一下)"
_SEARCH = re.compile(
    r"^(?!search +(?:box|bar|field|history|results?)\b)"
    rf"(?:{_SEARCH_CN}|search(?: for)?\b|look up\b)[：: ]*", re.I,
)
_BAIDU_SEARCH = re.compile(
    rf"^(?:(?:在|用|使用|通过)? *百度(?:上|里面|里|中)? *(?:搜索一下|{_SEARCH_CN})|"
    r"search +baidu +for\b|use +baidu +to +search(?: +for)?\b)[：: ]*", re.I,
)
_OPEN = re.compile(
    r"^(?:(?:打开|访问|进入|前往|转到|跳转到|导航到|去)(?:一下)? *(?:这个)?(?:网址|网站|网页|链接)?|"
    r"(?:open|visit|go to|navigate to|browse to)(?: (?:the |this )?(?:url|website|site|link))?\b|网址|网页|链接)[：: ]*",
    re.I,
)
_TAB_PREFIX = re.compile(r"^在?(?P<tab>新(?:的)?|当前|这个|本)标签页?(?:里|内|中)? *")
_TAB_SUFFIX = re.compile(r" +in (?:a |the )?(?P<tab>new|current|this) tab$", re.I)

# An ordinal describes a position in the visible page, not a text label, URL
# or application name. Only the browser's explicit numbered tab shortcut can
# be resolved without inspecting the screen.
_POLITE = re.compile(r"^(?:(?:请你?|麻烦|帮我|给我|可以帮我|能不能帮我|please\b) *)+", re.I)
_IN_BROWSER = re.compile(r"^在(?:里面|里边|这里|这儿|(?:这个|当前的?)浏览器(?:里(?:面)?|内|中|上)?) *")
_REFERENCED_PAGE = re.compile(
    r"(?:它|这里|官网|首页|(?:我)?(?:刚刚?|刚才|之前|上次|最近)?(?:收藏|访问|浏览|打开|保存|看过)(?:过)?的"
    r"(?:那[个张]?|这个|第一个)?(?:网页|网站|网址|链接|页面|标签页|书签|收藏)|"
    r"(?:刚才|之前|上次)(?:的)?(?:那个)?(?:网页|页面|网址|网站|标签页|链接))"
)
_ORDINAL_CN = re.compile(
    r"(?:倒数第?|第|最[后末])[零〇一二两三四五六七八九十百千万\d]{1,10}"
    r"(?:个|条|项|位|张|行|篇|名|页|款|搜索结果|结果|链接|网页|书签|标签|图片|视频|文章|$)|"
    r"首(?:个|条|项|位|张|篇)|(?:书签|收藏夹|历史记录)(?:里|中|内|上|的)|"
    r"(?:搜索结果|结果|链接|书签|收藏夹|历史记录|列表)(?:中的?|里的?|上)?(?:编号)?#?\d+$"
)
_ORDINAL_EN = re.compile(
    r"\b(?:first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|last|\d+(?:st|nd|rd|th))"
    r"(?: (?:search )?(?:result|item|link|entry|match|bookmark|favorite|page|video|image|one)\b|$)|"
    r"\b(?:result|item|link|entry|match|bookmark|favorite) (?:number )?#?\d+\b", re.I,
)


def visual_target(label: str) -> bool:
    """Keep relative references out of name lookup, direct clicks and address handling."""
    value = unicodedata.normalize("NFKC", label).strip(" ,。.!！")
    compact = value.replace(" ", "")
    return bool(_ORDINAL_CN.search(compact) or _ORDINAL_EN.search(value) or _REFERENCED_PAGE.fullmatch(compact))


def continuation(text: str) -> str:
    """Strip turn-initial transitions only, leaving quoted payloads and subsequent clauses intact."""
    value = re.sub(
        r"^(?:然后|接下来|接着|下一步|随后|then\b|next(?=,))[，, ]*", "", text.strip(), count=1, flags=re.I,
    )
    return re.sub(
        r"^再 *(?=帮我|打开|开(?:一?个)?(?:新的?)?标签|启动|切换|切到|切回|进入|收藏|把|将|点|选|访问|前往|转到|去|刷新|搜索|查找)",
        "", value, count=1,
    )


# Never infer a domain from a free-form company, product or bookmark name.
_SITES = {
    "百度": "www.baidu.com", "baidu": "www.baidu.com", "谷歌": "www.google.com", "google": "www.google.com",
    "必应": "www.bing.com", "bing": "www.bing.com", "github": "github.com", "gitee": "gitee.com",
    "哔哩哔哩": "www.bilibili.com", "b站": "www.bilibili.com", "bilibili": "www.bilibili.com",
    "youtube": "www.youtube.com", "维基百科": "zh.wikipedia.org", "wikipedia": "www.wikipedia.org",
    "知乎": "www.zhihu.com", "淘宝": "www.taobao.com", "京东": "www.jd.com", "openai": "openai.com",
    "chatgpt": "chatgpt.com",
}
_BLOCKED = BrowserAction("blocked")
_NEGATIVE = re.compile(
    r"^(?:不要|不想|别|禁止|取消|停止|暂不|不用|请勿|不要再|先别|别再|do not |don't |never |stop |cancel )", re.I,
)
_MIXED = re.compile(
    r"然后|接着|随后|之后|顺便|并且|[再并和](?:帮我|给我)?(?:打开|搜索|点击|保存|关闭|切换|输入|运行|下载|登录|收藏|删除|清除|访问|刷新)|"
    r"[，,。；;、!！?？] *(?:再|打开|访问|点|输入|搜索|保存|关闭|收藏|允许|下载|执行|前进|后退|刷新|提交|确认)|"
    r"\b(?:and then|then|after that)\b|(?:\band\b|[,;]) +(?:open|visit|click|type|press|download|save|submit|"
    r"accept|close|bookmark|navigate|search|go to|confirm|allow|delete|run)\b", re.I,
)
_PROHIBITED = re.compile(
    r"(?:javascript|vbscript|file|data|blob|chrome(?:-extension)?|edge|about|view-source|shell|powershell|"
    r"cmd|ms-[a-z-]+|intent|ftp|mailto|ssh|telnet|smb|vscode) *[:：]|"
    r"(?:保存|自动填充|查看|导出|显示|记住)(?:我的|这个|此|网站|登录)?(?:密码|密钥)|"
    r"(?:清除|删除|清空|清理|抹掉).{0,12}(?:历史|浏览数据|缓存|cookie|书签|收藏|密码|记录)|"
    r"(?:自动|始终|全部)(?:允许|同意|确认|授权|接受)|(?:关闭|关掉)(?:所有|全部|其他)标签|"
    r"\b(?:clear|erase|wipe|delete|remove) .{0,24}(?:history|browsing data|cookies|cache|bookmarks|favorites|passwords?)\b|"
    r"\b(?:save|remember|reveal|show|export) .{0,24}passwords?\b|\bclose (?:all|other) tabs\b|"
    r"\b(?:automatically|always) (?:allow|accept|confirm|approve)\b", re.I,
)
_LOCAL_QUERY = re.compile(
    r"在本页|页内|当前|文件夹|本地|项目|整个工程|密码|口令|密钥|通讯录|剪贴板|选中|这段|这个|刚才|验证码|私钥|"
    r"^(?:上面|下面|刚刚|之前|屏幕上|这里|里面|该页|网页上)的?(?:那段|这个|这些|那条)?(?:内容|文字|文本|消息|资料|链接)$|"
    r"收藏夹|书签|历史记录|浏览记录|用户名[:：]|"
    r"\b(?:local|clipboard|passwords?|selected|project|this page|current|passphrase|api key|private key|access token)\b",
    re.I,
)
_SCOPE = re.compile(
    rf"{_APPS}|浏览器|网页|网址|标签页|收藏夹|书签|历史记录|本页|页内|https?[:：]|"
    r"\b(?:browser|tab[s]?|bookmarks?|favorites?|history|https?)\b", re.I,
)
_PROTOCOL = re.compile(r"^[a-z][a-z0-9+.-]*:", re.I)
_TLD = re.compile(r"(?:com|net|org|cn|gov|edu|io|ai|co|dev|me|cc|tv|xyz|info|de|jp|uk|us|fr|ca|au|hk|tw|中国)", re.I)
_CREDENTIAL = re.compile(
    r"(?:^|[?&#;])(?:pass(?:word|wd)?|pwd|secret|token|access[_-]?token|api[_-]?key|密码)=", re.I,
)


def _unsafe(value: str) -> bool:
    return any(unicodedata.category(char) in {"Cc", "Cf", "Cs"} for char in value)


_RESULT_SCOPE = re.compile(
    r"^(?:在|从)?(?:浏览器|百度|谷歌|必应)?(?:刚才|刚刚|刚)?"
    r"(?:搜索结果(?! *(?:#|编号|\d))|搜(?:索)?(?:到|出来)?的(?:结果)?|结果(?=里|中|内|第))"
    r"(?:里面|里|中|内)?的?,? *|"
    r"^(?:in|from) (?:the )?(?:search )?results,? +", re.I,
)
_RESULT_VERB = r"(?:打开|点开|点击|点|进入|访问|选择|选中|查看)(?:一下)?"
_RESULT_WORDS = (
    "first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth thirteenth "
    "fourteenth fifteenth sixteenth seventeenth eighteenth nineteenth"
).split()
_RESULT_TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()
_PAGE_WORDS = (
    "one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
    "seventeen eighteen nineteen"
).split()
_RESULT_EXCLUDED_CN = (
    "不 别 勿 吗 呢 么 或 再 并 和 禁止 取消 停止 如果 哪个 还是 以及 后退 前进 刷新 继续 批准 接受 "
    "打开 点击 点开 搜索 查找 删除 清空 下载 安装 运行 执行 输入 保存 发送 提交 确认 允许 同意 分享 复制 "
    "授权 支付 付款 购买 转账 登录 注册 退出 关闭 设置 按钮 控件 菜单 地址栏 窗口 收藏 历史 标签 链接"
).split()
_RESULT_EXCLUDED_EN = re.compile(
    r"\b(?:no|not|never|if|when|and|or|how|what|which|open|click|search|results?|links?|pages?|delete|downloads?|"
    r"install|run|save|share|submit|allow|accept|confirm|approve|continue|pay|buy|login|sign in|close|settings|buttons?|menu|"
    r"tabs?|windows?|bookmarks?|favorites?|history|localhost)\b", re.I,
)
_RESULT_GENERIC = {
    "一个", "一条", "那个", "这个", "网址", "浏览器", "广告", "确定", "下一页", "上一页", "更多", "右上角", "左上角",
    "末页", "尾页",
    "ok", "yes", "more", "next", "previous", "this", "that", "it", "one", "browser",
}


def _result_index(value: str) -> int:
    """Read a complete rank, including short ASR finals such as 第一 and 第二."""
    value = value.casefold().removeprefix("其中的")
    if re.fullmatch(r"(?:最后一?|最末一?|倒数第一)[个条项]?|last(?: one)?", value):
        return -1
    if value in {"首条", "首个", "首项"}:
        return 1
    digit = r"[一二三四五六七八九]"
    rank = re.fullmatch(rf"第([1-9][0-9]?|{digit}?十{digit}?|{digit})[个条项名]?", value)
    if rank:
        number = rank[1].translate(str.maketrans("一二三四五六七八九", "123456789"))
        tens, separator, units = number.partition("十")
        return int(tens or 1) * 10 + int(units or 0) if separator else int(number)
    word = value.removesuffix(" one").replace("-", " ")
    if word in _RESULT_WORDS:
        return _RESULT_WORDS.index(word) + 1
    tens, _, units = word.partition(" ")
    if tens in _RESULT_TENS and units in _RESULT_WORDS[:9]:
        return (_RESULT_TENS.index(tens) + 2) * 10 + _RESULT_WORDS.index(units) + 1
    if word.endswith("ieth") and word[:-4] + "y" in _RESULT_TENS:
        return (_RESULT_TENS.index(word[:-4] + "y") + 2) * 10
    number = re.fullmatch(
        r"(?:(?:search )?results?|links?|items?|(?:搜索)?结果|链接) *(?:number |编号)?#? *([1-9][0-9]?)", value,
    )
    if number:
        return int(number[1])
    ordinal = re.fullmatch(r"([1-9][0-9]?)(st|nd|rd|th)", word)
    if ordinal:
        n = int(ordinal[1])
        suffix = "th" if 11 <= n <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
        if ordinal[2] == suffix:
            return n
    return 0


def _spoken_request(text: str) -> str:
    """Remove turn markers without consuming quotations, questions or additional clauses."""
    if not isinstance(text, str) or not 1 <= len(text) <= 160 or _unsafe(text):
        return ""
    value = " ".join(unicodedata.normalize("NFKC", text).split()).rstrip("。.!").strip()
    value = re.sub(r"(?<=[\u3400-\u9fff0-9]) +(?=[\u3400-\u9fff0-9])", "", value)
    if re.search(r"能不能|能否|是否|可不可以|请问", value):
        return ""
    value = continuation(_POLITE.sub("", value.removeprefix("麻烦你")))
    value = _IN_BROWSER.sub("", value).removesuffix("吧")
    return re.sub(r",? please$", "", value, flags=re.I)


def _movement(text: str) -> str:
    value = _POLITE.sub("", _spoken_request(text)).casefold().removesuffix("了")
    return re.sub(r"^(?:再|继续)", "", value)


# Only an isolated launch command may use 浏览 as the short name for the
# browser. A title, search, history command or quoted literal keeps its text.
_SPOKEN_LAUNCH = re.compile(
    r"(?:打开|启动|唤起|切换到|切到)(?:一下|一个|个)?"
    r"(?P<brand>(?:系统)?(?:默认的?)?|谷歌|苹果|微软|火狐)浏览器?(?:一下)?"
)


def spoken_launch(text: str) -> BrowserAction | None:
    """Resolve a fixed, no-argument browser launch, never a partial hypothesis."""
    if not isinstance(text, str) or "浏" not in text:
        return None
    match = _SPOKEN_LAUNCH.fullmatch(_spoken_request(text))
    if not match:
        return None
    name = match["brand"] + "浏览器"
    app = _lookup(name)
    return BrowserAction("open", app.label if app else "default")


def vetoed_launch(text: str) -> bool:
    """Keep a negated short browser name away from title selection and vision."""
    if "浏" not in text or len(text) > 2000:
        return False
    for line in text.splitlines():
        value = _spoken_request(line)
        veto = re.match(r"(?:先|暂时)?(?:不要再?|不想|不许|不用|不准|别再?|禁止|取消|停止|暂不|请?勿|不)", value)
        if veto:
            remainder = value[veto.end():]
            if spoken_launch(remainder) or (remainder.startswith("开") and spoken_launch("打" + remainder)):
                return True
            # Keep the veto when the recognizer substituted the syllable 打.
            if re.fullmatch(r"[\u3400-\u9fff]开浏览器?", remainder):
                return True
    # A self-correction can be part of the same utterance or a second
    # unsubmitted phrase. Only discard an exact launch followed by a veto.
    suffix = re.search(r"[,，。 \n]*(?:先)?(?:别|不|不要|停|停止|取消|算了|别打开|不要打开)[吧了。!！]*$", text)
    return bool(suffix and spoken_launch(text[:suffix.start()]))


def _page_digits(value: str) -> str:
    """Match the search URL builder's 1–1000 range without widening result ranks."""
    if re.fullmatch(r"[1-9][0-9]{0,2}|1000", value):
        return value
    if value == "一千":
        return "1000"
    digit = r"[一二三四五六七八九]"
    hundreds = re.fullmatch(rf"({digit}|两)百(?:零({digit})|({digit}十{digit}?))?", value)
    if hundreds:
        head = _result_index("第" + hundreds[1].replace("两", "二"))
        tail = _result_index("第" + (hundreds[2] or hundreds[3] or ""))
        return str(head * 100 + tail)
    index = _result_index("第" + value)
    return str(index) if index > 0 else ""


def page_request(text: str) -> str:
    """Parse a page turn or a read-only request for the verified current page."""
    if not isinstance(text, str):
        return ""
    question = _spoken_request(text.removeprefix("请问")).casefold().removesuffix("?").strip()
    if re.fullmatch(
        r"(?:回到|返回到?)第几页了|"
        r"(?:(?:现在|当前|目前)(?:是|在|到)?|这是|到|我(?:现在)?在|搜索结果(?:是|到)?)第几页了?|"
        r"(?:当前|现在)的?页码(?:是多少)?|(?:what|which) page(?: number)? (?:am i|are we) on|"
        r"what is the current page number", question,
    ):
        return "current"
    value = _RESULT_SCOPE.sub("", _movement(text))
    # Only the search pager can resolve 首页 here. 主页 keeps its browser shortcut.
    if value in {"回到首页", "回到搜索结果首页", "返回搜索结果首页"}:
        return "1"
    # Exact standalone Paraformer readings. Never repair these syllables inside a query.
    if value in {"夏一也", "夏一页"}:
        return "next"
    if value == "上衣也":
        return "previous"
    page = re.fullmatch(
        r"(?:翻到|切换?到|跳转?到|转到|进入|去|打开|点击|点开|点)?([上下])[一1]?[页叶夜]", value,
    ) or re.fullmatch(r"(?:向|往)?([上下])翻[一1]?[页叶]", value)
    if page:
        return "next" if page[1] == "下" else "previous"
    # Only specific jump verbs can accompany a clipped final 页. A standalone
    # 第二 is a result selection and must never turn into a page change.
    digits = r"([一二两三四五六七八九十百千零0-9]+)"
    target = re.fullmatch(
        rf"(?:回到?|返回到?|翻到|翻回|切换?到|跳转?到|转到|到|去|打开|点击)?第{digits}[页叶]", value,
    ) or re.fullmatch(rf"(?:跳转?到|翻到)第{digits}", value)
    if target:
        return _page_digits(target[1])
    value = re.sub(r"^(?:go to |go back to |turn to |jump to |open |click (?:on )?)?(?:the )?", "", value)
    if value in {"next page", "previous page"}:
        return value.split()[0]
    if re.fullmatch(r"(?:[a-z]+(?:[ -][a-z]+)?|[0-9]{1,2}(?:st|nd|rd|th)) page", value):
        index = _result_index(value.removesuffix(" page"))
        return str(index) if index > 0 else ""
    target = re.fullmatch(r"page (?:number )?#?([0-9]+|[a-z]+(?:[ -][a-z]+)?)", value)
    if target:
        if target[1].isdigit():
            return _page_digits(target[1])
        if target[1] in _PAGE_WORDS:
            return str(_PAGE_WORDS.index(target[1]) + 1)
        tens, _, units = target[1].replace("-", " ").partition(" ")
        if tens in _RESULT_TENS and (not units or units in _PAGE_WORDS[:9]):
            return str((_RESULT_TENS.index(tens) + 2) * 10 + (_PAGE_WORDS.index(units) + 1 if units else 0))
    return ""


def scroll_request(text: str) -> str:
    """Distinguish a small scroll, a viewport and a document edge from numbered pages."""
    value = _movement(text)
    value = {"网上滑动": "往上滑动", "花到底部": "滑到底部", "下翻一评": "下翻一屏"}.get(value, value)
    value = re.sub(r"^(?:把|将)?(?:当前)?(?:页面|网页|屏幕)", "", value)
    edge = re.fullmatch(
        r"(?:(?:向|往)?([上下]))?(?:滚动?|滑动?|翻|回|返回|跳)(?:到|至)?(?:页面|网页)?"
        r"(顶[部端]?|底[部端]?|最上[面方]|最下[面方])", value,
    )
    if edge:
        top = edge[2].startswith(("顶", "最上"))
        if edge[1] and (edge[1] == "上") != top:
            return ""
        return "top" if top else "bottom"
    move = re.fullmatch(
        r"(?:向|往)?([上下])(?:滚动?|滑动?)(?:一下|一点点?|一些|([一1][页叶屏]))?", value,
    ) or re.fullmatch(r"(?:向|往)?([上下])翻([一1]屏)", value)
    if move:
        return ("page_" if move[2] else "") + ("up" if move[1] == "上" else "down")
    edge = re.fullmatch(r"(?:scroll|go|jump|back|return) to (?:the )?(top|bottom)(?: of the page)?", value)
    if edge:
        return edge[1]
    if value in {"page up", "page down"}:
        return value.replace(" ", "_")
    move = re.fullmatch(r"scroll (up|down)(?: a little(?: bit)?| a bit| ((?:one|a|1) (?:page|screen)))?", value)
    return ("page_" if move[2] else "") + move[1] if move else ""


def result_request(text: str) -> ResultRequest | None:
    """Parse one selection. The caller must verify the active search page and resolve a unique hit."""
    if spoken_launch(text):
        return None
    value, before = _RESULT_SCOPE.subn("", _spoken_request(text))
    value = _POLITE.sub("", value.removeprefix("麻烦你"))
    if (not value or _SEARCH.match(value) or _BAIDU_SEARCH.match(value)
            or _NEGATIVE.match(value) or _MIXED.search(value) or _PROHIBITED.search(value)
            or _command(value, "", True)):
        return None
    inverted = re.fullmatch(rf"(?:把|将) *(.+?) *{_RESULT_VERB}", value)
    if inverted:
        value, verb = inverted[1], True
    else:
        value, verb = re.subn(
            rf"^(?:{_RESULT_VERB} *|(?:open|click(?: on)?|visit|select|go to|follow) +)", "", value, flags=re.I,
        )
    value, after = _RESULT_SCOPE.subn("", value)
    value, tail = re.subn(r" (?:in|from) (?:the )?(?:search )?results$", "", value, flags=re.I)
    value = re.sub(r"^the +", "", value, flags=re.I)
    value, suffix = re.subn(
        r"(?:的?(?:搜索结果|结果|链接|网页|(?<!官方)网站)| (?:search result|result|link|item))$", "", value, flags=re.I,
    )
    value = re.sub(r"的?[那这][个条]$", "", value).strip()
    index = _result_index(value)
    if index:
        return ResultRequest(index=index, explicit=True)
    official = re.search(r"官网|官方网站|\bofficial (?:web ?)?site\b", value, re.I)
    explicit = bool(before or after or tail or suffix or official)
    if not (verb or explicit) or not re.fullmatch(r"(?![+-])[\u3400-\u9fffA-Za-z0-9 +-]{2,80}", value):
        return None
    # Never reinterpret a malformed ordinal, control, URL or additional action as a title.
    if any(term in value for term in _RESULT_EXCLUDED_CN) or _RESULT_EXCLUDED_EN.search(value):
        return None
    if (value.casefold() in _RESULT_GENERIC or _LOCAL_QUERY.search(value) or _command(value, "", True)
            or page_request(text) or scroll_request(text)):
        return None
    if (value.isdecimal() or value.casefold().split()[0] in _RESULT_WORDS
            or (visual_target(value) and value != "官网")
            or re.match(r"^(?:第|首条|倒数|最后|这[个条]|那[个条]|\d+(?:st|nd|rd|th)\b)", value, re.I)):
        return None
    return ResultRequest(title=value, explicit=explicit)


def _literal(value: str) -> str:
    value = value.strip()
    if len(value) > 1 and (value[0] + value[-1]) in {'""', "''", "“”", "‘’", "「」", "『』"}:
        value = value[1:-1].strip()
    return value


def _web_url(value: str, explicit: bool) -> str:
    """Accept literal HTTP(S) destinations. No redirects, URL fetching or command interpretation."""
    if not value or len(value) > 4096 or re.search(r'[\s\\<>"|]', value) or _unsafe(value):
        return ""
    scheme = re.match(r"^https?://", value, re.I)
    url = value if scheme else "https://" + value
    try:
        parsed = urlsplit(url)
        hostname = parsed.hostname
        if not hostname or "@" in parsed.netloc or "%" in parsed.netloc or parsed.netloc.endswith(":"):
            return ""
        if "[" in parsed.netloc and not re.fullmatch(r"\[[a-fA-F0-9:.]+](?::[0-9]+)?", parsed.netloc):
            return ""
        if parsed.port == 0 or _CREDENTIAL.search(unquote(url)) or _unsafe(unquote(url)):
            return ""
        try:
            ipaddress.ip_address(hostname)
        except ValueError:
            labels = hostname.split(".")
            if not explicit and not scheme and not _TLD.fullmatch(labels[-1]):
                return ""
            if len(labels) < 2:
                return url if (explicit or scheme) and hostname == "localhost" else ""
            if not scheme and labels[-1] in {"exe", "txt", "md", "py", "html", "pdf", "bat", "cmd", "sh", "lnk"}:
                return ""
            ascii_host = hostname.encode("idna").decode("ascii")
            if len(ascii_host) > 253 or ascii_host.split(".")[-1].isdigit():
                return ""
            if any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", part, re.I)
                   for part in ascii_host.split(".")):
                return ""
    except (ValueError, UnicodeError):
        return ""
    return url


def _selection(text: str, active: bool) -> tuple[str, str, bool]:
    prefix = _PREFIX.match(text)
    suffix = _SUFFIX.search(text) if not prefix else None
    match = prefix or suffix
    if not match:
        return "", text, False
    app = _lookup(match["app"])
    label = app.label if app else "default"
    if active and not app and not re.search("默认|系统|default", match["app"], re.I):
        label = ""
    if suffix:
        return label, text[:suffix.start()].strip(), False
    rest = text[match.end():].strip()
    verb = _fold(match["verb"] or "")
    launch = verb in {"打开", "启动", "唤起", "进入", "切换到", "切到", "open", "start", "launch", "switch to"}
    if rest:
        rest = re.sub(
            r"^(?:里面|里|中|上(?!一)|的)?[，,:： ]*(?:然后再?|并且?|再|and\b|to\b)? *(?:帮我 *)?", "", rest, flags=re.I,
        )
        launch = False
    return label, rest, launch


def _command(value: str, selected: str, active: bool) -> BrowserAction | None:
    # Normalize spoken spaces in command phrases only. Page text and URLs must survive verbatim.
    value = re.sub(r"(?<=[\u3400-\u9fff0-9]) +(?=[\u3400-\u9fff0-9])", "", unicodedata.normalize("NFKC", value))
    tab = _TAB.fullmatch(value)
    if tab:
        index = next((group for group in tab.groups() if group), "last").casefold()
        if index != "last":
            index = index[0].translate(str.maketrans("一二三四五六七八", "12345678"))
        return BrowserAction("tab", selected, index)
    for op, pattern in _COMMANDS:
        if pattern.fullmatch(value):
            # Generic commands ("back", "save", "new window") can also belong to an editor.
            if not selected and not active and not _SCOPE.search(value) and op not in {
                "reading_list", "add_reading_list", "private_window", "devtools", "downloads",
            }:
                return None
            return BrowserAction(op, selected)
    return None


def plan_browser(text: str, in_browser: bool = False) -> BrowserAction | None:
    """Recognize a single explicit browser action. Unknown page UI stays with the visual planner."""
    if launch_action := spoken_launch(text):
        return launch_action
    if vetoed_launch(text):
        return _BLOCKED
    sentence = _POLITE.sub("", continuation(_POLITE.sub("", text.strip()))).rstrip("。！ ")
    if not sentence:
        return None
    selected, value, launch = _selection(sentence, in_browser)
    # Resolve an implicit container only against the verified foreground browser.
    here = _IN_BROWSER.match(value)
    if here and in_browser and not selected:
        value = _POLITE.sub("", value[here.end():])
    scoped = bool(selected or in_browser or _SCOPE.search(sentence) or _BAIDU_SEARCH.match(_NEGATIVE.sub("", value)))
    if _PROHIBITED.search(unicodedata.normalize("NFKC", unquote(sentence))):
        return _BLOCKED
    if _NEGATIVE.match(sentence) or _NEGATIVE.match(value) or _MIXED.search(value) or _unsafe(text):
        return _BLOCKED if scoped else None
    if not value:
        return BrowserAction("open", selected or "default") if launch else None
    action = _command(value, selected, in_browser)
    if action:
        return action
    if sentence.startswith(("把", "将")):
        # Object-first commands never grant permission to navigate to the remaining words.
        return None
    tab_prefix = _TAB_PREFIX.match(value)
    tab_suffix = _TAB_SUFFIX.search(value)
    new_tab = True
    if tab_prefix:
        new_tab = tab_prefix["tab"].startswith("新")
        value = value[tab_prefix.end():].strip()
    elif tab_suffix:
        new_tab = tab_suffix["tab"].casefold() == "new"
        value = value[:tab_suffix.start()].strip()
    if find := _PAGE_FIND.match(value):
        if not (selected or in_browser or re.search(r"页|page", value, re.I)):
            return None
        query = _literal(re.sub(r" +(?:on|in) (?:this |the )?page$", "", value[find.end():], flags=re.I))
        if query and len(query) <= 512:
            return BrowserAction("find", selected, query)
        return None
    baidu = _BAIDU_SEARCH.match(value)
    search = baidu or _SEARCH.match(value)
    if search:
        if not (selected or in_browser or baidu):
            return None
        query = _literal(value[search.end():])
        checked = unicodedata.normalize("NFKC", unquote(query)) if baidu else query
        if not query or len(query) > 512 or _LOCAL_QUERY.search(checked) or _NEGATIVE.match(checked):
            return _BLOCKED
        if _PROTOCOL.match(checked) or re.search(r"[/\\]{2}|[^\s]+:[^\s]+@", checked):
            return _BLOCKED
        if baidu:
            # The engine is fixed by the command. Encode the complete query as a
            # single value so no spoken delimiter can supply another parameter.
            if _unsafe(checked) or _CREDENTIAL.search(checked) or _MIXED.search(checked) or re.search(
                r"(?:并|再|后|[，,；;]) *(?:帮我|给我)?(?:打开|执行|安装|点击|点开|按|运行|下载|支付|提交|发送|登录)|"
                r".+(?:打开|点击|点开)(?:第|首|最后)", checked,
            ):
                return _BLOCKED
            url = "https://www.baidu.com/s?wd=" + quote(query, safe="")
            if len(url) > 4096:
                return _BLOCKED
            return BrowserAction("navigate", selected or ("" if in_browser else "default"), url, new_tab)
        return BrowserAction("search", selected, query, new_tab)
    opened = _OPEN.match(value)
    target = _literal(value[opened.end():] if opened else value)
    if not target or not (opened or selected or in_browser or re.match(r"^https?://", target, re.I)):
        return None
    if visual_target(target) and not re.search(r"[:/\\@?&#%]", target):
        return None
    explicit = bool(selected or (opened and re.search(r"网页|网址|网站|链接|访问|url|site|visit", opened[0], re.I)))
    site = _SITES.get(re.sub(r" *(?:官网|首页)$", "", _fold(target)))
    if not explicit and _fold(target) == "chatgpt":
        return None  # Also a standalone desktop app.
    url = "https://" + site if site else _web_url(target, explicit)
    if url:
        return BrowserAction("navigate", selected or ("" if in_browser else "default"), url, new_tab)
    if _PROTOCOL.match(target) or target.startswith(("//", "\\\\")) or re.search(r"[^\s]+:[^\s]+@", target):
        return _BLOCKED
    if selected and ("/" in target or "\\" in target or "@" in target):
        return _BLOCKED
    return None


# Require an audible connector or a comma followed by an explicit selection verb.
# Paraformer can write 再打开 as 在打开. Only accept that reading at this boundary.
_SELECTION_JOIN = re.compile(
    r"(?:[，,] *(?:然后再?|再)?|[然之]后再?|后再|再) *(?=(?:请|帮我|请帮我)?(?:打开|点击|点开))|"
    r"(?:[，,] *)?(?<![现正])在(?=(?:打开|点击)第)|"
    r"(?: +(?:and +)?then +|, *(?:(?:and +)?then +)?)(?=(?:please +)?(?:open|click)\b)", re.I,
)
_SELECTION_EXTRA = re.compile(
    r"重定向|跳转|转到|访问|导航|浏览|单击|双击|回车|无需|无须|免$|"
    r"\b(?:redirect|navigate|visit|go to|press|type|enter|cancel|stop|skip|avoid)\b", re.I,
)


def search_selection(text: str, *, in_browser: bool) -> tuple[BrowserAction, ResultRequest] | None:
    """Recognize one explicit Baidu search followed by one positive result rank."""
    if not isinstance(text, str) or not 1 <= len(text) <= 600 or _unsafe(text):
        return None
    sentence = re.sub(r"^(?:请你?|麻烦你?|帮我|给我|please +){1,2} *", "", text.strip(), flags=re.I)
    parts = _SELECTION_JOIN.split(sentence, maxsplit=2)
    if len(parts) != 2:
        return None
    left, right = parts
    engine = _BAIDU_SEARCH.match(left)
    if not engine:
        return None
    # Restrict the two-step form to plain search terms. A URL, quoted text,
    # another command or a parameter must never grant permission to follow a link.
    query = left[engine.end():].strip()
    if not re.fullmatch(r"[\u3400-\u9fffA-Za-z0-9][\u3400-\u9fffA-Za-z0-9 +-]*", query):
        return None
    checked = re.sub(r"(?<=[\u3400-\u9fff]) +(?=[\u3400-\u9fff])", "", query)
    if (any(word in checked for word in _RESULT_EXCLUDED_CN) or _RESULT_EXCLUDED_EN.search(checked)
            or _LOCAL_QUERY.search(checked) or _SELECTION_EXTRA.search(checked) or visual_target(checked)):
        return None
    action = plan_browser(left, in_browser=in_browser)
    request = result_request(right)
    if not action or action.op != "navigate" or not action.text.startswith("https://www.baidu.com/s?wd="):
        return None
    if not request or request.index <= 0:
        return None
    return action, request
