# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Exercise a complete, editor-independent tool request inside a private workspace."""

from __future__ import annotations

import json
import re
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import Mock

import pytest

HAS_RUNTIME = find_spec("openskydive") is not None
pytestmark = [pytest.mark.integration, pytest.mark.skipif(not HAS_RUNTIME, reason="Optional speech worker")]

if HAS_RUNTIME:
    from jiuwenswarm.channels.desktop.electron import jiuwendive_actions as actions
    from jiuwenswarm.channels.desktop.electron import jiuwendive_editor as editor
    from jiuwenswarm.channels.desktop.electron import jiuwendive_native as native
    from jiuwenswarm.channels.desktop.electron import jiuwendive_worker as worker
    from tests.electron.test_jiuwendive_worker import Replay, direct_replay, replay


@pytest.mark.parametrize("text", [
    "帮我做一个计分牌", "做个倒计时工具", "写个计算器", "开发一个双队记分牌网页",
    "实现一个单位换算器", "制作一个抽签工具", "build me a timer", "make a tip calculator",
])
def test_explicit_wish_is_a_bounded_content_task(text: str) -> None:
    action = actions.offline_wish(text)
    assert action and action.kind == "offline_tool" and set(action.params) == {"request"}


@pytest.mark.parametrize("text", [
    "新建一个文件", "帮我做一个工具", "请分析倒计时工具的设计", "不要做计时器", "帮我开发一个工具吗？",
    "请写一篇关于计分牌的文章", "帮我在 VS Code 做个计时器", "打开计算器", "做个计算器，然后执行",
    "新建 ../tool.html", "请创建项目", "开发后端新闻网站", "开发一个能登录的客户端", "发送一个工具",
    "输入“做个计算器”", "做个计算器，替换现有文件", "用 Python 开发一个计时器", "Create a timer then open it",
    "Make a calculator app and run it", "Build a tool to send money", "Make a Windows desktop app",
    "做一个能安装环境的应用", "创建一个清理文件的工具", "做一个修改配置的应用",
    "写一个查天气的应用", "做一个实时汇率换算器", "开发一个天气预报工具",
    "Build a weather app", "Make an online calendar", "Create a page that shows live prices",
])
def test_wish_never_infers_an_editor_or_a_second_action(text: str) -> None:
    assert actions.offline_wish(text) is None


async def test_wish_delivers_two_interactive_pages_without_editor_and_without_run(
    direct_replay: Replay, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = Mock()

    async def stream(messages, **kwargs):
        assert not kwargs.get("images")
        assert messages[-1].content == "做一个计分牌"
        yield '```json\n{"kind":"counters","title":"记分牌","fields":["A","B"]}\n```'

    provider.stream = stream
    session = worker.DesktopSession(worker.settings())
    session.provider = provider
    forbidden = Mock(side_effect=AssertionError("must not require VS Code"))
    monkeypatch.setattr(editor, "_find_client", forbidden)
    a, b = [json.loads(await session.perform("帮我做一个计分牌"))["artifact"] for _ in range(2)]
    assert a != b and not direct_replay.events and not direct_replay.prompts
    for name in (a, b):
        assert re.fullmatch(r"JD-[0-9a-f]{16}\.html", name)
        content = (tmp_path / "Tools" / name).read_text("utf-8")
        assert "记分牌" in content and "Content-Security-Policy" in content and "addEventListener" in content
    forbidden.assert_not_called()


@pytest.mark.parametrize("fault", ["stopped", "symlink", "collision", "redirect", "oversized", "empty"])
async def test_artifact_storage_is_exclusive_and_cancellable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fault: str,
) -> None:
    root = tmp_path / "workspace"
    root.mkdir()
    other = tmp_path / "other"
    other.mkdir()
    link = root / "Tools"
    target = link / ("JD-" + "a" * 16 + ".html")
    if fault in {"symlink", "redirect"}:
        try:
            if fault == "redirect":
                root = tmp_path / "redirect"
                root.symlink_to(other, target_is_directory=True)
            else:
                link.symlink_to(other, target_is_directory=True)
        except OSError:
            pytest.skip("No symlink permission")
    if fault == "collision":
        monkeypatch.setattr(editor.secrets, "token_hex", lambda n: "a" * (2 * n))
        link.mkdir()
        target.write_text("original", encoding="utf-8")
    content = {"oversized": "中" * 180000, "empty": ""}.get(fault, "test")
    with pytest.raises((OSError, ValueError)):
        await editor.save_offline_tool(root, content, lambda: fault == "stopped")
    if fault == "collision":
        assert target.read_text("utf-8") == "original"
    assert not list(other.iterdir())


async def test_tool_generation_failure_never_runs_visual_actions(
    direct_replay: Replay, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def broken(*args):
        raise ValueError("untrusted model output")

    monkeypatch.setattr(native, "generate_source", broken)
    session = worker.DesktopSession(worker.settings())
    assert "未写文件" in json.loads(await session.perform("做个倒计时工具"))["notice"]
    assert not (tmp_path / "Tools").exists() and not direct_replay.events and not direct_replay.prompts
