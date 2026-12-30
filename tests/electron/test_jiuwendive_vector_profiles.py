# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Check isolated file-workspace startup with unavailable, read-only and managed model profiles."""

from __future__ import annotations

import hashlib
import io
import json
import os
import queue
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from jiuwenswarm.channels.desktop.electron import jiuwendive_studio as studio
from jiuwenswarm.channels.desktop.electron import jiuwendive_vectors as vectors

pytestmark = pytest.mark.unit
_VARIABLE = "JIUWENDIVE_EMBEDDING_DIR"
_DATA = {"tokenizer.json": b"synthetic tokenizer", "onnx/model.onnx": b"synthetic model"}


@pytest.fixture
def offline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    home = tmp_path / "isolated-user"
    home.mkdir()
    for key in ("HOME", "USERPROFILE", "LOCALAPPDATA"):
        monkeypatch.setenv(key, str(home))
    for key in (_VARIABLE, "JIUWENDIVE_STUDIO_START", "OPENSKYDIVE_OPENAI_COMPATIBLE_BASE_URL"):
        monkeypatch.delenv(key, raising=False)
    files = tuple((name, len(data), hashlib.sha256(data).hexdigest()) for name, data in _DATA.items())
    monkeypatch.setattr(vectors, "_FILES", files)
    runtime = Mock(return_value=True)
    monkeypatch.setattr(vectors, "importlib", SimpleNamespace(util=SimpleNamespace(find_spec=runtime)))
    opener = Mock(side_effect=AssertionError("unrequested connection"))
    monkeypatch.setattr(vectors.urllib.request, "build_opener", opener)
    return SimpleNamespace(home=home, runtime=runtime, opener=opener)


def _model(root: Path) -> None:
    root.mkdir(parents=True)
    for name, data in _DATA.items():
        (root / Path(name).name).write_bytes(data)


def _assert_blocked(engine: vectors.LocalVectors, offline: SimpleNamespace) -> None:
    assert not engine.can_download
    with pytest.raises(ValueError):
        engine.download(Mock(), Mock())
    offline.opener.assert_not_called()


@pytest.mark.parametrize("value", [
    "relative-model-test", "", "~/weights", "//invalid.example/models", r"\\invalid.example\models", "/models/../other",
])
def test_bad_model_location_never_reaches_a_filesystem_probe_or_a_default_download(
    offline: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, value: str,
) -> None:
    monkeypatch.setenv(_VARIABLE, value)
    monkeypatch.setattr(vectors, "_directory", Mock(side_effect=AssertionError("invalid path lookup")))
    engine = vectors.LocalVectors()
    assert not engine.enabled and not engine.installed
    assert _VARIABLE in engine.reason and "绝对目录" in engine.reason and "关键词检索" in engine.reason
    assert "invalid.example" not in engine.reason and "relative-model-test" not in engine.reason
    _assert_blocked(engine, offline)
    assert not vectors._default_dir().exists()


@pytest.mark.parametrize("problem", ["missing", "file", "corrupt", "inaccessible", "default", "injected"])
def test_custom_model_roots_are_read_only_even_when_the_path_names_the_default(
    offline: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, problem: str,
) -> None:
    target = offline.home / "weights"
    if problem in {"default", "injected"}:
        target = vectors._default_dir()
    if problem == "file":
        target.write_bytes(b"preserve")
    elif problem == "corrupt":
        _model(target)
        (target / "model.onnx").write_bytes(b"X" * len(_DATA["onnx/model.onnx"]))
    elif problem == "inaccessible":
        monkeypatch.setattr(vectors, "_directory", Mock(side_effect=PermissionError("private error")))
    before = {file: file.read_bytes() for file in offline.home.rglob("*") if file.is_file()}
    if problem == "injected":
        engine = vectors.LocalVectors(target)
    else:
        monkeypatch.setenv(_VARIABLE, str(target))
        engine = vectors.LocalVectors()
    assert not engine.enabled and not engine.installed and "关键词检索" in engine.reason
    assert _VARIABLE in engine.reason and "private error" not in engine.reason
    _assert_blocked(engine, offline)
    assert before == {file: file.read_bytes() for file in offline.home.rglob("*") if file.is_file()}
    if problem in {"missing", "default", "injected", "inaccessible"}:
        assert not target.exists()


def test_verified_custom_model_can_be_used_but_never_downloaded_over(
    offline: SimpleNamespace, monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = offline.home / "weights"
    _model(root)
    monkeypatch.setenv(_VARIABLE, str(root))
    engine = vectors.LocalVectors()
    assert engine.enabled and engine.installed and not engine.reason
    _assert_blocked(engine, offline)
    for name, data in _DATA.items():
        assert (root / Path(name).name).read_bytes() == data
    assert not vectors._default_dir().exists()


@pytest.mark.parametrize("dep", ["onnxruntime", "numpy", "tokenizers", "broken"])
@pytest.mark.parametrize("installed", [False, True])
def test_keyword_only_mode_has_no_download_option_even_with_existing_model_files(
    offline: SimpleNamespace, dep: str, installed: bool,
) -> None:
    if installed:
        _model(vectors._default_dir())
    if dep == "broken":
        offline.runtime.side_effect = ImportError("private dependency error")
    else:
        offline.runtime.side_effect = lambda name: name != dep
    engine = vectors.LocalVectors()
    assert engine.installed is installed and not engine.enabled
    assert "关键词检索" in engine.reason and "向量运行库" in engine.reason
    assert "下载" not in engine.reason and "private" not in engine.reason
    _assert_blocked(engine, offline)
    assert vectors._default_dir().exists() is installed


@pytest.mark.skipif(os.name == "nt", reason="Creating symlinks on Windows requires host privileges.")
@pytest.mark.parametrize("location", ["root", "ancestor", "file"])
def test_unsafe_links_cannot_redirect_managed_downloads_or_custom_reads(
    offline: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, location: str,
) -> None:
    outside = offline.home / "other"
    _model(outside)
    target = vectors._default_dir()
    if location == "file":
        target.mkdir(parents=True)
        (target / "model.onnx").symlink_to(outside / "model.onnx")
        (target / "tokenizer.json").write_bytes(_DATA["tokenizer.json"])
    else:
        link = target if location == "root" else target.parent
        link.parent.mkdir(parents=True)
        link.symlink_to(outside, target_is_directory=True)
    for configured in (False, True):
        if configured:
            monkeypatch.setenv(_VARIABLE, str(target))
        engine = vectors.LocalVectors()
        assert not engine.enabled and not engine.installed
        _assert_blocked(engine, offline)
    assert sorted(file.name for file in outside.iterdir()) == ["model.onnx", "tokenizer.json"]


@pytest.mark.parametrize("change", ["path", "runtime", "conflict"])
def test_download_rechecks_a_previously_valid_profile(
    offline: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, change: str,
) -> None:
    engine = vectors.LocalVectors()
    assert engine.can_download
    root = vectors._default_dir()
    if change == "path":
        monkeypatch.setenv(_VARIABLE, str(offline.home / "elsewhere"))
    elif change == "runtime":
        offline.runtime.return_value = None
    else:
        root.mkdir(parents=True)
        (root / "model.onnx").write_bytes(b"preserve")
    with pytest.raises(ValueError):
        engine.download(Mock(), Mock())
    assert not engine.can_download
    assert not (root / "tokenizer.json").exists()
    assert not (offline.home / "elsewhere").exists()
    offline.opener.assert_not_called()
    if change == "conflict":
        assert (root / "model.onnx").read_bytes() == b"preserve"


def test_fresh_default_can_download_once_only_after_an_explicit_request(offline: SimpleNamespace) -> None:
    service = studio.Studio(offline.home / "tools", Mock())
    try:
        model = service.dispatch("state", {})["model"]
        assert model["canDownload"] and not model["available"] and not model["vector"]
        offline.opener.assert_not_called()
        assert not vectors._default_dir().exists()
        offline.opener.side_effect = None
        offline.opener.return_value.open.side_effect = [io.BytesIO(content) for content in _DATA.values()]
        model = service.dispatch("downloadModel", {})["model"]
        assert model["available"] and model["vector"] and not model["canDownload"]
        assert offline.opener.return_value.open.call_count == 2
        assert all(url.args[0].startswith(vectors.MODEL_PAGE + "/resolve/" + vectors.REVISION + "/")
                   for url in offline.opener.return_value.open.call_args_list)
    finally:
        service.close()



@pytest.mark.parametrize("mode", ["relative", "missing", "keyword-only"])
def test_stdio_keeps_keyword_search_available_after_a_rejected_model_request(
    offline: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, mode: str,
) -> None:
    if mode == "keyword-only":
        offline.runtime.return_value = None
    else:
        target = "relative-model-test" if mode == "relative" else str(offline.home / "missing")
        monkeypatch.setenv(_VARIABLE, target)
    source = offline.home / "isolated.md"
    source.write_text("差旅项目的付款期限为十五天。", encoding="utf-8")
    requests = iter((
        ("state", {}), ("downloadModel", {}), ("import", {"paths": [str(source)]}),
        ("ask", {"query": "付款期限"}), ("state", {}),
    ))
    frames: queue.Queue[bytes] = queue.Queue()
    replies = []

    def advance() -> None:
        item = next(requests, None)
        if item is None:
            frames.put(b"")
            return
        method, args = item
        frames.put(json.dumps({"id": len(replies) + 1, "method": method, "args": args}).encode() + b"\n")

    def read(limit: int) -> bytes:
        try:
            return frames.get(timeout=3)[:limit]
        except queue.Empty:
            return b""

    def emit(payload: dict) -> None:
        if "progress" not in payload:
            replies.append(payload)
            advance()

    advance()
    studio._serve(SimpleNamespace(readline=read), emit, offline.home / "tools")
    assert len(replies) == 5
    model = replies[0]["result"]["model"]
    assert not model["canDownload"] and not model["vector"] and "关键词检索" in model["description"]
    assert ("向量运行库" if mode == "keyword-only" else _VARIABLE) in model["description"]
    assert "error" in replies[1]
    assert replies[2]["result"]["stats"] == {"files": 1, "segments": 1, "vectors": 0}
    assert "十五天" in replies[3]["result"]["text"]
    assert replies[4]["result"]["model"] == model
    assert not vectors._default_dir().exists() and not (offline.home / "missing").exists()
    offline.opener.assert_not_called()
