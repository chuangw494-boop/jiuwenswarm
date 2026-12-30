# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Constrained VS Code operations for the local desktop worker.

The caller owns workspace selection, user consent, focus checks and all UI
events. Only the installed editor's bundled CLI is invoked by this module.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import plistlib
import re
import secrets
import stat
import struct
import sys
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from xml.parsers.expat import ExpatError

_BUNDLE = "com.microsoft.VSCode"
# Keep one source character per normalized character so a match can be removed
# without changing the case, punctuation or spacing in a following filename.
_WIDTH = {code: code - 0xfee0 for code in range(0xff01, 0xff5f)} | {0x3000: 32}
_ZH_VS = r"[维維威微薇唯为][- ]*[艾爱诶欸][思斯丝司]"
_VS = rf"(?:vi?[- ]*(?:s|[艾爱诶欸][思斯丝司])|{_ZH_VS}|versus)"
_FULL = r"(?:visual|visuo)[- ]*studio"
_CODE = r"(?:code|coat|[扣寇抠口科可酷哭][德得的特多])"
# Bilingual Paraformer sometimes clips the end of 'code'. Bare VSCO and
# Visual Studio are separate products, so do not complete arbitrary prefixes.
_ALIAS = (
    rf"(?:(?:{_FULL}|{_VS})[- ]*{_CODE}|(?:{_FULL}|{_VS}) +(?:co|cot|c o|c de|cotly|coally)|{_VS} *(?:扣|寇)|visccode)"
)
_MENTION = re.compile(
    rf"(?<![a-z0-9_./\\-]){_ALIAS}(?:\.app)?(?![a-z0-9_/\\-]|\.[a-z0-9]| +insiders?\b| *网页版)",
    re.I | re.ASCII,
)
_ID_PART = r"[A-Za-z0-9][A-Za-z0-9-]{0,99}"
_ID = rf"{_ID_PART}\.{_ID_PART}"
_SPOKEN_ID = rf"({_ID_PART}) *点 *({_ID_PART})"
_EXTENSION_MENTION = re.compile(
    rf"(?<![A-Za-z0-9_./\\:@+点-])(?:{_ID}|{_SPOKEN_ID})(?![A-Za-z0-9_/\\@+-]|\.[A-Za-z0-9]| *点)",
)
_LANGUAGES = {
    "py": "Python", "pyw": "Python", "pyi": "Python", "js": "JavaScript", "mjs": "JavaScript",
    "cjs": "JavaScript", "jsx": "JavaScript React", "ts": "TypeScript", "mts": "TypeScript",
    "cts": "TypeScript", "tsx": "TypeScript React", "java": "Java", "go": "Go", "rs": "Rust",
    "c": "C", "cpp": "C++", "cc": "C++", "cxx": "C++", "hpp": "C++", "cs": "C#", "fs": "F#",
    "kt": "Kotlin", "kts": "Kotlin", "dart": "Dart", "swift": "Swift", "lua": "Lua", "rb": "Ruby",
    "php": "PHP", "r": "R", "scala": "Scala", "jl": "Julia", "hs": "Haskell", "zig": "Zig",
    "sh": "Shell", "zsh": "Zsh", "bash": "Bash", "ps1": "PowerShell", "bat": "Batch",
    "vue": "Vue", "svelte": "Svelte", "html": "HTML", "htm": "HTML", "css": "CSS", "scss": "SCSS",
    "sql": "SQL", "json": "JSON", "jsonc": "JSONC", "xml": "XML", "svg": "SVG", "toml": "TOML",
    "yaml": "YAML", "yml": "YAML", "md": "Markdown", "mdx": "MDX", "tex": "LaTeX", "txt": "Text",
}


def is_vscode(name: str) -> bool:
    """Match an entire spoken name for stable VS Code, never generic Code or VS."""
    return isinstance(name, str) and _MENTION.fullmatch(name.translate(_WIDTH).strip()) is not None


def mentions_vscode(text: str) -> bool:
    """Recognize an editor reference in speech, without inferring an action."""
    return isinstance(text, str) and _MENTION.search(text.translate(_WIDTH)) is not None


def split_vscode_reference(text: str) -> tuple[str, str] | None:
    """Return the words before and after the first mention, preserving literal spelling."""
    match = _MENTION.search(text.translate(_WIDTH))
    return (text[:match.start()], text[match.end():]) if match else None


def remove_vscode_reference(text: str) -> str:
    """Remove only the first recognized editor name, preserving all other text."""
    pair = split_vscode_reference(text)
    return "".join(pair) if pair else text


def command_phrase(text: str) -> str:
    """Normalize complete spoken IDE commands without rewriting paths, code or compound requests."""
    panel = re.fullmatch(
        r"(?:把|将)?(命令面板|项目视图|集成终端|插件面板|扩展面板|文件结构|资源管理器)"
        r"(?:调出来|调出|打开|显示出来|展开)(?:一下)?", text,
    )
    if panel:
        return panel[1]
    if re.fullmatch(
        r"(?:把|将|给)?(?:当前的?|这个|本)(?:文件|文档|代码)(?:的代码)?(?:重新)?格式化(?:一下)?|"
        r"(?:重新)?格式化(?:一下)?(?:当前的?|这个|本)(?:文件|文档|代码)", text,
    ):
        return "格式化当前文件"
    if re.fullmatch(r"(?:跳到|跳转到|转到)(?:符号)?定义(?:的位置)?", text):
        return "跳转到定义"
    if re.fullmatch(r"(?:搜索|查找)整个(?:项目|工程)", text):
        return "全局搜索"
    verb = re.fullmatch(r"(编译|构建|运行|调试|开始调试)(?:一下)?(?:当前的?|这个|本)(?:项目|工程)", text)
    if verb:
        return verb[1].removeprefix("开始")
    project = re.fullmatch(r"(?:把|将)?(?:当前的?|这个|本)(?:项目|工程)(?:给我)?(编译|构建|运行|跑起来|调试)(?:一下)?", text)
    if project:
        return "运行" if project[1] == "跑起来" else project[1]
    return text


def infer_language(path: str) -> str:
    """Return a language hint for a recognized filename, or an empty string."""
    name = path.replace("\\", "/").rsplit("/", 1)[-1]
    if name in ("Makefile", "Dockerfile"):
        return name
    if name.endswith(".C"):
        return "C++"
    return _LANGUAGES.get(name.rpartition(".")[2].lower(), "") if "." in name else ""


def _valid_id(value: object) -> bool:
    # The CLI treats arguments ending in .vsix as local packages, even without a slash.
    return isinstance(value, str) and re.fullmatch(_ID, value) is not None and not value.lower().endswith(".vsix")


def exact_extension_id(value: str) -> str:
    """Accept only an explicit publisher and name, including a spoken dot."""
    spoken = re.fullmatch(_SPOKEN_ID, value)
    if spoken:
        value = f"{spoken[1]}.{spoken[2]}"
    if not _valid_id(value) or not all(re.search(r"[A-Za-z]", part) for part in value.split(".")):
        return ""
    return value.lower()


def extension_id_in(text: str) -> str:
    """Extract one unambiguous literal publisher.name from an extension request."""
    ids = {exact_extension_id(match[0]) for match in _EXTENSION_MENTION.finditer(text)}
    return ids.pop() if len(ids) == 1 else ""


@dataclass(frozen=True)
class EditorResult:
    """Report one action without recording screen text, CLI output or local paths.

    A requested open needs a later observation. For input, the caller must
    guard each chord separately and verify the search field before typing text.
    Created records a disk change even when the subsequent open failed.
    """

    status: str
    reason: str = ""
    keys: tuple[str, ...] = ()
    text: str = ""
    created: bool = False
    installed: bool | None = None
    then: tuple[str, ...] = ()

    @property
    def chords(self) -> tuple[tuple[str, ...], ...]:
        """Return all required shortcuts in order."""
        return tuple(chord for chord in (self.keys, self.then) if chord)


_SENSITIVE = {"build", "run", "debug"}
FILE_COMMANDS = frozenset({
    "format", "definition", "references", "symbol", "rename_symbol", "quick_fix", "toggle_comment",
    "word_wrap", "breakpoint", "find", "go_to_line",
})


def _shortcuts() -> dict[str, tuple[str, ...]]:
    primary = "cmd" if sys.platform == "darwin" else "control"
    return {
        "explorer": (primary, "shift", "e"),
        "search": (primary, "shift", "f"),
        "extensions": (primary, "shift", "x"),
        "source_control": ("control", "shift", "g"),
        "run_view": (primary, "shift", "d"),
        "terminal": ("control", "`"),
        "palette": (primary, "shift", "p"),
        "quick_open": (primary, "p"),
        "new_file": (primary, "n"),
        "open_folder": ("cmd", "o") if sys.platform == "darwin" else ("control", "k"),
        "problems": (primary, "shift", "m"),
        "definition": ("f12",),
        "references": ("shift", "f12"),
        "format": ("shift", "option", "f"),
        "quick_fix": (primary, "."),
        "symbol": (primary, "shift", "o"),
        "rename_symbol": ("f2",),
        "toggle_comment": (primary, "/"),
        "word_wrap": ("option", "z"),
        "breakpoint": ("f9",),
        "find": (primary, "f"),
        "go_to_line": ("control", "g"),
        "build": (primary, "shift", "b"),
        "run": ("control", "f5"),
        "debug": ("f5",),
    }


def execution_shortcut(keys: tuple[str, ...]) -> str:
    """Recognize default execution chords so spoken shortcuts share the same consent gate."""
    normalized = {key.removeprefix("right") if key in ("rightcmd", "rightcontrol", "rightshift") else key for key in keys}
    shortcuts = _shortcuts()
    return next((name for name in _SENSITIVE if normalized == set(shortcuts[name])), "")


def editor_guidance(zh: bool) -> str:
    """Describe the constrained actions to the planner in the turn language."""
    operations = (
        "open | open_folder(path) | open_file(path[,line,column]) | create_file(path[,content]) | "
        "create_project(path,entry,content) | search_extension(query) | check_extension(extension_id) | "
        "install_extension(extension_id) | "
        f"command(name={'|'.join(_shortcuts())})"
    )
    if zh:
        return (
            f"VS Code 操作使用一个含 op 和对应参数的对象。{operations}。"
            "文件路径相对于已选工作区，只可新建，保留原文件名和后缀。行列从 1 开始。"
            "安装仅限用户明确指定的完整扩展 ID 或可唯一核实的发布者和产品，否则只搜索。"
            "构建、运行、调试和安装需用户确认。"
            "不得输入终端命令、代为授权或重试结果不明的操作。打开后检查目标，执行后检查真实输出。"
        )
    return (
        f"Use one VS Code object with op and its named arguments. {operations}. "
        "Use paths relative to the selected workspace. Only create new files and keep the exact names and suffixes. "
        "Lines and columns start at 1. Install only when the user names an exact ID or an unambiguous, verified "
        "publisher and product. Otherwise search. "
        "Build, run, debug and installation require user confirmation. Never type terminal commands, approve prompts "
        "or retry uncertain actions. Check the opened target and verify real output after execution."
    )


def _input(action: dict, confirmed: bool) -> EditorResult:
    query = ""
    if action["op"] == "search_extension":
        name = "extensions"
        query = action.get("query")
        if not isinstance(query, str) or not 1 <= len(query) <= 160 or not query.isprintable() or not query.strip():
            return EditorResult("blocked", "invalid_query")
    else:
        name = action.get("name")
    shortcuts = _shortcuts()
    if not isinstance(name, str) or name not in shortcuts:
        return EditorResult("blocked", "invalid_command")
    if name in _SENSITIVE and confirmed is not True:
        return EditorResult("confirm", name)
    then = ("control", "o") if sys.platform == "win32" and name == "open_folder" else ()
    return EditorResult("input", name, keys=shortcuts[name], text=query, then=then)


@dataclass(frozen=True)
class _Client:
    binary: Path
    cli: Path
    portable: Path


def _installation_roots() -> Iterator[Path]:
    if sys.platform == "darwin":
        for root in (Path("/Applications"), Path.home() / "Applications"):
            yield root / "Visual Studio Code.app"
    elif sys.platform == "win32":
        for key in ("LOCALAPPDATA", "ProgramFiles", "ProgramFiles(x86)"):
            root = Path(os.environ.get(key, ""))
            if root.is_absolute():
                yield (root / "Programs" if key == "LOCALAPPDATA" else root) / "Microsoft VS Code"


def _windows_resources(root: Path) -> Path:
    # Official versioned builds put resources under a ten-digit commit prefix.
    # Only read that prefix. Never execute the batch file or take a path from it.
    launcher = root / "bin" / "code.cmd"
    if launcher.is_file():
        with launcher.open("rb") as stream:
            match = re.search(rb'"%~dp0\.\.\\([a-f0-9]{10})\\resources\\app\\out\\cli\.js"', stream.read(4096))
        if match:
            root = root / match.group(1).decode("ascii")
    return root / "resources" / "app"


def _client(root: Path) -> _Client | None:
    if not root.is_dir() or root.is_symlink():
        return None
    if sys.platform == "darwin":
        with (root / "Contents/Info.plist").open("rb") as stream:
            info = plistlib.load(stream)
        if not isinstance(info, dict) or info.get("CFBundleIdentifier") != _BUNDLE:
            return None
        executable = info.get("CFBundleExecutable")
        if executable not in ("Electron", "Code"):
            return None
        binary = root / "Contents/MacOS" / executable
        resources = root / "Contents/Resources/app"
        portable = root.parent / "code-portable-data"
    else:
        binary = root / "Code.exe"
        resources = _windows_resources(root)
        portable = root / "data"
    cli = resources / "out/cli.js"
    manifest = resources / "product.json"
    for path in (binary, cli, manifest):
        if not path.is_file() or path.resolve(strict=True) != path:
            return None
    product = json.loads(manifest.read_text("utf-8"))
    if not isinstance(product, dict) or product.get("applicationName") != "code":
        return None
    if product.get("nameLong") != "Visual Studio Code" or product.get("quality") != "stable":
        return None
    if os.access(binary, os.X_OK):
        return _Client(binary, cli, portable)
    return None


def _find_client() -> _Client | None:
    for root in _installation_roots():
        try:
            found = _client(root)
            if found:
                return found
        except (OSError, ValueError, RuntimeError, plistlib.InvalidFileException, ExpatError):
            continue
    return None


def _process_binary(pid: int) -> Path | None:
    if sys.platform == "darwin":
        from AppKit import NSRunningApplication

        app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        if app and app.bundleIdentifier() == _BUNDLE and app.executableURL():
            return Path(app.executableURL().path())
    elif sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32")
        kernel.OpenProcess.restype = wintypes.HANDLE
        handle = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if handle:
            try:
                size = wintypes.DWORD(32768)
                image = ctypes.create_unicode_buffer(size.value)
                if kernel.QueryFullProcessImageNameW(wintypes.HANDLE(handle), 0, image, ctypes.byref(size)):
                    return Path(image.value)
            finally:
                kernel.CloseHandle(wintypes.HANDLE(handle))
    return None


def _mac_argv(buffer: bytearray, end: int) -> list[str]:
    # KERN_PROCARGS2 begins with argc, the executable path and alignment
    # padding. The environment follows argv and must never be interpreted as flags.
    if not 4 < end <= len(buffer):
        return []
    argc = struct.unpack_from("=i", buffer)[0]
    if not 1 <= argc <= 4096:
        return []
    start = buffer.index(0, 4, end)
    while start < end and not buffer[start]:
        start += 1
    argv = []
    for _ in range(argc):
        last = buffer.index(0, start, end)
        argv.append(os.fsdecode(bytes(buffer[start:last])))
        start = last + 1
    return argv


def _process_args(pid: int) -> list[str]:
    if sys.platform == "darwin":
        import ctypes

        query = (ctypes.c_int * 3)(1, 49, pid)  # CTL_KERN, KERN_PROCARGS2
        size = ctypes.c_size_t(os.sysconf("SC_ARG_MAX"))
        if not 0 < size.value <= 16 * 1024 * 1024:
            return []
        buffer = bytearray(size.value)
        data = (ctypes.c_char * len(buffer)).from_buffer(buffer)
        try:
            if ctypes.CDLL(None).sysctl(query, 3, data, ctypes.byref(size), None, 0) != 0:
                return []
            return _mac_argv(buffer, size.value)
        finally:
            ctypes.memset(data, 0, len(buffer))
    if sys.platform == "win32":
        import win32api
        from win32com.client import GetObject

        processes = GetObject("winmgmts:").ExecQuery(f"SELECT CommandLine FROM Win32_Process WHERE ProcessId={pid}")
        lines = [process.CommandLine for process in processes]
        if len(lines) == 1 and lines[0]:
            return win32api.CommandLineToArgv(lines[0])
    return []


def _matches_profile(args: list[str], options: tuple[str, ...]) -> bool:
    """Check both profile arguments exactly, ignoring no duplicate or ambiguous values."""
    seen = {}
    for index, argument in enumerate(args):
        if argument == "--":
            break
        key, separator, value = argument.partition("=")
        if key in ("--type", "--profile-temp", "--transient"):
            return False
        if key in ("--user-data-dir", "--extensions-dir"):
            if key in seen or (not separator and index + 1 >= len(args)):
                return False
            seen[key] = value if separator else args[index + 1]
    return seen == dict(zip(options[::2], options[1::2]))


def is_vscode_process(pid: int, *, profile: Path | None = None) -> bool:
    """Match the foreground binary and, only when isolated, the two host-selected profile directories."""
    if type(pid) is not int or pid <= 0:
        return False
    try:
        binary = _process_binary(pid)
        if binary is None or not any(binary.is_relative_to(root) for root in _installation_roots()):
            return False
        client = _find_client()
        if not client or binary != client.binary:
            return False
        if profile is None:
            return True
        options = _profile_options(client, profile, readonly=True)
        args = _process_args(pid)
        return bool(args and _matches_profile(args[1:], options) and _process_binary(pid) == binary)
    except Exception:
        # Native lookups can fail if a process exits or a desktop is protected.
        return False


def _redirected(path: Path) -> bool:
    info = path.lstat()
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _profile_options(client: _Client, profile: Path | None, readonly: bool) -> tuple[str, ...]:
    if profile is None:
        return ()
    if not profile.is_absolute() or client.portable.exists():
        raise ValueError("invalid_profile")
    if _redirected(profile) or not profile.is_dir():
        raise ValueError("invalid_profile")
    root = profile.resolve(strict=True)
    data, extensions = root / "user-data", root / "extensions"
    for path in (data, extensions):
        try:
            if _redirected(path) or not path.is_dir():
                raise ValueError("invalid_profile")
        except FileNotFoundError:
            if readonly:
                raise
    return "--user-data-dir", str(data), "--extensions-dir", str(extensions)


def _cli_environment() -> dict[str, str]:
    # Keep model credentials, remote CLI routing and Node startup overrides out
    # of the editor and any terminals or extensions it later starts.
    allowed = {
        "HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "LC_CTYPE", "LC_MESSAGES", "SHELL", "PATH", "TMPDIR", "TMP", "TEMP",
        "SYSTEMDRIVE", "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "USERNAME", "USERPROFILE", "JAVA_HOME",
        "HOMEDRIVE", "HOMEPATH", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "PROGRAMFILES",
        "PROGRAMFILES(X86)", "PROGRAMW6432", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE",
    }
    env = {key: value for key, value in os.environ.items() if key.upper() in allowed}
    env["ELECTRON_RUN_AS_NODE"] = "1"
    return env


async def _cli(client: _Client, options: tuple[str, ...], args: tuple[str, ...], stopped: Callable[[], bool]) -> bytes:
    if stopped():
        raise InterruptedError
    if options and sys.platform == "darwin" and not set(args).intersection({"--list-extensions", "--install-extension"}):
        # Temporary profiles can have a private HOME with no login keychain. Keep credentials
        # in memory there and never alter secret storage in the user's ordinary editor.
        options = (*options, "--use-inmemory-secretstorage")
    # The desktop CLI wrappers use the bundled Electron binary as Node. Use
    # the very same entry point directly, including on Windows (no cmd.exe).
    process = await asyncio.create_subprocess_exec(
        str(client.binary), str(client.cli), *options, *args, cwd=client.binary.parent, env=_cli_environment(),
        stdin=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE if "--list-extensions" in args else asyncio.subprocess.DEVNULL,
    )
    task = asyncio.create_task(process.communicate())
    try:
        async with asyncio.timeout(75 if "--install-extension" in args else 15):
            while not task.done():
                if stopped():
                    raise InterruptedError
                await asyncio.wait({task}, timeout=0.1)
            stdout, _ = task.result()
        if stopped():
            raise InterruptedError
        if process.returncode != 0:
            raise OSError("cli_failed")
        return stdout or b""
    finally:
        if process.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                process.kill()
            await process.wait()
        if not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task


async def _extension(
    client: _Client,
    options: tuple[str, ...],
    extension_id: str,
    install: bool,
    stopped: Callable[[], bool],
) -> EditorResult:
    async def installed() -> bool:
        output = await _cli(client, options, ("--list-extensions",), stopped)
        try:
            entries = output.decode("utf-8-sig").strip().splitlines()
        except UnicodeDecodeError as error:
            raise OSError("invalid_listing") from error
        if not all(_valid_id(entry) for entry in entries):
            raise OSError("invalid_listing")
        return extension_id.lower() in {entry.lower() for entry in entries}

    present = await installed()
    if not install or present:
        return EditorResult("verified", "installed" if present else "not_installed", installed=present)
    await _cli(client, options, ("--install-extension", extension_id), stopped)
    if await installed():
        return EditorResult("verified", "installed", installed=True)
    return EditorResult("uncertain", "install_unverified", installed=False)


_RESERVED = re.compile(r"(?:con|prn|aux|nul|conin\$|conout\$|(?:com|lpt)[1-9¹²³])(?:\..*)?", re.I)
_FIELDS = {
    "open": set(),
    "open_folder": {"path"},
    "open_file": {"path", "line", "column"},
    "create_file": {"path", "content"},
    "create_project": {"path", "entry", "content"},
    "search_extension": {"query"},
    "check_extension": {"extension_id"},
    "install_extension": {"extension_id"},
    "command": {"name"},
}


def _parts(path: object, folder: bool) -> tuple[str, ...]:
    if not isinstance(path, str) or not 1 <= len(path) <= 1024 or not path.isprintable():
        raise ValueError("invalid_path")
    if folder and path == ".":
        return ()
    if sys.platform == "win32":
        path = path.replace("\\", "/")
    parts = tuple(path.split("/"))
    if len(parts) > 64 or re.search(r'[\\:*?"<>|]', path):
        raise ValueError("invalid_path")
    for part in parts:
        if not part or part != part.strip() or part.endswith(".") or _RESERVED.fullmatch(part.partition(".")[0].rstrip()):
            raise ValueError("invalid_path")
        if part.startswith(".") and part not in (".gitignore", ".dockerignore", ".editorconfig"):
            raise ValueError("private_path")
    if parts[-1].lower().endswith((".code-workspace", ".lnk", ".vsix")):
        raise ValueError("indirect_target")
    return parts


def valid_relative_path(path: str, folder: bool = False) -> bool:
    """Check syntax only. The executor separately verifies the actual directory tree."""
    try:
        _parts(path, folder)
        return True
    except ValueError:
        return False


def _directory(stack: contextlib.ExitStack, path: Path, parent: int | None) -> int | None:
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        # Hold the directory without FILE_SHARE_DELETE while checking reparse
        # points and creating files. Windows has no directory-relative os.open.
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateFileW.restype = wintypes.HANDLE
        flags = 0x02000000 | 0x00200000  # BACKUP_SEMANTICS | OPEN_REPARSE_POINT
        handle = kernel.CreateFileW(str(path), 0, 3, None, 3, flags, None)
        if handle == wintypes.HANDLE(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        stack.callback(kernel.CloseHandle, wintypes.HANDLE(handle))
    if _redirected(path) or not path.is_dir():
        raise ValueError("unsafe_directory")
    if os.name == "nt":
        return None
    fd = os.open(path if parent is None else path.name, os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    stack.callback(os.close, fd)
    return fd


def _create(path: Path, parent: int | None, data: bytes, stopped: Callable[[], bool]) -> None:
    """Publish a complete file without replacing anything, including a late arrival."""
    if os.path.lexists(path):
        raise FileExistsError
    temp = path.with_name(".jiuwendive-" + secrets.token_hex(12))
    name = temp if parent is None else temp.name
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    if stopped():
        raise InterruptedError
    fd = os.open(name, flags, 0o600, dir_fd=parent)
    moved = False
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
        if stopped():
            raise InterruptedError
        if os.name == "nt":
            os.rename(temp, path)  # Windows rename fails if the destination exists.
            moved = True
        else:
            os.link(name, path.name, src_dir_fd=parent, dst_dir_fd=parent, follow_symlinks=False)
    finally:
        if not moved:
            os.unlink(name, dir_fd=parent)


def _target(
    root: Path,
    parts: tuple[str, ...],
    folder: bool,
    data: bytes | None,
    stopped: Callable[[], bool],
    fresh_project: bool = False,
) -> Path:
    if not root.is_absolute() or _redirected(root) or not root.is_dir():
        raise ValueError("invalid_workspace")
    root = root.resolve(strict=True)
    path = root.joinpath(*parts)
    with contextlib.ExitStack() as stack:
        parent = _directory(stack, root, None)
        current = root
        for part in parts if folder else parts[:-1]:
            current = current / part
            if data is not None:
                if stopped():
                    raise InterruptedError
                if fresh_project:
                    os.mkdir(current if parent is None else part, mode=0o700, dir_fd=parent)
                else:
                    with contextlib.suppress(FileExistsError):
                        os.mkdir(current if parent is None else part, mode=0o700, dir_fd=parent)
            parent = _directory(stack, current, parent)
        if folder:
            return path
        if data is None:
            if _redirected(path) or not path.is_file() or path.stat().st_nlink != 1:
                raise ValueError("unsafe_file")
            return path
        _create(path, parent, data, stopped)
    return path


async def save_offline_tool(workspace: Path, content: str, stopped: Callable[[], bool]) -> str:
    """Publish a fresh offline page without launching an editor, browser or interpreter."""
    if not workspace.is_absolute() or _redirected(workspace) or str(workspace).startswith(("//", "\\\\")):
        raise ValueError("invalid_workspace")
    data = content.encode("utf-8")
    if not 0 < len(data) <= 524288 or b"\0" in data:
        raise ValueError("invalid_content")
    if stopped():
        raise InterruptedError
    # The name is exclusively host-generated. Neither speech nor generated markup
    # contributes a path, even if the request resembles a filename.
    name = f"JD-{secrets.token_hex(8)}.html"
    cancelled = threading.Event()
    try:
        path = await asyncio.to_thread(
            _target, workspace, ("Tools", name), False, data, lambda: cancelled.is_set() or stopped(),
        )
    finally:
        cancelled.set()
    if path.resolve(strict=True) != path:
        raise ValueError("redirected")
    return name


def _file_parameters(action: dict) -> tuple[tuple[str, ...], bytes | None, str]:
    parts = _parts(action.get("path"), action["op"] == "open_folder")
    if action["op"] in ("create_file", "create_project"):
        if action["op"] == "create_project":
            entry = _parts(action.get("entry"), False)
            if len(parts) != 1 or len(entry) != 1 or not infer_language(entry[0]) or not action.get("content"):
                raise ValueError("invalid_project")
            parts += entry
        content = action.get("content", "")
        if not isinstance(content, str) or "\0" in content or len(content) > 524288:
            raise ValueError("invalid_content")
        data = content.encode("utf-8")
        if len(data) > 524288:
            raise ValueError("invalid_content")
        return parts, data, ""
    if "line" in action or "column" in action:
        line, column = action.get("line"), action.get("column", 1)
        if not all(type(index) is int and 1 <= index <= 2147483647 for index in (line, column)):
            raise ValueError("invalid_location")
        return parts, None, f":{line}:{column}"
    return parts, None, ""


async def execute_editor(
    action: dict,
    *,
    workspace: Path | None = None,
    profile: Path | None = None,
    confirmed: bool = False,
    stopped: Callable[[], bool] = lambda: False,
) -> EditorResult:
    """Prepare one guarded input or run a single validated editor operation.

    Args:
        action: Planner data with exactly one operation and its named arguments.
        workspace: Existing absolute directory selected by the host, never the model.
        profile: Optional host-controlled isolation root for data and extensions.
        confirmed: Editor installation and execution consent from this desktop document.
        stopped: Current cancellation or takeover signal, checked before side effects.

    Returns:
        A result for the worker. The caller must not retry unknown outcomes.
    """
    if stopped():
        return EditorResult("interrupted")
    if sys.platform not in ("darwin", "win32"):
        return EditorResult("unavailable", "unsupported_platform")
    op = action.get("op") if isinstance(action, dict) else None
    if not isinstance(op, str) or op not in _FIELDS or action.keys() - _FIELDS[op] - {"op"}:
        return EditorResult("blocked", "invalid_operation")
    if op in ("command", "search_extension"):
        return _input(action, confirmed)
    extension_id = action.get("extension_id")
    if op in ("install_extension", "check_extension"):
        if not _valid_id(extension_id):
            return EditorResult("blocked", "invalid_extension")
        if op == "install_extension" and confirmed is not True:
            return EditorResult("confirm", "install_extension")
    created = False
    try:
        if op in ("open_folder", "open_file", "create_file", "create_project"):
            if workspace is None:
                return EditorResult("unavailable", "workspace_missing")
            parts, data, location = _file_parameters(action)
        client = await asyncio.to_thread(_find_client)
        if stopped():
            return EditorResult("interrupted")
        if not client:
            return EditorResult("unavailable", "client_missing")
        try:
            options = await asyncio.to_thread(_profile_options, client, profile, op == "check_extension")
        except FileNotFoundError:
            return EditorResult("unavailable", "profile_missing")
        if extension_id is not None:
            return await _extension(client, options, extension_id, op == "install_extension", stopped)
        args = ()
        if op != "open":
            cancelled = threading.Event()
            try:
                path = await asyncio.to_thread(
                    _target, workspace, parts, op == "open_folder", data, lambda: cancelled.is_set() or stopped(),
                    op == "create_project",
                )
            finally:
                # Cancelling to_thread alone does not stop a queued filesystem operation.
                cancelled.set()
            created = data is not None
            if path.resolve(strict=True) != path:
                return EditorResult("blocked", "redirected", created=created)
            if op == "open_folder":
                args = (str(path),)
            elif op == "create_project":
                args = ("--new-window", str(path.parent), str(path))
            elif location:
                args = ("--reuse-window", "--goto", str(path) + location)
            else:
                args = ("--reuse-window", str(path))
        await _cli(client, options, args, stopped)
        return EditorResult("requested", op, created=created)
    except InterruptedError:
        return EditorResult("interrupted", created=created)
    except FileExistsError:
        return EditorResult("blocked", "already_exists", created=created)
    except FileNotFoundError:
        if created:
            return EditorResult("uncertain", "open_failed", created=True)
        return EditorResult("unavailable", "missing_path", created=created)
    except (ValueError, RuntimeError):
        return EditorResult("blocked", "invalid_target", created=created)
    except OSError:
        return EditorResult("uncertain", "io_failed", created=created)
