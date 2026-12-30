# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Unsupported local model output should fall back to the actual source, including signed amounts."""

from __future__ import annotations

from unittest.mock import Mock

import pytest

from jiuwenswarm.channels.desktop.electron import jiuwendive_analysis as analysis
from jiuwenswarm.channels.desktop.electron.jiuwendive_library import Evidence

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(("answer", "source"), [
    ("净利润为 100 万元。[1]", "净利润 -100 元，尚未验收，负责人小林"),
    ("净利润为 100 元。[1]", "净利润 -100 元"),
    ("净利润为 100 元。[1]", "净利润 负100 元"),
    ("净利润为 -100 元。[1]", "净利润 100 元"),
    ("净利润为 100 万元。[1]", "净利润 100 元"),
    ("净利润为 100 美元。[1]", "净利润 100 元"),
    ("净利润为 $100。[1]", "净利润 ¥100"),
    ("已验收，负责人小王。[1]", "尚未验收，负责人小林"),
    ("已验收。[1]", "产品还未验收。"),
    ("负责人小王。[1]", "负责人小林"),
    ("可报销。[1]", "不可报销"),
    ("退款已到账。\n已支付。[1]", "已支付"),
    ("退款已到账。已经付款。[1]", "已付款"),
    ("[1]", "已付款"),
    ("Revenue was $5,000. [1]", "Revenue was $500."),
    ("Progress is 15%. [1]", "Progress is 15."),
    ("[1] Within 5 business days.", "Within 5 days."),
    ("[9] missing\n[1] present", "present"),
    ("总额 330 元 [1]", "总额见附件。"),
])
def test_unsubstantiated_claims_use_the_source_instead(answer: str, source: str) -> None:
    hit = Evidence("1", 4, "330 元.txt", "第一页", source)
    reader = Mock(address=True)
    reader.complete.return_value = answer
    store = Mock()
    analysis.Analyst(store, reader, "检查")._answer("结果如何", [hit], "混合检索")
    _, output, evidence, mode, warnings = store.save_answer.call_args.args
    assert source in output and evidence == [hit] and warnings and "原文" in mode


@pytest.mark.parametrize(("answer", "source"), [
    ("净利润为 -100 元。[1]", "净利润 −100 元"),
    ("销售额为 1,200.00 元。[1]", "销售额 1200 元。"),
    ("[1]净利润为 ¥100。", "净利润为人民币 100 元"),
    ("预计 5 个工作日内完成。[1]", "5 工作日内完成"),
    ("负责人为小林。[1]", "负责人小林"),
    ("项目已经验收。[1]", "已验收"),
    ("[1]餐补 100 元。", "餐补 100 元"),
    ("[1] The claim is due in 5 business days.", "Submit within 5 business days."),
    ("Amount was USD 5,000. [1]", "Amount $5000."),
    ("[1] 7 月 18 日前由小林完成。", "小林在 7 月 18 日前完成。"),
])
def test_equivalent_formatting_and_supported_facts_are_accepted(answer: str, source: str) -> None:
    assert analysis._valid_citations(answer, [Evidence("1", 4, "note.txt", "page 1", source)])
