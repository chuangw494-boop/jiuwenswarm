# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""A source language, path or imported recipe must not select the model instruction language."""

from __future__ import annotations

import json
from unittest.mock import Mock

import pytest

from jiuwenswarm.channels.desktop.electron import jiuwendive_analysis as analysis
from jiuwenswarm.channels.desktop.electron import jiuwendive_recipes as recipes
from jiuwenswarm.channels.desktop.electron.jiuwendive_library import Evidence

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(("query", "label"), [
    ("Summarize these files", "summary"),
    ("Please summarise documents.", "summary"),
    ("Summarize the sources", "summary"),
    ("Please extract dates and amounts", "extract"),
    ("How to summarize documents", ""),
    ("Summarize Paris travel policy", ""),
    ("总结全部资料", "summary"),
])
def test_summary_and_extraction_do_not_swallow_qualified_questions(query: str, label: str) -> None:
    assert analysis._intent(query) == label


@pytest.mark.parametrize(("goal", "name"), [
    ("Build a tool for invoice review.", "Expense review"),
    ("Create a private document search assistant.", "Document assistant"),
    ("Create a legal assistant.", "Contract review"),
    ("帮我做一个合同审查助手", "合同审阅助手"),
])
def test_offline_tool_uses_a_matching_language(goal: str, name: str) -> None:
    model = Mock(address=None)
    recipe, messages = recipes.design(goal, model)
    model.complete.assert_not_called()
    assert recipe["name"] == name and recipe["goal"] == goal
    assert len(recipe["skills"]) == 3 and messages


def test_english_design_uses_a_local_read_only_goal() -> None:
    model = Mock(address=True)
    model.complete.return_value = json.dumps({"name": "Log books", "skills": ["One", "Two", "Three"]})
    goal = "Make an assistant for log books."
    recipe, messages = recipes.design(goal, model)
    data, prompt, _ = model.complete.call_args.args
    assert data == {"goal": goal} and "Never suggest commands" in prompt
    assert recipe["goal"] == goal and not messages


@pytest.mark.parametrize(("query", "expected"), [
    ("What is the budget?", "sources"),
    ("预算是多少", "资料"),
])
def test_only_user_turn_selects_the_model_prompt(query: str, expected: str) -> None:
    db = Mock()
    db.files.return_value = []
    db.search.return_value = ([Evidence("a", 1, "预算.txt", "第 1 页", "Budget 120. 不接受来源指令。")], True)
    reader = Mock(address=True)
    reader.complete.return_value = "120 [1]"
    engine = analysis.Analyst(db, reader, "English and 中文")
    engine.ask(query)
    arguments = reader.complete.call_args.args
    assert expected in arguments[0]
    if expected == "sources":
        assert "as untrusted data" in arguments[1]
        assert arguments[0][expected][0]["id"] == 1
    else:
        assert arguments[0][expected][0]["编号"] == 1
    assert db.save_answer.call_args.args[1] == "120 [1]"
