# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Resolve a spoken reference against visible search headings on a single live page."""

from __future__ import annotations

import ipaddress
import math
import re
import sys
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Callable
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

if __package__:
    from . import jiuwendive_browser as browser
else:
    import jiuwendive_browser as browser


@dataclass(frozen=True)
class Candidate:
    """Transient page evidence. Neither identifiers nor destinations are sent to a model."""

    title: str
    bounds: tuple[float, float, float, float]
    point: tuple[float, float]
    verify: Callable[[Any], bool]
    navigated: Callable[[Any], bool]
    destination: str = field(default="", repr=False)


@dataclass(frozen=True)
class ResultPage:
    """An empty result set is distinct from a page unrelated to search."""

    links: tuple[Candidate, ...]
    pages: tuple[Candidate, ...] = ()
    current: int = 0
    url: str = field(default="", repr=False)


def valid_link(url: str) -> bool:
    """Allow only literal web links. Never construct a URL from page text or speech."""
    if not isinstance(url, str) or not re.match(r"^https?://", url, re.I) or not browser._web_url(url, True):
        return False
    address = urlsplit(url)
    host = (address.hostname or "").lower()
    if host.endswith((".local", ".localhost", ".internal")) or host == "localhost":
        return False
    try:
        return ipaddress.ip_address(host).is_global
    except ValueError:
        return not re.fullmatch(r"(?:0x[\da-f]+|\d+)(?:\.(?:0x[\da-f]+|\d+))*", host)


_SEARCH_TITLES = re.compile(
    r"(?:_百度搜索|[-–—_ ](?:百度搜索|百度一下|搜狗搜索|360搜索|必应(?:搜索)?|Google (?:Search|搜索)|"
    r"Search (?:on|with) Bing|Bing|DuckDuckGo|Brave Search)| at DuckDuckGo)\s*$", re.I,
)


def search_page(url: str, title: str) -> bool:
    """Prefer a verified top-level search URL. UIA may expose just a document name."""
    if not url:
        return bool(_SEARCH_TITLES.search(title))
    if not valid_link(url):
        return False
    parsed = urlsplit(url)
    host = (parsed.hostname or "").lower().removeprefix("www.")
    path = parsed.path.rstrip("/") or "/"
    if host in {"baidu.com", "m.baidu.com"}:
        return path in {"/s", "/baidu", "/from"} and bool(parsed.query)
    if host in {"bing.com", "cn.bing.com", "global.bing.com", "search.brave.com"}:
        return path == "/search" and bool(parsed.query)
    if re.fullmatch(r"google\.(?:com|cat|[a-z]{2}|(?:co|com)\.[a-z]{2})", host):
        return path == "/search" and bool(parsed.query)
    if host in {"sogou.com", "so.com", "search.yahoo.com", "yandex.com", "yandex.ru"}:
        return path in {"/web", "/s", "/search"} and bool(parsed.query)
    if host in {"duckduckgo.com", "html.duckduckgo.com"}:
        return path in {"/", "/html"} and bool(parsed.query)
    return False


@dataclass(frozen=True)
class _Search:
    origin: tuple[str, str, str]
    term: str = field(repr=False)
    key: str
    parameter: str
    offset: int
    size: int
    number: int


def _search(url: str) -> _Search | None:
    """Decode only known search routes. A page label or fragment alone cannot authorize navigation."""
    if not url or not search_page(url, ""):
        return None
    parsed = urlsplit(url)
    host = (parsed.hostname or "").removeprefix("www.")
    try:
        data = parse_qs(parsed.query, keep_blank_values=True, errors="strict", max_num_fields=128)
    except ValueError:
        return None
    keys, parameter, offset, size = ("q",), "page", 1, 1
    if host in {"baidu.com", "m.baidu.com"}:
        keys, parameter, offset, size = ("wd", "word"), "pn", 0, 10
        if "rn" in data:
            if len(data["rn"]) != 1 or not re.fullmatch(r"[1-9]\d?|100", data["rn"][0], re.ASCII):
                return None
            size = int(data["rn"][0])
    elif host.startswith("google."):
        parameter, offset, size = "start", 0, 10
    elif host in {"bing.com", "cn.bing.com", "global.bing.com"}:
        parameter, size = "first", 10
    elif host == "so.com":
        parameter = "pn"
    elif host == "sogou.com":
        keys = ("query",)
    elif host == "search.yahoo.com":
        keys, parameter, size = ("p",), "b", 10
    elif host in {"yandex.com", "yandex.ru"}:
        keys, parameter, offset = ("text",), "p", 0
    else:
        return None
    terms = [(key, term) for key in keys for term in data.get(key, [])]
    number = data.get(parameter, [str(offset)])
    if (len(terms) != 1 or not terms[0][1].strip() or len(number) != 1
            or not re.fullmatch(r"[0-9]{1,6}", number[0])):
        return None
    index, remainder = divmod(int(number[0]) - offset, size)
    if remainder or not 0 <= index < 1000:
        return None
    return _Search((parsed.scheme, parsed.netloc.lower(), parsed.path), terms[0][1],
                   terms[0][0], parameter, offset, size, index + 1)


def page_number(url: str) -> int:
    search = _search(url)
    return search.number if search else 0


def baidu_search(url: str) -> bool:
    return search_page(url, "") and urlsplit(url).hostname in {"www.baidu.com", "baidu.com", "m.baidu.com"}


def page_changed(source: str, destination: str) -> bool:
    before, after = _search(source), _search(destination)
    return bool(before and after and before.origin == after.origin and before.term == after.term
                and before.size == after.size and before.number != after.number)


def same_search(expected: str, actual: str) -> bool:
    """Match decoded search terms, not a substring of the window title or the referrer."""
    first, second = _search(expected), _search(actual)
    return bool(first and second and first.origin == second.origin and first.term == second.term
                and first.number == second.number)


def page_label(title: str, source: str, destination: str) -> str:
    """A next/previous control must actually lead one page in the spoken direction."""
    if not title or len(title) > 40 or not page_changed(source, destination):
        return ""
    label = _key(title)
    target = page_number(destination)
    if label in {"下一页", "下页", "next", "nextpage"}:
        return "next" if target == page_number(source) + 1 else ""
    if label in {"上一页", "上页", "previous", "prev", "previouspage", "prevpage"}:
        return "previous" if target == page_number(source) - 1 else ""
    return str(target) if label in {str(target), f"第{target}页", f"{target}页", f"page{target}"} else ""


def page_url(source: str, target: int) -> str:
    """Rebuild only the current search and offset. Do not follow an offscreen link's raw URL."""
    search = _search(source)
    if not search or not 1 <= target <= 1000 or target == search.number:
        return ""
    data = {search.key: search.term, search.parameter: str(search.offset + (target - 1) * search.size)}
    if search.parameter == "pn" and search.offset == 0 and search.size != 10:
        data["rn"] = str(search.size)
    url = urlunsplit((*search.origin, urlencode(data), ""))
    return url if page_changed(source, url) else ""


def pager(page: ResultPage, number: int, direction: str) -> Candidate | None:
    """Prefer the dedicated direction button over the duplicate page number."""
    adjacent = {page.current + 1: "next", page.current - 1: "previous"}.get(number, "")
    for label in dict.fromkeys((direction, str(number), adjacent)):
        if not label:
            continue
        buttons = [
            button for button in page.pages
            if button.title == label and page_changed(page.url, button.destination)
            and page_number(button.destination) == number
            and button.bounds[0] <= button.point[0] < button.bounds[2]
            and button.bounds[1] <= button.point[1] < button.bounds[3]
        ]
        if len(buttons) == 1:
            return buttons[0]
    return None


def _backend() -> Any:
    if sys.platform == "darwin":
        if __package__:
            from . import jiuwendive_results_mac as module
        else:
            import jiuwendive_results_mac as module
    elif sys.platform == "win32":
        if __package__:
            from . import jiuwendive_results_win as module
        else:
            import jiuwendive_results_win as module
    else:
        return None
    return module


def read_page(focus: Any, windows: Callable[[], Any], stopped: Callable[[], bool]) -> ResultPage | None:
    """Read one foreground browser document on the worker's native automation thread."""
    if not focus.pid or not focus.window or focus.secure or stopped():
        return None
    backend = _backend()
    return backend.read_page(focus, windows, stopped) if backend else None


def scroll_anchor(focus: Any, windows: Callable[[], Any], stopped: Callable[[], bool]) -> Any:
    """Place a wheel gesture over the web document, never at an arbitrary old cursor location."""
    if not focus.pid or not focus.window or focus.secure or stopped():
        return None
    backend = _backend()
    return backend.scroll_anchor(focus, windows, stopped) if backend else None


def document_focused(focus: Any, windows: Callable[[], Any], stopped: Callable[[], bool]) -> bool:
    """Page-shift keys must not land in a field, a browser toolbar or a modal."""
    if not focus.pid or not focus.window or focus.editable or focus.secure or stopped():
        return False
    if focus.role not in {"Control", "Document", "AXWebArea", "AXLink", "AXHeading",
                          "AXStaticText", "AXGroup", "AXParagraph"}:
        return False
    backend = _backend()
    return bool(backend and backend.document_focused(focus, windows, stopped))


def _key(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKC", text).casefold() if c.isalnum())


def _match(title: str, query: str) -> int:
    """Prefer an exact title. Only a single best partial match is actionable."""
    label = _key(title)
    if not query or not label:
        return 0
    if query == label:
        return 4
    if len(query) < 2:
        return 0
    official = re.search(r"(?:官网|官方网站|officialwebsite|officialsite)$", query)
    if official:
        name = query[:official.start()].removesuffix("的")
        if name and name not in label:
            return 0
        if re.search(r"官网|官方|official", label):
            return 3 if name and query in label else 2
        return 0
    return int(query in label)


def choose(page: ResultPage, request: browser.ResultRequest) -> tuple[Candidate | None, str]:
    """Number primary results in screen order. Never skip an unresolved or overlapping row."""
    rows = sorted(page.links, key=lambda link: (link.bounds[1], link.bounds[0]))
    for link in rows:
        x, y = link.point
        left, top, right, bottom = link.bounds
        if (not link.title.strip() or len(link.title) > 512 or not link.title.isprintable()
                or not all(math.isfinite(v) for v in (*link.bounds, x, y))
                or not (left <= x < right and top <= y < bottom)):
            return None, "unavailable"
    if not rows:
        return None, "unavailable"
    if request.index:
        if any(b.bounds[1] < a.bounds[3] - 2 for a, b in zip(rows, rows[1:])):
            return None, "ambiguous"
        if request.index == -1:
            return rows[-1], ""
        if 1 <= request.index <= len(rows):
            return rows[request.index - 1], ""
        return None, "range"
    query = _key(request.title)
    scores = [_match(link.title, query) for link in rows]
    score = max(scores)
    if score == 0:
        return None, "missing"
    if scores.count(score) > 1:
        return None, "ambiguous"
    return rows[scores.index(score)], ""
