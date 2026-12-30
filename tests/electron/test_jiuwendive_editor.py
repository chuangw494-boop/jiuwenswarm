# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Exercise the editor adapter with temporary trees and synthetic CLI processes."""

from __future__ import annotations

import asyncio
import contextlib
import ctypes
import json
import os
import plistlib
import struct
import sys
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from jiuwenswarm.channels.desktop.electron import jiuwendive_editor as editor

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def cli(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    """Never discover or execute the developer's editor, even on an unexpected code path."""
    mock = AsyncMock(return_value=_process())
    monkeypatch.setattr(editor, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(editor, "_installation_roots", lambda: ())
    monkeypatch.setattr(editor.asyncio, "create_subprocess_exec", mock)
    return mock


def _process(output: bytes = b"", code: int = 0) -> SimpleNamespace:
    return SimpleNamespace(
        returncode=code, communicate=AsyncMock(return_value=(output, None)), wait=AsyncMock(), kill=Mock(),
    )


def _install(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, platform: str, version: str = "") -> Path:
    editor.sys.platform = platform
    if platform == "darwin":
        root = tmp_path / "Applications" / "Visual Studio Code.app"
        binary = root / "Contents/MacOS/Electron"
        resources = root / "Contents/Resources/app"
        resources.mkdir(parents=True)
        (root / "Contents/Info.plist").write_bytes(plistlib.dumps({
            "CFBundleIdentifier": "com.microsoft.VSCode", "CFBundleExecutable": binary.name,
        }))
    else:
        root = tmp_path / "Programs" / "Microsoft VS Code"
        binary = root / "Code.exe"
        resources = root / version / "resources/app"
        resources.mkdir(parents=True)
        if version:
            (root / "bin").mkdir()
            (root / "bin/code.cmd").write_text(
                rf'"%~dp0..\Code.exe" "%~dp0..\{version}\resources\app\out\cli.js" %*', encoding="utf-8",
            )
    binary.parent.mkdir(parents=True, exist_ok=True)
    binary.touch()
    binary.chmod(0o700)
    (resources / "product.json").write_text(json.dumps({
        "applicationName": "code", "nameLong": "Visual Studio Code", "quality": "stable",
    }), encoding="utf-8")
    (resources / "out").mkdir()
    (resources / "out/cli.js").touch()
    monkeypatch.setattr(editor, "_installation_roots", lambda: (root,))
    return root


@pytest.fixture
def app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    return _install(tmp_path, monkeypatch, "darwin")


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    project = tmp_path / "本地 Project"
    project.mkdir()
    return project


@pytest.mark.parametrize("name", [
    "Visual Studio Code", "VISUALSTUDIOCODE", "Visual Studio Code.app", "VsCoDe", "vs code", "VS-Code",
    "  V S Code ", "ｖｓ ｃｏｄｅ", "维艾斯扣德", "微爱思扣的", "V艾斯Code", "威艾斯口得", "VS扣德",
    "visual studio coat", "visual studio co", "visuo studio code", "v s coat", "v s 寇德", "为爱思寇德",
    "唯爱思寇", "威爱思抠的", "v s cot", "vs cotly", "vs coally", "versus co", "vs 酷德", "微爱思哭的",
])
def test_alias_matches_whole_name_and_utterance(name: str) -> None:
    assert editor.is_vscode(name)
    assert editor.mentions_vscode(f"请帮我打开{name}，再切换到扩展视图")
    assert editor.mentions_vscode(f"Please open {name} for me")


@pytest.mark.parametrize("other", [
    "Visual Studio", "Visual Studio 2022", "Studio Code", "VS", "code", "code.exe", "VSCodium", "VS Codex",
    "Visual Studio Code Insiders", "vscode-insiders", "vscode.dev", "/tmp/vscode", "xvscode", "vscode.exe",
    "code review", "vs code网页版", "未知编辑器", "VSCO", "V S Codium", "Xcode", "v s codi",
    "Visual studi", "ep co", "bstore", "p scoo",
])
def test_false_aliases_and_other_products(other: str) -> None:
    assert not editor.is_vscode(other)
    assert not editor.mentions_vscode(other)


def test_mention_alone_is_not_a_launch_request() -> None:
    assert editor.mentions_vscode("不要打开 VS Code")
    assert not editor.is_vscode("不要打开 VS Code")
    assert not editor.is_vscode("VSCode; other")


def test_remove_just_the_first_alias_preserves_original_case_and_text() -> None:
    utterance = "在 ＶＳ Ｃｏｄｅ 中打开  Src/HelloWorld.tsx 和 VS Code 的帮助。"
    assert editor.remove_vscode_reference(utterance) == "在  中打开  Src/HelloWorld.tsx 和 VS Code 的帮助。"
    assert editor.remove_vscode_reference("Open MyVSCode.py") == "Open MyVSCode.py"
    assert editor.remove_vscode_reference("Please open VS Code.") == "Please open ."


@pytest.mark.parametrize(("filename", "language"), [
    ("src/程序.py", "Python"), (r"app\index.TS", "TypeScript"), ("main.cpp", "C++"), ("程序.cs", "C#"),
    ("lib.go", "Go"), ("app.rs", "Rust"), ("项目.java", "Java"), ("页面.html", "HTML"),
    ("server.mjs", "JavaScript"), ("README.md", "Markdown"), ("Dockerfile", "Dockerfile"),
    ("Makefile", "Makefile"), ("main", ""), ("demo.py.unspecified", ""), ("thing.h", ""),
])
def test_language_is_a_filename_hint(filename: str, language: str) -> None:
    assert editor.infer_language(filename) == language


@pytest.mark.parametrize(("text", "extension_id"), [
    ("帮我安装 ms-python.python，装好之后打开扩展", "ms-python.python"),
    ("install esbenp.prettier-vscode", "esbenp.prettier-vscode"),
    ("安装插件 dbaeumer.vscode-eslint", "dbaeumer.vscode-eslint"),
    ("安装 ms-python点python 插件", "ms-python.python"),
    ("请安装插件 ms-pyThon 点 python", "ms-python.python"),
    ("装 Python", ""), ("安装 3 点 12", ""), ("安装 a点b点c", ""), ("安装 foo点vsix", ""),
    ("安装 Python 扩展", ""), ("安装 foo.bar 或 someone.else", ""),
    ("install ./publisher.name", ""), ("install foo.vsix", ""), ("install user.foo@1.0.0", ""),
    ("install publisher.name.extension", ""), ("install https://example.org/ext", ""),
])
def test_extension_literal_is_not_an_installation_guess(text: str, extension_id: str) -> None:
    assert editor.extension_id_in(text) == extension_id


def test_planner_guidance_is_bilingual() -> None:
    for zh, guard in ((True, "用户确认"), (False, "user confirmation")):
        guidance = editor.editor_guidance(zh)
        assert guard in guidance
        assert all(op in guidance for op in ("search_extension", "create_file", "build", "run", "debug"))


@pytest.mark.parametrize(("platform", "version"), [("darwin", ""), ("win32", ""), ("win32", "ab1234cdef")])
async def test_launch_bundled_cli_without_shell_or_worker_secrets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cli: AsyncMock, platform: str, version: str,
) -> None:
    root = _install(tmp_path, monkeypatch, platform, version)
    binary = root / ("Contents/MacOS/Electron" if platform == "darwin" else "Code.exe")
    resources = root / "Contents/Resources" if platform == "darwin" else root / version / "resources"
    for key in ("OPENSKYDIVE_PROVIDER", "OPENAI_API_KEY", "VSCODE_IPC_HOOK_CLI", "VSCODE_PORTABLE", "NODE_OPTIONS"):
        monkeypatch.setenv(key, "private-sentinel")
    outcome = await editor.execute_editor({"op": "open"})
    assert outcome.status == "requested"
    assert cli.await_args.args == (str(binary), str(resources / "app/out/cli.js"))
    assert not cli.await_args.kwargs.get("shell")
    assert cli.await_args.kwargs["stdin"] == asyncio.subprocess.DEVNULL
    assert cli.await_args.kwargs["stderr"] == asyncio.subprocess.DEVNULL
    assert cli.await_args.kwargs["env"]["ELECTRON_RUN_AS_NODE"] == "1"
    assert "private-sentinel" not in cli.await_args.kwargs["env"].values()
    monkeypatch.setattr(editor, "_process_binary", lambda pid: binary if pid == 200 else tmp_path / binary.name)
    assert editor.is_vscode_process(200)
    assert not editor.is_vscode_process(201)
    assert not editor.is_vscode_process(0)


@pytest.mark.parametrize("component", ["bundle", "product", "binary", "cli"])
async def test_missing_or_wrong_client_has_no_effect(
    component: str, app: Path, workspace: Path, cli: AsyncMock,
) -> None:
    if component == "bundle":
        (app / "Contents/Info.plist").write_bytes(plistlib.dumps({"CFBundleIdentifier": "com.example.other"}))
    elif component == "product":
        (app / "Contents/Resources/app/product.json").write_text('{"quality":"insider"}', encoding="utf-8")
    elif component == "binary":
        (app / "Contents/MacOS/Electron").unlink()
    else:
        (app / "Contents/Resources/app/out/cli.js").unlink()
    result = await editor.execute_editor({"op": "create_file", "path": "example.py"}, workspace=workspace)
    assert result.status == "unavailable" and result.reason == "client_missing"
    assert not list(workspace.iterdir())
    cli.assert_not_awaited()


async def test_no_path_probe_or_fallback_to_unverified_code(
    workspace: Path, monkeypatch: pytest.MonkeyPatch, cli: AsyncMock,
) -> None:
    monkeypatch.setenv("PATH", str(workspace))
    (workspace / "code").touch(mode=0o700)
    result = await editor.execute_editor({"op": "open"})
    assert result.status == "unavailable"
    cli.assert_not_awaited()


async def test_host_controls_profile_and_readonly_does_not_create_directories(
    app: Path, tmp_path: Path, cli: AsyncMock,
) -> None:
    profile = tmp_path / "isolated"
    profile.mkdir()
    action = {"op": "check_extension", "extension_id": "ms-python.python"}
    missing = await editor.execute_editor(action, profile=profile)
    assert missing.reason == "profile_missing"
    assert not list(profile.iterdir())
    cli.assert_not_awaited()
    for name in ("user-data", "extensions"):
        (profile / name).mkdir()
    result = await editor.execute_editor(action, profile=profile)
    assert result.status == "verified" and result.installed is False
    assert cli.await_args.args[2:] == (
        "--user-data-dir", str(profile / "user-data"), "--extensions-dir", str(profile / "extensions"),
        "--list-extensions",
    )
    await editor.execute_editor({"op": "open"}, profile=profile)
    assert cli.await_args.args[-1] == "--use-inmemory-secretstorage"
    await editor.execute_editor({"op": "open"})
    assert "--use-inmemory-secretstorage" not in cli.await_args.args


@pytest.mark.parametrize("action", [
    {"op": "open", "profile": "/tmp"}, {"op": "open", "args": ["--new-window"]},
    {"op": "open_folder", "path": ".", "workspace": "/tmp"}, {"op": "run", "shell": "build"},
    {"op": "install_extension", "extension_id": "some.publisher", "confirmed": True},
    {"op": "command", "name": "workbench.action.terminal.sendSequence"}, {"op": "command", "name": []},
    {"op": "command", "name": "run", "command": "untrusted"}, {"op": []}, {}, None,
])
async def test_planner_cannot_smuggle_authority_or_commands(action: dict, app: Path, cli: AsyncMock) -> None:
    result = await editor.execute_editor(action, confirmed=True)
    assert result.status == "blocked"
    cli.assert_not_awaited()


async def test_new_project_uses_an_exclusive_fresh_folder_and_opens_the_entry(
    app: Path, workspace: Path, cli: AsyncMock,
) -> None:
    action = dict(op="create_project", path="Demo", entry="index.html", content="<h1>Hi</h1>")
    target = workspace / "Demo"
    result = await editor.execute_editor(action, workspace=workspace)
    assert result.created and result.status == "requested"
    assert (target / "index.html").read_text() == action["content"]
    assert cli.await_args.args[2:] == ("--new-window", str(target), str(target / "index.html"))
    result = await editor.execute_editor(action | {"entry": "main.py"}, workspace=workspace)
    assert not result.created and result.reason == "already_exists" and not (target / "main.py").exists()
    cli.assert_awaited_once()


@pytest.mark.parametrize("patch", [
    {"entry": ".vscode/tasks.json"}, {"path": "../Demo"}, {"path": "a/b"}, {"path": ".git"},
    {"entry": "x.vsix"}, {"entry": "x.lnk"}, {"content": ""}, {"entry": "../../a.py"},
])
async def test_unsafe_or_incomplete_project_is_not_created(
    patch: dict, app: Path, workspace: Path, cli: AsyncMock,
) -> None:
    action = dict(op="create_project", path="Demo", entry="main.py", content="print('Hello')") | patch
    result = await editor.execute_editor(action, workspace=workspace)
    assert not result.created and not (workspace / "Demo").exists()
    cli.assert_not_awaited()


@pytest.mark.parametrize("name", [
    "src/入口.py", "src/index.ts", "lib/main.c", "nested/C++/foo.cpp", "网页/index.html", "docs/read me.md",
    "README", "Makefile", ".gitignore", "config.yaml", "sample.custom-format", "a & b $(example).txt",
])
async def test_new_file_keeps_exact_name_and_bytes(name: str, app: Path, workspace: Path, cli: AsyncMock) -> None:
    content = "multiline\r\n中文 'shell-like' $(example) %PATH%\n"
    action = {"op": "create_file", "path": name, "content": content}
    result = await editor.execute_editor(action, workspace=workspace)
    assert result.status == "requested" and result.created
    assert (workspace / name).read_bytes() == content.encode("utf-8")
    assert cli.await_args.args[2:] == ("--reuse-window", str(workspace / name))
    assert content not in repr(cli.await_args)
    assert content not in repr(result)
    duplicate = await editor.execute_editor({"op": "create_file", "path": name}, workspace=workspace)
    assert duplicate.status == "blocked" and duplicate.reason == "already_exists" and not duplicate.created
    assert (workspace / name).read_bytes() == content.encode("utf-8")
    assert cli.await_count == 1


async def test_windows_relative_path_is_supported_without_batch_parsing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, workspace: Path, cli: AsyncMock,
) -> None:
    _install(tmp_path, monkeypatch, "win32")
    action = {"op": "create_file", "path": r"src\%HOME% & (x).cs"}
    result = await editor.execute_editor(action, workspace=workspace)
    assert result.created
    expected = workspace / "src" / "%HOME% & (x).cs"
    assert expected.read_bytes() == b""
    assert cli.await_args.args[-1] == str(expected)


@pytest.mark.parametrize("name", [
    "", ".", "..", "../outside.py", "/absolute.txt", "x/../../out.txt", "x/./file", "a//file", "trailing.",
    "filename \n", "file\u202eevil", "file\0bad", "a/b/", " x", "path/file.txt:ads", "C:/code/name",
    r"C:\code\name", r"\\server\directory\share", r"src\..\..\outside", "file:stream", "COM1", "nul.txt",
    "conout$.txt", "foo/LPT9.json", ".git/config", ".vscode/tasks.json", ".env", ".ssh/config",
    "project.code-workspace", "shortcut.LNK", "package.vsix", ["file"],
])
async def test_malformed_and_indirect_paths_are_rejected_before_any_creation(
    name: object, app: Path, workspace: Path, cli: AsyncMock,
) -> None:
    action = {"op": "create_file", "path": name}
    result = await editor.execute_editor(action, workspace=workspace)
    assert result.status == "blocked"
    assert list(workspace.iterdir()) == []
    assert not (workspace.parent / "outside.py").exists()
    cli.assert_not_awaited()


@pytest.mark.parametrize("content", [None, [], "x\0y", "\ud801", pytest.param("字" * 200000, id="oversize")])
async def test_invalid_content_no_directory_side_effect(
    content: object, app: Path, workspace: Path, cli: AsyncMock,
) -> None:
    result = await editor.execute_editor(
        {"op": "create_file", "path": "src/main.py", "content": content}, workspace=workspace,
    )
    assert result.status == "blocked" and not result.created
    assert not list(workspace.iterdir())
    cli.assert_not_awaited()


async def test_project_and_file_location_need_existing_workspace_and_valid_coordinates(
    app: Path, workspace: Path, cli: AsyncMock,
) -> None:
    action = {"op": "open_folder", "path": "."}
    assert (await editor.execute_editor(action)).reason == "workspace_missing"
    assert (await editor.execute_editor(action, workspace=workspace)).status == "requested"
    assert cli.await_args.args[2:] == (str(workspace),)
    target = workspace / "demo.go"
    target.write_text("package main\n", encoding="utf-8")
    result = await editor.execute_editor(
        {"op": "open_file", "path": target.name, "line": 5, "column": 9}, workspace=workspace,
    )
    assert result.status == "requested" and not result.created
    assert cli.await_args.args[2:] == ("--reuse-window", "--goto", f"{target}:5:9")
    for invalid in ({"line": 0}, {"column": 2}, {"line": True}, {"line": "5"}, {"line": 5, "column": -1}):
        result = await editor.execute_editor({"op": "open_file", "path": target.name} | invalid, workspace=workspace)
        assert result.status == "blocked"
    for op in ("open_file", "open_folder"):
        result = await editor.execute_editor({"op": op, "path": "missing/subfolder"}, workspace=workspace)
        assert result.status == "unavailable"
    assert not (workspace / "missing").exists()
    assert cli.await_count == 2


@pytest.mark.skipif(os.name == "nt", reason="Creating Windows symlinks requires developer mode")
async def test_no_redirected_target_or_profile_is_accessed(
    app: Path, tmp_path: Path, workspace: Path, cli: AsyncMock,
) -> None:
    outside = tmp_path / "private"
    outside.mkdir()
    original = outside / "main.c"
    original.write_text("unchanged", encoding="utf-8")
    (workspace / "jump").symlink_to(outside, target_is_directory=True)
    (workspace / "link").symlink_to(original)
    (workspace / "hard-link").hardlink_to(original)
    for op, path in (
        ("open_folder", "jump"), ("open_file", "jump/main.c"), ("open_file", "link"), ("open_file", "hard-link"),
        ("create_file", "jump/sub/demo.cpp"), ("create_file", "link"), ("create_file", "hard-link"),
    ):
        result = await editor.execute_editor({"op": op, "path": path}, workspace=workspace)
        assert result.status == "blocked" and not result.created
    (workspace / "extensions").symlink_to(outside, target_is_directory=True)
    assert (await editor.execute_editor({"op": "open"}, profile=workspace)).status == "blocked"
    assert original.read_text("utf-8") == "unchanged"
    assert list(outside.iterdir()) == [original]
    cli.assert_not_awaited()


async def test_cli_failure_after_create_reports_file_and_does_not_retry(
    app: Path, workspace: Path, cli: AsyncMock,
) -> None:
    cli.return_value = _process(code=1)
    result = await editor.execute_editor({"op": "create_file", "path": "empty.rs"}, workspace=workspace)
    assert result.status == "uncertain" and result.created
    assert (workspace / "empty.rs").read_bytes() == b""
    assert cli.await_count == 1


@pytest.mark.parametrize("value", [
    "python", "ms-python", "publisher.name@1.2.3", "publisher.name.vsix", "source.VSIX", "https://site/path",
    "user..name", "./user.name", "user.name --force", "-publisher.name", "x.y\n", "editor.name&more",
    "user.name.other", r"dir\publisher.name", "名字.插件", 1, None,
])
async def test_only_a_literal_install_id_can_be_confirmed(value: object, app: Path, cli: AsyncMock) -> None:
    action = {"op": "install_extension", "extension_id": value}
    assert (await editor.execute_editor(action, confirmed=True)).status == "blocked"
    cli.assert_not_awaited()


async def test_install_uses_only_requested_id_and_verifies_same_isolated_profile(
    app: Path, tmp_path: Path, cli: AsyncMock,
) -> None:
    action = {"op": "install_extension", "extension_id": "ms-python.python"}
    assert (await editor.execute_editor(action)).status == "confirm"
    assert (await editor.execute_editor(action, confirmed="yes")).status == "confirm"
    cli.assert_not_awaited()
    profile = tmp_path / "separate"
    profile.mkdir()
    cli.side_effect = [_process(b"ms-python.python-extra\r\n"), _process(), _process(b"MS-Python.Python\r\n")]
    outcome = await editor.execute_editor(action, confirmed=True, profile=profile)
    assert outcome.status == "verified" and outcome.installed is True
    options = ("--user-data-dir", str(profile / "user-data"), "--extensions-dir", str(profile / "extensions"))
    assert [call.args[2:] for call in cli.await_args_list] == [
        (*options, "--list-extensions"),
        (*options, "--install-extension", "ms-python.python"),
        (*options, "--list-extensions"),
    ]
    assert "python-extra" not in repr(outcome)


async def test_extension_check_and_duplicate_install_cannot_update(app: Path, cli: AsyncMock) -> None:
    cli.return_value = _process(b"ms-python.python\n")
    for op in ("check_extension", "install_extension"):
        action = {"op": op, "extension_id": "ms-python.python"}
        outcome = await editor.execute_editor(action, confirmed=True)
        assert outcome.status == "verified" and outcome.installed is True
    assert [call.args[2:] for call in cli.await_args_list] == [("--list-extensions",)] * 2


@pytest.mark.parametrize("failure", ["list", "malformed", "install", "not_found", "recheck"])
async def test_failed_check_or_install_never_claims_completion(failure: str, app: Path, cli: AsyncMock) -> None:
    reply = {
        "list": [_process(code=1)], "malformed": [_process(b"error: private\n")],
        "install": [_process(), _process(code=1)], "not_found": [_process(), _process(), _process()],
        "recheck": [_process(), _process(), _process(code=1)],
    }[failure]
    cli.side_effect = reply
    action = {"op": "install_extension", "extension_id": "ms-python.python"}
    result = await editor.execute_editor(action, confirmed=True)
    assert result.status == "uncertain"
    assert result.installed is not True and "private" not in repr(result)
    assert cli.await_count == len(reply)


@pytest.mark.parametrize("query", ["", " ", "\r", "name\nterminal", "x\0", "x" * 161, None])
async def test_extension_search_never_submits_multiline_input(query: object, cli: AsyncMock) -> None:
    result = await editor.execute_editor({"op": "search_extension", "query": query})
    assert result.status == "blocked" and not result.keys and not result.text
    cli.assert_not_awaited()


async def test_search_is_separate_from_typing_and_installation(cli: AsyncMock) -> None:
    result = await editor.execute_editor({"op": "search_extension", "query": "C/C++ themes"})
    assert result.status == "input" and result.text == "C/C++ themes"
    assert result.chords == (("cmd", "shift", "x"),)
    assert result.installed is None
    cli.assert_not_awaited()


@pytest.mark.parametrize(("platform", "command", "keys"), [
    ("darwin", "build", ("cmd", "shift", "b")), ("win32", "build", ("control", "shift", "b")),
    ("darwin", "run", ("control", "f5")), ("win32", "run", ("control", "f5")),
    ("darwin", "debug", ("f5",)), ("win32", "debug", ("f5",)),
])
async def test_native_execution_requires_consent_and_is_not_reported_as_complete(
    platform: str, command: str, keys: tuple[str, ...], cli: AsyncMock,
) -> None:
    editor.sys.platform = platform
    action = {"op": "command", "name": command}
    pending = await editor.execute_editor(action)
    assert pending.status == "confirm" and not pending.keys and pending.reason == command
    result = await editor.execute_editor(action, confirmed=True)
    assert result.status == "input" and result.chords == (keys,) and not result.text
    cli.assert_not_awaited()


async def test_windows_folder_picker_needs_separate_chords_and_mac_has_one(cli: AsyncMock) -> None:
    action = {"op": "command", "name": "open_folder"}
    assert (await editor.execute_editor(action)).chords == (("cmd", "o"),)
    editor.sys.platform = "win32"
    assert (await editor.execute_editor(action)).chords == (("control", "k"), ("control", "o"))
    cli.assert_not_awaited()


async def test_stop_before_or_during_client_resolution_has_no_effect(
    app: Path, workspace: Path, monkeypatch: pytest.MonkeyPatch, cli: AsyncMock,
) -> None:
    action = {"op": "create_file", "path": "not-created.py"}
    found = editor._find_client()
    lookup = Mock(return_value=found)
    monkeypatch.setattr(editor, "_find_client", lookup)
    result = await editor.execute_editor(action, workspace=workspace, stopped=lambda: True)
    assert result.status == "interrupted" and not lookup.called
    result = await editor.execute_editor(action, workspace=workspace, stopped=lambda: lookup.called)
    assert result.status == "interrupted" and lookup.called
    assert not list(workspace.iterdir())
    cli.assert_not_awaited()


@pytest.mark.parametrize("cancel", [False, True])
async def test_stop_during_extension_lookup_reaps_cli_without_install(
    cancel: bool, app: Path, cli: AsyncMock,
) -> None:
    started = asyncio.Event()
    stopped = asyncio.Event()

    async def stall() -> None:
        started.set()
        await asyncio.Event().wait()

    process = _process()
    process.returncode = None
    process.communicate = stall
    cli.return_value = process
    action = {"op": "install_extension", "extension_id": "ms-python.python"}
    task = asyncio.create_task(editor.execute_editor(action, confirmed=True, stopped=stopped.is_set))
    await asyncio.wait_for(started.wait(), 2)
    if cancel:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    else:
        stopped.set()
        assert (await asyncio.wait_for(task, 2)).status == "interrupted"
    process.kill.assert_called_once()
    process.wait.assert_awaited_once()
    assert cli.await_count == 1
    assert cli.await_args.args[-1] == "--list-extensions"


async def test_publish_loses_to_a_concurrent_writer_without_overwriting(
    workspace: Path, app: Path, monkeypatch: pytest.MonkeyPatch, cli: AsyncMock,
) -> None:
    target = workspace / "late.js"
    operation = "rename" if os.name == "nt" else "link"
    publish = getattr(editor.os, operation)

    def race(source: str, destination: str, **options: object) -> None:
        target.write_bytes(b"another writer")
        publish(source, destination, **options)

    monkeypatch.setattr(editor.os, operation, race)
    result = await editor.execute_editor(
        {"op": "create_file", "path": target.name, "content": "synthetic source"}, workspace=workspace,
    )
    assert result.reason == "already_exists" and not result.created
    assert target.read_bytes() == b"another writer"
    assert list(workspace.iterdir()) == [target]
    cli.assert_not_awaited()


@pytest.mark.parametrize("cancel", [True, False])
async def test_incomplete_or_stopped_write_never_publishes_partial_data(
    cancel: bool, workspace: Path, app: Path, monkeypatch: pytest.MonkeyPatch, cli: AsyncMock,
) -> None:
    stopped = Event()
    fdopen = os.fdopen

    @contextlib.contextmanager
    def finish(fd: int, mode: str):
        with fdopen(fd, mode) as stream:
            yield stream
            if cancel:
                stopped.set()
            else:
                raise OSError("disk full")

    monkeypatch.setattr(editor.os, "fdopen", finish)
    result = await editor.execute_editor(
        {"op": "create_file", "path": "new.ts", "content": "new source"}, workspace=workspace, stopped=stopped.is_set,
    )
    assert result.status == ("interrupted" if cancel else "uncertain")
    assert not result.created and not list(workspace.iterdir())
    cli.assert_not_awaited()


async def test_missing_or_portable_profile_cannot_fall_back_to_user_data(
    app: Path, workspace: Path, tmp_path: Path, cli: AsyncMock,
) -> None:
    missing = tmp_path / "missing"
    result = await editor.execute_editor({"op": "check_extension", "extension_id": "sample.language"}, profile=missing)
    assert result.reason == "profile_missing" and not missing.exists()
    (app.parent / "code-portable-data").mkdir()
    result = await editor.execute_editor({"op": "open"}, profile=workspace)
    assert result.status == "blocked"
    cli.assert_not_awaited()


async def test_spawn_failure_never_masks_a_successfully_created_file(
    app: Path, workspace: Path, cli: AsyncMock,
) -> None:
    cli.side_effect = FileNotFoundError
    result = await editor.execute_editor({"op": "create_file", "path": "ok.txt"}, workspace=workspace)
    assert result.status == "uncertain" and result.created and result.reason == "open_failed"
    assert (workspace / "ok.txt").exists()


def test_windows_native_process_lookup_closes_the_query_handle(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _install(tmp_path, monkeypatch, "win32")
    kernel = Mock()
    kernel.OpenProcess.return_value = 123

    def image(handle: object, mode: int, buffer: object, size: object) -> bool:
        buffer.value = str(root / "Code.exe")
        return True

    kernel.QueryFullProcessImageNameW.side_effect = image
    monkeypatch.setattr(ctypes, "WinDLL", Mock(return_value=kernel), raising=False)
    assert editor.is_vscode_process(456)
    kernel.OpenProcess.assert_called_once_with(0x1000, False, 456)
    assert kernel.CloseHandle.call_count == 1
    kernel.QueryFullProcessImageNameW.side_effect = OSError("process exited")
    assert not editor.is_vscode_process(456)
    assert kernel.CloseHandle.call_count == 2


def test_windows_directory_handle_is_released_even_for_a_junction(
    workspace: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    kernel = Mock()
    kernel.CreateFileW.return_value = 42
    monkeypatch.setattr(ctypes, "WinDLL", Mock(return_value=kernel), raising=False)
    monkeypatch.setattr(editor, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(editor, "_redirected", lambda path: True)
    with pytest.raises(ValueError), contextlib.ExitStack() as stack:
        editor._directory(stack, workspace, None)
    assert kernel.CreateFileW.call_args.args[2] == 3
    kernel.CloseHandle.assert_called_once()


@pytest.mark.parametrize("platform", ["darwin", "win32"])
@pytest.mark.parametrize("case", [
    "separate", "joined", "daily", "missing", "duplicate", "renderer", "transient", "positional", "other", "exited",
])
def test_foreground_must_own_both_isolated_directories(
    platform: str, case: str, monkeypatch: pytest.MonkeyPatch, workspace: Path, tmp_path: Path,
) -> None:
    root = _install(tmp_path, monkeypatch, platform)
    binary = root / ("Contents/MacOS/Electron" if platform == "darwin" else "Code.exe")
    lookup = Mock(return_value=binary)
    monkeypatch.setattr(editor, "_process_binary", lookup)
    data, extensions = workspace / "user-data", workspace / "extensions"
    data.mkdir()
    extensions.mkdir()
    options = ["--user-data-dir", str(data), "--extensions-dir", str(extensions)]
    args = {
        "separate": options,
        "joined": [f"--extensions-dir={extensions}", f"--user-data-dir={data}"],
        "daily": [],
        "missing": options[:-1],
        "duplicate": [*options, "--user-data-dir", str(tmp_path)],
        "renderer": [*options, "--type=renderer"],
        "transient": ["--transient", *options],
        "positional": ["--", *options],
        "other": [*options[:3], str(tmp_path / "other")],
        "exited": options,
    }[case]
    argv = Mock(return_value=[str(binary), *args])
    monkeypatch.setattr(editor, "_process_args", argv)
    assert editor.is_vscode_process(77)
    argv.assert_not_called()
    if case == "exited":
        lookup.side_effect = [binary, None]
    assert editor.is_vscode_process(77, profile=workspace) is (case in ("separate", "joined"))
    argv.assert_called_once_with(77)


def test_mac_argv_stops_at_argc_before_environment() -> None:
    payload = struct.pack("=i", 3) + (
        b"/mock/editor\0\0\0/mock/editor\0--user-data-dir\0/user data\0"
        b"--extensions-dir=/should-not-be-read\0"
    )
    args = editor._mac_argv(bytearray(payload), len(payload))
    assert args == ["/mock/editor", "--user-data-dir", "/user data"]
    assert editor._mac_argv(bytearray(), 0) == []


def test_windows_argv_queries_one_process_and_uses_native_quoting(monkeypatch: pytest.MonkeyPatch) -> None:
    editor.sys.platform = "win32"
    query = Mock(return_value=[SimpleNamespace(CommandLine='"Code.exe" "--user-data-dir=directory with spaces"')])
    get_object = Mock(return_value=SimpleNamespace(ExecQuery=query))
    parse = Mock(return_value=["Code.exe", "--user-data-dir=directory with spaces"])
    monkeypatch.setitem(sys.modules, "win32api", SimpleNamespace(CommandLineToArgv=parse))
    monkeypatch.setitem(sys.modules, "win32com.client", SimpleNamespace(GetObject=get_object))
    assert editor._process_args(77) == ["Code.exe", "--user-data-dir=directory with spaces"]
    query.assert_called_once_with("SELECT CommandLine FROM Win32_Process WHERE ProcessId=77")
    parse.assert_called_once_with('"Code.exe" "--user-data-dir=directory with spaces"')
