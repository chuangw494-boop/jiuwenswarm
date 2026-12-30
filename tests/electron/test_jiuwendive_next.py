# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Exercise local speech plans and native command mapping without a desktop."""

from __future__ import annotations

from importlib.util import find_spec
from types import SimpleNamespace

import pytest

HAS_OPENSKYDIVE = find_spec("openskydive") is not None
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not HAS_OPENSKYDIVE, reason="Requires the optional Open Skydive runtime"),
]

if HAS_OPENSKYDIVE:
    from openskydive.types import DisplayGeometry, Frame

    from jiuwenswarm.channels.desktop.electron import jiuwendive_actions as actions
    from jiuwenswarm.channels.desktop.electron.jiuwendive_actions import Action, command_for, plan_speech


@pytest.mark.parametrize(("sentence", "name"), [
    ("帮我创建一个生成随机数的 Python 文件 randomize.py", "randomize.py"),
    ("在 Visual Studio Code 里新建一个计算采购总金额的 python 文件 sum.py", "sum.py"),
    ("创建一个显示时间的 JavaScript 文件 clock.js", "clock.js"),
])
def test_description_before_a_complete_source_name(sentence: str, name: str) -> None:
    action, = plan_speech(sentence, in_editor=True)
    assert (action.kind, action.target, action.params["path"]) == ("editor", "create_file", name)
    assert name in action.params["generate"]


@pytest.mark.parametrize("sentence", [
    "帮我创建一个生成随机数的 Python 文件 randomize.js",
    "帮我创建一个生成随机数的 Python 文件 ../randomize.py",
    "帮我创建一个运行指令的 Python 文件 cli.py",
    "帮我创建一个生成随机数的 Python 文件 code file.py",
])
def test_ambiguous_filename_or_extension_never_materialized(sentence: str) -> None:
    assert not any(step.target == "create_file" for step in plan_speech(sentence, in_editor=True))


@pytest.mark.parametrize("phrase", ["点开", "轻点", "点选"])
def test_natural_click_keeps_the_location_qualifier(phrase: str) -> None:
    action, = plan_speech(phrase + "右上角的导入按钮")
    assert (action.kind, action.target) == ("control", "click")
    assert action.params["label"] == "右上角的导入按钮"


@pytest.fixture
def frame() -> Frame:
    """Represent a downscaled capture of a display above and left of the main screen."""
    display = DisplayGeometry(2, -1600, -900, 1600, 900, scale=2, is_main=False)
    return Frame(b"", 800, 450, 0, display=display)


@pytest.mark.parametrize("speech", [
    "请帮我打开VSCode。", "打开 V S Code", "打开微爱思扣的", "Please open VS Code.",
    "launch Visual Studio Code", "打开ＶＳ Ｃｏｄｅ", "启动 Visual Studio Code.app", "switch to VS Code",
])
def test_editor_launch_uses_the_stable_editor_adapter(speech: str) -> None:
    assert plan_speech(speech) == [Action("editor", "open")]


@pytest.mark.parametrize(("phrase", "command"), [
    ("格式化代码", "format"), ("Go to definition", "definition"), ("跳转到定义", "definition"),
    ("查看引用", "references"), ("查找符号", "symbol"), ("重命名符号", "rename_symbol"),
    ("切换行注释", "toggle_comment"), ("切换自动换行", "word_wrap"), ("切换断点", "breakpoint"),
    ("文件内查找", "find"), ("快速修复", "quick_fix"), ("转到行", "go_to_line"),
])
def test_editor_commands_keep_the_active_file(phrase: str, command: str) -> None:
    assert plan_speech(phrase, in_editor=True) == [Action("editor", "command", {"name": command})]


@pytest.mark.parametrize("name", [
    "Visual Studio", "Visual Studio Code Insiders", "VSCodium", "Cursor", "IntelliJ IDEA", "Obsidian",
])
def test_other_app_names_remain_distinct_in_editor_context(name: str) -> None:
    assert plan_speech(f"打开 {name}", in_editor=True) == [Action("open", name)]


@pytest.mark.parametrize(("platform", "notes", "excel"), [
    ("darwin", "TextEdit", "Microsoft Excel"),
    ("win32", "Notepad", "Excel"),
])
def test_multiple_apps_follow_spoken_order(
    monkeypatch: pytest.MonkeyPatch, platform: str, notes: str, excel: str,
) -> None:
    monkeypatch.setattr(actions, "sys", SimpleNamespace(platform=platform))
    assert plan_speech("先打开计算器，然后启动记事本，再切换到 Excel，然后打开谷歌浏览器。") == [
        Action("open", "Calculator"), Action("open", notes), Action("open", excel), Action("open", "Google Chrome"),
    ]


def test_switching_away_from_editor_preserves_the_requested_app_and_control() -> None:
    assert plan_speech("打开计算器，然后点7，然后点加号，然后点9", in_editor=True) == [
        Action("open", "Calculator"),
        Action("control", "click", {"label": "7"}),
        Action("control", "click", {"label": "加号"}),
        Action("control", "click", {"label": "9"}),
    ]


def test_unpunctuated_transcript_uses_two_real_apps() -> None:
    assert plan_speech("先打开计算器再打开火狐浏览器") == [
        Action("open", "Calculator"), Action("open", "Firefox"),
    ]


def test_windows_file_explorer_is_not_an_editor_view(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(actions, "sys", SimpleNamespace(platform="win32"))
    assert plan_speech("打开文件资源管理器") == [Action("open", "File Explorer")]


def test_macos_app_bundle_is_not_a_workspace_file(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(actions, "sys", SimpleNamespace(platform="darwin"))
    launch, = plan_speech("打开 Safari.app", in_editor=True)
    assert launch.kind == "open" and launch.target.removesuffix(".app") == "Safari"


@pytest.mark.parametrize(("speech", "query"), [
    ("帮我打开浏览器搜索上海天气。", "上海天气"),
    ("打开浏览器，然后搜索上海天气", "上海天气"),
    ("Open the browser and search for Python", "Python"),
    ("用浏览器搜索 VS Code 快捷键", "VS Code 快捷键"),
    ("在浏览器搜索安装 ms-python.python 的教程", "安装 ms-python.python 的教程"),
    ("打开浏览器搜索创建 Python 项目的教程", "创建 Python 项目的教程"),
])
def test_search_subject_is_never_an_editor_instruction(speech: str, query: str) -> None:
    assert plan_speech(speech, in_editor=True) == [Action("browser", query)]


@pytest.mark.parametrize(("platform", "modifier"), [("darwin", "cmd"), ("win32", "control")])
def test_named_browser_tab_then_quoted_input_and_explicit_submit(
    monkeypatch: pytest.MonkeyPatch, frame: Frame, platform: str, modifier: str,
) -> None:
    monkeypatch.setattr(actions, "sys", SimpleNamespace(platform=platform))
    launch, tab, enter_text, submit = plan_speech(
        "切换到 Chrome，然后打开新标签页，然后输入“VS Code，然后运行”，然后按回车", in_editor=True,
    )
    assert launch == Action("open", "Google Chrome")
    commands = [command_for(step, frame, None) for step in (tab, enter_text, submit)]
    assert [(command.verb, command.args) for command in commands if command] == [
        ("press", {"keys": [modifier, "t"]}),
        ("type", {"text": "VS Code，然后运行"}),
        ("press", {"keys": ["return"]}),
    ]


@pytest.mark.parametrize(("speech", "expected"), [
    ("切换到下一个标签页", ["control", "tab"]),
    ("切换到上一个标签页", ["control", "shift", "tab"]),
    ("previous tab", ["control", "shift", "tab"]),
    ("按下回车", ["return"]),
])
def test_browser_shortcuts_cannot_be_swallowed_by_app_launch(frame: Frame, speech: str, expected: list[str]) -> None:
    action, = plan_speech(speech)
    command = command_for(action, frame, None)
    assert command and command.verb == "press" and command.args["keys"] == expected


@pytest.mark.parametrize(("speech", "literal"), [
    ("输入“你好，然后再见”", "你好，然后再见"),
    ("输入“请打开VSCode然后安装ms-python.python插件”", "请打开VSCode然后安装ms-python.python插件"),
    ('type "create main.py"', "create main.py"),
    ('type "install ms-python.python extension"', "install ms-python.python extension"),
])
def test_quoted_dictation_is_one_literal_even_in_editor_context(frame: Frame, speech: str, literal: str) -> None:
    action, = plan_speech(speech, in_editor=True)
    assert action.kind == "instant"
    command = command_for(action, frame, None)
    assert command and command.verb == "type" and command.args["text"] == literal


@pytest.mark.parametrize("speech", [
    "不要打开浏览器", "别点击确认", "怎么在VSCode里安装插件", "我不打算在VSCode中安装 ms-python.python 插件",
    "我在学习创建一个Python文件", "I already installed the ms-python.python extension",
    "in VS Code uninstall ms-python.python extension", "Do not open VS Code", "Why did you open Calculator?",
    "打开 VS Code，然后帮我看看屏幕上还有什么", "打开 VS Code，然后打开计算器，然后运行",
    "打开记事本，然后取消", "打开计算器\n点击", "然后".join(["打开计算器"] * 7),
    "打开浏览器搜索", "打开微信了吗", "向上滚动零页", "打开计算器，然后",
])
def test_ambiguous_or_incomplete_speech_never_runs_a_prefix(speech: str) -> None:
    assert plan_speech(speech, in_editor=True) == []


@pytest.mark.parametrize("speech", [
    "检查一下 VS Code 的 ms-python.python 插件是否安装",
    "in VS Code check whether the ms-python.python extension is installed",
    "检查是否已安装 ms-python.python 插件",
])
def test_checking_installation_is_read_only(speech: str) -> None:
    assert plan_speech(speech, in_editor=True) == [
        Action("editor", "check_extension", {"extension_id": "ms-python.python"}),
    ]


def test_installation_requires_a_single_literal_extension_id() -> None:
    assert plan_speech("在 VS Code 里安装 Python 插件") == [
        Action("editor", "search_extension", {"query": "Python"}),
    ]
    assert plan_speech("请在 Visual Studio Code 中安装插件 dbaeumer.vscode-eslint") == [
        Action("editor", "install_extension", {"extension_id": "dbaeumer.vscode-eslint"}),
    ]
    for text in ("安装插件 a.b 或 c.d", "安装插件 bad.vsix", "安装插件 ./some.ext"):
        assert all(action.target != "install_extension" for action in plan_speech(text, in_editor=True))


@pytest.mark.parametrize("phrase", ["ms-python.python", "ms-python点python", "ms-pyThon 点 python"])
def test_installation_consent_checks_the_clause_not_a_later_filename(phrase: str) -> None:
    speech = f"打开 VS Code，然后安装插件 {phrase}，然后创建 main.py"
    assert plan_speech(speech) == [
        Action("editor", "open"),
        Action("editor", "install_extension", {"extension_id": "ms-python.python"}),
        Action("editor", "create_file", {"path": "main.py"}),
    ]
    assert actions.extension_requested(speech, "ms-python.python")
    assert not actions.extension_requested(speech, "main.py")
    assert not actions.extension_requested(speech, "ms-python.vscode-pylance")


@pytest.mark.parametrize("speech", [
    "安装 ms-python.python 或 ms-toolsai.jupyter", "查找 ms-python.python 插件", "安装 Python 插件",
    "检查 ms-python.python 是否已安装", "在浏览器搜索安装 ms-python.python", "输入“安装 ms-python.python”",
    "安装 ms-python.python --force", "不要安装 ms-python.python", "安装 ms-python点python点other",
    "在 VS Code 中安装 ms-python.python，然后做其他未说明的事",
])
def test_ambiguous_search_and_quoted_requests_cannot_confirm_an_installation(speech: str) -> None:
    assert not actions.extension_requested(speech, "ms-python.python")


@pytest.mark.parametrize("name", ["Python", "Node.js", "C++", "Rust Analyzer"])
def test_missing_publisher_can_only_search(name: str) -> None:
    assert plan_speech(f"在 VS Code 里安装 {name}") == [Action("editor", "search_extension", {"query": name})]


@pytest.mark.parametrize(("name", "extension_id"), [
    ("微软的 Python 插件", "ms-python.python"),
    ("Microsoft C++ extension", "ms-vscode.cpptools"),
    ("微软简体中文语言包", "ms-ceintl.vscode-language-pack-zh-hans"),
    ("微软官方的 Jupyter 扩展", "ms-toolsai.jupyter"),
])
def test_spoken_publisher_and_product_require_an_exact_request(name: str, extension_id: str) -> None:
    assert plan_speech("安装" + name, in_editor=True) == [
        Action("editor", "install_extension", {"extension_id": extension_id}),
    ]
    assert actions.extension_requested("打开 VS Code，然后安装 " + name, extension_id)
    assert not actions.extension_requested("不要安装" + name, extension_id)
    assert not actions.extension_requested("安装" + name + " 或 Java", extension_id)
    assert not actions.extension_requested("请确认是否安装" + name, extension_id)


@pytest.mark.parametrize(("speech", "name", "entry"), [
    ("新建一个叫星辰的网页项目", "星辰", "index.html"),
    ("用 Python 创建一个名字叫 HelloWorld 的项目", "HelloWorld", "main.py"),
    ("创建一个 Java 项目，名字叫 Demo", "Demo", "Main.java"),
    ("create a TypeScript project named Quick", "Quick", "main.ts"),
])
def test_new_project_binds_both_the_entrypoint_and_folder(speech: str, name: str, entry: str) -> None:
    project, = plan_speech(speech, in_editor=True)
    assert project.kind == "editor" and project.target == "create_project"
    assert project.params["entry"] == entry and project.params["path"] == name
    assert project.params["content"].strip() and "generate" not in project.params


def test_custom_project_requirements_still_use_the_provider() -> None:
    project, = plan_speech("创建一个网页项目，叫星辰，显示实时时钟", in_editor=True)
    assert project.target == "create_project" and project.params["path"] == "星辰"
    assert "实时时钟" in project.params["generate"] and "content" not in project.params


def test_short_project_reply_can_only_supply_a_safe_folder_name() -> None:
    question, = plan_speech("在 VS Code 新建一个 Python 项目")
    assert question.kind == "ask" and question.target == "project"
    assert actions.project_answer("就叫Garden", question.params["language"])[0].params["entry"] == "main.py"
    assert actions.project_answer("Call it Sunrise", "网页")[0].params["entry"] == "index.html"
    for reply in ["是", "叫 ../x", "叫 .vscode", "叫 demo 然后运行", "不要叫 blue", "取消", "安装插件"]:
        assert not actions.project_answer(reply, "Python")


@pytest.mark.parametrize(("phrase", "filename"), [
    ("新建一个 hello 点 p y 文件", "hello.py"),
    ("创建名叫 主页点html 的文件", "主页.html"),
    ("Create a file named Demo dot ts", "Demo.ts"),
])
def test_new_and_reopen_file_by_voice(phrase: str, filename: str) -> None:
    assert plan_speech(phrase, in_editor=True) == [Action("editor", "create_file", {"path": filename})]
    assert plan_speech("打开 " + filename.replace(".", " 点 "), in_editor=True) == [
        Action("editor", "open_file", {"path": filename}),
    ]


@pytest.mark.parametrize("phrase", [
    "创建名为 主页点vsix 的文件", "创建一个 hello 点 py 点 exe 文件", "新建 ../hello 点 py", "新建 .env 点 js",
])
def test_uncertain_voice_filename_stays_a_question(phrase: str) -> None:
    assert not any(item.target == "create_file" for item in plan_speech(phrase, in_editor=True))


@pytest.mark.parametrize("speech", [
    "打开 VS Code，然后创建 src/HelloWorld.java，然后构建，再运行",
    "Open Visual Studio Code, then create src/HelloWorld.java, then build, then run",
])
def test_file_build_and_run_are_separate_ordered_actions(speech: str) -> None:
    assert plan_speech(speech) == [
        Action("editor", "open"),
        Action("editor", "create_file", {"path": "src/HelloWorld.java"}),
        Action("editor", "command", {"name": "build"}),
        Action("editor", "command", {"name": "run"}),
    ]


@pytest.mark.parametrize(("language", "filename"), [
    ("Python", "main.py"), ("Java", "Main.java"), ("JavaScript", "main.js"),
    ("TypeScript", "main.ts"), ("C++", "main.cpp"), ("HTML", "index.html"),
])
def test_language_only_request_creates_an_empty_file(language: str, filename: str) -> None:
    assert plan_speech(f"新建一个 {language} 文件", in_editor=True) == [
        Action("editor", "create_file", {"path": filename}),
    ]


def test_generation_keeps_the_program_request_and_a_separate_run_step() -> None:
    create, run = plan_speech("用Visual Studio Code写一个Python程序，打印你好，然后运行")
    assert (create.kind, create.target, create.params["path"]) == ("editor", "create_file", "main.py")
    assert "打印你好" in create.params["generate"] and "运行" not in create.params["generate"]
    assert run == Action("editor", "command", {"name": "run"})


@pytest.mark.parametrize(("speech", "path", "detail", "limit"), [
    ("在 VS Code 用 Python 新建 greeting.py，写一个函数 greet(name) 返回 Hello 加空格和传入的人名，不需要运行",
     "greeting.py", "greet(name)", "不需要运行"),
    ("请用 VS Code 新建加法页面 index.html，用一个按钮和两个输入框计算加法，不要任何外部依赖",
     "index.html", "两个输入框", "不要任何外部依赖"),
    ("In VS Code write a Python program that adds two numbers, do not run it",
     "main.py", "two numbers", "do not run it"),
])
def test_generation_constraints_do_not_turn_into_commands(
    speech: str, path: str, detail: str, limit: str,
) -> None:
    action, = plan_speech(speech)
    assert (action.kind, action.target, action.params["path"]) == ("editor", "create_file", path)
    assert detail in action.params["generate"]
    assert limit in action.params["generate"]


@pytest.mark.parametrize("speech", [
    "不要创建 x.py", "在 VS Code 中不要创建 x.py，不需要运行", "Create x.py, do not run it, then run it",
    "不要安装 ms-python.python", "新建 x.py，不要运行，然后运行", "先运行，然后新建 x.py，不需要运行",
    "打开文件第0行", "打开 README.md 的第0行", "打开 foo.py 第1行第0列", "open foo.py at line 0",
])
def test_negated_or_invalid_instruction_rejects_the_entire_plan(speech: str) -> None:
    assert plan_speech(speech, in_editor=True) == []


@pytest.mark.parametrize(("platform", "speech", "name"), [
    ("darwin", "press command shift B", "build"), ("win32", "press ctrl shift B", "build"),
    ("darwin", "press F5", "debug"), ("win32", "press control F5", "run"),
])
def test_spoken_execution_shortcuts_also_require_editor_consent(
    monkeypatch: pytest.MonkeyPatch, platform: str, speech: str, name: str,
) -> None:
    monkeypatch.setattr(actions.editor, "sys", SimpleNamespace(platform=platform))
    assert plan_speech(speech, in_editor=True) == [Action("editor", "command", {"name": name})]
    outside, = plan_speech(speech)
    assert outside.kind == "instant"


@pytest.mark.parametrize("speech", [
    "打开终端，然后输入“example”", "在 VS Code 中打开集成终端，然后输入“example”",
    'Open Windows Terminal and type "example"', "打开终端，然后按下回车",
])
def test_terminal_and_dictation_do_not_form_a_local_command_chain(speech: str) -> None:
    assert plan_speech(speech) == []


@pytest.mark.parametrize("speech", [
    "创建 ../test.py", "创建 /tmp/test.py", "新建一个名为 demo 的文件", "创建一个叫 你好.py 的 JS 文件",
    "创建一个Python文件叫CON", "Create a Python file named private.exe", "新建一个叫 demo点exe 的 Python 文件",
])
def test_ambiguous_or_outside_path_prompts_before_creation(speech: str) -> None:
    assert plan_speech(speech, in_editor=True) == [Action("ask", "path")]


@pytest.mark.parametrize(("speech", "name"), [
    ("新建一个名为 demo 的 Python 文件", "demo.py"),
    ("创建一个叫晨曦的派森文件", "晨曦.py"),
    ("创建一个 JavaScript 文件，名字叫计分", "计分.js"),
    ("新建一个名字叫文档的 Markdown 文件", "文档.md"),
    ("Create a Python source file named Report", "Report.py"),
    ("Create a TypeScript file called Module.TS", "Module.TS"),
])
def test_spoken_name_and_explicit_type_determine_one_relative_filename(speech: str, name: str) -> None:
    assert plan_speech(speech, in_editor=True) == [Action("editor", "create_file", {"path": name})]
    assert not plan_speech(speech)


def test_typed_name_accepts_a_content_goal_but_never_derives_a_second_filename() -> None:
    phrase = "写一个名为欢迎的Python文件,打印你好"
    assert plan_speech(phrase, in_editor=True) == [Action(
        "editor", "create_file", {"path": "欢迎.py", "generate": phrase},
    )]
    assert plan_speech(phrase + "和secret.py", in_editor=True) == [Action("ask", "path")]


@pytest.mark.parametrize(("speech", "name"), [
    ("Create a file named Hello world.py", "Hello world.py"),
    ("创建一个名为 你好Test.py 的文件", "你好Test.py"),
])
def test_ambiguous_filename_never_creates_a_truncated_suffix(speech: str, name: str) -> None:
    result = plan_speech(speech, in_editor=True)
    assert result in ([], [Action("ask", "path")], [Action("editor", "create_file", {"path": name})])


def test_follow_up_retains_editor_context_and_file_case() -> None:
    assert plan_speech("打开 VSCode 的插件面板") == [Action("editor", "command", {"name": "extensions"})]
    assert plan_speech("打开 src/ReadMe.md 第12行", in_editor=True) == [
        Action("editor", "open_file", {"path": "src/ReadMe.md", "line": 12}),
    ]
    assert plan_speech("构建并运行", in_editor=True) == [
        Action("editor", "command", {"name": "build"}), Action("editor", "command", {"name": "run"}),
    ]
    assert not plan_speech("构建并运行")


@pytest.mark.parametrize(("continuation", "standalone"), [
    ("然后新建一个 Python 文件", "新建一个 Python 文件"),
    ("接下来运行当前项目", "运行当前项目"),
    ("下一步打开资源管理器", "打开资源管理器"),
    ("再打开计算器", "打开计算器"),
    ("then build and run", "build and run"),
])
def test_speech_endpoint_before_conjunction_preserves_next_request(continuation: str, standalone: str) -> None:
    expected = plan_speech(standalone, in_editor=True)
    assert expected and plan_speech(continuation, in_editor=True) == expected


def test_spoken_file_descriptor_is_not_part_of_the_filename() -> None:
    assert plan_speech("新建一个名叫hello.py的文件", in_editor=True) == [
        Action("editor", "create_file", {"path": "hello.py"}),
    ]


@pytest.mark.parametrize(("speech", "verb", "expected"), [
    ("帮我把鼠标移到坐标 260，380", "move", {"x": 130, "y": 190}),
    ("移到一百二十、两百三十", "move", {"x": 60, "y": 115}),
    ("鼠标往右移动三十个像素", "move", {"x": 115, "y": 200}),
    ("move the mouse to the center of the screen", "move", {"x": 400, "y": 225}),
    ("move the mouse left 30 pixels", "move", {"x": 85, "y": 200}),
    ("拖到（100，200）", "drag", {"x1": 100, "y1": 200, "x2": 50, "y2": 100}),
    ("drag to 240,600", "drag", {"x1": 100, "y1": 200, "x2": 120, "y2": 300}),
    ("右键点击 320,250", "click", {"x": 160, "y": 125, "button": "right", "count": 1}),
    ("double click here", "double", {"x": 100, "y": 200}),
    ("向下滚动两页", "scroll", {"x": 100, "y": 200, "dx": 0, "dy": 765}),
    ("scroll up two pages", "scroll", {"x": 100, "y": 200, "dx": 0, "dy": -765}),
])
def test_spoken_targets_map_to_the_selected_display(
    frame: Frame, speech: str, verb: str, expected: dict[str, int | str],
) -> None:
    action, = plan_speech(speech)
    command = command_for(action, frame, (-1400.0, -500.0))
    assert command and command.verb == verb and command.args == expected


def test_click_after_motion_uses_the_latest_observed_pointer(frame: Frame) -> None:
    move, click = plan_speech("把鼠标移到屏幕中央，然后点一下")
    before = command_for(move, frame, (-1400.0, -500.0))
    assert before and before.verb == "move" and before.args == {"x": 400, "y": 225}
    after = command_for(click, frame, (-800.0, -450.0))
    assert after and after.verb == "click"
    assert after.args["x"] == 400 and after.args["y"] == 225


@pytest.mark.parametrize("cursor", [None, (1.0, 1.0), (float("nan"), -400.0)])
@pytest.mark.parametrize("speech", ["点一下", "向下滚动", "拖到 200,400", "鼠标向左移动三十像素"])
def test_missing_or_off_display_origin_has_no_fallback(
    frame: Frame, cursor: tuple[float, float] | None, speech: str,
) -> None:
    action, = plan_speech(speech)
    assert command_for(action, frame, cursor) is None


@pytest.mark.parametrize("speech", ["点 1600,0", "移到 0,900", "鼠标向左移动201像素", "drag to 1600,450"])
def test_bad_destination_is_not_clamped_to_a_screen_edge(frame: Frame, speech: str) -> None:
    action, = plan_speech(speech)
    assert command_for(action, frame, (-1400.0, -500.0)) is None


def test_named_button_requires_a_resolved_control_on_this_display(frame: Frame) -> None:
    action, = plan_speech("点击保存")
    assert action == Action("control", "click", {"label": "保存"})
    cursor = (-1400.0, -500.0)
    assert command_for(action, frame, cursor) is None
    assert command_for(action, frame, cursor, control=(0.0, 0.0)) is None
    click = command_for(action, frame, cursor, control=(-1100.0, -100.0))
    assert click and click.verb == "click"
    assert click.args == {"x": 250, "y": 400, "button": "left", "count": 1}


@pytest.mark.parametrize("speech", ["打开浏览器搜索 Click", "打开浏览器搜索 type", "打开 Move", "打开 VSCode"])
def test_app_names_or_search_terms_cannot_become_pointer_verbs(frame: Frame, speech: str) -> None:
    action, = plan_speech(speech)
    assert action.kind in {"open", "browser", "editor"}
    assert command_for(action, frame, (-1400.0, -500.0)) is None


@pytest.mark.parametrize("speech", [
    "点击第一个搜索结果", "再打开第一个", "然后再打开第 2 个", "点开第一条", "打开书签里的第三个",
    "打开浏览器搜索结果中的第一条", "搜索结果里的第一条", "点击首条", "open the first result", "click on result #2",
    "在打开文本编辑",
])
def test_relative_page_positions_do_not_become_native_controls_apps_or_searches(speech: str) -> None:
    assert not plan_speech(speech)


def test_only_an_affirmative_turn_prefix_is_consumed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(actions, "sys", SimpleNamespace(platform="darwin"))
    assert plan_speech("然后，再打开文本编辑") == [Action("open", "TextEdit")]
    assert plan_speech("输入“然后，再打开第一个”")[0].params["intent"].text == "然后，再打开第一个"
    assert not plan_speech("然后不要再打开文本编辑")
    monkeypatch.setattr(actions, "sys", SimpleNamespace(platform="win32"))
    assert plan_speech("再打开文本编辑") == [Action("open", "Notepad")]


@pytest.mark.parametrize(("speech", "command"), [
    ("把命令面板调出来", "palette"),
    ("给当前文件格式化一下", "format"),
    ("跳到定义的位置", "definition"),
    ("搜索整个项目", "search"),
    ("把当前工程编译一下", "build"),
    ("然后把当前项目跑起来", "run"),
])
def test_editor_object_first_commands_are_still_editor_actions(speech: str, command: str) -> None:
    assert plan_speech(speech, in_editor=True) == [Action("editor", "command", {"name": command})]


@pytest.mark.parametrize("text", [
    "不要将当前工程编译一下", "怎么把当前项目跑起来", "打开运行面板然后别执行",
    "用 Python 在 VS Code 新建一个项目，叫星辰，然后不要构建", "把这行代码注释掉",
    "打开最近的文档", "打开 WPS 表格", "打开 WPS 文字",
])
def test_ambiguous_office_targets_and_noncommands_do_not_launch_or_execute(text: str) -> None:
    assert plan_speech(text, in_editor=True) == []


def test_editor_uses_explicit_language_before_named_ide_and_preserves_project_scope() -> None:
    project, = plan_speech("帮我用 Python 在 VS Code 新建一个项目，叫星辰，做一个命令行计数器")
    assert project.kind == "editor" and project.target == "create_project"
    assert project.params["path"] == "星辰"
    assert project.params["entry"] == "main.py"
    assert "命令行计数器" in project.params["generate"]
    assert plan_speech("用 Python 在 VS Code 创建一个 Java 项目，叫星辰") == [Action("ask", "project")]
    assert plan_speech("用 Python 在 VS Code 创建一个项目，叫星辰，再构建并运行")[-2:] == [
        Action("editor", "command", {"name": "build"}), Action("editor", "command", {"name": "run"}),
    ]


def test_spoken_extension_presence_checks_can_only_request_inventory() -> None:
    expected = Action("editor", "check_extension", {"extension_id": "ms-python.python"})
    assert plan_speech("帮我检查一下微软的 Python 插件装好了没有", in_editor=True) == [expected]
    assert plan_speech("在 VS Code 里检查微软的 Python 扩展装没装") == [expected]
    assert plan_speech("检查一下 Python 插件装好了没有", in_editor=True) == []
