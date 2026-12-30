# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Separate code generation, file assistant creation and active desktop operations."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from dataclasses import replace
from importlib.util import find_spec
from pathlib import Path
from types import SimpleNamespace

import pytest

from jiuwenswarm.channels.desktop.electron import jiuwendive_file_voice as voice

HAS_RUNTIME = find_spec("openskydive") is not None
needs_runtime = pytest.mark.skipif(not HAS_RUNTIME, reason="Requires the optional Open Skydive runtime")

if HAS_RUNTIME:
    from openskydive.types import Message

    from jiuwenswarm.channels.desktop.electron import jiuwendive_actions as actions
    from jiuwenswarm.channels.desktop.electron import jiuwendive_native as native
    from jiuwenswarm.channels.desktop.electron import jiuwendive_worker as worker
    from tests.electron.test_jiuwendive_worker import Replay, direct_editor, direct_replay, replay


@pytest.mark.unit
@pytest.mark.parametrize("speech", [
    "创建一个财务报销助手", "做一个报账工具", "开发一个能查报销凭证的助手", "请制作一个发票去重工具",
    "请做一个合同付款日核对助手", "创建一个用于检索 Python 文件的助手", "开发一个 Python 文档助手",
    "Build a PDF search assistant", "Make a reimbursement assistant", "Create an expense report tool",
    "Create a tool to compare contracts", "Make a meeting minutes assistant", "Build an OCR tool",
    "Make a résumé review assistant", "Build an assistant for receipts",
    "帮我做一个会议纪要智能体", "帮我开发一个扫描件核对工具", "创建一个检索开发规范的助手",
    "开发一个提取协议履约日期的工具", "做一个整理项目源码的资料库助手",
])
def test_read_only_document_goals_keep_the_exact_voice_request(speech: str) -> None:
    assert voice.studio_wish(speech) == speech


@pytest.mark.unit
@pytest.mark.parametrize("speech", [
    "创建一个 Python 文件，写一个计算器程序", "创建一个Python项目名为票据助手，读取发票文件并汇总",
    "帮我写一个 Python 程序用来整理文件", "开发一个应用处理 PDF，用 JavaScript 实现",
    "写一个报销工具，在 Visual Studio Code 里", "新建文件报销工具.py", "Create a file named app.py",
    "Create a file called assistant.js", "Create a PDF app in VS Code", "Make a file organizer using Python",
    "Create a Python file to implement an invoice application", "Create a spreadsheet app in JavaScript",
    "创建一个财务报销助手并代付", "创建一个报销助手，自动入账", "做一个报账工具然后提交这笔报销",
    "创建一个财务报销助手，填写金额并提交审批", "开发一个识别发票的助手，自动登录财务系统并报账",
    "做一个报销助手自动转账", "不要创建报销助手", "怎么创建报销助手", "创建报账助手吗？",
    "Create a tool to transfer money for expense reports", "Create a user profile app",
    "做一个会议倒计时工具", "开发一个记账本", "Build a timer for a meeting", "write a contract",
    "做一个协议审批助手并自动付款", "Create a Python tool to compare contracts",
])
def test_development_transactions_and_questions_never_create_a_document_assistant(speech: str) -> None:
    assert voice.studio_wish(speech) is None
    assert voice.studio_query(speech) is None


@pytest.mark.integration
@needs_runtime
@pytest.mark.parametrize(("speech", "purpose"), [
    ("用 VS Code 开发一个计算器", "计算器"), ("帮我用 VS Code 写一个倒计时工具", "倒计时"),
    ("在 Visual Studio Code 里做个简单的记账应用，支持新增收入和支出", "收入和支出"),
    ("请用 VSCode 编写一个现场打分工具，可以给三支队伍加一分和减一分", "三支队伍"),
    ("在 VS Code 里写一个文本去重工具", "去重"), ("用 VS Code 开发一个 JSON 格式化工具", "JSON"),
    ("用 VS Code 开发一个可离线运行的计时器", "计时器"),
    ("帮我用 VS Code 写一个计算器，支持输入两个数字，点击按钮显示结果", "点击按钮显示结果"),
    ("用 VS Code 编写一个计算器，输入两个数字，点击“计算”按钮后输出结果", "点击“计算”按钮后输出结果"),
    ("帮我用 VS Code 写一个计算器，输入两个数字，然后显示计算结果", "显示计算结果"),
    ("用 VS 扣德 写一个计算器，不要运行", "不要运行"),
    ("In VS Code develop a simple seating chart dashboard", "seating chart"),
    ("Create a simple calculator in VS Code.", "calculator"),
    ("Please write a timer in Visual Studio Code, do not run it.", "do not run it"),
])
def test_concrete_editor_tools_default_to_one_offline_page(speech: str, purpose: str) -> None:
    action, = actions.plan_speech(speech)
    assert (action.kind, action.target, action.params["path"]) == ("editor", "create_file", "index.html")
    assert set(action.params) == {"path", "generate"}
    assert purpose in action.params["generate"] and "self-contained offline HTML" in action.params["generate"]


@pytest.mark.integration
@needs_runtime
@pytest.mark.parametrize("speech", [
    "写一个计算器", "打开计算器", "用 VS Code 写一个", "帮我用 VS Code 写点东西",
    "在VS Code 写一个简单的小工具", "用 VS Code 新建专用工具", "用VSCode写个应用程序",
    "用 VS Code 写一篇计算器的教程", "用 VS Code 写一个计算器使用说明", "用 VS Code 编写一个付款程序",
    "在 VS Code 写一个会自动转账的报销助手", "用 VS Code 开发一个自动入账工具",
    "帮我用 VS Code 写个微信小程序", "在 VS Code 开发一个安卓应用", "用 VS Code 写一个控制终端的工具",
    "在 VS Code 制作一个可以登录服务器的应用", "怎么用 VS Code 做一个计时器", "我想知道怎么制作一个计时器",
    "不要用 VS Code 新建计算器", "请取消用 VS Code 开发计时器", "用 VS Code 做一个计时器吗？",
    "在 VS Code 中覆盖现有文件并写一个计算器", "用 VS Code 开发一个能自动安装扩展的程序",
    "在 VS Code 里写一个计算器，然后点击确认", "用 VS Code 写一个计时器，再输入“取消”",
    "在 VS Code 新建文件夹 计算器", "Develop an app in VS Code", "Write a tutorial about a timer in VS Code",
])
def test_default_page_needs_a_specific_and_affirmative_local_goal(speech: str) -> None:
    assert not any(step.target in {"create_file", "create_project"} for step in actions.plan_speech(speech))


@pytest.mark.integration
@needs_runtime
def test_explicit_language_filename_launch_dictation_and_consent_keep_their_own_paths() -> None:
    launch, = actions.plan_speech("打开VSCode")
    assert launch == actions.Action("editor", "open")
    typed, = actions.plan_speech("输入“帮我用 VS Code 写一个计算器”", in_editor=True)
    assert typed.kind == "instant" and typed.params["intent"].text == "帮我用 VS Code 写一个计算器"
    python, = actions.plan_speech("用 VS Code 写一个 Python 计算器")
    assert python.params["path"] == "main.py" and "offline HTML" not in python.params["generate"]
    named, = actions.plan_speech("用 VS Code 新建 score.js，写一个计分工具")
    assert named.params["path"] == "score.js"
    launch, generated = actions.plan_speech("打开 VS Code 然后写一个倒计时工具")
    assert launch.target == "open" and generated.target == "create_file"
    generated, launch = actions.plan_speech("用 VS Code 创建一个计时器，然后运行")
    assert generated.params["path"] == "index.html"
    assert launch == actions.Action("editor", "command", {"name": "run"})
    created, typed = actions.plan_speech("在 VS Code 新建 main.py 然后输入“hello”")
    assert created.params == {"path": "main.py"} and typed.params["intent"].text == "hello"
    assert not actions.plan_speech("在 VS Code 新建 main.py 然后输入123")


@pytest.mark.integration
@needs_runtime
@pytest.mark.parametrize("platform", ["darwin", "win32"])
@pytest.mark.parametrize("mode", ["complete", "incomplete", "existing"])
async def test_tool_generation_only_writes_a_complete_exclusive_new_file(
    direct_replay: Replay, direct_editor: list[tuple[str, ...]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    platform: str, mode: str,
) -> None:
    destination = tmp_path / "index.html"
    if mode == "existing":
        destination.write_text("keep", encoding="utf-8")
    monkeypatch.setattr(native.editor, "sys", SimpleNamespace(platform=platform))
    monkeypatch.setenv("JIUWENDIVE_EDITOR_ACTIONS", "1")
    fence = chr(96) * 3
    source = (
        '<h1>记分牌</h1><button>A</button><button>B</button><output>0 : 0</output>'
        '<script>const score=[0,0];document.querySelectorAll("button").forEach((b,i)=>'
        'b.addEventListener("click",()=>{score[i]++;'
        'document.querySelector("output").textContent=score.join(" : ")}))</script>'
    )
    prompts = []

    async def stream(messages: list[Message], *, max_tokens: int) -> AsyncIterator[str]:
        prompts.append(messages)
        yield fence + "html\n" + source + "\n"
        if mode == "complete":
            yield fence

    session = worker.DesktopSession(worker.settings())
    session.provider = SimpleNamespace(stream=stream)
    result = json.loads(await session.perform("帮我用 VS Code 写一个记分牌，可以给两个队伍计分"))
    assert "notice" in result and str(tmp_path) not in str(result) and source not in str(result)
    assert not direct_replay.events and not direct_replay.images
    if mode == "existing":
        assert not prompts and not direct_editor and destination.read_text(encoding="utf-8") == "keep"
        return
    assert len(prompts) == 1 and "index.html" in prompts[0][0].content
    assert "两个队伍" in prompts[0][1].content and "离线工具" in prompts[0][0].content
    if mode == "complete":
        assert destination.read_bytes() == native.offline.render(source, True).encode("utf-8")
        assert source in destination.read_text("utf-8") and "Content-Security-Policy" in destination.read_text("utf-8")
        assert direct_editor == [("--reuse-window", str(destination.resolve()))]
        assert "index.html" in result["notice"]
    else:
        assert not direct_editor and not destination.exists()


@pytest.mark.integration
@needs_runtime
async def test_explicit_app_filename_in_editor_is_never_handed_to_file_studio(
    direct_replay: Replay, direct_editor: list[tuple[str, ...]], tmp_path: Path,
) -> None:
    direct_replay.focus = replace(direct_replay.focus, pid=107)
    session = worker.DesktopSession(worker.settings())
    result = json.loads(await session.perform("Create a file named app.py"))
    assert set(result) == {"notice"} and "app.py" in result["notice"]
    assert direct_editor == [("--reuse-window", str((tmp_path / "app.py").resolve()))]
    assert (tmp_path / "app.py").read_bytes() == b""
    assert not direct_replay.events and not direct_replay.prompts
