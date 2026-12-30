# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Simulate Windows browser search documents without a native window or desktop input."""

from __future__ import annotations

from copy import copy
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from jiuwenswarm.channels.desktop.electron import jiuwendive_results as results
from jiuwenswarm.channels.desktop.electron import jiuwendive_results_win as win
from jiuwenswarm.channels.desktop.electron.jiuwendive_browser import result_request


@pytest.fixture
def ui(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    reads = []
    hits = {}

    def node(
        kind: int, parent: SimpleNamespace | None = None, role: str = "", title: str = "", url: str = "",
        box: tuple[int, int, int, int] = (-1400, 0, -200, 900),
    ) -> SimpleNamespace:
        left, top, right, bottom = box
        item = SimpleNamespace(
            CurrentProcessId=32, CurrentControlType=kind, CurrentAriaRole=role, CurrentAutomationId="",
            CurrentIsPassword=False, CurrentIsEnabled=True, CurrentIsOffscreen=False, CurrentName=title,
            CurrentBoundingRectangle=SimpleNamespace(left=left, top=top, right=right, bottom=bottom),
            props={30093: url}, parent=parent, children=[],
        )
        if parent:
            parent.children.append(item)

        def get(key: int) -> object:
            reads.append((item, key))
            return item.props.get(key)

        def descendants():
            for child in item.children:
                yield child
                yield from child.descendants()

        def find(scope: int, condition: tuple) -> SimpleNamespace:
            assert scope == 4
            visible = condition[0] != 30003
            if visible:
                condition, check = condition
                assert check == (30022, False)
            assert condition[0] == 30003
            found = [child for child in descendants() if child.CurrentControlType == condition[1]
                     and (not visible or not child.CurrentIsOffscreen)]
            return SimpleNamespace(Length=len(found), GetElement=found.__getitem__)

        item.GetCurrentPropertyValue = get
        item.GetRuntimeId = lambda: (32, id(item))
        item.descendants = descendants
        item.FindAll = find
        item.FindFirst = lambda scope, condition: next(
            (child for child in descendants() if condition == (30101, child.CurrentAriaRole)), None,
        )
        return item

    root = node(50032)
    doc = node(50030, root, "document", "华为开发者联盟_百度搜索", "https://www.baidu.com/s?wd=demo")
    group = node(50026, doc, "main")
    heading = node(50026, group, "heading")
    first = node(50005, heading, "link", "华为开发者联盟", "https://example.org/1", (-1200, 128, -960, 156))
    second = node(50005, group, "link", "开发者论坛", "https://example.org/2", (-1200, 318, -920, 344))
    hits[-1080, 142] = node(50020, first)
    hits[-1060, 331] = node(50020, second, "heading")
    api = SimpleNamespace(
        CreateAndCondition=lambda left, right: (left, right), CreatePropertyCondition=lambda key, value: (key, value),
        ElementFromHandle=Mock(return_value=root), ElementFromPoint=lambda point: hits.get(point),
        ControlViewWalker=SimpleNamespace(GetParentElement=lambda item: item.parent), CompareElements=lambda a, b: a is b,
    )
    monkeypatch.setattr(win, "_native_point", lambda x, y: (x, y))
    focus = SimpleNamespace(pid=32, window=901, secure=False)
    state = SimpleNamespace(
        node=node, root=root, doc=doc, first=first, second=second, heading=heading, group=group,
        api=api, focus=focus, hits=hits, reads=reads, stopped=False,
    )
    state.read = lambda: win.read_page(focus, lambda: api, lambda: state.stopped)
    return state


def test_only_visible_main_column_heading_links_are_numbered(ui: SimpleNamespace) -> None:
    form = ui.node(50004, ui.doc, "textbox")
    ui.node(50005, ui.group, "link", "摘要")
    ui.node(50005, ui.heading, "link", "视口外").CurrentIsOffscreen = True
    ui.node(50005, ui.heading, "link", "右侧栏", box=(-520, 152, -240, 189))
    for role in ("navigation", "toolbar", "complementary", "banner"):
        region = ui.node(50026, ui.doc, role)
        ui.node(50005, ui.node(50026, region, "heading"), "link", "旁栏")
    embedded = ui.node(50030, ui.doc, "document")
    ui.node(50005, ui.node(50026, embedded, "heading"), "link", "内嵌页面")
    links = ui.read().links
    assert [(item.title, item.point) for item in links] == [
        ("华为开发者联盟", (-1080, 142)), ("开发者论坛", (-1060, 331)),
    ]
    assert all(item.verify(ui.focus) and not item.navigated(ui.focus) for item in links)
    assert not any(item is form for item, _ in ui.reads)
    assert all(item.CurrentControlType in (50030, 50005) for item, key in ui.reads if key in (30045, 30093))


@pytest.mark.parametrize(("speech", "target"), [
    ("打开第一个", "华为开发者联盟"), ("打开第二条搜索结果", "开发者论坛"), ("点开华为开发者联盟", "华为开发者联盟"),
])
def test_spoken_selection_uses_screen_order_in_the_windows_route(
    ui: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, speech: str, target: str,
) -> None:
    monkeypatch.setattr(results, "sys", SimpleNamespace(platform="win32"))
    ui.group.children.reverse()
    page = results.read_page(ui.focus, lambda: ui.api, lambda: False)
    chosen, error = results.choose(page, result_request(speech))
    assert not error and chosen.title == target and chosen.verify(ui.focus)


def test_document_name_and_native_heading_level_can_replace_missing_metadata(ui: SimpleNamespace) -> None:
    ui.doc.props.clear()
    ui.heading.CurrentAriaRole = ""
    ui.heading.props[30173] = 80053
    ui.first.props = {30045: "https://example.org/1"}
    assert ui.read().links[0].verify(ui.focus)
    ui.doc.CurrentName = "华为开发者联盟"
    assert ui.read() is None


@pytest.mark.parametrize("fault", ["foreign", "password", "unsupported", "untrusted", "nested", "stop", "form"])
def test_untrusted_document_is_never_a_search_page(ui: SimpleNamespace, fault: str) -> None:
    if fault == "foreign":
        ui.root.CurrentProcessId += 1
    elif fault == "password":
        ui.doc.CurrentIsPassword = True
    elif fault == "unsupported":
        ui.doc.props[30093] = "https://example.org/"
    elif fault == "untrusted":
        ui.doc.props[30093] = "https://www.baidu.com.example.org/s?wd=demo"
    elif fault == "nested":
        ui.doc.parent = ui.node(50032)
    elif fault == "form":
        ui.doc.CurrentAriaRole = "textbox"
    else:
        ui.stopped = True
    assert ui.read() is None
    if fault not in {"unsupported", "untrusted"}:
        assert not ui.reads


@pytest.mark.parametrize("fault", [
    "covered", "disabled", "password", "foreign", "missing", "script", "credentials", "private", "stale", "multiple",
    "detached", "container", "heading", "partial", "role", "identity",
])
def test_unverifiable_first_row_never_promotes_the_next_result(ui: SimpleNamespace, fault: str) -> None:
    urls = {
        "missing": "", "script": "javascript:void(0)", "credentials": "https://user@example.org/",
        "private": "http://127.0.0.1/",
    }
    if fault in urls:
        ui.first.props[30093] = urls[fault]
    elif fault == "covered":
        ui.hits[-1080, 142] = ui.node(50000, ui.root)
    elif fault == "disabled":
        ui.first.CurrentIsEnabled = False
    elif fault == "password":
        ui.first.CurrentIsPassword = True
    elif fault == "foreign":
        ui.first.CurrentProcessId = 45
    elif fault == "stale":
        ui.api.ElementFromPoint = Mock(side_effect=OSError("element unavailable"))
    elif fault == "multiple":
        ui.node(50030, ui.root, "document", "Other tab")
    elif fault == "detached":
        ui.heading.parent = None
    elif fault == "container":
        ui.heading.CurrentIsPassword = True
    elif fault == "heading":
        ui.hits[-1060, 331].CurrentIsOffscreen = True
    elif fault == "partial":
        ui.root.CurrentBoundingRectangle.top = 145
    elif fault == "role":
        ui.first.CurrentAriaRole = "textbox"
    elif fault == "identity":
        ui.first.GetRuntimeId = tuple
    assert ui.read().links == ()
    if fault in {"password", "role", "foreign"}:
        assert not any(node is ui.first and key in (30045, 30093) for node, key in ui.reads)


@pytest.mark.parametrize("fault", [
    "replaced", "hover", "moved", "renamed", "rewrite", "window", "secure", "process", "cancel", "hidden", "page",
    "identity", "document",
])
def test_hover_requires_the_same_document_element_and_destination(ui: SimpleNamespace, fault: str) -> None:
    item = ui.read().links[0]
    current = copy(ui.focus)
    if fault == "replaced":
        ui.hits[-1080, 142] = copy(ui.first)
    elif fault == "hover":
        ui.hits[-1080, 142] = ui.node(50000, ui.first)
    elif fault == "moved":
        ui.first.CurrentBoundingRectangle.top += 1
    elif fault == "renamed":
        ui.first.CurrentName = "另一个网站"
    elif fault == "rewrite":
        ui.first.props[30093] = "https://example.org/different"
    elif fault == "window":
        current.window += 1
    elif fault == "secure":
        current.secure = True
    elif fault == "process":
        current.pid += 1
    elif fault == "cancel":
        ui.stopped = True
    elif fault == "hidden":
        ui.group.CurrentIsOffscreen = True
    elif fault == "page":
        ui.doc.CurrentIsOffscreen = True
        ui.node(50030, ui.root, "document", ui.doc.CurrentName, ui.doc.props[30093])
    elif fault == "identity":
        ui.first.GetRuntimeId = lambda: (32, -1)
    elif fault == "document":
        ui.doc.GetRuntimeId = lambda: (32, -1)
    assert not item.verify(current)
    assert not item.navigated(current)


def test_navigation_requires_live_document_evidence_not_hover(ui: SimpleNamespace) -> None:
    item = ui.read().links[0]
    ui.doc.CurrentName = "另一个标题"
    ui.doc.props[30093] += "#hover"
    assert not item.navigated(ui.focus)
    ui.doc.props[30093] = "https://www.baidu.com/s?wd=other"
    assert not item.navigated(ui.focus)
    ui.doc.props[30093] = "about:blank"
    assert not item.navigated(ui.focus)
    ui.doc.props[30093] = "https://example.org/1"
    assert item.navigated(ui.focus) and not item.verify(ui.focus)
    ui.api.ElementFromHandle.side_effect = OSError("window gone")
    assert not item.navigated(ui.focus)


def test_walk_deadline_drops_partial_results_without_expiring_existing_guards(
    ui: SimpleNamespace, monkeypatch: pytest.MonkeyPatch,
) -> None:
    item = ui.read().links[0]
    clock = Mock(side_effect=[0.0, 3.0, 4.0, 7.0])
    monkeypatch.setattr(win, "time", SimpleNamespace(monotonic=clock))
    assert ui.read().links == ()
    assert item.verify(ui.focus)


def test_nested_heading_is_hit_at_its_own_position_and_drift_cancels_the_click(ui: SimpleNamespace) -> None:
    heading = ui.hits.pop((-1060, 331))
    heading.CurrentBoundingRectangle.right = -1060
    ui.hits[-1130, 331] = heading
    item = ui.read().links[1]
    assert item.point == (-1130, 331) and item.verify(ui.focus)
    heading.CurrentBoundingRectangle.right += 12
    assert not item.verify(ui.focus)


def test_name_only_source_requires_new_document_identity_to_confirm_navigation(ui: SimpleNamespace) -> None:
    ui.doc.props.clear()
    item = ui.read().links[0]
    ui.doc.props[30093] = "https://example.org/1"
    assert not item.navigated(ui.focus)
    ui.doc.CurrentIsOffscreen = True
    ui.node(50030, ui.root, "document", "打开的网站", "https://example.org/1")
    assert item.navigated(ui.focus)


@pytest.fixture
def pager(ui: SimpleNamespace) -> SimpleNamespace:
    base = "https://www.baidu.com/s?wd=demo&pn="
    ui.doc.props[30093] = base + "10"
    bar = ui.node(50026, ui.doc, "navigation")
    ui.previous = ui.node(50005, bar, "link", "上一页", base + "0", (-1200, 712, -1120, 740))
    ui.next = ui.node(50005, bar, "link", "下一页 >", base + "20", (-720, 712, -640, 740))
    ui.fourth = ui.node(50005, bar, "link", "4", base + "30", (-800, 910, -770, 940))
    ui.fourth.CurrentIsOffscreen = True
    ui.hits[-1160, 726] = ui.previous
    ui.hits[-680, 726] = ui.node(50020, ui.next)
    return ui


def test_baidu_paging_links_keep_their_own_rank_and_offscreen_evidence(pager: SimpleNamespace) -> None:
    page = pager.read()
    assert page.current == 2 and page.url == pager.doc.props[30093]
    assert [row.title for row in page.links] == ["华为开发者联盟", "开发者论坛"]
    assert [item.title for item in page.pages] == ["previous", "next", "4"]
    previous, following, hidden = page.pages
    assert previous.verify(pager.focus) and following.verify(pager.focus)
    assert following.destination == pager.next.props[30093] and hidden.destination == pager.fourth.props[30093]
    assert following.destination not in repr(following) and page.url not in repr(page)
    assert not hidden.verify(pager.focus) and hidden.bounds == (0, 0, 0, 0)
    assert not following.navigated(pager.focus)
    pager.doc.props[30093] = following.destination
    assert not following.navigated(pager.focus)
    pager.next.parent.children.remove(pager.next)
    assert following.navigated(pager.focus) and not following.verify(pager.focus)
    assert not previous.navigated(pager.focus) and not page.links[0].navigated(pager.focus)


@pytest.mark.parametrize("fault", [
    "different-query", "wrong-page", "different-domain", "blank", "scheme", "covered", "foreign", "frame", "form",
    "role", "password", "credentials",
])
def test_paging_ignores_unverified_or_misleading_links(pager: SimpleNamespace, fault: str) -> None:
    rewrite = {
        "different-query": "https://www.baidu.com/s?wd=other&pn=20",
        "wrong-page": "https://www.baidu.com/s?wd=demo&pn=40",
        "different-domain": "https://www.baidu.com.example.org/s?wd=demo&pn=20",
        "blank": "", "scheme": "javascript:void(0)", "credentials": "https://user@www.baidu.com/s?wd=demo&pn=20",
    }
    if fault in rewrite:
        pager.next.props[30093] = rewrite[fault]
    elif fault == "covered":
        pager.hits[-680, 726] = pager.root
    elif fault == "foreign":
        pager.next.CurrentProcessId += 1
    elif fault == "frame":
        pager.next.parent = pager.node(50030, pager.doc, "document")
    elif fault == "form":
        pager.next.parent = pager.node(50004, pager.doc, "textbox")
    elif fault == "role":
        pager.next.CurrentAriaRole = "searchbox"
    elif fault == "password":
        pager.next.CurrentIsPassword = True
    assert [item.title for item in pager.read().pages] == ["previous", "4"]
    if fault in {"password", "role", "form", "frame", "foreign"}:
        assert not any(node is pager.next and key in (30045, 30093) for node, key in pager.reads)


def test_visible_number_in_a_heading_is_only_a_pagination_target(pager: SimpleNamespace) -> None:
    pager.fourth.parent = pager.heading
    pager.fourth.CurrentIsOffscreen = False
    pager.fourth.CurrentName = "第４页"
    pager.fourth.CurrentBoundingRectangle.top = 712
    pager.fourth.CurrentBoundingRectangle.bottom = 740
    pager.hits[-785, 726] = pager.fourth
    page = pager.read()
    assert len(page.links) == 2
    assert page.pages[-1].title == "4" and page.pages[-1].verify(pager.focus)
    pager.fourth.props[30093] = pager.next.props[30093]
    assert not page.pages[-1].verify(pager.focus)


def test_paging_rechecks_target_after_hover_and_never_infers_a_missing_source(pager: SimpleNamespace) -> None:
    following = pager.read().pages[1]
    pager.hits[-680, 726] = pager.previous
    assert not following.verify(pager.focus)
    pager.doc.props.clear()
    page = pager.read()
    assert page.current == 0 and not page.pages and not page.url


def test_below_viewport_pager_without_offscreen_flag_is_never_hit_tested(pager: SimpleNamespace) -> None:
    pager.fourth.CurrentIsOffscreen = False
    pager.api.ElementFromPoint = Mock(side_effect=pager.hits.get)
    hidden = pager.read().pages[-1]
    assert hidden.title == "4" and hidden.destination == pager.fourth.props[30093]
    assert hidden.point == (0, 0) and not hidden.verify(pager.focus)
    assert all(call.args[0] != (-785, 925) for call in pager.api.ElementFromPoint.call_args_list)


def test_tab_change_during_enumeration_also_discards_the_address(pager: SimpleNamespace) -> None:
    def hit(point: tuple[int, int]) -> SimpleNamespace:
        pager.doc.props[30093] = "https://www.baidu.com/s?wd=other"
        return pager.hits[point]

    pager.api.ElementFromPoint = hit
    assert pager.read() == results.ResultPage(())


@pytest.fixture
def article(ui: SimpleNamespace) -> SimpleNamespace:
    ui.focus.role = "Document"
    ui.focus.editable = False
    ui.doc.CurrentName = "技术文档"
    ui.doc.props[30093] = "https://example.org/docs"
    ui.doc.CurrentBoundingRectangle.top = 100
    ui.root.CurrentBoundingRectangle.bottom = 800
    ui.body = ui.node(50020, ui.group, "text")
    ui.api.ElementFromPoint = Mock(return_value=ui.body)
    ui.anchor = lambda: win.scroll_anchor(ui.focus, lambda: ui.api, lambda: ui.stopped)
    return ui


def test_ordinary_web_page_scroll_uses_the_clipped_viewport_and_reads_no_body_values(
    article: SimpleNamespace, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(results, "sys", SimpleNamespace(platform="win32"))
    point, verify = results.scroll_anchor(article.focus, lambda: article.api, lambda: False)
    assert point == (-800, 450) and verify(article.focus)
    assert all(call.args[0] == point for call in article.api.ElementFromPoint.call_args_list)
    assert all(node is article.doc for node, key in article.reads if key in {30045, 30093})
    article.api.ElementFromPoint.return_value = article.doc
    assert not verify(article.focus)
    assert article.anchor()[1](article.focus)


def test_scroll_uses_an_alternate_safe_point_when_the_center_is_an_edit(article: SimpleNamespace) -> None:
    field = article.node(50004, article.doc, "textbox")
    article.api.ElementFromPoint.side_effect = lambda point: field if point == (-800, 450) else article.body
    point, verify = article.anchor()
    assert point != (-800, 450) and verify(article.focus)
    assert not any(node is field for node, key in article.reads)


@pytest.mark.parametrize("fault", [
    "overlay", "foreign", "password", "edit", "combo", "dialog", "toolbar", "nested", "side", "scrollable",
    "writable", "covered", "missing", "ambiguous", "invalid-url", "missing-url", "hidden", "offscreen", "error",
    "stopped", "secure", "focus-field", "focus-editable", "editor", "edge",
])
def test_wheel_guard_rejects_unsafe_hits_before_moving_and_after_hover(article: SimpleNamespace, fault: str) -> None:
    _, verify = article.anchor()
    if fault == "overlay":
        article.body.parent = article.node(50032, article.root)
    elif fault == "foreign":
        article.body.CurrentProcessId += 1
    elif fault == "password":
        article.group.CurrentIsPassword = True
    elif fault == "edit":
        article.body.CurrentControlType = 50004
    elif fault == "combo":
        article.group.CurrentControlType = 50003
    elif fault in {"dialog", "toolbar"}:
        article.group.CurrentAriaRole = fault
    elif fault == "nested":
        article.group.parent = article.node(50030, article.doc, "document")
    elif fault == "side":
        article.group.CurrentAutomationId = "content_right"
    elif fault == "scrollable":
        article.group.props[30058] = True
    elif fault == "writable":
        article.group.props.update({30043: True, 30046: False})
    elif fault == "covered":
        article.api.ElementFromPoint.return_value = article.node(50026, article.root)
    elif fault == "missing":
        article.api.ElementFromPoint.return_value = None
    elif fault == "ambiguous":
        article.node(50030, article.root, "document")
    elif fault == "invalid-url":
        article.doc.props[30093] = "file:///tmp/example.html"
    elif fault == "missing-url":
        article.doc.props.clear()
    elif fault == "hidden":
        article.body.CurrentIsOffscreen = True
    elif fault == "offscreen":
        article.body.CurrentBoundingRectangle.top = 820
    elif fault == "edge":
        article.body.CurrentBoundingRectangle.left = -802
        article.body.CurrentBoundingRectangle.right = -798
    elif fault == "error":
        article.api.ElementFromPoint.side_effect = OSError("unavailable")
    elif fault == "stopped":
        article.stopped = True
    elif fault == "secure":
        article.focus.secure = True
    elif fault == "focus-field":
        article.focus.role = "Edit"
    elif fault == "focus-editable":
        article.focus.editable = True
    elif fault == "editor":
        article.doc.props.update({30043: True, 30046: False})
        article.reads.clear()
    assert not verify(article.focus)
    assert article.anchor() is None
    if fault == "editor":
        assert not any(key in (30045, 30093) for node, key in article.reads)


@pytest.mark.parametrize("fault", ["page", "title", "identity", "hit", "reused-id", "layout", "window", "process"])
def test_scroll_guard_keeps_the_original_window_document_and_hit(article: SimpleNamespace, fault: str) -> None:
    _, verify = article.anchor()
    current = copy(article.focus)
    if fault == "page":
        article.doc.props[30093] += "/changed"
    elif fault == "title":
        article.doc.CurrentName = "另一篇文章"
    elif fault == "identity":
        article.doc.GetRuntimeId = lambda: (32, -1)
    elif fault == "hit":
        article.api.ElementFromPoint.return_value = article.node(50020, article.group, "text")
    elif fault == "reused-id":
        article.api.ElementFromPoint.return_value = copy(article.body)
    elif fault == "layout":
        article.doc.CurrentBoundingRectangle.top += 10
    elif fault == "window":
        current.window += 1
    elif fault == "process":
        current.pid += 1
    assert not verify(current)


@pytest.fixture
def keyboard(ui: SimpleNamespace) -> SimpleNamespace:
    ui.focus.role = "Control"
    ui.focus.editable = False
    ui.focus.element = ui.first.GetRuntimeId()
    ui.first.CurrentHasKeyboardFocus = True
    ui.api.GetFocusedElement = Mock(return_value=ui.first)
    ui.verify = lambda: win.document_focused(ui.focus, lambda: ui.api, lambda: ui.stopped)
    return ui


def test_home_and_end_accept_only_the_focused_body_link_or_document(keyboard: SimpleNamespace) -> None:
    assert keyboard.verify()
    keyboard.doc.props[30093] = "https://example.org/docs"
    assert keyboard.verify()
    keyboard.api.GetFocusedElement.return_value = keyboard.doc
    keyboard.doc.CurrentHasKeyboardFocus = True
    keyboard.focus.element = keyboard.doc.GetRuntimeId()
    assert not keyboard.verify()
    keyboard.focus.role = "Document"
    assert keyboard.verify()
    keyboard.doc.props.update({30043: True, 30046: False})
    assert not keyboard.verify()


@pytest.mark.parametrize(("part", "attribute", "value"), [
    ("focus", "role", "Edit"), ("focus", "editable", True), ("focus", "secure", True),
    ("focus", "element", (32, -1)), ("focus", "element", ()), ("focus", "window", 0),
    ("first", "CurrentHasKeyboardFocus", False), ("first", "CurrentProcessId", 34),
    ("first", "CurrentIsOffscreen", True), ("first", "CurrentIsPassword", True),
    ("first", "CurrentIsEnabled", False), ("first", "CurrentAriaRole", "button"),
    ("first", "CurrentControlType", 50000), ("first", "CurrentControlType", 50004),
    ("first", "props", {30043: True, 30046: False, 30093: "https://example.org/1"}),
    ("group", "CurrentAriaRole", "form"), ("group", "CurrentControlType", 50003),
    ("group", "CurrentIsPassword", True), ("group", "props", {30058: True}),
    ("doc", "CurrentIsOffscreen", True), ("root", "CurrentProcessId", 33),
])
def test_unknown_or_editable_keyboard_targets_never_expose_values(
    keyboard: SimpleNamespace, part: str, attribute: str, value: object,
) -> None:
    setattr(getattr(keyboard, part), attribute, value)
    assert not keyboard.verify()
    assert all(node is keyboard.doc for node, key in keyboard.reads if key in {30045, 30093})


@pytest.mark.parametrize("fault", ["nested", "multiple", "occluded", "switched", "error", "script", "stop"])
def test_keyboard_scroll_guard_drops_ambiguous_and_stale_pages(keyboard: SimpleNamespace, fault: str) -> None:
    if fault == "nested":
        keyboard.group.parent = keyboard.node(50030, keyboard.doc, "document")
    elif fault == "multiple":
        keyboard.node(50030, keyboard.root, "document")
    elif fault == "occluded":
        keyboard.hits[-1080, 142] = keyboard.node(50020, keyboard.root)
    elif fault == "switched":
        keyboard.api.GetFocusedElement.side_effect = [keyboard.first, copy(keyboard.first)]
    elif fault == "error":
        keyboard.api.GetFocusedElement.side_effect = OSError("focus lost")
    elif fault == "script":
        keyboard.first.props[30093] = "javascript:void(0)"
    elif fault == "stop":
        keyboard.stopped = True
    assert not keyboard.verify()
