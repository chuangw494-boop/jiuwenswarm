# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Exercise AX and UIA target checks without connecting to the user's desktop."""

from __future__ import annotations

import ctypes
import os
import sys
from copy import copy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from jiuwenswarm.channels.desktop.electron import jiuwendive_controls as controls


def _not_stopped() -> bool:
    return False


@pytest.fixture
def mac(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """Return AX handles and a log of every attribute requested by the client."""
    monkeypatch.setattr(controls, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setitem(sys.modules, "CoreFoundation", SimpleNamespace(CFEqual=lambda a, b: a is b))
    window = SimpleNamespace(AXRole="AXWindow")
    button = SimpleNamespace(
        AXRole="AXButton", AXEnabled=True, AXTitle="保存",
        AXPosition=SimpleNamespace(x=-330.5, y=-60), AXSize=SimpleNamespace(width=120, height=20),
    )
    field = SimpleNamespace(
        AXRole="AXTextField", AXFocused=True, AXEnabled=True, AXValue="上海天气",
        AXDescription="Address and search bar", AXParent=SimpleNamespace(AXRole="AXToolbar", AXParent=window),
    )
    window.AXChildren = [field, button]
    focus = SimpleNamespace(pid=81, window=window, element=field, secure=False, editable=True)
    data = SimpleNamespace(window=window, button=button, field=field, focus=focus, hit=button, reads=[])
    root = object()

    def copy_attribute(node: object, key: str, unused: None) -> tuple[int, object]:
        data.reads.append((node, key))
        return (0, getattr(node, key)) if hasattr(node, key) else (-25205, None)

    def hit_test(system: object, x: float, y: float, unused: None) -> tuple[int, object]:
        assert system is root and (x, y) == (-270.5, -50)
        return 0, data.hit

    ax = SimpleNamespace(
        AXUIElementCreateSystemWide=lambda: root, AXUIElementCopyAttributeValue=copy_attribute,
        AXUIElementCopyElementAtPosition=hit_test, AXValueGetValue=lambda value, kind, unused: (True, value),
        kAXValueCGPointType=1, kAXValueCGSizeType=2, kAXErrorAttributeUnsupported=-25205, kAXErrorNoValue=-25212,
    )
    monkeypatch.setitem(sys.modules, "ApplicationServices", ax)
    return data


@pytest.mark.parametrize("label", ["左侧的保存按钮", "左上角的“保存”", "左上方 保存", "左侧栏 保存"])
def test_named_ax_controls_are_scoped_to_the_window_and_spoken_side(mac: SimpleNamespace, label: str) -> None:
    mac.window.AXPosition = SimpleNamespace(x=-400, y=-100)
    mac.window.AXSize = SimpleNamespace(width=400, height=300)
    other = copy(mac.button)
    other.AXPosition = SimpleNamespace(x=-130, y=110)
    mac.window.AXChildren.append(other)
    assert controls.control_point(mac.focus, label, Mock(), _not_stopped) == (-270.5, -50)
    assert controls.control_point(mac.focus, "保存", Mock(), _not_stopped) is None
    assert controls.control_point(mac.focus, "左下角保存", Mock(), _not_stopped) is None
    assert controls.control_point(mac.focus, "右上角保存", Mock(), _not_stopped) is None
    other.AXPosition = mac.button.AXPosition
    assert controls.control_point(mac.focus, label, Mock(), _not_stopped) is None
    assert all(key != "AXValue" for _, key in mac.reads)


@pytest.mark.parametrize("case", [
    "direct", "passive", "unselected", "disabled", "protected", "close", "duplicate", "wrong-case", "stop",
])
def test_mac_editor_shows_only_the_selected_tab_of_the_verified_file(mac: SimpleNamespace, case: str) -> None:
    mac.window.AXPosition = SimpleNamespace(x=-600, y=-200)
    mac.window.AXSize = SimpleNamespace(width=600, height=300)
    mac.button.AXRole = "AXRadioButton"
    mac.button.AXTitle = "Main.py" if case == "wrong-case" else "main.py"
    mac.button.AXValue = int(case != "unselected")
    mac.button.AXEnabled = case != "disabled"
    mac.button.AXProtectedContent = case == "protected"
    tabs = [mac.button, copy(mac.button)] if case == "duplicate" else [mac.button]
    mac.window.AXChildren = [mac.field, SimpleNamespace(AXRole="AXTabGroup", AXTabs=tabs)]
    if case in ("passive", "close"):
        mac.hit = SimpleNamespace(
            AXRole="AXStaticText" if case == "passive" else "AXButton",
            AXParent=SimpleNamespace(AXRole="AXGroup", AXParent=mac.button),
        )
    point = controls.editor_tab_point(mac.focus, "main.py", Mock(), lambda: case == "stop")
    assert point == ((-270.5, -50) if case in {"direct", "passive"} else None)
    assert all(node is not mac.field or attr != "AXValue" for node, attr in mac.reads)


def test_ax_large_tree_is_distinct_from_a_known_ambiguous_name(mac: SimpleNamespace) -> None:
    mac.window.AXChildren.extend([mac.field] * 300)
    with pytest.raises(controls.ControlTreeLimit):
        controls.control_point(mac.focus, "保存", Mock(), _not_stopped, True)
    mac.window.AXChildren = [mac.button, copy(mac.button)]
    assert controls.control_point(mac.focus, "保存", Mock(), _not_stopped, True) is None


@pytest.mark.parametrize("fault", [
    "hover", "renamed", "window", "protected", "occluded", "foreign", "disabled", "bounds",
    "hidden", "duplicate", "field", "moved", "stopped", "cycle", "secure", "none",
])
def test_large_tree_requires_both_a_visible_unique_label_and_a_live_ax_button(
    mac: SimpleNamespace, fault: str,
) -> None:
    mac.window.AXPosition = SimpleNamespace(x=-400, y=-100)
    mac.window.AXSize = SimpleNamespace(width=400, height=300)
    group = SimpleNamespace(AXParent=mac.window, AXRole="AXGroup")
    mac.button.AXParent = group
    mac.hit = SimpleNamespace(AXRole="AXImage", AXParent=mac.button)
    point = -270.5, -50
    candidates = [point, (-20, 20)]
    if fault == "window":
        group.AXParent = copy(mac.window)
    if fault == "protected":
        group.AXProtectedContent = True
    if fault == "occluded":
        mac.hit = mac.field
    if fault == "disabled":
        mac.button.AXEnabled = False
    if fault == "bounds":
        mac.button.AXPosition.x = -170
    if fault == "hidden":
        mac.hit.AXHidden = True
    if fault == "cycle":
        group.AXParent = group
    if fault == "field":
        group.AXRole = "AXTextField"
    if fault == "secure":
        mac.focus.secure = True
    if fault == "duplicate":
        candidates.append((-240, -31))
    assert controls.screen_button(mac.focus, "保存", candidates, _not_stopped) is None
    stopped = False
    match = controls.screen_button(mac.focus, "左上角的保存", candidates, lambda: stopped)
    if fault in ("hover", "renamed", "foreign", "moved", "stopped", "none"):
        assert match is not None
        center, guard = match
        assert center == point and guard(mac.focus)
        active = copy(mac.focus)
        if fault == "hover":
            mac.hit = copy(mac.button)
        if fault == "renamed":
            mac.button.AXTitle = "另存为"
        if fault == "foreign":
            active.pid += 1
        if fault == "moved":
            mac.window.AXPosition.x -= 200
        if fault == "stopped":
            stopped = True
        assert guard(active) == (fault == "none")
    else:
        assert match is None
    assert all(key != "AXValue" for _, key in mac.reads)


@pytest.mark.parametrize(("spoken", "expected"), [
    ("数字七按钮", "7"), ("数字 0", "0"), ("数字零", "0"), ("数字九", "9"),
    ("“数字七”按钮", "数字七"), ("七", "七"), ("数字十", "数字十"), ("数字七十", "数字七十"),
])
def test_only_explicit_single_digits_are_normalized(spoken: str, expected: str) -> None:
    assert controls._positioned_name(spoken) == (expected, None)


def test_quoted_direction_is_part_of_a_control_name(mac: SimpleNamespace) -> None:
    mac.button.AXTitle = "左侧面板"
    assert controls.control_point(mac.focus, "“左侧面板”按钮", Mock(), _not_stopped) == (-270.5, -50)
    assert controls.control_point(mac.focus, "左侧面板", Mock(), _not_stopped) is None


@pytest.mark.parametrize("child", [False, True])
def test_ax_unique_button_and_own_icon_avoid_reading_text(mac: SimpleNamespace, child: bool) -> None:
    if child:
        mac.hit = SimpleNamespace(AXRole="AXImage", AXParent=mac.button)
    private = SimpleNamespace(AXRole="AXGroup", AXProtectedContent=True, AXChildren=[mac.button])
    mac.window.AXChildren.insert(0, private)
    assert controls.control_point(mac.focus, "“保存”的按钮", Mock(), _not_stopped) == (-270.5, -50)
    assert all(key != "AXValue" for _, key in mac.reads)
    assert all(key == "AXRole" for node, key in mac.reads if node is mac.field)
    assert (private, "AXChildren") not in mac.reads


@pytest.mark.parametrize("fault", ["occluded", "duplicate", "secure", "hidden", "disabled", "invalid", "wide", "stopped"])
def test_ax_uncertain_controls_defer_to_visual_planning(mac: SimpleNamespace, fault: str) -> None:
    if fault == "occluded":
        mac.hit = SimpleNamespace(AXRole="AXTextField", AXParent=mac.button)
    elif fault == "duplicate":
        mac.window.AXChildren.append(SimpleNamespace(AXRole="AXLink", AXDescription="保存", AXEnabled=True))
    elif fault == "secure":
        mac.button.AXProtectedContent = True
    elif fault == "hidden":
        mac.button.AXHidden = True
    elif fault == "disabled":
        mac.button.AXEnabled = False
    elif fault == "invalid":
        mac.button.AXPosition.x = float("nan")
    elif fault == "wide":
        mac.window.AXChildren.extend([mac.field] * 300)
    assert controls.control_point(mac.focus, "保存", Mock(), lambda: fault == "stopped") is None
    if fault == "stopped":
        assert not mac.reads


@pytest.mark.parametrize(("attribute", "label"), [
    ("AXDescription", "Address and search bar"),
    ("AXDescription", "地址和搜索栏"),
    ("AXPlaceholderValue", "搜索或输入网站名称"),
    ("AXPlaceholderValue", "Search Google or type a URL"),
    ("AXIdentifier", "WEB_BROWSER_ADDRESS_AND_SEARCH_FIELD"),
    ("AXIdentifier", "SmartSearchField"),
    ("AXTitle", "智能搜索"),
])
def test_ax_browser_field_reads_only_the_verified_query(mac: SimpleNamespace, attribute: str, label: str) -> None:
    mac.field.AXDescription = None
    setattr(mac.field, attribute, label)
    assert controls.search_field(mac.focus, Mock())
    assert all(key != "AXValue" for _, key in mac.reads)
    assert controls.query_matches(mac.focus, Mock(), "上海天气")
    assert not controls.query_matches(mac.focus, Mock(), "杭州天气")
    assert [node for node, key in mac.reads if key == "AXValue"] == [mac.field, mac.field]


@pytest.mark.parametrize("fault", [
    "secure", "password", "protected", "unfocused", "web_toolbar", "other_window", "email", "readonly", "cycle",
])
def test_ax_rechecks_identity_before_query_without_reading_sensitive_text(mac: SimpleNamespace, fault: str) -> None:
    assert controls.search_field(mac.focus, Mock())
    if fault == "secure":
        mac.focus.secure = True
    elif fault == "password":
        mac.field.AXSubrole = "AXSecureTextField"
    elif fault == "protected":
        mac.field.AXProtectedContent = True
    elif fault == "unfocused":
        mac.field.AXFocused = False
    elif fault == "web_toolbar":
        mac.field.AXParent.AXParent = SimpleNamespace(AXRole="AXWebArea", AXParent=mac.window)
    elif fault == "other_window":
        mac.field.AXParent = SimpleNamespace(AXRole="AXWindow")
    elif fault == "email":
        mac.field.AXDescription = "Your email address"
    elif fault == "readonly":
        mac.field.AXReadOnly = True
    else:
        mac.field.AXParent = mac.field
    assert not controls.query_matches(mac.focus, Mock(), "上海天气")
    assert not controls.search_field(mac.focus, Mock())
    assert all(key != "AXValue" for _, key in mac.reads)


@pytest.mark.parametrize("label", ["Search Extensions in Marketplace", "在市场中搜索扩展", "在应用商店中搜索扩展"])
def test_ax_extension_search_allows_the_editor_document_only(mac: SimpleNamespace, label: str) -> None:
    mac.field.AXRole = "AXTextArea"
    mac.field.AXDescription = label
    mac.field.AXParent = SimpleNamespace(AXRole="AXWebArea", AXParent=mac.window)
    assert not controls.query_matches(mac.focus, Mock(), "上海天气")
    assert controls.search_field(mac.focus, Mock(), extension=True)
    assert controls.query_matches(mac.focus, Mock(), "上海天气", extension=True)
    mac.field.AXParent = SimpleNamespace(AXRole="AXWebArea", AXParent=mac.field.AXParent)
    assert not controls.query_matches(mac.focus, Mock(), "上海天气", extension=True)
    assert sum(key == "AXValue" for _, key in mac.reads) == 1


@pytest.fixture
def win(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """The generated COM wrapper accepts its own struct, passed by value."""
    class TagPoint(ctypes.Structure):
        _fields_ = [("x", ctypes.c_int32), ("y", ctypes.c_int32)]

    monkeypatch.setattr(controls, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setitem(sys.modules, "comtypes.gen", SimpleNamespace(UIAutomationClient=SimpleNamespace(tagPOINT=TagPoint)))
    button = SimpleNamespace(
        CurrentProcessId=81, CurrentIsEnabled=True, CurrentIsOffscreen=False, CurrentIsPassword=False,
        CurrentControlType=50000, CurrentName="Save", CurrentBoundingRectangle=SimpleNamespace(
            left=-131, right=-30, top=-99, bottom=-48,
        ),
    )
    matches = SimpleNamespace(Length=1, GetElement=Mock(return_value=button))
    root = SimpleNamespace(CurrentProcessId=81, CurrentControlType=50032, FindAll=Mock(return_value=matches))
    field = SimpleNamespace(
        CurrentProcessId=81, CurrentIsEnabled=True, CurrentIsOffscreen=False, CurrentIsPassword=False,
        CurrentControlType=50004, CurrentHasKeyboardFocus=True, CurrentName="Address and search bar",
        CurrentAutomationId="", CurrentHelpText="", GetRuntimeId=Mock(return_value=[81, 3]),
        GetCurrentPropertyValue=Mock(return_value="上海天气"), parent=SimpleNamespace(CurrentControlType=50021, parent=root),
    )
    automation = SimpleNamespace(
        ElementFromHandle=Mock(return_value=root), CreatePropertyConditionEx=Mock(), ElementFromPoint=Mock(return_value=button),
        CompareElements=lambda a, b: a is b, GetFocusedElement=Mock(return_value=field),
        ControlViewWalker=SimpleNamespace(GetParentElement=lambda node: node.parent),
    )
    focus = SimpleNamespace(pid=81, window=123, element=(81, 3), secure=False, editable=True)
    return SimpleNamespace(
        focus=focus, root=root, button=button, matches=matches, field=field,
        api=automation, windows=lambda: automation, point_type=TagPoint,
    )


@pytest.mark.parametrize("case", ["selected", "other", "offscreen", "row", "duplicate", "unsupported", "occluded"])
def test_windows_document_hint_requires_a_selected_tab_and_positive_hit(win: SimpleNamespace, case: str) -> None:
    win.button.CurrentControlType = 50007 if case == "row" else 50019
    win.button.CurrentName = "main.py"
    win.button.CurrentIsOffscreen = case == "offscreen"
    win.button.GetCurrentPropertyValue = Mock(return_value=object() if case == "unsupported" else case != "other")
    if case == "occluded":
        win.api.ElementFromPoint.return_value = win.field
    if case == "duplicate":
        win.matches.Length = 2
    point = controls.editor_tab_point(win.focus, "main.py", win.windows, lambda: False)
    assert point == ((-81, -74) if case == "selected" else None)
    if case == "selected":
        win.button.GetCurrentPropertyValue.assert_called_once_with(30079)


@pytest.mark.parametrize("label", ["右下角的 Save 按钮", "bottom right save button", "右侧的save", "bottom Save"])
def test_uia_only_targets_the_intended_window_region(win: SimpleNamespace, label: str) -> None:
    win.root.CurrentBoundingRectangle = SimpleNamespace(left=-640, top=-480, right=0, bottom=0)
    other = copy(win.button)
    other.CurrentBoundingRectangle = SimpleNamespace(left=-620, right=-530, top=-432, bottom=-380)
    win.matches.Length = 2
    win.matches.GetElement = lambda i: [other, win.button][i]
    assert controls.control_point(win.focus, label, win.windows, _not_stopped) == (-81, -74)
    assert controls.control_point(win.focus, "top right Save", win.windows, _not_stopped) is None
    assert controls.control_point(win.focus, "Save", win.windows, _not_stopped) is None
    win.root.CurrentBoundingRectangle = SimpleNamespace(left=-162, top=-148, right=0, bottom=0)
    assert controls.control_point(win.focus, label, win.windows, _not_stopped) is None


@pytest.mark.parametrize("child", [True, False])
def test_uia_hit_test_uses_generated_point_and_physical_negative_coordinates(win: SimpleNamespace, child: bool) -> None:
    if child:
        win.api.ElementFromPoint.return_value = SimpleNamespace(
            CurrentProcessId=81, CurrentControlType=50020, CurrentIsPassword=False, parent=win.button,
        )
    assert controls.control_point(win.focus, "save button", win.windows, _not_stopped) == (-81, -74)
    win.api.CreatePropertyConditionEx.assert_called_once_with(30005, "save", 1)
    win.root.FindAll.assert_called_once_with(4, win.api.CreatePropertyConditionEx.return_value)
    point, = win.api.ElementFromPoint.call_args.args
    assert isinstance(point, win.point_type) and (point.x, point.y) == (-81, -74)


@pytest.mark.parametrize("fault", ["covered", "ambiguous", "disabled", "password", "offscreen", "renamed", "pid", "lost"])
def test_uia_ambiguous_or_inaccessible_button_never_returns_a_target(win: SimpleNamespace, fault: str) -> None:
    if fault == "covered":
        win.api.ElementFromPoint.return_value = SimpleNamespace(CurrentProcessId=99)
    elif fault == "ambiguous":
        win.matches.Length = 2
    elif fault == "disabled":
        win.button.CurrentIsEnabled = False
    elif fault == "password":
        win.button.CurrentIsPassword = True
    elif fault == "offscreen":
        win.button.CurrentIsOffscreen = True
    elif fault == "renamed":
        win.button.CurrentName = "Save as"
    elif fault == "pid":
        win.root.CurrentProcessId = 82
    else:
        win.api.ElementFromPoint.side_effect = OSError("element unavailable")
    assert controls.control_point(win.focus, "Save", win.windows, _not_stopped) is None


@pytest.mark.parametrize(("label", "extension"), [
    ("Address and search bar", False), ("地址和搜索栏", False),
    ("Search Extensions in Marketplace", True), ("在市场中搜索扩展", True),
])
def test_uia_only_compares_an_explicit_matching_field(win: SimpleNamespace, label: str, extension: bool) -> None:
    win.field.CurrentName = label
    if extension:
        win.field.parent = SimpleNamespace(CurrentControlType=50030, parent=win.root)
    assert controls.search_field(win.focus, win.windows, extension=extension)
    assert not controls.query_matches(win.focus, win.windows, "上海天气", extension=not extension)
    win.field.GetCurrentPropertyValue.assert_not_called()
    assert controls.query_matches(win.focus, win.windows, "上海天气", extension=extension)
    win.field.GetCurrentPropertyValue.assert_called_once_with(30045)


@pytest.mark.parametrize("fault", ["other_pid", "web_toolbar", "window", "runtime", "password", "focus", "address"])
def test_uia_rejects_impersonation_before_reading_field_value(win: SimpleNamespace, fault: str) -> None:
    if fault == "other_pid":
        win.field.CurrentProcessId = 99
    elif fault == "web_toolbar":
        win.field.parent.parent = SimpleNamespace(CurrentControlType=50030, parent=win.root)
    elif fault == "window":
        win.field.parent = SimpleNamespace(CurrentControlType=50032)
    elif fault == "runtime":
        win.field.GetRuntimeId.return_value = [81, 7]
    elif fault == "password":
        win.field.CurrentIsPassword = True
    elif fault == "focus":
        win.field.CurrentHasKeyboardFocus = False
    else:
        win.field.CurrentName = "Shipping address"
    assert not controls.query_matches(win.focus, win.windows, "上海天气")
    win.field.GetCurrentPropertyValue.assert_not_called()


@pytest.mark.parametrize(("title", "expected"), [
    ("demo — Visual Studio Code", True),
    ("main.py - demo - Visual Studio Code", True),
    ("demo - other - Visual Studio Code", False),
    ("demo2 - Visual Studio Code", False),
    ("demo - Editor", False),
    ("demo - Visual Studio Code - other", False),
])
def test_project_title_matches_the_workspace_slot(
    mac: SimpleNamespace, win: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, title: str, expected: bool,
) -> None:
    win.root.CurrentName = title
    assert controls.workspace_matches(win.focus, "demo", win.windows) == expected
    monkeypatch.setattr(controls, "sys", SimpleNamespace(platform="darwin"))
    mac.window.AXTitle = title
    assert controls.workspace_matches(mac.focus, "demo", Mock()) == expected
    mac.focus.secure = True
    assert not controls.workspace_matches(mac.focus, "demo", Mock())


@pytest.mark.parametrize(("title", "expected"), [
    ("星辰", True), ("index.html — 星辰", True), ("other — 星辰备份", False),
    ("星辰 — other", False), ("other - 星辰", False), ("file — other — 星辰", False),
])
def test_mac_default_title_without_application_name(
    mac: SimpleNamespace, win: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, title: str, expected: bool,
) -> None:
    win.root.CurrentName = title
    assert not controls.workspace_matches(win.focus, "星辰", win.windows)
    monkeypatch.setattr(controls, "sys", SimpleNamespace(platform="darwin"))
    mac.window.AXTitle = title
    assert controls.workspace_matches(mac.focus, "星辰", Mock()) == expected


@pytest.mark.parametrize(("title", "expected"), [
    ("hello.py", True), ("● hello.py — Project — Visual Studio Code", True),
    ("hello.py - Visual Studio Code", True), ("other.py — hello.py — Visual Studio Code", False),
    ("hello.py.bak — Visual Studio Code", False), ("new-hello.py - Editor", False),
    ("hello.py backup - Editor", False),
])
def test_editor_title_is_the_active_filename(
    mac: SimpleNamespace, win: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, title: str, expected: bool,
) -> None:
    win.root.CurrentName = title
    assert controls.title_matches(win.focus, "hello.py", win.windows) == expected
    win.root.CurrentProcessId = 91
    assert not controls.title_matches(win.focus, "hello.py", win.windows)
    monkeypatch.setattr(controls, "sys", SimpleNamespace(platform="darwin"))
    mac.window.AXTitle = title
    assert controls.title_matches(mac.focus, "hello.py", Mock()) == expected
    mac.focus.secure = True
    mac.reads.clear()
    assert not controls.title_matches(mac.focus, "hello.py", Mock())
    assert not mac.reads


@pytest.mark.parametrize(("name", "bundle"), [
    ("Safari", "com.apple.Safari"), ("Google Chrome", "com.google.Chrome"), ("Custom Browser", "org.example.Web"),
])
def test_mac_browser_must_match_handler_path_and_bundle(
    mac: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, name: str, bundle: str,
) -> None:
    path = f"/Applications/{name}.app"
    url = SimpleNamespace(path=lambda: path)
    handler = SimpleNamespace(bundleIdentifier=lambda: bundle)
    app = SimpleNamespace(bundleIdentifier=lambda: bundle, bundleURL=lambda: url)
    workspace = SimpleNamespace(URLForApplicationToOpenURL_=Mock(return_value=url))
    appkit = SimpleNamespace(
        NSURL=SimpleNamespace(URLWithString_=lambda address: address),
        NSWorkspace=SimpleNamespace(sharedWorkspace=lambda: workspace),
        NSRunningApplication=SimpleNamespace(runningApplicationWithProcessIdentifier_=lambda pid: app),
    )
    foundation = SimpleNamespace(NSBundle=SimpleNamespace(bundleWithURL_=lambda _: handler))
    monkeypatch.setitem(sys.modules, "AppKit", appkit)
    monkeypatch.setitem(sys.modules, "Foundation", foundation)
    assert controls.default_browser() == name and controls.browser_focused(mac.focus, name)
    app.bundleURL = lambda: SimpleNamespace(path=lambda: f"/Other/{name}.app")
    assert not controls.browser_focused(mac.focus, name)
    app.bundleURL = lambda: url
    app.bundleIdentifier = lambda: "org.example.Other"
    assert not controls.browser_focused(mac.focus, name)
    workspace.URLForApplicationToOpenURL_.side_effect = OSError("association unavailable")
    assert controls.default_browser() == ""
    assert not controls.browser_focused(mac.focus, name)


@pytest.fixture
def shell_api(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """Inject the Win32 ABI calls in place of reading any real association or process."""
    state = SimpleNamespace(
        association=r"C:\Program Files\Example\Web.exe",
        label="Example Browser",
        foreground=r"c:\Program Files\Example\WEB.exe",
        handle=0x100000001,
    )

    def lookup(flags: int, kind: int, scheme: str, extra: None, value: ctypes.Array, size: object) -> int:
        assert flags == 0x1000 and scheme == "https" and extra is None
        value.value = {2: state.association, 4: state.label}[kind]
        return 0

    def image(handle: int, flags: int, value: ctypes.Array, size: object) -> bool:
        assert handle == state.handle and flags == 0
        value.value = state.foreground
        return True

    shell = SimpleNamespace(AssocQueryStringW=Mock(side_effect=lookup))
    kernel = SimpleNamespace(
        OpenProcess=Mock(return_value=state.handle), QueryFullProcessImageNameW=Mock(side_effect=image),
        CloseHandle=Mock(return_value=True),
    )
    state.kernel = kernel
    monkeypatch.setattr(controls, "ctypes", SimpleNamespace(
        WinDLL={"kernel32": kernel, "shlwapi": shell}.__getitem__,
        create_unicode_buffer=ctypes.create_unicode_buffer, byref=ctypes.byref, POINTER=ctypes.POINTER,
    ))
    return state


def test_windows_handler_uses_full_image_and_closes_every_process_handle(
    win: SimpleNamespace, shell_api: SimpleNamespace,
) -> None:
    assert controls.default_browser() == "Example Browser"
    assert controls.browser_focused(win.focus, "Example Browser")
    shell_api.kernel.OpenProcess.assert_called_once_with(0x1000, False, 81)
    shell_api.kernel.CloseHandle.assert_called_once_with(shell_api.handle)
    shell_api.foreground = r"C:\Other\Web.exe"
    assert not controls.browser_focused(win.focus, "Example Browser")
    assert not controls.application_focused(win.focus, "example browser")
    shell_api.kernel.QueryFullProcessImageNameW.side_effect = OSError("process exited")
    assert not controls.browser_focused(win.focus, "Example Browser")
    assert shell_api.kernel.CloseHandle.call_count == shell_api.kernel.OpenProcess.call_count == 4


@pytest.mark.parametrize(("path", "name", "expected"), [
    ("", "", ""), ("relative.exe", "Example", ""), (r"C:\Program Files\Web\Browser.exe", "bad/name", ""),
    (r"C:\Program Files\Google\Chrome\Application\chrome.exe", "", "Google Chrome"),
    (r"C:\Apps\Browser\Browser.exe", "", ""),
    (r"C:\Windows\System32\rundll32.exe", "Browser", ""),
])
def test_windows_unresolvable_handler_defers_without_guessing(
    win: SimpleNamespace, shell_api: SimpleNamespace, path: str, name: str, expected: str,
) -> None:
    shell_api.association = path
    shell_api.label = name
    assert controls.default_browser() == expected
    shell_api.kernel.OpenProcess.assert_not_called()


@pytest.mark.parametrize(("name", "image", "expected"), [
    ("Notepad", r"C:\Windows\System32\notepad.exe", True),
    ("notepad.exe", r"C:\Windows\System32\other.exe", False),
    ("Notepad", r"C:\Downloads\notepad.exe", False),
    ("calc", r"C:\Windows\System32\calc.exe", True),
    ("explorer", r"C:\Windows\explorer.exe", True),
    ("Paint", r"C:\Windows\System32\mspaint.exe", True),
    ("Calculator", r"C:\Program Files\WindowsApps\Microsoft.WindowsCalculator_1.0.0.0_x64__8wekyb3d8bbwe\CalculatorApp.exe", True),
    ("Notepad", r"C:\Program Files\WindowsApps\Microsoft.WindowsNotepad_1.0.0.0_x64__8wekyb3d8bbwe\Notepad\Notepad.exe", True),
    ("Notepad", r"C:\Program Files\WindowsApps\Microsoft.WindowsNotepad_1.0.0.0_x64__other\Notepad\Notepad.exe", False),
])
def test_windows_system_alias_checks_the_actual_process_location(
    win: SimpleNamespace, shell_api: SimpleNamespace, monkeypatch: pytest.MonkeyPatch,
    name: str, image: str, expected: bool,
) -> None:
    monkeypatch.setattr(controls, "os", SimpleNamespace(environ={"SystemRoot": r"C:\Windows", "ProgramFiles": r"C:\Program Files"}))
    shell_api.foreground = image
    assert controls.application_focused(win.focus, name) == expected
    win.focus.secure = True
    assert not controls.application_focused(win.focus, name)


def test_windows_user_installed_shortcut_checks_exact_target_without_execution(
    win: SimpleNamespace, shell_api: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    menu = tmp_path / "Microsoft" / "Windows" / "Start Menu" / "Programs"
    menu.mkdir(parents=True)
    link = menu / "我的绘图工具.lnk"
    link.touch()
    monkeypatch.setattr(controls, "os", SimpleNamespace(environ={"APPDATA": str(tmp_path)}, path=os.path))
    shortcut = Mock()
    shortcut.GetPath.return_value = (r"D:\Local Tools\Studio.exe", None)
    api = SimpleNamespace(CoCreateInstance=Mock(return_value=shortcut), CLSCTX_INPROC_SERVER=1, IID_IPersistFile="file")
    shell = SimpleNamespace(CLSID_ShellLink="class", IID_IShellLink="interface")
    monkeypatch.setitem(sys.modules, "pythoncom", api)
    monkeypatch.setitem(sys.modules, "win32com.shell", SimpleNamespace(shell=shell))
    shell_api.foreground = r"D:\Local Tools\Studio.exe"
    assert controls.application_focused(win.focus, "我的绘图工具")
    shortcut.QueryInterface.return_value.Load.assert_called_once_with(str(link))
    shortcut.Resolve.assert_not_called()
    shell_api.foreground = r"D:\Other\Studio.exe"
    assert not controls.application_focused(win.focus, "我的绘图工具")
    (menu / "Copy").mkdir()
    (menu / "Copy" / link.name).touch()
    shell_api.foreground = r"D:\Local Tools\Studio.exe"
    assert not controls.application_focused(win.focus, "我的绘图工具")


def test_windows_installed_product_requires_exact_metadata_not_title(
    win: SimpleNamespace, shell_api: SimpleNamespace, monkeypatch: pytest.MonkeyPatch,
) -> None:
    env = {"ProgramFiles": r"C:\Program Files"}
    monkeypatch.setattr(controls, "os", SimpleNamespace(environ=env))
    translations = {
        r"\VarFileInfo\Translation": [(0x0409, 0x04B0)],
        r"\StringFileInfo\040904b0\ProductName": "Example Painting Studio",
        r"\StringFileInfo\040904b0\FileDescription": "Studio",
    }
    api = SimpleNamespace(GetFileVersionInfo=lambda path, key: translations[key])
    monkeypatch.setitem(sys.modules, "win32api", api)
    shell_api.foreground = r"C:\Program Files\Studio\Start.exe"
    win.root.CurrentName = "Paint"
    assert controls.application_focused(win.focus, "example painting studio")
    assert not controls.application_focused(win.focus, "Painting")
    assert not controls.application_focused(win.focus, "Paint")
    shell_api.foreground = r"D:\Other\Start.exe"
    assert not controls.application_focused(win.focus, "example painting studio")


def test_ax_password_change_during_ancestry_walk_prevents_any_read(
    mac: SimpleNamespace, monkeypatch: pytest.MonkeyPatch,
) -> None:
    attribute = controls._ax

    def switching(node: object, key: str) -> object:
        if node is mac.window:
            mac.field.AXSubrole = "AXSecureTextField"
        return attribute(node, key)

    monkeypatch.setattr(controls, "_ax", switching)
    assert not controls.query_matches(mac.focus, Mock(), "上海天气")
    assert all(key != "AXValue" for _, key in mac.reads)


def test_uia_password_change_during_ancestry_walk_prevents_any_read(win: SimpleNamespace) -> None:
    def switching(node: SimpleNamespace) -> SimpleNamespace:
        win.field.CurrentIsPassword = True
        return node.parent

    win.api.ControlViewWalker.GetParentElement = switching
    assert not controls.query_matches(win.focus, win.windows, "上海天气")
    win.field.GetCurrentPropertyValue.assert_not_called()


@pytest.mark.parametrize("key", ["AXProtectedContent", "AXSubrole", "AXFocused"])
def test_ax_unavailable_is_not_the_same_as_an_optional_attribute(
    mac: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, key: str,
) -> None:
    api = sys.modules["ApplicationServices"]
    read = api.AXUIElementCopyAttributeValue

    def unavailable(node: object, attr: str, unused: None) -> tuple[int, object]:
        if key == attr:
            return -25204, None
        return read(node, attr, unused)

    monkeypatch.setattr(api, "AXUIElementCopyAttributeValue", unavailable)
    assert not controls.query_matches(mac.focus, Mock(), "上海天气")
    assert all(attr != "AXValue" for _, attr in mac.reads)


def test_ax_custom_field_matcher_does_not_relax_web_or_password_guards(mac: SimpleNamespace) -> None:
    mac.field.AXDescription = "Find on page"
    matcher = Mock(return_value=True)
    assert not controls.search_field(mac.focus, Mock())
    assert controls.search_field(mac.focus, Mock(), match=matcher)
    matcher.assert_called_once_with((None, "Find on page", None), "")
    assert all(key != "AXValue" for _, key in mac.reads)
    mac.field.AXParent = SimpleNamespace(AXRole="AXWebArea", AXParent=mac.window)
    assert not controls.query_matches(mac.focus, Mock(), "上海天气", match=matcher)
    mac.field.AXParent = mac.window
    mac.field.AXProtectedContent = True
    assert not controls.query_matches(mac.focus, Mock(), "上海天气", match=matcher)
    assert matcher.call_count == 1
    assert all(key != "AXValue" for _, key in mac.reads)


def test_uia_custom_matcher_cannot_read_unmatched_or_stale_field(win: SimpleNamespace) -> None:
    matcher = Mock(return_value=False)
    assert not controls.query_matches(win.focus, win.windows, "上海天气", match=matcher)
    matcher.assert_called_once_with(("Address and search bar", ""), "")
    win.field.GetCurrentPropertyValue.assert_not_called()
    matcher.return_value = True
    assert controls.query_matches(win.focus, win.windows, "上海天气", match=matcher)
    win.field.parent = SimpleNamespace(CurrentControlType=50030, parent=win.root)
    assert not controls.query_matches(win.focus, win.windows, "上海天气", match=matcher)
    assert matcher.call_count == 2
    win.field.GetCurrentPropertyValue.assert_called_once_with(30045)
