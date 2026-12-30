# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Only simulate subprocesses in disposable homes. Never create a real venv or contact an index."""

from __future__ import annotations

import ctypes
import os
import stat
import struct
import subprocess
import sys
from pathlib import Path, PureWindowsPath
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from scripts import setup_jiuwendive_files as installer

pytestmark = pytest.mark.unit
_REQUIRED = (
    "lxml==6.1.3", "Pillow==12.3.0", "pypdfium2==5.15.2", "xlrd==2.0.2", "numpy==2.5.5",
    "tokenizers==0.23.3", "onnxruntime==1.32.0",
)
_APPLE = ("pyobjc-core==13.1", "pyobjc-framework-Cocoa==13.1", "pyobjc-framework-Quartz==13.1")


@pytest.fixture
def machine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    home = tmp_path / "test home"
    home.mkdir(mode=0o700)
    parent = home / ".jiuwendive"
    destination = parent / "files-venv"
    source = tmp_path / "Python 3.12"
    source.write_bytes(b"fake")
    pins = tmp_path / "requirements.txt"
    pins.write_bytes(installer._REQUIREMENTS.read_bytes())
    runtime = SimpleNamespace(
        platform="darwin", executable=str(source), version_info=(3, 12, 0),
        implementation=SimpleNamespace(name="cpython"),
        stdin=SimpleNamespace(isatty=Mock(return_value=True)),
        stdout=SimpleNamespace(isatty=Mock(return_value=True)), stderr=installer.sys.stderr,
    )
    host = SimpleNamespace(
        machine=Mock(return_value="arm64"), mac_ver=Mock(return_value=("14.0", ("", "", ""), "arm64")),
        get_platform=Mock(return_value="win-amd64"),
    )
    answer = Mock(return_value="INSTALL")
    run = Mock(side_effect=AssertionError("no authorized subprocess"))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("PIP_EXTRA_INDEX_URL", "https://untrusted.invalid")
    monkeypatch.setenv("PIP_TARGET", "/elsewhere")
    monkeypatch.setenv("PYTHONPATH", "/elsewhere")
    monkeypatch.setenv("OPENAI_API_KEY", "private-credential")
    monkeypatch.setattr(installer, "_REQUIREMENTS", pins)
    monkeypatch.setattr(installer, "sys", runtime)
    monkeypatch.setattr(installer, "host", host)
    monkeypatch.setattr(installer, "sysconfig", host)
    monkeypatch.setattr(installer, "_local_volume", Mock(return_value=True))
    monkeypatch.setattr(installer.subprocess, "run", run)
    monkeypatch.setattr("builtins.input", answer)
    return SimpleNamespace(
        home=home, parent=parent, destination=destination, source=source, pins=pins,
        sys=runtime, answer=answer, run=run, host=host,
    )


def _fake_venv(machine: SimpleNamespace) -> Path:
    target = machine.destination / ("Scripts/python.exe" if machine.sys.platform == "win32" else "bin/python")
    target.parent.mkdir()
    target.write_bytes(b"simulated private interpreter")
    site = "Lib/site-packages" if machine.sys.platform == "win32" else "lib/python3.12/site-packages"
    (machine.destination / site).mkdir(parents=True)
    (machine.destination / "pyvenv.cfg").write_text("include-system-site-packages = false\n", encoding="ascii")
    return target


@pytest.mark.parametrize("platform", ["darwin", "win32"])
def test_preview_is_read_only_and_shows_every_package_and_command(
    machine: SimpleNamespace, platform: str, capsys: pytest.CaptureFixture[str],
) -> None:
    machine.sys.platform = platform
    expected = installer._plan()
    assert installer.main([]) == 0
    preview = capsys.readouterr().out
    assert "Preview only" in preview and "--install" in preview and "PyPI" in preview
    assert str(machine.destination) in preview and not machine.parent.exists()
    assert expected.packages == _REQUIRED + (_APPLE if platform == "darwin" else ())
    assert all(name in preview for name in expected.packages)
    assert ("Vision" in preview) == (platform == "darwin")
    assert ("Tesseract" in preview) == (platform == "win32")
    assert "--copies" in preview and "--only-binary=:all:" in preview and "private-credential" not in preview
    machine.answer.assert_not_called()
    machine.run.assert_not_called()


@pytest.mark.parametrize("platform", ["darwin", "win32"])
def test_explicit_approval_runs_only_the_previewed_commands_inside_a_fresh_venv(
    machine: SimpleNamespace, platform: str,
) -> None:
    machine.sys.platform = platform
    expected = installer._plan()
    before = dict(os.environ)

    def simulate(
        command: tuple[str, ...], *, cwd: Path, env: dict[str, str], check: bool, shell: bool, stdin: int, timeout: int,
    ) -> None:
        assert machine.answer.call_count == 1
        assert cwd == machine.destination and check is True
        assert shell is False and stdin == subprocess.DEVNULL
        assert timeout > 0
        assert env["PIP_CONFIG_FILE"] == os.devnull and env["HF_HUB_OFFLINE"] == "1"
        assert Path(env["HOME"]).parent == machine.destination
        assert {"PATH", "PIP_TARGET", "PIP_EXTRA_INDEX_URL", "PYTHONPATH", "OPENAI_API_KEY"}.isdisjoint(env)
        if machine.run.call_count == 1:
            assert command[0] == str(machine.source.resolve()) and "--copies" in command and "--clear" not in command
            assert _fake_venv(machine) == expected.interpreter
        else:
            assert command[:3] == (str(expected.interpreter), "-I", "-B")

    machine.run.side_effect = simulate
    assert installer.main(["--install"]) == 0
    assert tuple(call.args[0] for call in machine.run.call_args_list) == expected.commands()
    _, install, check, verify = expected.commands()
    assert "--only-binary=:all:" in install and "--isolated" in install and "--require-virtualenv" in install
    assert "--no-input" in install and "--no-cache-dir" in install
    assert install[-len(expected.packages):] == expected.packages and check[-1] == "check"
    assert ("import objc" in verify[-1]) == (platform == "darwin")
    assert set(machine.parent.iterdir()) == {machine.destination}
    assert not (machine.destination / ".install-tmp").exists()
    assert dict(os.environ) == before
    assert installer.main(["--install"]) == 2
    assert machine.answer.call_count == 1 and machine.run.call_count == 4


@pytest.mark.parametrize("response", ["", "yes", "install", "INSTALL ", " INSTALL", "INSTALL\n", "取消", "EOF"])
def test_refusal_and_eof_do_not_create_the_application_directory(machine: SimpleNamespace, response: str) -> None:
    if response == "EOF":
        machine.answer.side_effect = EOFError
    else:
        machine.answer.return_value = response
    assert installer.main(["--install"]) == 1
    assert not machine.parent.exists()
    machine.run.assert_not_called()


@pytest.mark.parametrize("stream", ["stdin", "stdout"])
def test_non_interactive_pipes_cannot_grant_consent(machine: SimpleNamespace, stream: str) -> None:
    getattr(machine.sys, stream).isatty.return_value = False
    assert installer.main(["--install"]) == 1
    assert not machine.parent.exists()
    machine.answer.assert_not_called()
    machine.run.assert_not_called()


@pytest.mark.parametrize("invalid", ["--yes", "--i", "--install=true", "--target=/tmp/test"])
def test_no_redirect_or_auto_approval_flags(machine: SimpleNamespace, invalid: str) -> None:
    with pytest.raises(SystemExit):
        installer.main([invalid])
    assert not machine.parent.exists()
    machine.answer.assert_not_called()
    machine.run.assert_not_called()


@pytest.mark.parametrize(("platform", "version", "implementation"), [
    ("linux", (3, 12), "cpython"), ("darwin", (3, 11), "cpython"), ("win32", (3, 13), "cpython"),
    ("win32", (3, 12), "pypy"),
])
def test_unsupported_runtime_never_reaches_confirmation(
    machine: SimpleNamespace, platform: str, version: tuple[int, int], implementation: str,
) -> None:
    machine.sys.platform = platform
    machine.sys.version_info = version
    machine.sys.implementation.name = implementation
    assert installer.main(["--install"]) == 2
    machine.answer.assert_not_called()
    machine.run.assert_not_called()


@pytest.mark.parametrize("stage", [1, 2, 3, 4])
@pytest.mark.parametrize("failure", ["dependency", "interrupt", "timeout"])
@pytest.mark.parametrize("existing_parent", [False, True])
def test_every_partial_failure_stops_and_cleans_only_the_owned_tree(
    machine: SimpleNamespace, stage: int, failure: str, existing_parent: bool,
) -> None:
    if existing_parent:
        machine.parent.mkdir(mode=0o700)
        (machine.parent / "keep.txt").write_bytes(b"keep")

    def simulate(
        command: tuple[str, ...], *, cwd: Path, env: dict[str, str], check: bool, shell: bool, stdin: int, timeout: int,
    ) -> None:
        if machine.run.call_count == 1:
            _fake_venv(machine)
        if machine.run.call_count == stage:
            if failure == "interrupt":
                raise KeyboardInterrupt
            if failure == "timeout":
                raise subprocess.TimeoutExpired("fake", timeout=1)
            raise subprocess.CalledProcessError(1, "fake")

    machine.run.side_effect = simulate
    assert installer.main(["--install"]) == (130 if failure == "interrupt" else 1)
    assert machine.run.call_count == stage and not machine.destination.exists()
    if existing_parent:
        assert (machine.parent / "keep.txt").read_bytes() == b"keep"
    else:
        assert not machine.parent.exists()


@pytest.mark.parametrize("target", ["root_file", "file", "directory", "empty_directory"])
def test_existing_destinations_are_never_updated_or_cleared(machine: SimpleNamespace, target: str) -> None:
    path = machine.destination
    if target == "root_file":
        path = machine.parent
    elif target.endswith("directory"):
        path.mkdir(mode=0o700, parents=True)
        path = path / "keep.txt"
    else:
        machine.parent.mkdir(mode=0o700)
    if target != "empty_directory":
        path.write_bytes(b"keep")
    assert installer.main(["--install"]) == 2
    if target == "empty_directory":
        assert machine.destination.is_dir() and not list(machine.destination.iterdir())
    else:
        assert path.read_bytes() == b"keep"
    machine.answer.assert_not_called()
    machine.run.assert_not_called()


@pytest.mark.skipif(os.name == "nt", reason="Windows link creation may need an elevated account.")
@pytest.mark.parametrize("target", ["home", "parent", "destination", "dangling", "requirements"])
def test_links_never_reach_another_location(machine: SimpleNamespace, target: str) -> None:
    elsewhere = machine.home.parent / "elsewhere"
    elsewhere.mkdir()
    if target == "home":
        machine.home.rmdir()
        machine.home.symlink_to(elsewhere, target_is_directory=True)
    elif target == "parent":
        machine.parent.symlink_to(elsewhere, target_is_directory=True)
    elif target == "requirements":
        machine.pins.rename(elsewhere / "pins")
        machine.pins.symlink_to(elsewhere / "pins")
    else:
        machine.parent.mkdir()
        machine.destination.symlink_to(elsewhere if target == "destination" else elsewhere / "absent")
    before = list(elsewhere.iterdir())
    assert installer.main(["--install"]) == 2
    assert list(elsewhere.iterdir()) == before
    machine.answer.assert_not_called()
    machine.run.assert_not_called()


def test_windows_junction_is_not_a_valid_parent(machine: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    machine.sys.platform = "win32"
    machine.parent.mkdir()
    original = Path.lstat

    def lstat(path: Path) -> os.stat_result:
        if path == machine.parent:
            return SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
        return original(path)

    monkeypatch.setattr(Path, "lstat", lstat)
    assert installer.main(["--install"]) == 2
    machine.answer.assert_not_called()
    machine.run.assert_not_called()


@pytest.mark.parametrize("platform", ["darwin", "win32"])
def test_nonlocal_filesystems_are_rejected_even_with_an_ordinary_looking_path(
    machine: SimpleNamespace, platform: str,
) -> None:
    machine.sys.platform = platform
    installer._local_volume.return_value = False
    assert installer.main(["--install"]) == 2
    machine.answer.assert_not_called()
    machine.run.assert_not_called()


@pytest.mark.parametrize("path", [r"\\server\share\user", r"\\?\UNC\server\share", r"\\.\C:\folder"])
def test_windows_unc_and_device_paths_are_rejected_before_lookup(path: str) -> None:
    with pytest.raises(installer._Refusal):
        installer._check_path(PureWindowsPath(path), "win32", directory=True)


def test_volume_checks_distinguish_local_from_mapped_or_remote_mounts(monkeypatch: pytest.MonkeyPatch) -> None:
    drive = Mock(return_value=4)
    monkeypatch.setattr(ctypes, "WinDLL", Mock(return_value=SimpleNamespace(GetDriveTypeW=drive)), raising=False)
    path = PureWindowsPath("Z:/Users/Local")
    assert not installer._local_volume(path, "win32")
    drive.return_value = 3
    assert installer._local_volume(path, "win32")
    drive.assert_called_with("Z:\\")
    status = Mock(return_value=0)
    monkeypatch.setattr(ctypes, "CDLL", Mock(return_value=SimpleNamespace(statfs64=status)))
    assert not installer._local_volume(Path("/Volumes/share"), "darwin")

    def local(path: bytes, destination: ctypes.Array) -> int:
        struct.pack_into("=I", destination, 64, 0x1000)
        return 0

    status.side_effect = local
    assert installer._local_volume(Path("/Users/test"), "darwin")


@pytest.mark.parametrize("extra", [
    "--extra-index-url https://untrusted.invalid", "-r another.txt", "lxml==6.1.3", "unknown==1.0",
    "Pillow @ https://example.invalid/wheel", "Pillow>=10", "openai==1.0", "x" * 4096,
])
def test_requirements_cannot_add_instructions_or_other_packages(machine: SimpleNamespace, extra: str) -> None:
    with machine.pins.open("a", encoding="utf-8") as stream:
        stream.write(extra + "\n")
    assert installer.main(["--install"]) == 2
    machine.answer.assert_not_called()
    machine.run.assert_not_called()


@pytest.mark.parametrize("change", ["requirements", "destination"])
def test_approval_cannot_survive_a_changed_plan(machine: SimpleNamespace, change: str) -> None:
    def confirm(prompt: str) -> str:
        if change == "destination":
            machine.destination.mkdir(parents=True)
            (machine.destination / "keep.txt").write_bytes(b"keep")
        else:
            machine.pins.write_bytes(machine.pins.read_bytes().replace(b"6.1.3", b"6.1.4"))
        return "INSTALL"

    machine.answer.side_effect = confirm
    assert installer.main(["--install"]) == 2
    if change == "destination":
        assert (machine.destination / "keep.txt").read_bytes() == b"keep"
    else:
        assert not machine.parent.exists()
    machine.run.assert_not_called()


def test_directory_swap_during_install_does_not_remove_the_replacement(machine: SimpleNamespace) -> None:
    def replaced(
        command: tuple[str, ...], *, cwd: Path, env: dict[str, str], check: bool, shell: bool, stdin: int, timeout: int,
    ) -> None:
        _fake_venv(machine)
        machine.destination.rename(machine.parent / "displaced")
        machine.destination.mkdir(mode=0o700)
        (machine.destination / "keep.txt").write_bytes(b"keep")

    machine.run.side_effect = replaced
    assert installer.main(["--install"]) == 2
    machine.run.assert_called_once()
    assert (machine.destination / "keep.txt").read_bytes() == b"keep"


@pytest.mark.skipif(os.name == "nt", reason="Windows link creation may need an elevated account.")
def test_redirected_venv_interpreter_is_not_started(machine: SimpleNamespace) -> None:
    def replaced(
        command: tuple[str, ...], *, cwd: Path, env: dict[str, str], check: bool, shell: bool, stdin: int, timeout: int,
    ) -> None:
        python = _fake_venv(machine)
        python.unlink()
        python.symlink_to(machine.source)

    machine.run.side_effect = replaced
    assert installer.main(["--install"]) == 2
    machine.run.assert_called_once()
    assert machine.source.read_bytes() == b"fake"
    assert not machine.destination.exists()


@pytest.mark.skipif(sys.platform not in {"darwin", "win32"}, reason="Native local volume metadata is platform specific.")
def test_native_volume_metadata_for_the_private_temporary_directory(tmp_path: Path) -> None:
    assert installer._local_volume(tmp_path, sys.platform)


@pytest.mark.parametrize("flag", ["true", "false\ninclude-system-site-packages = true", ""])
def test_broken_venv_is_rejected_before_pip_can_start(machine: SimpleNamespace, flag: str) -> None:
    def changed(
        command: tuple[str, ...], *, cwd: Path, env: dict[str, str], check: bool, shell: bool, stdin: int, timeout: int,
    ) -> None:
        _fake_venv(machine)
        (cwd / "pyvenv.cfg").write_text("include-system-site-packages = " + flag + "\n", encoding="utf-8")

    machine.run.side_effect = changed
    assert installer.main(["--install"]) == 2
    assert not machine.destination.exists()
    machine.run.assert_called_once()


@pytest.mark.skipif(os.name == "nt", reason="Windows link creation may need an elevated account.")
def test_pip_never_receives_a_redirected_site_packages_directory(machine: SimpleNamespace) -> None:
    elsewhere = machine.home / "another environment"
    elsewhere.mkdir()
    (elsewhere / "keep.txt").write_bytes(b"keep")

    def redirected(
        command: tuple[str, ...], *, cwd: Path, env: dict[str, str], check: bool, shell: bool, stdin: int, timeout: int,
    ) -> None:
        _fake_venv(machine)
        site = cwd / "lib/python3.12/site-packages"
        site.rmdir()
        site.symlink_to(elsewhere, target_is_directory=True)

    machine.run.side_effect = redirected
    assert installer.main(["--install"]) == 2
    machine.run.assert_called_once()
    assert not machine.destination.exists()
    assert (elsewhere / "keep.txt").read_bytes() == b"keep"


@pytest.mark.parametrize(("target", "name"), [
    ("win-amd64", "Windows x64"), ("win-arm64", "Windows ARM64"),
])
@pytest.mark.parametrize("keyword_only", [True, False])
def test_windows_wheel_profile_uses_the_python_abi_not_the_host_cpu(
    machine: SimpleNamespace, target: str, name: str, keyword_only: bool,
) -> None:
    machine.sys.platform = "win32"
    machine.host.get_platform.return_value = target
    machine.host.machine.return_value = "x86_64" if target == "win-arm64" else "ARM64"
    plan = installer._plan(keyword_only=keyword_only)
    assert plan.runtime == name
    assert plan.packages == (_REQUIRED[:4] if keyword_only else _REQUIRED)
    assert "import objc" not in plan.commands()[-1][-1]
    machine.host.machine.assert_not_called()
    machine.host.mac_ver.assert_not_called()
    machine.run.assert_not_called()


@pytest.mark.parametrize(("architecture", "version"), [
    ("x86_64", "13.0"), ("x86_64", "15.6.1"), ("x86_64", "26.1"), ("arm64", "13.7.8"),
])
def test_unavailable_vector_wheels_fail_before_consent_without_an_implicit_fallback(
    machine: SimpleNamespace, architecture: str, version: str, capsys: pytest.CaptureFixture[str],
) -> None:
    machine.sys.stderr = sys.stderr
    machine.host.machine.return_value = architecture
    machine.host.mac_ver.return_value = (version, (), "arm64")
    for argv in ([], ["--install"]):
        assert installer.main(argv) == 2
        error = capsys.readouterr().err
        assert "onnxruntime" in error and "--keyword-only" in error
    assert installer.main(["--keyword-only"]) == 0
    preview = capsys.readouterr().out
    assert f"macOS {version} {architecture}" in preview
    assert "Keyword search only" in preview and "--keyword-only --install" in preview
    assert all(pin in preview for pin in _REQUIRED[:4] + _APPLE)
    assert all(name not in preview for name in ("numpy", "tokenizers", "onnxruntime"))
    assert not machine.parent.exists()
    machine.answer.assert_not_called()
    machine.run.assert_not_called()


@pytest.mark.parametrize(("system", "architecture", "version"), [
    ("darwin", "arm64", "12.7"), ("darwin", "x86_64", "10.15.7"), ("darwin", "i386", "14.0"),
    ("darwin", "arm64", ""), ("darwin", "arm64", "14.invalid"), ("darwin", "unknown", "26.0"),
    ("win32", "win32", ""), ("win32", "win-arm32", ""), ("win32", "unknown", ""),
])
def test_unavailable_document_wheels_never_create_a_partial_environment(
    machine: SimpleNamespace, system: str, architecture: str, version: str, capsys: pytest.CaptureFixture[str],
) -> None:
    machine.sys.stderr = sys.stderr
    machine.sys.platform = system
    machine.host.machine.return_value = architecture
    machine.host.mac_ver.return_value = (version, (), "arm64")
    machine.host.get_platform.return_value = architecture
    for argv in (["--install"], ["--keyword-only", "--install"]):
        assert installer.main(argv) == 2
        error = capsys.readouterr().err
        assert "macOS 13+" in error and "--keyword-only" not in error
    assert not machine.parent.exists()
    machine.answer.assert_not_called()
    machine.run.assert_not_called()


@pytest.mark.parametrize("system", ["darwin", "win32"])
def test_32_bit_python_cannot_use_64_bit_wheels_on_a_64_bit_os(
    machine: SimpleNamespace, system: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    machine.sys.platform = system
    monkeypatch.setattr(installer, "struct", SimpleNamespace(calcsize=Mock(return_value=4)))
    assert installer.main(["--keyword-only", "--install"]) == 2
    machine.answer.assert_not_called()
    machine.run.assert_not_called()


@pytest.mark.parametrize("system", ["darwin", "win32"])
def test_keyword_only_install_uses_its_own_verified_plan_and_still_needs_consent(
    machine: SimpleNamespace, system: str, capsys: pytest.CaptureFixture[str],
) -> None:
    machine.sys.platform = system
    machine.host.machine.return_value = "x86_64"
    expected = installer._plan(keyword_only=True)
    assert expected.keyword_only
    assert expected.packages == _REQUIRED[:4] + (_APPLE if system == "darwin" else ())
    args = ["--keyword-only", "--install"]
    machine.answer.return_value = ""
    assert installer.main(args) == 1
    assert not machine.parent.exists()
    machine.run.assert_not_called()

    def simulate(
        command: tuple[str, ...], *, cwd: Path, env: dict[str, str], check: bool, shell: bool, stdin: int, timeout: int,
    ) -> None:
        assert machine.answer.call_count == 2
        assert cwd == machine.destination and not shell
        if machine.run.call_count == 1:
            _fake_venv(machine)

    machine.answer.return_value = "INSTALL"
    machine.run.side_effect = simulate
    assert installer.main(args) == 0
    assert tuple(call.args[0] for call in machine.run.call_args_list) == expected.commands()
    verify = expected.commands()[-1][-1]
    assert "sqlite3" in verify and "pypdfium2" in verify and "xlrd" in verify
    assert ("import objc" in verify) == (system == "darwin")
    assert all(name not in verify for name in ("numpy", "tokenizers", "onnxruntime"))
    assert "Keyword search environment verified" in capsys.readouterr().out


def test_recheck_the_authorized_platform_even_when_the_package_lists_are_identical(machine: SimpleNamespace) -> None:
    machine.sys.platform = "win32"

    def replace_interpreter(prompt: str) -> str:
        machine.host.get_platform.return_value = "win-arm64"
        return "INSTALL"

    machine.answer.side_effect = replace_interpreter
    assert installer.main(["--install"]) == 2
    assert not machine.parent.exists()
    machine.run.assert_not_called()


def test_keyword_only_does_not_skip_requirement_integrity_checks(machine: SimpleNamespace) -> None:
    machine.pins.write_bytes(machine.pins.read_bytes().replace(b"onnxruntime==1.32.0", b"--extra-index-url bad"))
    assert installer.main(["--keyword-only", "--install"]) == 2
    machine.answer.assert_not_called()
    machine.run.assert_not_called()
