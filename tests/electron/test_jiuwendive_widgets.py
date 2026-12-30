# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Offline widgets use inert structured input. No generated JavaScript is executed by the controller."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import re
import shutil
import subprocess
from importlib.util import find_spec
from pathlib import Path
from types import SimpleNamespace

import pytest

from jiuwenswarm.channels.desktop.electron import jiuwendive_widgets as widgets

pytestmark = pytest.mark.unit

_FORM = {"kind": "formula", "title": "A & B", "fields": ["a", "b"], "expression": "a / b"}
_LIST = {"kind": "records", "title": "Tasks", "fields": ["Task 1", "Task 2"], "checkable": True}
_SCORE = {"kind": "counters", "title": "Match", "fields": ["Team A", "Team B"]}
_TIMER = {"kind": "countdown", "title": "Time", "seconds": 2}
_FRONTEND = Path(__file__).resolve().parents[2] / "jiuwenswarm/channels/web/frontend"


@pytest.mark.parametrize("spec", [_FORM, _LIST, _SCORE, _TIMER])
@pytest.mark.parametrize("zh", [True, False])
def test_the_only_runnable_script_matches_the_policy(spec: dict, zh: bool) -> None:
    html = widgets.render(json.dumps(spec), zh)
    assert ('lang="zh-CN"' if zh else 'lang="en"') in html
    scripts = re.findall(r"<script>(.*?)</script>", html, re.S)
    assert len(scripts) == 1
    digest = base64.b64encode(hashlib.sha256(scripts[0].encode()).digest()).decode()
    assert f"script-src 'sha256-{digest}'" in html
    assert "default-src 'none'" in html
    assert "eval(" not in html and "new Function" not in html


@pytest.mark.parametrize("bad", [
    {"kind": "custom"}, {"kind": []}, {"script": "x"}, {"title": "\n"}, {"title": "<a>"},
    {"title": "x" * 46}, {"fields": []}, {"fields": list("abcdefg")}, {"fields": [" a", "a"]},
    {"fields": ["a", True]}, {"fields": ["<img>", "b"]}, {"fields": "ab"},
    {"unit": False}, {"unit": '"<script>'}, {"button": "x" * 21},
])
def test_only_known_fields_and_labels(bad: dict) -> None:
    with pytest.raises(ValueError):
        widgets.render(json.dumps(_FORM | bad), False)


@pytest.mark.parametrize("formula", ["a", "a+c", "a/b+d", "a ** b", "a//b", "abs(a)+b", "a[b]",
                                     "a.b", "a or b", "2e100*a+b", "a#b", "a+b\n", "a*" * 61 + "b", 3, None])
def test_reject_unsupported_or_partial_expressions(formula: object) -> None:
    with pytest.raises(ValueError):
        widgets.render(json.dumps(_FORM | {"expression": formula}), True)


@pytest.mark.parametrize("bad", [
    _TIMER | {"seconds": 360000}, _TIMER | {"seconds": -1}, _TIMER | {"seconds": True},
    _LIST | {"checkable": 1}, _SCORE | {"fields": ["Same", "Same"]},
])
def test_other_widget_limits(bad: dict) -> None:
    with pytest.raises(ValueError):
        widgets.render(json.dumps(bad), True)


@pytest.mark.parametrize("malformed", ['{"kind":"countdown","title":"x","seconds":9,"seconds":2}',
                                        "[" * 990 + "]" * 990, "null", "[]" + " " * 2048])
def test_reject_ambiguous_input(malformed: str) -> None:
    with pytest.raises(ValueError):
        widgets.render(malformed, False)


def test_useful_labels_and_isolated_list_keys() -> None:
    html = widgets.render(json.dumps(_FORM | {"unit": "无"}), True)
    assert "数值 1 / 数值 2" in html and 'data-unit=""' in html and "A &amp; B" in html
    first = widgets.render(json.dumps(_LIST), False)
    second = widgets.render(json.dumps(_LIST), False)
    assert first.count("<input data-field") == 1
    assert re.findall("jd-list-[a-f0-9]+", first) != re.findall("jd-list-[a-f0-9]+", second)
    other = widgets.render(json.dumps(_LIST | {"fields": ["Q1", "Q2"]}), False)
    assert other.count("<input data-field") == 2


@pytest.mark.skipif(find_spec("openskydive") is None, reason="Optional desktop control runtime")
def test_single_stream_from_speech_plan_to_file() -> None:
    from jiuwenswarm.channels.desktop.electron.jiuwendive_actions import plan_speech
    from jiuwenswarm.channels.desktop.electron.jiuwendive_native import generate_source

    goal = "帮我用VS Code开发一个计分牌，两个队伍可以分别加分减分和归零"
    task = plan_speech(goal)[0]
    assert task.target == "create_file"
    assert not plan_speech("不要用VS Code开发一个计分牌")
    calls = []

    async def stream(messages: list, max_tokens: int):
        calls.append(messages)
        fence = chr(96) * 3
        yield fence + "json\n" + json.dumps(_SCORE)
        yield "\n" + fence

    page = asyncio.run(generate_source(SimpleNamespace(stream=stream), goal, "index.html"))
    assert "Team A" in page and "Team B" in page and len(calls) == 1


@pytest.mark.skipif(not shutil.which("node") or not (_FRONTEND / "node_modules/jsdom").is_dir(),
                    reason="Optional frontend test dependencies")
def test_real_dom_behaviour() -> None:
    # Parse and execute only the four fixed, checked-in templates under synthetic inputs.
    pages = [widgets.render(json.dumps(spec), False) for spec in (_FORM, _LIST, _SCORE, _TIMER)]
    runner = Path(__file__).with_name("jiuwendive_widget_dom.cjs")
    subprocess.run(
        [shutil.which("node"), str(runner)], input=json.dumps(pages), text=True, check=True, timeout=20,
        cwd=_FRONTEND,
    )
