# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Speakable results and trusted search pagination without network or desktop access."""

from __future__ import annotations

import math
from dataclasses import replace

import pytest

from jiuwenswarm.channels.desktop.electron import jiuwendive_results as results
from jiuwenswarm.channels.desktop.electron.jiuwendive_browser import ResultRequest


SOURCE = "https://www.baidu.com/s?wd=hello+world&pn=10"
NEXT = "https://www.baidu.com/s?word=hello%20world&pn=20"


def link(title: str, y: int, destination: str = "") -> results.Candidate:
    return results.Candidate(title, (100, y, 290, y + 19), (190, y + 10),
                             lambda _: True, lambda _: False, destination)


@pytest.mark.parametrize(("host", "query", "page"), [
    ("www.baidu.com/s", "wd=hello&pn=20", 3),
    ("m.baidu.com/s", "word=hello&pn=20&rn=20", 2),
    ("www.google.com/search", "q=hello&start=20", 3),
    ("www.google.co.uk/search", "q=hello", 1),
    ("www.bing.com/search", "q=hello&first=11", 2),
    ("cn.bing.com/search", "q=hello&first=21", 3),
    ("www.so.com/s", "q=hello&pn=3", 3),
    ("www.sogou.com/web", "query=hello&page=4", 4),
    ("search.yahoo.com/search", "p=hello&b=11", 2),
    ("yandex.com/search/", "text=hello&p=9", 10),
])
def test_numbered_search_destinations(host: str, query: str, page: int) -> None:
    url = f"https://{host}?{query}&unrelated=omit-this#ignore"
    assert results.page_number(url) == page
    target = results.page_url(url, 5)
    assert results.page_changed(url, target) and results.page_number(target) == 5
    assert "omit-this" not in target and "#" not in target
    assert results.same_search(url, results.page_url(target, page))
    assert not results.page_url(url, page)
    assert not results.page_url(url, 0)
    assert not results.page_url(url, 1001)


@pytest.mark.parametrize("bad", [
    "", "https://www.baidu.com/s?wd=", "https://www.baidu.com/s?wd=x&wd=y",
    "https://www.baidu.com/s?word=y&wd=x", "https://www.baidu.com/s?wd=x&pn=10&pn=20",
    "https://www.baidu.com/s?wd=x&pn=1", "https://www.baidu.com/s?wd=x&rn=0",
    "https://www.baidu.com/s?wd=x&rn=20&pn=-20", "https://www.baidu.com/s?wd=x&pn=100000000",
    "https://www.baidu.com/s?wd=x&pn=1.0", "https://www.baidu.com/s?wd=%FF",
    "https://www.baidu.com/other?wd=x", "https://www.baidu.com.invalid/s?wd=x",
    "https://www.baidu.com@evil.invalid/s?wd=x", "https://localhost/s?wd=x", "about:blank",
    "https://www.google.com/search?text=x", "https://www.bing.com/search?q=x&first=0",
    "https://127.0.0.1/s?wd=x", "file:///path", "https://example.org/?next=https://www.baidu.com/s?wd=x",
])
def test_untrusted_or_ambiguous_route_has_no_implicit_first_page(bad: str) -> None:
    assert results.page_number(bad) == 0
    assert not results.same_search(bad, bad)
    assert not results.page_url(bad, 3)
    assert not results.page_label("下一页", SOURCE, bad)


@pytest.mark.parametrize("url", [
    "http://www.baidu.com/s?wd=hello+world&pn=20", "https://www.baidu.com:9090/s?wd=hello+world&pn=20",
    "https://m.baidu.com/s?wd=hello+world&pn=20", "https://www.baidu.com/s?wd=other&pn=20",
    "https://www.baidu.com/s?wd=hello+world&pn=20&rn=20", SOURCE + "#pn=20",
])
def test_cannot_page_across_origin_query_or_size(url: str) -> None:
    assert not results.page_changed(SOURCE, url)


def test_paging_requires_consistent_title_and_offset() -> None:
    assert results.page_label("下一页 >", SOURCE, NEXT) == "next"
    assert results.page_label("第３页", SOURCE, NEXT) == "3"
    assert results.page_label("Page 3", SOURCE, NEXT) == "3"
    assert results.page_label("previous", NEXT, SOURCE) == "previous"
    assert not results.page_label("上一页", SOURCE, NEXT)
    assert not results.page_label("继续支付", SOURCE, NEXT)
    assert not results.page_label("4", SOURCE, NEXT)
    assert not results.page_label("Next page", SOURCE, results.page_url(SOURCE, 6))
    button, number = link("next", 100, NEXT), link("3", 100, NEXT)
    page = results.ResultPage((), (button, number), 2, SOURCE)
    assert results.pager(page, 3, "next") is button
    assert results.pager(page, 3, "3") is number
    assert not results.pager(page, 4, "next")
    assert not results.pager(replace(page, pages=(button, button)), 3, "next")
    assert not results.pager(replace(page, pages=(replace(button, bounds=(0, 0, 0, 0)),)), 3, "next")
    assert "hello" not in repr(page)


def test_visible_headings_are_numbered_spatially_not_in_traversal_order() -> None:
    first = link("华为开发者联盟–HarmonyOS 开发者官网官方", 20)
    second = link("荣耀官方开发者服务平台,开发者接入平台", 210)
    third = link("千问AI编程下载入口", 310)
    page = results.ResultPage((third, first, second))
    for i, target in [(1, first), (2, second), (3, third), (-1, third)]:
        assert results.choose(page, ResultRequest(index=i)) == (target, "")
    for title in ("华为开发者联盟", "华为开发者联盟官网", "harmonyos 开发者官网"):
        assert results.choose(page, ResultRequest(title=title)) == (first, "")
    assert results.choose(page, ResultRequest(title="荣耀官网")) == (second, "")
    assert results.choose(page, ResultRequest(title="官网")) == (None, "ambiguous")
    assert results.choose(page, ResultRequest(title="开发者")) == (None, "ambiguous")
    assert results.choose(page, ResultRequest(title="不存在")) == (None, "missing")
    assert results.choose(page, ResultRequest(index=9)) == (None, "range")
    assert results.choose(results.ResultPage(()), ResultRequest(index=1)) == (None, "unavailable")


@pytest.mark.parametrize("invalid", [
    link("", 1), link("bad\nname", 1), replace(link("A", 1), point=(0, 0)),
    replace(link("A", 1), point=(math.inf, 30)), replace(link("A", 1), bounds=(0, 0, math.nan, 111)),
])
def test_missing_geometry_must_not_shift_the_next_result_up(invalid: results.Candidate) -> None:
    request = ResultRequest(index=1)
    assert results.choose(results.ResultPage((invalid, link("B", 40))), request) == (None, "unavailable")
    assert results.choose(results.ResultPage((link("A", 20), link("B", 30))), request) == (None, "ambiguous")
