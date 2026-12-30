# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Replay isolated speech vetoes without opening a microphone or controlling a desktop."""

from __future__ import annotations

import asyncio
from importlib.util import find_spec
from types import SimpleNamespace

import pytest

HAS_RUNTIME = find_spec("openskydive") is not None
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not HAS_RUNTIME, reason="Requires the optional Open Skydive runtime"),
]

if HAS_RUNTIME:
    from jiuwenswarm.channels.desktop.electron import jiuwendive_worker as worker
    from tests.electron.test_jiuwendive_worker import Replay, _conversation, _write, replay


@pytest.mark.parametrize("speech", [
    "别", "请勿", "不要", "先别", "请 先 别。", "麻烦你先别再", "千万不要去…", "切勿！", "暂时禁止",
    "不要打", "先别用", "暂时不许", "请你先不要帮我", "DO NOT", "please don't.", "Don’t", "never",
])
def test_standalone_veto_or_incomplete_prefix_stops_before_planning(speech: str) -> None:
    assert worker.stop_requested(speech)
    assert worker.stop_requested(speech, stop_only=True)


@pytest.mark.parametrize("speech", [
    "不要安装插件", "不要打开终端", "请勿运行程序", "先别运行程序", "不许执行代码", "别调试", "不要点击",
    "请勿打扰", "别名", "不要紧。", "不要钱", "我没有说不要", "不要，打开日历", "搜索请勿打扰",
    "怎么让它不要继续运行", "输入“不要”", "「请勿」", "'不要'", "别名.txt", "不要.md", "请勿操作.py",
    "把变量命名为不要", "创建一个网页，不要运行", "请把这段文字改成“先别”", "print('do not')",
    "Do not run this file.", "please don't open the browser", "write ‘never’", '"don’t"', "never.txt",
])
def test_complete_sentences_and_literal_content_are_not_standalone_vetoes(speech: str) -> None:
    assert not worker.stop_requested(speech)
    assert not worker.stop_requested(speech, stop_only=True)


@pytest.mark.parametrize("fragment", ["不要晕", "千万不要余", "请勿空", "切勿小"])
def test_only_short_stop_probes_tolerate_a_single_unknown_final_syllable(fragment: str) -> None:
    assert not worker.stop_requested(fragment)
    assert worker.stop_requested(fragment, stop_only=True)
    assert not worker.stop_requested(fragment + "字", stop_only=True)
    assert not worker.stop_requested(f"“{fragment}”", stop_only=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("message", ["请勿", "先别用", {"stopOnly": "不要"}, {"stopOnly": "不要晕"}])
async def test_veto_discards_the_request_but_listens_for_an_explicit_close(
    replay: Replay, message: str | dict[str, str],
) -> None:
    async with _conversation() as (writer, statuses):
        _write(writer, message)
        assert await statuses.get() == "interrupted"
        _write(writer, "关闭监听")
        assert await statuses.get() == "voiceStop"
    assert not replay.prompts and not replay.events


@pytest.mark.asyncio
@pytest.mark.parametrize(("fragment", "expected"), [("不要晕", "interrupted"), ("不要紧", "superseded")])
async def test_short_probe_preempts_slow_work_without_replaying_it(fragment: str, expected: str) -> None:
    queue: asyncio.Queue[object] = asyncio.Queue()
    cancelled = asyncio.Event()

    async def pending(_: str) -> str:
        try:
            queue.put_nowait({"stopOnly": fragment})
            await asyncio.Future()
        finally:
            cancelled.set()

    session = SimpleNamespace(listening=True, takeover=False, perform=pending, executor=None)
    assert await worker.run_turn(session, queue, "打开日历") == expected
    assert cancelled.is_set()
