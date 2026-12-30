# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Replay complete speech turns through the worker, router and native dispatcher."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from importlib.util import find_spec
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from jiuwenswarm.channels.desktop.electron import jiuwendive_apps as apps
from jiuwenswarm.channels.desktop.electron import jiuwendive_browser as browser
from jiuwenswarm.channels.desktop.electron import jiuwendive_environment as environment
from jiuwenswarm.channels.desktop.electron import jiuwendive_results as results

HAS_RUNTIME = find_spec("openskydive") is not None
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not HAS_RUNTIME, reason="Requires the optional Open Skydive runtime"),
]

if HAS_RUNTIME:
    from openskydive.act.events import OSEvent
    from openskydive.safety import KillSwitch

    from jiuwenswarm.channels.desktop.electron import jiuwendive_worker as worker
    from tests.electron.test_jiuwendive_worker import Replay, _windows_keys, direct_replay, replay, windows


_DEV = apps.InstalledApp("DevEco-Studio", "/fixture/DevEco-Studio.app", "com.huawei.devecostudio.ds")
_ANDROID = apps.InstalledApp("Android Studio", "/fixture/Android Studio.app", "com.google.android.studio")
_CURSOR = apps.InstalledApp("Cursor", "/fixture/Cursor.app", "com.todesktop.230313mzl4w4u92")
_FINDER = apps.InstalledApp("Finder", "/fixture/Finder.app", "com.apple.finder")
_OFFICE = apps.InstalledApp("wpsoffice", "/fixture/wpsoffice.app", "com.kingsoft.wpsoffice.mac")
_TERMINAL = apps.InstalledApp("Terminal", "/fixture/Terminal.app", "com.apple.Terminal")
_TEXTEDIT = apps.InstalledApp("TextEdit", "/fixture/TextEdit.app", "com.apple.TextEdit")
_INSTALLED = {201: _DEV, 202: _ANDROID, 203: _CURSOR, 204: _FINDER, 205: _OFFICE, 206: _TERMINAL, 207: _TEXTEDIT}
_BROWSERS = {301: "Safari", 302: "Google Chrome"}


@pytest.fixture
def desktop(direct_replay: Replay, monkeypatch: pytest.MonkeyPatch) -> Replay:
    """Replace only OS lookups, UI observations and external launches."""
    target = direct_replay
    for module in (browser, apps):
        monkeypatch.setattr(module, "sys", worker.sys)
    monkeypatch.setattr(apps, "discover_apps", Mock(return_value=tuple(_INSTALLED.values())))
    monkeypatch.setattr(apps, "_process", lambda pid: (
        (_INSTALLED[pid].path, _INSTALLED[pid].bundle_id) if pid in _INSTALLED else ("", "")
    ))
    monkeypatch.setattr(browser, "_running_browser", lambda pid: browser._lookup(_BROWSERS.get(pid, "")))
    monkeypatch.setattr(browser.controls, "default_browser", lambda: "Safari")
    monkeypatch.setattr(environment, "_probe", Mock(side_effect=AssertionError("live environment lookup")))
    monkeypatch.setattr(environment, "_run_installer", AsyncMock(side_effect=AssertionError("live installer")))
    monkeypatch.setattr(environment, "execute_environment", AsyncMock(side_effect=AssertionError("setup in voice worker")))

    async def activate(
        name: str, kill: KillSwitch, excluded: worker.ExcludedApps = worker.ExcludedApps(),
        *, expected: apps.InstalledApp | None = None,
    ) -> bool:
        if expected:
            assert expected.name == name and expected.bundle_id not in excluded
            pid = next(pid for pid, item in _INSTALLED.items() if expected == item)
        else:
            pid = next(pid for pid, label in _BROWSERS.items() if label == name)
        target.focus = replace(target.focus, pid=pid, window=object(), element=object())
        return await target.activate(name, kill)

    monkeypatch.setattr(worker, "activate_app", activate)
    return target


def _pressed(desktop: Replay) -> list[str]:
    return [key for kind, key in desktop.events if kind == "key_down"]


@pytest.mark.parametrize("speech", ["打开浏览", "帮我打开浏览器", "打开浏览器吧", "打开浏览\n器"])
@pytest.mark.parametrize("asked", [False, True])
async def test_browser_launch_never_enters_visual_planning_or_replays_a_question(
    desktop: Replay, speech: str, asked: bool,
) -> None:
    session = worker.DesktopSession(worker.settings())
    if asked:
        session.history.append(worker.TurnMemory(session.loop.time(), "打开浏览", "asked", "打开哪个？", (), (), (), ()))
    assert await session.perform(speech) == "done"
    assert desktop.events == [("open", "Safari")]
    assert not desktop.prompts and not desktop.images
    apps.discover_apps.assert_not_called()


@pytest.mark.parametrize("text", [
    "打开浏览记", "帮我打开浏览记", "找开浏览器", "早开浏览", "要开浏览器",
    "打开浏览器吗", "打开浏览器？", "请打开浏览器么",
    "我叫开浏览器", "主要开浏览器", "我要开浏览", "我叫开浏览",
])
async def test_disputed_browser_word_stays_local_with_no_click(desktop: Replay, text: str) -> None:
    session = worker.DesktopSession(worker.settings())
    reply = await session.perform(text)
    assert "打开浏览器" in json.loads(reply)["notice"]
    assert not desktop.prompts and not desktop.events and not desktop.images


@pytest.mark.parametrize("text", [
    "不打开浏览器", "别打开浏览", "请不要打开浏览器", "先别帮我打开浏览器", "别开浏览器", "不要开浏览",
    "不叫开浏览器", "不加开浏览器", "请不加开浏览",
    "打开浏览别", "打开浏览不要", "打开浏览不", "打开浏览器取消", "打开浏览器，算了",
    "打开浏览\n算了", "打开浏览播\n不要打开浏览", "打开浏览器，先别打开",
])
async def test_vetoed_browser_launch_never_goes_to_vision(desktop: Replay, text: str) -> None:
    session = worker.DesktopSession(worker.settings())
    assert await session.perform(text) == "blocked"
    assert not desktop.prompts and not desktop.events and not desktop.images


async def test_browser_in_front_acknowledges_launch_without_touching_results(
    desktop: Replay, search_results: SimpleNamespace,
) -> None:
    session = worker.DesktopSession(worker.settings())
    response = await session.perform("打开浏览")
    assert "已在前台" in json.loads(response)["notice"]
    assert not desktop.prompts and not desktop.events and not search_results.verify.called


async def test_alias_launch_and_multiturn_native_shortcuts_use_one_inventory(desktop: Replay) -> None:
    session = worker.DesktopSession(worker.settings())
    assert await session.perform("打开鸿蒙开发工具，然后打开命令面板") == "done"
    assert desktop.events[0] == ("open", _DEV.name)
    assert await session.perform("然后全局查找") == "done"
    assert await session.perform("在 DevEco Studio 中打开终端") == "done"
    assert _pressed(desktop) == ["cmd", "shift", "a", "cmd", "shift", "f", "option", "f12"]
    assert sum(kind == "open" for kind, _ in desktop.events) == 1
    apps.discover_apps.assert_called_once_with()
    assert not desktop.prompts and not desktop.images


@pytest.mark.parametrize(("speech", "app", "keys"), [
    ("在安卓工作室中打开项目视图", _ANDROID, ["cmd", "1"]),
    ("打开 Cursor 的命令面板", _CURSOR, ["cmd", "shift", "p"]),
    ("打开访达的下载文件夹", _FINDER, ["cmd", "option", "l"]),
    ("在WPS中查找", _OFFICE, ["cmd", "f"]),
    ("在终端中查找", _TERMINAL, ["cmd", "f"]),
])
async def test_app_shortcut_first_activates_only_the_resolved_installation(
    desktop: Replay, speech: str, app: apps.InstalledApp, keys: list[str],
) -> None:
    session = worker.DesktopSession(worker.settings())
    assert await session.perform(speech) == "done"
    assert desktop.events[0] == ("open", app.name)
    assert _pressed(desktop) == keys
    assert not desktop.prompts


@pytest.mark.parametrize("speech", ["在 DevEco Studio 里运行当前项目", "启动调试", "用鸿蒙开发工具构建并运行"])
async def test_native_ide_operations_require_editor_consent(desktop: Replay, speech: str) -> None:
    desktop.focus = replace(desktop.focus, pid=201)
    session = worker.DesktopSession(worker.settings())
    result = await session.perform(speech)
    assert "未授权" in json.loads(result)["notice"]
    assert not desktop.events and not desktop.prompts


@pytest.mark.parametrize("speech", [
    "打开安卓工作室然后运行项目", "在安卓工作室中构建项目", "在安卓开发工具中格式化代码",
])
async def test_execution_consent_does_not_allow_reopening_the_last_project(
    desktop: Replay, monkeypatch: pytest.MonkeyPatch, speech: str,
) -> None:
    monkeypatch.setenv("JIUWENDIVE_EDITOR_ACTIONS", "1")
    desktop.focus = replace(desktop.focus, pid=201)
    session = worker.DesktopSession(worker.settings())
    assert "先切换" in json.loads(await session.perform(speech))["notice"]
    assert not desktop.events and not desktop.prompts


async def test_build_and_run_only_report_dispatched_shortcuts(
    desktop: Replay, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("JIUWENDIVE_EDITOR_ACTIONS", "1")
    desktop.focus = replace(desktop.focus, pid=201)
    session = worker.DesktopSession(worker.settings())
    reply = json.loads(await session.perform("构建并运行"))["notice"]
    assert "输出" in reply and "成功" not in reply
    assert _pressed(desktop) == ["cmd", "f9", "control", "r"]
    assert not desktop.prompts


async def test_app_focus_loss_between_shortcuts_cannot_replay_or_run_in_another_ide(
    desktop: Replay, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("JIUWENDIVE_EDITOR_ACTIONS", "1")
    desktop.focus = replace(desktop.focus, pid=201)
    original = desktop.post

    def switch(event: OSEvent) -> None:
        original(event)
        if event.kind == "key_up" and event.key == "cmd":
            desktop.focus = replace(desktop.focus, pid=202, window=object(), element=object())

    monkeypatch.setattr(desktop, "post", switch)
    session = worker.DesktopSession(worker.settings())
    assert await session.perform("构建并运行") == "uncertain"
    assert _pressed(desktop) == ["cmd", "f9"]
    assert not desktop.prompts


async def test_unchanged_screen_does_not_trigger_a_second_shortcut_or_fallback(
    desktop: Replay, monkeypatch: pytest.MonkeyPatch,
) -> None:
    desktop.focus = replace(desktop.focus, pid=201)
    desktop.freeze = True
    monkeypatch.setenv("JIUWENDIVE_EDITOR_ACTIONS", "1")
    session = worker.DesktopSession(worker.settings())
    reply = json.loads(await session.perform("构建并运行"))["notice"]
    assert "未核实" in reply and _pressed(desktop) == ["cmd", "f9"]
    assert not desktop.prompts


@pytest.mark.parametrize(("speech", "pid", "query", "mode"), [
    ("用 Safari 打开 https://example.org", 301, "https://example.org", "网址"),
    ("在谷歌浏览器中搜索自然语言", 302, "自然语言", "搜索"),
    ("打开 Safari 并搜索“DevEco Studio 命令面板”", 301, "DevEco Studio 命令面板", "搜索"),
])
async def test_browser_takes_ownership_of_its_full_query_and_verifies_before_return(
    desktop: Replay, monkeypatch: pytest.MonkeyPatch, speech: str, pid: int, query: str, mode: str,
) -> None:
    monkeypatch.setattr(browser, "address_field", lambda focus, _: focus.pid == pid and "t" in _pressed(desktop))
    monkeypatch.setattr(browser, "address_matches", lambda focus, _, text: (
        focus.pid == pid and text == query and ("unicode", query) in desktop.events
    ))
    session = worker.DesktopSession(worker.settings())
    reply = json.loads(await session.perform(speech))["notice"]
    assert mode in reply
    assert desktop.events[0] == ("open", _BROWSERS[pid])
    assert _pressed(desktop) == ["cmd", "t", "return"]
    assert desktop.events.count(("unicode", query)) == 1
    apps.discover_apps.assert_not_called()
    assert not desktop.prompts


@pytest.mark.parametrize("speech", [
    "打开第一个", "再打开第三个结果", "然后，再打开第 2 条搜索结果", "点击第一个搜索结果", "点开最后一个链接",
    "打开书签里的第一个", "打开收藏夹里的工作网址", "open the first result", "then click the second link",
    "打开浏览器搜索结果里的第一条", "浏览器搜索结果中的第二条", "search results number 2",
])
async def test_relative_page_targets_never_become_native_launches_or_literal_labels(
    desktop: Replay, monkeypatch: pytest.MonkeyPatch, speech: str,
) -> None:
    desktop.focus = replace(desktop.focus, pid=301)
    desktop.replies = ['say "要选哪个结果？"\n']
    lookup = Mock(side_effect=AssertionError("ordinal treated as a literal control label"))
    monkeypatch.setattr(browser.controls, "control_point", lookup)
    session = worker.DesktopSession(worker.settings())
    assert "question" in json.loads(await session.perform(speech))
    assert desktop.prompts and not desktop.events
    lookup.assert_not_called()


async def test_search_then_visual_selection_then_bookmark_then_switch_apps(
    desktop: Replay, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(browser, "address_field", lambda focus, _: focus.pid == 301)
    monkeypatch.setattr(browser, "address_matches", lambda focus, _, text: (
        focus.pid == 301 and text == "鸿蒙开发" and ("unicode", text) in desktop.events
    ))
    session = worker.DesktopSession(worker.settings())
    assert "搜索" in json.loads(await session.perform("打开浏览器搜索鸿蒙开发"))["notice"]
    assert not desktop.prompts and _pressed(desktop) == ["cmd", "t", "return"]
    desktop.events.clear()
    # Coordinates come solely from this simulated visual completion.
    desktop.replies = ["click 50 40\n", 'done "已打开结果"\n']
    assert await session.perform("然后再打开第一个") == "done"
    assert desktop.prompts and "鸿蒙开发" in repr(desktop.prompts)
    assert desktop.events.count(("mouse_down", "left")) == 1
    assert not any(kind in {"open", "unicode", "key_down"} for kind, _ in desktop.events)
    desktop.prompts.clear()
    desktop.events.clear()
    assert "核对" in json.loads(await session.perform("然后再把它收藏起来"))["notice"]
    assert _pressed(desktop) == ["cmd", "d"]
    desktop.events.clear()
    assert await session.perform("再打开文本编辑") == "done"
    assert desktop.events == [("open", _TEXTEDIT.name)] and not desktop.prompts


@pytest.mark.parametrize(("speech", "expected", "keys"), [
    ("再打开文本编辑", _TEXTEDIT, []), ("然后，再打开文本编辑器", _TEXTEDIT, []),
    ("打开文本编辑并新建文档", _TEXTEDIT, ["cmd", "n"]),
    ("打开安卓工作室然后打开命令面板", _ANDROID, ["cmd", "shift", "a"]),
])
async def test_foreground_browser_cannot_capture_an_independent_verified_app_sequence(
    desktop: Replay, speech: str, expected: apps.InstalledApp, keys: list[str],
) -> None:
    desktop.focus = replace(desktop.focus, pid=302)
    session = worker.DesktopSession(worker.settings())
    assert await session.perform(speech) == "done"
    assert desktop.events[0] == ("open", expected.name) and _pressed(desktop) == keys
    assert not desktop.prompts


async def test_browser_to_text_editor_dictation_preserves_quoted_content(desktop: Replay) -> None:
    desktop.focus = replace(desktop.focus, pid=301)
    session = worker.DesktopSession(worker.settings())
    assert await session.perform("打开文本编辑器，然后输入“你好，然后再打开第一个！”") == "done"
    assert desktop.events == [("open", _TEXTEDIT.name), ("unicode", "你好，然后再打开第一个！")]
    assert not desktop.prompts


@pytest.mark.parametrize(("fault", "status"), [
    ("secure", "blocked"), ("takeover", "uncertain"), ("readonly", "uncertain"),
])
async def test_text_editor_handoff_rechecks_the_new_field_before_dictating(
    desktop: Replay, monkeypatch: pytest.MonkeyPatch, fault: str, status: str,
) -> None:
    desktop.focus = replace(desktop.focus, pid=301)
    original = desktop.activate

    async def activate(name: str, kill: KillSwitch) -> bool:
        opened = await original(name, kill)
        if fault == "takeover":
            kill.trigger("manual takeover")
        else:
            desktop.focus = replace(desktop.focus, secure=fault == "secure", editable=fault != "readonly")
        return opened

    monkeypatch.setattr(desktop, "activate", activate)
    session = worker.DesktopSession(worker.settings())
    assert await session.perform("再打开文本编辑器然后输入“你好”") == status
    assert desktop.events == [("open", _TEXTEDIT.name)] and not desktop.prompts


@pytest.mark.parametrize("speech", [
    "不要再打开文本编辑", "打开文本编辑器然后输入“你好”然后按回车", "打开终端然后输入“echo hello”",
    "打开文本编辑然后访问 file:///private/tmp/readme", "收藏当前网页然后点击允许", "然后再打开 javascript:alert(1)",
])
async def test_cross_application_exception_cannot_bypass_browser_rejections(desktop: Replay, speech: str) -> None:
    desktop.focus = replace(desktop.focus, pid=301)
    session = worker.DesktopSession(worker.settings())
    assert await session.perform(speech) == "blocked"
    assert not desktop.events and not desktop.prompts


async def test_browser_find_in_page_never_submits_the_find_text(
    desktop: Replay, monkeypatch: pytest.MonkeyPatch,
) -> None:
    desktop.focus = replace(desktop.focus, pid=301)
    monkeypatch.setattr(browser, "find_field", lambda focus, _: focus.pid == 301 and "f" in _pressed(desktop))
    monkeypatch.setattr(browser, "find_matches", lambda focus, _, text: (
        focus.pid == 301 and text == "苹果" and ("unicode", "苹果") in desktop.events
    ))
    session = worker.DesktopSession(worker.settings())
    assert "查找" in json.loads(await session.perform("在 Safari 中查找“苹果”"))["notice"]
    assert _pressed(desktop) == ["cmd", "f"]
    assert desktop.events.count(("unicode", "苹果")) == 1
    assert not desktop.prompts


async def test_unverified_browser_address_never_sends_return(
    desktop: Replay, monkeypatch: pytest.MonkeyPatch,
) -> None:
    desktop.focus = replace(desktop.focus, pid=301)
    monkeypatch.setattr(browser, "address_field", lambda focus, _: True)
    monkeypatch.setattr(browser, "address_matches", lambda focus, _, text: False)
    session = worker.DesktopSession(worker.settings())
    reply = json.loads(await session.perform("用 Safari 打开 https://example.org"))["notice"]
    assert "没有按回车" in reply
    assert ("unicode", "https://example.org") in desktop.events
    assert "return" not in _pressed(desktop) and not desktop.prompts


@pytest.mark.parametrize("speech", [
    "在 Safari 中打开 file:///private/tmp/test", "打开 javascript:alert(1)",
    "在 Safari 中打开 https://example.com/?token=test",
])
async def test_blocked_browser_urls_cannot_reach_the_generic_planner(desktop: Replay, speech: str) -> None:
    session = worker.DesktopSession(worker.settings())
    assert await session.perform(speech) == "blocked"
    assert not desktop.events and not desktop.prompts


@pytest.mark.parametrize(("speech", "expected"), [
    ("打开文件工作台", ""), ("开发一个合同审核助手", "开发一个合同审核助手"),
    ("Create a PDF search assistant", "Create a PDF search assistant"),
])
async def test_studio_handoff_is_non_executable_and_keeps_the_exact_wish(
    desktop: Replay, speech: str, expected: str,
) -> None:
    session = worker.DesktopSession(worker.settings())
    assert json.loads(await session.perform(speech)) == {"studio": expected}
    assert not desktop.events and not desktop.prompts and not session.history
    apps.discover_apps.assert_not_called()
    environment._probe.assert_not_called()


@pytest.mark.parametrize(("speech", "action", "tool", "handoff"), [
    ("配置 Java 开发环境", "path", "java", True), ("install Node.js", "install", "node", True),
    ("安装 Python", "ready", "python", False), ("安装 Go", "unavailable", "go", False),
    ("检查 Git", "install", "git", False), ("查看 Java 的环境变量", "path", "java", False),
    ("ｃｈｅｃｋ rust", "install", "rust", False), ("inspect python", "path", "python", False),
    ("在 VS Code 中配置 Python 开发环境", "install", "python", True),
    ("请为 VS Code 设置 Python 开发环境", "path", "python", True),
    ("在 VS Code 中检查 Python 运行环境是否正常？", "install", "python", False),
    ("给 DevEco Studio 设置 Node.js 环境", "path", "node", True),
    ("Configure the Java development environment for Android Studio", "install", "java", True),
    ("In VS Code, please verify if Python is installed.", "install", "python", False),
    ("Check VS Code’s Java development environment", "path", "java", False),
    ("Set up Python for Visual Studio Code", "ready", "python", False),
])
async def test_setup_handoff_only_contains_a_tool_and_inspection_is_read_only(
    desktop: Replay, monkeypatch: pytest.MonkeyPatch, speech: str, action: str, tool: str, handoff: bool,
) -> None:
    plan = Mock(return_value=SimpleNamespace(
        action=action, summary="status", updates=(("PATH", "/private/installation"),),
        executable="/private/executable", id="secret-token",
    ))
    monkeypatch.setattr(environment, "plan_environment", plan)
    session = worker.DesktopSession(worker.settings())
    result = json.loads(await session.perform(speech))
    if handoff:
        assert result == {"setup": tool}
    else:
        assert set(result) == {"notice"} and result["notice"]
    assert "private" not in str(result) and "secret-token" not in str(result)
    assert plan.call_count == 1 and plan.call_args.args == (tool,)
    assert not desktop.events and not desktop.prompts and not session.history
    environment.execute_environment.assert_not_called()
    environment._run_installer.assert_not_called()
    apps.discover_apps.assert_not_called()


@pytest.mark.parametrize(("inspection", "setup", "tool", "action", "status"), [
    ("在 VS Code 中检查 Python 开发环境", "配置 Python 3 开发环境", "python", "install", "未执行安装"),
    ("检查 VS Code 中的 Java 环境变量", "配置 Java JDK 开发环境", "java", "path", "尚未配置 JAVA_HOME"),
    ("Check whether Python is installed in VS Code", "Set up Python 3", "python", "install", "Nothing installed"),
    ("Verify the Java environment for IntelliJ", "Set up Java JDK", "java", "path", "Missing JAVA_HOME"),
])
async def test_environment_check_can_only_offer_a_separate_authorization_request(
    desktop: Replay, monkeypatch: pytest.MonkeyPatch, inspection: str, setup: str, tool: str, action: str, status: str,
) -> None:
    desktop.focus = replace(desktop.focus, pid=107)
    monkeypatch.setenv("JIUWENDIVE_EDITOR_ACTIONS", "1")
    plan = Mock(return_value=SimpleNamespace(
        action=action, summary="private proposal", updates=(("JAVA_HOME", "/private/jdk"),),
    ))
    monkeypatch.setattr(environment, "plan_environment", plan)
    session = worker.DesktopSession(worker.settings())
    notice = json.loads(await session.perform(inspection))
    assert set(notice) == {"notice"} and setup in notice["notice"] and status in notice["notice"]
    assert "private" not in str(notice)
    assert json.loads(await session.perform(setup)) == {"setup": tool}
    assert plan.call_count == 2 and not desktop.events and not desktop.prompts and not session.history
    environment.execute_environment.assert_not_called()
    environment._run_installer.assert_not_called()


@pytest.mark.parametrize("speech", [
    "安装 Python", "在 VS Code 中配置 Python 开发环境", "打开文件工作台", "打开鸿蒙开发工具", "打开 Safari",
])
async def test_secure_input_prevents_handoffs_and_inventory_probes(desktop: Replay, speech: str) -> None:
    desktop.focus = replace(desktop.focus, secure=True)
    session = worker.DesktopSession(worker.settings())
    assert await session.perform(speech) == "blocked"
    assert not desktop.events and not desktop.prompts
    apps.discover_apps.assert_not_called()
    environment._probe.assert_not_called()


async def test_setup_cannot_start_after_physical_takeover(
    desktop: Replay, monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = worker.DesktopSession(worker.settings())
    start = asyncio.Event()
    loop = asyncio.get_running_loop()

    def stopped(tool: str, *, zh: bool) -> SimpleNamespace:
        session.kill.trigger("manual takeover")
        loop.call_soon_threadsafe(start.set)
        return SimpleNamespace(action="install", summary="ignored")

    monkeypatch.setattr(environment, "plan_environment", stopped)
    assert await session.perform("安装 Python") == "interrupted"
    await asyncio.wait_for(start.wait(), timeout=1)
    assert not desktop.events and not desktop.prompts


@pytest.mark.parametrize(("pid", "chord"), [
    (201, "control+r"), (201, "cmd+r"), (202, "cmd+f9"), (202, "control+shift+d"),
    (203, "f5"), (203, "control+f5+x"), (107, "control+f5+x"),
])
async def test_visual_planner_cannot_bypass_native_ide_execution_consent(
    desktop: Replay, pid: int, chord: str,
) -> None:
    desktop.focus = replace(desktop.focus, pid=pid)
    desktop.replies = [f"press {chord}\n"]
    session = worker.DesktopSession(worker.settings())
    result = await session.perform("请查看当前编辑器状态")
    assert not desktop.events
    assert result == "blocked"



@pytest.fixture
def windows_ide(desktop: Replay, windows: Mock, monkeypatch: pytest.MonkeyPatch) -> tuple[Replay, Mock]:
    app = apps.InstalledApp("DevEco Studio", r"C:\Program Files\Huawei\DevEco Studio\bin\devecostudio64.exe")
    monkeypatch.setattr(apps, "discover_apps", Mock(return_value=(app,)))
    monkeypatch.setattr(apps, "_process", lambda pid: (app.path if pid == 201 else "", ""))
    desktop.focus = replace(desktop.focus, pid=201, element=(201, 4))
    return desktop, windows


async def test_windows_ide_uses_control_instead_of_windows_key(windows_ide: tuple[Replay, Mock]) -> None:
    desktop, user32 = windows_ide
    session = worker.DesktopSession(worker.settings())
    assert await session.perform("在鸿蒙开发工具中打开命令面板") == "done"
    assert [vk for vk, _, flag in _windows_keys(user32) if flag == 0] == [0xa2, 0xa0, 0x41]
    assert not desktop.prompts


async def test_windows_held_shift_cannot_turn_a_visual_request_into_run(windows_ide: tuple[Replay, Mock]) -> None:
    desktop, user32 = windows_ide
    desktop.replies = ["hold rightshift\n", "press f10\n"]
    session = worker.DesktopSession(worker.settings())
    assert await session.perform("请查看当前编辑器状态") == "blocked"
    assert _windows_keys(user32) == [(0xa1, 0, 0), (0xa1, 0, 2)]


async def test_windows_browser_can_open_a_tab_without_reactivating_the_ide(windows_ide: tuple[Replay, Mock]) -> None:
    desktop, user32 = windows_ide
    desktop.focus = replace(desktop.focus, pid=302, element=(302, 8), window=108)
    session = worker.DesktopSession(worker.settings())
    assert await session.perform("在 Chrome 中打开新标签页") == "done"
    assert [vk for vk, _, flag in _windows_keys(user32) if flag == 0] == [0xa2, 0x54]
    assert not desktop.prompts
    apps.discover_apps.assert_not_called()


@pytest.mark.parametrize("speech", [
    "查一下我的知识库，报销需要什么凭证？",
    "帮我用文档助手比较两份报销办法",
    "在我的知识库里找找最新报销标准",
    "我想知道知识库里差旅补助的上限",
    "打开文件工作台并查询付款期限",
    "Ask my knowledge base what receipts are required?",
    "Search the local knowledge base for Q4-2026 travel limits",
])
async def test_addressed_file_queries_preserve_the_utterance_and_never_reach_visual_planning(
    desktop: Replay, speech: str,
) -> None:
    session = worker.DesktopSession(worker.settings())
    assert json.loads(await session.perform(speech)) == {"study": speech}
    assert not session.history and not desktop.stores
    assert not desktop.events and not desktop.prompts and not desktop.images
    apps.discover_apps.assert_not_called()
    environment._probe.assert_not_called()


@pytest.mark.parametrize("speech", [
    "文档助手帮我改写报销办法", "知识库帮我把合同发给小李", "知识库帮我导出工资表",
    "在我的知识库里删除所有发票", "打开知识库然后删除文件", "知识库里上传凭证",
    "文档助手查看/Users/private/contracts.txt", "Ask the file agent to rewrite the contracts",
    "Ask my knowledge base to export payment schedules", "Search my knowledge base for ../private/key.txt",
])
async def test_unsupported_file_actions_fail_closed_before_any_browser_editor_or_desktop_route(
    desktop: Replay, speech: str,
) -> None:
    session = worker.DesktopSession(worker.settings())
    assert await session.perform(speech) == "blocked"
    assert not session.history and not desktop.stores
    assert not desktop.events and not desktop.prompts and not desktop.images
    apps.discover_apps.assert_not_called()
    environment._probe.assert_not_called()


async def test_native_file_handoffs_remain_distinct_across_one_armed_microphone_session(
    desktop: Replay,
) -> None:
    from tests.electron.test_jiuwendive_worker import _conversation, _write

    wish = "请创建一个本地文件查重助手"
    zh = "在我的知识库里找找最新报销标准"
    en = "Ask the document assistant which receipts are missing?"
    async with _conversation() as (writer, statuses):
        writer.write(b'{"listening":true}\n')
        for command, expected in (
            (wish, {"studio": wish}), ("查一下我的知识库", {"studio": ""}),
            (zh, {"study": zh}), (en, {"study": en}),
        ):
            _write(writer, command)
            assert json.loads(await statuses.get()) == expected
    assert not desktop.events and not desktop.prompts and not desktop.images and not desktop.stores
    apps.discover_apps.assert_not_called()
    environment._probe.assert_not_called()


async def test_native_voice_replay_opens_creates_and_queries_only_the_selected_local_assistant(
    desktop: Replay, tmp_path: worker.Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from jiuwenswarm.channels.desktop.electron import jiuwendive_studio as studio

    monkeypatch.setenv("JIUWENDIVE_EMBEDDING_DIR", str(tmp_path / "absent-model"))
    session = worker.DesktopSession(worker.settings())
    service = studio.Studio(tmp_path / "local-tools", lambda *_: None)
    try:
        assert json.loads(await session.perform("打开我的知识库")) == {"studio": ""}
        owner = service.active_id
        service.dispatch("example", {})
        query = "帮我用文档助手比较两份报销办法"
        handoff = json.loads(await session.perform(query))
        assert handoff == {"study": query}
        state = service.dispatch("voiceAsk", {"text": handoff["study"]})
        response = state["messages"][-1]
        assert len(response["citations"]) == 2 and "100 元" in response["text"]
        wish = "Create a local invoice assistant"
        handoff = json.loads(await session.perform(wish))
        assert handoff == {"studio": wish}
        new = service.dispatch("create", {"wish": handoff["studio"]})
        assert new["agent"]["id"] != owner and not new["messages"] and not new["files"]
        query = "Ask my knowledge base what receipts are required?"
        handoff = json.loads(await session.perform(query))
        with pytest.raises(studio.StudioError):
            service.dispatch("voiceAsk", {"text": handoff["study"]})
        assert service.dispatch("select", {"agentId": owner})["messages"] == [response]
        assert not desktop.prompts and not desktop.images and not desktop.events and not session.history
    finally:
        service.close()


async def test_file_question_is_not_added_to_an_unrelated_pending_visual_conversation(
    desktop: Replay,
) -> None:
    desktop.replies = ['say "要查看哪个地方？"\n', 'say "要接着看哪一项？"\n']
    session = worker.DesktopSession(worker.settings())
    assert "question" in json.loads(await session.perform("请判断当前画面上的内容"))
    prior = list(session.history)
    frames = len(desktop.images)
    private = "知识库，QZ891 的付款期限是什么？"
    assert json.loads(await session.perform(private)) == {"study": private}
    assert list(session.history) == prior and len(desktop.images) == frames
    await session.perform("请再查看一下屏幕")
    assert "QZ891" not in repr(desktop.prompts) and "QZ891" not in repr(session.history)


@pytest.mark.parametrize("speech", ["打开文件助手", "新建一个合同审阅助手", "知识库里的报销要求是什么"])
async def test_onset_of_new_speech_cancels_an_already_ready_file_handoff(
    desktop: Replay, speech: str,
) -> None:
    session = worker.DesktopSession(worker.settings())
    session.listening = True
    incoming = asyncio.Queue()
    incoming.put_nowait(None)
    assert await worker.run_turn(session, incoming, speech) == "superseded"
    assert not session.history and not desktop.events and not desktop.prompts


async def test_manual_takeover_or_sensitive_focus_prevents_a_private_query_handoff(
    desktop: Replay, monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = worker.DesktopSession(worker.settings())
    speech = "文档助手，请查询内部会议记录"
    route = worker.desktop_handoff

    async def interrupt(text: str) -> str | None:
        result = await route(text)
        session.kill.trigger("manual takeover")
        return result

    intercepted = AsyncMock(side_effect=interrupt)
    monkeypatch.setattr(worker, "desktop_handoff", intercepted)
    desktop.focus = replace(desktop.focus, secure=True)
    assert await session.perform(speech) == "blocked"
    intercepted.assert_not_awaited()
    desktop.focus = replace(desktop.focus, secure=False)
    assert await session.perform(speech) == "interrupted"
    assert not desktop.events and not desktop.prompts and not desktop.images and not session.history


@pytest.fixture
def search_results(desktop: Replay, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """A minimal active document with separate evidence for click and navigation."""
    desktop.focus = replace(desktop.focus, pid=301, role="AXWebArea", editable=False)
    source = "https://www.baidu.com/s?wd=鸿蒙"
    state = SimpleNamespace(ready=True, verify=Mock(return_value=True), arrived=Mock(return_value=True))

    def item(title: str, point: tuple[int, int], url: str = "") -> results.Candidate:
        x, y = point
        return results.Candidate(title, (x - 8, y - 8, x + 8, y + 8), point, state.verify, state.arrived, url)

    state.rows = (item("华为开发者联盟–HarmonyOS 开发者官网官方", (70, 25)), item("荣耀官方平台", (70, 60)))
    state.next = item("next", (130, 90), source + "&pn=10")
    state.page = results.ResultPage(tuple(reversed(state.rows)), (state.next,), 1, source)

    def read(focus, windows, stopped):
        assert not stopped() and not focus.secure
        return state.page

    monkeypatch.setattr(results, "read_page", read)
    monkeypatch.setattr(results, "document_focused", lambda f, *_: f.role == "AXWebArea" and not f.editable)
    monkeypatch.setattr(results, "scroll_anchor", lambda *_: ((55, 37), state.verify))
    return state


@pytest.mark.parametrize(("phrase", "point"), [
    ("打开第一个", (70, 25)), ("打开第二条", (70, 60)), ("点击华为开发者联盟", (70, 25)),
    ("打开华为开发者联盟官网", (70, 25)), ("open the second link", (70, 60)), ("再打开最后一个结果", (70, 60)),
    ("下一叶", (130, 90)), ("跳到第二页", (130, 90)),
])
async def test_visible_reference_uses_one_verified_human_pointer_gesture(
    desktop: Replay, search_results: SimpleNamespace, phrase: str, point: tuple[int, int],
) -> None:
    session = worker.DesktopSession(worker.settings())
    status = await session.perform(phrase)
    if point[0] == 130:
        assert "第 2 页" in json.loads(status)["notice"]
    else:
        assert status == "done"
    assert search_results.verify.call_count >= 2 and search_results.arrived.called
    assert desktop.position == pytest.approx(point, abs=1)
    assert len([e for e in desktop.posted if e.kind == "mouse_move"]) > 1
    assert desktop.events.count(("mouse_down", "left")) == desktop.events.count(("mouse_up", "left")) == 1
    assert not desktop.prompts and not any(e.kind in {"unicode", "key_down"} for e in desktop.posted)


@pytest.mark.parametrize("phrase", [
    "打开第八条", "打开官网", "打开火星官网", "回到第一页", "上一叶", "现在第几页", "回到第几页了",
])
async def test_unmatched_ambiguous_page_edges_and_status_never_guess(
    desktop: Replay, search_results: SimpleNamespace, phrase: str,
) -> None:
    session = worker.DesktopSession(worker.settings())
    assert json.loads(await session.perform(phrase))["notice"]
    assert not desktop.events and not desktop.prompts


@pytest.mark.parametrize("phrase", ["打开第一个", "打开第二页", "向下滚动"])
async def test_motion_before_press_prevents_stale_mouse_input(
    desktop: Replay, search_results: SimpleNamespace, phrase: str,
) -> None:
    search_results.verify.side_effect = lambda _: not any(event.kind == "mouse_move" for event in desktop.posted)
    session = worker.DesktopSession(worker.settings())
    assert await session.perform(phrase) == "uncertain"
    assert desktop.posted and all(e.kind == "mouse_move" for e in desktop.posted)
    assert not desktop.prompts and not session.kill.stopped


@pytest.mark.parametrize(("phrase", "key"), [
    ("回到顶部", "home"), ("滑到底部", "end"), ("往下翻一屏", "pagedown"), ("向上滑一页", "pageup"),
])
async def test_document_keyboard_gestures_are_not_browser_history(
    desktop: Replay, search_results: SimpleNamespace, phrase: str, key: str,
) -> None:
    session = worker.DesktopSession(worker.settings())
    assert await session.perform(phrase) == "done"
    assert _pressed(desktop) == [key]
    desktop.events.clear()
    desktop.focus = replace(desktop.focus, role="AXTextField", editable=True)
    assert "正文" in json.loads(await session.perform(phrase))["notice"]
    assert not desktop.events and not desktop.prompts


@pytest.mark.parametrize(("phrase", "sign"), [("向上滚动了", 1), ("向下滚动", -1)])
async def test_wheel_is_anchored_to_page_content_and_not_the_last_cursor_position(
    desktop: Replay, search_results: SimpleNamespace, phrase: str, sign: int,
) -> None:
    session = worker.DesktopSession(worker.settings())
    assert await session.perform(phrase) == "done"
    wheel, = (e for e in desktop.posted if e.kind == "scroll")
    assert sign * wheel.dy > 0 and (wheel.x, wheel.y) == pytest.approx((55, 37), abs=1)
    assert search_results.verify.call_count >= 2
    assert not _pressed(desktop) and not desktop.prompts


async def test_new_result_request_after_clarification_keeps_listening(
    desktop: Replay, search_results: SimpleNamespace,
) -> None:
    session = worker.DesktopSession(worker.settings())
    session.history.append(worker.TurnMemory(session.loop.time(), "选择搜索结果", "asked", "打开哪个？", (), (), (), ()))
    assert await session.perform("点击华为开发者联盟") == "done"
    assert desktop.events.count(("mouse_down", "left")) == 1 and not desktop.prompts


@pytest.mark.parametrize("valid", [True, False])
async def test_one_baidu_query_then_click_requires_matching_url_and_fresh_document(
    desktop: Replay, search_results: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, valid: bool,
) -> None:
    # The browser gives its address field focus after Cmd+T and returns focus
    # to the results when the user finishes the address with Return.
    post = desktop.post

    def focus_field(event: OSEvent) -> None:
        post(event)
        if event.kind == "key_up" and event.key in {"t", "return"}:
            typing = event.key == "t"
            desktop.focus = replace(desktop.focus, role="AXTextField" if typing else "AXWebArea",
                                    editable=typing, element=object())

    monkeypatch.setattr(desktop, "post", focus_field)
    monkeypatch.setattr(browser, "address_field", lambda focus, _: focus.pid == 301)
    monkeypatch.setattr(browser, "address_matches", lambda focus, _, text: (
        focus.pid == 301 and "".join(s for kind, s in desktop.events if kind == "unicode") == text
        and text.startswith("https://www.baidu.com/s?wd=")
    ))
    if not valid:
        search_results.page = replace(search_results.page, url="https://www.baidu.com/s?wd=旧页面")
    session = worker.DesktopSession(worker.settings())
    reply = await session.perform("在百度搜索鸿蒙然后打开第二个")
    if valid:
        assert reply == "done"
        assert desktop.position == pytest.approx((70, 60), abs=1)
    else:
        assert "未点击" in json.loads(reply)["notice"]
    assert desktop.events.count(("mouse_down", "left")) == int(valid)
    assert _pressed(desktop).count("return") == 1 and not desktop.prompts
