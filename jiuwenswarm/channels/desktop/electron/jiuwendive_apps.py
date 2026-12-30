# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Bounded local application discovery and speech-to-shortcut planning.

No desktop events, shell commands or launch requests originate here. The caller
checks consent, exclusions and fresh foreground identity for every action.
"""

from __future__ import annotations

import ctypes
import os
import plistlib
import re
import stat
import sys
import unicodedata
from collections import deque
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, replace
from itertools import islice
from pathlib import Path, PureWindowsPath
from typing import Any
from xml.parsers.expat import ExpatError

if __package__:
    from . import jiuwendive_controls as controls
    from . import jiuwendive_editor as editor
    from .jiuwendive_browser import continuation, visual_target
else:
    import jiuwendive_controls as controls
    import jiuwendive_editor as editor
    from jiuwendive_browser import continuation, visual_target


@dataclass(frozen=True)
class InstalledApp:
    """A local bundle or executable. Keep its path and aliases out of model prompts."""

    name: str
    path: str
    bundle_id: str = ""
    family: str = ""
    aliases: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.bundle_id:
            product = _MAC_PRODUCTS.get(self.bundle_id.casefold())
        else:
            product = _WIN_PRODUCTS.get(PureWindowsPath(self.path).name.casefold())
        family, names = product or ("other", "")
        labels = dict.fromkeys((*self.aliases, *names.split("|")))
        object.__setattr__(self, "family", self.family or family)
        object.__setattr__(self, "aliases", tuple(alias for alias in labels if alias and alias != self.name))


@dataclass(frozen=True)
class AppAction:
    """One explicit activation or one fixed key chord, never arbitrary input."""

    app: InstalledApp
    command: str
    keys: tuple[str, ...] = ()
    sensitive: bool = False
    requires_focus: bool = False


# Product IDs select additional aliases and known default keymaps. An unknown
# installed application remains discoverable and can still be opened by name.
# Never infer a keymap from an alias, localized title or active window caption.
_PRODUCTS = (
    ("deveco", "com.huawei.devecostudio.ds com.huawei.devecostudio", "devecostudio64.exe devecostudio.exe",
     "DevEco Studio|DevEco|华为DevEco Studio|鸿蒙开发工具|鸿蒙开发环境|鸿蒙IDE|鸿蒙开发者工具|华为开发者工具"),
    ("android", "com.google.android.studio", "studio64.exe studio.exe",
     "Android Studio|安卓Studio|安卓开发工具|安卓开发环境|安卓工作室|安卓IDE|Android开发工具"),
    ("jetbrains", "com.jetbrains.intellij com.jetbrains.intellij.ce", "idea64.exe idea.exe",
     "IntelliJ IDEA|IntelliJ|IDEA|JetBrains IDEA"),
    ("jetbrains", "com.jetbrains.pycharm com.jetbrains.pycharm.ce", "pycharm64.exe pycharm.exe", "PyCharm"),
    ("jetbrains", "com.jetbrains.webstorm", "webstorm64.exe", "WebStorm"),
    ("jetbrains", "com.jetbrains.clion", "clion64.exe", "CLion"),
    ("jetbrains", "com.jetbrains.goland", "goland64.exe", "GoLand"),
    ("jetbrains", "com.jetbrains.phpstorm", "phpstorm64.exe", "PhpStorm"),
    ("jetbrains", "com.jetbrains.rider", "rider64.exe", "JetBrains Rider|Rider"),
    ("jetbrains", "com.jetbrains.datagrip", "datagrip64.exe", "DataGrip"),
    ("jetbrains", "com.jetbrains.rubymine", "rubymine64.exe", "RubyMine"),
    ("jetbrains", "com.jetbrains.rustrover", "rustrover64.exe", "RustRover"),
    ("cursor", "com.todesktop.230313mzl4w4u92", "cursor.exe", "Cursor|Cursor编辑器"),
    ("xcode", "com.apple.dt.xcode", "", "Xcode|苹果开发工具"),
    ("visualstudio", "", "devenv.exe", "Visual Studio|微软Visual Studio"),
    ("sublime", "com.sublimetext.4 com.sublimetext.3", "sublime_text.exe", "Sublime Text|Sublime"),
    ("text", "", "notepad++.exe", "Notepad++"),
    ("vscode", "com.microsoft.vscode com.microsoft.vscodeinsiders", "code.exe code-insiders.exe", "Visual Studio Code|VSCode"),
    ("browser", "com.apple.safari com.google.chrome org.mozilla.firefox com.microsoft.edgemac com.brave.browser",
     "chrome.exe msedge.exe firefox.exe brave.exe", ""),
    ("browser", "com.operasoftware.opera company.thebrowser.browser com.vivaldi.vivaldi",
     "opera.exe arc.exe vivaldi.exe", ""),
    ("terminal", "com.apple.terminal", "windowsterminal.exe", "Terminal|终端|终端模拟器"),
    ("terminal", "com.googlecode.iterm2", "", "iTerm|iTerm2"),
    ("finder", "com.apple.finder", "", "Finder|访达|访答|文件管理器|文件资源管理器|资源管理器"),
    ("explorer", "", "explorer.exe", "File Explorer|Windows Explorer|文件管理器|文件资源管理器|资源管理器"),
    ("text", "com.apple.textedit", "", "TextEdit|文本编辑|文本编辑器|记事本"),
    ("text", "", "notepad.exe", "Notepad|记事本|文本编辑|文本编辑器"),
    ("notes", "com.apple.notes", "", "Apple Notes|备忘录|苹果备忘录"),
    ("preview", "com.apple.preview", "", "Preview|预览|预览程序"),
    ("office", "com.apple.iwork.pages", "", "Pages|苹果文稿"),
    ("office", "com.apple.iwork.keynote", "", "Keynote|苹果演示"),
    ("office", "com.apple.iwork.numbers", "", "Numbers|苹果表格"),
    ("office", "com.microsoft.word", "winword.exe", "Word|Microsoft Word|MS Word|微软Word"),
    ("office", "com.microsoft.excel", "excel.exe", "Excel|Microsoft Excel|MS Excel|微软Excel"),
    ("office", "com.microsoft.powerpoint", "powerpnt.exe", "PowerPoint|PPT|Microsoft PowerPoint|MS PowerPoint|微软PPT"),
    ("office", "com.kingsoft.wpsoffice.mac", "", "WPS|WPS Office|WPS办公|WPS办公软件|金山办公|金山文档"),
    ("office", "", "wps.exe", "WPS|WPS Office|WPS办公|WPS办公软件|金山办公|金山文档|WPS文字|WPS Writer"),
    ("office", "", "et.exe", "WPS表格|WPS Spreadsheets|WPS Spreadsheet"),
    ("office", "", "wpp.exe", "WPS演示|WPS Presentation"),
    ("other", "com.tencent.webplusdevtools", "wechatdevtools.exe",
     "微信开发者工具|微信开发工具|微信小程序开发工具|小程序开发工具|WeChat DevTools"),
    ("other", "com.torusknot.sourcetreenotmas com.torusknot.sourcetree", "sourcetree.exe", "Sourcetree"),
    ("other", "com.navicat.navicatformysql com.navicat.navicatpremium", "navicat.exe", "Navicat"),
    ("other", "com.tencent.xinwechat", "wechat.exe weixin.exe", "微信|微信电脑版|WeChat"),
    ("other", "com.tencent.weworkmac", "wxwork.exe", "企业微信|WeCom"),
    ("other", "com.electron.lark com.bytedance.macos.feishu", "feishu.exe lark.exe", "飞书|Feishu|Lark"),
    ("other", "io.dcloud.hbuilderx", "hbuilderx.exe", "HBuilderX|HBuilder X"),
    ("other", "com.tencent.meeting", "wemeetapp.exe", "腾讯会议|Tencent Meeting|WeMeeting"),
    ("other", "com.laiwang.dingtalk", "dingtalk.exe", "钉钉|DingTalk"),
    ("other", "com.tencent.qq", "qq.exe", "腾讯QQ|QQ"),
    ("other", "com.apple.mobileSMS", "", "信息|短信|Messages"),
    ("other", "com.apple.mail", "", "邮件|Apple Mail"),
    ("other", "com.apple.ical", "", "日历|Apple Calendar"),
    ("other", "com.apple.calculator", "calc.exe", "Calculator|计算器"),
    ("other", "", "mspaint.exe", "Paint|画图"),
    ("other", "com.apple.activitymonitor", "", "活动监视器|Activity Monitor"),
    ("other", "com.apple.systempreferences", "", "系统设置|系统偏好设置|System Settings|System Preferences"),
    ("other", "com.apple.diskutility", "", "磁盘工具|Disk Utility"),
    ("other", "com.apple.quicktimeplayerx", "", "QuickTime|QuickTime Player"),
    ("other", "com.apple.appstore", "", "App Store|应用商店"),
    ("other", "com.apple.photos", "", "照片|相册"),
    ("other", "com.apple.music", "", "音乐|Apple Music"),
    ("other", "com.apple.weather", "", "天气"),
    ("other", "com.apple.maps", "", "地图"),
    ("other", "com.apple.reminders", "", "提醒事项"),
    ("other", "com.apple.clock", "", "时钟"),
    ("other", "com.apple.voiceMemos", "", "语音备忘录"),
    ("other", "com.apple.contacts com.apple.addressbook", "", "通讯录|联系人"),
    ("other", "com.apple.stickies", "", "便笺|便签|Stickies"),
    ("other", "com.apple.freeform", "", "无边记"),
    ("other", "com.apple.fontbook", "", "字体册"),
)
_MAC_PRODUCTS = {key.casefold(): (family, names) for family, ids, _, names in _PRODUCTS for key in ids.split()}
_WIN_PRODUCTS = {key: (family, names) for family, _, binaries, names in _PRODUCTS for key in binaries.split()}


def _safe_label(name: str) -> bool:
    return bool(re.fullmatch(r'[^\\/:*?"<>|\x00-\x1f]{1,128}', name)) and name.strip() == name and not name.startswith("-")


def _entries(directory: Path, limit: int) -> Iterator[Path]:
    try:
        with os.scandir(directory) as children:
            for child in islice(children, limit):
                if not child.name.startswith(".") and not child.is_symlink():
                    yield Path(child.path)
    except OSError:
        return


def _mac_roots() -> tuple[Path, ...]:
    return (
        Path("/Applications"), Path("/System/Applications"), Path.home() / "Applications",
        Path("/Applications/Utilities"), Path("/System/Applications/Utilities"),
    )


_FINDER = Path("/System/Library/CoreServices/Finder.app")


def _localized_labels(path: Path, identifier: str) -> tuple[str, ...]:
    """Read names from the OS resource catalog without loading the app's executable."""
    try:
        from Foundation import NSBundle

        bundle = NSBundle.bundleWithPath_(str(path))
        if not bundle or bundle.bundleIdentifier() != identifier or bundle.bundlePath() != str(path):
            return ()
        lookup = getattr(bundle, "localizedStringForKey_value_table_localizations_", None)
        if not lookup:
            return ()
        names = []
        for language in ("zh-Hans", "zh-Hant", "en"):
            for key in ("CFBundleDisplayName", "CFBundleName"):
                label = lookup(key, "-", "InfoPlist", [language])
                if (isinstance(label, str) and label != key and _safe_label(label)
                        and not any(unicodedata.category(char) == "Cf" for char in label)):
                    names.append(str(label))
                    break
        return tuple(dict.fromkeys(names))
    except (ImportError, AttributeError, OSError, TypeError, RuntimeError, ValueError):
        # Localized aliases are optional, including on older systems without this method.
        return ()


def _mac_bundle(path: Path) -> InstalledApp | None:
    """Inspect only bundle metadata, without Launch Services or app startup."""
    if path.suffix.casefold() != ".app" or not _safe_label(path.stem):
        return None
    contents = path / "Contents"
    info = contents / "Info.plist"
    try:
        if path.is_symlink() or contents.is_symlink() or not path.is_dir():
            return None
        meta = info.lstat()
        if not stat.S_ISREG(meta.st_mode) or meta.st_size > 1024 * 1024:
            return None
        with info.open("rb") as stream:
            data = plistlib.loads(stream.read(1024 * 1024))
        package_type = "FNDR" if path == _FINDER else "APPL"
        if not isinstance(data, dict) or data.get("CFBundlePackageType", "APPL") != package_type:
            return None
        if any(str(data.get(key, "")).casefold() in {"true", "1", "yes"} for key in ("LSUIElement", "LSBackgroundOnly")):
            return None
        identifier = data.get("CFBundleIdentifier")
        binary = data.get("CFBundleExecutable")
        if not isinstance(identifier, str) or not re.fullmatch(r"[\w.-]{1,255}", identifier):
            return None
        if not isinstance(binary, str) or not _safe_label(binary) or not (contents / "MacOS" / binary).is_file():
            return None
        labels = tuple(
            value for value in (data.get("CFBundleDisplayName"), data.get("CFBundleName"))
            if isinstance(value, str) and _safe_label(value)
        )
        app = InstalledApp(path.stem, str(path), identifier, aliases=labels + _localized_labels(path, identifier))
        urls = data.get("CFBundleURLTypes")
        if isinstance(urls, list):
            for item in urls:
                schemes = item.get("CFBundleURLSchemes") if isinstance(item, dict) else None
                if isinstance(schemes, list) and any(s in ("http", "https") for s in schemes):
                    return replace(app, family="browser")
        return app
    except (OSError, ValueError, TypeError, ExpatError, plistlib.InvalidFileException, OverflowError, RecursionError):
        return None


def _mac_apps() -> Iterator[InstalledApp]:
    # Finder is outside the application roots. Do not enumerate CoreServices.
    finder = _mac_bundle(_FINDER)
    if finder:
        yield finder
    for root in _mac_roots():
        if root.is_absolute() and not root.is_symlink():
            for candidate in _entries(root, 512):
                app = _mac_bundle(candidate)
                if app:
                    yield app


_WINDOWS_BUILTINS = {
    "notepad.exe": "Notepad", "calc.exe": "Calculator", "mspaint.exe": "Paint", "explorer.exe": "File Explorer",
}
_NON_APPS = re.compile(
    r"^(?:cmd|powershell(?:_ise)?|pwsh|wscript|cscript|conhost|mshta|regsvr32|rundll32|msiexec|"
    r"pythonw?\d*|node|javaw?|bash|sh|wsl|reg|wmic|schtasks|install|setup|update|repair|remove|"
    r".*(?:unins\w*|installer|updater|setup|helper))\.exe$", re.I,
)
_PATH_VARIABLES = ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramW6432", "LOCALAPPDATA", "APPDATA")


def _win_path(value: str) -> PureWindowsPath | None:
    """Accept a single, local path, never an association command, URL or device."""
    if value.startswith('"') and value.endswith('"'):
        value = value[1:-1]
    if value.startswith("%"):
        for key in _PATH_VARIABLES:
            prefix = "%" + key + "%"
            if value.casefold().startswith(prefix.casefold() + "\\") and os.environ.get(key):
                value = os.environ[key] + value[len(prefix):]
                break
    if not re.fullmatch(r'[a-zA-Z]:\\[^:/%*?"<>|\x00-\x1f]{1,1024}', value):
        return None
    path = PureWindowsPath(value)
    if len(path.parts) > 32 or any(part.endswith((" ", ".")) for part in path.parts[1:]):
        return None
    return path


def _local_path(path: PureWindowsPath) -> bool:
    """Avoid network, removable, redirected and reparse point targets."""
    try:
        kernel = ctypes.WinDLL("kernel32")
        kernel.GetDriveTypeW.argtypes = [ctypes.c_wchar_p]
        kernel.GetDriveTypeW.restype = ctypes.c_uint
        if kernel.GetDriveTypeW(path.anchor) != 3:  # DRIVE_FIXED
            return False
        for item in (*reversed(path.parents), path):
            if os.lstat(item).st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                return False
        return True
    except (OSError, ValueError, AttributeError):
        return False


def _windows_executable(label: str, value: str) -> InstalledApp | None:
    path = _win_path(value)
    if not path or path.suffix.casefold() != ".exe" or _NON_APPS.fullmatch(path.name):
        return None
    if not _safe_label(label) or not _safe_label(path.stem) or not _local_path(path) or not Path(path).is_file():
        return None
    if re.search(r"(?:卸载|安装程序|\buninstall\b|\bsetup\b|\bupdater\b)", label, re.I):
        return None
    name = path.name.casefold()
    if name in _WINDOWS_BUILTINS:
        if not controls._system_app(path, _WINDOWS_BUILTINS[name].casefold()):
            return None
        label = _WINDOWS_BUILTINS[name]
    return InstalledApp(label, str(path), aliases=(path.stem,))


def _menu_links(root: Path) -> Iterator[Path]:
    """Bound both directory depth and total work, even in an oversized menu."""
    queue = deque([(root, 0)])
    remaining = 1024
    while queue and remaining:
        current, depth = queue.popleft()
        for path in _entries(current, min(remaining, 256)):
            remaining -= 1
            try:
                meta = path.lstat()
                if getattr(meta, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                    continue
                if depth < 3 and stat.S_ISDIR(meta.st_mode):
                    queue.append((path, depth + 1))
                elif path.suffix.casefold() == ".lnk" and stat.S_ISREG(meta.st_mode) and meta.st_size <= 65536:
                    yield path
            except OSError:
                continue


def _start_menu_apps() -> Iterator[InstalledApp]:
    import pythoncom
    from win32com.shell import shell

    pythoncom.CoInitialize()
    try:
        for key in ("ProgramData", "APPDATA"):
            root = _win_path(os.environ.get(key, ""))
            if not root:
                continue
            programs = root / "Microsoft" / "Windows" / "Start Menu" / "Programs"
            if not _local_path(programs):
                continue
            for path in _menu_links(Path(programs)):
                try:
                    link = pythoncom.CoCreateInstance(
                        shell.CLSID_ShellLink, None, pythoncom.CLSCTX_INPROC_SERVER, shell.IID_IShellLink,
                    )
                    link.QueryInterface(pythoncom.IID_IPersistFile).Load(str(path))
                    if link.GetArguments():
                        continue
                    target, _ = link.GetPath(4)  # SLGP_RAWPATH, never call Resolve.
                    app = _windows_executable(path.stem, target)
                    if app:
                        yield app
                except (OSError, ValueError, TypeError, pythoncom.com_error):
                    continue
    finally:
        pythoncom.CoUninitialize()


def _registry_apps() -> Iterator[InstalledApp]:
    import winreg

    base = r"Software\Microsoft\Windows\CurrentVersion\App Paths"
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            try:
                with winreg.OpenKey(hive, base, 0, winreg.KEY_READ | view) as key:
                    for index in range(512):
                        try:
                            entry = winreg.EnumKey(key, index)
                        except OSError:
                            break
                        if not entry.casefold().endswith(".exe") or not _safe_label(entry):
                            continue
                        try:
                            with winreg.OpenKey(key, entry, 0, winreg.KEY_READ | view) as subkey:
                                value, kind = winreg.QueryValueEx(subkey, "")
                            if kind not in (winreg.REG_SZ, winreg.REG_EXPAND_SZ) or not isinstance(value, str):
                                continue
                            app = _windows_executable(entry[:-4], value)
                            if app and PureWindowsPath(app.path).name.casefold() == entry.casefold():
                                yield app
                        except OSError:
                            continue
            except OSError:
                continue


def _windows_apps() -> Iterator[InstalledApp]:
    root = _win_path(os.environ.get("SystemRoot", ""))
    if root:
        for binary, label in _WINDOWS_BUILTINS.items():
            directory = root if binary == "explorer.exe" else root / "System32"
            app = _windows_executable(label, str(directory / binary))
            if app:
                yield app
    for source in (_start_menu_apps, _registry_apps):
        try:
            yield from source()
        except Exception:
            # One unavailable COM/registry source must not erase other results.
            continue


def discover_apps() -> tuple[InstalledApp, ...]:
    """Return installed application metadata. Run on a worker thread and reuse per session."""
    if sys.platform == "darwin":
        return tuple(_mac_apps())
    if sys.platform != "win32":
        return ()
    unique = {}
    for app in _windows_apps():
        key = PureWindowsPath(app.path)
        if key in unique:
            first = unique[key]
            labels = tuple(dict.fromkeys((*first.aliases, app.name, *app.aliases)))
            unique[key] = replace(first, aliases=labels)
        else:
            unique[key] = app
    return tuple(unique.values())


def _matches_process(app: InstalledApp, path: str, bundle_id: str) -> bool:
    if sys.platform == "darwin":
        return bool(app.bundle_id and bundle_id == app.bundle_id and app.path == path)
    if sys.platform != "win32" or not path or app.bundle_id:
        return False
    image = PureWindowsPath(path)
    expected = PureWindowsPath(app.path)
    if not image.is_absolute() or not expected.is_absolute():
        return False
    if image == expected:
        return True
    label = _WINDOWS_BUILTINS.get(expected.name.casefold())
    return bool(
        label and controls._system_app(expected, label.casefold()) and controls._system_app(image, label.casefold())
    )


def _process(pid: int) -> tuple[str, str]:
    if sys.platform == "darwin":
        from AppKit import NSRunningApplication

        app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        if app and app.bundleURL() and app.bundleIdentifier():
            return str(app.bundleURL().path()), str(app.bundleIdentifier())
    elif sys.platform == "win32":
        image = controls._process_image(pid)
        if image:
            return str(image), ""
    return "", ""


def app_for_pid(pid: int, apps: Sequence[InstalledApp]) -> InstalledApp | None:
    """Bind a live process to exactly one installation, independent of window titles."""
    if type(pid) is not int or not 0 < pid <= 0xffffffff:
        return None
    try:
        path, bundle_id = _process(pid)
        matches = [app for app in apps if _matches_process(app, path, bundle_id)]
        return matches[0] if len(matches) == 1 else None
    except Exception:
        return None


def app_focused(focus: Any, app: InstalledApp) -> bool:
    """Verify an immediate focus observation against the full installation identity."""
    if not isinstance(app, InstalledApp) or getattr(focus, "secure", True) is not False:
        return False
    return bool(getattr(focus, "window", None)) and app_for_pid(getattr(focus, "pid", 0), (app,)) is app


def _normal(label: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", label).casefold().split())


def _label_key(label: str) -> str:
    value = _normal(label)
    if not _safe_label(value):
        return ""
    value = re.sub(r"\.(?:app|exe)$", "", value)
    return re.sub(r"[\s_-]", "", value)


def _index(apps: Sequence[InstalledApp]) -> dict[str, InstalledApp | None]:
    result = {}
    for app in apps:
        for name in (app.name, *app.aliases):
            if not _safe_label(name):
                continue
            key = _label_key(name)
            if key:
                result[key] = app if result.get(key, app) == app else None
    return result


def resolve_app(name: str, apps: Sequence[InstalledApp]) -> InstalledApp | None:
    """Resolve only a complete, unique local name or alias, never a fuzzy prefix."""
    if not isinstance(name, str) or len(name) > 128 or not _safe_label(name.strip()):
        return None
    return _index(apps).get(_label_key(name))


def spoken_catalog(apps: Sequence[InstalledApp]) -> tuple[set[str], dict[str, str]]:
    """All occupied names, plus unique registered aliases suitable for a second speech reading.

    Discovered metadata can rule a correction out, but cannot introduce a new speech target.
    Names from the machine never go to a language model or a decoder prompt.
    """
    occupied = _index(apps)
    allowed = {}
    for app in apps:
        if app.bundle_id:
            product = _MAC_PRODUCTS.get(app.bundle_id.casefold())
        else:
            product = _WIN_PRODUCTS.get(PureWindowsPath(app.path).name.casefold())
        if not product or app.family in {"terminal", "browser", "vscode", "finder"}:
            continue
        for label in product[1].split("|"):
            key = _label_key(label)
            if occupied.get(key) == app and re.fullmatch(r"[A-Za-z ]{5,32}|[\u3400-\u9fff]{2,8}", label):
                allowed.setdefault(key, label)
    return set(occupied), allowed


def uses_system_launcher(name: str, apps: Sequence[InstalledApp]) -> bool:
    """Allow the fixed Windows system launcher when the Start menu is incomplete."""
    return sys.platform == "win32" and name in _WINDOWS_BUILTINS.values() and _label_key(name) not in _index(apps)


# Platform-specific defaults. These are complete single chords in the worker's
# key vocabulary. Speech can choose a named action but cannot supply any keys.
_JETBRAINS_MAC = {
    "palette": "cmd+shift+a", "quick_open": "cmd+shift+o", "class": "cmd+o", "symbol": "cmd+option+o",
    "definition": "cmd+b", "implementation": "cmd+option+b", "references": "option+f7", "line": "cmd+l",
    "project": "cmd+1", "outline": "cmd+f12", "recent": "cmd+e", "terminal": "option+f12",
    "back": "cmd+[", "forward": "cmd+]", "settings": "cmd+,", "format": "cmd+option+l",
    "comment": "cmd+/", "breakpoint": "cmd+f8", "build": "cmd+f9", "run": "control+r", "debug": "control+d",
}
_JETBRAINS_WIN = {
    "palette": "control+shift+a", "quick_open": "control+shift+n", "class": "control+n",
    "symbol": "control+option+shift+n", "definition": "control+b", "implementation": "control+option+b",
    "references": "option+f7", "line": "control+g", "project": "option+1", "outline": "control+f12",
    "recent": "control+e", "terminal": "option+f12", "back": "control+option+left",
    "forward": "control+option+right", "settings": "control+option+s", "format": "control+option+l",
    "comment": "control+/", "breakpoint": "control+f8", "build": "control+f9", "run": "shift+f10", "debug": "shift+f9",
}
_XCODE = {
    "quick_open": "cmd+shift+o", "definition": "control+cmd+j", "line": "cmd+l", "project": "cmd+1",
    "back": "control+cmd+left", "forward": "control+cmd+right", "settings": "cmd+,",
    "comment": "cmd+/", "breakpoint": "cmd+\\", "build": "cmd+b", "run": "cmd+r", "debug": "cmd+r",
}
_VISUAL_STUDIO = {
    "definition": "f12", "references": "shift+f12", "line": "control+g", "project": "control+option+l",
    "comment": "control+/", "breakpoint": "f9", "build": "control+shift+b", "run": "control+f5", "debug": "f5",
}
_FINDER_KEYS = {
    "find": "cmd+f", "new_window": "cmd+n", "new_tab": "cmd+t", "go_folder": "cmd+shift+g",
    "back": "cmd+[", "forward": "cmd+]", "up": "cmd+up", "downloads": "cmd+option+l",
    "desktop": "cmd+shift+d", "applications": "cmd+shift+a", "home": "cmd+shift+h",
    "documents": "cmd+shift+o", "utilities": "cmd+shift+u", "settings": "cmd+,",
}
_EXPLORER_KEYS = {
    "find": "control+f", "new_window": "control+n", "back": "option+left", "forward": "option+right",
    "up": "option+up", "go_folder": "control+l",
}
_TERMINAL_MAC = {
    "find": "cmd+f", "new_tab": "cmd+t", "new_window": "cmd+n", "settings": "cmd+,",
}
_TERMINAL_WIN = {
    "find": "control+shift+f", "new_tab": "control+shift+t", "new_window": "control+shift+n",
    "palette": "control+shift+p", "settings": "control+,",
}


def _bindings(family: str, mac: bool) -> dict[str, str]:
    modifier = "cmd" if mac else "control"
    find = {"find": modifier + "+f"}
    search = {**find, "find_files": modifier + "+shift+f"}
    if family in {"android", "deveco", "jetbrains"}:
        return {**search, **(_JETBRAINS_MAC if mac else _JETBRAINS_WIN)}
    if family == "cursor":
        return {
            **search, "palette": modifier + "+shift+p", "quick_open": modifier + "+p",
            "symbol": modifier + "+shift+o", "definition": "f12", "references": "shift+f12", "line": "control+g",
            "project": modifier + "+shift+e", "extensions": modifier + "+shift+x", "settings": modifier + "+,",
            "format": "shift+option+f", "comment": modifier + "+/", "breakpoint": "f9",
            "build": modifier + "+shift+b", "run": "control+f5", "debug": "f5",
        }
    if family == "xcode" and mac:
        return {**search, **_XCODE}
    if family == "visualstudio" and not mac:
        return {**search, **_VISUAL_STUDIO}
    if family == "sublime":
        return {**search, "palette": modifier + "+shift+p", "quick_open": modifier + "+p", "build": modifier + "+b"}
    if family == "finder" and mac:
        return _FINDER_KEYS
    if family == "explorer" and not mac:
        return _EXPLORER_KEYS
    if family == "terminal":
        return _TERMINAL_MAC if mac else _TERMINAL_WIN
    if family == "notes" and mac:
        return {**find, "new_note": "cmd+n", "find_notes": "cmd+option+f"}
    if family in {"text", "office"}:
        dialogs = {"print_preview": modifier + "+p"} if family == "office" else {}
        return {**find, **dialogs, "new_document": modifier + "+n", "open_dialog": modifier + "+o"}
    if family == "preview" and mac:
        return {**find, "open_dialog": "cmd+o", "zoom_in": "cmd+=", "zoom_out": "cmd+-"}
    return {}


# Short noun phrases may be prefixed by "open/show". Executable verbs never
# receive these prefixes, so opening the Run panel cannot execute a program.
_PANELS = {
    "palette": "命令面板|命令菜单|操作面板|查找操作|查找动作|command palette|find action|action search",
    "quick_open": "快速打开|快速打开文件|查找文件|跳转到文件|quick open|open quickly|go to file|find file",
    "class": "查找类|跳转到类|go to class|find class",
    "symbol": "查找符号|跳转到符号|go to symbol|find symbol",
    "line": "转到行|跳到行|跳转到行|跳转行号|跳转到指定行|go to line|jump to line",
    "project": "项目视图|项目面板|项目导航器|项目树|项目窗口|解决方案资源管理器|资源管理器|文件树|"
               "project view|project panel|project navigator|project tree|project tool window|solution explorer|file tree",
    "outline": "文件结构|代码结构|大纲|file structure|outline",
    "recent": "最近文件|最近的文件|recent files",
    "terminal": "集成终端|终端面板|内置终端|终端窗口|终端|terminal|integrated terminal|terminal panel",
    "extensions": "扩展面板|扩展视图|插件面板|扩展商店|extensions|extensions view",
    "settings": "设置|偏好设置|首选项|设置面板|settings|preferences",
    "find": "查找|搜索|查找框|搜索框|查找面板|查找栏|文内查找|文件内查找|find|search|find bar|search box|find in file",
    "find_files": "全局搜索|全局查找|在文件中查找|项目中查找|项目内搜索|查找所有文件|"
                  "find in files|find in path|global search|search in files|search project",
    "find_notes": "搜索所有备忘录|查找备忘录|搜索备忘录|search notes|search all notes",
    "go_folder": "前往文件夹|转到文件夹|go to folder",
    "downloads": "下载目录|下载文件夹|下载|downloads|downloads folder",
    "desktop": "桌面|桌面目录|desktop|desktop folder",
    "applications": "应用程序|应用程序文件夹|applications|applications folder",
    "home": "个人目录|主目录|个人文件夹|home folder|home directory",
    "documents": "文稿|文稿目录|文稿文件夹|documents|documents folder",
    "utilities": "实用工具|实用工具文件夹|utilities|utilities folder",
    "open_dialog": "打开文件对话框|文件选择框|文件选择器|open file dialog|file picker",
    "print_preview": "打印预览|打印对话框|print preview|print dialog",
}
_VERBS = {
    "definition": "转到定义|跳转到定义|跳到定义|查看定义|跳转到声明|go to definition|jump to definition|go to declaration",
    "implementation": "转到实现|跳转到实现|查看实现|go to implementation|jump to implementation",
    "references": "查找引用|查找所有引用|查找用法|查看引用|find usages|find references|find all references",
    "back": "后退|返回上一处|返回上一页|go back|navigate back|back",
    "forward": "前进|前往下一处|go forward|navigate forward|forward",
    "up": "上一级|返回上一级|返回上级目录|向上一级|go up|go up one level|parent folder",
    "format": "格式化代码|格式化当前代码|格式化文档|格式化当前文件|格式化当前文档|重新格式化代码|把代码格式化|"
              "format code|reformat code|format document|format current file|format the document",
    "comment": "切换行注释|切换代码注释|toggle line comment|toggle comment",
    "breakpoint": "切换断点|切换行断点|toggle breakpoint|toggle line breakpoint",
    "build": "构建|编译|构建项目|编译项目|构建工程|构建当前项目|编译当前项目|构建当前工程|"
             "build|build project|build the project|build current project|compile project|build solution",
    "run": "运行|运行项目|运行程序|运行应用|运行当前项目|运行这个项目|运行当前程序|运行当前应用|"
           "run|run project|run the project|run current project|run app|run the app|run it",
    "debug": "调试|开始调试|启动调试|调试项目|调试应用|调试当前项目|调试当前应用|"
             "debug|start debugging|debug project|debug the project|debug app",
    "new_tab": "新建标签页|新建一个标签页|新建标签|打开新标签页|新开标签页|new tab|open a new tab|open new tab",
    "new_window": "新建窗口|新建一个窗口|打开新窗口|新开窗口|new window|open a new window|open new window",
    "new_document": "新建文档|新建空白文档|新建一个文档|新建一份文档|新建文件|新建空白文件|new document|new file|create a new document",
    "new_note": "新建备忘录|新建一条备忘录|新建笔记|新建一个笔记|new note|create a new note",
    "zoom_in": "放大|放大预览|zoom in",
    "zoom_out": "缩小|缩小预览|zoom out",
}
_SENSITIVE = {"build", "run", "debug"}
_FOCUSED = _SENSITIVE | {
    "format", "comment", "breakpoint", "new_document", "new_note", "new_tab", "new_window", "print_preview",
}
_COMMANDS = {alias: command for table in (_PANELS, _VERBS) for command, words in table.items() for alias in words.split("|")}
_MODIFIERS = {"cmd", "control", "shift", "option", "fn"}
_KEY_ALIASES = {
    "command": "cmd", "meta": "cmd", "super": "cmd", "win": "cmd", "⌘": "cmd",
    "ctrl": "control", "ctl": "control", "⌃": "control", "⇧": "shift", "alt": "option", "opt": "option", "⌥": "option",
    "rightcmd": "cmd", "rightwin": "cmd", "rightoption": "option", "rightalt": "option",
    "rightctrl": "control", "rightcontrol": "control", "rightshift": "shift",
}
_KEYMAPS = {
    (family, mac): _bindings(family, mac)
    for family, identifiers, binaries, _ in _PRODUCTS
    for mac, available in ((True, identifiers), (False, binaries)) if available
}


def _execution_keys(family: str, mac: bool, bindings: dict[str, str]) -> set[frozenset[str]]:
    chords = {keys for command, keys in bindings.items() if command in _SENSITIVE}
    if family in {"android", "deveco", "jetbrains"}:
        # Rerun, run/debug context, compile and resume can also execute code.
        # They need the same gate even though speech never selects them.
        chords.update({"f9", "shift+option+r", "option+f9"})
        if mac:
            chords.update({
                "cmd+r", "control+shift+r", "control+shift+d", "cmd+shift+f9",
                "cmd+option+r", "control+cmd+r", "cmd+option+f9",
            })
        else:
            chords.update({"control+f5", "control+shift+f9", "control+shift+f10", "control+option+f9"})
    return {frozenset(keys.split("+")) for keys in chords}


_EXECUTION = {
    (family, mac): _execution_keys(family, mac, bindings)
    for (family, mac), bindings in _KEYMAPS.items()
}
_EXECUTION_ALL = frozenset().union(*_EXECUTION.values())


def _effective_chords(keys: Sequence[str]) -> Iterator[frozenset[str]]:
    # The executor applies all modifiers to EACH main key in a press command.
    # A second main key cannot turn a run or build into an unrelated chord.
    normalized = set()
    for raw in keys:
        key = raw.casefold()
        normalized.add(_KEY_ALIASES.get(key, key))
    modifiers = frozenset(normalized.intersection(_MODIFIERS))
    for key in normalized - _MODIFIERS:
        yield modifiers | {key}


def may_execute(keys: Sequence[str]) -> bool:
    """Test for execution chords across known IDEs without querying the desktop."""
    return any(chord in _EXECUTION_ALL for chord in _effective_chords(keys))


def is_execution_shortcut(app: InstalledApp | None, keys: Sequence[str]) -> bool:
    """Check every effective chord against the verified application's default keymap."""
    if not app:
        return False
    known = _EXECUTION.get((app.family, bool(app.bundle_id)))
    return bool(known and any(chord in known for chord in _effective_chords(keys)))


# Match complete clauses, not substrings inside dictation, questions or code.
_POLITE = re.compile(r"^(?:请(?:你)?|帮我|给我|麻烦(?:你)?|先|please\b)\s*")
_OPEN = re.compile(
    r"^(?:(?:打开|启动|切换到|切到|切回|回到|返回到|进入|调出)(?:一下)?|(?:open|launch|start|switch to|activate) (?:the )?)\s*"
)
_IN = re.compile(r"^(?:在|用|使用|通过|(?:in|using|with) )\s*")
_CURRENT = re.compile(
    r"^在(?:里(?:面|边)|这里|这儿|(?:这个|当前的?|本)(?:应用(?:程序)?|软件|窗口|"
    r"(?P<project>工程|项目)|(?P<document>文档|文稿|文件))(?:里(?:面)?|内|中|上))\s*"
)
_PANEL_PREFIX = re.compile(r"^(?:(?:打开|调出|显示|展开|查看)(?:一下)?|(?:open|show|display) (?:the )?)\s*")
_LOCATION = re.compile(r"^(?:(?:里(?:面)?|中|上|内)(?:的)?|的|['’]s )\s*")
_JOIN = re.compile(r"(?:\s*(?:[,。]|然后|接着|再|接下来|下一步|并且?|随后|\b(?:then|and|next)\b)\s*)+")
_RESERVED = {"browser", "vscode"}


def _polite(text: str) -> str:
    for _ in range(3):
        text = _POLITE.sub("", text, count=1)
    return text.strip()


def _command(text: str) -> str:
    text = editor.command_phrase(_polite(text).removesuffix("一下").strip())
    if text in _COMMANDS:
        return _COMMANDS[text]
    if re.fullmatch(r"(?:新建|创建)(?:一?[个份])?空白的?文档", text):
        return "new_document"
    if re.fullmatch(r"(?:把|将)?(?:打印预览|打印对话框)(?:调出来|调出|打开|显示出来)", text):
        return "print_preview"
    name = _PANEL_PREFIX.sub("", text, count=1)
    command = _COMMANDS.get(name, "")
    return command if command in _PANELS else ""


def _shortcut(app: InstalledApp | None, command: str) -> AppAction | None:
    if not app or not command:
        return None
    chord = _KEYMAPS.get((app.family, bool(app.bundle_id)), {}).get(command)
    if not chord:
        return None
    return AppAction(app, command, tuple(chord.split("+")), command in _SENSITIVE, command in _FOCUSED)


def _targeted(text: str, names: dict[str, InstalledApp | None]) -> AppAction | None:
    # Check possible name boundaries in a bounded clause. Do not interpolate
    # installed names into a regular expression or choose the first prefix.
    options = set()
    opening = _OPEN.match(text)
    body = _OPEN.sub("", text, count=1) if opening else _IN.sub("", text, count=1)
    for position in range(1, min(129, len(body))):
        pair = body[position - 1:position + 1]
        if pair.isascii() and pair.isalnum():
            continue
        app = names.get(_label_key(body[:position]))
        if not app or app.family in _RESERVED:
            continue
        suffix = body[position:].lstrip()
        command = _command(_LOCATION.sub("", suffix, count=1))
        if opening and command not in _PANELS:
            continue
        action = _shortcut(app, command)
        if action:
            options.add(action)
    for suffix in (" in ", " with "):
        head, sep, tail = text.rpartition(suffix)
        if sep:
            action = _shortcut(names.get(_label_key(tail)), _command(head))
            if action:
                options.add(action)
    return next(iter(options)) if len(options) == 1 else None


def _clause(
    text: str, names: dict[str, InstalledApp | None], foreground: InstalledApp | None, *, prefer_panel: bool,
) -> AppAction | None:
    text = _polite(text)
    current = _CURRENT.match(text)
    if current:
        # A relative request can act on this app's known controls, never activate another app.
        if not foreground or foreground.family in _RESERVED:
            return None
        if current["project"] and "build" not in _KEYMAPS.get((foreground.family, bool(foreground.bundle_id)), {}):
            return None
        if current["document"] and foreground.family not in {"office", "text"}:
            return None
        return _shortcut(foreground, _command(text[current.end():]))
    action = _shortcut(foreground, _command(text))
    if action and prefer_panel:
        return action
    opening = _OPEN.match(text)
    if opening:
        if visual_target(text[opening.end():]):
            return None
        key = _label_key(text[opening.end():])
        if key not in names and text.startswith(("打开", "启动")):
            key = re.sub(r"^(?:一个|个)", "", key, count=1)
        if key not in names:
            key = re.sub(r"(?:客户端|应用程序|软件|应用)$", "", key)
        if key in names:
            app = names[key]
            if not app or app.family in _RESERVED:
                return None
            return AppAction(app, "open")
        # Both names in a bilingual label must independently identify the same installed app.
        pair = re.fullmatch(r"([\u3400-\u9fff]{2,48}) *([a-z][a-z0-9 .-]{1,72})", text[opening.end():])
        if pair:
            app = names.get(_label_key(pair[1]))
            if app and app.family not in _RESERVED and app == names.get(_label_key(pair[2])):
                return AppAction(app, "open")
    return action or _targeted(text, names)


def plan_app(
    text: str, apps: Sequence[InstalledApp], *, foreground: InstalledApp | None = None,
) -> list[AppAction]:
    """Plan fully understood native actions, or defer the entire request.

    Args:
        text: A complete speech segment.
        apps: The installation snapshot for this session.
        foreground: A current, verified installed application if available.

    Returns:
        Fixed operations. The caller must check focus and confirm sensitive
        actions before dispatch. Unsupported or ambiguous speech returns [].
    """
    if not isinstance(text, str) or not text or len(text) > 320:
        return []
    if re.search(r'[\x00-\x1f\\/:?？;；"“”]', text) or editor.mentions_vscode(text):
        return []
    text = _normal(text).rstrip("。.!").strip()
    text = re.sub(r"^(?:再|next\b)[, ]*", "", continuation(_polite(text)), count=1)
    parts = _JOIN.split(text)
    if len(parts) > 5 or not all(parts):
        return []
    names = _index(apps)
    current = foreground if foreground in apps else None
    prefer_panel = False
    if len(parts) > 1 and _IN.match(_polite(parts[0])):
        target = _IN.sub("", _polite(parts[0]), count=1)
        name = re.sub(r"(?:里面|内|中|里|上)$", "", target).strip()
        context = names.get(_label_key(name))
        if context and context.family not in _RESERVED:
            current = context
            prefer_panel = True
            parts.pop(0)
    result = []
    for part in parts:
        action = _clause(part, names, current, prefer_panel=prefer_panel)
        if not action:
            return []
        result.append(action)
        current = action.app
        prefer_panel = True
    # A single, explicit launch followed by a blank text document needs
    # only the freshly verified editor window, never a preselected project.
    if (len(result) == 2 and result[0].command == "open" and result[1].command == "new_document"
            and result[0].app == result[1].app and result[0].app.family == "text"):
        result[1] = replace(result[1], requires_focus=False)
    return result
