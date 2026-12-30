# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Exercise the live pointer path with a virtual clock and isolated OS receivers."""

from __future__ import annotations

import asyncio
import math
import sys
from collections.abc import Callable
from importlib.util import find_spec
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

HAS_OPENSKYDIVE = find_spec("openskydive") is not None
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not HAS_OPENSKYDIVE, reason="Requires the optional Open Skydive runtime"),
]

if HAS_OPENSKYDIVE:
    from openskydive.act.events import OSEvent
    from openskydive.act.executor import ExecResult
    from openskydive.act.quartz import OUR_TAG, QuartzBackend
    from openskydive.commands import Command, parse_line
    from openskydive.types import DisplayGeometry, Frame

    from jiuwenswarm.channels.desktop.electron import jiuwendive_pointer as pointer
    from jiuwenswarm.channels.desktop.electron import jiuwendive_worker as worker


class Receiver:
    """Capture every event that passes the real focus filter without opening a desktop."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.elapsed = 0.0
        self.guard_cost = 0.0
        self.cursor = (-1501.0, -799.0)
        self.events: list[OSEvent] = []
        self.on_wait: Callable[[], None] = lambda: None
        self.focus = worker.InputFocus("AXTextField", True, element=object(), pid=42, window=object())
        display = DisplayGeometry(2, -1600, -900, 1600, 900, scale=2, is_main=False)
        self.frame = Frame(b"", 800, 450, 0, display=display)
        monkeypatch.setattr(pointer, "time", SimpleNamespace(monotonic=lambda: self.elapsed))
        monkeypatch.setattr(pointer, "asyncio", SimpleNamespace(sleep=self.sleep))
        monkeypatch.setattr(worker, "make_input_backend", lambda live: self)
        monkeypatch.setattr(worker, "cursor_position", lambda: self.cursor)
        monkeypatch.setattr(worker, "list_displays", lambda: [display])
        monkeypatch.setattr(worker, "focused_input", lambda: self.focus)
        kill = worker.KillSwitch()
        self.executor = worker.DesktopExecutor(worker.SessionClock(), kill, worker.UserInputMonitor(kill))
        self.executor.focus = self.focus

    async def sleep(self, seconds: float) -> None:
        self.elapsed += seconds
        self.on_wait()
        await asyncio.sleep(0)

    def post(self, event: OSEvent) -> None:
        self.elapsed += self.guard_cost
        self.events.append(event)
        if event.kind in {"mouse_move", "mouse_drag"}:
            self.cursor = (event.x, event.y)

    async def run(self, line: str) -> ExecResult:
        command = parse_line(line, width=self.frame.width, height=self.frame.height)
        assert isinstance(command, Command)
        return await self.executor.execute(command, self.frame)


@pytest.fixture
def desktop(monkeypatch: pytest.MonkeyPatch) -> Receiver:
    return Receiver(monkeypatch)


@pytest.mark.parametrize(("line", "change"), [
    ("move 599 300", "unplugged"),
    ("click 599 300", "resized"),
    ("scroll 599 300 0 120", "unavailable"),
    ("double 599 300", "stable"),
])
async def test_display_validation_at_motion_and_press_boundaries(
    desktop: Receiver,
    monkeypatch: pytest.MonkeyPatch,
    line: str,
    change: str,
) -> None:
    # The user selected the left display explicitly while the cursor is on the main display.
    desktop.cursor = (10.0, 20.0)
    display = desktop.frame.display
    main = DisplayGeometry(1, 0, 0, 1920, 1080)
    checks = 0

    def screens() -> list[DisplayGeometry]:
        nonlocal checks
        checks += 1
        if change == "unplugged":
            return [main]
        if desktop.events and change == "resized":
            resized = DisplayGeometry(2, -1280, -900, 1280, 900, scale=2, is_main=False)
            return [main, resized]
        if desktop.events and change == "unavailable":
            raise OSError("display enumeration unavailable")
        return [main, display]

    monkeypatch.setattr(worker, "list_displays", screens)
    result = await desktop.run(line)
    if change == "unplugged":
        assert result.error and not desktop.events and checks == 1
    elif change == "stable":
        assert result.injected and checks == 3 and desktop.cursor == (-401.0, -299.0)
        assert [e.kind for e in desktop.events[-4:]] == ["mouse_down", "mouse_up"] * 2
    else:
        assert result.error and checks == 2 and len(desktop.events) > 1
        assert all(e.kind == "mouse_move" for e in desktop.events)


@pytest.mark.parametrize("guard_cost", [0.0, 0.008])
async def test_global_retina_motion_accelerates_and_brakes_within_budget(desktop: Receiver, guard_cost: float) -> None:
    desktop.guard_cost = guard_cost
    start = desktop.cursor
    result = await desktop.run("move 599 300")
    assert result.injected and result.events == desktop.events
    assert all(event.kind == "mouse_move" for event in result.events)
    assert desktop.cursor == (-401.0, -299.0)
    points = [start, *((event.x, event.y) for event in result.events)]
    lengths = [math.dist(a, b) for a, b in zip(points, points[1:])]
    assert len(lengths) >= 8
    assert 0 < lengths[0] < lengths[len(lengths) // 2] > lengths[-1] > 0
    assert sum(lengths) == pytest.approx(math.dist(start, desktop.cursor))
    assert max(lengths) < sum(lengths) / 5
    assert 0.08 <= desktop.elapsed <= 0.2


async def test_nearby_target_gets_a_single_native_event_and_no_delay(desktop: Receiver) -> None:
    result = await desktop.run("move 50 50")
    assert result.injected and desktop.cursor == (-1499.0, -799.0)
    assert len(desktop.events) == 1 and desktop.elapsed == 0


@pytest.mark.parametrize("invalid", [None, (math.nan, 1), (1, math.inf), OSError("locked")])
async def test_lost_initial_position_never_moves_to_an_assumed_origin(
    desktop: Receiver,
    monkeypatch: pytest.MonkeyPatch,
    invalid: object,
) -> None:
    monkeypatch.setattr(worker, "cursor_position", Mock(side_effect=[invalid]))
    result = await desktop.run("click 599 300")
    assert result.error and not result.injected and desktop.executor.uncertain
    assert not desktop.events


@pytest.mark.parametrize("line", ["drag 210 120 210 120", "scroll 210 120 0 0"])
async def test_empty_gestures_cannot_become_an_accidental_click_or_a_success(desktop: Receiver, line: str) -> None:
    result = await desktop.run(line)
    assert result.error and not result.injected and not desktop.events


async def test_lost_position_during_hover_stops_even_if_the_cursor_later_recovers(
    desktop: Receiver,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    read = Mock(side_effect=[desktop.cursor, OSError("desktop unavailable"), (-1497.0, -799.0)])
    monkeypatch.setattr(worker, "cursor_position", read)
    result = await desktop.run("click 51 50")
    assert result.error and not result.injected and read.call_count == 2
    assert [event.kind for event in desktop.events] == ["mouse_move"]


async def test_delayed_native_readback_does_not_repost_or_click_early(
    desktop: Receiver,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    start = desktop.cursor
    monkeypatch.setattr(worker, "cursor_position", lambda: start if desktop.elapsed < 0.023 else desktop.cursor)
    result = await desktop.run("click 51 50")
    assert result.injected and 0.023 <= desktop.elapsed < 0.036
    assert [e.kind for e in desktop.events] == ["mouse_move", "mouse_down", "mouse_up"]
    assert all(e.x is None and e.y is None for e in desktop.events[1:])


@pytest.mark.parametrize("failure", ["monitor", "takeover", "drift", "secure"])
async def test_no_press_after_losing_control_during_hover(desktop: Receiver, failure: str) -> None:
    def interrupt() -> None:
        if failure == "monitor":
            desktop.executor.monitor.error = "lost monitor"
        elif failure == "takeover":
            desktop.executor.killswitch.trigger("session stopped")
        elif failure == "drift":
            desktop.cursor = (-1120, -720)
        else:
            desktop.focus = worker.InputFocus(secure=True)

    desktop.on_wait = interrupt
    result = await desktop.run("click 51 50")
    assert not result.injected and result.error
    assert [event.kind for event in desktop.events] == ["mouse_move"]
    assert desktop.executor.killswitch.stopped
    assert not desktop.executor.held.button


async def test_cancelling_mid_drag_releases_at_the_current_cursor(desktop: Receiver) -> None:
    def cancel() -> None:
        if desktop.events[-1].kind == "mouse_drag":
            raise asyncio.CancelledError

    desktop.on_wait = cancel
    with pytest.raises(asyncio.CancelledError):
        await desktop.run("drag 51 50 599 300")
    assert [event.kind for event in desktop.events] == ["mouse_move", "mouse_down", "mouse_drag", "mouse_up"]
    assert desktop.events[-1].x is None and desktop.events[-1].y is None
    assert desktop.cursor != (-401.0, -299.0)
    assert not desktop.executor.held.button


async def test_held_right_button_stays_down_through_all_move_samples(desktop: Receiver) -> None:
    assert (await desktop.run("hold mouse right")).injected
    result = await desktop.run("move 599 300")
    assert result.injected and desktop.executor.held.button == "right"
    assert len(result.events) > 1 and all(event.kind == "mouse_drag" for event in result.events)
    assert (await desktop.run("release mouse")).injected
    assert all(event.button == "right" for event in desktop.events)
    assert desktop.events[-1].kind == "mouse_up" and not desktop.executor.held.button


async def test_invalid_nested_gesture_only_releases_held_button(desktop: Receiver) -> None:
    assert (await desktop.run("hold mouse right")).injected
    result = await desktop.run("click 599 300")
    assert result.error and not result.injected
    assert [(e.kind, e.button) for e in desktop.events] == [("mouse_down", "right"), ("mouse_up", "right")]


async def test_takeover_while_picking_up_a_drag_releases_before_the_first_drag_sample(desktop: Receiver) -> None:
    def interrupt() -> None:
        if desktop.executor.held.button:
            desktop.executor.killswitch.trigger("physical input")

    desktop.on_wait = interrupt
    result = await desktop.run("drag 51 50 599 300")
    assert result.error and not result.injected
    assert [event.kind for event in desktop.events] == ["mouse_move", "mouse_down", "mouse_up"]
    assert desktop.events[-1].x is None and not desktop.executor.held.button
    assert desktop.elapsed < 0.032


async def test_focus_guard_stops_a_long_approach_before_the_target(desktop: Receiver) -> None:
    def protect() -> None:
        if len(desktop.events) == 2:
            desktop.focus = worker.InputFocus(secure=True)

    desktop.on_wait = protect
    result = await desktop.run("click 599 300")
    assert result.error and not result.injected and desktop.executor.blocked
    assert [event.kind for event in desktop.events] == ["mouse_move", "mouse_move"]
    assert desktop.cursor != (-401.0, -299.0)


@pytest.mark.parametrize("action", ["click 599 300 right x2", "drag 49 50 599 300"])
async def test_quartz_posts_tagged_motion_and_buttons_at_the_observed_point(
    desktop: Receiver,
    monkeypatch: pytest.MonkeyPatch,
    action: str,
) -> None:
    """Use the pinned Quartz encoder and monitor with an in-memory WindowServer."""
    quartz = Mock()
    received: list[SimpleNamespace] = []
    monitor = desktop.executor.monitor

    def mouse_event(source: object, kind: object, point: tuple[float, float], button: object) -> SimpleNamespace:
        return SimpleNamespace(kind=kind, point=point, button=button, fields={})

    def receive(tap: object, event: SimpleNamespace) -> None:
        assert tap is quartz.kCGHIDEventTap
        received.append(event)
        tagged = event.fields[quartz.kCGEventSourceUserData] == OUR_TAG
        if event.kind in {quartz.kCGEventMouseMoved, quartz.kCGEventLeftMouseDragged}:
            monitor.handle("mouse_move", None, tagged)
            desktop.cursor = event.point
        else:
            monitor.handle("mouse_down", None, tagged)
            assert event.point == desktop.cursor

    quartz.CGEventCreateMouseEvent.side_effect = mouse_event
    quartz.CGEventGetLocation.side_effect = lambda event: SimpleNamespace(x=desktop.cursor[0], y=desktop.cursor[1])
    quartz.CGEventSetIntegerValueField.side_effect = lambda event, key, value: event.fields.update({key: value})
    quartz.CGEventSetFlags.side_effect = lambda event, flags: setattr(event, "flags", flags)
    quartz.CGEventPost.side_effect = receive
    monkeypatch.setitem(sys.modules, "Quartz", quartz)
    backend = QuartzBackend()
    monkeypatch.setattr(worker, "cursor_position", backend._cursor)
    desktop.executor.backend = worker.FilteredInput(backend.post, desktop.executor.input_blocked)
    desktop.executor.held.keys.append("shift")
    result = await desktop.run(action)
    assert result.injected and not monitor.user_events
    assert desktop.cursor == (-401.0, -299.0)
    assert len(received) == len(result.events) > 8
    assert all(event.flags == desktop.executor.held.flags != 0 for event in received)
    if action.startswith("click"):
        assert all(e.kind is quartz.kCGEventMouseMoved for e in received[:-4])
        assert [e.kind for e in received[-4:]] == [quartz.kCGEventRightMouseDown, quartz.kCGEventRightMouseUp] * 2
        assert all(e.button is quartz.kCGMouseButtonRight for e in received[-4:])
        assert [e.fields[quartz.kCGMouseEventClickState] for e in received[-4:]] == [1, 1, 2, 2]
    else:
        assert received[0].kind is quartz.kCGEventMouseMoved
        assert received[1].kind is quartz.kCGEventLeftMouseDown
        assert all(e.kind is quartz.kCGEventLeftMouseDragged for e in received[2:-1])
        assert received[-1].kind is quartz.kCGEventLeftMouseUp
    assert not backend.buttons_down and not desktop.executor.held.button
