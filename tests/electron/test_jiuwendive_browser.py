# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Browser voice planning and mocked native ownership checks. Never send desktop input."""

from __future__ import annotations

import sys
from pathlib import PureWindowsPath
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from jiuwenswarm.channels.desktop.electron import jiuwendive_browser as browser
from jiuwenswarm.channels.desktop.electron.jiuwendive_browser import BrowserAction, plan_browser, shortcut_for


@pytest.mark.parametrize("phrase", [
    "打开浏览", "帮我打开浏览", "打开浏览器吧", "请帮我打开一下浏览", "打开一个浏览器",
    "打开默认浏览", "再打开浏览", "唤起系统浏览器", "启动浏览器。",
])
def test_standalone_browser_launch_is_never_a_search_title(phrase: str) -> None:
    for active in (False, True):
        assert plan_browser(phrase, active) == BrowserAction("open", "default")
    assert browser.result_request(phrase) is None


@pytest.mark.parametrize("phrase", [
    "浏览", "浏览器", "点浏览", "别打开浏览", "输入打开浏览", "搜索打开浏览", "打开浏览历史",
    "我说的是打开浏览", "打开浏览器了吗", "点击浏览按钮", "打开浏览，提交", "请打开浏览器再支付",
    "打开浏览器搜索结果中的第一条", "打开浏览器\n运行", "打开浏览\n器", "打开浏览器设置",
])
def test_browser_short_name_does_not_consume_literals_or_extended_requests(phrase: str) -> None:
    for active in (False, True):
        action = plan_browser(phrase, active)
        assert not action or action.op != "open"


@pytest.mark.parametrize("request_text, expected", [
    ("请帮我打开谷歌浏览器。", "Google Chrome"), ("启动Safari浏览器", "Safari"),
    ("Open Microsoft Edge", "Microsoft Edge"), ("切到火狐", "Firefox"),
    ("使用Chrome打开浏览器", None), ("打开默认浏览器", "default"), ("launch my default browser", "default"),
    ("打开系统默认的浏览器", "default"), ("切换到 Chrome Canary", "Google Chrome Canary"),
    ("open chromium", "Chromium"), ("启动 Vivaldi", "Vivaldi"), ("打开GoogleChrome", "Google Chrome"),
    ("open Edge Dev", "Microsoft Edge Dev"), ("open chrome.desktop", None),
    ("打开 Firefox 安装器", None), ("在Safari", None),
])
def test_browser_launch(request_text: str, expected: str | None) -> None:
    assert plan_browser(request_text) == (BrowserAction("open", expected) if expected else None)


@pytest.mark.parametrize("request_text, name, url, new_tab", [
    ("用 Safari 打开 https://Example.org/docs/A?q=Upper&lang=zh#Part",
     "Safari", "https://Example.org/docs/A?q=Upper&lang=zh#Part", True),
    ("请用火狐浏览器访问 www.example.org", "Firefox", "https://www.example.org", True),
    ("打开 Edge，然后打开 GitHub", "Microsoft Edge", "https://github.com", True),
    ("在 Google Chrome 的新标签页打开百度", "Google Chrome", "https://www.baidu.com", True),
    ("用Chrome在当前标签页打开知乎", "Google Chrome", "https://www.zhihu.com", False),
    ("visit https://example.org/a%20b in firefox", "Firefox", "https://example.org/a%20b", True),
    ("use Chrome to open Example.com in this tab", "Google Chrome", "https://Example.com", False),
    ("在浏览器里打开「例子.中国/首页」", "default", "https://例子.中国/首页", True),
    ("打开网址 https://127.0.0.1:8443/A", "default", "https://127.0.0.1:8443/A", True),
    ("在 Edge 打开 http://[::1]:8000/index", "Microsoft Edge", "http://[::1]:8000/index", True),
    ("在新标签页打开 https://example.com", "default", "https://example.com", True),
    ("https://example.org/one+two", "default", "https://example.org/one+two", True),
    ("用Chromium打开 b站", "Chromium", "https://www.bilibili.com", True),
    ("open example.net", "default", "https://example.net", True),
])
def test_literal_navigation(request_text: str, name: str, url: str, new_tab: bool) -> None:
    assert plan_browser(request_text) == BrowserAction("navigate", name, url, new_tab)


@pytest.mark.parametrize("request_text, active, expected", [
    ("用Chrome搜索天气", False, BrowserAction("search", "Google Chrome", "天气", True)),
    ("打开浏览器，然后搜索上海天气", False, BrowserAction("search", "default", "上海天气", True)),
    ("搜索 Python asyncio", True, BrowserAction("search", "", "Python asyncio", True)),
    ("Search for “Unity UI” in Firefox", False, BrowserAction("search", "Firefox", "Unity UI", True)),
    ("Open Chrome and search for cheap flights", False, BrowserAction("search", "Google Chrome", "cheap flights", True)),
    ("在当前标签页搜索 OpenJiuwen", True, BrowserAction("search", "", "OpenJiuwen", False)),
    ("在当前网页查找“测试”", False, BrowserAction("find", "", "测试")),
    ("在火狐里查找文档", False, BrowserAction("find", "Firefox", "文档")),
    ("在本页查找", False, BrowserAction("find")),
    ("find XCase on this page", True, BrowserAction("find", "", "XCase")),
    ("find in page", True, BrowserAction("find")),
    ("在 Chrome 中页内搜索 'New York'", False, BrowserAction("find", "Google Chrome", "New York")),
    ("访问 example.com", True, BrowserAction("navigate", "", "https://example.com", True)),
    ("搜索上海天气", False, None), ("查找项目", False, None), ("打开本地文件", False, None),
])
def test_scope_and_text_are_preserved(request_text: str, active: bool, expected: BrowserAction | None) -> None:
    assert plan_browser(request_text, active) == expected


@pytest.mark.parametrize("request_text", [
    "不要打开浏览器", "请别打开 Chrome", "don't open a new tab", "不要收藏此页", "在火狐不要搜索今天",
    "关闭标签页再打开下载列表", "前进并刷新", "收藏当前页然后点允许", "open Chrome and search for a then click yes",
    "在 Safari 打开 https://example.org/ 然后登录", "搜索密码", "在浏览器中搜索选中的内容",
    "搜索我的剪贴板", "search for current project", "在Chrome搜索用户的密钥", "在浏览器搜索文件夹内容",
    "清除浏览历史记录", "删除所有书签", "清空历史记录", "clear browsing data", "remember my password",
    "保存登录密码", "自动确认弹窗", "始终允许", "close all tabs", "关闭其他标签页",
    "用浏览器打开javascript:alert(1)", "Chrome 打开 JAVASCRIPT：alert(1)", "打开 file:///Users/Documents/file",
    "打开 shell:AppsFolder", "浏览器访问 data:text/html,test", "use Firefox to open about:config",
    "用Edge访问 edge://settings", "open chrome://extensions", "打开 vscode://file/a", "visit ftp://example.org",
    "打开 https://user:secret@example.net", "打开 https://user%40example.org@another.example.com",
    "用 Safari 打开 https://example.org/?password=s", "用Edge打开 https://example.org/#access_token=xxx",
    "https://example.org/?%70assword=secret", "open https://user@example.net", "打开 https://example.org:65536/",
    "打开 https://example.org:0", "打开 https://[broken", "打开 https://localhost:bad", "打开 https:bad",
    "打开 https://evil.example\\@example.org", "打开 https://foo..com", "打开 https://-bad.example.org/",
    "open https://example.com/%0a", "用Chrome打开 \\\\server\\share\\file", "在 Edge 打开 C:\\Users\\file.txt",
    "浏览器访问 https://example.org/\u202eabc", "打开浏览器搜索 Foo\nNews", "搜索 javascript:alert(1)",
    "打开javascript:\talert(1)", "打开 https://a.example.org https://b.example.org",
])
def test_unsafe_requests_are_terminal_and_never_carry_payloads(request_text: str) -> None:
    assert plan_browser(request_text, True) == BrowserAction("blocked")


@pytest.mark.parametrize("request_text", [
    "请点击网页右上角的按钮", "打开收藏夹里的工作网址", "在Chrome中选择那个链接", "打开上次浏览的网站",
    "用 Safari 看看页面有什么", "点击这个网站的收藏按钮", "打开自定义网页", "回到我之前收藏的链接",
    "选中网页标题", "点击同意", "第九个标签页", "第0个标签页", "switch to tab 11",
    "收藏这篇文章到工作文件夹", "收藏这个网页吗", "open the second result",
])
def test_unknown_website_actions_pass_to_visual_planner(request_text: str) -> None:
    assert plan_browser(request_text, True) is None


@pytest.mark.parametrize("request_text, op", [
    ("新建一个标签页", "new_tab"), ("下一个标签页", "next_tab"), ("切换到上一个标签页", "previous_tab"),
    ("关掉当前标签", "close_tab"), ("重新打开刚关闭的标签页", "reopen_tab"), ("复制当前标签页", "duplicate_tab"),
    ("新建窗口", "new_window"), ("打开无痕窗口", "private_window"), ("focus address bar", "address_bar"),
    ("返回上一页", "back"), ("go forward", "forward"), ("刷新当前网页", "refresh"), ("强制刷新", "hard_refresh"),
    ("回到主页", "home"), ("放大页面", "zoom_in"), ("缩小", "zoom_out"), ("重置缩放", "zoom_reset"),
    ("收藏此页", "bookmark"), ("把当前网页加入收藏夹", "bookmark"), ("添加书签", "bookmark"),
    ("bookmark this page", "bookmark"), ("收藏所有标签页", "bookmark_all"),
    ("打开我的收藏夹", "bookmarks"), ("管理书签", "bookmarks"), ("我的收藏", "bookmarks"),
    ("书签", "bookmarks"), ("toggle bookmarks bar", "bookmark_bar"), ("查看历史记录", "history"),
    ("打开下载列表", "downloads"), ("查找下一个", "find_next"), ("find previous match", "find_previous"),
    ("打开开发者工具", "devtools"), ("查看网页源代码", "view_source"), ("切换全屏", "fullscreen"),
    ("打印此页", "print"), ("save current page", "save_page"), ("打开浏览器设置", "settings"),
    ("打开阅读模式", "reader"), ("显示阅读列表", "reading_list"), ("添加到阅读列表", "add_reading_list"),
])
def test_commands_are_single_operations(request_text: str, op: str) -> None:
    assert plan_browser(request_text, True) == BrowserAction(op)


@pytest.mark.parametrize("request_text, target", [
    ("切换到第一个标签页", "1"), ("跳到第3个标签页", "3"), ("最后一个标签页", "last"),
    ("switch to the 2nd tab", "2"), ("go to tab 8", "8"), ("select the last tab", "last"),
])
def test_numbered_tab_shortcuts_never_conflate_nine_and_last(request_text: str, target: str) -> None:
    assert plan_browser(request_text, True) == BrowserAction("tab", "", target)


@pytest.mark.parametrize("platform, name, op, text, expected", [
    ("darwin", "Google Chrome", "bookmark", "", ("cmd", "d")),
    ("darwin", "Google Chrome", "bookmark_all", "", ("cmd", "shift", "d")),
    ("darwin", "Google Chrome", "bookmarks", "", ("cmd", "option", "b")),
    ("darwin", "Brave Browser", "downloads", "", ("cmd", "shift", "j")),
    ("darwin", "Safari", "bookmarks", "", ("control", "cmd", "1")),
    ("darwin", "Safari", "reading_list", "", ("control", "cmd", "2")),
    ("darwin", "Safari", "add_reading_list", "", ("cmd", "shift", "d")),
    ("darwin", "Safari", "bookmark_all", "", ()),
    ("darwin", "Safari", "hard_refresh", "", ("cmd", "option", "r")),
    ("darwin", "Safari", "reader", "", ("cmd", "shift", "r")),
    ("darwin", "Safari", "downloads", "", ("cmd", "option", "l")),
    ("darwin", "Microsoft Edge", "back", "", ("cmd", "[")),
    ("darwin", "Microsoft Edge", "forward", "", ("cmd", "]")),
    ("darwin", "Microsoft Edge", "devtools", "", ("f12",)),
    ("darwin", "Firefox", "bookmarks", "", ("cmd", "shift", "o")),
    ("darwin", "Firefox", "previous_tab", "", ("cmd", "option", "left")),
    ("darwin", "Firefox", "downloads", "", ("cmd", "j")),
    ("darwin", "Firefox", "tab", "last", ("cmd", "9")),
    ("win32", "Google Chrome", "new_window", "", ("control", "n")),
    ("win32", "Google Chrome", "next_tab", "", ("control", "tab")),
    ("win32", "Google Chrome", "zoom_in", "", ("control", "=")),
    ("win32", "Google Chrome", "bookmark", "", ("control", "d")),
    ("win32", "Microsoft Edge", "bookmarks", "", ("control", "shift", "o")),
    ("win32", "Microsoft Edge", "duplicate_tab", "", ("control", "shift", "k")),
    ("win32", "Microsoft Edge", "view_source", "", ("control", "u")),
    ("win32", "Firefox", "private_window", "", ("control", "shift", "p")),
    ("win32", "Firefox", "history", "", ("control", "h")),
    ("win32", "Brave", "address_bar", "", ("control", "l")),
    ("win32", "Brave", "tab", "4", ("control", "4")),
    ("win32", "Vivaldi", "tab", "9", ()),
    ("win32", "Vivaldi", "tab", "w", ()),
    ("win32", "Vivaldi", "tab", "", ()),
    ("win32", "Safari", "bookmark", "", ()),
    ("win32", "Fake Chrome", "bookmark", "", ()),
    ("darwin", "Firefox", "arbitrary", "cmd+q", ()),
    ("linux", "Chromium", "new_tab", "", ()),
])
def test_native_shortcuts(
    monkeypatch: pytest.MonkeyPatch, platform: str, name: str, op: str, text: str, expected: tuple[str, ...],
) -> None:
    monkeypatch.setattr(browser, "sys", SimpleNamespace(platform=platform))
    assert shortcut_for(BrowserAction(op, "", text), name) == expected
    assert not shortcut_for(BrowserAction(op, "Unrelated", text), name)


@pytest.mark.parametrize("platform", ["darwin", "win32"])
def test_every_native_shortcut_is_parseable_without_confirming_or_launching(
    monkeypatch: pytest.MonkeyPatch, platform: str,
) -> None:
    commands = pytest.importorskip("openskydive.commands")
    monkeypatch.setattr(browser, "sys", SimpleNamespace(platform=platform))
    for item in browser._BROWSERS:
        for op in browser._OPERATIONS:
            keys = shortcut_for(BrowserAction(op), item.label)
            if not keys:
                continue
            assert not {"enter", "return", "space", "delete", "q", "escape"}.intersection(keys)
            assert "cmd" not in keys or platform == "darwin"
            command = commands.parse_line("press " + "+".join(keys))
            assert isinstance(command, commands.Command), (item.name, op, keys)
            assert tuple(command.args["keys"]) == tuple("," if key == "comma" else key for key in keys)


@pytest.fixture
def focus(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """Never query the host's actual application registrations."""
    monkeypatch.setattr(browser.controls, "default_browser", lambda: "")
    monkeypatch.setattr(browser.controls, "browser_focused", lambda focus, name: False)
    return SimpleNamespace(secure=False, pid=81, window=123, editable=False)


@pytest.mark.parametrize("name, bundle", [
    ("Safari", "com.apple.Safari"), ("Google Chrome", "com.google.Chrome"),
    ("Firefox", "org.mozilla.firefox"), ("Microsoft Edge", "com.microsoft.edgemac"),
    ("Brave Browser", "com.brave.Browser"), ("Chromium", "org.chromium.Chromium"),
])
def test_macos_requires_registered_path_and_bundle(
    monkeypatch: pytest.MonkeyPatch, focus: SimpleNamespace, name: str, bundle: str,
) -> None:
    monkeypatch.setattr(browser, "sys", SimpleNamespace(platform="darwin"))
    installed = SimpleNamespace(path=lambda: f"/Applications/{name}.app")
    app = SimpleNamespace(bundleURL=lambda: installed, bundleIdentifier=lambda: bundle)
    workspace = SimpleNamespace(URLForApplicationWithBundleIdentifier_=lambda value: installed if value == bundle else None)
    appkit = SimpleNamespace(
        NSRunningApplication=SimpleNamespace(runningApplicationWithProcessIdentifier_=lambda pid: app if pid == 81 else None),
        NSWorkspace=SimpleNamespace(sharedWorkspace=lambda: workspace),
    )
    monkeypatch.setitem(sys.modules, "AppKit", appkit)
    assert browser.foreground_browser(focus) == name
    assert browser.browser_focused(focus, name)
    assert not browser.browser_focused(focus, "Editor")
    focus.pid = 99
    assert not browser.foreground_browser(focus)
    focus.pid = 81
    app.bundleURL = lambda: SimpleNamespace(path=lambda: f"/tmp/{name}.app")
    assert not browser.browser_focused(focus, name)
    app.bundleURL = lambda: installed
    app.bundleIdentifier = lambda: "com.unrelated.browser"
    assert not browser.browser_focused(focus, name)


@pytest.mark.parametrize("name, suffix", [
    ("Google Chrome", r"Google\Chrome\Application\chrome.exe"),
    ("Microsoft Edge", r"Microsoft\Edge\Application\msedge.exe"),
    ("Firefox", r"Mozilla Firefox\firefox.exe"),
    ("Brave", r"BraveSoftware\Brave-Browser\Application\brave.exe"),
    ("Chromium", r"Chromium\Application\chrome.exe"),
    ("Vivaldi", r"Vivaldi\Application\vivaldi.exe"),
])
def test_windows_identity_never_relies_on_filename_or_window_caption(
    monkeypatch: pytest.MonkeyPatch, focus: SimpleNamespace, name: str, suffix: str,
) -> None:
    monkeypatch.setattr(browser, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(browser, "os", SimpleNamespace(environ={"ProgramFiles": r"C:\Program Files"}))
    path = PureWindowsPath("c:/PROGRAM FILES") / suffix
    monkeypatch.setattr(browser.controls, "_process_image", lambda pid: path if pid == 81 else None)
    assert browser.foreground_browser(focus) == name
    assert browser.browser_focused(focus, name)
    assert not browser.browser_focused(focus, "Unrelated")
    focus.secure = True
    assert not browser.foreground_browser(focus)
    assert not browser.browser_focused(focus, name)
    focus.secure = False
    focus.window = 0
    assert not browser.foreground_browser(focus)
    assert not browser.browser_focused(focus, name)
    focus.window = 123
    focus.title = name
    path = PureWindowsPath("C:/Downloads") / suffix
    assert not browser.foreground_browser(focus)
    assert not browser.browser_focused(focus, name)


def test_unknown_default_app_needs_verified_https_handler_and_no_assumed_shortcuts(
    monkeypatch: pytest.MonkeyPatch, focus: SimpleNamespace,
) -> None:
    monkeypatch.setattr(browser, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(browser.controls, "_process_image", lambda pid: None)
    monkeypatch.setattr(browser.controls, "default_browser", lambda: "Custom Browser")
    monkeypatch.setattr(browser.controls, "browser_focused", lambda current, name: current.pid == 81 and name == "Custom Browser")
    assert browser.foreground_browser(focus) == "Custom Browser"
    assert browser.browser_focused(focus, "default")
    assert not shortcut_for(BrowserAction("bookmark"), "Custom Browser")
    focus.pid = 99
    assert not browser.foreground_browser(focus)
    assert not browser.browser_focused(focus, "default")


@pytest.mark.parametrize("label, identifier, kind", [
    ("智能搜索", "", "address"), ("", "urlbar-input", "address"), ("Address and search bar", "", "address"),
    ("Search or enter website name", "", "address"), ("", "findbar-textbox", "find"),
    ("", "FindBannerSearchField", "find"), ("", "FindBannerSearchFieldCopy", "unknown"),
    ("Find in This Page", "", "find"), ("在网页中查找", "", "find"), ("查找…", "", "find"),
    ("Search", "", "unknown"), ("password", "", "unknown"), ("Shipping Address", "", "unknown"),
])
def test_ax_address_and_find_are_distinct_and_never_read_page_elements(
    monkeypatch: pytest.MonkeyPatch, label: str, identifier: str, kind: str,
) -> None:
    monkeypatch.setattr(browser.controls, "sys", SimpleNamespace(platform="darwin"))
    window = SimpleNamespace(AXRole="AXWindow")
    field = SimpleNamespace(
        AXDescription=label, AXIdentifier=identifier, AXParent=window, AXRole="AXTextField",
        AXFocused=True, AXEnabled=True, AXValue="Query",
    )
    current = SimpleNamespace(window=window, pid=81, secure=False, editable=True, element=field)
    read = Mock(side_effect=lambda node, key: getattr(node, key, None))
    monkeypatch.setattr(browser.controls, "_ax", read)
    assert browser.address_field(current, Mock()) is (kind == "address")
    assert browser.find_field(current, Mock()) is (kind == "find")
    assert all(call.args[1] != "AXValue" for call in read.call_args_list)
    assert browser.address_matches(current, Mock(), "Query") is (kind == "address")
    assert browser.find_matches(current, Mock(), "Query") is (kind == "find")
    assert not browser.find_matches(current, Mock(), "query")
    read.reset_mock()
    field.AXParent = SimpleNamespace(AXRole="AXWebArea", AXParent=window)
    assert not browser.address_matches(current, Mock(), "Query")
    assert not browser.find_matches(current, Mock(), "Query")
    assert all(call.args[1] != "AXValue" for call in read.call_args_list)


def test_uia_find_box_revalidates_runtime_id_before_read(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(browser.controls, "sys", SimpleNamespace(platform="win32"))
    current = SimpleNamespace(pid=81, window=123, element=(1, 9), editable=True, secure=False)
    field = SimpleNamespace(
        CurrentProcessId=81, CurrentName="Find on page", CurrentHelpText="", CurrentAutomationId="",
        CurrentIsPassword=False, CurrentIsEnabled=True, CurrentIsOffscreen=False, CurrentHasKeyboardFocus=True,
        CurrentControlType=50004, GetRuntimeId=Mock(return_value=(1, 9)), GetCurrentPropertyValue=Mock(return_value="Test"),
    )
    window = SimpleNamespace(CurrentProcessId=81, CurrentControlType=50032)
    automation = SimpleNamespace(
        ElementFromHandle=lambda hwnd: window, GetFocusedElement=lambda: field,
        ControlViewWalker=SimpleNamespace(GetParentElement=lambda node: window),
        CompareElements=lambda a, b: a is b,
    )
    windows = Mock(return_value=automation)
    assert browser.find_field(current, windows)
    assert not browser.address_field(current, windows)
    field.GetCurrentPropertyValue.assert_not_called()
    assert browser.find_matches(current, windows, "Test")
    field.GetRuntimeId.side_effect = [(1, 9), (1, 10)]
    assert not browser.find_matches(current, windows, "Test")
    field.GetCurrentPropertyValue.assert_called_once_with(30045)


@pytest.mark.parametrize("text", [
    "打开 README.md", "打开 test.txt", "打开 Code.exe", "打开 foo.py", "打开 Safari 搜索框", "Chrome 搜索栏",
    "用浏览器打开 README.md", "open search history in Firefox",
])
def test_browser_context_does_not_turn_files_or_controls_into_searches(text: str) -> None:
    assert plan_browser(text, True) is None


@pytest.mark.parametrize("text", [
    "打开 %6Aavascript:alert(1)", "打开 https://[::1]evil.com", "切换到 Chrome 然后搜索天气再帮我打开结果",
])
def test_encoded_protocol_and_compound_navigation_stay_blocked(text: str) -> None:
    assert plan_browser(text, True) == BrowserAction("blocked")


def test_default_and_current_browser_are_distinct() -> None:
    assert plan_browser("打开系统浏览器", True) == BrowserAction("open", "default")
    assert plan_browser("在浏览器中搜索天气", True) == BrowserAction("search", "", "天气", True)
    assert plan_browser("在默认浏览器中搜索天气", True) == BrowserAction("search", "default", "天气", True)
    assert plan_browser("打开百度官网", True) == BrowserAction("navigate", "", "https://www.baidu.com", True)
    assert plan_browser("把这个页面收藏起来", True) == BrowserAction("bookmark")


@pytest.mark.parametrize("speech", [
    "然后再打开第一个", "接下来，再打开第 2 条搜索结果", "然后点击首条", "然后再打开书签中的第三项",
    "打开浏览器搜索结果的第一条", "在 Safari 里面打开第二个", "then open the first search result",
    "then click result #2", "open the last bookmark", "打开第一个.com",
])
def test_relative_targets_require_a_visual_observation(speech: str) -> None:
    assert plan_browser(speech, True) is None


@pytest.mark.parametrize("speech", [
    "然后再收藏当前网页", "然后再把它加入我的收藏夹", "请再把它收藏起来", "收藏一下这个网页",
    "把当前页面收藏一下", "收藏它", "then bookmark it",
])
def test_bookmark_continuations_only_send_the_browser_shortcut(speech: str) -> None:
    assert plan_browser(speech, True) == BrowserAction("bookmark")


def test_continuations_do_not_steal_payloads_tab_positions_or_prohibited_operations() -> None:
    assert plan_browser("然后再打开第二个标签页", True) == BrowserAction("tab", "", "2")
    assert plan_browser("搜索“第一条搜索结果”", True) == BrowserAction("search", "", "第一条搜索结果", True)
    assert plan_browser("打开 https://example.org/first", True) == BrowserAction(
        "navigate", "", "https://example.org/first", True,
    )
    assert plan_browser("然后再收藏当前网页，然后自动确认", True) == BrowserAction("blocked")
    assert plan_browser("然后不要打开第一个", True) == BrowserAction("blocked")
    assert plan_browser("然后再打开第一个再点击允许", True) == BrowserAction("blocked")
    assert plan_browser("把它收藏起来", False) is None
    assert plan_browser("在打开文本编辑", True) is None


@pytest.mark.parametrize(("text", "operation"), [
    ("把这个网站加到我的收藏夹里", "bookmark"),
    ("再帮我打开一下收藏夹", "bookmarks"),
    ("切到右边那个标签页", "next_tab"),
    ("切回上一个标签页", "previous_tab"),
    ("切换到左侧的标签页", "previous_tab"),
    ("回到上一个网页", "back"),
    ("浏览器返回上页", "back"),
    ("前进一页", "forward"),
    ("刷新一下当前页面", "refresh"),
    ("再开一个新的标签页", "new_tab"),
    ("把刚才关掉的标签页恢复一下", "reopen_tab"),
    ("看一下浏览历史", "history"),
    ("打开浏览记录", "history"),
    ("查看浏览记录", "history"),
    ("把网页放大一点", "zoom_in"),
    ("将当前页面缩小一点", "zoom_out"),
])
def test_spoken_browser_continuations_require_complete_commands(text: str, operation: str) -> None:
    assert plan_browser(text, in_browser=True) == BrowserAction(operation)


@pytest.mark.parametrize(("text", "expected"), [
    ("把浏览器切换到第 ３ 个标签", BrowserAction("tab", "", "3")),
    ("将 Chrome 切换到第四个标签页", BrowserAction("tab", "Google Chrome", "4")),
    ("在当前页面里查找“报名 时间”", BrowserAction("find", "", "报名 时间")),
    ("在本页里面搜索一下「第 2 条」", BrowserAction("find", "", "第 2 条")),
    ("搜索“第 3 个标签页”", BrowserAction("search", "", "第 3 个标签页", True)),
])
def test_spoken_tab_numbers_keep_literal_queries_intact(text: str, expected: BrowserAction) -> None:
    assert plan_browser(text, in_browser=True) == expected


@pytest.mark.parametrize("text", [
    "然后再打开第二个搜索结果", "打开收藏夹里的第三个网页", "把浏览器切换到第三个链接", "打开第 9 个标签页",
    "不要把当前网页添加到我的收藏夹里", "将这个网站加入收藏夹里的第二个文件夹", "把浏览器搜索我的资料",
    "把 Chrome 打开 https://example.org", "搜索整个工程", "关闭当前网页", "回到上一个网页然后运行程序",
])
def test_browser_continuations_do_not_guess_locations_or_submit_mixed_text(text: str) -> None:
    action = plan_browser(text, in_browser=True)
    assert action is None or action.op == "blocked"



@pytest.mark.parametrize(("text", "action"), [
    ("在这个浏览器里打开 GitHub", BrowserAction("navigate", "", "https://github.com", True)),
    ("在里面搜一下技术新闻", BrowserAction("search", "", "技术新闻", True)),
    ("在这里帮我打开 https://example.org/A?q=B", BrowserAction("navigate", "", "https://example.org/A?q=B", True)),
    ("在里面恢复刚关闭的那个标签页", BrowserAction("reopen_tab")),
    ("在里面把这个页面加进收藏夹", BrowserAction("bookmark")),
])
def test_relative_browser_commands_use_only_the_live_authenticated_context(text: str, action: BrowserAction) -> None:
    assert plan_browser(text, in_browser=True) == action
    assert plan_browser(text) is None


@pytest.mark.parametrize("text", [
    "在里面搜索上面的内容", "在里面搜索刚才的文件", "在里面不要打开百度", "在这个浏览器里打开第一个",
    "在里面打开收藏夹里第二项", "在这里访问 file:///tmp/data", "请在这里打开百度然后确认登录",
    "打开我刚收藏的网页", "切换到刚才那个标签页", "打开上次访问的页面", "在当前浏览器里查看我的密码",
])
def test_current_browser_references_do_not_convert_private_or_relative_content_to_a_public_query(text: str) -> None:
    result = plan_browser(text, in_browser=True)
    assert result is None or result.op == "blocked"
