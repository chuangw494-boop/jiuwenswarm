# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Replay context-dependent requests against a simulated desktop with no real OS input or applications."""

from __future__ import annotations

import json
from dataclasses import replace
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import Mock

import pytest

from jiuwenswarm.channels.desktop.electron import jiuwendive_apps as apps
from jiuwenswarm.channels.desktop.electron import jiuwendive_browser as browser

HAS_RUNTIME = find_spec("openskydive") is not None
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not HAS_RUNTIME, reason="Requires the optional Open Skydive runtime"),
]

if HAS_RUNTIME:
    from jiuwenswarm.channels.desktop.electron import jiuwendive_controls as controls
    from jiuwenswarm.channels.desktop.electron import jiuwendive_worker as worker
    from jiuwenswarm.channels.desktop.electron.jiuwendive_actions import Action, plan_speech
    from jiuwenswarm.channels.desktop.electron.jiuwendive_routing import DesktopRoutes
    from tests.electron.test_jiuwendive_desktop_routes import _pressed, desktop
    from tests.electron.test_jiuwendive_worker import Replay, direct_editor, direct_replay, replay


@pytest.mark.parametrize(("phrase", "target"), [
    ("在这个工程里新建一个 test.py 文件", "create_file"),
    ("接下来在当前项目中打开 README.md", "open_file"),
    ("请在本工作区内打开命令面板", "command"),
])
async def test_relative_project_scope_requires_a_verified_project(
    desktop: Replay, phrase: str, target: str,
) -> None:
    focus = replace(desktop.focus, pid=107)
    routes = DesktopRoutes()
    initial = plan_speech(phrase, in_editor=True)
    assert not initial
    assert await routes.resolve(phrase, focus, initial) == []
    assert await routes.resolve(phrase, focus, initial, editor_project=False) == []
    assert await routes.resolve(phrase, replace(focus, secure=True), initial, editor_project=True) == []
    assert await routes.resolve(phrase, replace(focus, pid=301), initial, editor_project=True) == []
    resolved = await routes.resolve(phrase, focus, initial, editor_project=True)
    assert len(resolved) == 1 and resolved[0].kind == "editor" and resolved[0].target == target


@pytest.mark.parametrize("phrase", [
    "在当前项目里打开浏览器", "在这个项目里新建另一个 Python 工程叫 Extra", "在当前工程中安装微软的 Python 插件",
    "在当前项目中输入“执行代码”", "在这个工作区里不要新建 demo.py", "在这个工程里打开文件夹 ../escape",
    "在当前项目里打开 README.md，然后切换到微信",
])
async def test_project_qualifier_cannot_retarget_the_session_or_authorize_other_operations(
    desktop: Replay, phrase: str,
) -> None:
    result = await DesktopRoutes().resolve(phrase, replace(desktop.focus, pid=107), [], editor_project=True)
    assert not result or result == [Action("ask", "path")]


@pytest.mark.parametrize("identified", [True, False])
async def test_show_new_document_moves_real_pointer_only_if_the_selected_tab_is_verified(
    desktop: Replay, direct_editor: list[tuple[str, ...]], monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
    identified: bool,
) -> None:
    point = Mock(return_value=(110, 34) if identified else None)
    monkeypatch.setattr(controls, "editor_tab_point", point)
    monkeypatch.setattr(controls, "workspace_matches", lambda focus, folder, _: focus.pid == 107 and folder == "星辰")
    monkeypatch.setattr(controls, "title_matches", lambda focus, filename, _: focus.pid == 107 and filename == "main.py")
    session = worker.DesktopSession(worker.settings())
    assert await session.perform("打开 VS Code") == "done"
    assert "星辰/main.py" in json.loads(await session.perform("创建一个叫星辰的 Python 项目"))["notice"]
    assert (tmp_path / "星辰" / "main.py").is_file()
    assert point.call_args.args[1] == "main.py"
    assert all(kind == "mouse_move" for kind, _ in desktop.events)
    assert desktop.position == ((110.5, 34.5) if identified else (10, 20))
    assert len(direct_editor) == 2 and not desktop.prompts


@pytest.mark.parametrize("case", ["hit", "occluded", "tiny", "outside", "invalid", "leaves"])
async def test_show_verified_browser_field_never_clicks_or_types_into_a_changed_target(
    desktop: Replay, monkeypatch: pytest.MonkeyPatch, case: str,
) -> None:
    bounds = {
        "tiny": (1, 2, 2, 3), "outside": (180, 20, 200, 30), "invalid": (0, 1, float("inf"), 4),
    }.get(case, (16, 18, 116, 42))
    monkeypatch.setattr(worker, "focus_bounds", lambda _: bounds)
    monkeypatch.setattr(browser, "address_field", lambda focus, _: focus.pid == 301)
    monkeypatch.setattr(browser, "address_matches", lambda focus, _, query: ("unicode", query) in desktop.events)
    hit = Mock(return_value=case != "occluded")
    if case == "leaves":
        hit.side_effect = [True, True, False]
    monkeypatch.setattr(controls, "focus_at_point", hit)
    session = worker.DesktopSession(worker.settings())
    result = await session.perform("用 Safari 搜索上海天气")
    if case == "leaves":
        assert result == "uncertain"
        assert not any(kind == "unicode" for kind, _ in desktop.events)
        assert "return" not in _pressed(desktop)
    else:
        assert "搜索" in json.loads(result)["notice"]
        assert desktop.events.count(("unicode", "上海天气")) == 1
        assert _pressed(desktop)[-1] == "return"
    assert not any(kind in ("mouse_down", "mouse_up") for kind, _ in desktop.events)
    assert desktop.position == ((66.5, 30.5) if case in {"hit", "leaves"} else (10, 20))
    assert not desktop.prompts


async def test_active_project_followups_create_inside_the_same_project_and_recheck_focus_before_writes(
    desktop: Replay, direct_editor: list[tuple[str, ...]], monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    visible = True
    monkeypatch.setattr(controls, "workspace_matches", lambda focus, folder, _: (
        visible and focus.pid == 107 and folder == "星辰"
    ))
    monkeypatch.setattr(controls, "title_matches", lambda focus, filename, _: focus.pid == 107)
    session = worker.DesktopSession(worker.settings())
    assert await session.perform("打开 VS Code") == "done"
    assert "question" in json.loads(await session.perform("创建一个 Python 项目"))
    assert "星辰/main.py" in json.loads(await session.perform("就叫星辰"))["notice"]
    message = json.loads(await session.perform("在这个工程里新建一个 test.py 文件"))["notice"]
    created = tmp_path / "星辰" / "test.py"
    assert "已新建" in message and created.is_file() and not (tmp_path / "test.py").exists()
    assert direct_editor[-1] == ("--reuse-window", str(created.resolve()))
    assert "未授权" in json.loads(await session.perform("在当前项目中构建并运行"))["notice"]
    assert not desktop.events
    monkeypatch.setenv("JIUWENDIVE_EDITOR_ACTIONS", "1")
    message = json.loads(await session.perform("在当前项目中构建并运行"))["notice"]
    assert "触发构建" in message and "触发运行" in message and "成功" not in message
    assert _pressed(desktop) == ["cmd", "shift", "b", "control", "f5"]
    visible = False
    desktop.events.clear()
    assert "切换" in json.loads(await session.perform("在这个工程里创建 notes.py"))["notice"]
    assert not desktop.events and not desktop.prompts and not list(tmp_path.rglob("notes.py"))


async def test_an_unqualified_extension_search_does_not_bind_future_install_authority(
    desktop: Replay, direct_editor: list[tuple[str, ...]], monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("JIUWENDIVE_EDITOR_ACTIONS", "1")
    session = worker.DesktopSession(worker.settings())
    assert await session.perform("请打开 Visual Studio Code") == "done"
    assert "未安装" in json.loads(await session.perform("再安装 Python 插件"))["notice"]
    desktop.events.clear()
    desktop.replies = ['say "请说完整的扩展名称。"\n']
    assert "question" in json.loads(await session.perform("就安装微软的那个"))
    assert direct_editor == [()] and not desktop.events


async def test_next_app_command_uses_live_identity_and_preserves_execution_guards(
    desktop: Replay, monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = worker.DesktopSession(worker.settings())
    assert await session.perform("打开鸿蒙开发工具") == "done"
    assert await session.perform("在里面打开项目视图") == "done"
    assert await session.perform("接下来在里面搜索整个项目") == "done"
    assert _pressed(desktop) == ["cmd", "1", "cmd", "shift", "f"]
    desktop.events.clear()
    assert "未授权" in json.loads(await session.perform("在这里运行这个工程"))["notice"]
    assert not desktop.events
    monkeypatch.setenv("JIUWENDIVE_EDITOR_ACTIONS", "1")
    desktop.focus = replace(desktop.focus, pid=205, window=object(), element=object())
    desktop.replies = ['say "请先确认当前项目。"\n']
    assert "question" in json.loads(await session.perform("在当前项目里运行这个工程"))
    assert not desktop.events


async def test_relative_text_dictation_stays_in_the_active_text_editor_and_stops_on_takeover(desktop: Replay) -> None:
    session = worker.DesktopSession(worker.settings())
    assert await session.perform("打开文本编辑器") == "done"
    assert await session.perform("在里面新建一份文档") == "done"
    await session.perform("在这里输入“新的一天，然后按回车”")
    assert _pressed(desktop) == ["cmd", "n"]
    assert "".join(text for kind, text in desktop.events if kind == "unicode") == "新的一天，然后按回车"
    desktop.events.clear()
    session.listening = True
    session.speech_active = True
    session.user_input("key_down")
    assert await session.perform("在这里输入“暂停后不应输入”") == "interrupted"
    assert session.takeover and not session.kill.stopped
    assert not desktop.events and not desktop.prompts


@pytest.mark.parametrize(("pid", "editable", "speech"), [
    (206, True, "在这里输入“hello”"), (207, False, "在这里输入“hello”"),
    (207, True, "在这里输入“hello”然后按回车"), (207, True, "在里面输入明文"),
    (205, True, "在这个文档里输入“hello”"), (301, True, "在这里输入“hello”"),
])
async def test_relative_dictation_does_not_expand_to_unverified_fields_or_a_submit(
    desktop: Replay, pid: int, editable: bool, speech: str,
) -> None:
    focus = replace(desktop.focus, pid=pid, editable=editable)
    result = await DesktopRoutes().resolve(speech, focus, plan_speech(speech))
    assert not result or result == [Action("blocked")]


@pytest.mark.parametrize("speech", ["打开流光绘图", "打开我刚收藏的网页", "帮我打开官网", "打开一个不存在的应用"])
async def test_unknown_apps_and_browsing_references_use_visual_resolution_without_attempting_a_launch(
    desktop: Replay, speech: str,
) -> None:
    desktop.focus = replace(desktop.focus, pid=301)
    desktop.replies = ['say "请说明要打开的目标。"\n']
    session = worker.DesktopSession(worker.settings())
    assert "question" in json.loads(await session.perform(speech))
    assert desktop.prompts and not desktop.events


async def test_an_ambiguous_alias_does_not_retry_under_a_unique_translated_name(
    desktop: Replay, monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = apps.InstalledApp("Calculator", "/fixture/Calculator.app", "com.apple.calculator")
    second = apps.InstalledApp("计算器", "/fixture/Other.app", "org.example.other")
    monkeypatch.setattr(apps, "discover_apps", Mock(return_value=(first, second)))
    routes = DesktopRoutes()
    assert await routes.resolve("打开计算器", desktop.focus, plan_speech("打开计算器")) == []
    opened, = await routes.resolve("打开一个 Calculator", desktop.focus, plan_speech("打开一个 Calculator"))
    assert opened.params["operation"] == apps.AppAction(first, "open")


async def test_browser_references_submit_only_verified_query_text_and_bookmark_without_clicking_confirm(
    desktop: Replay, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(browser, "address_field", lambda focus, _: focus.pid == 301)
    monkeypatch.setattr(browser, "address_matches", lambda focus, _, text: (
        focus.pid == 301 and text == "".join(value for kind, value in desktop.events if kind == "unicode")
    ))
    session = worker.DesktopSession(worker.settings())
    assert await session.perform("打开浏览器") == "done"
    for phrase, value in (("在里面打开百度首页", "https://www.baidu.com"), ("在这里搜一下手机评测", "手机评测")):
        desktop.events.clear()
        assert "提交" in json.loads(await session.perform(phrase))["notice"]
        assert _pressed(desktop) == ["cmd", "t", "return"]
        assert "".join(text for kind, text in desktop.events if kind == "unicode") == value
    desktop.events.clear()
    assert "核对" in json.loads(await session.perform("把这个页面加进收藏夹"))["notice"]
    assert _pressed(desktop) == ["cmd", "d"]
    desktop.events.clear()
    assert await session.perform("搜索上面的内容") == "blocked"
    assert not desktop.events and not desktop.prompts
