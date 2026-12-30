# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Exercise isolated, disposable file workspaces through the same commands as the desktop host."""

from __future__ import annotations

import base64
import csv
import io
import json
import os
import queue
import sqlite3
import sys
import threading
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from jiuwenswarm.channels.desktop.electron import jiuwendive_analysis as analysis
from jiuwenswarm.channels.desktop.electron import jiuwendive_library as library
from jiuwenswarm.channels.desktop.electron import jiuwendive_recipes as recipes
from jiuwenswarm.channels.desktop.electron import jiuwendive_studio as studio
from jiuwenswarm.channels.desktop.electron import jiuwendive_vectors as vectors

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    home.mkdir()
    for key in ("HOME", "USERPROFILE", "LOCALAPPDATA"):
        monkeypatch.setenv(key, str(home))
    for key in (
        "JIUWENDIVE_STUDIO_START", "OPENSKYDIVE_PROVIDER", "OPENSKYDIVE_OPENAI_COMPATIBLE_BASE_URL",
        "OPENAI_COMPATIBLE_API_KEY",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("JIUWENSWARM_DATA_DIR", str(home / "unused"))
    monkeypatch.setenv("JIUWENDIVE_EMBEDDING_DIR", str(home / "missing-model"))
    monkeypatch.setattr(analysis.http.client, "HTTPConnection", Mock(side_effect=AssertionError("unexpected model")))
    monkeypatch.setattr(vectors.urllib.request, "build_opener", Mock(side_effect=AssertionError("unexpected download")))


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


@contextmanager
def _open(root: Path, selected: str = "") -> Iterator[studio.Studio]:
    service = studio.Studio(root, lambda *_: None, selected=selected)
    try:
        yield service
    finally:
        service.close()


@pytest.fixture
def desk(tmp_path: Path) -> Iterator[studio.Studio]:
    with _open(tmp_path / "alice" / "file-tools") as service:
        yield service


def _import(service: studio.Studio, *paths: Path) -> dict:
    return service.dispatch("import", {"paths": [str(path) for path in paths]})


def _run(service: studio.Studio, operation: str, *ids: str) -> dict:
    return service.dispatch("analyze", {"operation": operation, "ids": list(ids)})


def _export(service: studio.Studio, answer: dict, kind: str) -> str:
    return service.dispatch("exportResult", {"resultId": answer["id"], "format": kind})


@pytest.mark.parametrize(("kind", "entry"), [("docx", "word/document.xml"), ("xlsx", "xl/worksheets/sheet1.xml")])
def test_office_export_checks_the_saved_answer_and_source(desk: studio.Studio, tmp_path: Path, kind: str, entry: str) -> None:
    source = _write(tmp_path / "details.txt", "服务验收表的编号为 92476。")
    _import(desk, source)
    answer = desk.dispatch("ask", {"query": "服务验收表编号"})
    args = {"format": kind, "resultId": answer["id"], "text": "untrusted"}
    exported = desk.dispatch("exportResult", args)
    assert exported["format"] == kind
    data = base64.b64decode(exported["base64"], validate=True)
    with zipfile.ZipFile(io.BytesIO(data)) as package:
        assert package.testzip() is None
        body = package.read(entry)
        assert b"92476" in body and b"untrusted" not in body
    source.write_text("服务验收表编号已更换。", encoding="utf-8")
    with pytest.raises(studio.StudioError):
        desk.dispatch("exportResult", args)


def test_profiles_are_local_to_the_os_account(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    paths = SimpleNamespace(get_profile_data_dir=lambda: Path(os.environ["JIUWENSWARM_DATA_DIR"]) / "profile")
    monkeypatch.setitem(sys.modules, "jiuwenswarm.common.paths", paths)
    roots = []
    for name in ("alice", "bob"):
        home = tmp_path / name
        for variable in ("HOME", "USERPROFILE", "LOCALAPPDATA"):
            monkeypatch.setenv(variable, str(home))
        root = studio.profile_root()
        assert root.is_relative_to(home) and root.name == "file-tools"
        roots.append(root)
    assert roots[0] != roots[1]


def test_agent_and_user_isolation_persist_through_restart_and_template_sharing(tmp_path: Path) -> None:
    root = tmp_path / "alice" / "tools"
    other = tmp_path / "bob" / "tools"
    source = _write(tmp_path / "original.txt", "星河项目的交付口令为蓝杉。")
    with _open(root) as alice:
        owner = alice.active_id
        file_id = _import(alice, source)["files"][0]["id"]
        answer = alice.dispatch("ask", {"query": "星河项目"})
        assert "蓝杉" in answer["text"]
        shared = alice.dispatch("exportTemplate", {})
        assert not any(value in shared for value in ("蓝杉", str(source), source.name, file_id, owner, answer["id"]))
        new = alice.dispatch("create", {"wish": "按合同核对交付日期和违约责任"})
        second = new["agent"]["id"]
        assert second != owner and "合同" in new["agent"]["name"]
        assert not new["files"] and not new["messages"]
        assert not _import(alice, root / owner)["files"]
        for method, args in (
            ("preview", {"fileId": file_id}), ("reveal", {"fileId": file_id}),
            ("remove", {"fileId": file_id}), ("analyze", {"operation": "summary", "ids": [file_id]}),
            ("exportResult", {"resultId": answer["id"], "format": "txt"}),
        ):
            with pytest.raises(studio.StudioError):
                alice.dispatch(method, args)
        alice.dispatch("rename", {"name": "合同核对"})
    with _open(other) as bob:
        assert not bob.state()["files"] and not bob.state()["messages"]
        with pytest.raises(studio.StudioError):
            bob.dispatch("select", {"agentId": owner})
        fresh = bob.dispatch("importTemplate", {"content": shared})
        assert fresh["agent"]["id"] != owner
        assert not fresh["files"] and not fresh["messages"] and "蓝杉" not in repr(fresh)
    with _open(root) as reopened:
        assert reopened.active_id == second and reopened.state()["agent"]["name"] == "合同核对"
        state = reopened.dispatch("select", {"agentId": owner})
        assert state["messages"] == [answer] and state["files"][0]["id"] == file_id
        assert json.loads(_export(reopened, answer, "json")) == answer
        assert reopened.dispatch("reveal", {"fileId": file_id}) == str(source)
    with _open(root, second) as launched:
        assert launched.state()["files"] == []


def test_directory_ingestion_skips_private_files_dependencies_and_the_index_itself(
    desk: studio.Studio, tmp_path: Path,
) -> None:
    directory = tmp_path / "reports"
    expected = _write(directory / "design" / "process.md", "保留正文")
    for name in (".env", ".git/notes.txt", "node_modules/lib.js", "private.pem", "credentials.json",
                 "~$report.docx", "library.sqlite3", ".ssh/config.txt", "tool.app/data.txt", "cache.unknown"):
        _write(directory / name, "mustneverappear")
    state = _import(desk, directory, expected, desk.projects.root, directory / "credentials.json")
    assert [row["name"] for row in state["files"]] == [expected.name]
    assert state["files"][0]["relative"] == str(expected.relative_to(tmp_path))
    assert "mustneverappear" not in repr(state)
    assert desk.db.search("mustneverappear")[0] == []
    assert not desk.db.search("保留正文")[1]


@pytest.mark.skipif(os.name == "nt", reason="Creating Windows symlinks needs host privileges.")
def test_directory_does_not_follow_links_or_import_hardlinks(desk: studio.Studio, tmp_path: Path) -> None:
    directory = tmp_path / "inbox"
    directory.mkdir()
    original = _write(tmp_path / "elsewhere/data.md", "outside")
    (directory / "redirect").symlink_to(original.parent, target_is_directory=True)
    (directory / "redirect.md").symlink_to(original)
    (directory / "alias.md").hardlink_to(original)
    state = _import(desk, directory)
    assert not state["files"] and original.read_text(encoding="utf-8") == "outside"


def test_incremental_refresh_invalidates_changed_segments_and_remembers_explicit_removals(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "alice/tools"
    directory = tmp_path / "work"
    one = _write(directory / "a.txt", "旧词 chromaticfilament")
    two = _write(directory / "b.md", "第二份文件")
    reader = Mock(wraps=library.documents.read_document)
    monkeypatch.setattr(library.documents, "read_document", reader)
    with _open(root) as service:
        files = _import(service, directory)["files"]
        a, b = files[0]["id"], files[1]["id"]
        answer = service.dispatch("ask", {"query": "chromaticfilament"})
        old = answer["citations"][0]
        assert old["fileId"] == a
        assert service.dispatch("refresh", {})["messages"] == [answer]
        assert reader.call_count == 2
        _write(one, "新版本 greenmeadowmark")
        with pytest.raises(studio.StudioError):
            service.dispatch("preview", {"fileId": a, "segmentId": old["segmentId"]})
        with pytest.raises(studio.StudioError):
            _export(service, answer, "txt")
        assert not service.db.search("chromaticfilament")[0]
        refreshed = service.dispatch("refresh", {})
        assert reader.call_count == 3 and not refreshed["messages"]
        assert [item["id"] for item in refreshed["files"]] == [a, b]
        assert service.db.search("greenmeadowmark")[0][0].file_id == a
        with pytest.raises(studio.StudioError):
            service.dispatch("preview", {"fileId": a, "segmentId": old["segmentId"]})
        service.dispatch("remove", {"fileId": a})
        assert one.read_text(encoding="utf-8") == "新版本 greenmeadowmark"
    two.unlink()
    third = _write(directory / "new.txt", "新增资料")
    with _open(root) as service:
        refreshed = service.dispatch("refresh", {})
        assert [item["name"] for item in refreshed["files"]] == [third.name]
        restored = _import(service, one)
        assert {item["name"] for item in restored["files"]} == {third.name, one.name}
        assert all(item["id"] != a for item in restored["files"])


def test_deleted_segments_disappear_from_search_answer_history_and_database(
    desk: studio.Studio, tmp_path: Path,
) -> None:
    marker = "scarletquartzmustardmutation"
    path = _write(tmp_path / "source.md", marker)
    other = _write(tmp_path / "kept.md", "unrelatedmaterial")
    files = _import(desk, path, other)["files"]
    selected = next(item["id"] for item in files if item["name"] == path.name)
    answer = desk.dispatch("ask", {"query": marker})
    assert marker in answer["text"]
    database = desk.db.folder / "library.sqlite3"
    assert marker.encode() in database.read_bytes()
    removed = desk.dispatch("remove", {"fileId": selected})
    assert not removed["messages"] and len(removed["files"]) == 1
    assert not desk.db.search(marker)[0]
    with pytest.raises(studio.StudioError):
        _export(desk, answer, "json")
    if not desk.db.fts or sqlite3.sqlite_version_info >= (3, 42):
        assert marker.encode() not in database.read_bytes()


def test_refresh_reclaims_freed_capacity_in_the_same_transaction(
    desk: studio.Studio, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(library, "MAX_SEGMENTS", 2)
    directory = tmp_path / "notes"
    one = _write(directory / "a.md", "old1")
    two = _write(directory / "b.md", "old2")
    _import(desk, directory)
    _write(one, "updated contents")
    two.unlink()
    _write(directory / "c.md", "newrecord")
    refreshed = desk.dispatch("refresh", {})
    assert [row["name"] for row in refreshed["files"]] == ["a.md", "c.md"]
    assert refreshed["stats"]["segments"] == 2 and desk.db.search("newrecord")[0]


def test_cancellation_rolls_back_new_sources_and_root_registrations(tmp_path: Path) -> None:
    root = tmp_path / "alice/tools"
    directory = tmp_path / "additional"
    original = _write(tmp_path / "retained.md", "originalcontents")
    _write(directory / "one.md", "partialone")
    _write(directory / "two.md", "partialtwo")
    with _open(root) as service:
        _import(service, original)
        answer = service.dispatch("ask", {"query": "originalcontents"})

        def progress(stage: str, done: int, total: int, detail: str) -> None:
            if done == 2 and total == 2 and detail == "two.md":
                service.cancel()

        service.db.progress = progress
        with pytest.raises(studio.Cancelled):
            _import(service, directory)
    with _open(root) as reopened:
        state = reopened.dispatch("refresh", {})
        assert [item["name"] for item in state["files"]] == [original.name]
        assert state["messages"] == [answer] and not reopened.db.search("partialone")[0]


def test_offline_examples_support_comparison_summary_and_precise_citation_preview(desk: studio.Studio) -> None:
    state = desk.dispatch("example", {})
    assert not state["model"]["vector"] and not state["model"]["local"]
    assert state["stats"]["vectors"] == 0 and len(state["files"]) == 4
    comparison = desk.dispatch("ask", {"query": "比较两个版本"})
    assert len(comparison["citations"]) == 2
    assert "80 元" in comparison["text"] and "100 元" in comparison["text"]
    response = desk.dispatch("ask", {"query": "餐补"})
    assert response["warnings"] and len(response["citations"]) == 2
    for citation in response["citations"]:
        payload = {"fileId": citation["fileId"], "segmentId": citation["segmentId"]}
        preview = desk.dispatch("preview", payload)
        matching = next(row for row in preview["parts"] if row["id"] == citation["segmentId"])
        assert matching["location"] == citation["location"] and citation["excerpt"] in matching["text"]
    with pytest.raises(studio.StudioError):
        desk.dispatch("reindex", {})
    assert _run(desk, "summary")["citations"] and _run(desk, "extract")["citations"]


def test_duplicate_detection_classification_comparison_and_catalog_never_modify_files(
    desk: studio.Studio, tmp_path: Path,
) -> None:
    directory = tmp_path / "reports"
    first = _write(directory / "first.txt", "付款金额为 100 元，责任人小林。")
    same = _write(directory / "sub" / "copy.txt", first.read_text(encoding="utf-8"))
    changed = _write(directory / "other.txt", "付款金额为 120 元，责任人小林。")
    originals = {file: file.read_bytes() for file in (first, same, changed)}
    files = _import(desk, directory)["files"]
    ids = {item["name"]: item["id"] for item in files}
    duplicates = _run(desk, "duplicates")["text"]
    assert first.name in duplicates and same.name in duplicates and changed.name not in duplicates
    assert "1 组" in duplicates and "财务票据" in _run(desk, "classify")["text"]
    assert "摘要相同" in _run(desk, "compare", ids[first.name], ids[same.name])["text"]
    comparison = _run(desk, "compare", ids[first.name], ids[changed.name])
    assert "100 元" in comparison["text"] and "120 元" in comparison["text"]
    with pytest.raises(studio.StudioError):
        _run(desk, "compare", ids[first.name])
    catalog = _run(desk, "catalog", ids[first.name], ids[same.name])
    rows = list(csv.reader(io.StringIO(_export(desk, catalog, "csv").removeprefix("\ufeff"))))
    assert len(rows) == 3 and all(len(row) == 4 for row in rows)
    assert changed.name not in repr(rows)
    assert {file: file.read_bytes() for file in originals} == originals


@pytest.mark.parametrize(("method", "args"), [
    ("shell", {}), ("state", []), ("create", {"wish": "  "}), ("create", {"wish": "x" * 601}),
    ("rename", {"name": "a\u202eb"}), ("ask", {"query": "x" * 1601}), ("ask", {"query": None}),
    ("import", {"paths": []}), ("import", {"paths": ["a"], "ocr": 1}), ("import", {"paths": [None]}),
    ("import", {"paths": ["x\0y"]}), ("import", {"paths": ["a"] * 4001}), ("import", {"paths": "a"}),
    ("analyze", {"operation": "summary", "ids": ["../"]}), ("analyze", {"operation": "remove", "ids": []}),
    ("select", {"agentId": "../other"}), ("importTemplate", {"content": "x" * 16385}),
])
def test_malformed_requests_cannot_change_state(desk: studio.Studio, method: str, args: object) -> None:
    before = desk.state()
    with pytest.raises(studio.StudioError):
        desk.dispatch(method, args)
    assert desk.state() == before


@pytest.mark.parametrize("segment", [None, False, True, "", [], -1, 2 ** 63])
def test_preview_requires_a_real_bounded_integer(
    desk: studio.Studio, tmp_path: Path, segment: object,
) -> None:
    file_id = _import(desk, _write(tmp_path / "data.txt", "content"))["files"][0]["id"]
    with pytest.raises(studio.StudioError):
        desk.dispatch("preview", {"fileId": file_id, "segmentId": segment})


def test_template_rejects_duplicate_keys_scripts_paths_and_untrusted_fields(desk: studio.Studio) -> None:
    raw = json.loads(desk.dispatch("exportTemplate", {}))
    valid = raw["recipe"]
    for invalid in (
        {"script": "open-tool"}, {"paths": ["/filesystem"]}, {"name": "bad\x00name"},
        {"skills": []}, {"skills": ["one"] * 7}, {"goal": "x" * 601}, {"skills": [1]},
    ):
        payload = json.dumps({**raw, "recipe": {**valid, **invalid}})
        with pytest.raises(studio.StudioError):
            desk.dispatch("importTemplate", {"content": payload})
    duplicate = json.dumps(raw).replace('"name":', '"name": "other", "name":', 1)
    with pytest.raises(studio.StudioError):
        desk.dispatch("importTemplate", {"content": duplicate})
    assert len(desk.state()["agents"]) == 1


def test_template_import_only_recreates_the_recipe_and_never_interpolates_the_goal_in_a_launcher(
    desk: studio.Studio,
) -> None:
    recipe = {
        "name": "清单", "goal": "仅作文本 /tmp/example && echo not-a-command", "skills": ["提取编号"],
    }
    template = recipes.serialize(recipe)
    created = desk.dispatch("importTemplate", {"content": template})
    assert recipes.parse_template(desk.dispatch("exportTemplate", {})) == recipe
    assert not created["files"] and not created["messages"]
    folder = Path(desk.dispatch("revealAgent", {}))
    for launcher in folder.glob("启动工具.*"):
        text = launcher.read_text(encoding="utf-8")
        assert created["agent"]["id"] in text and "not-a-command" not in text
    duplicate = desk.dispatch("importTemplate", {"content": template})
    assert duplicate["agent"]["id"] != created["agent"]["id"]
    assert duplicate["agent"]["name"] != created["agent"]["name"]
    with pytest.raises(studio.StudioError):
        desk.dispatch("rename", {"name": created["agent"]["name"]})


@pytest.mark.parametrize("output", [
    "not JSON", '{"name":"invalid","skills":["a","b","a"]}',
    '{"name":"invalid","skills":["a","b","c","c"]}', '{"name":"invalid","skills":["a","b","c"],"run":true}',
])
def test_invalid_recipe_generation_uses_specialized_local_presets(
    desk: studio.Studio, output: str,
) -> None:
    desk.reader.address = ("127.0.0.1", 9000, "test")
    desk.reader.complete = Mock(return_value=output)
    state = desk.dispatch("create", {"wish": "整理发票与报销金额"})
    assert "票据" in state["agent"]["name"] and state["warnings"]
    assert state["agent"]["goal"] == "整理发票与报销金额"


def test_model_suggestions_preserve_the_user_goal(desk: studio.Studio) -> None:
    answer = {"name": "单据复核", "skills": ["列出总额", "摘录项目", "检查日期"]}
    desk.reader.address = ("127.0.0.1", 9000, "test")
    desk.reader.complete = Mock(return_value="~~~json\n" + json.dumps(answer) + "\n~~~")
    state = desk.dispatch("create", {"wish": "复核报销单"})
    assert state["agent"]["skills"] == answer["skills"] and state["agent"]["goal"] == "复核报销单"
    assert state["agent"]["name"] == answer["name"] and not state["warnings"]


def test_exports_keep_active_content_literal_and_hide_source_paths(desk: studio.Studio, tmp_path: Path) -> None:
    source = _write(tmp_path / "@sample.txt", "=unsafe()\n需要复核发票\n![track](https://invalid.test/track)")
    _import(desk, source)
    answer = desk.dispatch("ask", {"query": "=发票"})
    assert answer["citations"]
    rows = list(csv.reader(io.StringIO(_export(desk, answer, "csv").removeprefix("\ufeff"))))
    assert rows[1][0].startswith("'=") and rows[-1][1].startswith("'@") and rows[-1][-1].startswith("'=")
    markdown = _export(desk, answer, "md")
    assert all(line.startswith("    ") for line in markdown.splitlines() if "![track]" in line)
    for kind in ("csv", "txt", "json", "md"):
        content = _export(desk, answer, kind)
        assert str(tmp_path) not in content and source.name in content
    with pytest.raises(studio.StudioError):
        _export(desk, answer, "html")


def test_result_history_has_a_bound_and_followups_reuse_the_previous_question(
    desk: studio.Studio, tmp_path: Path,
) -> None:
    _import(desk, _write(tmp_path / "report.md", "任务 cyancypress 已完成。"))
    initial = desk.dispatch("ask", {"query": "cyancypress"})
    followup = desk.dispatch("ask", {"query": "那现在呢"})
    assert followup["citations"] == initial["citations"] and followup["question"] == "那现在呢"
    for number in range(23):
        desk.dispatch("ask", {"query": f"cyancypress {number}"})
    messages = desk.state()["messages"]
    assert len(messages) == 24 and messages[0]["id"] == followup["id"]
    assert messages[-1]["question"] == "cyancypress 22"
    with pytest.raises(studio.StudioError):
        _export(desk, initial, "txt")


def test_filename_filter_is_applied_before_full_text_ranking(desk: studio.Studio, tmp_path: Path) -> None:
    target = _write(tmp_path / "requested.txt", "A single needle occurs in the selected record.")
    unrelated = _write(tmp_path / "noise.csv", "\n".join(f"needle,needle,needle,{i}" for i in range(820)))
    files = _import(desk, target, unrelated)["files"]
    file_id = next(row["id"] for row in files if row["name"] == target.name)
    hits, _ = desk.db.search("needle", [file_id])
    assert hits and all(hit.file_id == file_id for hit in hits)
    result = desk.dispatch("ask", {"query": "requested.txt needle"})
    assert [r["fileId"] for r in result["citations"]] == [file_id]


def test_keyword_fallback_when_fts_is_unavailable_includes_filenames(
    desk: studio.Studio, tmp_path: Path,
) -> None:
    desk.db.fts = False
    _import(desk, _write(tmp_path / "tangerinehawthorn.md", "plain body"))
    hits, hybrid = desk.db.search("tangerinehawthorn")
    assert not hybrid and [hit.text for hit in hits] == ["plain body"]


def test_comparison_respects_explicit_selection_order(desk: studio.Studio, tmp_path: Path) -> None:
    updated = _write(tmp_path / "a-current.md", "新版金额 120 元")
    old = _write(tmp_path / "z-original.md", "旧版金额 100 元")
    ids = {row["name"]: row["id"] for row in _import(desk, old, updated)["files"]}
    requested = [ids[old.name], ids[updated.name]]
    answer = _run(desk, "compare", *requested)
    assert [row["fileId"] for row in answer["citations"]] == requested
    assert "-旧版金额 100 元" in answer["text"] and "+新版金额 120 元" in answer["text"]


@pytest.mark.parametrize("reply", ["预算 10 元。[1]", "预算 100 元。[2]", "预算 100 元。", "预算 9 元。[9]", ""])
def test_invalid_model_citations_and_amounts_fall_back_to_the_original(
    desk: studio.Studio, tmp_path: Path, reply: str,
) -> None:
    _import(desk, _write(tmp_path / "budget.md", "确认预算 100 元。"))
    desk.reader.address = ("127.0.0.1", 9000, "test")
    desk.reader.complete = Mock(return_value=reply)
    result = desk.dispatch("ask", {"query": "预算"})
    assert "确认预算 100 元。" in result["text"] and result["warnings"]
    assert len(result["citations"]) == 1 and "原文" in result["mode"]


def test_model_amount_must_be_supported_by_the_actual_cited_source(
    desk: studio.Studio, tmp_path: Path,
) -> None:
    _import(desk, _write(tmp_path / "a.md", "预算 100 元。"), _write(tmp_path / "b.md", "费用 60 元。"))
    desk.reader.address = ("127.0.0.1", 9000, "test")
    desk.reader.complete = Mock(return_value="费用 60 元。[1]")
    invalid = _run(desk, "summary")
    assert invalid["warnings"] and "预算 100 元" in invalid["text"]
    desk.reader.complete = Mock(return_value="费用 60 元。[2]")
    valid = _run(desk, "summary")
    assert valid["text"] == "费用 60 元。[2]" and not valid["warnings"]
    assert valid["citations"][1]["name"] == "b.md"
    request = desk.reader.complete.call_args.args[0]
    assert str(tmp_path) not in repr(request) and len(request["资料"]) == 2

@pytest.mark.skipif(os.name == "nt", reason="Creating Windows symlinks requires host privileges.")
@pytest.mark.parametrize(("method", "payload"), [("rename", {"name": "新名称"}), ("example", {})])
def test_replacing_the_active_project_with_a_symlink_cannot_redirect_writes(
    desk: studio.Studio, tmp_path: Path, method: str, payload: dict,
) -> None:
    folder = desk.projects.root / desk.active_id
    previous = folder.with_name("detached")
    other = tmp_path / "other"
    other.mkdir()
    folder.rename(previous)
    folder.symlink_to(other, target_is_directory=True)
    try:
        with pytest.raises(studio.StudioError):
            desk.dispatch(method, payload)
        assert not list(other.iterdir())
    finally:
        folder.unlink()
        previous.rename(folder)


def test_cancel_frame_stops_only_matching_request_and_next_command_can_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = _write(tmp_path / "record.md", "replay data")
    frames = queue.Queue()
    replies = {}
    cancelled = threading.Event()
    original = studio.Studio.cancel

    def record_cancel(service: studio.Studio) -> None:
        original(service)
        cancelled.set()

    def send(payload: dict) -> None:
        frames.put(json.dumps(payload).encode() + b"\n")

    def read(limit: int) -> bytes:
        try:
            return frames.get(timeout=3)[:limit]
        except queue.Empty:
            return b""

    def emit(payload: dict) -> None:
        request_id = payload["id"]
        if "progress" in payload:
            if request_id == 1 and not cancelled.is_set():
                send({"id": 1, "cancel": True})
                assert cancelled.wait(timeout=2)
            elif request_id == 2:
                send({"id": 1, "cancel": True})
            return
        replies[request_id] = payload
        if request_id == 1:
            send({"id": 2, "method": "import", "args": {"paths": [str(path)]}})
        else:
            frames.put(b"")

    monkeypatch.setattr(studio.Studio, "cancel", record_cancel)
    send({"id": 1, "method": "import", "args": {"paths": [str(path)]}})
    studio._serve(SimpleNamespace(readline=read), emit, tmp_path / "tools")
    assert "取消" in replies[1]["error"]
    assert replies[2]["result"]["stats"] == {"files": 1, "segments": 1, "vectors": 0}


@pytest.mark.parametrize("frame", [
    b"not-json\n", b'{"id":false,"method":"state","args":{}}\n', b'{"id":1,"method":"state","args":[]}\n',
    b'{"id":1,"method":"state","args":{},"unexpected":true}\n', b'{"id":1,"method":"state","args":{}}',
])
def test_malformed_native_frames_do_not_reach_dispatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, frame: bytes,
) -> None:
    dispatch = Mock()
    monkeypatch.setattr(studio.Studio, "dispatch", dispatch)
    output = Mock()
    studio._serve(io.BytesIO(frame), output, tmp_path / "tools")
    dispatch.assert_not_called()
    output.assert_not_called()

def test_comparison_citations_jump_to_the_first_actual_difference(
    desk: studio.Studio, tmp_path: Path,
) -> None:
    common = "\n".join(f"共同条款 {number}" for number in range(65))
    first = _write(tmp_path / "before.md", common + "\n期限 10 天。")
    second = _write(tmp_path / "after.md", common + "\n期限 12 天。")
    files = {row["name"]: row["id"] for row in _import(desk, first, second)["files"]}
    answer = _run(desk, "compare", files[first.name], files[second.name])
    assert len(answer["citations"]) == 2
    for citation, duration in zip(answer["citations"], ("10 天", "12 天"), strict=True):
        preview = desk.dispatch("preview", {"fileId": citation["fileId"], "segmentId": citation["segmentId"]})
        selected = next(part for part in preview["parts"] if part["id"] == citation["segmentId"])
        assert duration in selected["text"] and duration in answer["text"]

def test_file_replaced_during_extraction_never_leaves_mismatched_text_or_fingerprint(
    desk: studio.Studio, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = _write(tmp_path / "changing.txt", "oldmarker")
    replacement = _write(tmp_path / "replacement.txt", "newmarker")
    read = library.documents.read_document

    def swap(source: Path, **options) -> library.documents.Document:
        result = read(source, **options)
        replacement.replace(source)
        return result

    with monkeypatch.context() as patch:
        patch.setattr(library.documents, "read_document", swap)
        result = _import(desk, path)
    assert not result["files"] and result["warnings"]
    _import(desk, path)
    assert desk.db.search("newmarker")[0] and not desk.db.search("oldmarker")[0]


def test_oversized_files_are_metadata_only_and_never_grouped_as_duplicates(
    desk: studio.Studio, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(library, "MAX_FILE", 8)
    first = _write(tmp_path / "one.txt", "sensitive-large-content")
    second = _write(tmp_path / "two.txt", "sensitive-large-content")
    reader = Mock(side_effect=AssertionError("over-limit file was parsed"))
    monkeypatch.setattr(library.documents, "read_document", reader)
    state = _import(desk, first, second)
    assert state["stats"] == {"files": 2, "segments": 0, "vectors": 0}
    assert all(row["warnings"] and not row["indexed"] for row in state["files"])
    duplicates = _run(desk, "duplicates")
    assert "0 组" in duplicates["text"] and duplicates["warnings"]
    assert "sensitive-large-content" not in repr(state)
    reader.assert_not_called()


def test_profile_mismatch_is_rejected_without_opening_another_users_library(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    other = tmp_path / "other-profile"
    monkeypatch.setitem(
        sys.modules, "jiuwenswarm.common.paths", SimpleNamespace(get_profile_data_dir=lambda: other),
    )
    with pytest.raises(studio.StudioError):
        studio.profile_root()
    assert not other.exists()

def test_corrupt_last_selection_does_not_discard_a_valid_existing_project(tmp_path: Path) -> None:
    root = tmp_path / "account" / "tools"
    with _open(root) as service:
        selected = service.active_id
        source = _write(tmp_path / "note.md", "local information")
        file_id = _import(service, source)["files"][0]["id"]
    (root / "current").write_bytes(b"\xff")
    with _open(root) as restored:
        assert restored.active_id == selected and restored.state()["files"][0]["id"] == file_id
        assert len(restored.state()["agents"]) == 1


@pytest.mark.parametrize("use_scan", [False, True])
def test_secondary_receipt_terms_require_corresponding_evidence_in_the_selected_text(
    desk: studio.Studio, tmp_path: Path, use_scan: bool,
) -> None:
    if use_scan:
        desk.db.fts = False
    travel = _write(tmp_path / "a.md", "返程后提交交通票据和住宿发票，财务审核后付款。")
    leave = _write(tmp_path / "b.md", "病假须出示医院开具的诊断证明。")
    store = _write(tmp_path / "c.md", "凭购物凭证在服务台办理退款。")
    invoice = _write(tmp_path / "d.md", "电子发票抬头须填写完整公司名称。")
    records = _import(desk, travel, leave, store, invoice)["files"]
    others = [item["id"] for item in records if item["name"] != travel.name]
    question = "报销需要什么凭证"
    desk.reader.address = ("127.0.0.1", 9000, "test")
    desk.reader.complete = Mock(return_value="请提交交通票据和住宿发票。[1]")
    result = desk.dispatch("ask", {"query": question})
    assert result["question"] == question and [item["name"] for item in result["citations"]] == [travel.name]
    assert desk.reader.complete.call_args.args[0]["任务"] == question
    assert not desk.db.search(question, others)[0]
    assert not desk.db.search("医保报销需要什么材料")[0]
    assert not desk.db.search("公司绩效奖金标准是多少")[0]
    assert [hit.name for hit in desk.db.search("差旅报账需要哪些票据")[0]] == [travel.name]
    assert [hit.name for hit in desk.db.search("病假证明")[0]] == [leave.name]


def test_explicit_subjects_do_not_cross_between_similar_policies(desk: studio.Studio, tmp_path: Path) -> None:
    _import(
        desk,
        _write(tmp_path / "costs.md", "出差报销需提交交通票据。"),
        _write(tmp_path / "health.md", "医药费报销需提供医院的发票。"),
    )
    for question, wanted in (
        ("医疗报销需要什么凭证", "health.md"),
        ("What is required for medical reimbursement?", "health.md"),
        ("差旅报销需要什么材料", "costs.md"),
        ("What receipts are needed for travel reimbursement?", "costs.md"),
    ):
        assert [hit.name for hit in desk.db.search(question)[0]] == [wanted], question


@pytest.mark.parametrize(("scores", "expected"), [
    ((0.45, 0.44), []),
    ((0.45, 0.30), ["a.md"]),
    ((0.53, 0.52), []),
    ((0.83, 0.82), ["a.md", "b.md"]),
])
def test_weak_vectors_need_a_clear_lead_but_strong_independent_sources_can_agree(
    desk: studio.Studio, tmp_path: Path, scores: tuple[float, float], expected: list[str],
) -> None:
    def similarities(question: str, rows: Iterator[tuple[int, bytes]], check: vectors.Check) -> dict[int, float]:
        check()
        assert question == "多久浇一次水"
        return {key: scores[int(data)] for key, data in rows}

    engine = desk.db.vectors
    engine.installed = True
    engine.reason = ""
    engine.encode = Mock(return_value=[b"0", b"1"])
    engine.similarities = similarities
    _import(desk, _write(tmp_path / "a.md", "盆栽每周补水。"), _write(tmp_path / "b.md", "花草定期补水。"))
    hits, used = desk.db.search("多久浇一次水")
    assert used and [hit.name for hit in hits] == expected
