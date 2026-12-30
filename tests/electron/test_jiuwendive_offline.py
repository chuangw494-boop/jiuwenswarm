# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Exercise the one-file web tool renderer and local generation contract without running model code."""

from __future__ import annotations

import asyncio
import base64
import hashlib
from collections.abc import AsyncIterator
from importlib.util import find_spec
from types import SimpleNamespace

import pytest

from jiuwenswarm.channels.desktop.electron import jiuwendive_offline as offline

pytestmark = pytest.mark.unit

_JS = '\nconst el = document.querySelector("button");\nel.addEventListener("click", () => el.textContent = "完毕");\n'
_BODY = '<h1>统计 &lt;记录&gt; &amp; 说明</h1>\n<button>开始</button>\n<script>' + _JS + '</script>'
_FENCE = chr(96) * 3


@pytest.mark.parametrize(("goal", "path", "expected"), [
    ("离线网页计算器", "index.html", True),
    ("写个离线网页，采用我规定的布局", "index.html", False),
    ("写个离线网页生成器", "program.py", False),
    ("single-page tool", "web/my-tool.htm", True),
    ("单页应用", "web/index.HTML", True),
    ("请用自定义样式做单页应用", "app.html", False),
    ("Custom theme for this offline web tool", "web/index.html", False),
    ("Write a form fragment", "form.html", False),
    ("Update a timer\nImplement as one self-contained offline HTML file", "index.html", True),
])
def test_compact_format_is_only_for_standalone_pages(goal: str, path: str, expected: bool) -> None:
    assert offline.uses_template(goal, path) == expected


@pytest.mark.parametrize("line_end", ["\n", "\r\n", "\r"])
def test_complete_document_with_the_exact_script_allowed(line_end: str) -> None:
    result = offline.render(_BODY.replace("\n", line_end), True)
    assert result.startswith('<!doctype html>\n<html lang="zh-CN">') and result.endswith("</html>\n")
    assert "<title>统计 &lt;记录&gt; &amp; 说明</title>" in result
    assert _BODY in result and "http://" not in result and "https://" not in result
    digest = base64.b64encode(hashlib.sha256(_JS.encode()).digest()).decode()
    assert f"script-src 'sha256-{digest}'" in result and "default-src 'none'" in result
    assert "script-src 'unsafe-inline'" not in result
    assert 'lang="en"' in offline.render(_BODY, False)


@pytest.mark.parametrize("body", [
    "<script></script>", "<button>text</button>", "<script>function broken(){",
    _BODY + "<script>console.log(2)</script>", _BODY + "<iframe></iframe>",
    '<body>' + _BODY + '</body>', '<img onerror="doThing()">' + _BODY,
    '<meta http-equiv="refresh" content="5">' + _BODY,
    '<script src="dep.js">fallback()</script>', '<script>list.innerHTML = text;</script>',
    '<script>new Function(text)()</script>', '<script>fetch("/path")</script>',
    '<script>node.insertAdjacentHTML("afterend", entry)</script>', '<script>document.write(x)</script>',
    '<script>node.innerHTML = "" + userText;</script>',
    '<script>x.addEventListener("click",f);\nx.addEventListener("click",g);</script>',
])
def test_reject_partial_mixed_and_dynamic_markup(body: str) -> None:
    with pytest.raises(ValueError):
        offline.render(body, True)


def _provider(replies: list[str]) -> SimpleNamespace:
    prompts = []

    async def stream(messages: list, max_tokens: int) -> AsyncIterator[str]:
        assert max_tokens <= 3072
        prompts.append(messages)
        reply = replies.pop(0)
        yield reply[:22]
        yield reply[22:]

    return SimpleNamespace(stream=stream, prompts=prompts)


def _fenced(body: str) -> str:
    return _FENCE + "html\n" + body + "\n" + _FENCE


@pytest.mark.skipif(find_spec("openskydive") is None, reason="Optional desktop control runtime")
class TestContentOnly:
    def test_regenerate_only_once_on_invalid_fragment(self) -> None:
        from jiuwenswarm.channels.desktop.electron.jiuwendive_native import generate_source

        provider = _provider([_fenced("<script>el.innerHTML = payload</script>"), _fenced(_BODY)])
        result = asyncio.run(generate_source(provider, "写一个离线网页", "index.html"))
        assert "payload" not in result and _BODY in result and len(provider.prompts) == 2

    def test_never_return_unusable_second_attempt(self) -> None:
        from jiuwenswarm.channels.desktop.electron.jiuwendive_native import generate_source

        provider = _provider([_fenced("<button>Incomplete</button>")] * 2)
        with pytest.raises(ValueError):
            asyncio.run(generate_source(provider, "Write an offline web tool", "index.html"))
        assert len(provider.prompts) == 2

    def test_source_without_a_template_is_returned_unchanged(self) -> None:
        from jiuwenswarm.channels.desktop.electron.jiuwendive_native import generate_source

        provider = _provider([_fenced("print(12)")])
        assert asyncio.run(generate_source(provider, "请用 Python 打印 12", "app.py")) == "print(12)\n"
        assert len(provider.prompts) == 1

    @pytest.mark.parametrize("answer", ["partial", _fenced(""), _fenced("bad\0"), "x" * 65537, _fenced(_FENCE)])
    def test_reject_incomplete_source(self, answer: str) -> None:
        from jiuwenswarm.channels.desktop.electron.jiuwendive_native import generate_source

        provider = _provider([answer])
        with pytest.raises(ValueError):
            asyncio.run(generate_source(provider, "写一个离线网页", "index.html"))
        assert len(provider.prompts) == 1
