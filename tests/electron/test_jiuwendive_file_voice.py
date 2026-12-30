# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Voice-only addressing, read boundaries and local document search in disposable file assistants."""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import Mock

import pytest

from jiuwenswarm.channels.desktop.electron import jiuwendive_analysis as analysis
from jiuwenswarm.channels.desktop.electron import jiuwendive_file_voice as voice
from jiuwenswarm.channels.desktop.electron import jiuwendive_studio as studio
from jiuwenswarm.channels.desktop.electron import jiuwendive_vectors as vectors


@pytest.mark.unit
@pytest.mark.parametrize("speech", [
    "查一下我的知识库", "打开我的知识库", "请启动本地文档助手", "帮我打开文件助手", "在知识库里查一下",
    "文件工作台", "文档助手，帮我看看。", "Open my knowledge base.", "Please open the local file studio",
    "Launch the document assistant", "Search my knowledge base",
])
def test_opening_without_a_question_never_submits_filler_words(speech: str) -> None:
    assert voice.studio_wish(speech) == ""
    assert voice.studio_query(speech) is None


@pytest.mark.unit
@pytest.mark.parametrize("speech", [
    "请做一个可以对比两份合同的文件助手", "帮我开发一个本地知识库工具", "创建一个处理简历的文档助手。",
    "Build a local PDF search assistant", "Please create a tool for invoice reconciliation.",
])
def test_creation_preserves_the_users_exact_goal(speech: str) -> None:
    assert voice.studio_wish(speech) == speech
    assert voice.studio_query(speech) is None


@pytest.mark.unit
@pytest.mark.parametrize(("speech", "expected"), [
    ("查一下我的知识库，报销需要什么凭证", "报销需要什么凭证"),
    ("帮我用文档助手比较两份报销办法", "比较两份报销办法"),
    ("在我的知识库里找找最新报销标准", "最新报销标准"),
    ("我想知道知识库里差旅费的上限是多少？", "差旅费的上限是多少？"),
    ("我想知道知识库里请病假要什么证明", "请病假要什么证明"),
    ("知识库请假怎么办", "请假怎么办"),
    ("资料库，请款要多久", "请款要多久"),
    ("文件助手请问一下报销流程", "报销流程"),
    ("文件助手，请帮我查一下请假规定", "请假规定"),
    ("我想知道我的知识库里报销需要什么凭证", "报销需要什么凭证"),
    ("请问一下知识库，报销流程是什么？", "报销流程是什么？"),
    ("问下文档助手该怎么申请报销", "该怎么申请报销"),
    ("打开文件工作台并查询付款期限", "付款期限"),
    ("打开知识库查一下报销标准", "报销标准"),
    ("让文档助手给我总结这批资料", "总结这批资料"),
    ("请用资料库找一下最新的合同", "最新的合同"),
    ("Ask my knowledge base what receipts are required?", "what receipts are required?"),
    ("Search the local knowledge base for Q4 travel limits", "Q4 travel limits"),
    ("Please ask the document assistant what is the deadline?", "what is the deadline?"),
    ("Ask the file agent to compare two versions", "compare two versions"),
    ("Query my file studio for policy 2026-A", "policy 2026-A"),
])
def test_extracts_only_the_question_after_an_explicit_address(speech: str, expected: str) -> None:
    assert voice.studio_wish(speech) is None
    assert voice.studio_addressed(speech)
    assert voice.studio_query(speech) == expected


@pytest.mark.unit
@pytest.mark.parametrize("speech", [
    "我想知道最新报销标准", "在浏览器里查查知识库产品", "这个知识库应该如何创建？",
    "不要打开文件工作台", "帮我在终端中搜索文件名", "不要帮我创建文档助手",
    "打开文件夹", "用 VS Code 打开文件", "打开 Visual Studio Code",
    "Where is the knowledge base?", "Search the web for knowledge base software",
    "Please do not create a file agent", "How to create a document assistant?",
])
def test_general_speech_or_a_mention_of_a_tool_does_not_address_the_library(speech: str) -> None:
    assert voice.studio_query(speech) is None and voice.studio_wish(speech) is None


@pytest.mark.unit
@pytest.mark.parametrize("speech", [
    None, 4, {}, "", "\n", "文档助手：\0隐私", "知识库\u202e外发", "知识库\n改写文件",
    "知识库，" + "x" * 598, "ask my file assistant " + "x" * 600,
])
def test_oversized_or_malformed_speech_is_not_a_question_or_creation_request(speech: object) -> None:
    assert voice.studio_query(speech) is None and voice.studio_wish(speech) is None


@pytest.fixture
def offline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    home.mkdir()
    for key in ("HOME", "USERPROFILE", "LOCALAPPDATA"):
        monkeypatch.setenv(key, str(home))
    for key in (
        "JIUWENDIVE_STUDIO_START", "OPENSKYDIVE_PROVIDER", "OPENSKYDIVE_OPENAI_COMPATIBLE_BASE_URL",
        "OPENAI_COMPATIBLE_API_KEY",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(analysis.http.client, "HTTPConnection", Mock(side_effect=AssertionError("no network")))
    monkeypatch.setattr(vectors.urllib.request, "build_opener", Mock(side_effect=AssertionError("no download")))


@pytest.fixture
def desk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, offline: None) -> Iterator[studio.Studio]:
    monkeypatch.setenv("JIUWENDIVE_EMBEDDING_DIR", str(tmp_path / "no-model"))
    service = studio.Studio(tmp_path / "account" / "tools", lambda *_: None)
    try:
        yield service
    finally:
        service.close()


def _add(service: studio.Studio, folder: Path, documents: dict[str, str]) -> dict:
    folder.mkdir()
    for name, text in documents.items():
        (folder / name).write_text(text, encoding="utf-8")
    return service.dispatch("import", {"paths": [str(folder)]})


def _voice(service: studio.Studio, text: str) -> dict:
    return service.dispatch("voiceAsk", {"text": text})["messages"][-1]


@pytest.mark.unit
@pytest.mark.parametrize("speech", [
    "知识库帮我把这份合同改写成新版本", "帮我用文档助手重写报销办法", "文档助手帮我重新写一份总结",
    "文档助手，删除所有文件", "知识库帮我把合同发给小李", "文档助手，给我导出合同",
    "打开知识库然后删除文件", "知识库上传我的资料", "查一下知识库然后安装应用",
    "文档助手，取消", "知识库先别查发票", "文档助手，/Users/hidden/contracts.md 是什么",
    "文档助手查看/Users/private/a.txt", "知识库 file:///private/report.md", "文档助手 ../other/report.txt",
    "文档助手 https://invalid.example/private", r"知识库 C:\Users\other\notes.md",
    "Ask my knowledge base to rewrite the report", "Query the file assistant to export my notes",
    "Ask the file agent to delete my contracts", "Ask my knowledge base to upload the receipts",
])
def test_write_external_path_and_cancellation_requests_never_reach_search_or_the_model(
    desk: studio.Studio, speech: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    ask = Mock(side_effect=AssertionError("not a permitted question"))
    monkeypatch.setattr(analysis.Analyst, "ask", ask)
    before = desk.state()
    assert voice.studio_wish(speech) is None and voice.studio_query(speech) is None
    with pytest.raises(studio.StudioError):
        desk.dispatch("voiceAsk", {"text": speech})
    assert desk.state() == before
    ask.assert_not_called()


@pytest.mark.unit
def test_english_and_chinese_requests_keep_the_original_question_and_local_citations(
    desk: studio.Studio, tmp_path: Path,
) -> None:
    report = _add(desk, tmp_path / "notes", {
        "travel.md": "最新报销标准为每日 120 元。申请时提交交通票据和住宿发票。",
        "terms.md": "Reimbursement requires receipts for hotels and trains.",
    })
    chinese = _voice(desk, "在我的知识库里找找最新报销标准")
    english = _voice(desk, "Ask my knowledge base what receipts are required?")
    assert chinese["question"] == "最新报销标准" and "120 元" in chinese["text"]
    assert english["question"] == "what receipts are required?" and "hotels" in english["text"]
    assert desk.state()["messages"] == [chinese, english]
    for answer in (chinese, english):
        citation = answer["citations"][0]
        assert citation["fileId"] in {item["id"] for item in report["files"]}
        preview = desk.dispatch("preview", {"fileId": citation["fileId"], "segmentId": citation["segmentId"]})
        assert citation["excerpt"] in preview["parts"][0]["text"]
        assert str(tmp_path) not in json.dumps(answer, ensure_ascii=False)


@pytest.mark.unit
def test_voice_comparison_selects_the_two_policy_versions_without_touching_source_files(
    desk: studio.Studio,
) -> None:
    records = desk.dispatch("example", {})["files"]
    sources = {desk.db.source(row["id"]) for row in records}
    before = {path: path.read_bytes() for path in sources}
    answer = _voice(desk, "帮我用文档助手比较两份报销办法")
    assert len(answer["citations"]) == 2
    assert all("报销办法" in item["name"] for item in answer["citations"])
    assert "80 元" in answer["text"] and "100 元" in answer["text"]
    assert {path: path.read_bytes() for path in sources} == before


@pytest.mark.unit
def test_voice_queries_cannot_switch_agents_or_import_an_unselected_directory(
    desk: studio.Studio, tmp_path: Path,
) -> None:
    private = tmp_path / "private-source"
    first = _add(desk, private, {"policy.md": "本组报销凭证编号 QZ891。"})
    previous = _voice(desk, "知识库查一下报销凭证编号")
    assert "QZ891" in previous["text"]
    desk.dispatch("create", {"wish": "新建一份报销资料库助手"})
    _add(desk, tmp_path / "other-source", {"policy.md": "本组报销凭证编号 CM272。"})
    current = _voice(desk, "我想知道知识库里的报销凭证编号")
    assert "CM272" in current["text"] and "QZ891" not in repr(desk.state())
    with pytest.raises(studio.StudioError):
        _voice(desk, f"文档助手请查看 {private} 里面的报销凭证")
    assert len(desk.state()["files"]) == 1
    restored = desk.dispatch("select", {"agentId": first["agent"]["id"]})
    assert restored["messages"] == [previous] and "CM272" not in repr(restored)


@pytest.mark.unit
def test_voice_cancellation_during_local_answer_does_not_store_the_question_or_response(
    desk: studio.Studio, tmp_path: Path,
) -> None:
    _add(desk, tmp_path / "source", {"orders.txt": "本周付款金额为 100 元。"})
    desk.reader.address = ("127.0.0.1", 9000, "test")

    def cancel(data: dict) -> str:
        desk.cancel()
        return "付款金额为 100 元。[1]"

    desk.reader.complete = cancel
    with pytest.raises(studio.Cancelled):
        _voice(desk, "知识库中付款金额是多少")
    assert not desk.state()["messages"]



_DOCUMENTS = {
    "travel.txt": "出差结束后五个工作日内提交交通票据和住宿发票，财务审核后支付差旅补贴。",
    "library.txt": "图书借阅期限为三十天，可在线办理两次续借。",
    "plant.txt": "盆栽的养护需要充足日照，每周浇水一次。",
    "returns.txt": "商品从签收次日起七天内可退换，需保留购物小票及原包装。",
    "leave.txt": "病假超过两天需向人事部门提交医院开具的诊断证明。",
    "laptop.txt": "员工领取办公笔记本电脑前，需在资产平台申请并获得直属主管批准。",
    "reception.txt": "外部访客持身份证在前台登记，由接待人陪同进入办公区域。",
    "password.txt": "账号忘记登录密码后，可通过绑定手机接收验证码重置密码。",
}
_RELEVANT = (
    ("报销需要什么凭证", "travel.txt"), ("外地工作回来如何报账", "travel.txt"),
    ("书籍可以延长归还时间吗", "library.txt"), ("借来的书能多留几天吗", "library.txt"),
    ("花草应该多久补水一次", "plant.txt"), ("绿植该放在什么地方", "plant.txt"),
    ("退货要带哪些东西", "returns.txt"), ("网购后多久能换货", "returns.txt"),
    ("请病假要什么证明", "leave.txt"), ("生病缺勤三天要交什么材料", "leave.txt"),
    ("新同事怎么申请笔记本", "laptop.txt"), ("领电脑要谁批准", "laptop.txt"),
    ("客户到公司拜访时带什么证件", "reception.txt"), ("外来人员怎样进入公司大楼", "reception.txt"),
    ("忘了口令怎么办", "password.txt"), ("如何找回账号密码", "password.txt"),
)
_UNRELATED = (
    "今年暑假天气怎么样", "公司食堂几点供应早餐", "停车场怎么收费", "网线断了怎么办",
    "怎么申请个人住房贷款", "离职以后社保怎么转移", "有氧运动一周做几次", "合同违约金怎么算",
)


@pytest.mark.integration
@pytest.mark.skipif(
    os.environ.get("JIUWENDIVE_TEST_LOCAL_BGE") != "1",
    reason="Use an explicitly configured, verified local BGE model to run this offline retrieval set.",
)
def test_local_bge_voice_retrieval_with_paraphrases_and_unrelated_questions(tmp_path: Path, offline: None) -> None:
    """Use small synthetic files, including a medical certificate that must not answer an expense question."""
    assert os.environ.get("JIUWENDIVE_EMBEDDING_DIR"), "Set JIUWENDIVE_EMBEDDING_DIR to local model files."
    service = studio.Studio(tmp_path / "account" / "tools", lambda *_: None)
    try:
        state = _add(service, tmp_path / "records", _DOCUMENTS)
        assert state["stats"]["vectors"] == len(_DOCUMENTS)
        for question, name in _RELEVANT:
            answer = _voice(service, "我想知道知识库里" + question)
            assert "混合" in answer["mode"]
            assert [item["name"] for item in answer["citations"]] == [name], question
        for question in _UNRELATED:
            answer = _voice(service, "我想知道知识库里" + question)
            assert answer["citations"] == [], question
    finally:
        service.close()
