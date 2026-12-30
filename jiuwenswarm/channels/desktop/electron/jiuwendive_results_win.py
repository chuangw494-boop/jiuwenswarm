# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Read and re-check web page targets on the original UI Automation thread."""

from __future__ import annotations

import math
import re
import time
from collections.abc import Callable, Iterator
from typing import Any, NamedTuple

if __package__:
    from . import jiuwendive_results as results
    from .jiuwendive_controls import _native_point
else:
    import jiuwendive_results as results
    from jiuwendive_controls import _native_point


_LINK, _DOCUMENT, _WINDOW = 50005, 50030, 50032
_LINK_ROLES = {"link", "hyperlink", "", None}
_PASSIVE_ROLES = {"", None, "main", "group", "generic", "region", "article", "section", "heading", "paragraph",
                  "text", "statictext", "image", "img", "list", "listitem", "presentation", "none"}
_SIDE_IDS = {"content_right", "rhs", "b_context", "top_nav"}
_EXCLUDED = {"navigation", "menu", "menubar", "toolbar", "banner", "complementary", "contentinfo",
             "search", "form", "dialog", "textbox", "combobox", "button", "tablist"}
_Bounds = tuple[float, float, float, float]
_Target = tuple[str, str, _Bounds, tuple[int, int]]
_NO_BOX = (0, 0, 0, 0)


class _Document(NamedTuple):
    element: Any
    identity: tuple[int, ...]
    url: str
    title: str
    bounds: _Bounds


def _accessible(node: Any, pid: int, *, offscreen: bool = False) -> bool:
    return bool(node and node.CurrentProcessId == pid and not node.CurrentIsPassword
                and (offscreen or not node.CurrentIsOffscreen) and node.CurrentIsEnabled)


def _bounds(node: Any) -> _Bounds:
    rect = node.CurrentBoundingRectangle
    box = rect.left, rect.top, rect.right, rect.bottom
    if not all(math.isfinite(value) for value in box) or rect.right <= rect.left or rect.bottom <= rect.top:
        raise ValueError("Invalid UIA bounds")
    return box


def _writable(node: Any) -> bool:
    # Check ValuePattern availability and IsReadOnly without requesting the value.
    return bool(node.GetCurrentPropertyValue(30043) and node.GetCurrentPropertyValue(30046) is not True)


def _url(node: Any) -> str:
    # Accessible value is queried only on a verified document or hyperlink, never an Edit or address bar.
    if node.CurrentIsPassword or node.CurrentControlType not in (_LINK, _DOCUMENT):
        raise ValueError("Unexpected value provider")
    for key in (30093, 30045):  # LegacyIAccessible.Value, Value.Value
        value = node.GetCurrentPropertyValue(key)
        if isinstance(value, str) and value:
            return value
    return ""


def _find(
    api: Any, root: Any, kind: int, limit: int, stopped: Callable[[], bool], *, offscreen: bool = False,
) -> Iterator[Any]:
    if stopped():
        raise InterruptedError
    condition = api.CreatePropertyCondition(30003, kind)
    if not offscreen:
        condition = api.CreateAndCondition(condition, api.CreatePropertyCondition(30022, False))
    nodes = root.FindAll(4, condition)  # Descendants, filtered in the provider.
    count = nodes.Length
    if count > limit:
        raise ValueError("Incomplete UIA search")
    for index in range(count):
        if stopped():
            raise InterruptedError
        yield nodes.GetElement(index)


def _ancestry(
    api: Any, node: Any, end: Any, pid: int, stopped: Callable[[], bool], *, paging: bool = False,
) -> bool | None:
    """Return heading status, or None for a different document, window or excluded region."""
    heading = False
    in_page = end.CurrentControlType == _DOCUMENT
    offscreen = paging and node.CurrentIsOffscreen
    for _ in range(32):
        if stopped():
            raise InterruptedError
        node = api.ControlViewWalker.GetParentElement(node)
        if not _accessible(node, pid, offscreen=offscreen):
            if in_page:
                raise ValueError("Lost result container")
            return None
        if api.CompareElements(node, end):
            return heading
        kind = node.CurrentControlType
        if kind in (50003, 50004, 50021, _LINK, _DOCUMENT, _WINDOW):
            return None
        role = node.CurrentAriaRole or ""
        if role in _EXCLUDED and not (paging and role in {"navigation", "contentinfo"}):
            return None
        if in_page:
            if kind in (50000, 50009, 50010, 50011, 50018, 50019, 50022, 50031):
                return None
            if (node.CurrentAutomationId or "").lower() in _SIDE_IDS:
                return None
            # UIA HeadingLevel1 through HeadingLevel9. The default None is 80050.
            heading = heading or role == "heading" or node.GetCurrentPropertyValue(30173) in range(80051, 80060)
    raise ValueError("Unresolved UIA ancestry")


def _documents(api: Any, focus: Any, stopped: Callable[[], bool]) -> list[_Document]:
    root = api.ElementFromHandle(focus.window)
    if not _accessible(root, focus.pid) or root.CurrentControlType != _WINDOW:
        return []
    left, top, right, bottom = _bounds(root)
    docs = []
    for node in _find(api, root, _DOCUMENT, 12, stopped):
        if (node.CurrentControlType != _DOCUMENT or not _accessible(node, focus.pid)
                or node.CurrentAriaRole not in ("document", "webarea", "", None)
                or _ancestry(api, node, root, focus.pid, stopped) is None or _writable(node)):
            continue
        x0, y0, x1, y1 = _bounds(node)
        clip = max(left, x0), max(top, y0), min(right, x1), min(bottom, y1)
        if clip[0] < clip[2] and clip[1] < clip[3] and not stopped():
            docs.append(_Document(node, tuple(node.GetRuntimeId()), _url(node), node.CurrentName or "", clip))
    return docs


def _same_document(api: Any, doc: _Document, focus: Any, stopped: Callable[[], bool]) -> bool:
    pages = _documents(api, focus, stopped)
    return bool(len(pages) == 1 and pages[0][1:] == doc[1:]
                and api.CompareElements(pages[0].element, doc.element) and not stopped())


def _inside_body(api: Any, doc: _Document, node: Any, pid: int, stopped: Callable[[], bool]) -> bool:
    """Allow only passive content between the target and the unique top-level document."""
    for _ in range(32):
        if stopped() or not _accessible(node, pid):
            return False
        if api.CompareElements(node, doc.element):
            return True
        # Images, list items, lists, text and groups. Reject nested documents,
        # controls, overlays and containers with their own vertical scroll bar.
        if (node.CurrentControlType not in (50006, 50007, 50008, 50020, 50026)
                or node.CurrentAriaRole not in _PASSIVE_ROLES
                or (node.CurrentAutomationId or "").lower() in _SIDE_IDS
                or node.GetCurrentPropertyValue(30058) or _writable(node)):
            return False
        node = api.ControlViewWalker.GetParentElement(node)
    return False


def _scroll_hit(
    api: Any, doc: _Document, point: tuple[int, int], pid: int, stopped: Callable[[], bool],
) -> tuple[Any, tuple[int, ...], _Bounds] | None:
    """Never inspect the text or value under the pointer."""
    hit = api.ElementFromPoint(_native_point(*point))
    if not _inside_body(api, doc, hit, pid, stopped):
        return None
    identity = tuple(hit.GetRuntimeId())
    left, top, right, bottom = box = _bounds(hit)
    # Leave room for rounding between physical pixels and the downscaled planning frame.
    if identity and left + 4 <= point[0] < right - 4 and top + 4 <= point[1] < bottom - 4:
        return hit, identity, box
    return None


def scroll_anchor(
    focus: Any, windows: Callable[[], Any], stopped: Callable[[], bool],
) -> tuple[tuple[float, float], Callable[[Any], bool]] | None:
    """Choose a visible page point and re-check the same document and hit before a wheel event."""
    def eligible(current: Any) -> bool:
        return (not stopped() and not current.secure and current.pid == focus.pid and current.window == focus.window
                and not getattr(current, "editable", False) and getattr(current, "role", "") not in {"Edit", "ComboBox"})

    try:
        if not focus.window or not focus.pid or not eligible(focus):
            return None
        api = windows()
        docs = _documents(api, focus, stopped)
        if len(docs) != 1 or not docs[0].identity or not results.valid_link(docs[0].url):
            return None
        doc = docs[0]
        left, top, right, bottom = doc.bounds
        if right - left < 32 or bottom - top < 32:
            return None
        for x, y in ((0.5, 0.5), (0.36, 0.62), (0.45, 0.36), (0.62, 0.58)):
            if stopped():
                return None
            point = round(left + (right - left) * x), round(top + (bottom - top) * y)
            hit = _scroll_hit(api, doc, point, focus.pid, stopped)
            if hit:
                break
        else:
            return None
    except Exception:
        return None

    def verify(current: Any) -> bool:
        try:
            if not eligible(current) or not _same_document(api, doc, current, stopped):
                return False
            observed = _scroll_hit(api, doc, point, current.pid, stopped)
            return bool(observed and observed[1:] == hit[1:]
                        and api.CompareElements(observed[0], hit[0]) and not stopped())
        except Exception:
            return False

    return (point, verify) if verify(focus) else None


def _hit(api: Any, link: Any, point: tuple[int, int], pid: int) -> bool:
    node = api.ElementFromPoint(_native_point(*point))
    for _ in range(5):
        if not _accessible(node, pid):
            return False
        if api.CompareElements(node, link):
            return True
        if node.CurrentControlType not in (50006, 50020, 50026) or node.CurrentAriaRole in _EXCLUDED:
            return False
        node = api.ControlViewWalker.GetParentElement(node)
    return False


def document_focused(focus: Any, windows: Callable[[], Any], stopped: Callable[[], bool]) -> bool:
    """Verify actual keyboard focus on the document itself or a visible link in its body."""
    try:
        kind = {"Control": _LINK, "Document": _DOCUMENT}.get(focus.role)
        if (not kind or stopped() or focus.secure or focus.editable or not focus.element
                or not focus.pid or not focus.window):
            return False
        api = windows()

        def selected(element: Any) -> bool:
            return (_accessible(element, focus.pid) and element.CurrentHasKeyboardFocus
                    and element.CurrentControlType == kind and tuple(element.GetRuntimeId()) == focus.element)

        node = api.GetFocusedElement()
        if not selected(node):
            return False
        docs = _documents(api, focus, stopped)
        if len(docs) != 1 or not docs[0].identity or not results.valid_link(docs[0].url) or stopped():
            return False
        doc = docs[0]
        if kind == _DOCUMENT:
            if not api.CompareElements(doc.element, node) or doc.identity != focus.element:
                return False
        else:
            parent = api.ControlViewWalker.GetParentElement(node)
            if (node.CurrentAriaRole not in _LINK_ROLES or not _inside_body(api, doc, parent, focus.pid, stopped)
                    or _writable(node) or not results.valid_link(_url(node))):
                return False
            left, top, right, bottom = _bounds(node)
            point = (left + right) // 2, (top + bottom) // 2
            x0, y0, x1, y1 = doc.bounds
            if (not (x0 <= point[0] < x1 and y0 <= point[1] < y1)
                    or not _hit(api, node, point, focus.pid)):
                return False
        current = api.GetFocusedElement()
        return bool(selected(current) and api.CompareElements(node, current) and not stopped())
    except Exception:
        return False


def _pager(
    api: Any, doc: _Document, link: Any, pid: int, stopped: Callable[[], bool],
) -> _Target | None:
    if (link.CurrentControlType != _LINK or not _accessible(link, pid, offscreen=True)
            or link.CurrentAriaRole not in _LINK_ROLES):
        return None
    name = link.CurrentName or ""
    if len(name) > 40 or not re.search(r"\d|页|next|prev|page", name, re.I):
        return None
    if _ancestry(api, link, doc.element, pid, stopped, paging=True) is None or stopped():
        return None
    destination = _url(link)
    label = results.page_label(name, doc.url, destination)
    if not label:
        return None
    if link.CurrentIsOffscreen:
        # The caller may use this destination as page evidence. Never hit-test or click a hidden item.
        return label, destination, _NO_BOX, (0, 0)
    left, top, right, bottom = box = _bounds(link)
    point = (left + right) // 2, (top + bottom) // 2
    x0, y0, x1, y1 = doc.bounds
    if (bottom <= y0 or top >= y1) and x0 <= point[0] < x1:
        # Some providers expose a rectangle below the viewport without marking it offscreen.
        return label, destination, _NO_BOX, (0, 0)
    if (right - left < 4 or bottom - top < 4 or not (x0 <= point[0] < x1 and y0 <= point[1] < y1)
            or stopped() or not _hit(api, link, point, pid)):
        return None
    return label, destination, box, point


def _target(
    api: Any, doc: _Document, link: Any, pid: int, stopped: Callable[[], bool],
) -> _Target | None:
    if link.CurrentControlType != _LINK or link.CurrentIsOffscreen:
        return None
    heading = _ancestry(api, link, doc.element, pid, stopped)
    if heading is None:
        return None
    # Some engines wrap the anchor in a heading, others put the heading inside the anchor.
    child = None if heading else link.FindFirst(4, api.CreatePropertyCondition(30101, "heading"))
    if not heading and not child:
        return None
    left, top, right, bottom = box = _bounds(link)
    x0, y0, x1, y1 = doc.bounds
    if left >= x0 + (x1 - x0) * 0.52 or right <= x0 or top >= y1 or bottom <= y0:
        return None
    if child:
        if not _accessible(child, pid):
            raise ValueError("Unavailable heading")
        l, t, r, b = _bounds(child)
        left, top, right, bottom = max(l, left), max(t, top), min(r, right), min(b, bottom)
    if right - left < 4 or bottom - top < 4:
        raise ValueError("Unavailable click area")
    if not _accessible(link, pid) or link.CurrentAriaRole not in _LINK_ROLES:
        raise ValueError("Unsafe result")
    title = " ".join((link.CurrentName or "").split())
    url = _url(link)
    if doc.url and results.page_label(title, doc.url, url):
        return None
    point = (left + right) // 2, (top + bottom) // 2
    if (not title or not results.valid_link(url) or not (x0 <= point[0] < x1 and y0 <= point[1] < y1)
            or stopped() or not _hit(api, link, point, pid)):
        # Never silently renumber the remaining results when a visible row cannot be verified.
        raise ValueError("Unverified result")
    return title, url, box, point


def read_page(focus: Any, windows: Callable[[], Any], stopped: Callable[[], bool]) -> results.ResultPage | None:
    """Bind links to one live top-level browser document, returning no partial result on a failed walk."""
    if focus.secure or not focus.pid or not focus.window or stopped():
        return None
    try:
        api = windows()
        docs = _documents(api, focus, stopped)
        if not any(results.search_page(item.url, item.title) for item in docs):
            return None
    except Exception:
        return None
    if len(docs) != 1 or not docs[0].identity:
        return results.ResultPage(())
    doc = docs[0]

    def live(current: Any) -> _Document | None:
        if stopped() or current.secure or current.pid != focus.pid or current.window != focus.window:
            return None
        pages = _documents(api, current, stopped)
        return pages[0] if len(pages) == 1 and not stopped() else None

    def same_page(current: Any) -> bool:
        try:
            return (not stopped() and not current.secure and current.pid == focus.pid and current.window == focus.window
                    and _same_document(api, doc, current, stopped))
        except Exception:
            return False

    def candidate(link: Any, paging: bool, expired: Callable[[], bool]) -> results.Candidate | None:
        inspect = _pager if paging else _target
        target = inspect(api, doc, link, focus.pid, expired)
        if target is None:
            return None
        title, url, box, point = target
        identity = tuple(link.GetRuntimeId())
        if not identity:
            raise ValueError("Missing UIA identity")

        def verify(current: Any) -> bool:
            if box == _NO_BOX or not same_page(current):
                return False
            try:
                return (tuple(link.GetRuntimeId()) == identity
                        and inspect(api, doc, link, focus.pid, stopped) == target and not stopped())
            except Exception:
                return False

        def navigated(current: Any) -> bool:
            try:
                page = live(current)
                if not page or not page.identity or not results.valid_link(page.url):
                    return False
                if paging:
                    if (not results.page_changed(doc.url, page.url)
                            or results.page_number(page.url) != results.page_number(url)):
                        return False
                    if page.identity == doc.identity:
                        # A single-page app may update history before replacing
                        # its results. Do not accept the old attached pager.
                        for node in _find(api, page.element, _LINK, 192, stopped):
                            if (tuple(node.GetRuntimeId()) == identity and _accessible(node, focus.pid)
                                    and _bounds(node) == box and _url(node) == url):
                                return False
                    return not stopped()
                if results.search_page(page.url, page.title):
                    return False
                if doc.url:
                    return page.url.split("#", 1)[0] != doc.url.split("#", 1)[0]
                return page.identity != doc.identity
            except Exception:
                return False

        return results.Candidate(title, box, point, verify, navigated, destination=url if paging else "")

    def collect(paging: bool) -> tuple[results.Candidate, ...]:
        deadline = time.monotonic() + 1.2

        def expired() -> bool:
            return stopped() or time.monotonic() > deadline

        try:
            links = _find(api, doc.element, _LINK, 512 if paging else 192, expired, offscreen=paging)
            matches = []
            for link in links:
                item = candidate(link, paging, expired)
                if item is not None:
                    matches.append(item)
            return () if expired() else tuple(matches)
        except Exception:
            return ()

    current = results.page_number(doc.url)
    pages = collect(True) if current else ()
    links = collect(False)
    # The page address can authorize navigation without a click. Recheck the tab after the walk.
    if not same_page(focus):
        return results.ResultPage(())
    return results.ResultPage(links, pages=pages, current=current, url=doc.url)
