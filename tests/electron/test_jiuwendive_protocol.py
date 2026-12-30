"""Exercise the worker protocol and platform name resolution without a live desktop."""

from __future__ import annotations

import asyncio
import base64
import json
import os
import sys
import threading
from importlib.util import find_spec
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest

HAS_OPENSKYDIVE = find_spec("openskydive") is not None
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not HAS_OPENSKYDIVE, reason="Requires the optional Open Skydive runtime"),
]

if HAS_OPENSKYDIVE:
    from openskydive.commands import Command, parse_line
    from openskydive.safety import KillSwitch

    from jiuwenswarm.channels.desktop.electron import jiuwendive_worker as worker
    from jiuwenswarm.channels.desktop.electron.jiuwendive_speech import repair_technical_speech


@pytest.mark.parametrize(("heard", "other", "expected"), [
    ("新建一个 python 文", "", "新建一个 Python 文件"),
    ("新建一个 type script 文件", "", "新建一个 TypeScript 文件"),
    ("创建一个 pison 文件", "创建一个 python 文", "创建一个 Python 文件"),
    ("用 pythn 写一个计算器", "用 python 写一个计算", "用 Python 写一个计算器"),
    ("用 pythn 写一个计算器", "帮我打开终端", "用 pythn 写一个计算器"),
    ("新建 javasscript 文", "新建 javascrippt 文", "新建 JavaScript 文件"),
    ("搜索 pythn 插件", "安装 python 插件", "搜索 pythn 插件"),
    ("创建一个 typscript 文件", "创建一个 java 文件", "创建一个 typscript 文件"),
    ("帮我安装 python 插", "", "帮我安装 Python 插件"),
])
def test_local_reread_changes_only_the_technical_term(heard: str, other: str, expected: str) -> None:
    check = Mock(return_value=other)
    assert repair_technical_speech(heard, check) == expected
    assert check.call_count == int(bool(other))


@pytest.mark.parametrize("text", [
    "输入“创建一个 pythn 文件”", "安装 ms-python.pythn 插件", "安装微软的 pythn 插件", "运行程序",
    "停止", "别运行", "不要新建 pythn 文件", "打开浏览器搜索 python", "新建 hello.pythn",
    "新建 pythn 文件然后运行", "打开文件夹", "创建一个 Python 文件，命名为 calc.py",
])
def test_no_second_pass_over_commands_or_literal_content(text: str) -> None:
    check = Mock(side_effect=AssertionError("unexpected second pass"))
    assert repair_technical_speech(text, check) == text


def test_worker_flushes_each_status_before_reading_another_command() -> None:
    output = Mock()
    worker.write_status(output, "ready")
    worker.write_status(output, '{"question":"请选择"}')
    assert output.method_calls == [
        call.write("ready\n"),
        call.flush(),
        call.write('{"question":"请选择"}\n'),
        call.flush(),
    ]


@pytest.mark.parametrize("tail", [b"", b"broken\n", b"42", b"0" * 65536 + b"\n"])
def test_invalid_or_incomplete_input_stops_the_session(tail: bytes) -> None:
    stream = BytesIO(b'{"listening":true}\n' + tail)
    accept = Mock()
    stop = Mock()
    worker.read_commands(stream, accept, stop)
    accept.assert_called_once_with({"listening": True})
    stop.assert_called_once_with()
    assert stream.closed


@pytest.mark.parametrize(("spoken", "label"), [
    ("chrome", "google chrome"),
    ("ms excel", "excel"),
    ("vs code", "visual studio code"),
    ("企业微信", "企业微信"),
])
def test_shortcut_resolution_has_no_launch_side_effect(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, spoken: str, label: str,
) -> None:
    from openskydive.act import windows

    start = Mock()
    monkeypatch.setattr(windows, "os", SimpleNamespace(environ={"APPDATA": str(tmp_path)}, startfile=start))
    menu = tmp_path / "Microsoft" / "Windows" / "Start Menu" / "Programs"
    menu.mkdir(parents=True)
    shortcut = menu / f"{label}.lnk"
    shortcut.touch()
    launch = worker.windows_launcher(spoken)
    start.assert_not_called()
    launch()
    start.assert_called_once_with(str(shortcut))


def test_unidentified_foreground_window_rejects_input_before_ui_query(monkeypatch: pytest.MonkeyPatch) -> None:
    automation = Mock()
    monkeypatch.setattr(worker, "windows_automation", lambda: automation)
    monkeypatch.setitem(sys.modules, "win32gui", Mock(GetForegroundWindow=Mock(return_value=0)))
    processes = Mock()
    monkeypatch.setitem(sys.modules, "win32process", processes)
    assert worker.windows_focus().secure
    automation.GetFocusedElement.assert_not_called()
    processes.GetWindowThreadProcessId.assert_not_called()


@pytest.mark.parametrize("speech", [
    "停止录制，保存文件", "打开应用，停止播放音乐。", "Stop recording, save the file.", "Search for bus stops.",
    "听一下这段录音", "输入“听一下”", "搜索如何停止操作", "打开文件然后停止下载",
])
def test_stop_inside_a_task_does_not_cancel_the_session(speech: str) -> None:
    assert not worker.stop_requested(speech)


def test_streaming_asr_bounds_quiet_lead_in_and_keeps_soft_onset_and_pauses(monkeypatch: pytest.MonkeyPatch) -> None:
    np = pytest.importorskip("numpy")
    recognizer = Mock()
    recognizer.create_stream.side_effect = Mock
    recognizer.is_ready.return_value = False
    recognizer.get_result.return_value = "识别结果"
    model = SimpleNamespace(from_paraformer=Mock(return_value=recognizer))
    monkeypatch.setitem(sys.modules, "sherpa_onnx", SimpleNamespace(OnlineRecognizer=model))
    transcriber = worker.LocalTranscriber(Path("unused"))

    def feed(samples: list[int], final: bool = False) -> str:
        data = np.asarray(samples, dtype="<i2").tobytes()
        return transcriber.decode(base64.b64encode(data).decode("ascii"), final)

    first = transcriber.stream
    assert feed([8, -8] * 8000 + [12, -10]) == ""
    first.accept_waveform.assert_not_called()
    assert feed([16, -16, -32768, 500]) == "识别结果"
    rate, wave = first.accept_waveform.call_args.args
    assert rate == 16000 and len(wave) == 2560 + 2
    assert not np.any(wave[:-322])
    np.testing.assert_array_equal(wave[-6:] * 32768, [12, -10, 16, -16, -32768, 500])
    assert feed([0, 8, -8, 0], final=True) == "识别结果"
    np.testing.assert_array_equal(first.accept_waveform.call_args_list[1].args[1] * 32768, [0, 8, -8, 0])
    assert len(first.accept_waveform.call_args.args[1]) == 15996
    first.input_finished.assert_called_once()

    following = transcriber.stream
    assert following is not first
    assert feed([8, -8] * 1000, final=True) == ""
    following.accept_waveform.assert_not_called()
    assert feed([24, 500]) == "识别结果"
    _, wave = following.accept_waveform.call_args.args
    assert len(wave) == 2562 and not np.any(wave[:2560])
    assert feed([0] * 3000 + [-32768] + [1] * 3000) == "识别结果"
    assert feed([0] * 5000, final=True) == "识别结果"
    assert len(following.accept_waveform.call_args.args[1]) == 8000
    last = transcriber.stream
    assert feed([32] + [0] * 32000, final=True) == "识别结果"
    assert len(last.accept_waveform.call_args.args[1]) == 6400
    assert not transcriber.samples
    for _ in range(8):
        feed([500] * 16000)
    assert transcriber.samples is None
    assert feed([], final=True) == "识别结果"
    assert transcriber.samples == bytearray()


@pytest.mark.parametrize(("after", "changed_at", "changed", "submit", "ready"), [
    (0.08, 0.06, False, False, False),
    (0.20, 0.03, False, False, True),
    (0.20, 0.03, True, False, False),
    (0.30, 0.32, False, False, False),
    (0.34, None, False, False, False),
    (0.46, None, False, False, True),
    (0.38, 0.05, False, True, False),
    (0.65, 0.20, False, True, True),
    (0.75, 0.60, False, True, False),
    (1.00, None, False, True, False),
    (1.51, None, False, True, True),
])
def test_early_replan_needs_a_changed_image_and_a_later_quiet_sample(
    after: float, changed_at: float | None, changed: bool, submit: bool, ready: bool,
) -> None:
    frame = SimpleNamespace(t=2.0 + after, changed=changed)
    change = None if changed_at is None else 2.0 + changed_at
    assert worker._settled(frame, 2.0, change, submit=submit) is ready


@pytest.mark.parametrize("spelling", ["return", "enter", "Return"])
def test_upstream_normalizes_submit_key_to_one_return(spelling: str) -> None:
    command = parse_line(f"press {spelling}", width=160, height=100)
    assert isinstance(command, Command)
    assert command.args["keys"] == ["return"]


@pytest.mark.asyncio
async def test_mac_activation_requires_unambiguous_foreground_app(monkeypatch: pytest.MonkeyPatch) -> None:
    workspace = Mock()
    app_kit = Mock(NSApplicationActivateIgnoringOtherApps=1)
    app_kit.NSWorkspace.sharedWorkspace.return_value = workspace
    monkeypatch.setitem(sys.modules, "AppKit", app_kit)
    foundation = Mock()
    run_loop = foundation.NSRunLoop.currentRunLoop.return_value
    monkeypatch.setitem(sys.modules, "Foundation", foundation)
    editor = Mock()
    editor.bundleURL.return_value.path.return_value = "/Applications/TextEdit.app"
    editor.localizedName.return_value = "文本编辑"
    missing_path = Mock()
    missing_path.bundleURL.return_value.path.return_value = None
    workspace.runningApplications.return_value = [missing_path, editor, editor]
    assert not await worker.activate_app("TextEdit", KillSwitch())
    assert not await worker.activate_app("/Applications/TextEdit.app", KillSwitch())
    editor.activateWithOptions_.assert_not_called()
    workspace.launchApplication_.assert_not_called()
    workspace.runningApplications.return_value = [missing_path, editor]
    workspace.frontmostApplication.side_effect = [None, editor]
    assert await worker.activate_app("文本编辑", KillSwitch())
    editor.activateWithOptions_.assert_called_once()
    assert run_loop.runUntilDate_.call_count == 2
    kill = KillSwitch()
    run_loop.runUntilDate_.side_effect = lambda date: kill.trigger("interrupted")
    workspace.frontmostApplication.side_effect = [editor]
    assert not await worker.activate_app("TextEdit", kill)


@pytest.mark.parametrize("message", [
    {}, {"listening": 1}, {"audio": "AAA="}, {"final": True}, {"audio": 13, "final": True},
    {"audio": "AA==", "final": True}, {"audio": "invalid", "final": True},
    {"audio": "AAA=", "final": 1}, {"audio": "", "final": False},
    {"audio": "AAA=", "final": False, "extra": 1},
    {"audio": base64.b64encode(b"x" * 32770).decode(), "final": True},
])
def test_reject_invalid_audio_before_it_reaches_the_speech_model(message: dict) -> None:
    assert not worker.valid_audio(message)


@pytest.mark.asyncio
async def test_generated_tool_keeps_real_command_pipe_open_until_explicit_stop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    artifact = '{"artifact": "JD-0123456789abcdef.html"}'
    delivered = []
    replies = []
    finished = threading.Event()

    async def perform(text: str) -> str:
        delivered.append(text)
        return artifact if len(delivered) == 1 else '{"notice": "ready"}'

    session = SimpleNamespace(
        loop=asyncio.get_running_loop(), executor=None, kill=KillSwitch(), listening=False, takeover=False,
        perform=perform, stop=finished.set,
    )
    raw, writing = os.pipe()
    with os.fdopen(raw, "rb") as input_pipe, os.fdopen(writing, "wb", buffering=0) as writer:
        monkeypatch.setattr(worker, "sys", SimpleNamespace(stdin=input_pipe))
        followups = iter(["做一个计算器", "查看当前页面", "停止"])

        def send(response: str) -> None:
            replies.append(response)
            if response == "ready":
                writer.write(b'{"listening": true}\n')
            if response != "voiceStop":
                writer.write((json.dumps(next(followups)) + "\n").encode())

        await asyncio.wait_for(worker.converse(session, None, send), timeout=4)
    assert await asyncio.to_thread(finished.wait, 2)
    assert replies == ["ready", artifact, '{"notice": "ready"}', "voiceStop"]
    assert delivered == ["做一个计算器", "查看当前页面"]


@pytest.mark.asyncio
async def test_fresh_utterance_preempts_completed_artifact_before_reveal() -> None:
    queue = asyncio.Queue()

    async def perform(_: str) -> str:
        queue.put_nowait(None)
        return '{"artifact": "JD-0123456789abcdef.html"}'

    session = SimpleNamespace(listening=True, takeover=False, perform=perform, executor=None)
    assert await worker.run_turn(session, queue, "做个倒计时工具") == "superseded"


def test_valid_streaming_audio_and_empty_final_chunk() -> None:
    chunk = base64.b64encode(b"x" * 32768).decode()
    assert worker.valid_audio({"audio": chunk, "final": False})
    assert worker.valid_audio({"audio": "AAA=", "final": True})
    assert worker.valid_audio({"audio": "", "final": True})


@pytest.mark.asyncio
@pytest.mark.parametrize(("message", "reply"), [
    ({"stopOnly": "停一下"}, "interrupted"),
    ({"stopOnly": "关闭"}, "voiceStop"),
    ({"stopOnly": "继续"}, "superseded"),
    ({"audio": "AAA=", "final": False}, "superseded"),
    ({"audio": "AA==", "final": True}, "rejected"),
])
async def test_incoming_audio_or_stop_preempts_pending_planner(message: dict, reply: str) -> None:
    queue: asyncio.Queue = asyncio.Queue()
    cancelled = asyncio.Event()

    async def pending(_: str) -> str:
        try:
            queue.put_nowait(message)
            await asyncio.Future()
        finally:
            cancelled.set()

    session = SimpleNamespace(listening=True, takeover=False, perform=pending, executor=None)
    assert await worker.run_turn(session, queue, "打开日历") == reply
    assert cancelled.is_set()
    if "audio" in message and reply == "superseded":
        assert queue.get_nowait() == message
    assert queue.empty()
