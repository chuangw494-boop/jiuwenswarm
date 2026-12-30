# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Host setup protocol tests. No installed tools, installers or system settings are touched."""

from __future__ import annotations

import asyncio
import json
import os
import queue
import shutil
import sys
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from jiuwenswarm.channels.desktop.electron import jiuwendive_setup as setup

pytestmark = pytest.mark.unit

_TOKEN = "a" * 32
_NEXT = "b" * 32


@pytest.fixture(autouse=True)
def isolated(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(setup.environment, "_probe", Mock(side_effect=AssertionError("unexpected probe")))
    monkeypatch.setattr(setup.environment, "_run_installer", AsyncMock(side_effect=AssertionError("unexpected install")))
    monkeypatch.setattr(setup.environment, "_process_updates", Mock(side_effect=AssertionError("unexpected path change")))


class _Input:
    def __init__(self) -> None:
        self.lines = queue.SimpleQueue()

    def push(self, value: object) -> None:
        self.lines.put(value if isinstance(value, bytes) else json.dumps(value).encode() + b"\n")

    def readline(self, limit: int) -> bytes:
        try:
            return self.lines.get(timeout=3)[:limit]
        except queue.Empty:
            return b""


def _plan(action: str, token: str = _TOKEN) -> SimpleNamespace:
    return SimpleNamespace(
        id=token, action=action, summary=action + " summary",
        payload=lambda: {"id": token, "action": action, "tool": "java"},
    )


async def _conversation(
    request: object,
    responses: tuple[object, ...] = (),
    source: _Input | None = None,
) -> list[dict[str, object]]:
    source = source or _Input()
    inbox = setup._Inbox(source)
    messages = []
    sequence = iter(responses)

    def output(message: dict[str, object]) -> None:
        messages.append(message)
        if "plan" in message:
            source.push(next(sequence, b""))

    source.push(request)
    try:
        await asyncio.wait_for(setup._serve(inbox, output), timeout=2)
    finally:
        source.push(b"")
    return messages


@pytest.mark.parametrize("request_data", [
    None, 1, [], {}, {"tool": "java"}, {"tool": "java", "zh": 1}, {"tool": True, "zh": True},
    {"tool": "run", "zh": True}, {"tool": "java\n", "zh": True}, {"tool": ["node"], "zh": True},
    {"tool": "java", "zh": True, "approved": _TOKEN}, {"tool": "java", "zh": False, "PATH": "/override"},
    b"", b"not JSON\n", b'{"tool":"java","tool":"python","zh":true}\n', b" " * 300 + b"\n", b"\xff\n",
])
async def test_only_one_exact_tool_and_language_are_accepted(request_data: object) -> None:
    assert await _conversation(request_data) == []
    setup.environment._probe.assert_not_called()


@pytest.mark.parametrize("action", ["ready", "unavailable"])
async def test_read_only_outcomes_do_not_prompt_or_execute(monkeypatch: pytest.MonkeyPatch, action: str) -> None:
    plan = Mock(return_value=_plan(action))
    apply = AsyncMock()
    monkeypatch.setattr(setup.environment, "plan_environment", plan)
    monkeypatch.setattr(setup.environment, "execute_environment", apply)
    result = await _conversation({"tool": "node", "zh": False})
    assert result == [{"status": action, "detail": action + " summary", "updates": {}}]
    plan.assert_called_once_with("node", zh=False)
    apply.assert_not_called()


@pytest.mark.parametrize("reply", [
    b"", b"bad\n", {"approved": _TOKEN, "args": ["install"]}, {"id": _TOKEN}, {"approved": _TOKEN, "updates": {}},
    b'{"approved":null,"approved":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"}\n',
])
async def test_extra_fields_and_client_supplied_plans_are_rejected(monkeypatch: pytest.MonkeyPatch, reply: object) -> None:
    apply = AsyncMock()
    monkeypatch.setattr(setup.environment, "plan_environment", Mock(return_value=_plan("install")))
    monkeypatch.setattr(setup.environment, "execute_environment", apply)
    messages = await _conversation({"tool": "java", "zh": True}, (reply,))
    assert len(messages) == 1 and messages[0]["plan"]["id"] == _TOKEN
    apply.assert_not_called()


@pytest.mark.parametrize("token", [None, "b" * 32, True, [], {"id": _TOKEN}])
async def test_missing_or_wrong_token_consumes_only_a_denial(monkeypatch: pytest.MonkeyPatch, token: object) -> None:
    plan = _plan("path")
    apply = AsyncMock(return_value=setup.environment.EnvironmentResult("denied", "denied"))
    monkeypatch.setattr(setup.environment, "plan_environment", Mock(return_value=plan))
    monkeypatch.setattr(setup.environment, "execute_environment", apply)
    result = await _conversation({"tool": "java", "zh": True}, ({"approved": token},))
    assert result[-1] == {"status": "denied", "detail": "denied", "updates": {}}
    assert apply.await_args.args[0] is plan
    assert apply.await_args.kwargs["approved_id"] is None


async def test_install_and_environment_change_consume_two_distinct_original_plans(monkeypatch: pytest.MonkeyPatch) -> None:
    first = _plan("install")
    second = _plan("path", _NEXT)
    updates = {"PATH": "/mock/jdk/bin:/usr/bin", "JAVA_HOME": "/mock/jdk"}
    proposal = Mock(side_effect=[first, second])
    apply = AsyncMock(side_effect=[
        setup.environment.EnvironmentResult("needs_path", "installed"),
        setup.environment.EnvironmentResult("ready", "verified", updates),
    ])
    monkeypatch.setattr(setup.environment, "plan_environment", proposal)
    monkeypatch.setattr(setup.environment, "execute_environment", apply)
    result = await _conversation({"tool": "java", "zh": False}, ({"approved": _TOKEN}, {"approved": _NEXT}))
    assert result == [
        {"plan": first.payload()}, {"plan": second.payload()},
        {"status": "ready", "detail": "verified", "updates": updates},
    ]
    assert [call.args[0] for call in apply.await_args_list] == [first, second]
    assert [call.kwargs["approved_id"] for call in apply.await_args_list] == [_TOKEN, _NEXT]


async def test_install_consent_cannot_be_replayed_for_path(monkeypatch: pytest.MonkeyPatch) -> None:
    proposal = Mock(side_effect=[_plan("install"), _plan("path", _NEXT)])
    apply = AsyncMock(side_effect=[
        setup.environment.EnvironmentResult("needs_path", "installed"),
        setup.environment.EnvironmentResult("denied", "not approved"),
    ])
    monkeypatch.setattr(setup.environment, "plan_environment", proposal)
    monkeypatch.setattr(setup.environment, "execute_environment", apply)
    result = await _conversation({"tool": "java", "zh": True}, ({"approved": _TOKEN}, {"approved": _TOKEN}))
    assert result[-1]["status"] == "denied"
    assert "新安装" in result[-1]["detail"] and not result[-1]["updates"]
    assert apply.await_args_list[1].kwargs["approved_id"] is None


async def test_after_install_the_worker_never_plans_a_second_install(monkeypatch: pytest.MonkeyPatch) -> None:
    proposal = Mock(side_effect=[_plan("install"), _plan("install", _NEXT)])
    apply = AsyncMock(return_value=setup.environment.EnvironmentResult("needs_path", "installed"))
    monkeypatch.setattr(setup.environment, "plan_environment", proposal)
    monkeypatch.setattr(setup.environment, "execute_environment", apply)
    result = await _conversation({"tool": "java", "zh": False}, ({"approved": _TOKEN},))
    assert len(result) == 2 and result[-1]["status"] == "uncertain"
    assert apply.await_count == 1


async def test_approved_install_cannot_silently_return_path_updates(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(setup.environment, "plan_environment", Mock(return_value=_plan("install")))
    monkeypatch.setattr(setup.environment, "execute_environment", AsyncMock(
        return_value=setup.environment.EnvironmentResult("ready", "installed", {"PATH": "/extra"}),
    ))
    result = await _conversation({"tool": "java", "zh": False}, ({"approved": _TOKEN},))
    assert len(result) == 1 and "plan" in result[0]


async def test_eof_interrupts_an_in_progress_install_without_reporting_success(monkeypatch: pytest.MonkeyPatch) -> None:
    source = _Input()

    async def pending(
        _plan: object, *, approved_id: str, stopped: Callable[[], bool],
    ) -> setup.environment.EnvironmentResult:
        assert approved_id == _TOKEN
        source.push(b"")
        while not stopped():
            await asyncio.sleep(0.005)
        return setup.environment.EnvironmentResult("interrupted", "stopped")

    apply = AsyncMock(side_effect=pending)
    monkeypatch.setattr(setup.environment, "plan_environment", Mock(return_value=_plan("install")))
    monkeypatch.setattr(setup.environment, "execute_environment", apply)
    result = await _conversation({"tool": "java", "zh": False}, ({"approved": _TOKEN},), source)
    assert len(result) == 1 and "plan" in result[0]
    assert apply.await_count == 1


async def test_isolated_script_imports_a_mock_sibling_and_uses_utf8_safe_json(tmp_path: Path) -> None:
    script = tmp_path / "jiuwendive_setup.py"
    script.write_bytes(Path(setup.__file__).read_bytes())
    (tmp_path / "jiuwendive_environment.py").write_text(
        "from types import SimpleNamespace\n"
        "def plan_environment(tool, *, zh):\n"
        "    assert tool == 'python' and zh\n"
        "    return SimpleNamespace(action='ready', summary='模拟环境已就绪')\n"
        "def EnvironmentResult(status, detail):\n"
        "    return SimpleNamespace(status=status, detail=detail, updates={})\n",
        encoding="utf-8",
    )
    process = await asyncio.create_subprocess_exec(
        sys.executable, "-I", "-u", "-B", str(script), cwd=tmp_path,
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    try:
        process.stdin.write(b'{"tool":"python","zh":true}\n')
        reply = await asyncio.wait_for(process.stdout.readline(), timeout=5)
        assert json.loads(reply) == {"status": "ready", "detail": "模拟环境已就绪", "updates": {}}
        process.stdin.close()
        assert await asyncio.wait_for(process.wait(), timeout=5) == 0
        assert not await process.stderr.read()
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()



@pytest.mark.skipif(not shutil.which("node"), reason="The cross-runtime test needs Node.js.")
async def test_real_host_to_child_pipes_with_a_fake_installer(tmp_path: Path) -> None:
    """Run both actual protocol endpoints while replacing the installation module entirely."""
    for suffix in (".py", ".cjs"):
        source = Path(setup.__file__).with_suffix(suffix)
        shutil.copyfile(source, tmp_path / source.name)
    (tmp_path / "jiuwendive_environment.py").write_text(
        r'''
import os
from types import SimpleNamespace

installed = False
prefix = r"C:\MockJDK" if os.name == "nt" else "/mock/jdk"
binding = os.path.join(prefix, "bin")
manager = r"C:\MockTools\winget.exe" if os.name == "nt" else "/opt/homebrew/bin/brew"


def EnvironmentResult(status, detail, updates=None):
    return SimpleNamespace(status=status, detail=detail, updates=updates or {})


def plan_environment(tool, *, zh):
    assert zh and tool == "java"
    action = "path" if installed else "install"
    token = ("b" if installed else "a") * 32
    payload = {
        "id": token, "tool": tool, "action": action, "summary": "模拟安装计划",
        "executable": os.path.join(binding, "javac") if installed else manager,
        "args": [] if installed else ["install", "--id", "MockJDK"],
        "updates": {"PATH": binding, "JAVA_HOME": prefix} if installed else {},
    }
    return SimpleNamespace(id=token, action=action, payload=lambda: payload.copy())


async def execute_environment(plan, *, approved_id, stopped):
    global installed
    assert not stopped() and approved_id == plan.id
    if not installed:
        installed = True
        return EnvironmentResult("needs_path", "安装已模拟")
    return EnvironmentResult("ready", "已验证模拟设置", {
        "PATH": binding + os.pathsep + os.environ["PATH"], "JAVA_HOME": prefix,
    })
''',
        encoding="utf-8",
    )
    program = """
const { createSetup } = require('./jiuwendive_setup.cjs');
const dialogs = [];
const setup = createSetup({
  window: { isDestroyed: () => false, isVisible: () => true },
  app: { getLocale: () => 'zh-CN' },
  dialog: { showMessageBox: async (_, options) => {
    dialogs.push([options.defaultId, options.buttons.length]);
    return { response: 1 };
  } },
});
setup.request('java').then(detail => {
  process.stdout.write(JSON.stringify({ detail, dialogs, changes: setup.overrides() }));
});
"""
    previous = r"C:\Windows\System32" if os.name == "nt" else "/usr/bin:/bin"
    env = {key: os.environ[key] for key in ("SystemRoot", "WINDIR", "TEMP", "TMP") if key in os.environ}
    env.update({"JIUWENDIVE_PYTHON": sys.executable, "PATH": previous, "HOME": str(tmp_path)})
    process = await asyncio.create_subprocess_exec(
        shutil.which("node"), "-e", program, cwd=tmp_path, env=env,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    try:
        output, errors = await asyncio.wait_for(process.communicate(), timeout=10)
        assert process.returncode == 0 and not errors
        prefix = r"C:\MockJDK" if os.name == "nt" else "/mock/jdk"
        assert json.loads(output) == {
            "detail": "已验证模拟设置", "dialogs": [[0, 2], [0, 2], [0, 1]],
            "changes": {"PATH": os.path.join(prefix, "bin") + os.pathsep + previous, "JAVA_HOME": prefix},
        }
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
