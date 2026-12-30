# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Use independent SQLite connections against one synthetic local file-studio profile."""

from __future__ import annotations

import json
import os
import queue
import sys
import threading
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from jiuwenswarm.channels.desktop.electron import jiuwendive_studio as studio

pytestmark = pytest.mark.unit
Pair = tuple[studio.Studio, studio.Studio]


@pytest.fixture(autouse=True)
def local_user(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    home.mkdir()
    for key in ("HOME", "USERPROFILE", "LOCALAPPDATA"):
        monkeypatch.setenv(key, str(home))
    monkeypatch.setenv("JIUWENDIVE_EMBEDDING_DIR", str(home / "missing-weights"))
    for key in ("JIUWENDIVE_STUDIO_START", "OPENSKYDIVE_OPENAI_COMPATIBLE_BASE_URL", "OPENSKYDIVE_PROVIDER"):
        monkeypatch.delenv(key, raising=False)


def _open(root: Path) -> studio.Studio:
    return studio.Studio(root, lambda *_: None)


@pytest.fixture
def pair(tmp_path: Path) -> Iterator[Pair]:
    root = tmp_path / "profile" / "tools"
    with closing(_open(root)) as first, closing(_open(root)) as second:
        assert first.active_id == second.active_id
        yield first, second


def _source(client: studio.Studio, tmp_path: Path) -> tuple[Path, str]:
    path = tmp_path / "records" / "fees.md"
    path.parent.mkdir()
    path.write_text("Travel allowance 350.", encoding="utf-8")
    result = client.dispatch("import", {"paths": [str(path.parent)]})
    return path, result["files"][0]["id"]


def _replace(path: Path) -> None:
    before = path.stat()
    other = path.with_name("replacement.md")
    other.write_text("Travel allowance 850.", encoding="utf-8")
    os.utime(other, ns=(before.st_atime_ns, before.st_mtime_ns))
    other.replace(path)


@pytest.mark.parametrize("change", ["remove", "refresh", "replace"])
def test_in_flight_response_never_restores_outdated_or_removed_text(
    pair: Pair, tmp_path: Path, change: str,
) -> None:
    reader, peer = pair
    path, file_id = _source(reader, tmp_path)

    def during_inference(*_: object) -> str:
        if change == "remove":
            assert peer.dispatch("remove", {"fileId": file_id})["files"] == []
        else:
            _replace(path)
            if change == "refresh":
                assert peer.dispatch("refresh", {})["files"][0]["id"] == file_id
        return ""

    reader.reader.address = ("127.0.0.1", 9999, "mock")
    reader.reader.complete = Mock(side_effect=during_inference)
    with pytest.raises(studio.StudioError, match="变动"):
        reader.dispatch("analyze", {"operation": "summary", "ids": [file_id]})
    reader.reader.complete.assert_called_once()
    assert not peer.state()["messages"]
    assert reader.db.conn.execute("SELECT count(*) FROM answers").fetchone()[0] == 0
    with closing(_open(peer.projects.root)) as restarted:
        assert not restarted.state()["messages"]
        if change == "remove":
            assert restarted.dispatch("refresh", {})["files"] == []
        else:
            restarted.dispatch("refresh", {})
            answer = restarted.dispatch("analyze", {"operation": "summary", "ids": [file_id]})
            assert "850" in answer["text"] and "350" not in answer["text"]


@pytest.mark.parametrize("operation", ["catalog", "classify", "duplicates"])
def test_reports_without_citation_markers_still_track_their_sources(
    pair: Pair, tmp_path: Path, operation: str,
) -> None:
    reader, peer = pair
    path, file_id = _source(reader, tmp_path)
    answer = reader.dispatch("analyze", {"operation": operation, "ids": [file_id]})
    export = {"resultId": answer["id"], "format": "json"}
    assert not answer["citations"]
    assert json.loads(peer.dispatch("exportResult", export)) == answer
    assert peer.state()["messages"] == [answer]
    _replace(path)
    with pytest.raises(studio.StudioError, match="刷新"):
        peer.dispatch("exportResult", export)
    assert reader.state()["messages"] == []
    with closing(_open(peer.projects.root)) as restarted:
        assert not restarted.state()["messages"]


def test_old_segment_cannot_be_exported_after_an_index_replacement(pair: Pair, tmp_path: Path) -> None:
    reader, peer = pair
    _, file_id = _source(reader, tmp_path)
    reply = reader.dispatch("analyze", {"operation": "summary", "ids": [file_id]})
    segment = reply["citations"][0]["segmentId"]
    # Simulate an incomplete old client repair that retained the file row and answer.
    with peer.db.conn:
        peer.db.conn.execute("UPDATE parts SET id=id+100 WHERE id=?", (segment,))
    with pytest.raises(studio.StudioError, match="刷新"):
        reader.dispatch("exportResult", {"resultId": reply["id"], "format": "txt"})
    with pytest.raises(studio.StudioError):
        reader.dispatch("preview", {"fileId": file_id, "segmentId": segment})
    assert peer.state()["messages"] == []


def test_refresh_cannot_reinsert_a_file_removed_by_another_client(pair: Pair, tmp_path: Path) -> None:
    first, second = pair
    path, file_id = _source(first, tmp_path)
    second.db.conn.execute("PRAGMA busy_timeout=10")
    attempts = []

    def during_refresh(stage: str, *_: object) -> None:
        if stage == "读取本机文件":
            with pytest.raises(studio.StudioError, match="另一个工作台"):
                second.dispatch("remove", {"fileId": file_id})
            attempts.append(stage)

    first.db.progress = during_refresh
    first.dispatch("refresh", {})
    assert attempts == ["读取本机文件"]
    assert not second.dispatch("remove", {"fileId": file_id})["files"]
    assert not first.dispatch("refresh", {})["files"]
    assert path.read_text(encoding="utf-8") == "Travel allowance 350."
    with closing(_open(first.projects.root)) as restarted:
        assert not restarted.dispatch("refresh", {})["files"]
        assert not restarted.dispatch("import", {"paths": [str(path.parent)]})["files"]
        # Only a new explicit selection of the source itself can revoke its exclusion.
        restored = restarted.dispatch("import", {"paths": [str(path)]})
        assert restored["files"][0]["id"] != file_id



def test_new_projects_merge_and_stale_renames_require_review(pair: Pair) -> None:
    first, second = pair
    original = first.active_id
    first.dispatch("rename", {"name": "本地笔记"})
    with pytest.raises(studio.StudioError, match="另一个工作台"):
        second.dispatch("rename", {"name": "过期的修改"})
    assert second.state()["agent"]["name"] == "本地笔记"
    wish = {"wish": "核对差旅报销材料"}
    new_id = first.dispatch("create", wish)["agent"]["id"]
    assert second.dispatch("select", {"agentId": new_id})["agent"]["id"] == new_id
    third = second.dispatch("create", wish)
    assert len({x["name"] for x in third["agents"]}) == 3
    assert first.state()["agents"] == third["agents"]
    assert first.active_id == new_id
    assert second.dispatch("select", {"agentId": original})["agent"]["name"] == "本地笔记"
    with closing(_open(first.projects.root)) as reopened:
        assert reopened.active_id == original
        assert reopened.state()["agents"] == third["agents"]


def test_concurrent_first_open_and_creation_publish_unique_tools(tmp_path: Path) -> None:
    root = tmp_path / "profile" / "tools"
    gate = threading.Barrier(3, timeout=8)

    def work(_: int) -> tuple[str, str]:
        gate.wait()
        with closing(_open(root)) as service:
            original = service.active_id
            gate.wait()
            reply = service.dispatch("create", {"wish": "编制合同审阅清单"})
            return original, reply["agent"]["name"]

    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(work, range(3)))
    assert len({item[0] for item in results}) == 1
    assert len({item[1] for item in results}) == 3
    with closing(_open(root)) as reopened:
        assert len(reopened.state()["agents"]) == 4


def test_busy_startup_returns_a_retryable_protocol_error(pair: Pair) -> None:
    first, _ = pair
    messages = queue.Queue()
    replies = []

    def request(number: int) -> None:
        line = json.dumps({"id": number, "method": "state", "args": {}})
        messages.put(line.encode("utf-8") + b"\n")

    def emit(reply: dict) -> None:
        replies.append(reply)
        if reply["id"] == 1:
            first.db.conn.rollback()
            request(2)
        else:
            messages.put(b"")

    first.db.conn.execute("BEGIN IMMEDIATE")
    request(1)
    stream = SimpleNamespace(readline=lambda _: messages.get(timeout=6))
    try:
        studio._serve(stream, emit, first.projects.root)
    finally:
        first.db.conn.rollback()
    assert "另一个工作台" in replies[0]["error"]
    assert replies[1]["result"]["agent"]["id"] == first.active_id


@pytest.mark.skipif(os.name == "nt", reason="An open Windows DB may not be moved")
@pytest.mark.parametrize("replace", ["folder", "database"])
def test_open_connections_cannot_follow_same_name_replacements(pair: Pair, replace: str) -> None:
    first, second = pair
    folder = first.db.folder
    if replace == "folder":
        other_id = second.dispatch("create", {"wish": "资料整理"})["agent"]["id"]
        folder.rename(folder.with_name("detached"))
        (first.projects.root / other_id).rename(folder)
    else:
        db = folder / "library.sqlite3"
        db.rename(folder / "detached.sqlite3")
        db.write_bytes(b"replacement")
    with pytest.raises(studio.StudioError):
        first.dispatch("state", {})
    with pytest.raises(studio.StudioError):
        first.dispatch("rename", {"name": "未授权的修改"})
    if replace == "database":
        assert db.read_bytes() == b"replacement"


@pytest.mark.skipif(os.name == "nt", reason="Windows symlink creation is permission dependent")
def test_project_lock_does_not_open_redirected_files(pair: Pair, tmp_path: Path) -> None:
    first, _ = pair
    lock = first.projects.root / ".projects.lock"
    foreign = tmp_path / "elsewhere"
    foreign.write_bytes(b"independent")
    lock.unlink()
    lock.symlink_to(foreign)
    with pytest.raises(studio.StudioError):
        first.dispatch("create", {"wish": "新助手"})
    assert foreign.read_bytes() == b"independent"
    assert len(first.state()["agents"]) == 1



@pytest.mark.parametrize("form", ["case", "system"])
def test_directory_aliases_do_not_restore_excluded_files_or_read_another_project(
    pair: Pair, tmp_path: Path, form: str,
) -> None:
    reader, peer = pair
    source, file_id = _source(reader, tmp_path)
    peer.dispatch("remove", {"fileId": file_id})
    peer.dispatch("create", {"wish": "合同审阅"})
    peer.dispatch("example", {})
    if form == "system":
        if sys.platform != "darwin" or not str(tmp_path).startswith(("/private/var/", "/private/tmp/")):
            pytest.skip("This temporary volume has no macOS /private alias")
        folder = Path("/") / source.parent.relative_to("/private")
        tool = Path("/") / peer.db.folder.relative_to("/private")
    else:
        folder = source.parent.with_name(source.parent.name.upper())
        tool = peer.projects.root.with_name("TOOLS") / peer.active_id
        if not folder.exists() or not tool.exists():
            pytest.skip("The temporary volume is case sensitive")
    assert folder.samefile(source.parent) and tool.samefile(peer.db.folder)
    assert not reader.dispatch("import", {"paths": [str(folder), str(tool)]})["files"]
    assert not reader.dispatch("refresh", {})["files"]
    again = reader.dispatch("import", {"paths": [str(folder / source.name)]})
    assert [item["name"] for item in again["files"]] == [source.name]
    assert len(reader.dispatch("import", {"paths": [str(source)]})["files"]) == 1
