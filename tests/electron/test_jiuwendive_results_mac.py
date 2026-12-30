# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""A synthetic Safari accessibility tree. Never read real windows, fields or the screen."""

from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest

from jiuwenswarm.channels.desktop.electron import jiuwendive_results as results
from jiuwenswarm.channels.desktop.electron import jiuwendive_results_mac as mac


SOURCE = "https://www.baidu.com/s?wd=demo"
SECOND = SOURCE + "&pn=10"


@pytest.fixture
def tree(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    hits = {}
    stop = False

    def node(role, parent, bounds, title="", url="", **attrs):
        control = SimpleNamespace(bounds=bounds, data=dict(AXRole=role, AXURL=url, AXTitle=title,
                                                           AXParent=parent, AXChildren=[], **attrs))
        if parent:
            parent.data["AXChildren"].append(control)
        return control

    def attr(item, key):
        assert key not in {"AXValue", "AXSelectedText", "AXText"}, "never inspect text fields"
        return item.data.get(key)

    def hit(_, x, y, out):
        target = hits.get((x, y))
        return (0, target) if target else (1, None)

    api = SimpleNamespace(AXUIElementCreateSystemWide=object, AXUIElementCopyElementAtPosition=hit)
    monkeypatch.setitem(sys.modules, "ApplicationServices", api)
    monkeypatch.setattr(mac, "_ax", attr)
    monkeypatch.setattr(mac, "_ax_bounds", lambda el: el.bounds)
    monkeypatch.setattr(mac, "_same_ax", lambda a, b: a is b and a is not None)
    window = node("AXWindow", None, (0, 0, 1000, 800))
    toolbar = node("AXToolbar", window, (0, 0, 1000, 90))
    node("AXSecureTextField", toolbar, (10, 20, 600, 60))
    container = node("AXScrollArea", window, (0, 100, 1000, 800))
    doc = node("AXWebArea", container, (0, 100, 1000, 1700), url=SOURCE, AXWindow=window)
    focus = SimpleNamespace(window=window, pid=29, secure=False, editable=False, element=doc, role="AXWebArea")
    focus.same_window = lambda other: other.pid == 29 and other.window is window

    def heading(y, title, *, parent=doc, x=80, url="https://example.org/doc"):
        row = node("AXHeading", parent, (x, y, x + 410, y + 34))
        link = node("AXLink", row, (x, y, x + 400, y + 30), title, url)
        text = node("AXStaticText", link, (x, y, x + 140, y + 30))
        hits[x + 70, y + 15] = text
        return link

    group = node("AXGroup", doc, (10, 120, 610, 470))
    first = heading(200, "华为开发者联盟", parent=group)
    second = node("AXLink", doc, (80, 310, 310, 340), "第二条标题", "https://example.org/2")
    hits[195, 325] = node("AXHeading", second, second.bounds)
    heading(400, "侧栏", x=630)
    heading(810, "屏幕之外")
    node("AXLink", doc, (70, 365, 465, 390), "正文里的链接", "https://example.org/body")
    for role in ("AXWebArea", "AXTextField", "AXToolbar", "AXMenu", "AXAside"):
        heading(430, "不应入选", parent=node(role, doc, (10, 420, 580, 500)))
    heading(460, "隐藏节点", parent=node("AXGroup", doc, (10, 420, 580, 500), AXHidden=True))
    nav = node("AXNavigation", doc, (0, 700, 900, 780))
    nxt = node("AXLink", nav, (220, 710, 320, 740), "下一页 >", SECOND)
    hits[270, 725] = node("AXStaticText", nxt, nxt.bounds)
    node("AXLink", nav, (330, 710, 350, 740), "3", "https://www.baidu.com/s?wd=another&pn=20")
    node("AXLink", nav, (360, 710, 490, 740), "上一页", SECOND)
    stopped = lambda: stop
    read = lambda: mac.read_page(focus, None, stopped)
    return SimpleNamespace(**locals())


def test_primary_visible_headings_and_navigation_are_independent(tree: SimpleNamespace) -> None:
    page = tree.read()
    assert page.current == 1 and page.url == SOURCE and len(page.links) == 2
    first, second = sorted(page.links, key=lambda item: item.point[1])
    assert first.title == "华为开发者联盟" and first.point == (150, 215)
    assert second.title == "第二条标题" and second.verify(tree.focus) and first.verify(tree.focus)
    more, = page.pages
    assert more.title == "next" and more.destination == SECOND and more.verify(tree.focus)
    assert not first.navigated(tree.focus)
    tree.doc.data["AXURL"] = "https://example.org/doc"
    assert first.navigated(tree.focus) and not first.verify(tree.focus)
    assert not more.navigated(tree.focus) and tree.read() is None


@pytest.mark.parametrize("fault", [
    "link", "window", "overlay", "secure", "moved", "different_title", "text_moved", "typing", "loading",
    "different_doc", "disabled", "pid", "foreign_link", "stale_source", "protected", "covered",
])
def test_original_hit_must_survive_hover_and_target_validation(tree: SimpleNamespace, fault: str) -> None:
    first, _ = results.choose(tree.read(), results.browser.ResultRequest(index=1))
    assert first.verify(tree.focus)
    if fault == "link":
        tree.first.data["AXURL"] = "https://example.org/other"
    elif fault == "window":
        tree.focus.window = object()
    elif fault == "overlay":
        tree.hits[first.point] = tree.toolbar
    elif fault == "secure":
        tree.focus.secure = True
    elif fault == "moved":
        tree.first.bounds = (80, 211, 480, 241)
    elif fault == "different_title":
        tree.first.data["AXTitle"] = "另一个结果"
    elif fault == "text_moved":
        tree.hits[first.point].bounds = (80, 201, 220, 231)
    elif fault == "typing":
        tree.group.data["AXEditable"] = True
    elif fault == "loading":
        tree.doc.data["AXLoading"] = True
    elif fault == "different_doc":
        tree.doc.data["AXWindow"] = object()
    elif fault == "disabled":
        tree.first.data["AXEnabled"] = 0
    elif fault == "pid":
        tree.focus.pid = 123
    elif fault == "foreign_link":
        tree.hits[first.point] = tree.second
    elif fault == "stale_source":
        tree.doc.data["AXURL"] = SECOND
    elif fault == "protected":
        tree.group.data["AXProtectedContent"] = True
    else:
        del tree.hits[first.point]
    assert not first.verify(tree.focus)


def test_url_only_history_update_and_scrolled_stale_content_do_not_confirm_a_page(tree: SimpleNamespace) -> None:
    more, = tree.read().pages
    tree.doc.data["AXURL"] = SECOND
    assert not more.navigated(tree.focus)
    del tree.hits[more.point]
    tree.doc.bounds = (0, -800, 1000, 800)
    assert not more.navigated(tree.focus)
    tree.doc.bounds = (0, 100, 1000, 1700)
    assert more.navigated(tree.focus)
    tree.doc.data["AXURL"] = SOURCE + "&pn=20"
    assert not more.navigated(tree.focus)


def test_fixed_search_bar_hides_scrolled_title_without_including_sidebar(tree: SimpleNamespace) -> None:
    tree.doc.bounds = (0, -800, 1000, 800)
    tree.heading(110, "在固定栏下方")
    tree.hits[150, 125] = tree.node("AXGroup", tree.doc, (0, 100, 1000, 170))
    page = tree.read()
    assert len(page.links) == 2
    assert results.choose(page, results.browser.ResultRequest(index=1))[0].title == "华为开发者联盟"


@pytest.mark.parametrize("fault", ["protected", "second_window", "secure", "frame", "swapped", "removed"])
def test_wheel_rechecks_the_actual_document_under_the_mouse(tree: SimpleNamespace, fault: str) -> None:
    tree.doc.data["AXURL"] = "https://example.org/long-article"
    point = (380, 100 + 700 * 0.55)
    tree.hits[point] = tree.group
    target, verify = mac.scroll_anchor(tree.focus, None, tree.stopped)
    assert target == point and verify(tree.focus)
    if fault == "protected":
        tree.group.data["AXProtectedContent"] = True
    elif fault == "second_window":
        tree.focus.window = object()
    elif fault == "secure":
        tree.focus.secure = True
    elif fault == "frame":
        tree.hits[point] = tree.node("AXWebArea", tree.doc, tree.doc.bounds, AXWindow=tree.window)
    elif fault == "swapped":
        tree.doc.data["AXURL"] = SOURCE
    else:
        del tree.hits[point]
    assert not verify(tree.focus)


def test_keyboard_focus_can_belong_to_a_result_group_not_a_form_or_chrome(tree: SimpleNamespace) -> None:
    for item in [tree.doc, tree.group, tree.first]:
        tree.focus.element = item
        assert mac.document_focused(tree.focus, None, tree.stopped)
    for item in [tree.toolbar, tree.node("AXTextField", tree.doc, tree.first.bounds)]:
        tree.focus.element = item
        assert not mac.document_focused(tree.focus, None, tree.stopped)


def test_unreadable_or_incomplete_trees_never_produce_partial_numbering(tree: SimpleNamespace) -> None:
    tree.doc.data["AXLoading"] = True
    assert tree.read().links == ()
    tree.doc.data["AXLoading"] = False
    tree.doc.data["AXChildren"].extend([tree.first] * 1201)
    assert tree.read().links == ()
    assert mac.read_page(tree.focus, None, lambda: True) is None
    tree.node("AXWebArea", tree.container, tree.doc.bounds, url=SOURCE)
    assert tree.read() is None
