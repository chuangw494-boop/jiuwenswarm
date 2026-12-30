# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Distinguish ending voice input from interrupting a desktop action."""

from importlib.util import find_spec

import pytest

HAS_RUNTIME = find_spec("openskydive") is not None
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not HAS_RUNTIME, reason="Requires the optional Open Skydive runtime"),
]

if HAS_RUNTIME:
    from jiuwenswarm.channels.desktop.electron import jiuwendive_worker as worker


@pytest.mark.parametrize("speech", [
    "停止", "关闭", "请停止！", "请你关闭吧。", "停止监听", "结束监听", "关闭语音监听", "结束语音控制",
    "退出桌面控制", "麻烦你关闭九问 Dive。", "关闭jiuwendive", "帮我把 Jiu Wen Dive 关掉",
    "Stop.", " CLOSE! ", "please stop now", "Stop listening, please.", "end voice control",
    "close Jiuwen Dive", "Please turn off JIUWENDIVE!", "exit desktop control", "stop 九问 Dive",
])
def test_only_explicit_close_commands_end_listening_and_preempt_actions(speech: str) -> None:
    assert worker.close_requested(speech)
    assert worker.stop_requested(speech)
    assert worker.stop_requested(speech, stop_only=True)


@pytest.mark.parametrize("speech", [
    "取消", "不要", "听一下", "先听一", "停止当前任务", "停止操作", "停一下", "停", "暂停", "别动",
    "请先停一下。", "暂停当前任务", "取消控制", "暂停监听", "请你先停止一下", "停止当前操作",
    "打开应用，停一下。", "请停止。打开浏览器", "cancel", "pause", "pause listening",
    "Please stop the current task.", "cancel this action", "Stop, open Safari",
])
def test_veto_interrupts_the_action_and_keeps_listening(speech: str) -> None:
    assert not worker.close_requested(speech)
    assert worker.stop_requested(speech)
    assert worker.stop_requested(speech, stop_only=True)


@pytest.mark.parametrize("speech", [
    "", "不要停止", "别关闭监听", "不要关闭九问 Dive", "只有我说关闭才停止",
    "“关闭”", "输入关闭", "输入“停止监听”", "关闭当前窗口", "关闭浏览器", "关闭 jiuwendive.txt",
    "按下关闭按钮", "是否关闭？", "关闭？", "听一下这段录音", "停止播放音乐", "打开应用\n关闭",
    "don't stop", "Do not stop listening.", '"stop"', "type close", "Close the current tab",
    "stop recording", "stop listening?", "close jiuwendive.exe", "close Jiuwen Dive and open Notes",
])
def test_negations_dictation_questions_and_other_tasks_never_close_listening(speech: str) -> None:
    assert not worker.close_requested(speech)
