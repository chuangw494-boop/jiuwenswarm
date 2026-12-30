# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Preview or explicitly install a private CPython 3.12 file workspace on macOS and Windows."""

from __future__ import annotations

import argparse
import ctypes
import os
import platform as host
import re
import shlex
import shutil
import stat
import struct
import subprocess
import sys
import sysconfig
from dataclasses import dataclass
from pathlib import Path


_REQUIREMENTS = Path(__file__).absolute().with_name("requirements-jiuwendive-files.txt")
_DOCUMENTS = {"lxml", "Pillow", "pypdfium2", "xlrd"}
_VECTORS = {"numpy", "tokenizers", "onnxruntime"}
_MAC = {"pyobjc-core", "pyobjc-framework-Cocoa", "pyobjc-framework-Quartz"}
_PIN = re.compile(r'([A-Za-z0-9-]+)==([0-9]+(?:\.[0-9]+){1,3})( *; *sys_platform *== *"darwin")?')
_UNSAFE = "路径不是安全的本地文件或目录。Expected a local path without links or redirection."
_EXISTS = "目标已存在，不会覆盖。Destination already exists. Nothing will be overwritten."
_CHANGED = "安装目标或依赖已变化。Installation target or requirements changed."
_BROKEN = "依赖规格无效。Invalid file workspace requirements."
_UNSUPPORTED = (
    "文件工作台需要 64 位 Python，支持 Windows x64、ARM64 和 macOS 13+ Intel、Apple 芯片。"
    "Use 64-bit CPython on Windows x64/ARM64 or macOS 13+ Intel/Apple silicon."
)
_KEYWORDS_ONLY = (
    "此 Python 环境没有匹配的 onnxruntime 预编译包。完整模式需要 macOS 14+ 的原生 ARM64 Python。"
    "可明确加 --keyword-only 仅安装关键词检索。"
    "No compatible onnxruntime wheel. Full mode needs native ARM64 Python on macOS 14+. "
    "Use --keyword-only to explicitly select keyword search."
)
_Id = tuple[int, int]


class _Refusal(Exception):
    """An unmet precondition, without private paths or raw OS error messages."""


@dataclass(frozen=True)
class _Plan:
    platform: str
    runtime: str
    keyword_only: bool
    python: Path
    destination: Path
    home_id: _Id
    parent_id: _Id | None
    packages: tuple[str, ...]

    @property
    def interpreter(self) -> Path:
        return self.destination / ("Scripts/python.exe" if self.platform == "win32" else "bin/python")

    def commands(self) -> tuple[tuple[str, ...], ...]:
        python = (str(self.interpreter), "-I", "-B")
        pip = (*python, "-m", "pip", "--isolated", "--require-virtualenv", "--no-input",
               "--disable-pip-version-check", "--no-cache-dir")
        verify = (
            "import sys, pathlib; "
            "assert sys.prefix != sys.base_prefix and pathlib.Path(sys.prefix).samefile('.'); "
            "from lxml import etree; from PIL import Image; import sqlite3, pypdfium2, xlrd"
        )
        if not self.keyword_only:
            verify += "; import numpy, tokenizers, onnxruntime"
        if self.platform == "darwin":
            verify += "; import objc, Foundation, Quartz"
        return (
            (str(self.python), "-I", "-B", "-m", "venv", "--copies", str(self.destination)),
            (*pip, "install", "--index-url", "https://pypi.org/simple", "--only-binary=:all:",
             "--no-compile", *self.packages),
            (*pip, "check"),
            (*python, "-c", verify),
        )


def _local_volume(path: Path, platform: str) -> bool:
    """Reject mapped drives on Windows and nonlocal mounts on Darwin."""
    if platform == "win32":
        drive_type = ctypes.WinDLL("kernel32", use_last_error=True).GetDriveTypeW
        drive_type.argtypes = (ctypes.c_wchar_p,)
        drive_type.restype = ctypes.c_uint
        return drive_type(path.anchor) in {2, 3, 6}  # Removable, fixed or RAM disk.
    # Darwin statvfs only reports read-only and nosuid. Use statfs64's
    # f_flags after bsize, iosize, five counters, fsid, owner and type.
    query = ctypes.CDLL("/usr/lib/libSystem.B.dylib", use_errno=True).statfs64
    query.argtypes = (ctypes.c_char_p, ctypes.c_void_p)
    query.restype = ctypes.c_int
    data = ctypes.create_string_buffer(4096)
    if query(os.fsencode(path), data) != 0:
        return False
    return bool(struct.unpack_from("=II5Q2i3I", data)[-1] & 0x1000)  # MNT_LOCAL


def _check_path(path: Path, platform: str, *, directory: bool) -> os.stat_result:
    """Check all existing components without following symlinks or Windows junctions."""
    if (not path.is_absolute() or ".." in path.parts or not str(path).isprintable()
            or str(path).startswith(("//", "\\\\"))):
        raise _Refusal(_UNSAFE)
    if platform == "win32" and not _local_volume(path, platform):
        raise _Refusal(_UNSAFE)
    for part in (*reversed(path.parents), path):
        info = part.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise _Refusal(_UNSAFE)
        if part == path and not directory:
            if not stat.S_ISREG(info.st_mode):
                raise _Refusal(_UNSAFE)
        elif not stat.S_ISDIR(info.st_mode):
            raise _Refusal(_UNSAFE)
    if platform == "darwin" and not _local_volume(path, platform):
        raise _Refusal(_UNSAFE)
    return info


def _directory(path: Path, platform: str) -> _Id:
    info = _check_path(path, platform, directory=True)
    if platform == "darwin" and os.name == "posix" and (info.st_uid != os.getuid() or info.st_mode & 0o022):
        raise _Refusal(_UNSAFE)
    return info.st_dev, info.st_ino


def _packages(path: Path, platform: str, *, keyword_only: bool) -> tuple[str, ...]:
    """Accept only known pinned wheels. Do not give pip a mutable options file."""
    info = _check_path(path, platform, directory=False)
    if info.st_size > 4096 or info.st_nlink != 1:
        raise _Refusal(_BROKEN)
    with path.open("rb") as stream:
        if not os.path.samestat(info, os.fstat(stream.fileno())):
            raise _Refusal(_CHANGED)
        data = stream.read(4097)
    if len(data) > 4096:
        raise _Refusal(_BROKEN)
    seen = set()
    packages = []
    for line in data.decode("utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        match = _PIN.fullmatch(line)
        if not match or match[1] in seen or bool(match[3]) != (match[1] in _MAC):
            raise _Refusal(_BROKEN)
        seen.add(match[1])
        if (platform != "darwin" and match[3]) or (keyword_only and match[1] in _VECTORS):
            continue
        packages.append(f"{match[1]}=={match[2]}")
    if seen != _DOCUMENTS | _VECTORS | _MAC:
        raise _Refusal(_BROKEN)
    return tuple(packages)


def _runtime(platform: str, *, keyword_only: bool) -> str:
    """Check the current interpreter ABI against the published CPython 3.12 wheel targets."""
    if struct.calcsize("P") != 8:
        raise _Refusal(_UNSUPPORTED)
    if platform == "win32":
        # The OS can run an emulated Python. Use that interpreter's wheel target.
        tag = sysconfig.get_platform().lower()
        targets = {"win-amd64": "Windows x64", "win-arm64": "Windows ARM64"}
        if tag not in targets:
            raise _Refusal(_UNSUPPORTED)
        return targets[tag]
    # On universal2 installations machine() identifies the running slice, including Rosetta.
    architecture = host.machine().lower()
    release = host.mac_ver()[0]
    version = re.fullmatch(r"([0-9]{1,3})(?:\.[0-9]+){0,2}", release)
    if not version or architecture not in {"arm64", "x86_64"} or int(version[1]) < 13:
        raise _Refusal(_UNSUPPORTED)
    if not keyword_only and (architecture != "arm64" or int(version[1]) < 14):
        raise _Refusal(_KEYWORDS_ONLY)
    return f"macOS {release} {architecture}"


def _plan(*, keyword_only: bool = False) -> _Plan:
    platform = sys.platform
    if platform not in {"darwin", "win32"} or sys.implementation.name != "cpython" or sys.version_info[:2] != (3, 12):
        raise _Refusal("请使用 macOS 或 Windows 上的 CPython 3.12。Use CPython 3.12 on macOS or Windows.")
    runtime = _runtime(platform, keyword_only=keyword_only)
    home = Path.home()
    home_id = _directory(home, platform)
    parent = home / ".jiuwendive"
    try:
        parent_id = _directory(parent, platform)
    except FileNotFoundError:
        parent_id = None
    destination = parent / "files-venv"
    try:
        destination.lstat()
    except FileNotFoundError:
        pass
    else:
        raise _Refusal(_EXISTS)
    # Use the canonical running Python, never a command found through PATH.
    python = Path(sys.executable).resolve(strict=True)
    _check_path(python, platform, directory=False)
    packages = _packages(_REQUIREMENTS, platform, keyword_only=keyword_only)
    return _Plan(platform, runtime, keyword_only, python, destination, home_id, parent_id, packages)


def _preview(plan: _Plan) -> None:
    print("文件工作台安装计划 / File workspace installation plan")
    print(plan.runtime)
    if plan.keyword_only:
        print("仅关键词检索，不启用向量检索。Keyword search only, without vector search.")
    else:
        print("关键词检索和向量运行库，向量检索需另备模型。Keyword and vector runtime. Supply the model separately.")
    print(plan.destination)
    print("将从 PyPI 下载以下软件包及其依赖，仅安装 wheel 包。")
    print("Download the following packages and their dependencies from PyPI as wheels only.")
    print("不下载模型，不修改系统 PATH。No model downloads or system PATH changes.")
    if plan.platform == "win32":
        print("Windows OCR 需另备 Tesseract 和语言包。Windows OCR requires existing Tesseract language data.")
    else:
        print("macOS OCR 使用系统 Vision。macOS OCR uses the system Vision framework.")
    render = subprocess.list2cmdline if plan.platform == "win32" else shlex.join
    for command in plan.commands():
        print(render(command))


def _confirmed() -> bool:
    if not sys.stdin or not sys.stdout or not sys.stdin.isatty() or not sys.stdout.isatty():
        return False
    try:
        return input("请输入 INSTALL 确认安装。Type INSTALL to proceed. ") == "INSTALL"
    except EOFError:
        return False


def _child_environment(work: Path, platform: str) -> dict[str, str]:
    """Do not forward user Python paths, indexes, credentials or a global installation target."""
    private = str(work)
    env = {
        "HOME": private, "USERPROFILE": private, "TMP": private, "TEMP": private, "TMPDIR": private,
        "PIP_CONFIG_FILE": os.devnull, "HF_HUB_OFFLINE": "1", "HF_HUB_DISABLE_TELEMETRY": "1",
        "TOKENIZERS_PARALLELISM": "false",
    }
    if platform == "win32":
        for key in ("SystemRoot", "WINDIR", "PROCESSOR_ARCHITECTURE", "SYSTEMDRIVE"):
            if key in os.environ:
                env[key] = os.environ[key]
        env.update(APPDATA=private, LOCALAPPDATA=private)
    return env


def _venv_identity(plan: _Plan) -> tuple[_Id, ...]:
    """Check the copy, configuration and pip destination before using the private interpreter."""
    config = plan.destination / "pyvenv.cfg"
    site = "Lib/site-packages" if plan.platform == "win32" else "lib/python3.12/site-packages"
    binary = _check_path(plan.interpreter, plan.platform, directory=False)
    settings = _check_path(config, plan.platform, directory=False)
    packages = _check_path(plan.destination / site, plan.platform, directory=True)
    if binary.st_nlink != 1 or settings.st_nlink != 1 or settings.st_size > 16384:
        raise _Refusal(_UNSAFE)
    with config.open("rb") as stream:
        if not os.path.samestat(settings, os.fstat(stream.fileno())):
            raise _Refusal(_CHANGED)
        flags = [line.strip().lower() for line in stream.read(16385).splitlines()
                 if line.strip().lower().startswith(b"include-system-site-packages")]
    if flags != [b"include-system-site-packages = false"]:
        raise _Refusal(_UNSAFE)
    return tuple((info.st_dev, info.st_ino) for info in (binary, settings, packages))


def _install(plan: _Plan) -> None:
    """Reserve a fresh directory and remove only our own unfinished environment on failure."""
    if _plan(keyword_only=plan.keyword_only) != plan:
        raise _Refusal(_CHANGED)
    destination = plan.destination
    parent = destination.parent
    work = destination / ".install-tmp"
    platform = plan.platform
    parent_id = plan.parent_id
    destination_id = None
    finished = False

    def verify() -> None:
        if (_directory(parent.parent, platform) != plan.home_id or _directory(parent, platform) != parent_id
                or (destination_id and _directory(destination, platform) != destination_id)):
            raise _Refusal(_CHANGED)

    try:
        if parent_id is None:
            parent.mkdir(mode=0o700)
            parent_id = _directory(parent, platform)
        verify()
        # Venv entry-point scripts contain absolute paths. Create in place,
        # without clearing an existing environment or moving a completed one.
        destination.mkdir(mode=0o700)
        destination_id = _directory(destination, platform)
        work.mkdir(mode=0o700)
        work_id = _directory(work, platform)
        child_env = _child_environment(work, platform)
        venv_id = None
        for command in plan.commands():
            verify()
            if _directory(work, platform) != work_id:
                raise _Refusal(_CHANGED)
            if venv_id is not None and _venv_identity(plan) != venv_id:
                raise _Refusal(_CHANGED)
            subprocess.run(
                command, cwd=destination, env=child_env, check=True, shell=False,
                stdin=subprocess.DEVNULL, timeout=900,
            )
            if venv_id is None:
                verify()
                venv_id = _venv_identity(plan)
        verify()
        if _directory(work, platform) != work_id or _venv_identity(plan) != venv_id:
            raise _Refusal(_CHANGED)
        shutil.rmtree(work)
        finished = True
    finally:
        if not finished and parent_id is not None:
            try:
                verify()
                if destination_id is not None:
                    shutil.rmtree(destination)
                if plan.parent_id is None:
                    parent.rmdir()  # Never recursively remove the shared application directory.
            except (OSError, _Refusal):
                print("无法安全完成清理，请核对目标。Cleanup incomplete. Check the destination.", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    """Show a read-only plan by default. Installation also needs a fresh interactive confirmation."""
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--install", action="store_true", help="终端确认后安装 / Install after terminal confirmation")
    parser.add_argument("--keyword-only", action="store_true", help="仅安装关键词检索 / Omit vector dependencies")
    args = parser.parse_args(argv)
    try:
        plan = _plan(keyword_only=args.keyword_only)
        _preview(plan)
        if not args.install:
            flags = "--keyword-only --install" if plan.keyword_only else "--install"
            print(f"仅预览。安装需加 {flags} 并手动确认。Preview only. Use {flags} and confirm in the terminal.")
            return 0
        if not _confirmed():
            print("未获交互确认，已取消。Cancelled without interactive confirmation.", file=sys.stderr)
            return 1
        _install(plan)
        if plan.keyword_only:
            print("已验证关键词检索环境。Keyword search environment verified.")
        else:
            print("已验证文件工作台环境。File workspace verified.")
        print(plan.interpreter)
        return 0
    except KeyboardInterrupt:
        print("安装已中断。Interrupted.", file=sys.stderr)
        return 130
    except _Refusal as error:
        print(error, file=sys.stderr)
        return 2
    except subprocess.SubprocessError:
        print("环境创建或依赖验证失败。Environment creation or dependency verification failed.", file=sys.stderr)
        return 1
    except (AttributeError, OSError, UnicodeError, RuntimeError):
        print("无法验证本地安装位置或文件。Could not verify local installation paths or files.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
