# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Read a requested target on the active desktop. No AX tree or title leaves this module."""

from __future__ import annotations

import ctypes
import math
import os
import re
import sys
import time
import unicodedata
from collections import deque
from ctypes import wintypes
from pathlib import Path, PureWindowsPath
from typing import Any, Callable

if __package__:
    from .jiuwendive_vision import label_centers
else:
    from jiuwendive_vision import label_centers

_Point = tuple[float, float]
_FieldMatch = Callable[[tuple[Any, ...], str], bool]
_AX_BUTTONS = {"AXButton", "AXRadioButton", "AXCheckBox", "AXMenuButton", "AXPopUpButton", "AXLink", "AXTab"}
_AX_FIELDS = {"AXTextField", "AXTextArea", "AXComboBox", "AXSearchField"}
_UIA_BUTTONS = {50000, 50002, 50005, 50011, 50013, 50019, 50031}


def _ax(node: Any, key: str) -> Any:
    import ApplicationServices as ax

    error, value = ax.AXUIElementCopyAttributeValue(node, key, None)
    if error and error not in (ax.kAXErrorAttributeUnsupported, ax.kAXErrorNoValue):
        # Missing optional metadata is normal. A lost or unresponsive element
        # must invalidate the entire check, including unique-label searches.
        raise OSError("control unavailable")
    return None if error else value


def _same_ax(left: Any, right: Any) -> bool:
    if left is None or right is None:
        return False
    if left is right:
        return True
    from CoreFoundation import CFEqual

    return bool(CFEqual(left, right))


def _form(label: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", label).casefold().split())


_REGIONS = {
    (-1, -1): ("左上角", "左上方", "左上", "top left", "top-left", "upper left", "upper-left"),
    (1, -1): ("右上角", "右上方", "右上", "top right", "top-right", "upper right", "upper-right"),
    (-1, 1): ("左下角", "左下方", "左下", "bottom left", "bottom-left", "lower left", "lower-left"),
    (1, 1): ("右下角", "右下方", "右下", "bottom right", "bottom-right", "lower right", "lower-right"),
    (-1, 0): (
        "左侧栏", "左边栏", "左侧", "左边", "左方", "left sidebar", "left side", "left-hand side", "left hand side", "left",
    ),
    (1, 0): (
        "右侧栏", "右边栏", "右侧", "右边", "右方", "right sidebar", "right side", "right-hand side", "right hand side", "right",
    ),
    (0, -1): ("上面", "上方", "顶部", "最上面", "顶端", "top", "upper"),
    (0, 1): ("下面", "下方", "底部", "最下面", "底端", "bottom", "lower"),
}


def _positioned_name(spoken: str) -> tuple[str, tuple[int, int] | None]:
    """Split a spoken region from a literal label for both accessibility and OCR matching."""
    value = _form(spoken)
    region = None
    suffix = re.fullmatch(r"""(.+(?: button|["'”’」])) (?:in|on|at) (?:the )?([a-z -]{3,32})""", value)
    if suffix:
        position = suffix[2].removesuffix(" corner")
        region = next((side for side, words in _REGIONS.items() if position in words), None)
        if not region:
            return "", None
        value = suffix[1]
    # Longest phrases precede their shorter prefixes. A bare position and a
    # second location are both insufficient to identify one named control.
    for _ in range(2):
        match = next((
            (side, word) for side, words in _REGIONS.items() for word in words
            if value == word or value.startswith(word + (" " if word.isascii() else ""))
        ), None)
        if not match:
            break
        if region:
            return "", None
        region, word = match
        value = value[len(word):].lstrip()
        if word.isascii():
            value = re.sub(r"^corner(?: |$)", "", value)
        else:
            value = value.removeprefix("的").lstrip()
            value = re.sub(r"^(?:那个|这个)?(?:列表|导航栏|工具栏|菜单)(?:里面|里|中|内|上)的? *", "", value)
            if word.endswith("栏"):
                value = re.sub(r"^(?:里面|里|中|内|上)的 *", "", value)
            value = re.sub(r"^(?:那个|这个) *", "", value)
    label = re.sub(r"(?:的?按钮| button)$", "", value).strip()
    pairs = {'"': '"', "'": "'", "“": "”", "‘": "’", "「": "」"}
    if label and label[0] in pairs:
        end = pairs[label[0]]
        if len(label) < 3 or not label.endswith(end) or end in label[1:-1]:
            return "", None
        return label[1:-1].strip(), region
    if not label or re.search(r'["“”‘’「」]', label) or label in {"那个", "这个", "按钮", "button", "corner"}:
        return "", None
    digit = re.fullmatch(r"数字 *([零一二三四五六七八九0-9])", label)
    if digit:
        # Keep quoted labels and multi-digit strings literal. This applies
        # only when the speaker explicitly asks for a single digit.
        label = digit[1].translate(str.maketrans("零一二三四五六七八九", "0123456789"))
    return label, region


def _in_region(
    center: _Point, region: tuple[int, int], bounds: tuple[float, float, float, float] | None,
) -> bool:
    if not bounds or not all(math.isfinite(v) for v in (*center, *bounds)):
        return False
    x, y = center
    left, top, right, bottom = bounds
    if not (left <= x < right and top <= y < bottom):
        return False
    for axis, start, end, pos in zip(region, (left, top), (right, bottom), center):
        # Do not guess a side when a control is very close to the center line.
        if axis and (pos - (start + end) / 2) * axis < (end - start) * 0.045:
            return False
    return True


def _ax_bounds(node: Any) -> tuple[float, float, float, float] | None:
    import ApplicationServices as ax

    p, s = _ax(node, "AXPosition"), _ax(node, "AXSize")
    if p is None or s is None:
        return None
    ok, origin = ax.AXValueGetValue(p, ax.kAXValueCGPointType, None)
    sized, size = ax.AXValueGetValue(s, ax.kAXValueCGSizeType, None)
    if not ok or not sized or min(size.width, size.height) <= 0:
        return None
    return origin.x, origin.y, origin.x + size.width, origin.y + size.height


class ControlTreeLimit(Exception):
    """A bounded walk could not cover the visible AX tree in time."""


def _mac_button(
    window: Any, label: str, stopped: Callable[[], bool], region: tuple[int, int] | None = None,
) -> _Point | None:
    import ApplicationServices as ax

    if window is None or isinstance(window, int):
        return None
    queue = deque([window])
    button = None
    center = None
    deadline = time.monotonic() + 0.28
    area = _ax_bounds(window) if region else None
    if region and not area:
        return None
    for _ in range(300):
        if not queue:
            break
        if stopped():
            return None
        if time.monotonic() > deadline:
            raise ControlTreeLimit
        node = queue.popleft()
        role = _ax(node, "AXRole")
        if role in _AX_FIELDS or role in {"AXSecureTextField", "AXStaticText"} or _ax(node, "AXProtectedContent"):
            continue
        if role not in _AX_BUTTONS:
            children = _ax(node, "AXVisibleChildren")
            if children is None:
                children = _ax(node, "AXChildren")
            if children:
                if len(queue) + len(children) > 300:
                    raise ControlTreeLimit
                queue.extend(children)
            continue
        if not _ax(node, "AXEnabled") or _ax(node, "AXHidden"):
            continue
        if any(_form(str(_ax(node, key) or "")) == label for key in ("AXTitle", "AXDescription")):
            bounds = _ax_bounds(node)
            if not bounds or not all(math.isfinite(v) for v in bounds):
                return None
            point = ((bounds[0] + bounds[2]) / 2, (bounds[1] + bounds[3]) / 2)
            if region and not _in_region(point, region, area):
                continue
            if button is not None:
                return None
            button, center = node, point
    if queue or time.monotonic() > deadline:
        raise ControlTreeLimit
    if button is None or center is None or stopped():
        return None
    if stopped() or not all(math.isfinite(n) for n in center):
        return None
    err, hit = ax.AXUIElementCopyElementAtPosition(ax.AXUIElementCreateSystemWide(), *center, None)
    if err or hit is None:
        return None
    if _same_ax(hit, button):
        return center
    # A button's own text or icon may be exposed as a separate, passive child.
    if _ax(hit, "AXRole") in {"AXStaticText", "AXImage"} and _same_ax(_ax(hit, "AXParent"), button):
        return center
    return None


def _native_point(x: int, y: int) -> Any:
    # comtypes may generate its own POINT class. The COM method takes it by value.
    try:
        from comtypes.gen import UIAutomationClient
    except ImportError:
        return wintypes.POINT(x, y)
    point = getattr(UIAutomationClient, "tagPOINT", None) or getattr(UIAutomationClient, "POINT", wintypes.POINT)
    return point(x, y)


def _windows_button(
    automation: Any, focus: Any, label: str, stopped: Callable[[], bool], region: tuple[int, int] | None = None,
    *, selected_tab: bool = False,
) -> _Point | None:
    root = automation.ElementFromHandle(focus.window)
    if root.CurrentProcessId != focus.pid or stopped():
        return None
    # Search by accessible name. Never enumerate the text of all descendant elements.
    if label.lower() != label.upper():
        match = automation.CreatePropertyConditionEx(30005, label, 1)  # Ignore case, never match substrings.
    else:
        match = automation.CreatePropertyCondition(30005, label)
    items = root.FindAll(4, match)
    if items.Length > 32:
        return None
    button = None
    point = None
    if region:
        area = root.CurrentBoundingRectangle
        bounds = (area.left, area.top, area.right, area.bottom)
    for index in range(items.Length):
        if stopped():
            return None
        item = items.GetElement(index)
        if item.CurrentProcessId != focus.pid or item.CurrentIsPassword or item.CurrentIsOffscreen:
            continue
        if not item.CurrentIsEnabled or item.CurrentControlType not in _UIA_BUTTONS:
            continue
        if selected_tab and (
            item.CurrentControlType != 50019 or item.GetCurrentPropertyValue(30079) is not True
            or unicodedata.normalize("NFC", item.CurrentName) != label
        ):
            # SelectionItem.IsSelected must actually be supported. Do not use
            # the same-named file row in the explorer or a background tab.
            continue
        if _form(item.CurrentName) != _form(label):
            return None
        rect = item.CurrentBoundingRectangle
        if rect.right <= rect.left or rect.bottom <= rect.top:
            return None
        candidate = ((rect.left + rect.right) // 2, (rect.top + rect.bottom) // 2)
        if region and not _in_region(candidate, region, bounds):
            continue
        if button is not None:
            return None
        button, point = item, candidate
    if button is None or point is None or stopped():
        return None
    hit = automation.ElementFromPoint(_native_point(*point))
    if not hit:
        return None
    if automation.CompareElements(hit, button):
        return point
    if hit.CurrentProcessId == focus.pid and hit.CurrentControlType in (50006, 50020) and not hit.CurrentIsPassword:
        parent = automation.ControlViewWalker.GetParentElement(hit)
        if parent and automation.CompareElements(parent, button):
            return point
    return None


def _mac_editor_tab(window: Any, name: str, stopped: Callable[[], bool]) -> _Point | None:
    """Locate only the selected tab of an already verified VS Code document."""
    import ApplicationServices as ax

    if isinstance(window, int):
        return None
    target = None
    pending = deque([window])
    deadline = time.monotonic() + 0.24
    # Do not traverse file lists, editors, web page text or terminal contents.
    containers = {"AXWindow", "AXGroup", "AXSplitGroup", "AXScrollArea", "AXWebArea", "AXTabGroup"}
    budget = 320
    while pending:
        budget -= 1
        if budget < 0 or stopped() or time.monotonic() > deadline:
            return None
        node = pending.popleft()
        role = _ax(node, "AXRole")
        if role not in containers or _ax(node, "AXProtectedContent") or _ax(node, "AXHidden"):
            continue
        if role != "AXTabGroup":
            children = _ax(node, "AXVisibleChildren")
            if children is None:
                children = _ax(node, "AXChildren")
            if children:
                if len(pending) + len(children) > budget:
                    return None
                pending.extend(children)
            continue
        tabs = _ax(node, "AXTabs") or _ax(node, "AXChildren") or ()
        if len(tabs) > 80:
            return None
        for tab in tabs:
            if stopped() or time.monotonic() > deadline:
                return None
            if _ax(tab, "AXRole") not in {"AXRadioButton", "AXTab"} or _ax(tab, "AXHidden"):
                continue
            if not _ax(tab, "AXEnabled") or _ax(tab, "AXProtectedContent"):
                continue
            if not (_ax(tab, "AXSelected") or _ax(tab, "AXValue") == 1):
                continue
            if not any(unicodedata.normalize("NFC", str(_ax(tab, attr) or "")) == name
                       for attr in ("AXDescription", "AXTitle")):
                continue
            if target is not None:
                return None
            target = tab
    if target is None or stopped():
        return None
    rect = _ax_bounds(target)
    if not rect:
        return None
    left, top, right, bottom = rect
    point = ((left + right) / 2, (top + bottom) / 2)
    if not _in_region(point, (0, 0), _ax_bounds(window)):
        return None
    error, hit = ax.AXUIElementCopyElementAtPosition(ax.AXUIElementCreateSystemWide(), *point, None)
    if error:
        return None
    for _ in range(5):
        if not hit or _ax(hit, "AXProtectedContent") or stopped():
            return None
        if _same_ax(hit, target):
            return point
        if _ax(hit, "AXRole") not in {"AXStaticText", "AXGroup", "AXImage"}:
            return None
        hit = _ax(hit, "AXParent")
    return None


def editor_tab_point(
    focus: Any, filename: str, windows: Callable[[], Any], stopped: Callable[[], bool],
) -> _Point | None:
    """Resolve a unique document tab for a move, never a click or a guessed fallback."""
    if focus.secure or not focus.pid or not focus.window or not filename or stopped():
        return None
    name = unicodedata.normalize("NFC", filename)
    try:
        if sys.platform == "darwin":
            return _mac_editor_tab(focus.window, name, stopped)
        if sys.platform == "win32":
            return _windows_button(windows(), focus, name, stopped, selected_tab=True)
    except Exception:
        return None
    return None


def control_point(
    focus: Any, spoken: str, windows: Callable[[], Any], stopped: Callable[[], bool], report_limit: bool = False,
) -> _Point | None:
    """Require a unique enabled control and hit-test its center. Defer ambiguous matches."""
    label, region = _positioned_name(spoken)
    if focus.secure or not focus.pid or not focus.window or not label or stopped():
        return None
    try:
        if sys.platform == "darwin":
            center = _mac_button(focus.window, label, stopped, region)
        elif sys.platform == "win32":
            center = _windows_button(windows(), focus, label, stopped, region)
        else:
            return None
        if center and all(math.isfinite(number) for number in center) and not stopped():
            return center
    except ControlTreeLimit:
        if report_limit and not stopped():
            raise
    except Exception:
        pass
    return None


def screen_candidates(jpeg: bytes, spoken: str) -> list[_Point]:
    """Locate the requested label locally, without reading an accessibility text value."""
    if sys.platform != "darwin":
        return []
    try:
        label, _ = _positioned_name(spoken)
        return label_centers(jpeg, label)
    except Exception:
        return []


def _button_at(window: Any, point: _Point, label: str) -> Any:
    """Require an exact named, enabled button in the same, unprotected AX hierarchy."""
    import ApplicationServices as ax

    err, node = ax.AXUIElementCopyElementAtPosition(ax.AXUIElementCreateSystemWide(), *point, None)
    if err or node is None:
        return None
    if _ax(node, "AXRole") in {"AXStaticText", "AXImage"}:
        if _ax(node, "AXProtectedContent") or _ax(node, "AXHidden"):
            return None
        node = _ax(node, "AXParent")
    if node is None or _ax(node, "AXRole") not in _AX_BUTTONS or not _ax(node, "AXEnabled"):
        return None
    button = node
    for _ in range(32):
        if node is None or _ax(node, "AXProtectedContent") or _ax(node, "AXHidden"):
            return None
        role = _ax(node, "AXRole")
        if role in _AX_FIELDS or role == "AXSecureTextField":
            return None
        if role == "AXWindow":
            if not _same_ax(node, window):
                return None
            break
        node = _ax(node, "AXParent")
    else:
        return None
    if not any(_form(str(_ax(button, key) or "")) == label for key in ("AXTitle", "AXDescription")):
        return None
    return button if _in_region(point, (0, 0), _ax_bounds(button)) else None


def screen_button(
    focus: Any, spoken: str, points: list[_Point], stopped: Callable[[], bool],
) -> tuple[_Point, Callable[[Any], bool]] | None:
    """An OCR proposal must be unique on screen and pass an independent OS hit test."""
    if sys.platform != "darwin" or not points or len(points) > 32 or stopped():
        return None
    label, region = _positioned_name(spoken)
    if focus.secure or not focus.pid or not focus.window or isinstance(focus.window, int) or not label:
        return None
    try:
        area = _ax_bounds(focus.window)
        matches = [pt for pt in points if _in_region(pt, region or (0, 0), area)]
        if len(matches) != 1:
            return None
        point, = matches
        button = _button_at(focus.window, point, label)
        if button is None or stopped():
            return None
    except Exception:
        return None

    def guard(current: Any) -> bool:
        try:
            if stopped() or current.secure or current.pid != focus.pid or not _same_ax(current.window, focus.window):
                return False
            if not _in_region(point, region or (0, 0), _ax_bounds(current.window)):
                return False
            return _same_ax(button, _button_at(current.window, point, label)) and not stopped()
        except Exception:
            return False

    return point, guard


def focus_at_point(focus: Any, point: _Point, windows: Callable[[], Any]) -> bool:
    """Require a native hit on the focused control, without querying any field value."""
    if focus.secure or not focus.pid or not focus.window or focus.element is None:
        return False
    try:
        if sys.platform == "darwin":
            import ApplicationServices as ax

            error, hit = ax.AXUIElementCopyElementAtPosition(ax.AXUIElementCreateSystemWide(), *point, None)
            if error or hit is None or _ax(hit, "AXProtectedContent"):
                return False
            if not _same_ax(hit, focus.element) and _ax(hit, "AXRole") in {"AXStaticText", "AXImage"}:
                hit = _ax(hit, "AXParent")
            return _same_ax(hit, focus.element) and bool(_ax(hit, "AXFocused"))
        if sys.platform == "win32":
            automation = windows()
            hit = automation.ElementFromPoint(_native_point(round(point[0]), round(point[1])))
            if not hit or hit.CurrentProcessId != focus.pid or hit.CurrentIsPassword:
                return False
            if hit.CurrentControlType in (50006, 50020) and not hit.CurrentHasKeyboardFocus:
                hit = automation.ControlViewWalker.GetParentElement(hit)
            return bool(
                hit and hit.CurrentProcessId == focus.pid and not hit.CurrentIsPassword and hit.CurrentIsEnabled
                and not hit.CurrentIsOffscreen and hit.CurrentHasKeyboardFocus and tuple(hit.GetRuntimeId()) == focus.element
            )
    except Exception:
        return False
    return False


def _mac_handler() -> tuple[str, str]:
    from AppKit import NSURL, NSWorkspace
    from Foundation import NSBundle

    url = NSWorkspace.sharedWorkspace().URLForApplicationToOpenURL_(NSURL.URLWithString_("https://example.org"))
    path = url.path() if url else None
    if not path or not path.startswith("/") or not path.endswith(".app"):
        return "", ""
    bundle = NSBundle.bundleWithURL_(url)
    identifier = bundle.bundleIdentifier() if bundle else None
    return (path, identifier) if identifier else ("", "")


def _association(kind: int) -> str:
    # ASSOCF_IS_PROTOCOL resolves the current user's handler, including policy defaults.
    query = ctypes.WinDLL("shlwapi").AssocQueryStringW
    query.argtypes = [
        wintypes.DWORD, wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR,
        wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD),
    ]
    query.restype = wintypes.LONG
    size = wintypes.DWORD(32768)
    value = ctypes.create_unicode_buffer(size.value)
    return value.value if query(0x1000, kind, "https", None, value, ctypes.byref(size)) == 0 else ""


def _windows_handler() -> tuple[str, PureWindowsPath]:
    executable = PureWindowsPath(_association(2))  # ASSOCSTR_EXECUTABLE
    if not executable.is_absolute() or executable.suffix.casefold() != ".exe":
        return "", executable
    if executable.name.casefold() in {"rundll32.exe", "applicationframehost.exe", "explorer.exe", "openwith.exe"}:
        return "", executable  # A shared proxy is not the browser's identity.
    name = _association(4).strip()  # ASSOCSTR_FRIENDLYAPPNAME
    if not name:
        name = {
            "chrome.exe": "Google Chrome", "msedge.exe": "Microsoft Edge",
            "firefox.exe": "Firefox", "brave.exe": "Brave",
        }.get(executable.name.casefold(), "")
    return name, executable


def _process_image(pid: int) -> PureWindowsPath | None:
    # Do not depend on a particular pywin32 build exporting QueryFullProcessImageName.
    kernel = ctypes.WinDLL("kernel32")
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD),
    ]
    kernel.QueryFullProcessImageNameW.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    handle = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if handle:
        try:
            size = wintypes.DWORD(32768)
            image = ctypes.create_unicode_buffer(size.value)
            if kernel.QueryFullProcessImageNameW(handle, 0, image, ctypes.byref(size)):
                return PureWindowsPath(image.value)
        finally:
            kernel.CloseHandle(handle)
    return None


def default_browser() -> str:
    """Resolve the system HTTPS handler. Leave an unresolved association to the visual planner."""
    try:
        if sys.platform == "darwin":
            path, _ = _mac_handler()
            name = Path(path).stem
        elif sys.platform == "win32":
            name, _ = _windows_handler()
        else:
            return ""
        if re.fullmatch(r'[^\\/:"<>|?*\x00-\x1f]{1,100}', name):
            return name
    except Exception:
        pass
    return ""


def browser_focused(focus: Any, name: str) -> bool:
    """Match the foreground process to the current handler, including its full installation path."""
    if focus.secure or not focus.pid or not focus.window or not name:
        return False
    try:
        if sys.platform == "darwin":
            from AppKit import NSRunningApplication

            path, identifier = _mac_handler()
            if not identifier or Path(path).stem != name:
                return False
            app = NSRunningApplication.runningApplicationWithProcessIdentifier_(focus.pid)
            return bool(
                app and app.bundleIdentifier() == identifier and app.bundleURL() and app.bundleURL().path() == path
            )
        if sys.platform == "win32":
            expected, executable = _windows_handler()
            return expected == name and _process_image(focus.pid) == executable
    except Exception:
        pass
    return False


_SYSTEM_APPS = {
    "notepad": ("notepad.exe", "Microsoft.WindowsNotepad", "notepad.exe"),
    "calculator": ("calc.exe", "Microsoft.WindowsCalculator", "calculatorapp.exe"),
    "paint": ("mspaint.exe", "Microsoft.Paint", "mspaint.exe"),
    "file explorer": ("explorer.exe", "", ""),
}


def _system_app(image: PureWindowsPath, name: str) -> bool:
    """Accept the OS binary or the WindowsApps replacement launched by the corresponding stub."""
    binary, package, packaged_binary = _SYSTEM_APPS[name]
    root = PureWindowsPath(os.environ.get("SystemRoot", r"C:\Windows"))
    if name == "file explorer":
        return image == root / binary
    if image in {root / "System32" / binary, root / "SysWOW64" / binary}:
        return True
    apps = PureWindowsPath(os.environ.get("ProgramFiles", r"C:\Program Files")) / "WindowsApps"
    if not image.is_relative_to(apps) or image.name.casefold() != packaged_binary:
        return False
    folder = image.relative_to(apps).parts[0].casefold()
    return folder.startswith(package.casefold() + "_") and folder.endswith("__8wekyb3d8bbwe")


def _shortcut_target(name: str) -> PureWindowsPath | None:
    """Read one installed Start menu link, without executing or resolving it through the shell."""
    shortcuts = set()
    for key in ("APPDATA", "ProgramData"):
        root = Path(os.environ.get(key, ""))
        if not root.is_absolute():
            continue
        menu = root / "Microsoft" / "Windows" / "Start Menu" / "Programs"
        shortcuts.update(item for item in menu.rglob("*.lnk") if _form(item.stem) == name and item.is_file())
    if not shortcuts:
        return None
    if len(shortcuts) != 1:
        raise ValueError("ambiguous shortcut")
    import pythoncom
    from win32com.shell import shell

    link = pythoncom.CoCreateInstance(shell.CLSID_ShellLink, None, pythoncom.CLSCTX_INPROC_SERVER, shell.IID_IShellLink)
    link.QueryInterface(pythoncom.IID_IPersistFile).Load(str(shortcuts.pop()))
    path, _ = link.GetPath(4)  # SLGP_RAWPATH
    return PureWindowsPath(os.path.expandvars(path))


def _product_matches(image: PureWindowsPath, name: str) -> bool:
    """Check installed product metadata for packaged applications without a Start menu link."""
    import win32api

    roots = [PureWindowsPath(os.environ.get(key, "")) for key in ("ProgramFiles", "ProgramFiles(x86)")]
    roots.append(PureWindowsPath(os.environ.get("LOCALAPPDATA", "")) / "Programs")
    if not any(root.is_absolute() and image.is_relative_to(root) for root in roots):
        return False
    translations = win32api.GetFileVersionInfo(str(image), r"\VarFileInfo\Translation")
    for language, page in (translations or [])[:8]:
        key = rf"\StringFileInfo\{language:04x}{page:04x}"
        for field in ("ProductName", "FileDescription"):
            value = win32api.GetFileVersionInfo(str(image), key + "\\" + field)
            if value and _form(value) == name:
                return True
    return False


def application_focused(focus: Any, name: str) -> bool:
    """Verify the foreground Windows image after launch, without trusting a window title."""
    if sys.platform != "win32" or focus.secure or not focus.pid or not focus.window:
        return False
    label = _form(name).removesuffix(".exe")
    label = {"calc": "calculator", "mspaint": "paint", "explorer": "file explorer"}.get(label, label)
    if not label or not re.fullmatch(r'[^\\/:"<>|?*\x00-\x1f]{1,100}', label):
        return False
    try:
        if label not in _SYSTEM_APPS:
            handler = default_browser()
            if label == _form(handler):
                return browser_focused(focus, handler)
        image = _process_image(focus.pid)
        if not image or not image.is_absolute() or ".." in image.parts or image.suffix.casefold() != ".exe":
            return False
        if label in _SYSTEM_APPS:
            return _system_app(image, label)
        shortcut = _shortcut_target(label)
        return image == shortcut if shortcut is not None else _product_matches(image, label)
    except Exception:
        return False


_ADDRESS_LABELS = {
    "address and search bar", "address and search field", "address and search", "address bar", "location bar",
    "smart search field", "smart search", "search or enter website name", "search or enter address",
    "search or enter web address", "search or type url", "search or type a url",
    "地址和搜索栏", "地址栏和搜索栏", "地址和搜索框", "地址栏", "智能搜索", "智能搜索栏", "智能搜索字段",
    "搜索或输入网址", "搜索或输入网站名称", "搜索或输入 web 地址", "搜索或输入地址",
}
_ADDRESS_IDS = {
    "urlbar", "urlbar-input", "addressbar", "smartsearchfield", "smartsearch", "omnibox",
    "omniboxviewviews", "web_browser_address_and_search_field", "addressandsearchbar",
}
_EXTENSION_LABELS = {
    "search extensions in marketplace", "search extensions", "search the extensions marketplace",
    "搜索扩展", "在市场中搜索扩展", "在应用商店中搜索扩展", "在扩展市场中搜索扩展", "在扩展商店中搜索扩展",
}


def _search_label(labels: tuple[Any, ...], identifier: str, extension: bool) -> bool:
    code = _form(identifier or "")
    if extension:
        if code in {"workbench.view.extensions.searchbox", "extensions:searchinput"}:
            return True
    elif code in _ADDRESS_IDS:
        return True
    for raw in labels:
        if not isinstance(raw, str):
            continue
        label = _form(raw)
        if extension:
            if label in _EXTENSION_LABELS:
                return True
        elif label in _ADDRESS_LABELS or re.fullmatch(
            r"search (?:with )?.{1,40} or (?:type (?:a )?url|enter (?:an )?address)|"
            r"使用.{1,40}搜索或输入(?:网址|地址)", label,
        ):
            return True
    return False


def _mac_editable(element: Any, extension: bool) -> bool:
    role = _ax(element, "AXRole")
    if role not in _AX_FIELDS or (not extension and role == "AXTextArea"):
        return False
    if _ax(element, "AXSubrole") == "AXSecureTextField" or _ax(element, "AXProtectedContent"):
        return False
    if _ax(element, "AXEnabled") == 0 or _ax(element, "AXEditable") == 0 or _ax(element, "AXReadOnly"):
        return False
    return bool(_ax(element, "AXFocused"))


def _mac_search(focus: Any, extension: bool, match: _FieldMatch) -> Any:
    element = focus.element
    if isinstance(element, int) or isinstance(focus.window, int) or not _mac_editable(element, extension):
        return None
    # A webpage can itself expose a toolbar. Walk through it all the way to
    # the observed window. VS Code's Electron workbench has one web document.
    parent = element
    documents = 0
    for _ in range(32):
        parent = _ax(parent, "AXParent")
        if parent is None:
            return None
        kind = _ax(parent, "AXRole")
        if kind == "AXWebArea":
            documents += 1
            if not extension or documents > 1:
                return None
        if kind == "AXWindow":
            if not _same_ax(parent, focus.window):
                return None
            break
    else:
        return None
    labels = tuple(_ax(element, key) for key in ("AXTitle", "AXDescription", "AXPlaceholderValue"))
    return element if match(labels, _ax(element, "AXIdentifier") or "") else None


def _windows_editable(element: Any, focus: Any, extension: bool) -> bool:
    if element.CurrentProcessId != focus.pid or element.CurrentIsPassword or not element.CurrentHasKeyboardFocus:
        return False
    if not element.CurrentIsEnabled or element.CurrentIsOffscreen or tuple(element.GetRuntimeId()) != focus.element:
        return False
    return element.CurrentControlType in ((50003, 50004, 50030) if extension else (50003, 50004))


def _windows_search(focus: Any, automation: Any, extension: bool, match: _FieldMatch) -> Any:
    element = automation.GetFocusedElement()
    if not _windows_editable(element, focus, extension):
        return None
    root = automation.ElementFromHandle(focus.window)
    if root.CurrentProcessId != focus.pid:
        return None
    parent = element
    documents = 0
    walker = automation.ControlViewWalker
    for _ in range(32):
        parent = walker.GetParentElement(parent)
        if not parent:
            return None
        kind = parent.CurrentControlType
        if kind == 50030:  # Document
            documents += 1
            if not extension or documents > 1:
                return None
        if kind == 50032:  # Window
            if not automation.CompareElements(parent, root):
                return None
            break
    else:
        return None
    labels = (element.CurrentName, element.CurrentHelpText)
    return element if match(labels, element.CurrentAutomationId or "") else None


def _field(focus: Any, windows: Callable[[], Any], extension: bool, match: _FieldMatch | None) -> Any:
    if focus.secure or not focus.pid or not focus.window or not focus.editable or focus.element is None:
        return None

    def default_match(labels: tuple[Any, ...], identifier: str) -> bool:
        return _search_label(labels, identifier, extension)

    if sys.platform == "darwin":
        return _mac_search(focus, extension, match or default_match)
    if sys.platform == "win32":
        return _windows_search(focus, windows(), extension, match or default_match)
    return None


def search_field(
    focus: Any, windows: Callable[[], Any], *, extension: bool = False, match: _FieldMatch | None = None,
) -> bool:
    """Identify the focused browser or extension search control without reading its text."""
    try:
        return _field(focus, windows, extension, match) is not None
    except Exception:
        return False


def query_matches(
    focus: Any, windows: Callable[[], Any], query: str, *,
    extension: bool = False, match: _FieldMatch | None = None,
) -> bool:
    """Recheck the targeted search field before locally comparing it with our own submitted text."""
    if not query:
        return False
    try:
        element = _field(focus, windows, extension, match)
        if element is None:
            return False
        # Parent walks can cross process boundaries. Recheck the very same element
        # immediately before the sole content read, even if metadata just matched.
        if sys.platform == "darwin":
            if not _mac_editable(element, extension):
                return False
            value = _ax(element, "AXValue")
        else:
            if not _windows_editable(element, focus, extension):
                return False
            value = element.GetCurrentPropertyValue(30045)
        return isinstance(value, str) and value.strip() == query
    except Exception:
        return False


def _editor_title(focus: Any, windows: Callable[[], Any]) -> str:
    if not focus.pid or not focus.window or focus.secure:
        return ""
    try:
        if sys.platform == "darwin":
            if isinstance(focus.window, int) or _ax(focus.window, "AXRole") != "AXWindow":
                return ""
            title = _ax(focus.window, "AXTitle")
        elif sys.platform == "win32":
            window = windows().ElementFromHandle(focus.window)
            if window.CurrentProcessId != focus.pid:
                return ""
            title = window.CurrentName
        else:
            return ""
        return unicodedata.normalize("NFC", title) if isinstance(title, str) else ""
    except Exception:
        return ""


def title_matches(focus: Any, filename: str, windows: Callable[[], Any]) -> bool:
    """Match the active editor's filename, never a substring or the workspace part of the title."""
    name = re.escape(unicodedata.normalize("NFC", filename)) if isinstance(filename, str) else ""
    return bool(name and re.match(r"^(?:[●•]\s*)?" + name + r"(?=$|\s+[-–—]\s+)", _editor_title(focus, windows)))


def workspace_matches(focus: Any, folder: str, windows: Callable[[], Any]) -> bool:
    """Only accept a folder in the workspace slot of the standard editor title."""
    if not folder or not isinstance(folder, str) or re.search(r"\s+[-–—]\s+", folder):
        return False
    title = _editor_title(focus, windows)
    expected = unicodedata.normalize("NFC", folder)
    parts = re.split(r"\s+[-–—]\s+", title)
    if len(parts) >= 2 and parts[-1] == "Visual Studio Code":
        return parts[-2] == expected
    # The native macOS default omits the app's name and uses an em dash.
    # The caller checks the actual editor binary and profile independently.
    return sys.platform == "darwin" and (title == expected or (
        len(parts) == 2 and " — " in title and bool(parts[0]) and parts[-1] == expected
    ))
