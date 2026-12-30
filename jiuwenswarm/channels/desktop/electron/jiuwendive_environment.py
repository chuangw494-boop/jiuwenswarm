# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Read-only development tool discovery and one-use, host-approved local changes."""

from __future__ import annotations

import asyncio
import contextlib
import os
import re
import secrets
import signal
import stat
import sys
import threading
import time
import unicodedata
import weakref
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class _Tool:
    name: str
    mac: str
    win: str
    formula: str
    package: str
    aliases: str


_TOOLS = {
    "python": _Tool("Python 3", "python3", "python.exe", "python@3.13", "Python.Python.3.13", r"python *3?|派森"),
    "node": _Tool("Node.js", "node", "node.exe", "node", "OpenJS.NodeJS.LTS", r"node(?:[. ]?js)?|npm"),
    "java": _Tool(
        "Java JDK", "javac", "javac.exe", "openjdk@21", "EclipseAdoptium.Temurin.21.JDK",
        r"java(?: *jdk|[ _]home)?|jdk|javac|openjdk",
    ),
    "git": _Tool("Git", "git", "git.exe", "git", "Git.Git", "git"),
    "go": _Tool("Go", "go", "go.exe", "go", "GoLang.Go", r"go(?: *lang| *语言)?"),
    "rust": _Tool("Rust", "rustc", "rustc.exe", "rust", "Rustlang.Rustup", r"rustc?|cargo"),
}
_MAC_PREFIXES = (Path("/opt/homebrew"), Path("/usr/local"))
_POLITE = re.compile(r"^(?:(?:请你?|帮我|麻烦你?|给我|先|please\b)[, ]*){1,4}", re.I)
_IDE = (
    r"(?:visual *studio(?: *code)?|v *s *(?:code|扣[德得的]?)|dev[ -]?eco[ -]?studio|鸿蒙开发工具|"
    r"android *studio|安卓工作室|intellij(?: *idea)?|idea|pycharm|webstorm|goland|clion|rustrover|"
    r"cursor(?:编辑器)?|xcode)(?![a-z0-9_./\\-])"
)
_IDE_PREFIX = re.compile(
    rf"^(?:(?:在|为|给|用|使用) *|(?:in|for|inside|using|with) +)?(?:我的|当前|my +|the +)? *"
    rf"{_IDE} *(?:['’]s\b|(?:里面|中|里|上|内)?的?) *[,:]? *", re.I,
)
_IDE_SUFFIX = re.compile(rf"(?: *(?:用于|适用[于]?|在|给) *| +(?:for|in|inside|with) +){_IDE}(?:中|里|内)?$", re.I)
_COMMAND = re.compile(
    r"^(?:(?P<inspect>检查|查看|检测|核查|验证|核验|(?:check|inspect|verify)\b)|"
    r"(?P<install>安装|装好|装|install\b)|"
    r"(?:配置|设置|修复|准备|搭建|补齐|(?:set up|setup|configure|fix|prepare)\b))"
    r"(?:一下|好)? *(?:本机|本地|当前)? *", re.I,
)
_TARGET = re.compile(
    r"(?:(?:the|my|local) +){0,3}(?P<tool>.+?)(?P<scope> *(?:的 *)?(?:开发|运行|编程)?(?:环境(?:变量)?|工具链|工具|解释器)|"
    r" +(?:development |runtime )?(?:environment|toolchain|interpreter)|(?: +| *的 *)(?:path|java_home))?", re.I,
)
_CHECK_TAIL = re.compile(
    r"(?: *(?:是否|有没有)(?:已经|已)?(?:安装好?|配置(?:好|正确|完成)?|可用|就绪|正常)|"
    r" +(?:(?:is|was) )?(?:installed|configured|ready|available)\b)$", re.I,
)


@dataclass(frozen=True)
class EnvironmentRequest:
    """One development tool and its original intent. An inspection never asks for approval."""

    tool: str
    inspect_only: bool

    def guidance(self, updates: tuple[tuple[str, str], ...], zh: bool) -> str:
        """Offer a separate opt-in voice instruction, never a plan id, executable or path."""
        name = _TOOLS[self.tool].name
        variables = ", ".join(key for key, _ in updates if key in {"PATH", "JAVA_HOME"})
        if zh:
            status = f"已找到 {name}，尚未配置 {variables}，未做更改。" if variables else (
                f"未在可信位置找到 {name}，未执行安装。"
            )
            return status + f"如需设置，请说「配置 {name} 开发环境」。安装与环境变量调整需分别确认。"
        status = f"Found {name}. Missing {variables}. No changes made." if variables else (
            f"{name} was not found in trusted locations. Nothing installed."
        )
        return status + f' Say “Set up {name}” to proceed. Installation and environment changes need separate approvals.'


def environment_request(text: str) -> EnvironmentRequest | None:
    """Parse one complete instruction, with at most one explicit IDE context."""
    if not isinstance(text, str) or not 1 <= len(text) <= 160 or not text.isprintable():
        return None
    value = " ".join(unicodedata.normalize("NFKC", text).strip(" 。!.").split())
    question = value.endswith("?")
    value = _POLITE.sub("", value.rstrip("? "))
    prefix = _IDE_PREFIX.match(value)
    suffix = _IDE_SUFFIX.search(value)
    if prefix and suffix:
        return None
    if prefix:
        value = _POLITE.sub("", value[prefix.end():])
    elif suffix:
        value = value[:suffix.start()].strip()
    command = _COMMAND.match(value)
    if not command:
        return None
    inspect = bool(command["inspect"])
    if question and not inspect:
        return None
    target = value[command.end():]
    nested = _IDE_PREFIX.match(target)
    if nested:
        if prefix or suffix:
            return None
        target = target[nested.end():]
    if inspect:
        target = re.sub(r"^(?:if|whether) +", "", target, flags=re.I)
        target = _CHECK_TAIL.sub("", target)
    target = re.sub(r"^环境变量 *(?=java_home$)", "", target, flags=re.I)
    match = _TARGET.fullmatch(target)
    if not match:
        return None
    # "Install Python in VS Code" may mean an extension. Require an
    # environment noun before proposing a system installer in that case.
    if command["install"] and (prefix or suffix or nested) and not match["scope"]:
        return None
    for tool, spec in _TOOLS.items():
        if re.fullmatch(spec.aliases, match["tool"].strip(), re.I):
            if tool != "java" and (match["scope"] or "").lower().endswith("java_home"):
                return None
            return EnvironmentRequest(tool, inspect)
    return None


def plan_environment_speech(text: str) -> str:
    """Recognize a single explicit setup or inspection request. A tool mention alone is inert."""
    request = environment_request(text)
    return request.tool if request else ""


@dataclass(frozen=True)
class _Selection:
    executable: str = ""
    args: tuple[str, ...] = ()
    updates: tuple[tuple[str, str], ...] = ()
    identity: tuple[int, ...] = ()


@dataclass(frozen=True)
class EnvironmentPlan:
    """An in-memory proposal. Only its display fields travel to the Electron main process."""

    id: str
    tool: str
    action: str
    summary: str
    executable: str
    args: tuple[str, ...]
    updates: tuple[tuple[str, str], ...]
    _zh: bool = field(repr=False)
    _selection: _Selection = field(repr=False)
    _overrides: tuple[tuple[str, str], ...] = field(repr=False)
    _expires: float = field(repr=False)

    def payload(self) -> dict[str, object]:
        """Return a copy for the confirmation UI, never the inherited PATH or other environment."""
        return {
            "id": self.id, "tool": self.tool, "action": self.action, "summary": self.summary,
            "executable": self.executable, "args": list(self.args), "updates": dict(self.updates),
        }


@dataclass(frozen=True)
class EnvironmentResult:
    """Only approved process-local adjustments are returned. No global environment is modified."""

    status: str
    detail: str
    updates: dict[str, str] = field(default_factory=dict)


# The main process returns only the opaque id. A copied or reconstructed plan
# cannot add commands, and cancelled plans do not keep their environment alive.
_ISSUED: weakref.WeakValueDictionary[str, EnvironmentPlan] = weakref.WeakValueDictionary()
_LOCK = threading.Lock()
_EXPIRY = 180
_INSTALL_TIMEOUT = 220


def _workspace_paths() -> tuple[Path, ...]:
    workspace = os.environ.get("JIUWENDIVE_WORKSPACE") or Path.home() / "JiuwenDive"
    return tuple(path for path in (Path.cwd().resolve(), Path(workspace).resolve()) if path.parent != path)


def _binary(candidate: Path, root: Path) -> Path | None:
    """Ignore PATH lookalikes, workspace aliases and links escaping a known installation root."""
    try:
        if not candidate.is_absolute() or not candidate.is_file():
            return None
        binary = candidate.resolve(strict=True)
        if not binary.is_relative_to(root) or not str(binary).isprintable():
            return None
        if any(binary.is_relative_to(folder) or candidate.is_relative_to(folder) for folder in _workspace_paths()):
            return None
        info = binary.stat()
        if not stat.S_ISREG(info.st_mode) or not os.access(binary, os.X_OK):
            return None
        if sys.platform == "win32":
            if binary != candidate or binary.suffix.lower() != ".exe":
                return None
        elif os.name == "posix" and (info.st_mode & stat.S_IWOTH or info.st_uid not in {0, os.getuid()}):
            return None
        return binary
    except (OSError, RuntimeError, ValueError):
        return None


def _children(parent: Path, pattern: str) -> list[Path]:
    try:
        return sorted(parent.glob(pattern), reverse=True)
    except OSError:
        return []


def _mac_dirs(tool: str) -> Iterator[tuple[Path, Path]]:
    for prefix in _MAC_PREFIXES:
        if tool == "java":
            for home in _children(prefix / "opt", "openjdk*"):
                yield home / "libexec/openjdk.jdk/Contents/Home/bin", prefix
        else:
            yield prefix / "bin", prefix
            if tool == "python":
                for home in _children(prefix / "opt", "python@3.*"):
                    yield home / "libexec/bin", prefix
    if tool == "java":
        base = Path("/Library/Java/JavaVirtualMachines")
        for home in _children(base, "*.jdk"):
            yield home / "Contents/Home/bin", base
        base = Path.home() / ".sdkman/candidates/java"
        for home in _children(base, "*"):
            yield home / "bin", base
    if tool == "python":
        base = Path("/Library/Frameworks/Python.framework/Versions")
        for home in _children(base, "3.*"):
            yield home / "bin", base
        base = Path.home() / ".pyenv/versions"
        for home in _children(base, "3.*"):
            yield home / "bin", base
    if tool == "node":
        base = Path.home() / ".nvm/versions/node"
        for home in _children(base, "v*"):
            yield home / "bin", base
    if tool in {"git", "python"}:
        # /usr/bin ships launch stubs even on Macs with no developer tools.
        for root in (Path("/Library/Developer/CommandLineTools"), Path("/Applications/Xcode.app/Contents/Developer")):
            if _binary(root / "usr/bin" / _TOOLS[tool].mac, root):
                yield Path("/usr/bin"), Path("/usr/bin")
                yield root / "usr/bin", root
    if tool == "go":
        yield Path("/usr/local/go/bin"), Path("/usr/local/go")
    if tool == "rust":
        yield Path.home() / ".cargo/bin", Path.home() / ".cargo"


def _windows_dirs(tool: str) -> Iterator[tuple[Path, Path]]:
    roots = (
        Path(os.environ.get("ProgramFiles", "")), Path(os.environ.get("ProgramW6432", "")),
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs",
    )
    for root in dict.fromkeys(roots):
        if not root.is_absolute():
            continue
        if tool == "python":
            for folder in (root, root / "Python"):
                for home in _children(folder, "Python3*"):
                    yield home, root
        elif tool == "java":
            for vendor in ("Java", "Eclipse Adoptium", "Microsoft", "Zulu"):
                for home in _children(root / vendor, "jdk*"):
                    yield home / "bin", root
        elif tool in {"node", "git", "go"}:
            yield root / {"node": "nodejs", "git": "Git/cmd", "go": "Go/bin"}[tool], root
    if tool == "rust":
        yield Path.home() / ".cargo/bin", Path.home() / ".cargo"


def _winget() -> Path | None:
    """Locate the registered Microsoft App Installer, never an execution alias from PATH."""
    import ctypes

    kernel = ctypes.WinDLL("kernel32")
    family = "Microsoft.DesktopAppInstaller_8wekyb3d8bbwe"
    count, size = ctypes.c_uint32(), ctypes.c_uint32()
    lookup = kernel.GetPackagesByPackageFamily
    if lookup(family, ctypes.byref(count), None, ctypes.byref(size), None) != 122:
        return None
    names = (ctypes.c_wchar_p * count.value)()
    buffer = ctypes.create_unicode_buffer(size.value)
    if lookup(family, ctypes.byref(count), names, ctypes.byref(size), buffer):
        return None
    apps = Path(os.environ.get("ProgramW6432") or os.environ.get("ProgramFiles", "")) / "WindowsApps"
    for name in names:
        if not name or not re.fullmatch(r"Microsoft\.DesktopAppInstaller_[\d.]+_(?:x64|x86|arm64)__8wekyb3d8bbwe", name):
            continue
        path = ctypes.create_unicode_buffer(32768)
        if kernel.GetPackagePathByFullName(name, ctypes.byref(ctypes.c_uint32(len(path))), path):
            continue
        if Path(path.value) == apps / name:
            binary = _binary(apps / name / "winget.exe", apps / name)
            if binary:
                return binary
    return None


def _brew() -> Path | None:
    for prefix in _MAC_PREFIXES:
        binary = _binary(prefix / "bin/brew", prefix)
        if binary not in {prefix / "bin/brew", prefix / "Homebrew/bin/brew"}:
            continue
        marker = binary.parent.parent / "Library/Homebrew/brew.sh"
        if marker.is_file() and marker.resolve() == marker:
            return binary
    return None


def _identity(binary: Path) -> tuple[int, ...]:
    info = binary.stat()
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _separator() -> str:
    return ";" if sys.platform == "win32" else os.pathsep


def _local(folder: str) -> bool:
    if not folder or len(folder) > 2048 or not folder.isprintable() or '"' in folder or folder.startswith(("//", "\\")):
        return False
    path = Path(folder)
    return path.is_absolute() and ".." not in path.parts


def _first_on_path(name: str, path: str) -> Path | None:
    # Empty/relative entries, network shares and unexpected aliases can shadow
    # a valid installation. Do not probe remote files or run a discovery command.
    for folder in path.split(_separator()):
        if not _local(folder):
            break
        candidate = Path(folder) / name
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate
    return None


def _installed(tool: str, overrides: Mapping[str, str]) -> _Selection | None:
    spec = _TOOLS[tool]
    windows = sys.platform == "win32"
    name = spec.win if windows else spec.mac
    current = _first_on_path(name, overrides.get("PATH", os.environ.get("PATH", "")))
    java_home = overrides.get("JAVA_HOME", os.environ.get("JAVA_HOME", ""))
    directories = _windows_dirs(tool) if windows else _mac_dirs(tool)
    preferred = None
    for directory, root in directories:
        candidate = directory / name
        binary = _binary(candidate, root)
        if not binary or _separator() in str(directory) or not str(directory).isprintable():
            continue
        identity = _identity(binary)
        changes = {}
        if current != candidate:
            changes["PATH"] = str(directory)
        if tool == "java":
            runtime = _binary(directory / ("java.exe" if windows else "java"), root)
            if not runtime:
                continue
            identity += _identity(runtime)
            if Path(java_home) != directory.parent:
                changes["JAVA_HOME"] = str(directory.parent)
        selection = _Selection(str(binary), updates=tuple(changes.items()), identity=identity)
        if not changes:
            return selection
        if preferred is None or current == candidate or len(changes) < len(preferred.updates):
            preferred = selection
    return preferred


def _probe(tool: str, overrides: Mapping[str, str]) -> _Selection:
    if tool not in _TOOLS or sys.platform not in {"darwin", "win32"}:
        return _Selection()
    try:
        present = _installed(tool, overrides)
        if present:
            return present
        spec = _TOOLS[tool]
        if sys.platform == "darwin":
            manager = _brew()
            args = ("install", "--formula", f"homebrew/core/{spec.formula}")
        else:
            manager = _winget()
            args = ("install", "--id", spec.package, "--exact", "--source", "winget", "--no-upgrade", "--interactive")
        if manager:
            return _Selection(str(manager), args=args, identity=_identity(manager))
    except (AttributeError, OSError, RuntimeError, ValueError):
        # A failed or raced lookup must never trigger a fallback installation.
        pass
    return _Selection()


def _message(tool: str, selection: _Selection, zh: bool) -> tuple[str, str]:
    if tool not in _TOOLS or sys.platform not in {"darwin", "win32"}:
        return "unavailable", "暂不支持此工具或平台。" if zh else "Unsupported tool or platform."
    name = _TOOLS[tool].name
    if not selection.executable:
        url = "https://brew.sh" if sys.platform == "darwin" else "https://aka.ms/getwinget"
        return "unavailable", (
            f"未在可信位置找到 {name} 或可用的安装工具，未做更改。请核对安装位置或参阅 {url}，"
            f"再说「检查 {name} 开发环境」。"
            if zh else f"Could not locate {name} or a trusted installer. No changes made. "
            f'Check the installation or visit {url}, then say “Check {name}”.'
        )
    if selection.args:
        manager = "Homebrew" if sys.platform == "darwin" else "WinGet"
        package = selection.args[2]
        return "install", (
            f"将通过 {manager} 联网安装 {name}（{package}）及其依赖。安装器可能修改系统配置并请求系统授权。"
            if zh else f"Use {manager} to download and install {name} ({package}) and dependencies. "
            "The installer may change system settings and request OS permission."
        )
    if selection.updates:
        variables = ", ".join(key for key, _ in selection.updates)
        return "path", (
            f"已找到 {name}。仅为后续启动的 jiuwendive 进程调整 {variables}，不改系统或 Shell 配置。"
            if zh else f"Found {name}. Adjust {variables} for new jiuwendive processes only. "
            "System and shell settings stay unchanged."
        )
    return "ready", (
        f"已在可信位置找到 {name}，无需调整环境变量。" if zh else f"Found {name}. No environment changes are needed."
    )


def plan_environment(
    tool: str, *, zh: bool = True, overrides: Mapping[str, str] | None = None,
) -> EnvironmentPlan:
    """Inspect local files and propose at most one change without running any program.

    Args:
        tool: A canonical tool name returned by plan_environment_speech.
        zh: Use Chinese for the human-readable description.
        overrides: Previously approved PATH or JAVA_HOME for this development session.
    """
    values = {key: value for key, value in (overrides or {}).items() if key in {"PATH", "JAVA_HOME"}}
    selection = _probe(tool, values)
    action, summary = _message(tool, selection, zh)
    plan = EnvironmentPlan(
        secrets.token_hex(16), tool, action, summary, selection.executable, selection.args, selection.updates,
        zh, selection, tuple(values.items()), time.monotonic() + _EXPIRY,
    )
    if action in {"install", "path"}:
        with _LOCK:
            _ISSUED[plan.id] = plan
    return plan


def _installer_environment() -> dict[str, str]:
    # No model credentials, proxy passwords, package-manager flags, dynamic
    # loader hooks, Python/Node startup files or workspace executables.
    if sys.platform == "win32":
        allowed = {
            "SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "USERPROFILE", "LOCALAPPDATA", "APPDATA",
            "PROGRAMDATA", "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMW6432", "TEMP", "TMP",
        }
        values = {key: value for key, value in os.environ.items() if key.upper() in allowed}
        root = Path(os.environ.get("SystemRoot", r"C:\Windows"))
        values["PATH"] = f"{root / 'System32'};{root}"
        return values
    return {
        "HOME": str(Path.home()), "LANG": "en_US.UTF-8", "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
        "HOMEBREW_NO_AUTO_UPDATE": "1", "HOMEBREW_NO_ANALYTICS": "1", "HOMEBREW_NO_INSTALL_CLEANUP": "1",
        "HOMEBREW_NO_INSTALLED_DEPENDENTS_CHECK": "1", "HOMEBREW_NO_INSTALL_UPGRADE": "1",
    }


def _kill_installer(process: asyncio.subprocess.Process) -> None:
    if sys.platform == "darwin":
        with contextlib.suppress(OSError):
            os.killpg(process.pid, signal.SIGKILL)
            return
    else:
        import psutil

        with contextlib.suppress(psutil.Error):
            for child in reversed(psutil.Process(process.pid).children(recursive=True)):
                with contextlib.suppress(psutil.Error):
                    child.kill()
    with contextlib.suppress(ProcessLookupError):
        process.kill()


async def _run_installer(selection: _Selection, stopped: Callable[[], bool]) -> int:
    if stopped():
        raise InterruptedError
    process = await asyncio.create_subprocess_exec(
        selection.executable, *selection.args, cwd=Path(selection.executable).parent, env=_installer_environment(),
        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
        start_new_session=sys.platform == "darwin",
    )
    task = asyncio.create_task(process.wait())
    try:
        async with asyncio.timeout(_INSTALL_TIMEOUT):
            while not task.done():
                if stopped():
                    raise InterruptedError
                await asyncio.wait({task}, timeout=0.1)
            return task.result()
    finally:
        if process.returncode is None:
            _kill_installer(process)
            await process.wait()
        if not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task


def _process_updates(selection: _Selection, overrides: Mapping[str, str]) -> dict[str, str]:
    updates = dict(selection.updates)
    if "PATH" in updates:
        path = overrides.get("PATH", os.environ.get("PATH", ""))
        entries = [updates["PATH"]]
        workspaces = _workspace_paths()
        for folder in path.split(_separator()):
            if not _local(folder) or folder in entries:
                continue
            with contextlib.suppress(OSError, RuntimeError, ValueError):
                real = Path(folder).resolve()
                if not any(real.is_relative_to(workspace) for workspace in workspaces):
                    entries.append(folder)
        updates["PATH"] = _separator().join(entries)
    return updates


async def execute_environment(
    plan: EnvironmentPlan, *, approved_id: str | None = None, stopped: Callable[[], bool] = lambda: False,
) -> EnvironmentResult:
    """Consume one confirmation returned by the trusted desktop host and recheck its exact target.

    An installation never implicitly authorizes a PATH or JAVA_HOME adjustment.
    The caller must present a new plan if verification reports needs_path.
    """
    zh = plan._zh
    if plan.action in {"ready", "unavailable"}:
        return EnvironmentResult(plan.action, plan.summary)
    with _LOCK:
        issued = _ISSUED.get(plan.id) is plan
        if issued:
            del _ISSUED[plan.id]
    if not issued or not isinstance(approved_id, str) or approved_id != plan.id:
        return EnvironmentResult("denied", "未获本次授权，未执行更改。" if zh else "No approval. Nothing changed.")
    interrupted = EnvironmentResult(
        "interrupted", "已停止操作。若安装已开始，请检查系统中是否有未完成的更改。"
        if zh else "Stopped. If installation started, check for partial system changes.",
    )
    if stopped():
        return interrupted
    overrides = dict(plan._overrides)
    current = _probe(plan.tool, overrides)
    if time.monotonic() >= plan._expires or current != plan._selection:
        return EnvironmentResult("stale", "计划已过期或目标有变化，请重新检查。" if zh else "Plan changed or expired. Recheck.")
    uncertain = EnvironmentResult(
        "uncertain", "未能验证结果。请检查安装状态，未自动重试。"
        if zh else "Unable to verify the result. Check the installation. No automatic retry was made.",
    )
    try:
        if plan.action == "path":
            updates = _process_updates(current, overrides)
            verified = _probe(plan.tool, {**overrides, **updates})
            if stopped():
                return interrupted
            if verified.identity != current.identity or verified.updates or verified.args:
                return uncertain
            return EnvironmentResult(
                "ready",
                "已验证环境设置，仅对新启动的 jiuwendive 工作进程生效，退出应用后失效。"
                "已打开的开发工具仍可能使用旧环境。如需更新，请保存工作并完全退出该工具，再通过 jiuwendive 打开。"
                if zh else "Verified for new jiuwendive workers until the app exits. Open editors may keep the old "
                "environment. If needed, save your work, fully quit the editor and reopen it through jiuwendive.",
                updates,
            )
        code = await _run_installer(current, stopped)
        if stopped():
            return interrupted
        if code != 0:
            return uncertain
        verified = _probe(plan.tool, overrides)
        if not verified.executable or verified.args:
            return uncertain
        if verified.updates:
            return EnvironmentResult(
                "needs_path", "已找到新安装的工具。调整进程环境变量需要另行授权。"
                if zh else "Found the installed tool. Changing process variables requires separate approval.",
            )
        return EnvironmentResult("ready", _message(plan.tool, verified, zh)[1])
    except (InterruptedError, TimeoutError):
        return interrupted
    except (OSError, RuntimeError, ValueError):
        return uncertain
