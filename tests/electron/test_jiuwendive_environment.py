# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Verify read-only tool discovery and single-use environment approvals without running installers."""

from __future__ import annotations

import asyncio
import ctypes
import json
import os
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from jiuwenswarm.channels.desktop.electron import jiuwendive_environment as env

pytestmark = pytest.mark.unit


def _binary(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"fake development tool")
    path.chmod(0o755)
    return path


@pytest.fixture
def machine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    home = tmp_path / "home"
    root = tmp_path / "homebrew"
    workspace = tmp_path / "project"
    workspace.mkdir()
    monkeypatch.setattr(env, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("PATH", str(workspace))
    monkeypatch.setenv("JIUWENDIVE_WORKSPACE", str(workspace))
    monkeypatch.setenv("JAVA_HOME", str(workspace / "jdk"))
    monkeypatch.setattr(env, "_MAC_PREFIXES", (root,))
    monkeypatch.setattr(env, "_mac_dirs", lambda tool: iter(((root / "bin", root),)))
    monkeypatch.setenv("ProgramFiles", str(tmp_path / "Program Files"))
    monkeypatch.setenv("ProgramW6432", str(tmp_path / "Program Files"))
    monkeypatch.setenv("LOCALAPPDATA", str(home / "AppData/Local"))
    spawn = AsyncMock(side_effect=AssertionError("Unapproved process"))
    monkeypatch.setattr(env.asyncio, "create_subprocess_exec", spawn)
    return SimpleNamespace(root=root, home=home, workspace=workspace, spawn=spawn)


def _brew(machine: SimpleNamespace) -> Path:
    _binary(machine.root / "Library/Homebrew/brew.sh")
    return _binary(machine.root / "bin/brew")


def _success(machine: SimpleNamespace, code: int = 0) -> None:
    machine.spawn.side_effect = None
    machine.spawn.return_value = SimpleNamespace(returncode=code, wait=AsyncMock(return_value=code))


@pytest.mark.parametrize(("text", "tool"), [
    ("请帮我安装 Python 开发环境。", "python"),
    ("检查一下 Node.js 开发环境", "node"),
    ("配置 JAVA_HOME", "java"),
    ("请设置 Git 的 PATH", "git"),
    ("给我搭建 Go 语言开发环境", "go"),
    ("please set up my Rust toolchain", "rust"),
    ("install npm", "node"),
    ("check the Java development environment", "java"),
    ("configure Python 3", "python"),
    ("安装 Python 插件", ""),
    ("install Python in Visual Studio Code", ""),
    ("如何安装 Python？", ""),
    ("不要安装 Python", ""),
    ("install Git?", ""),
    ("install Git and run it", ""),
    ("check out git", ""),
    ("安装 Git\n安装 Python", ""),
    ("配置 Java 环境变量并写入 ~/.zshrc", ""),
    ("修复 Python 的报错", ""),
    ("install Python; echo ok", ""),
])
def test_only_explicit_single_tool_requests_are_matched(text: str, tool: str) -> None:
    assert env.plan_environment_speech(text) == tool


@pytest.mark.parametrize(("tool", "name"), [
    ("python", "python3"), ("node", "node"), ("git", "git"), ("go", "go"), ("rust", "rustc"),
])
async def test_discovery_is_read_only_and_does_not_require_an_installer(
    machine: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, tool: str, name: str,
) -> None:
    binary = _binary(machine.root / "bin" / name)
    monkeypatch.setenv("PATH", str(binary.parent))
    before = dict(os.environ)
    plan = env.plan_environment(tool, zh=False)
    assert plan.action == "ready" and plan.executable == str(binary)
    assert (await env.execute_environment(plan)).status == "ready"
    assert not plan.updates and not plan.args and dict(os.environ) == before
    assert not machine.home.exists()
    machine.spawn.assert_not_called()


async def test_java_approval_is_limited_to_this_child_process(machine: SimpleNamespace) -> None:
    javac = _binary(machine.root / "bin/javac")
    _binary(machine.root / "bin/java")
    _binary(machine.workspace / "javac")
    before = dict(os.environ)
    plan = env.plan_environment("java", overrides={"SECRET": "not-a-real-key"})
    assert plan.action == "path" and plan.executable == str(javac)
    assert plan.payload()["updates"] == {"PATH": str(javac.parent), "JAVA_HOME": str(machine.root)}
    assert str(machine.workspace) not in json.dumps(plan.payload())
    assert "not-a-real-key" not in repr(plan)
    result = await env.execute_environment(plan, approved_id=plan.id)
    assert result.status == "ready" and result.updates == dict(plan.updates)
    assert env.plan_environment("java", overrides=result.updates).action == "ready"
    assert env.plan_environment("java").action == "path"
    assert (await env.execute_environment(plan, approved_id=plan.id)).status == "denied"
    assert dict(os.environ) == before
    machine.spawn.assert_not_called()


async def test_only_missing_variable_is_requested(machine: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    javac = _binary(machine.root / "bin/javac")
    _binary(machine.root / "bin/java")
    monkeypatch.setenv("PATH", str(javac.parent))
    plan = env.plan_environment("java")
    assert dict(plan.updates) == {"JAVA_HOME": str(machine.root)}
    result = await env.execute_environment(plan, approved_id=plan.id)
    assert result.updates == {"JAVA_HOME": str(machine.root)}
    machine.spawn.assert_not_called()


async def test_unapproved_or_reconstructed_plans_do_nothing(machine: SimpleNamespace) -> None:
    _brew(machine)
    for token in (None, "", "yes", env.plan_environment("node").id):
        plan = env.plan_environment("node")
        assert plan.action == "install"
        assert (await env.execute_environment(plan, approved_id=token)).status == "denied"
        assert (await env.execute_environment(plan, approved_id=plan.id)).status == "denied"
    plan = env.plan_environment("node")
    altered = replace(plan, args=("install", "untrusted"))
    assert (await env.execute_environment(altered, approved_id=plan.id)).status == "denied"
    assert not machine.home.exists()
    machine.spawn.assert_not_called()


@pytest.mark.parametrize("change", ["expired", "manager", "tool", "stopped"])
async def test_stale_or_cancelled_authorization_cannot_start_an_installer(
    machine: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, change: str,
) -> None:
    manager = _brew(machine)
    plan = env.plan_environment("node")
    if change == "expired":
        monkeypatch.setattr(env, "time", SimpleNamespace(monotonic=lambda: plan._expires))
    if change == "manager":
        manager.write_bytes(b"changed")
    if change == "tool":
        _binary(machine.root / "bin/node")
    result = await env.execute_environment(plan, approved_id=plan.id, stopped=lambda: change == "stopped")
    assert result.status == ("interrupted" if change == "stopped" else "stale")
    assert not result.updates
    machine.spawn.assert_not_called()


def test_path_lookalikes_and_incomplete_brew_are_not_accepted(machine: SimpleNamespace) -> None:
    _binary(machine.workspace / "git")
    _binary(machine.workspace / "brew")
    _binary(machine.root / "bin/brew")
    assert env.plan_environment("git").action == "unavailable"
    assert env.plan_environment("git; echo shell").action == "unavailable"
    machine.spawn.assert_not_called()


def test_workspace_cannot_be_a_trusted_install_root(machine: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    _brew(machine)
    _binary(machine.root / "bin/node")
    monkeypatch.setenv("JIUWENDIVE_WORKSPACE", str(machine.root))
    assert env.plan_environment("node").action == "unavailable"
    machine.spawn.assert_not_called()


@pytest.mark.skipif(os.name == "nt", reason="Creating Windows symlinks requires a host privilege.")
def test_symlink_escaping_install_root_is_rejected(machine: SimpleNamespace) -> None:
    fake = _binary(machine.workspace / "node")
    (machine.root / "bin").mkdir(parents=True)
    (machine.root / "bin/node").symlink_to(fake)
    assert env.plan_environment("node").action == "unavailable"
    machine.spawn.assert_not_called()


async def test_installation_and_environment_change_require_two_distinct_approvals(
    machine: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    manager = _brew(machine)
    old_bin = tmp_path / "unrelated"
    monkeypatch.setenv("PATH", os.pathsep.join((str(machine.workspace), ".", str(old_bin))))
    for key in ("MODEL_API_KEY", "OPENAI_API_KEY", "BASH_ENV", "HOMEBREW_BREW_GIT_REMOTE", "HTTPS_PROXY"):
        monkeypatch.setenv(key, "sensitive-value")
    before = dict(os.environ)
    plan = env.plan_environment("python")
    assert plan.args == ("install", "--formula", "homebrew/core/python@3.13")
    payload = plan.payload()
    payload["args"].append("--unsafe-flag")
    assert "sensitive-value" not in json.dumps(payload)

    async def install() -> int:
        _binary(machine.root / "bin/python3")
        return 0

    machine.spawn.side_effect = None
    machine.spawn.return_value = SimpleNamespace(returncode=0, wait=install)
    outcomes = await asyncio.gather(
        env.execute_environment(plan, approved_id=plan.id), env.execute_environment(plan, approved_id=plan.id),
    )
    assert sorted(result.status for result in outcomes) == ["denied", "needs_path"]
    assert all(not result.updates for result in outcomes)
    assert machine.spawn.await_count == 1
    args, options = machine.spawn.await_args
    assert args == (str(manager), *plan.args)
    assert options["cwd"] == manager.parent
    assert "sensitive-value" not in repr(options["env"])
    assert str(machine.workspace) not in options["env"]["PATH"]
    assert options["stdin"] == options["stdout"] == options["stderr"] == asyncio.subprocess.DEVNULL
    assert options["start_new_session"] and not options.get("shell")
    next_plan = env.plan_environment("python")
    assert next_plan.action == "path"
    assert (await env.execute_environment(next_plan, approved_id=plan.id)).status == "denied"
    approved = env.plan_environment("python")
    result = await env.execute_environment(approved, approved_id=approved.id)
    assert result.status == "ready"
    assert result.updates == {"PATH": os.pathsep.join((str(machine.root / "bin"), str(old_bin)))}
    assert dict(os.environ) == before


@pytest.mark.parametrize("failure", ["missing", "exit_code", "launch_error"])
async def test_no_false_success_or_automatic_retry_after_unverified_installation(
    machine: SimpleNamespace, failure: str,
) -> None:
    _brew(machine)
    _success(machine, 1 if failure == "exit_code" else 0)
    if failure == "launch_error":
        machine.spawn.side_effect = OSError("redacted-child-details")
    plan = env.plan_environment("rust", zh=False)
    result = await env.execute_environment(plan, approved_id=plan.id)
    assert result.status == "uncertain" and not result.updates
    assert "redacted-child-details" not in result.detail
    assert machine.spawn.await_count == 1


@pytest.mark.parametrize("reason", ["stopped", "timeout", "cancelled"])
async def test_interruption_reaps_the_installer(
    machine: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, reason: str,
) -> None:
    _brew(machine)
    plan = env.plan_environment("go")
    running = asyncio.Event()
    finished = asyncio.Event()
    process = SimpleNamespace(pid=0, returncode=None)

    async def wait() -> int:
        running.set()
        await finished.wait()
        return -1

    def kill(installer: SimpleNamespace) -> None:
        assert installer is process
        installer.returncode = -1
        finished.set()

    process.wait = AsyncMock(side_effect=wait)
    machine.spawn.side_effect = None
    machine.spawn.return_value = process
    cleanup = Mock(side_effect=kill)
    monkeypatch.setattr(env, "_kill_installer", cleanup)
    if reason == "timeout":
        monkeypatch.setattr(env, "_INSTALL_TIMEOUT", 0.01)
    task = asyncio.create_task(env.execute_environment(
        plan, approved_id=plan.id, stopped=lambda: reason == "stopped" and running.is_set(),
    ))
    await asyncio.wait_for(running.wait(), 1)
    if reason == "cancelled":
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    else:
        assert (await asyncio.wait_for(task, 1)).status == "interrupted"
    cleanup.assert_called_once_with(process)
    assert process.wait.await_count == 2 and finished.is_set()


def _app_installer(monkeypatch: pytest.MonkeyPatch, package: str) -> Path:
    # Simulate the registered Microsoft package family API, not a PATH alias.
    directory = Path(os.environ["ProgramFiles"]) / "WindowsApps" / package

    def lookup(family: str, count: object, names: object, size: object, buffer: object) -> int:
        assert family == "Microsoft.DesktopAppInstaller_8wekyb3d8bbwe"
        if names is None:
            count._obj.value = 1
            size._obj.value = len(package) + 1
            return 122
        names[0] = package
        return 0

    def get_path(name: str, size: object, path: object) -> int:
        assert name == package
        path.value = str(directory)
        return 0

    kernel = SimpleNamespace(GetPackagesByPackageFamily=lookup, GetPackagePathByFullName=get_path)
    monkeypatch.setattr(ctypes, "WinDLL", Mock(return_value=kernel), raising=False)
    return _binary(directory / "winget.exe")


async def test_windows_uses_registered_winget_and_an_exact_id_only(
    machine: SimpleNamespace, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(env, "sys", SimpleNamespace(platform="win32"))
    manager = _app_installer(monkeypatch, "Microsoft.DesktopAppInstaller_1.2.3.4_x64__8wekyb3d8bbwe")
    _binary(machine.workspace / "winget.exe")
    monkeypatch.setenv("MODEL_API_KEY", "never-inherit")
    git = Path(os.environ["ProgramFiles"]) / "Git/cmd/git.exe"
    monkeypatch.setenv("PATH", f"{machine.workspace};{git.parent}")
    plan = env.plan_environment("git", zh=False)
    assert plan.action == "install" and plan.executable == str(manager)
    assert plan.args == ("install", "--id", "Git.Git", "--exact", "--source", "winget", "--no-upgrade", "--interactive")

    async def install() -> int:
        _binary(git)
        return 0

    machine.spawn.side_effect = None
    machine.spawn.return_value = SimpleNamespace(returncode=0, wait=install)
    assert (await env.execute_environment(plan, approved_id=plan.id)).status == "ready"
    args, options = machine.spawn.await_args
    assert args == (str(manager), *plan.args)
    assert "never-inherit" not in repr(options["env"])
    assert not options.get("shell")


def test_windows_ignores_lookalike_package_and_alias(
    machine: SimpleNamespace, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(env, "sys", SimpleNamespace(platform="win32"))
    _app_installer(monkeypatch, "Microsoft.DesktopAppInstaller_1.2.3.4_x64__differentpublisher")
    _binary(machine.workspace / "winget.exe")
    assert env.plan_environment("python").action == "unavailable"
    machine.spawn.assert_not_called()


async def test_windows_jdk_already_installed_in_program_files(
    machine: SimpleNamespace, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(env, "sys", SimpleNamespace(platform="win32"))
    jdk = Path(os.environ["ProgramFiles"]) / "Eclipse Adoptium/jdk-21"
    _binary(jdk / "bin/javac.exe")
    _binary(jdk / "bin/java.exe")
    plan = env.plan_environment("java")
    assert plan.action == "path" and not plan.args
    result = await env.execute_environment(plan, approved_id=plan.id)
    assert result.status == "ready"
    assert result.updates == {"PATH": str(jdk / "bin"), "JAVA_HOME": str(jdk)}
    machine.spawn.assert_not_called()


@pytest.mark.parametrize(("speech", "tool", "inspect"), [
    ("在 VS Code 中配置 Python 开发环境", "python", False),
    ("在我的 VS Code 里面核验 Python 环境", "python", True),
    ("请帮我在 VS Code 里检查 Python 开发环境", "python", True),
    ("在 VSCode 中检测 Python 是否已经安装", "python", True),
    ("在 VS 扣德 中配置派森环境", "python", False),
    ("请为 Visual Studio Code 安装 Python 运行环境", "python", False),
    ("配置 VS Code 的 Python 解释器", "python", False),
    ("配置 Python 环境用于 VS Code", "python", False),
    ("请核查 VS Code 里的 JAVA_HOME 是否配置好", "java", True),
    ("给安卓工作室配置 Java 运行环境", "java", False),
    ("在 IntelliJ IDEA 里配置环境变量 JAVA_HOME", "java", False),
    ("在 DevEco Studio 检查 Node.js 开发环境是否正常？", "node", True),
    ("在 Xcode 中检查 Git", "git", True),
    ("在 Cursor 中设置 Go 的 PATH", "go", False),
    ("In VS Code, please inspect the Python environment.", "python", True),
    ("Please check whether Python is installed in Visual Studio Code?", "python", True),
    ("Please, in PyCharm, verify the Python interpreter.", "python", True),
    ("Set up Python for VS Code", "python", False),
    ("Check VS Code's Python environment", "python", True),
    ("Configure Visual Studio Code’s Python development environment", "python", False),
    ("Install the Python development environment in Visual Studio Code", "python", False),
    ("Configure the Java development environment for Android Studio", "java", False),
    ("Verify if the Java environment is ready in IntelliJ IDEA", "java", True),
    ("Check if Node.js is installed in DevEco Studio", "node", True),
    ("Set up the local Rust toolchain for RustRover", "rust", False),
    ("ｖｅｒｉｆｙ Ｐｙｔｈｏｎ ｉｎ ＶＳ Ｃｏｄｅ", "python", True),
])
def test_editor_context_preserves_the_exact_environment_intent(speech: str, tool: str, inspect: bool) -> None:
    assert env.environment_request(speech) == env.EnvironmentRequest(tool, inspect)
    assert env.plan_environment_speech(speech) == tool


@pytest.mark.parametrize("speech", [
    "在 VS Code 中安装 Python", "安装 Python in Visual Studio Code", "Install Python in VS Code",
    "在 VS Code 中安装 Python 插件", "在 VS Code 搜索 Python 开发环境",
    "安装 VS Code 的 Python 扩展", "检查 VS Code 的 ms-python.python 插件是否安装",
    "在 VS Code 中配置 PYTHONPATH", "在 VS Code 里配置 Python 的 JAVA_HOME",
    "在 VS Code 中不要配置 Python 环境", "取消在 VS Code 中安装 Python 开发环境",
    "如何在 VS Code 里配置 Java 环境", "在 VS Code 中安装 Python 开发环境？",
    "在 VS Code 中配置 Python 环境并运行代码", "先打开 VS Code 然后安装 Python 环境",
    "在 VS Code 里同时配置 Python 和 Node.js 环境", "在 VS Code 配置 Python 环境给 Cursor",
    "在我的浏览器里配置 Python 开发环境", "输入“在 VS Code 配置 Python 环境”",
    "Install the Python extension in VS Code", "Configure Python for any editor", "Verify Python, then install it",
    "Set up Git in VS Code and run tests", "Install Python environment in VS Code?",
    "Do not install the Python environment in VS Code", "in VS Code install Python; echo test",
    "In VS Code configure Python for PyCharm", "In VS Code check out Git", "Check Gitinstalled in VS Code",
    "In VS Code\nconfigure Python", "setup pythonenvironment in VS Code",
])
def test_non_environment_and_compound_editor_requests_never_trigger_setup(speech: str) -> None:
    assert env.environment_request(speech) is None
    assert env.plan_environment_speech(speech) == ""


@pytest.mark.parametrize("tool", ["python", "java", "node", "git", "go", "rust"])
@pytest.mark.parametrize("zh", [True, False])
@pytest.mark.parametrize("changes", [(), (("PATH", "/secret/bin"),)])
def test_read_only_guidance_offers_a_reusable_instruction_without_private_paths(
    tool: str, zh: bool, changes: tuple[tuple[str, str], ...],
) -> None:
    query = env.EnvironmentRequest(tool, True)
    guidance = query.guidance(changes, zh)
    begin, end = ("「", "」") if zh else ("“", "”")
    proposed = guidance.partition(begin)[2].partition(end)[0]
    assert "/secret/" not in guidance and "approved" not in guidance
    assert env.environment_request(proposed) == env.EnvironmentRequest(tool, False)


@pytest.mark.parametrize("zh", [True, False])
async def test_process_change_explicitly_distinguishes_existing_editors(
    machine: SimpleNamespace, zh: bool,
) -> None:
    _binary(machine.root / "bin/python3")
    before = dict(os.environ)
    plan = env.plan_environment("python", zh=zh)
    assert plan.action == "path"
    approved = await env.execute_environment(plan, approved_id=plan.id)
    assert approved.status == "ready" and approved.updates == {"PATH": str(machine.root / "bin")}
    assert ("新启动" in approved.detail and "旧环境" in approved.detail) if zh else (
        "new jiuwendive workers" in approved.detail and "Open editors" in approved.detail
    )
    assert dict(os.environ) == before
    machine.spawn.assert_not_called()
