# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Inspect the currently visible macOS browser document. No navigation or input here."""

from __future__ import annotations

import math
import re
import time
from collections import deque
from typing import Any, Callable

if __package__:
    from . import jiuwendive_results as results
    from .jiuwendive_controls import _ax, _ax_bounds, _same_ax
    from .jiuwendive_results import Candidate, ResultPage, search_page, valid_link
else:
    import jiuwendive_results as results
    from jiuwendive_controls import _ax, _ax_bounds, _same_ax
    from jiuwendive_results import Candidate, ResultPage, search_page, valid_link


_Bounds = tuple[float, float, float, float]
_POINTLESS = frozenset({
    "AXTextField", "AXTextArea", "AXSecureTextField", "AXSearchField", "AXComboBox", "AXButton",
    "AXToolBar", "AXToolbar", "AXMenu", "AXMenuBar", "AXSheet", "AXDialog", "AXImage", "AXStaticText",
    "AXRadioButton", "AXScrollBar", "AXCheckBox", "AXPopUpButton", "AXTab", "AXSplitter",
})


def _url(node: Any) -> str:
    value = _ax(node, "AXURL")
    if hasattr(value, "absoluteString"):
        value = value.absoluteString()
    return str(value or "")


def _children(element: Any) -> list[Any]:
    children = _ax(element, "AXVisibleChildren")
    if children is None:
        children = _ax(element, "AXChildren")
    return children or []


def _allowed(node: Any) -> bool:
    return not (_ax(node, "AXHidden") or _ax(node, "AXProtectedContent") or _ax(node, "AXEnabled") == 0)


def _visible(bounds: _Bounds | None, viewport: _Bounds) -> bool:
    if not bounds or not all(math.isfinite(v) for v in bounds):
        return False
    l, t, r, b = bounds
    return l < viewport[2] and t < viewport[3] and r > viewport[0] and b > viewport[1]


def _document(window: Any, stopped: Callable[[], bool]) -> tuple[Any, _Bounds] | None:
    """Walk the browser chrome, never the content of subframes or control values."""
    if window is None or isinstance(window, int):
        return None
    viewport = _ax_bounds(window)
    if not viewport or not _visible(viewport, viewport):
        return None
    queue = deque([(window, viewport)])
    doc = None
    deadline = time.monotonic() + 0.4
    for _ in range(240):
        if not queue:
            return doc
        if stopped() or time.monotonic() > deadline:
            return None
        node, clip = queue.popleft()
        role = _ax(node, "AXRole")
        if role in _POINTLESS or not _allowed(node):
            continue
        if role in ("AXWebArea", "AXScrollArea"):
            bounds = _ax_bounds(node)
            if not _visible(bounds, clip):
                continue
            clip = (max(clip[0], bounds[0]), max(clip[1], bounds[1]),
                    min(clip[2], bounds[2]), min(clip[3], bounds[3]))
            if role == "AXWebArea":
                if doc is not None:
                    return None
                doc = (node, clip)
                continue
        children = _children(node)
        if len(children) + len(queue) > 240:
            return None
        queue.extend((child, clip) for child in children)
    return None


def _label(link: Any) -> str:
    return " ".join(str(_ax(link, "AXTitle") or _ax(link, "AXDescription") or "").split())



def _inside(point: tuple[float, float], bounds: _Bounds) -> bool:
    x, y = point
    return bounds[0] <= x < bounds[2] and bounds[1] <= y < bounds[3]


def _title_bounds(link: Any, bounds: _Bounds) -> _Bounds:
    # Some search sites stretch an anchor across the whole row. Put the
    # pointer on the actual title, not a badge or whitespace at its right.
    for child in _children(link)[:12]:
        if _ax(child, "AXRole") not in {"AXStaticText", "AXHeading"}:
            continue
        part = _ax_bounds(child)
        if part and part[2] - part[0] >= 8 and _visible(part, bounds):
            return (max(part[0], bounds[0]), max(part[1], bounds[1]),
                    min(part[2], bounds[2]), min(part[3], bounds[3]))
    return bounds


def _hits(point: tuple[float, float], link: Any, doc: Any, window: Any, *, paging: bool = False) -> bool:
    """Hit-test through the entire desktop, including overlays from other processes."""
    import ApplicationServices as ax

    error, node = ax.AXUIElementCopyElementAtPosition(ax.AXUIElementCreateSystemWide(), *point, None)
    if error or node is None:
        return False
    matched = link is None
    for _ in range(32):
        role = _ax(node, "AXRole")
        if not _allowed(node) or _ax(node, "AXEditable"):
            return False
        if role == "AXLink":
            if link is not None and (matched or not _same_ax(node, link)):
                return False
            matched = True
        elif role == "AXWebArea":
            return matched and _same_ax(node, doc) and _same_ax(_ax(node, "AXWindow"), window)
        elif role == "AXNavigation":
            if not matched or not paging:
                return False
        elif role not in {"AXStaticText", "AXHeading", "AXGroup", "AXGenericElement", "AXList", "AXListItem",
                          "AXSection", "AXArticle", "AXParagraph", "AXLayoutArea", "AXRow", "AXCell", "AXTable"}:
            return False
        node = _ax(node, "AXParent")
        if node is None:
            return False
    return False


def document_focused(focus: Any, windows: Callable[[], Any], stopped: Callable[[], bool]) -> bool:
    """After returning from a link Safari may focus the surrounding result group."""
    try:
        active = _document(focus.window, stopped)
        if not active or not valid_link(_url(active[0])):
            return False
        node = focus.element
        for _ in range(28):
            if node is None or stopped() or not _allowed(node) or _ax(node, "AXEditable"):
                return False
            role = _ax(node, "AXRole")
            if role == "AXWebArea":
                return _same_ax(node, active[0])
            if role not in {"AXStaticText", "AXHeading", "AXLink", "AXGroup", "AXParagraph",
                            "AXGenericElement", "AXSection", "AXList", "AXListItem", "AXArticle"}:
                return False
            node = _ax(node, "AXParent")
    except (OSError, ValueError, TypeError, AttributeError, ImportError):
        return False
    return False


def scroll_anchor(
    focus: Any, windows: Callable[[], Any], stopped: Callable[[], bool],
) -> tuple[tuple[float, float], Callable[[Any], bool]] | None:
    """Prefer the main column. A wheel on the toolbar, a field or another window is never intended."""
    if focus.secure or not focus.window or not focus.pid or stopped():
        return None
    try:
        active = _document(focus.window, stopped)
        if not active:
            return None
        doc, clip = active
        source = _url(doc)
        if not valid_link(source) or _ax(doc, "AXLoading"):
            return None
        left, top, right, bottom = clip

        def verify(current: Any) -> bool:
            try:
                return (not stopped() and not current.secure and focus.same_window(current)
                        and _url(doc) == source and not _ax(doc, "AXLoading")
                        and _hits(point, None, doc, focus.window) and not stopped())
            except Exception:
                return False

        for x, y in ((0.38, 0.55), (0.25, 0.43), (0.50, 0.68), (0.18, 0.70)):
            point = (left + (right - left) * x, top + (bottom - top) * y)
            if verify(focus):
                return point, verify
    except (OSError, ValueError, TypeError, AttributeError, ImportError):
        return None
    return None


def _candidate(
    focus: Any, doc: Any, source: str, link: Any, title: str, bounds: _Bounds, stopped: Callable[[], bool],
    *, paging: str = "",
) -> Candidate:
    url = _url(link)
    box = _title_bounds(link, bounds)
    point = ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)

    def verify(current: Any) -> bool:
        try:
            return bool(
                not stopped() and not current.secure and focus.same_window(current) and valid_link(url)
                and _url(doc) == source and not _ax(doc, "AXLoading")
                and _url(link) == url and _label(link) == title
                and _ax_bounds(link) == bounds and _title_bounds(link, bounds) == box
                and _hits(point, link, doc, focus.window, paging=bool(paging)) and not stopped()
            )
        except Exception:
            return False

    def navigated(current: Any) -> bool:
        try:
            if current.secure or not focus.same_window(current) or stopped():
                return False
            active = _document(current.window, stopped)
            if not active:
                return False
            destination = _url(active[0])
            if _ax(active[0], "AXLoading"):
                return False
            if paging:
                if not (results.page_changed(source, destination)
                        and results.page_number(destination) == results.page_number(url)):
                    return False
                # Baidu updates the URL before replacing the results. The old
                # link must no longer be the on-screen button for this new page.
                viewport = _ax_bounds(active[0])
                if (results.baidu_search(source) and viewport and viewport[1] < active[1][1] - 2
                        and viewport[3] > active[1][1]):
                    # The stale footer remains accessible during Baidu's in-place
                    # result swap, even when its button's href has already changed.
                    return False
                if _same_ax(active[0], doc):
                    try:
                        if (_ax_bounds(link) == bounds and _url(link) == url
                                and _hits(point, link, doc, focus.window, paging=True)):
                            return False
                    except OSError:
                        pass  # Detached control after a document swap.
                return True
            return (valid_link(destination) and destination.split("#", 1)[0] != source.split("#", 1)[0]
                    and not search_page(destination, ""))
        except Exception:
            return False

    return Candidate(paging or title, bounds, point, verify, navigated, destination=url if paging else "")


def _behind_header(candidate: Candidate, doc: Any, clip: _Bounds, window: Any) -> bool:
    """Do not number a title that has scrolled underneath the page's fixed search bar."""
    if candidate.point[1] >= clip[1] + 90:
        return False
    bounds = _ax_bounds(doc)
    if not bounds or bounds[1] >= clip[1] - 1:
        return False
    import ApplicationServices as ax

    error, node = ax.AXUIElementCopyElementAtPosition(ax.AXUIElementCreateSystemWide(), *candidate.point, None)
    if error or node is None:
        return False
    header = False
    for _ in range(12):
        role = _ax(node, "AXRole")
        if role == "AXWebArea":
            return header and _same_ax(node, doc) and _same_ax(_ax(node, "AXWindow"), window)
        if role not in {"AXGroup", "AXSearchField", "AXTextField", "AXImage", "AXComboBox", "AXButton"}:
            return False
        rect = _ax_bounds(node)
        if rect and clip[1] - 2 <= rect[1] < rect[3] <= clip[1] + 90:
            header = True
        node = _ax(node, "AXParent")
        if node is None:
            break
    return False


def _links(
    focus: Any, doc: Any, source: str, clip: _Bounds, stopped: Callable[[], bool],
) -> ResultPage:
    """Accept anchors wrapping headings and headings containing anchors, in the primary column only."""
    queue = deque((child, None, None, False) for child in _children(doc))
    found, pages = [], []
    current = results.page_number(source)
    deadline = time.monotonic() + 0.65
    for _ in range(1200):
        if not queue:
            return ResultPage(tuple(found), tuple(pages), current, source)
        if len(queue) > 1200 or stopped() or time.monotonic() > deadline:
            break
        node, heading, link, navigation = queue.popleft()
        role = _ax(node, "AXRole")
        if role in _POINTLESS or role in {"AXWebArea", "AXMenuItem", "AXAside"}:
            continue
        bounds = _ax_bounds(node)
        if bounds and not _visible(bounds, clip):
            continue
        subrole = _ax(node, "AXSubrole")
        if (_ax(node, "AXHidden") or _ax(node, "AXProtectedContent") or _ax(node, "AXEditable")
                or subrole in {"AXLandmarkComplementary", "AXLandmarkBanner", "AXLandmarkContentInfo"}):
            continue
        navigation = navigation or role == "AXNavigation" or subrole == "AXLandmarkNavigation"
        if role == "AXHeading":
            heading = node
        if role == "AXLink":
            link = node
            title = _label(link)
            if (bounds and current and len(title) <= 40 and re.search(r"\d|页|next|prev|page", title, re.I)
                    and (label := results.page_label(title, source, _url(link)))):
                candidate = _candidate(focus, doc, source, link, title, bounds, stopped, paging=label)
                if _inside(candidate.point, clip):
                    pages.append(candidate)
                continue
        if not navigation and heading is not None and link is not None:
            rect = _ax_bounds(link)
            if not rect:
                return ResultPage(())
            if not _visible(rect, clip) or rect[0] >= clip[0] + (clip[2] - clip[0]) * 0.52:
                continue
            candidate = _candidate(focus, doc, source, link, _label(link), rect, stopped)
            if _inside(candidate.point, clip) and not _behind_header(candidate, doc, clip, focus.window):
                found.append(candidate)
            continue
        children = _children(node)
        if len(children) > 1200:
            break
        queue.extend((child, heading, link, navigation) for child in children)
    # Never select from a truncated tree. Missing a higher heading changes all ordinals.
    return ResultPage(())


def read_page(focus: Any, windows: Callable[[], Any], stopped: Callable[[], bool]) -> ResultPage | None:
    """Resolve headings against one top-level search document without reading any field values."""
    if focus.secure or stopped() or not focus.pid or not focus.window or isinstance(focus.window, int):
        return None
    known_search = False
    try:
        active = _document(focus.window, stopped)
        if not active:
            return None
        doc, clip = active
        source = _url(doc)
        if not source or not search_page(source, ""):
            return None
        known_search = True
        if _ax(doc, "AXLoading") or stopped():
            return ResultPage(())
        return _links(focus, doc, source, clip, stopped)
    except (OSError, ValueError, TypeError, AttributeError):
        return ResultPage(()) if known_search else None
