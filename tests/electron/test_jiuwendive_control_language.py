# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Bilingual named-control speech tests. Use only simulated windows and input backends."""

from __future__ import annotations

from copy import copy
from importlib.util import find_spec
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from jiuwenswarm.channels.desktop.electron import jiuwendive_browser as browser
from jiuwenswarm.channels.desktop.electron import jiuwendive_controls as controls
from tests.electron.test_jiuwendive_controls import mac, win

HAS_RUNTIME = find_spec("openskydive") is not None
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not HAS_RUNTIME, reason="Requires the optional Open Skydive runtime"),
]

if HAS_RUNTIME:
    from openskydive.types import DisplayGeometry, Frame

    from jiuwenswarm.channels.desktop.electron import jiuwendive_worker as worker
    from jiuwenswarm.channels.desktop.electron.jiuwendive_actions import Action, command_for, plan_speech
    from tests.electron.test_jiuwendive_worker import Replay, direct_replay, replay


@pytest.mark.parametrize(("speech", "verb", "name", "region"), [
    ("选中右上角的导入按钮", "click", "导入", (1, -1)),
    ("点击一下左边那个资料库按钮", "click", "资料库", (-1, 0)),
    ("鼠标移到右上角的导入按钮上", "move", "导入", (1, -1)),
    ("帮我点击左边列表里的文档助手", "click", "文档助手", (-1, 0)),
    ("请把鼠标悬停在右上方的保存按钮上方", "move", "保存", (1, -1)),
    ("左键单击右侧栏里的文件", "click", "文件", (1, 0)),
    ("鼠标右键点击一下左下方的下载按钮", "right", "下载", (-1, 1)),
    ("请双击一下右边列表中的文档助手", "double", "文档助手", (1, 0)),
    ("轻点屏幕底部的那个链接", "click", "链接", (0, 1)),
    ("鼠标移动到左侧工具栏中的设置按钮上面", "move", "设置", (-1, 0)),
    ("点击一下屏幕右上角上传按钮", "click", "上传", (1, -1)),
    ("点击左侧的中转站按钮", "click", "中转站", (-1, 0)),
    ("点击屏幕录制按钮", "click", "屏幕录制", None),
    ("点击右侧的文档助手按钮上", "click", "文档助手", (1, 0)),
    ("选中左边那个列表里的文档助手", "click", "文档助手", (-1, 0)),
    ("click on the top right Import button", "click", "import", (1, -1)),
    ("hover over the Save button", "move", "save", None),
    ("Please hover on the upper-right corner Import button.", "move", "import", (1, -1)),
    ("select the lower-left Export button", "click", "export", (-1, 1)),
    ("single-click on the left sidebar Files button", "click", "files", (-1, 0)),
    ("double-click the Save button at the bottom right", "double", "save", (1, 1)),
    ("right-click on the top-left corner Report button", "right", "report", (-1, -1)),
    ("Click on the Save button in the upper right corner", "click", "save", (1, -1)),
    ("Click the Screen Recording button", "click", "screen recording", None),
    ("select the Save button on the right hand side", "click", "save", (1, 0)),
    ("hover over the left hand side Save button", "move", "save", (-1, 0)),
])
def test_spoken_control_keeps_one_action_and_one_literal_target(
    speech: str, verb: str, name: str, region: tuple[int, int] | None,
) -> None:
    action, = plan_speech(speech)
    assert (action.kind, action.target) == ("control", verb)
    assert controls._positioned_name(action.params["label"]) == (name, region)


@pytest.mark.parametrize(("speech", "literal", "name", "region"), [
    ("点击“左边那个资料库按钮”", "“左边那个资料库按钮”", "左边那个资料库按钮", None),
    ("点开左侧的“右上角导入”按钮", "左侧的“右上角导入”按钮", "右上角导入", (-1, 0)),
    ("点击左边列表里的「下载按钮」", "左边列表里的「下载按钮」", "下载按钮", (-1, 0)),
    ("点击“保存，然后导出”按钮", "“保存，然后导出”按钮", "保存,然后导出", None),
    ("点击一下“取消”按钮", "“取消”按钮", "取消", None),
    ("点击“打开 VS Code”", "“打开 VS Code”", "打开 vs code", None),
    ("右键点击“拖动”", "“拖动”", "拖动", None),
    ('click on the "Save and Close" button', '"Save and Close" button', "save and close", None),
    ('hover over the "Top Right" button', '"Top Right" button', "top right", None),
    ("hover over ‘New File’", "‘New File’", "new file", None),
    ('click the "Save button" on the left', '"Save button" on the left', "save button", (-1, 0)),
])
def test_quoted_control_names_are_data_not_more_commands_or_regions(
    speech: str, literal: str, name: str, region: tuple[int, int] | None,
) -> None:
    action, = plan_speech(speech, in_editor=True)
    assert action.kind == "control" and action.params["label"] == literal
    assert controls._positioned_name(literal) == (name, region)


@pytest.mark.parametrize("speech", [
    "选中", "选中右上角", "点击右上角", "点击一下左边那个按钮", "点击右边的那个", "点左边或右边的导入按钮",
    "点击右上角的左侧导入按钮", "点击右侧的“导入”或“导出”按钮", "点击保存按钮如果它可用",
    "点击导入按钮，前提是已经登录", "如果能看到，就点击保存按钮", "不要点击左边的导入按钮",
    "帮我看看是否可以点击左边的导入按钮", "选中第三条搜索结果", "点击左边第一个文档助手",
    "选中所有文本", "点击右上角的“导入按钮", "手指往右移动", "手指往右移动30个像素",
    "右键往右移动三十像素", "向右移动", "右手点击", "拖动到右上角的导入按钮", "click on the button",
    "click on the first Import button", "hover over the next result", "select the fourth report button",
    "click the Save button if available", "Click the left Save button on the right", "do not click the Save button",
    "click Save or Cancel", "click the Save button before I sign in", "clickbait", "movement right",
    "右键拖动", "右键移动鼠标", "选择左侧所有文件", "点击 3 号按钮", "选中“测试文本”",
    "select the left side text", "click on the button #3", "right-click drag", "click item 4",
])
def test_relative_conditional_ambiguous_or_incomplete_requests_do_not_generate_local_input(speech: str) -> None:
    assert not plan_speech(speech)


@pytest.mark.parametrize(("speech", "expected"), [
    ("打开 VS Code", Action("editor", "open")),
    ("在 VS Code 中打开命令面板", Action("editor", "command", {"name": "palette"})),
    ("打开文本编辑器", None),
    ("鼠标往右移动三十个像素", Action("pointer", "move", {"offset": (30, 0)})),
    ("鼠标移到屏幕中间", Action("pointer", "move", {"fraction": (0.5, 0.5)})),
    ("右键点击 320,250", Action("pointer", "right", {"position": (320, 250)})),
    ("double click here", Action("pointer", "double")),
])
def test_application_commands_and_unambiguous_physical_pointer_commands_stay_separate(
    speech: str, expected: Action | None,
) -> None:
    step, = plan_speech(speech)
    if expected is None:
        assert step.kind == "open"
    else:
        assert step == expected


def test_browser_address_bar_and_numbered_tabs_keep_their_own_shortcuts() -> None:
    for speech, op in (("选中地址栏", "address_bar"), ("select the 2nd tab", "tab"), ("select tab 2", "tab")):
        assert not plan_speech(speech)
        action = browser.plan_browser(speech, in_browser=True)
        assert action and action.op == op


def test_quoted_dictation_and_project_specification_do_not_become_control_clicks() -> None:
    step, = plan_speech("输入“选中右上角的导入按钮，然后点击左边列表里的文档助手”")
    assert step.kind == "instant" and step.params["intent"].kind == "type"
    assert step.params["intent"].text == "选中右上角的导入按钮，然后点击左边列表里的文档助手"
    project, = plan_speech("请用 VS Code 新建 index.html，点击加号按钮后计算总和")
    assert project.target == "create_file" and "点击加号按钮" in project.params["generate"]


def test_mac_list_qualifier_needs_a_unique_hit_and_hover_never_converts_to_a_click(mac: SimpleNamespace) -> None:
    mac.window.AXPosition = SimpleNamespace(x=-400, y=-100)
    mac.window.AXSize = SimpleNamespace(width=400, height=300)
    mac.button.AXTitle = "文档助手"
    other = copy(mac.button)
    other.AXPosition = SimpleNamespace(x=-140, y=90)
    mac.window.AXChildren.append(other)
    action, = plan_speech("鼠标移到左边列表里的文档助手按钮上")
    label = action.params["label"]
    point = controls.control_point(mac.focus, label, Mock(), lambda: False)
    assert point == (-270.5, -50)
    frame = Frame(b"", 400, 300, 0, display=DisplayGeometry(2, -400, -100, 400, 300, scale=1, is_main=False))
    assert command_for(action, frame, None) is None
    command = command_for(action, frame, None, control=point)
    assert command and command.verb == "move"
    assert not any(key == "AXValue" for _, key in mac.reads)
    other.AXPosition = SimpleNamespace(x=-335, y=65)
    assert controls.control_point(mac.focus, label, Mock(), lambda: False) is None


def test_windows_english_suffix_requires_a_unique_live_button_and_rechecks_disabled_state(win: SimpleNamespace) -> None:
    win.root.CurrentBoundingRectangle = SimpleNamespace(left=-640, top=-480, right=0, bottom=0)
    other = copy(win.button)
    other.CurrentBoundingRectangle = SimpleNamespace(left=-620, right=-530, top=-432, bottom=-380)
    win.matches.Length = 2
    win.matches.GetElement = lambda index: [other, win.button][index]
    action, = plan_speech("right-click on the Save button in the lower right corner")
    label = action.params["label"]
    assert action.target == "right"
    assert controls.control_point(win.focus, label, win.windows, lambda: False) == (-81, -74)
    win.button.CurrentIsEnabled = False
    assert controls.control_point(win.focus, label, win.windows, lambda: False) is None


def test_ocr_and_accessibility_receive_the_same_literal_control_name(
    mac: SimpleNamespace, monkeypatch: pytest.MonkeyPatch,
) -> None:
    detector = Mock(return_value=[(210.0, 30.0)])
    monkeypatch.setattr(controls, "label_centers", detector)
    action, = plan_speech("点击一下左侧工具栏里的“保存”按钮")
    spoken = action.params["label"]
    assert controls.screen_candidates(b"synthetic", spoken) == [(210.0, 30.0)]
    detector.assert_called_once_with(b"synthetic", "保存")
    mac.window.AXPosition = SimpleNamespace(x=-400, y=-100)
    mac.window.AXSize = SimpleNamespace(width=400, height=300)
    assert controls.control_point(mac.focus, spoken, Mock(), lambda: False) == (-270.5, -50)


@pytest.mark.parametrize(("speech", "name", "region", "click"), [
    ("选中右上角的导入按钮", "导入", (1, -1), True),
    ("点击一下左边那个资料库按钮", "资料库", (-1, 0), True),
    ("鼠标移到右上角的导入按钮上", "导入", (1, -1), False),
    ("帮我点击左边列表里的文档助手", "文档助手", (-1, 0), True),
    ("click on the top right Import button", "import", (1, -1), True),
    ("hover over the Save button", "save", None, False),
])
async def test_worker_clicks_only_a_confirmed_target_and_hover_sends_only_motion(
    direct_replay: Replay, monkeypatch: pytest.MonkeyPatch, speech: str, name: str, region: tuple[int, int] | None,
    click: bool,
) -> None:
    point = (36.5, 34.5) if region == (-1, 0) else (110.5, 24.5)
    lookup = Mock(return_value=point)
    monkeypatch.setattr(controls, "control_point", lookup)
    session = worker.DesktopSession(worker.settings())
    assert await session.perform(speech) == "done"
    assert direct_replay.position == point and not direct_replay.prompts
    assert lookup.call_count >= (2 if click else 1)
    for call in lookup.call_args_list:
        assert controls._positioned_name(call.args[1]) == (name, region)
    buttons = [(kind, value) for kind, value in direct_replay.events if kind != "mouse_move"]
    assert buttons == ([("mouse_down", "left"), ("mouse_up", "left")] if click else [])


async def test_changed_match_after_mouse_movement_cannot_click_the_replacement(
    direct_replay: Replay, monkeypatch: pytest.MonkeyPatch,
) -> None:
    lookup = Mock(side_effect=[(110.5, 24.5), None])
    monkeypatch.setattr(controls, "control_point", lookup)
    session = worker.DesktopSession(worker.settings())
    assert await session.perform("点击一下右上角的导入按钮") == "uncertain"
    assert lookup.call_count == 2 and not direct_replay.prompts
    assert all(kind == "mouse_move" for kind, _ in direct_replay.events)
