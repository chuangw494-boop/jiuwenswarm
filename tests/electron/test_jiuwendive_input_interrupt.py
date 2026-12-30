# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Verify cancellation at the last input boundary on an isolated, simulated desktop."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from importlib.util import find_spec
from typing import BinaryIO
from unittest.mock import Mock

import pytest

HAS_RUNTIME = find_spec("openskydive") is not None
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not HAS_RUNTIME, reason="Requires the optional Open Skydive runtime"),
]

if HAS_RUNTIME:
    from openskydive.act.events import OSEvent

    from jiuwenswarm.channels.desktop.electron import jiuwendive_controls as controls
    from jiuwenswarm.channels.desktop.electron import jiuwendive_worker as worker
    from tests.electron.test_jiuwendive_pointer import Receiver, desktop
    from tests.electron.test_jiuwendive_worker import Replay, _conversation, _write, direct_replay, replay


@pytest.mark.parametrize("fault", ["moved", "hidden", "error", "cursor", "stop", "speech", "monitor"])
async def test_hover_invalidates_a_named_button_without_click_retry_or_suffix(
    direct_replay: Replay, monkeypatch: pytest.MonkeyPatch, fault: str,
) -> None:
    screen = direct_replay
    session = worker.DesktopSession(worker.settings())
    positions = []

    def lookup(*_: object) -> tuple[int, int] | None:
        positions.append(screen.position)
        if len(positions) < 3:
            return 110, 70
        if fault == "moved":
            return 120, 70
        if fault == "hidden":
            return None
        if fault == "error":
            raise OSError("fixture unavailable")
        if fault == "cursor":
            screen.position = (10, 20)
        if fault == "stop":
            session.stop()
        if fault == "speech":
            session.executor.killswitch.trigger("new speech")
        if fault == "monitor":
            session.monitor.error = "monitor unavailable"
        return 110, 70

    monkeypatch.setattr(controls, "control_point", lookup)
    result = await session.perform("点击确定按钮，然后按回车")
    assert result in {"uncertain", "interrupted", "superseded"}
    assert positions == [(10, 20), (10, 20), (110.5, 70.5)]
    assert screen.events and all(kind == "mouse_move" for kind, _ in screen.events)
    assert not screen.prompts and session.executor is None


@pytest.mark.parametrize("moved", [True, False])
async def test_named_target_on_large_screen_still_rechecks_after_hover(
    direct_replay: Replay, monkeypatch: pytest.MonkeyPatch, moved: bool,
) -> None:
    screen = direct_replay
    checks = []

    def limit(*args):
        assert args[-1] is True
        raise controls.ControlTreeLimit

    def guard(focus):
        checks.append(screen.position)
        return not moved or len(checks) == 1

    def verify(current, label, points, stopped):
        assert not stopped() and label.startswith("右上角")
        assert points == [(110.5, 40.5)]
        return points[0], guard

    monkeypatch.setattr(controls, "control_point", limit)
    monkeypatch.setattr(controls, "screen_candidates", lambda jpeg, label: [(110 / 160, 40 / 100)])
    monkeypatch.setattr(controls, "screen_button", verify)
    status = await worker.DesktopSession(worker.settings()).perform("点击右上角的导入按钮")
    assert status == ("uncertain" if moved else "done")
    assert checks == [(10, 20), (110.5, 40.5)]
    assert [kind for kind, _ in screen.events if kind != "mouse_move"] == (
        [] if moved else ["mouse_down", "mouse_up"]
    )
    assert not screen.prompts


@pytest.mark.parametrize("changed", [True, False])
async def test_double_click_checks_the_label_after_the_first_release(
    direct_replay: Replay, monkeypatch: pytest.MonkeyPatch, changed: bool,
) -> None:
    screen = direct_replay
    checks = []

    def lookup(*_: object) -> tuple[int, int] | None:
        checks.append(screen.events[-1][0] if screen.events else None)
        if changed and checks[-1] == "mouse_up":
            return None
        return 110, 70

    monkeypatch.setattr(controls, "control_point", lookup)
    result = await worker.DesktopSession(worker.settings()).perform("双击确定按钮")
    assert result == ("uncertain" if changed else "done")
    assert checks == [None, None, "mouse_move", "mouse_up"]
    assert [kind for kind, _ in screen.events if kind != "mouse_move"] == ["mouse_down", "mouse_up"] * (
        1 if changed else 2
    )
    assert not screen.prompts


@pytest.mark.parametrize("line", ["press shift+a", 'type "' + "a" * 220 + '"', "click 51 50"])
async def test_task_cancel_during_last_focus_check_only_releases_held_input(
    desktop: Receiver, monkeypatch: pytest.MonkeyPatch, line: str,
) -> None:
    def focus() -> worker.InputFocus:
        if desktop.events:
            asyncio.current_task().cancel()
        return desktop.focus

    monkeypatch.setattr(worker, "focused_input", focus)
    with pytest.raises(asyncio.CancelledError):
        await asyncio.create_task(desktop.run(line))
    kinds = [event.kind for event in desktop.events]
    assert kinds == {"press": ["key_down", "key_up"], "type": ["unicode"], "click": ["mouse_move"]}[line.split()[0]]
    assert not desktop.executor.held.keys and not desktop.executor.held.button


@pytest.mark.parametrize("message", ["停止", {"stopOnly": "请停一下"}, None])
async def test_reader_preempts_a_synchronous_key_chord_before_the_main_loop_can_schedule(
    direct_replay: Replay, monkeypatch: pytest.MonkeyPatch, message: object,
) -> None:
    original_read = worker.read_commands
    original_post = direct_replay.post
    channel = []

    def read(stream: BinaryIO, accept: Callable[[object], None], stop: Callable[[], None]) -> None:
        channel.append(accept)
        original_read(stream, accept, stop)

    def post(event: OSEvent) -> None:
        original_post(event)
        if event.kind == "key_down":
            channel[0](message)

    monkeypatch.setattr(worker, "read_commands", read)
    monkeypatch.setattr(direct_replay, "post", post)
    direct_replay.replies = ["press shift+a\n"]
    async with _conversation() as (writer, statuses):
        _write(writer, "按一下组合键")
        status = await statuses.get()
        if status == "superseded" and message is not None:
            status = await statuses.get()
        if message is None:
            assert status == "superseded"
        elif isinstance(message, dict):
            assert status == "interrupted"
            _write(writer, "关闭监听")
            assert await statuses.get() == "voiceStop"
        else:
            assert status == "voiceStop"
    assert direct_replay.events == [("key_down", "shift"), ("key_up", "shift")]
    assert len(direct_replay.prompts) == 1


@pytest.mark.parametrize("kind", ["mouse_down", "scroll", "key_down", "mouse_drag"])
async def test_manual_control_cancels_only_active_speech_and_preserves_the_next_turn(
    direct_replay: Replay, monkeypatch: pytest.MonkeyPatch, kind: str,
) -> None:
    session = worker.DesktopSession(worker.settings())
    monkeypatch.setattr(worker, "DesktopSession", lambda cfg: session)
    async with _conversation() as (writer, statuses):
        _write(writer, {"listening": True, "active": False})
        while not session.listening:
            await asyncio.sleep(0.001)
        session.monitor.handle(kind, None, tagged=False)
        assert not session.kill.stopped and not session.takeover
        _write(writer, {"listening": True, "active": True})
        while not session.speech_active:
            await asyncio.sleep(0.001)
        for _ in range(8):
            session.monitor.handle(kind, None, tagged=False)
        assert json.loads(await statuses.get()) == {"takeover": True}
        _write(writer, "把鼠标移到屏幕左上角")
        assert await statuses.get() == "interrupted"
        assert not direct_replay.posted and not session.kill.stopped
        _write(writer, {"resetAudio": True})
        assert await statuses.get() == "audioReset"
        _write(writer, "把鼠标移到屏幕正中间")
        assert await statuses.get() == "done"
        assert direct_replay.position == pytest.approx((80, 50), abs=1)
        _write(writer, "关闭监听")
        assert await statuses.get() == "voiceStop"


async def test_manual_click_cancels_a_stalled_route_before_an_executor_exists(
    direct_replay: Replay, monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = worker.DesktopSession(worker.settings())
    entered, drained = asyncio.Event(), asyncio.Event()
    original = worker.desktop_handoff

    async def stalled(text: str) -> str | None:
        if text != "等待":
            return await original(text)
        try:
            entered.set()
            await asyncio.Future()
        finally:
            drained.set()

    monkeypatch.setattr(worker, "DesktopSession", lambda cfg: session)
    monkeypatch.setattr(worker, "desktop_handoff", stalled)
    async with _conversation() as (writer, statuses):
        _write(writer, {"listening": True, "active": True})
        _write(writer, "等待")
        await entered.wait()
        assert not session.executor
        session.monitor.handle("mouse_down", None, tagged=False)
        assert json.loads(await statuses.get()) == {"takeover": True}
        assert await statuses.get() == "interrupted"
        assert drained.is_set() and not session.history
        _write(writer, {"resetAudio": True})
        assert await statuses.get() == "audioReset"
        _write(writer, "把鼠标移到屏幕正中间")
        assert await statuses.get() == "done"
        _write(writer, "关闭")
        assert await statuses.get() == "voiceStop"


async def test_recognizer_exception_discards_every_fragment_until_a_confirmed_reset(
    direct_replay: Replay, monkeypatch: pytest.MonkeyPatch,
) -> None:
    recognizer = Mock()
    recognizer.decode.side_effect = [RuntimeError("bad chunk"), "移到屏幕正中间"]
    monkeypatch.setenv("JIUWENDIVE_ASR_DIR", "stub")
    monkeypatch.setattr(worker, "LocalTranscriber", lambda directory: recognizer)
    async with _conversation("streaming") as (writer, statuses):
        _write(writer, {"listening": True, "active": True})
        for final in [False, True]:
            _write(writer, {"audio": "AAA=", "final": final})
            assert json.loads(await statuses.get()) == {"heard": None}
        _write(writer, "点击")
        assert await statuses.get() == "interrupted"
        assert not direct_replay.posted
        _write(writer, {"resetAudio": True})
        assert await statuses.get() == "audioReset"
        recognizer.reset.assert_called_once()
        _write(writer, {"audio": "AAA=", "final": True})
        assert json.loads(await statuses.get()) == {"heard": "移到屏幕正中间"}
        _write(writer, "移到屏幕正中间")
        assert await statuses.get() == "done"
        _write(writer, "关闭")
        assert await statuses.get() == "voiceStop"
    assert recognizer.decode.call_count == 2


@pytest.mark.parametrize("failure", ["blocked", "uncertain", "interrupted", RuntimeError("failed")])
async def test_an_action_error_is_not_retried_and_does_not_consume_the_next_request(
    direct_replay: Replay, monkeypatch: pytest.MonkeyPatch, failure: str | Exception,
) -> None:
    attempted = []

    async def perform(_session: object, text: str) -> str:
        attempted.append(text)
        if text == "下一句":
            return "done"
        if isinstance(failure, Exception):
            raise failure
        return failure

    monkeypatch.setattr(worker.DesktopSession, "perform", perform)
    async with _conversation() as (writer, statuses):
        _write(writer, {"listening": True, "active": True})
        _write(writer, "不确定的命令")
        assert await statuses.get() == ("uncertain" if isinstance(failure, Exception) else failure)
        for phrase in ["停一下", "听一下", "取消"]:
            _write(writer, phrase)
            assert await statuses.get() == "interrupted"
        _write(writer, "下一句")
        assert await statuses.get() == "done"
        _write(writer, "关闭")
        assert await statuses.get() == "voiceStop"
    assert attempted == ["不确定的命令", "下一句"]
