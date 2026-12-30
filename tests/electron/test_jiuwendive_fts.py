# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Personal knowledge base migrations must not skip sources, retain deleted terms or call a model."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock

import pytest

from jiuwenswarm.channels.desktop.electron import jiuwendive_library as library

pytestmark = pytest.mark.unit


def _connect(folder: Path, callback=lambda: None) -> library.Library:
    return library.Library(folder, Mock(enabled=False, reason="offline"), lambda *_: None, callback)


def _needs_fts() -> None:
    if sqlite3.sqlite_version_info < (3, 42, 0):
        pytest.skip("Run the full-text migration on SQLite 3.42 or later")
    try:
        with closing(sqlite3.connect(":memory:")) as probe:
            probe.execute("CREATE VIRTUAL TABLE test USING fts5(t)")
    except sqlite3.OperationalError:
        pytest.skip("This build has no FTS5")


def _seed(folder: Path, patch: pytest.MonkeyPatch) -> None:
    folder.mkdir(parents=True)
    saved = folder.parent.parent / "review.md"
    saved.write_text("approved migration terms\n\n" + "backfill engine " * 150, encoding="utf-8")
    with patch.context() as older:
        older.setattr(library.sqlite3, "sqlite_version_info", (3, 41, 0))
        db = _connect(folder)
        try:
            assert not db.fts
            db.ingest([saved], ocr=False)
            assert db.search("migration")[0]
        finally:
            db.close()


def test_new_engine_backfills_old_data_only_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _needs_fts()
    folder = tmp_path / "profile" / "index"
    _seed(folder, monkeypatch)
    progress = Mock()
    db = _connect(folder, progress)
    assert db.fts and progress.call_count > 1
    size = db.conn.execute("SELECT COUNT(*) FROM parts").fetchone()[0]
    assert size == db.conn.execute("SELECT COUNT(*) FROM words").fetchone()[0]
    assert db.search("migration")[0] and db.search("review")[0]
    db.close()
    progress.reset_mock()
    db = _connect(folder, progress)
    progress.assert_not_called()
    assert db.search("backfill")[0]
    assert size == db.conn.execute("SELECT COUNT(*) FROM words").fetchone()[0]
    db.close()


def test_cancel_during_repair_rolls_back_then_retries(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _needs_fts()
    folder = tmp_path / "profile" / "index"
    _seed(folder, monkeypatch)
    with pytest.raises(library.Cancelled):
        _connect(folder, Mock(side_effect=[None, library.Cancelled("cancel")]))
    db = _connect(folder)
    assert db.search("migration")[0]
    assert db.conn.execute("SELECT COUNT(*) FROM parts").fetchone()[0] == db.conn.execute(
        "SELECT COUNT(*) FROM words").fetchone()[0]
    db.close()


def test_cleanup_on_downgrade_and_reupgrade(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _needs_fts()
    folder = tmp_path / "profile" / "index"
    _seed(folder, monkeypatch)
    db = _connect(folder)
    marker = "emeraldsuntree"
    file = tmp_path / "private.md"
    file.write_text(marker, encoding="utf-8")
    db.ingest([file], ocr=False)
    key = db.search(marker)[0][0].file_id
    db.close()
    assert marker.encode() in (folder / "library.sqlite3").read_bytes()
    with monkeypatch.context() as older:
        older.setattr(library.sqlite3, "sqlite_version_info", (3, 41, 0))
        db = _connect(folder)
        assert not db.fts
        db.remove(key)
        assert db.search("migration")[0]
        assert not db.search(marker)[0]
        db.close()
    assert marker.encode() not in (folder / "library.sqlite3").read_bytes()
    db = _connect(folder)
    assert db.fts and db.search("migration")[0] and not db.search(marker)[0]
    db.close()


def test_repairs_existing_partial_index_without_changing_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _needs_fts()
    folder = tmp_path / "profile" / "index"
    _seed(folder, monkeypatch)
    db = _connect(folder)
    with db.conn:
        db.conn.execute("PRAGMA user_version=0")
        db.conn.execute("DELETE FROM words WHERE rowid=(SELECT min(id) FROM parts)")
        db.conn.execute("INSERT INTO words(rowid,name,body) VALUES (9999,'orphan','missing')")
    before = [tuple(r) for r in db.conn.execute("SELECT * FROM parts ORDER BY id")]
    db.close()
    db = _connect(folder)
    assert before == [tuple(r) for r in db.conn.execute("SELECT * FROM parts ORDER BY id")]
    assert [r[0] for r in db.conn.execute("SELECT rowid FROM words ORDER BY rowid")] == [r[0] for r in before]
    assert db.search("migration")[0]
    db.close()
