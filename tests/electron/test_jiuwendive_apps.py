# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Local inventory fixtures and speech plans, with no live application or UI access."""

from __future__ import annotations

import os
import plistlib
import sys
from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path, PureWindowsPath
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from jiuwenswarm.channels.desktop.electron import jiuwendive_apps as apps

pytestmark = pytest.mark.unit


def _mac(name: str, bundle: str) -> apps.InstalledApp:
    return apps.InstalledApp(name, f"/Applications/{name}.app", bundle)


DEVECO = _mac("DevEco-Studio", "com.huawei.devecostudio.ds")
ANDROID = _mac("Android Studio", "com.google.android.studio")
IDEA = _mac("IntelliJ IDEA", "com.jetbrains.intellij")
CURSOR = _mac("Cursor", "com.todesktop.230313mzl4w4u92")
FINDER = _mac("Finder", "com.apple.finder")
TERMINAL = _mac("Terminal", "com.apple.Terminal")
GENERIC = _mac("Example App", "org.example.local")
MAC = (
    DEVECO, ANDROID, IDEA, CURSOR, FINDER, TERMINAL, GENERIC, _mac("Xcode", "com.apple.dt.Xcode"),
    _mac("PyCharm", "com.jetbrains.pycharm"), _mac("微信", "com.tencent.xinWeChat"),
    _mac("wechatwebdevtools", "com.tencent.webplusdevtools"), _mac("wpsoffice", "com.kingsoft.wpsoffice.mac"),
    _mac("Notes", "com.apple.Notes"), _mac("TextEdit", "com.apple.TextEdit"), _mac("Preview", "com.apple.Preview"),
    _mac("Safari", "com.apple.Safari"), _mac("Visual Studio Code", "com.microsoft.VSCode"),
    _mac("System Settings", "com.apple.systempreferences"), _mac("Calculator", "com.apple.calculator"),
)
WINDOWS = (
    apps.InstalledApp("IntelliJ IDEA", r"C:\Program Files\JetBrains\IDEA\bin\idea64.exe"),
    apps.InstalledApp("Android Studio", r"C:\Program Files\Android\Android Studio\bin\studio64.exe"),
    apps.InstalledApp("DevEco Studio", r"C:\Program Files\Huawei\DevEco Studio\bin\devecostudio64.exe"),
    apps.InstalledApp("File Explorer", r"C:\Windows\explorer.exe"),
    apps.InstalledApp("Notepad", r"C:\Windows\System32\notepad.exe"),
    apps.InstalledApp("Cursor", r"C:\Program Files\cursor\Cursor.exe"),
    apps.InstalledApp("Visual Studio", r"C:\Program Files\Visual Studio\devenv.exe"),
    apps.InstalledApp("Terminal", r"C:\Program Files\WindowsApps\Terminal\WindowsTerminal.exe"),
    apps.InstalledApp("Word", r"C:\Program Files\Office\WINWORD.EXE"),
    apps.InstalledApp("Chrome", r"C:\Program Files\Chrome\chrome.exe"),
)


@pytest.fixture(autouse=True)
def isolated(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(apps, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(apps, "_mac_roots", lambda: (tmp_path,))
    monkeypatch.setattr(apps, "_FINDER", tmp_path / "Finder.app")
    monkeypatch.setitem(sys.modules, "AppKit", SimpleNamespace())
    monkeypatch.setattr(apps.controls, "_process_image", Mock(return_value=None))


def _bundle(root: Path, name: str, data: dict[str, object]) -> Path:
    package = root / (name + ".app")
    executable = package / "Contents" / "MacOS" / name
    executable.parent.mkdir(parents=True)
    executable.touch()
    metadata = {"CFBundleIdentifier": "org.example.test", "CFBundleExecutable": name, **data}
    (package / "Contents" / "Info.plist").write_bytes(plistlib.dumps(metadata))
    return package


def test_read_only_inventory_of_direct_application_bundles(tmp_path: Path) -> None:
    _bundle(tmp_path, "DevEco-Studio", {
        "CFBundleIdentifier": DEVECO.bundle_id, "CFBundleName": "DevEco Studio", "CFBundleDisplayName": "开发环境甲",
    })
    _bundle(tmp_path, "Finder", {"CFBundlePackageType": "FNDR", "CFBundleIdentifier": FINDER.bundle_id})
    _bundle(tmp_path, "Private browser", {"CFBundleURLTypes": [{"CFBundleURLSchemes": ["https"]}]})
    _bundle(tmp_path, "Helper", {"LSUIElement": "1"})
    _bundle(tmp_path, "Agent", {"LSBackgroundOnly": True})
    _bundle(tmp_path, "NotAnApp", {"CFBundlePackageType": "XPC!"})
    _bundle(tmp_path, "Invalid", {"CFBundleExecutable": "../private"})
    _bundle(tmp_path, "Missing", {"CFBundleExecutable": "not-present"})
    _bundle(tmp_path, "Malformed", {"CFBundleIdentifier": []})
    _bundle(tmp_path / "Other", "NotVisible", {})
    bad = _bundle(tmp_path, "Bad", {})
    (bad / "Contents" / "Info.plist").write_bytes(b"<broken>")
    before = {path: path.stat().st_mtime_ns for path in tmp_path.rglob("*")}
    found = apps.discover_apps()
    assert {app.name for app in found} == {"DevEco-Studio", "Finder", "Private browser"}
    assert apps.resolve_app("开发环境甲", found) == apps.resolve_app("DevEco Studio", found)
    assert apps.resolve_app("访达", found).name == "Finder"
    assert apps.plan_app("打开 Private browser", found) == []
    assert before == {path: path.stat().st_mtime_ns for path in tmp_path.rglob("*")}


def test_installed_app_uses_localized_metadata_but_never_to_choose_a_keymap(tmp_path, monkeypatch):
    folder = _bundle(tmp_path, "TestProduct", {})
    labels = {("zh-Hans", "CFBundleName"): "研发工作台", ("zh-Hant", "CFBundleDisplayName"): "研發工作台",
              ("en", "CFBundleDisplayName"): "Development Studio"}
    bundle = SimpleNamespace(
        bundleIdentifier=lambda: "org.example.test", bundlePath=lambda: str(folder),
        localizedStringForKey_value_table_localizations_=lambda key, default, table, langs:
            labels.get((langs[0], key), default),
    )
    monkeypatch.setitem(sys.modules, "Foundation", SimpleNamespace(NSBundle=SimpleNamespace(bundleWithPath_=lambda _: bundle)))
    found = apps._mac_bundle(folder)
    assert found.family == "other"
    for alias in labels.values():
        assert apps.resolve_app(alias, [found]) == found
        assert apps.plan_app("打开" + alias, [found]) == [apps.AppAction(found, "open")]
    assert not apps.plan_app("在研发工作台里运行项目", [found])
    conflict = _mac("研发工作台", "org.example.duplicate")
    assert apps.resolve_app("研发工作台", [conflict, found]) is None
    assert not apps.plan_app("打开研发工作台", [found, conflict])
    bundle.bundlePath = lambda: str(tmp_path / "Other.app")
    assert not apps._mac_bundle(folder).aliases


@pytest.mark.parametrize("value", [None, "", ".\u202e开", "测试\n工作台", "../untrusted", "x" * 129])
def test_localized_aliases_must_be_short_safe_labels(monkeypatch, value):
    folder = Path("Test.app")
    bundle = SimpleNamespace(
        bundleIdentifier=lambda: "test", bundlePath=lambda: str(folder),
        localizedStringForKey_value_table_localizations_=lambda *_: value,
    )
    monkeypatch.setitem(sys.modules, "Foundation", SimpleNamespace(NSBundle=SimpleNamespace(bundleWithPath_=lambda _: bundle)))
    assert apps._localized_labels(folder, "test") == ()
    del bundle.localizedStringForKey_value_table_localizations_
    assert apps._localized_labels(folder, "test") == ()


@pytest.mark.parametrize(("bundle_id", "alias"), [
    ("com.apple.AddressBook", "通讯录"), ("com.bytedance.macos.feishu", "飞书"), ("io.dcloud.HBuilderX", "HBuilder X"),
])
def test_chinese_alias_fallback_for_mac_bundles_without_localized_catalog(bundle_id, alias):
    app = _mac("SomeName", bundle_id)
    assert apps.resolve_app(alias, [app]) == app


@pytest.mark.skipif(os.name == "nt", reason="Symlink creation may require a Windows privilege.")
def test_discovery_skips_links_and_oversized_plists(tmp_path: Path) -> None:
    nested = _bundle(tmp_path / "Other", "App", {})
    (tmp_path / "Link.app").symlink_to(nested, target_is_directory=True)
    linked = tmp_path / "Nested.app"
    linked.mkdir()
    (linked / "Contents").symlink_to(nested / "Contents", target_is_directory=True)
    oversized = _bundle(tmp_path, "Large", {})
    (oversized / "Contents" / "Info.plist").write_bytes(b" " * (1024 * 1024 + 1))
    assert apps.discover_apps() == ()


def test_ambiguous_and_unrecognized_names_do_not_guess() -> None:
    duplicate = replace(DEVECO, path="/Applications/Extra/deveco.app")
    snapshot = (*MAC, duplicate)
    assert apps.resolve_app("鸿蒙开发工具", snapshot) is None
    assert apps.plan_app("打开 DevEco Studio", snapshot) == []
    assert apps.plan_app("打开 DevEco", (_mac("DevEco clone", "org.example.fake"),)) == []
    assert apps.plan_app("在 DevEco Studio 中运行", (_mac("DevEco Studio", "org.example.fake"),)) == []
    assert apps.resolve_app(" /Applications/Cursor.app", MAC) is None
    assert apps.resolve_app("cursor --args", MAC) is None
    assert apps.resolve_app("Ｃｕｒｓｏｒ.app", MAC) == CURSOR
    assert apps.resolve_app("Android", MAC) is None
    assert apps.resolve_app("idea", MAC) == IDEA


@pytest.mark.parametrize(("speech", "expected"), [
    ("请帮我打开鸿蒙开发工具", "DevEco-Studio"), ("打开 Dev Eco Studio.app", "DevEco-Studio"),
    ("打开Android Studio", "Android Studio"), ("启动安卓工作室", "Android Studio"),
    ("切换到 IDEA", "IntelliJ IDEA"), ("打开X Code", "Xcode"), ("切到终端", "Terminal"),
    ("打开文件管理器", "Finder"), ("打开微信开发者工具", "wechatwebdevtools"), ("启动微信", "微信"),
    ("打开系统设置", "System Settings"), ("打开计算器", "Calculator"), ("打开WPS", "wpsoffice"),
    ("open the example app", "Example App"), ("Please switch to Cursor.", "Cursor"),
])
def test_activations_require_explicit_known_apps(speech: str, expected: str) -> None:
    action, = apps.plan_app(speech, MAC)
    assert action.app.name == expected
    assert (action.command, action.keys, action.sensitive, action.requires_focus) == ("open", (), False, False)


@pytest.mark.parametrize(("speech", "expected", "chord"), [
    ("请在 DevEco Studio 中打开命令面板", "palette", "cmd+shift+a"),
    ("打开 DevEco-Studio 里的项目视图", "project", "cmd+1"),
    ("用鸿蒙开发环境全局搜索", "find_files", "cmd+shift+f"),
    ("在安卓开发工具中跳转到定义", "definition", "cmd+b"),
    ("在 Android Studio 里面跳到行", "line", "cmd+l"),
    ("在 IDE A 中打开文件结构", "outline", "cmd+f12"),
    ("Go to implementation in PyCharm", "implementation", "cmd+option+b"),
    ("in IntelliJ IDEA, show the command palette", "palette", "cmd+shift+a"),
    ("在 Cursor 中打开插件面板", "extensions", "cmd+shift+x"),
    ("在 Xcode 中快速打开文件", "quick_open", "cmd+shift+o"),
    ("在终端中查找", "find", "cmd+f"),
    ("在 DevEco Studio 中打开终端", "terminal", "option+f12"),
    ("打开访达的下载目录", "downloads", "cmd+option+l"),
    ("打开 Finder 的应用程序文件夹", "applications", "cmd+shift+a"),
    ("在WPS中打开文件选择器", "open_dialog", "cmd+o"),
    ("在文本编辑器里查找", "find", "cmd+f"),
    ("在备忘录中搜索所有备忘录", "find_notes", "cmd+option+f"),
    ("在预览中缩小", "zoom_out", "cmd+-"),
])
def test_mac_default_keymaps(speech: str, expected: str, chord: str) -> None:
    action, = apps.plan_app(speech, MAC)
    assert (action.command, action.keys) == (expected, tuple(chord.split("+")))
    assert not action.sensitive


@pytest.mark.parametrize(("speech", "expected", "chord"), [
    ("在 Android Studio 里构建项目", "build", "control+f9"),
    ("在 IDEA 中打开命令面板", "palette", "control+shift+a"),
    ("在鸿蒙开发工具里调试当前项目", "debug", "shift+f9"),
    ("Run the project in DevEco Studio", "run", "shift+f10"),
    ("在 Cursor 里格式化代码", "format", "shift+option+f"),
    ("在 Visual Studio 中调试", "debug", "f5"),
    ("在终端中新建标签页", "new_tab", "control+shift+t"),
    ("打开资源管理器的搜索框", "find", "control+f"),
    ("在记事本里新建文档", "new_document", "control+n"),
    ("在 Microsoft Word 中查找", "find", "control+f"),
])
def test_windows_default_keymaps(speech: str, expected: str, chord: str) -> None:
    action, = apps.plan_app(speech, WINDOWS)
    assert (action.command, action.keys) == (expected, tuple(chord.split("+")))
    assert action.sensitive == (expected in {"build", "run", "debug"})
    assert action.requires_focus == (expected not in {"palette", "find"})


@pytest.mark.parametrize("speech", [
    "在浏览器中搜索 DevEco Studio", "打开 Safari", "启动 VSCode", "打开 Cursor 然后搜索 VS Code",
    "在终端输入 echo hello", "在终端里运行命令", "打开终端然后运行", "给微信发消息", "打开微信然后发送消息",
    "打开 DevEco Studio 然后删除文件", "打开计算器然后", "打开微信然后确认", "在系统设置中授予权限",
    "打开 IntelliJ IDEA 并安装插件", "在Cursor中安装扩展", "打开IDEA的运行面板", "打开运行项目",
    "不需要运行", "别打开终端", "不要在 DevEco Studio 中运行", "不要打开 DevEco Studio", "切到安卓开发工具了吗",
    "我喜欢用鸿蒙开发工具", "DevEco Studio", "输入“在 DevEco Studio 中运行”", "在 Cursor 中按下回车",
    "open the browser", "open DevEco Studio and type run", "don't run", "can you build?", "search for Cursor",
    "在备忘录中打开命令面板", "打开 Example App 然后搜索", "打开 --DevEco Studio", "开始调试吗",
    "运行;rm -rf", "运行\n启动微信", "运行" + "然后运行" * 5, "打开" + "a" * 8192,
])
def test_unknown_incomplete_or_prohibited_speech_never_launches_a_prefix(speech: str) -> None:
    assert apps.plan_app(speech, MAC, foreground=DEVECO) == []


def test_foreground_and_chained_plans_retain_context_and_consent_flags() -> None:
    assert apps.plan_app("构建并运行", MAC) == []
    assert apps.plan_app("运行", MAC, foreground=WINDOWS[0]) == []
    assert apps.plan_app("运行", MAC, foreground=TERMINAL) == []
    build, run = apps.plan_app("然后构建并运行", MAC, foreground=DEVECO)
    assert all(action.app == DEVECO and action.requires_focus and action.sensitive for action in (build, run))
    assert (build.keys, run.keys) == (("cmd", "f9"), ("control", "r"))
    opening, terminal = apps.plan_app("先打开 Android Studio，然后打开终端", MAC)
    assert opening.app == terminal.app == ANDROID
    assert (opening.command, terminal.command) == ("open", "terminal")
    opening, panel = apps.plan_app("Open Cursor and then open the command palette.", MAC)
    assert opening.app == panel.app == CURSOR
    assert panel.keys == ("cmd", "shift", "p")
    action, = apps.plan_app("格式化代码", MAC, foreground=DEVECO)
    assert action.keys == ("cmd", "option", "l") and action.requires_focus and not action.sensitive
    action, = apps.plan_app("打开终端", MAC, foreground=DEVECO)
    assert action.app == TERMINAL and action.command == "open"



def test_mac_foreground_checks_pid_bundle_and_exact_path(monkeypatch: pytest.MonkeyPatch) -> None:
    lookup = Mock()
    ns = SimpleNamespace(runningApplicationWithProcessIdentifier_=lookup)
    monkeypatch.setitem(sys.modules, "AppKit", SimpleNamespace(NSRunningApplication=ns))
    focus = SimpleNamespace(secure=False, window=object(), pid=123)
    process = SimpleNamespace(
        bundleIdentifier=lambda: DEVECO.bundle_id, bundleURL=lambda: SimpleNamespace(path=lambda: DEVECO.path),
    )
    lookup.return_value = process
    assert apps.app_for_pid(focus.pid, MAC) == DEVECO
    assert apps.app_focused(focus, DEVECO)
    assert not apps.app_focused(focus, ANDROID)
    assert not apps.app_focused(focus, replace(DEVECO, bundle_id="org.example.clone"))
    assert not apps.app_focused(focus, replace(DEVECO, path="/other/DevEco-Studio.app"))
    assert apps.app_for_pid(123, (DEVECO, DEVECO)) is None
    assert apps.app_for_pid(True, MAC) is None
    assert apps.app_for_pid(-1, MAC) is None
    assert apps.app_for_pid(0, MAC) is None
    assert not apps.app_focused(SimpleNamespace(secure=True, window=object(), pid=123), DEVECO)
    assert not apps.app_focused(SimpleNamespace(secure=False, window=None, pid=123), DEVECO)
    assert not apps.app_focused(None, DEVECO)
    lookup.side_effect = OSError("process exited")
    assert not apps.app_focused(focus, DEVECO)


def test_windows_foreground_matches_only_the_correct_binary_or_system_package(monkeypatch: pytest.MonkeyPatch) -> None:
    apps.sys.platform = "win32"
    monkeypatch.setenv("ProgramFiles", r"C:\Program Files")
    monkeypatch.setenv("SystemRoot", r"C:\Windows")
    focus = SimpleNamespace(secure=False, window=505, pid=123)
    binary = Mock(return_value=PureWindowsPath(WINDOWS[0].path.lower()))
    monkeypatch.setattr(apps.controls, "_process_image", binary)
    assert apps.app_focused(focus, WINDOWS[0])
    binary.return_value = PureWindowsPath(r"C:\Other\idea64.exe")
    assert not apps.app_focused(focus, WINDOWS[0])
    packaged = r"C:\Program Files\WindowsApps\Microsoft.WindowsNotepad_10.1_x64__8wekyb3d8bbwe\Notepad\Notepad.exe"
    binary.return_value = PureWindowsPath(packaged)
    assert apps.app_for_pid(123, WINDOWS) == WINDOWS[4]
    binary.return_value = PureWindowsPath(packaged.replace("8wekyb3d8bbwe", "other"))
    assert apps.app_for_pid(123, WINDOWS) is None
    assert apps.plan_app("open Chrome", WINDOWS) == []


@pytest.mark.parametrize("path", [
    r"\\server\folder\App.exe", r"\\?\C:\Apps\App.exe", r"file://C:/app.exe", r"C:\Apps\..\app.exe",
    r"c:\Apps\app.exe --debug", r'"c:\Apps\app.exe" --debug', r"C:\Apps\file.exe:alternate", r"app.exe",
    r"C:\Apps\mytool.cmd", r"C:\Apps\uninstall.exe", r"C:\Apps\Setup.exe", r"C:\Apps\msiexec.exe",
    r"C:\Windows\System32\cmd.exe", r"C:\Apps\powershell.exe", r"%PRIVATE%\Apps\app.exe",
])
def test_unsafe_registry_and_link_targets_are_not_probed(monkeypatch: pytest.MonkeyPatch, path: str) -> None:
    local = Mock(side_effect=AssertionError("invalid target probed"))
    monkeypatch.setattr(apps, "_local_path", local)
    assert apps._windows_executable("Test", path) is None
    local.assert_not_called()


def test_start_menu_ignores_arguments_and_releases_com(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ProgramData", r"C:\ProgramData")
    monkeypatch.delenv("APPDATA", raising=False)
    monkeypatch.setattr(apps, "_local_path", lambda _: True)
    monkeypatch.setattr(apps, "_menu_links", lambda _: [Path("Android Studio.lnk"), Path("Other.lnk")])
    monkeypatch.setattr(Path, "is_file", lambda _: True)
    create = Mock()
    link = create.return_value
    link.GetPath.return_value = (WINDOWS[1].path, None)
    link.GetArguments.side_effect = ["", "--project private"]
    shell = SimpleNamespace(CLSID_ShellLink=0, IID_IShellLink=1)
    com = SimpleNamespace(
        CoInitialize=Mock(), CoUninitialize=Mock(), CoCreateInstance=create,
        CLSCTX_INPROC_SERVER=1, IID_IPersistFile=2, com_error=OSError,
    )
    monkeypatch.setitem(sys.modules, "pythoncom", com)
    monkeypatch.setitem(sys.modules, "win32com.shell", SimpleNamespace(shell=shell))
    found = list(apps._start_menu_apps())
    assert len(found) == 1 and found[0].path == WINDOWS[1].path
    assert apps.resolve_app("安卓开发工具", found) == found[0]
    link.GetPath.assert_called_once_with(4)
    link.Resolve.assert_not_called()
    com.CoUninitialize.assert_called_once_with()


def test_link_walk_stops_after_three_levels(tmp_path: Path) -> None:
    for depth in range(6):
        path = tmp_path.joinpath(*(["sub"] * depth))
        path.mkdir(exist_ok=True)
        (path / f"app{depth}.lnk").touch()
        (path / f"app{depth}.url").touch()
    assert {item.name for item in apps._menu_links(tmp_path)} == {f"app{depth}.lnk" for depth in range(4)}


def test_registry_only_reads_default_executable_and_merges_identical_targets(monkeypatch: pytest.MonkeyPatch) -> None:
    apps.sys.platform = "win32"
    monkeypatch.delenv("SystemRoot", raising=False)
    monkeypatch.setenv("ProgramFiles", r"C:\Program Files")
    monkeypatch.setattr(apps, "_local_path", lambda _: True)
    monkeypatch.setattr(Path, "is_file", lambda _: True)
    monkeypatch.setattr(apps, "_start_menu_apps", lambda: (WINDOWS[1],))
    entries = {
        "studio64.exe": (WINDOWS[1].path, 1),
        "idea64.exe": (r'"%ProgramFiles%\JetBrains\IDEA\bin\idea64.exe"', 2),
        "wrong.exe": (WINDOWS[2].path, 1),
        "invalid.exe": (r"C:\App\invalid.exe", 9),
    }

    def enum(_key: str, index: int) -> str:
        if index >= len(entries):
            raise OSError
        return list(entries)[index]

    read = Mock(side_effect=lambda key, _: entries[key])
    registry = SimpleNamespace(
        HKEY_LOCAL_MACHINE=1, HKEY_CURRENT_USER=2, KEY_WOW64_64KEY=4, KEY_WOW64_32KEY=8,
        KEY_READ=16, REG_SZ=1, REG_EXPAND_SZ=2, QueryValueEx=read, EnumKey=enum,
        OpenKey=lambda _hive, key, _position, _access: nullcontext(key),
    )
    monkeypatch.setitem(sys.modules, "winreg", registry)
    result = apps.discover_apps()
    assert {item.path for item in result} == {WINDOWS[0].path, WINDOWS[1].path}
    assert len(result) == 2 and result[0].name == "Android Studio"
    assert apps.resolve_app("studio64.exe", result) == result[0]
    assert all(call.args[1] == "" for call in read.call_args_list)


def test_unsupported_platform_is_inert() -> None:
    apps.sys.platform = "linux"
    assert apps.discover_apps() == ()
    assert apps.app_for_pid(1, MAC) is None



@pytest.mark.parametrize(("app", "keys", "expected"), [
    (DEVECO, ("ctrl", "r"), True), (DEVECO, ("RIGHTCONTROL", "D"), True),
    (ANDROID, ("cmd", "f9"), True), (ANDROID, ("f9", "rightcmd"), True),
    (IDEA, ("cmd", "a", "f9"), True), (IDEA, ("ctrl", "r", "e"), True),
    (CURSOR, ("f5",), True), (CURSOR, ("control", "f5"), True),
    (CURSOR, ("rightshift", "rightcmd", "b"), True),
    (_mac("Xcode", "com.apple.dt.Xcode"), ("command", "r"), True),
    (WINDOWS[0], ("shift", "f9"), True), (WINDOWS[1], ("f10", "shift"), True),
    (WINDOWS[2], ("rightcontrol", "f9"), True), (WINDOWS[5], ("control", "shift", "b"), True),
    (WINDOWS[6], ("f5",), True), (WINDOWS[6], ("ctrl", "f5"), True),
    (DEVECO, ("cmd", "r"), True), (ANDROID, ("shift", "f10"), False),
    (DEVECO, ("control", "shift", "r"), True), (ANDROID, ("control", "shift", "d"), True),
    (IDEA, ("f9",), True), (WINDOWS[2], ("control", "f5"), True),
    (WINDOWS[0], ("control", "shift", "f10"), True), (ANDROID, ("rightcmd", "rightalt", "r"), True),
    (DEVECO, ("shift", "r"), False), (ANDROID, ("cmd", "shift", "r"), False),
    (CURSOR, ("cmd", "shift", "p"), False), (DEVECO, ("cmd", "option", "l"), False),
    (TERMINAL, ("control", "d"), False), (FINDER, ("cmd", "r"), False),
    (None, ("f5",), False), (DEVECO, (), False),
])
def test_execution_chords_match_the_target_and_effective_modifiers(
    app: apps.InstalledApp | None, keys: tuple[str, ...], expected: bool,
) -> None:
    assert apps.is_execution_shortcut(app, keys) == expected
    if expected:
        assert apps.may_execute(keys)


def test_execution_prefilter_tracks_every_platform_keymap_and_ignores_ordinary_shortcuts() -> None:
    for app in (*MAC, *WINDOWS):
        for text in ("运行", "调试", "构建"):
            for action in apps.plan_app(text, (app,), foreground=app):
                assert action.sensitive and apps.may_execute(action.keys)
                assert apps.is_execution_shortcut(app, action.keys)
    for keys in (("cmd", "shift", "p"), ("control", "f"), ("shift",), ("d",), ("r",), ("a", "f11"), ()):
        assert not apps.may_execute(keys)


@pytest.mark.parametrize(("inventory", "name", "keys"), [
    (MAC, "TextEdit", ("cmd", "n")), (WINDOWS, "Notepad", ("control", "n")),
])
def test_explicit_editor_handoff_accepts_a_blank_document_only(
    inventory: tuple[apps.InstalledApp, ...], name: str, keys: tuple[str, ...],
) -> None:
    opening, blank = apps.plan_app("然后，再打开文本编辑并新建文档", inventory)
    assert opening.command == "open" and opening.app.name == name
    assert blank.command == "new_document" and blank.app == opening.app
    assert blank.keys == keys and not blank.requires_focus and not blank.sensitive
    assert apps.plan_app("新建文档", inventory, foreground=opening.app)[0].requires_focus
    assert not apps.plan_app("在打开文本编辑", inventory)
    assert not apps.plan_app("不要再打开文本编辑", inventory)


def test_dialogue_ordinals_cannot_resolve_even_to_an_exact_installed_application() -> None:
    for label in ("第一个", "第 2 条搜索结果", "书签里的第一个", "the first search result"):
        lookalike = _mac(label, "org.example.lookalike")
        assert apps.plan_app("再打开" + label, (lookalike,)) == []
    assert apps.plan_app("打开安卓工作室然后运行项目", MAC)[1].requires_focus
    assert apps.plan_app("打开安卓工作室然后运行项目", MAC)[1].sensitive


@pytest.mark.parametrize(("name", "bundle", "label"), [
    ("Feishu", "com.electron.lark", "飞书"),
    ("TencentMeeting", "com.tencent.meeting", "腾讯会议"),
    ("DingTalk", "com.laiwang.DingTalk", "钉钉"),
    ("WeCom", "com.tencent.WeWorkMac", "企业微信"),
])
def test_bilingual_office_launch_requires_unique_installed_product(name: str, bundle: str, label: str) -> None:
    product = _mac(name, bundle)
    assert apps.plan_app("打开" + label, MAC + (product,)) == [apps.AppAction(product, "open")]
    conflict = _mac(label, "org.example.conflict")
    assert apps.plan_app("打开" + label, MAC + (product, conflict)) == []
    assert apps.plan_app("打开" + label + "，发送消息", MAC + (product,)) == []


def test_bilingual_product_names_and_focus_are_not_guessed() -> None:
    assert apps.plan_app("打开鸿蒙开发工具 DevEco Studio", MAC) == [apps.AppAction(DEVECO, "open")]
    assert apps.plan_app("打开鸿蒙开发工具 Android Studio", MAC) == []
    assert apps.plan_app("打开鸿蒙开发工具 Demo", MAC) == []
    assert apps.plan_app("回到文本编辑器", MAC) == [apps.AppAction(MAC[13], "open")]
    assert apps.plan_app("再新建一份空白文档", MAC, foreground=MAC[13]) == [
        apps.AppAction(MAC[13], "new_document", ("cmd", "n"), requires_focus=True),
    ]
    assert apps.plan_app("新建一份空白文档", MAC, foreground=TERMINAL) == []
    assert apps.plan_app("打开备忘录，新建一条备忘录", MAC)[-1].requires_focus


def test_wps_never_infers_a_specific_component_from_a_suite_or_confirms_printing() -> None:
    wps = MAC[11]
    assert apps.plan_app("帮我打开 WPS 办公软件", MAC) == [apps.AppAction(wps, "open")]
    assert apps.plan_app("在 WPS 里打开打印预览", MAC, foreground=wps) == [
        apps.AppAction(wps, "print_preview", ("cmd", "p"), requires_focus=True),
    ]
    for request in ("打开 WPS 表格", "在 WPS 文字里新建一个空白文档", "直接打印", "打印预览并确认打印", "保存当前文档"):
        assert apps.plan_app(request, MAC, foreground=wps) == []


def test_separate_windows_office_binaries_distinguish_writer_spreadsheet_and_slides() -> None:
    suite = tuple(
        apps.InstalledApp(name, rf"C:\Program Files\WPS Office\{name}.exe") for name in ("wps", "et", "wpp")
    )
    for index, component in enumerate(("文字", "表格", "演示")):
        assert apps.plan_app("打开 WPS " + component, suite) == [apps.AppAction(suite[index], "open")]
    assert apps.plan_app("在 WPS 文字里新建一个空白文档", suite, foreground=suite[0]) == [
        apps.AppAction(suite[0], "new_document", ("control", "n"), requires_focus=True),
    ]
    assert apps.plan_app("打开打印预览", suite, foreground=suite[1]) == [
        apps.AppAction(suite[1], "print_preview", ("control", "p"), requires_focus=True),
    ]


@pytest.mark.parametrize(("text", "command", "sensitive"), [
    ("接下来在 DevEco Studio 中搜索整个项目", "find_files", False),
    ("给当前文件格式化一下", "format", False),
    ("跳到定义的位置", "definition", False),
    ("将当前工程编译一下", "build", True),
    ("然后把当前项目跑起来", "run", True),
    ("把这个工程调试一下", "debug", True),
])
def test_spoken_ide_commands_retain_execution_and_focus_guards(text: str, command: str, sensitive: bool) -> None:
    for products, app in ((MAC, DEVECO), (WINDOWS, WINDOWS[2])):
        action, = apps.plan_app(text, products, foreground=app)
        assert action.app == app
        assert action.command == command
        assert action.sensitive is sensitive
        assert action.requires_focus is (sensitive or command == "format")
        assert apps.is_execution_shortcut(app, action.keys) is sensitive
