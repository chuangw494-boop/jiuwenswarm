# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Verify native response evidence with simulated displays and isolated control handles."""

from __future__ import annotations

import json
from dataclasses import replace
from importlib.util import find_spec
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from jiuwenswarm.channels.desktop.electron import jiuwendive_controls as controls
from tests.electron.test_jiuwendive_controls import mac, win

HAS_RUNTIME = find_spec("openskydive") is not None
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not HAS_RUNTIME, reason="Requires the optional Open Skydive runtime"),
]

if HAS_RUNTIME:
    from openskydive.act.events import OSEvent
    from openskydive.types import DisplayGeometry, Frame
    from PIL import Image

    from jiuwenswarm.channels.desktop.electron import jiuwendive_browser as browser
    from jiuwenswarm.channels.desktop.electron import jiuwendive_native as native
    from jiuwenswarm.channels.desktop.electron import jiuwendive_worker as worker
    from jiuwenswarm.channels.desktop.electron.jiuwendive_actions import Action, plan_speech
    from tests.electron.test_jiuwendive_worker import Replay, direct_replay, replay


@pytest.mark.parametrize("fault", ["other", "focus", "covered", "secure", "none"])
def test_ax_click_must_hit_the_live_focus_without_reading_user_text(mac: SimpleNamespace, fault: str) -> None:
    mac.hit = mac.field
    if fault == "other":
        mac.hit = mac.button
    if fault == "focus":
        mac.field.AXFocused = False
    if fault == "covered":
        mac.hit = SimpleNamespace(AXRole="AXStaticText", AXParent=mac.button)
    if fault == "secure":
        mac.hit.AXProtectedContent = True
    if fault == "none":
        mac.hit = SimpleNamespace(AXRole="AXStaticText", AXParent=mac.field)
    assert controls.focus_at_point(mac.focus, (-270.5, -50), Mock()) == (fault == "none")
    assert not any(key in {"AXValue", "AXSelectedText", "AXTitle"} for _, key in mac.reads)


@pytest.mark.parametrize("fault", ["other", "focus", "covered", "secure", "pid", "lost", "none"])
def test_uia_click_must_hit_the_identified_edit_control(win: SimpleNamespace, fault: str) -> None:
    win.api.ElementFromPoint.return_value = win.field
    if fault == "other":
        win.field.GetRuntimeId.return_value = [81, 4]
    if fault == "focus":
        win.field.CurrentHasKeyboardFocus = False
    if fault == "covered":
        win.api.ElementFromPoint.return_value = win.button
    if fault == "secure":
        win.field.CurrentIsPassword = True
    if fault == "pid":
        win.field.CurrentProcessId += 1
    if fault == "lost":
        win.api.ElementFromPoint.side_effect = OSError("unavailable")
    assert controls.focus_at_point(win.focus, (-81, -74), win.windows) == (fault == "none")
    win.field.GetCurrentPropertyValue.assert_not_called()


@pytest.mark.parametrize("effect", [
    "clock", "badge", "animation", "hover", "lost", "other-window", "other-field", "verified",
])
async def test_local_click_requires_a_stable_response_and_actual_hit_before_dictation(
    direct_replay: Replay, monkeypatch: pytest.MonkeyPatch, effect: str,
) -> None:
    screen = direct_replay
    observed = 0
    hit = Mock(return_value=effect != "hover")

    def grab(display: DisplayGeometry, max_edge: int) -> Image.Image:
        nonlocal observed
        frame = Image.new("RGB", (160, 100), "black")
        if ("mouse_up", "left") not in screen.events:
            return frame
        observed += 1
        if effect == "clock":
            frame.paste("white", (122, 0, 160, 13))
        elif effect == "badge":
            frame.paste("white", (110, 70, 112, 72))
        elif effect == "animation":
            frame.paste("white" if observed % 2 else "red", (100, 60, 120, 80))
        else:
            frame.paste("white", (100, 60, 120, 80))
        if effect == "lost":
            screen.focus = replace(screen.focus, element=None)
        if effect == "other-window" and observed == 2:
            screen.focus = replace(screen.focus, window=object())
        if effect == "other-field":
            screen.focus = replace(screen.focus, element=object())
        if ("unicode", "计划") in screen.events:
            frame.paste("blue", (0, 0, 160, 100))
        return frame

    monkeypatch.setattr(screen, "grab", grab)
    monkeypatch.setattr(controls, "focus_at_point", hit)
    reply = await worker.DesktopSession(worker.settings()).perform("点击 110,70，然后输入“计划”")
    assert screen.events.count(("mouse_down", "left")) == screen.events.count(("mouse_up", "left")) == 1
    assert not screen.prompts
    if effect == "verified":
        assert reply == "done" and screen.events.count(("unicode", "计划")) == 1
        assert hit.call_count >= 2 and hit.call_args.args[1] == (110.5, 70.5)
    else:
        assert reply == "uncertain" or "未确认" in json.loads(reply)["notice"]
        assert not any(kind in {"unicode", "key_down", "open"} for kind, _ in screen.events)


@pytest.mark.parametrize("where", ["field", "elsewhere", "unavailable", "moved"])
async def test_typed_text_only_allows_return_after_the_observed_field_responds(
    direct_replay: Replay, monkeypatch: pytest.MonkeyPatch, where: str,
) -> None:
    screen = direct_replay

    def grab(display: DisplayGeometry, max_edge: int) -> Image.Image:
        frame = Image.new("RGB", (160, 100), "black")
        if ("unicode", "计划") in screen.events:
            region = (25, 24, 60, 35) if where in {"field", "moved"} else (90, 50, 155, 84)
            frame.paste("white", region)
        if ("key_down", "return") in screen.events:
            frame.paste("blue", (0, 0, 160, 100))
        return frame

    def bounds(_: worker.InputFocus) -> tuple[int, int, int, int] | None:
        if where == "unavailable":
            return None
        if where == "moved" and ("unicode", "计划") in screen.events:
            return 90, 50, 155, 84
        return 20, 20, 80, 40

    monkeypatch.setattr(screen, "grab", grab)
    monkeypatch.setattr(worker, "focus_bounds", bounds)
    command = "输入“计划”，然后按回车"
    plan = plan_speech(command)
    assert len(plan) == 2
    reply = await worker.DesktopSession(worker.settings())._direct(command, plan, screen.focus)
    assert screen.events.count(("unicode", "计划")) == 1
    if where == "field":
        assert reply == "done"
        assert screen.events.count(("key_down", "return")) == 1
    else:
        if where == "moved":
            assert reply == "uncertain"
        else:
            assert "未确认" in json.loads(reply)["notice"]
        assert not any(kind == "key_down" for kind, _ in screen.events)


@pytest.mark.parametrize("op", ["new_tab", "new_window", "search", "find"])
async def test_same_browser_different_window_never_inherits_a_query_or_followup(
    direct_replay: Replay, monkeypatch: pytest.MonkeyPatch, op: str,
) -> None:
    screen = direct_replay
    post = screen.post

    def shift(event: OSEvent) -> None:
        post(event)
        if event.kind == "key_up" and event.key == "cmd":
            screen.focus = replace(screen.focus, window=object(), element=object())

    monkeypatch.setattr(screen, "post", shift)
    monkeypatch.setattr(browser, "sys", worker.sys)
    monkeypatch.setattr(browser, "browser_focused", lambda focus, _: focus.pid == screen.focus.pid)
    monkeypatch.setattr(browser, "address_field", lambda *_: True)
    monkeypatch.setattr(browser, "find_field", lambda *_: True)
    operation = browser.BrowserAction(op, "Google Chrome", "私密查询" if op in {"search", "find"} else "")
    plan = [Action("web", params={"operation": operation}), Action("open", "Calculator")]
    reply = await worker.DesktopSession(worker.settings())._direct("打开标签再搜索", plan, screen.focus)
    assert reply == "uncertain"
    assert screen.events and not screen.prompts
    assert not any(kind in {"open", "unicode", "mouse_down"} or key == "return" for kind, key in screen.events)


def test_response_geometry_uses_retina_coordinates_and_ignores_jpeg_metadata() -> None:
    screen = DisplayGeometry(2, -1600, -900, 1600, 900, scale=2, is_main=False)
    photo = Image.new("RGB", (800, 450), "white")
    data = BytesIO()
    photo.save(data, format="JPEG")
    frame = Frame(data.getvalue(), 800, 450, 1.0, display=screen)
    focus = SimpleNamespace(bounds=lambda: (-1500, -700, -1300, -660))
    assert native._response_area(frame, None, focus) == (50, 100, 150, 120)
    area = native._response_area(frame, (110, 70), None)
    # Add an inert COM marker without modifying any rendered pixel.
    tagged = replace(frame, jpeg=frame.jpeg[:2] + b"\xff\xfe\x00\x05tag" + frame.jpeg[2:])
    assert not native._visible_response(native._response_image(frame, area), native._response_image(tagged, area), True)


@pytest.mark.parametrize("fault", ["capture", "jpeg", "resize", "unplug", "cursor", "switch-back", "stop"])
async def test_one_lost_observation_invalidates_the_rest_of_the_turn(
    direct_replay: Replay, monkeypatch: pytest.MonkeyPatch, fault: str,
) -> None:
    screen = direct_replay
    session = worker.DesktopSession(worker.settings())
    original = worker.Capturer.capture_once
    changed = False
    switch = False

    def focus() -> worker.InputFocus:
        nonlocal switch
        if switch:
            switch = False
            return replace(screen.focus, window=object())
        return screen.focus

    def capture(source: worker.Capturer) -> Frame | None:
        nonlocal changed, switch
        frame = original(source)
        if not changed and ("mouse_up", "left") in screen.events:
            changed = True
            if fault == "capture":
                return None
            if fault == "jpeg":
                return replace(frame, jpeg=b"incomplete")
            if fault == "resize":
                return replace(frame, width=frame.width + 1)
            if fault == "unplug":
                return replace(frame, display=replace(frame.display, display_id=2))
            if fault == "cursor":
                screen.position = (10, 10)
            if fault == "switch-back":
                switch = True
            if fault == "stop":
                session.stop()
        return frame

    monkeypatch.setattr(worker, "focused_input", focus)
    monkeypatch.setattr(worker.Capturer, "capture_once", capture)
    monkeypatch.setattr(controls, "focus_at_point", lambda *_: True)
    reply = await session.perform("点击 110,70，然后打开计算器")
    assert reply in {"uncertain", "interrupted"} and changed
    assert not screen.prompts and not any(kind == "open" for kind, _ in screen.events)
    assert screen.events.count(("mouse_down", "left")) == screen.events.count(("mouse_up", "left")) == 1


async def test_requested_new_window_can_finish_as_the_last_action(
    direct_replay: Replay, monkeypatch: pytest.MonkeyPatch,
) -> None:
    screen = direct_replay
    post = screen.post

    def shift(event: OSEvent) -> None:
        post(event)
        if event.kind == "key_up" and event.key == "cmd":
            screen.focus = replace(screen.focus, window=object(), element=object())

    monkeypatch.setattr(screen, "post", shift)
    monkeypatch.setattr(browser, "sys", worker.sys)
    monkeypatch.setattr(browser, "browser_focused", lambda focus, _: focus.pid == screen.focus.pid)
    operation = browser.BrowserAction("new_window", "Google Chrome")
    plan = [Action("web", params={"operation": operation})]
    reply = await worker.DesktopSession(worker.settings())._direct("新建窗口", plan, screen.focus)
    assert reply == "done" and not screen.prompts
    assert [key for kind, key in screen.events if kind == "key_down"] == ["cmd", "n"]


@pytest.mark.parametrize("dropped", [True, False])
async def test_drag_checks_the_destination_before_any_following_action(
    direct_replay: Replay, monkeypatch: pytest.MonkeyPatch, dropped: bool,
) -> None:
    screen = direct_replay

    def grab(display: DisplayGeometry, max_edge: int) -> Image.Image:
        frame = Image.new("RGB", (160, 100), "black")
        if ("mouse_up", "left") in screen.events:
            frame.paste("white", (100, 60, 120, 80) if dropped else (0, 10, 20, 30))
        return frame

    monkeypatch.setattr(screen, "grab", grab)
    reply = await worker.DesktopSession(worker.settings()).perform("把鼠标拖到 110,70，然后打开日历")
    assert screen.events.count(("mouse_down", "left")) == screen.events.count(("mouse_up", "left")) == 1
    assert screen.position == (110.5, 70.5) and not screen.prompts
    if dropped:
        assert reply == "done" and screen.events[-1] == ("open", "Calendar")
    else:
        assert "未确认" in json.loads(reply)["notice"]
        assert not any(kind == "open" for kind, _ in screen.events)
