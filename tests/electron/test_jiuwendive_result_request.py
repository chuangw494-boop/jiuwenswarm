# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Parse browser result selection and pagination without observing a desktop."""

from urllib.parse import parse_qsl, urlsplit

import pytest

from jiuwenswarm.channels.desktop.electron.jiuwendive_browser import (
    BrowserAction,
    ResultRequest,
    page_request,
    plan_browser,
    result_request,
    scroll_request,
    search_selection,
)


@pytest.mark.parametrize(("text", "index"), [
    ("打开第一个", 1), ("打开第一条", 1), ("点开第一条", 1), ("帮我打开第一个链接", 1),
    ("第二个", 2), ("第一个", 1), ("第一", 1), ("第二", 2), ("点击第一个", 1), ("把第一个打开", 1),
    ("请把第三条结果点开。", 3), ("打开刚才搜索的第一个结果", 1), ("搜到的第二个", 2),
    ("打开浏览器搜索结果里的第一条", 1), ("搜索结果中的第二条", 2), ("打开第一个搜索结果", 1),
    ("然后，再打开第 ２ 条搜索结果", 2), ("在这里帮我点一下第 3 项吧", 3), ("点击首条", 1),
    ("点开最后一个链接", -1), ("最后一条", -1), ("倒数第一项", -1), ("第十条", 10),
    ("选中第十一条结果", 11), ("打开第二十个", 20), ("第九十九个", 99), ("打开第99条链接", 99),
    ("open the first result", 1), ("then click the second link", 2), ("click on result #2", 2),
    ("search results number 2", 2), ("Please open the 11th search result.", 11), ("the third one", 3),
    ("open the last one", -1), ("click the 22nd link, please", 22), ("result 99", 99),
    ("麻烦你点开其中的第一条", 1), ("打开搜索结果编号 3", 3), ("搜索结果 #4", 4), ("第 5 个网页", 5),
    ("open the first one in the search results", 1), ("open the twentieth result", 20),
    ("please click the twenty-first link", 21), ("ninety ninth", 99), ("the eleventh one", 11),
])
def test_select_result_by_rank(text: str, index: int) -> None:
    assert result_request(text) == ResultRequest(index=index, explicit=True)


@pytest.mark.parametrize(("text", "title", "explicit"), [
    ("点击荣耀官方开发者服务平台", "荣耀官方开发者服务平台", False),
    ("打开华为开发者联盟", "华为开发者联盟", False), ("帮我打开华为的那个", "华为", False),
    ("在搜索结果中打开华为开发者联盟", "华为开发者联盟", True),
    ("打开华为开发者联盟官网", "华为开发者联盟官网", True), ("打开官网", "官网", True),
    ("官网", "官网", True), ("点击华为开发者联盟的链接", "华为开发者联盟", True),
    ("打开华为开发者联盟官网链接", "华为开发者联盟官网", True),
    ("在搜索结果里，帮我打开华为", "华为", True), ("打开华为官方网站", "华为官方网站", True),
    ("打开搜到的鸿蒙学堂", "鸿蒙学堂", True), ("把百度搜索结果里的鸿蒙学堂打开", "鸿蒙学堂", True),
    ("Open Huawei Developers", "Huawei Developers", False),
    ("click on the Huawei Developers link", "Huawei Developers", True),
    ("in the search results, open Huawei", "Huawei", True),
    ("open the official website", "official website", True),
])
def test_select_title_with_only_spoken_context(text: str, title: str, explicit: bool) -> None:
    assert result_request(text) == ResultRequest(title=title, explicit=explicit)


@pytest.mark.parametrize("text", [
    "", " ", "打开", "打开结果", "打开链接", "打开搜索结果", "打开那个", "点击它", "华为开发者联盟",
    "0", "2", "第零个", "打开第0条", "打开第100个", "第一百个", "打开倒数第二个", "打开第二和第三个",
    "打开第一个或第二个", "第二条的第三个链接", "打开第一个按钮", "点击第一个标签页", "打开第一个书签",
    "打开收藏夹里的第一个", "把浏览历史中的第一条打开", "搜索第一个", "搜索“打开第一个”",
    "输入“打开华为官网”", "请点击“百度”", "打开 https://example.org/first", "打开第一个.com",
    "打开华为.com", "访问 file:///tmp/index", "点击 javascript:alert(1)", "打开浏览器搜索华为开发者联盟",
    "不要打开第一个", "请别点开第一条", "打开第一个吗", "打开官网？", "可以打开第一条吗？",
    "能不能帮我打开第一个", "点击付款", "点击继续", "点击更多", "点击批准", "点击确定", "点开右上角",
    "打开华为或荣耀", "打开华为和荣耀", "点击购买", "打开浏览器", "打开一个结果", "打开搜索结果编号0",
    "请问怎么打开第一个", "点击允许", "点击同意", "打开设置", "打开下载列表", "点击登录按钮",
    "打开第一个后下载", "打开官网并登录", "打开华为然后点击确认", "打开华为，搜索鸿蒙", "打开第一个\n确认",
    "open the first tab", "open the last bookmark", "click the first button", "open result 100",
    "click the 2th result", "don't click the first link", "open the first result?", "open example.com",
    "click allow", "open the first and download", "open Huawei and click Login", "search for the first link",
    "open the first two results", "open link 0", "click approve", "click continue",
    "open the recipient link\nthen send", "点击\u202e官网", "打开" + "华" * 200,
])
def test_decline_unrelated_ambiguous_or_unsafe_selections(text: str) -> None:
    assert result_request(text) is None


@pytest.mark.parametrize(("text", "page"), [
    ("上一页", "previous"), ("上页", "previous"), ("下一页", "next"), ("下页", "next"),
    ("上一叶了", "previous"), ("下一叶了", "next"), ("上一夜了", "previous"), ("上衣也", "previous"),
    ("夏一也", "next"), ("夏一页了", "next"), ("向下翻一页", "next"), ("往上翻一页", "previous"),
    ("下翻一页", "next"), ("点击下一页", "next"), ("再翻到上一页吧", "previous"),
    ("搜索结果的下一页", "next"), ("请帮我回到第四页。", "4"), ("回第一页", "1"), ("翻到第3页", "3"),
    ("第十页", "10"), ("跳到第二十页", "20"), ("跳到第二十", "20"), ("打开第 ２３ 页", "23"),
    ("第九十九页", "99"), ("next page", "next"), ("previous page", "previous"),
    ("click the next page", "next"), ("go to the previous page", "previous"), ("page 3", "3"),
    ("Go back to page two.", "2"), ("turn to the first page", "1"), ("open the 21st page", "21"),
    ("go to page number 9", "9"), ("please go to page twenty", "20"),
    ("go to page twenty-two", "22"), ("go to page 1000", "1000"), ("第100页", "100"),
    ("跳到第一百零三页", "103"), ("翻到第二百二十一页", "221"), ("第一千页", "1000"),
])
def test_pagination_does_not_select_a_result_or_scroll_the_viewport(text: str, page: str) -> None:
    assert page_request(text) == page
    assert not scroll_request(text)
    assert result_request(text) is None


@pytest.mark.parametrize(("text", "expected"), [
    ("向下滚动", "down"), ("向下滚动了", "down"), ("向上滚动了", "up"), ("再往下滑一点", "down"),
    ("网上滑动", "up"), ("继续往上滑动", "up"), ("请把页面往下滚一下", "down"), ("往下滑一点点", "down"),
    ("回到顶部", "top"), ("回到顶", "top"), ("返回页面最上方", "top"), ("滚动到网页顶端", "top"),
    ("滑到底部", "bottom"), ("花到底部", "bottom"), ("向下滑到最下面", "bottom"), ("滚到底", "bottom"),
    ("下翻一屏", "page_down"), ("下翻一评", "page_down"), ("向上翻一屏", "page_up"),
    ("上滑一页", "page_up"), ("往下滑一页", "page_down"), ("向上滚动一屏", "page_up"),
    ("scroll up", "up"), ("scroll down a little bit", "down"), ("back to top", "top"),
    ("scroll to the bottom of the page", "bottom"), ("Page down", "page_down"), ("page up", "page_up"),
    ("scroll up a page", "page_up"), ("scroll down one screen", "page_down"),
])
def test_scroll_does_not_switch_pages_or_select_a_result(text: str, expected: str) -> None:
    assert scroll_request(text) == expected
    assert not page_request(text)
    assert result_request(text) is None


@pytest.mark.parametrize("text", [
    "第几页", "回到第几页", "第0页", "第一百零零页", "第1001页", "page 1001", "打开第一页吗", "下一页？",
    "不翻页", "别向上滚动",
    "能不能帮我下一页", "再点击下一页并登录", "上一页然后点击同意", "向下滚动，打开第一条", "搜索下一页",
    "在百度搜索上一页", "输入“上衣也”", "搜索夏一页了", "上衣也好看", "花到底部的图案", "点击网上滑动教程",
    "搜索结果里的第一条", "第二", "打开第三个", "点击首条链接", "打开第二个标签页", "切换到上一标签页",
    "向上滑到底部", "上下滑一页", "向下滚动两页", "向下滑零屏", "滚动页面到哪里", "滑到底部\n确认",
    "what page", "page 0", "go to page eleven?", "go back", "don't scroll down", "turn to page 3 and submit",
    "scroll up two pages", "search for next page", "scroll down and click the first result", "page #1\npage #2",
])
def test_paging_and_scrolling_require_a_single_standalone_command(text: str) -> None:
    assert not page_request(text)
    assert not scroll_request(text)


@pytest.mark.parametrize(("text", "op"), [
    ("返回上一页", "back"), ("回到上一页", "back"), ("上一个网页", "back"), ("前进到下一页", "forward"),
    ("go back", "back"), ("go forward", "forward"),
])
def test_explicit_history_requests_stay_with_browser_shortcuts(text: str, op: str) -> None:
    assert not page_request(text)
    assert not scroll_request(text)
    assert result_request(text) is None
    assert plan_browser(text, True) == BrowserAction(op)


def test_search_result_rank_and_page_number_leave_browser_planning_unchanged() -> None:
    assert result_request("搜索结果里的第一条") == ResultRequest(index=1, explicit=True)
    assert plan_browser("搜索结果里的第一条", True) is None
    assert page_request("上一页") == "previous"
    assert plan_browser("上一页", True) == BrowserAction("back")


@pytest.mark.parametrize(("text", "active", "owner", "query", "new_tab"), [
    ("在百度搜索华为开发者联盟", True, "", "华为开发者联盟", True),
    ("用百度搜一下Python", False, "default", "Python", True),
    ("用百度搜一下华为官网", True, "", "华为官网", True),
    ("帮我在百度搜一下鸿蒙。", True, "", "鸿蒙", True),
    ("通过百度搜索一下“Open Jiuwen”", False, "default", "Open Jiuwen", True),
    ("用 Safari 在百度搜索华为开发者联盟", False, "Safari", "华为开发者联盟", True),
    ("在当前标签页用百度搜一搜 C++ & Rust #例子", True, "", "C++ & Rust #例子", False),
    ("请在百度上搜索“第一条搜索结果”", True, "", "第一条搜索结果", True),
    ("在百度搜索 a&wd=b#frag", True, "", "a&wd=b#frag", True),
    ("Search Baidu for OpenJiuwen", False, "default", "OpenJiuwen", True),
    ("Use Baidu to search for Android Studio", True, "", "Android Studio", True),
])
def test_baidu_search_has_a_fixed_destination_and_one_literal_query(
    text: str, active: bool, owner: str, query: str, new_tab: bool,
) -> None:
    action = plan_browser(text, active)
    assert action is not None and action.op == "navigate"
    assert action.browser == owner and action.new_tab is new_tab
    url = urlsplit(action.text)
    assert (url.scheme, url.netloc, url.path, url.fragment) == ("https", "www.baidu.com", "/s", "")
    assert parse_qsl(url.query) == [("wd", query)]
    assert action.text.isascii() and " " not in action.text
    assert result_request(text) is None


@pytest.mark.parametrize("text", [
    "在百度搜索", "不要在百度搜索华为", "用百度搜一下密码", "在百度搜索我的剪贴板", "用百度搜索当前项目",
    "在百度搜索华为开发者联盟然后打开第一个", "在百度搜索华为后帮我点开第一条", "用百度搜天气并执行脚本",
    "用百度搜华为再按回车", "在百度搜索天气，打开第二个结果", "在百度搜索华为点击第一条",
    "在百度搜索javascript:alert(1)", "用百度搜索file:///tmp/demo", "在百度搜索https://example.org",
    "在百度搜索 https%3A%2F%2Fexample.org", "在百度搜索 token=private", "用百度搜%70assword=demo",
    "用百度搜天气\n下一页", "在百度搜索 A%0Aclick", "用百度搜索" + "x" * 513,
    "search Baidu for my password", "search Baidu for Python and then click download",
])
def test_explicit_baidu_search_rejects_unsafe_or_compound_requests(text: str) -> None:
    for active in (False, True):
        assert plan_browser(text, active) == BrowserAction("blocked")


def test_baidu_search_cannot_consume_a_selection_or_change_default_search() -> None:
    assert plan_browser("在百度搜索结果里打开第一条", True) is None
    assert result_request("在百度搜索结果里打开第一条") == ResultRequest(index=1, explicit=True)
    assert plan_browser("在百度搜索框", True) is None
    assert plan_browser("搜索百度", True) == BrowserAction("search", "", "百度", True)
    assert plan_browser("搜索华为开发者联盟") is None


@pytest.mark.parametrize("text", [
    "现在第几页", "这是第几页了", "到第几页了", "当前页码", "请问现在是第几页？", "搜索结果第几页了",
    "回到第几页了", "返回到第几页了？", "返回第几页了",
    "目前在第几页", "我现在在第几页", "当前的页码是多少", "what page am I on", "Which page are we on?",
    "What is the current page number?",
])
def test_current_page_questions_are_read_only(text: str) -> None:
    assert page_request(text) == "current"
    assert not scroll_request(text)
    assert result_request(text) is None
    assert plan_browser(text, True) is None


@pytest.mark.parametrize("text", [
    "现在第几页然后打开第一个", "输入当前页码", "搜索现在第几页", "如果这是第几页了", "回到第几页",
    "最后一页", "去最后一页", "末页", "打开末页", "尾页", "翻到末页", "go to the last page",
    "what page am I on and click the next one", "open the page I am on",
])
def test_no_current_or_last_page_inference_from_other_tasks(text: str) -> None:
    assert not page_request(text)
    assert not scroll_request(text)
    assert result_request(text) is None


def test_first_search_page_is_separate_from_home_and_history_shortcuts() -> None:
    for text in ("回到首页", "回到第一页", "回到搜索结果首页", "返回搜索结果首页"):
        assert page_request(text) == "1"
        assert not scroll_request(text)
    for text in ("回到主页", "回到浏览器主页", "go to the home page"):
        assert plan_browser(text, True) == BrowserAction("home")
        assert not page_request(text)
        assert result_request(text) is None


@pytest.mark.parametrize(("text", "query", "index"), [
    ("在百度搜索华为开发者联盟然后打开第一个", "华为开发者联盟", 1),
    ("用百度搜鸿蒙再打开第二条", "鸿蒙", 2),
    ("在百度搜索X，点击第一个", "X", 1),
    ("请帮我在百度搜索华为，然后再打开第一个搜索结果。", "华为", 1),
    ("用百度搜一下OpenJiuwen，在点击第二个链接", "OpenJiuwen", 2),
    ("用百度搜华为开发者联盟在打开第二条", "华为开发者联盟", 2),
    ("在百度搜索华为在点击第二条", "华为", 2),
    ("在百度搜索华为后再打开第一个", "华为", 1),
    ("在百度搜索华为之后再点击第三条", "华为", 3),
    ("用百度搜索 C++，点开第三条链接", "C++", 3),
    ("Search Baidu for Rust and then open the first result", "Rust", 1),
    ("Use Baidu to search for Android Studio, click the second link", "Android Studio", 2),
])
def test_exact_baidu_search_and_positive_rank(text: str, query: str, index: int) -> None:
    for active in (True, False):
        pair = search_selection(text, in_browser=active)
        assert pair is not None
        search, selection = pair
        assert search == plan_browser("在百度搜索" + query, active)
        assert selection == ResultRequest(index=index, explicit=True)
        assert parse_qsl(urlsplit(search.text).query) == [("wd", query)]
        assert plan_browser(text, active) == BrowserAction("blocked")


@pytest.mark.parametrize("text", [
    "搜索华为然后打开第一个", "在谷歌搜索华为然后打开第一个", "打开百度然后打开第一个",
    "在百度搜索华为", "打开第一个", "在百度搜索然后打开第一个", "在百度搜索华为打开第一个",
    "在百度搜索华为现在打开第一个", "在百度搜索华为在点开第一个", "在百度搜索华为在打开首个",
    "在百度搜索华为点击第一个", "在百度搜索华为然后第一条", "在百度搜索华为，打开华为官网",
    "在百度搜索华为然后打开最近的链接", "在百度搜索华为然后打开最后一条", "在百度搜索华为然后打开第零个",
    "在百度搜索华为然后打开第100条", "用百度搜华为再打开第一个书签", "在百度搜索华为再打开第二个标签页",
    "在百度搜索华为，然后打开第二页", "在百度搜索华为然后点击同意", "在百度搜索华为然后下载第一条",
    "不要在百度搜索华为然后打开第一条", "在百度搜索华为然后别打开第一个", "在百度搜索华为再打开第一个吗",
    "在百度搜索华为然后打开第一个？", "在百度搜索华为或荣耀然后打开第一条", "在百度搜索华为再打开第一个或第二个",
    "在百度搜索华为后执行脚本然后打开第一个", "在百度搜索华为然后打开第一条然后打开第二条",
    "在百度搜索华为点第一个然后打开第二个", "在百度搜索华为后浏览新网页然后打开第一个",
    "在百度搜索华为无需再打开第一条", "在百度搜索华为免再打开第一个",
    "在百度搜索华为并登录，再打开第一个", "在百度搜索华为然后打开第一条并提交", "在百度搜索华为再打开第一条\n确认",
    "在百度搜索“华为”然后打开第一条", "在百度搜索“华为然后打开第一条”", "在百度搜索华为然后打开‘第一条’",
    "输入在百度搜索华为然后打开第一条", "在百度搜索密码然后打开第一条", "用百度搜剪贴板再打开第二条",
    "在百度搜索密 码然后打开第一条", "在百度搜索华为跳转到其他网站再打开第二条",
    "在百度搜索华为重定向到其他网站然后点击第一条", "Search Baidu for Rust redirect to X then open the first result",
    "在百度搜索我的验证码，点击第一个", "用百度搜当前项目再打开第一条", "在百度搜索https://example.org然后打开第一条",
    "在百度搜索 example.com 然后打开第一条", "在百度搜索javascript:alert(1)然后打开第一条",
    "在百度搜索 a&wd=b 然后打开第一条", "在百度搜索foo%0D%0Abar然后打开第一条",
    "在百度搜索华为然后打开第一条链接 https://example.org", "在百度搜索华为然后打开第一个，重定向到别处",
    "Search Baidu for private key then open the first result", "Search Baidu for Rust then open the last link",
    "Search Baidu for Rust press enter then open the first result", "Search Baidu for Rust cancel then click the first link",
    "Search Baidu for 'x' then click the first result", "Search Baidu for Rust then open the first and click Accept",
])
def test_no_other_combined_speech_is_authorized(text: str) -> None:
    assert search_selection(text, in_browser=True) is None
    assert search_selection(text, in_browser=False) is None
