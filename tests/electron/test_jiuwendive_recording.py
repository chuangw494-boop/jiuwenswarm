# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Recording ingestion never triggers commands or decodes without a per-file confirmation."""

from __future__ import annotations

import hashlib
import io
import json
import struct
import sys
import wave
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from jiuwenswarm.channels.desktop.electron import jiuwendive_documents as docs
from jiuwenswarm.channels.desktop.electron import jiuwendive_recording as recording
from jiuwenswarm.channels.desktop.electron.jiuwendive_file_voice import studio_wish
from jiuwenswarm.channels.desktop.electron.jiuwendive_library import Cancelled, Library, StudioError

pytestmark = pytest.mark.unit


@pytest.fixture
def db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Library]:
    home = tmp_path / "home"
    home.mkdir()
    for key in ("HOME", "USERPROFILE", "LOCALAPPDATA"):
        monkeypatch.setenv(key, str(home))
    folder = home / "file-tools" / ("b" * 32)
    folder.mkdir(parents=True)
    library = Library(folder, SimpleNamespace(enabled=False, reason="offline"), Mock(), Mock())
    try:
        yield library
    finally:
        library.close()


def _wav(channels: int = 1, bits: int = 16) -> bytes:
    audio = io.BytesIO()
    with wave.open(audio, "wb") as writer:
        writer.setparams((channels, bits // 8, 16000, 0, "NONE", ""))
        writer.writeframes(b"\0" * 32000 * channels)
    return audio.getvalue()


def _mock_asr(tmp_path, monkeypatch, response):
    for name in ("encoder.int8.onnx", "decoder.int8.onnx", "tokens.txt"):
        (tmp_path / name).touch()
    monkeypatch.delenv("JIUWENDIVE_RECORDING_MODEL", raising=False)
    monkeypatch.setenv("JIUWENDIVE_ASR_DIR", str(tmp_path))
    monkeypatch.setenv("JIUWENDIVE_PYTHON", sys.executable)
    runner = Mock(return_value=response)
    monkeypatch.setattr(recording, "_run", runner)
    return runner


def test_manual_per_file_permission_refresh_and_redaction(db, tmp_path, monkeypatch):
    directory = tmp_path / "selected"
    directory.mkdir()
    first, second = directory / "first.WAV", directory / "second.m4a"
    original = _wav()
    first.write_bytes(original)
    second.write_bytes(b"stub")
    spy = Mock(return_value=[("录音 · 00:00–00:01", "打开浏览器 火星代号 MIYAO616\npassword=NEVER_STORE_THIS")])
    monkeypatch.setattr(recording, "transcribe", spy)
    db.ingest([directory], ocr=True)
    a, b = [row[0] for row in db.conn.execute("SELECT id FROM files ORDER BY name")]
    preview = db.preview(a)
    assert preview["kind"] == "audio" and not preview["parts"]
    version = preview["recordingVersion"]
    assert version == hashlib.sha256(original).hexdigest()
    with pytest.raises(StudioError, match="重新预览"):
        db.index_recording(b, version)
    spy.assert_not_called()
    db.index_recording(a, version)
    db.index_recording(a, version)
    spy.assert_called_once_with(original, ".wav", db.check)
    part = db.preview(a)["parts"][0]
    assert "NEVER_STORE_THIS" not in part["text"] and "打开浏览器" in part["text"]
    assert db.search("MIYAO616")[0][0].location == "录音 · 00:00–00:01"
    assert not db.preview(b)["parts"]
    db.ingest([], ocr=False, refresh=True)
    assert db.preview(a)["parts"] == [part]
    first.write_bytes(_wav(2))
    with pytest.raises(StudioError):
        db.index_recording(a, version)
    db.ingest([], ocr=True, refresh=True)
    with pytest.raises(StudioError):
        db.index_recording(a, version)
    assert not db.preview(a)["parts"]
    assert not db.search("MIYAO616")[0]
    db.remove(a)
    assert first.read_bytes() == _wav(2)
    spy.assert_called_once()


@pytest.mark.parametrize("suffix", ["mp3", "ogg", "aac", "wav", "wave", "flac", "m4a", "opus"])
def test_metadata_only_until_verified(tmp_path, monkeypatch, suffix):
    source = tmp_path / ("call." + suffix)
    source.write_bytes(b"raw-private-data")
    spy = Mock()
    monkeypatch.setattr(recording, "transcribe", spy)
    doc = docs.read_document(source, ocr=True)
    assert doc.kind == "audio" and not doc.parts
    with pytest.raises(ValueError, match="改变"):
        docs.recording_text(source, "0" * 64, Mock())
    spy.assert_not_called()


def test_replaced_during_transcription_never_commits(db, tmp_path, monkeypatch):
    source = tmp_path / "录音.wav"
    source.write_bytes(_wav())
    db.ingest([source], ocr=False)
    file = db.conn.execute("SELECT id FROM files").fetchone()[0]

    def changed(*_):
        source.write_bytes(b"changed")
        return [("录音 · 00:00–00:01", "不再有效")]

    monkeypatch.setattr(recording, "transcribe", changed)
    with pytest.raises(StudioError):
        db.index_recording(file, db.preview(file)["recordingVersion"])
    assert db.conn.execute("SELECT COUNT(*) FROM parts").fetchone()[0] == 0


def test_clip_bounds_and_pcm_decoder(monkeypatch, tmp_path):
    assert recording._convert(_wav(2), ".wave", Mock()) == (b"\0" * 64000, 16000, 2)
    raw = bytearray(_wav())
    struct.pack_into("<I", raw, 40, 2 * 16000 * 1801)
    with pytest.raises(ValueError, match="30 分钟"):
        recording._convert(bytes(raw), ".wav", Mock())
    for sample in (b"invalid", _wav()[:-2], _wav(bits=8), _wav(3)):
        with pytest.raises(ValueError):
            recording._convert(sample, ".wav", Mock())
    monkeypatch.setenv("JIUWENDIVE_AUDIO_FFMPEG", "ffmpeg")
    with pytest.raises(ValueError, match="音频转换"):
        recording._convert(b"x", ".mp3", Mock())
    binary = tmp_path / "ffmpeg"
    binary.touch()
    monkeypatch.setenv("JIUWENDIVE_AUDIO_FFMPEG", str(binary))
    run = Mock(return_value=b"\0\0")
    monkeypatch.setattr(recording, "_run", run)
    assert recording._convert(b"http://invalid", ".m4a", Mock()) == (b"\0\0", 16000, 1)
    args = run.call_args[0][0]
    assert args[args.index("-protocol_whitelist") + 1] == "cache,pipe"
    assert args[args.index("-i") + 1] == "cache:pipe:0"
    assert "http://invalid" not in args
    with pytest.raises(ValueError):
        recording._convert(b"x", ".m3u8", Mock())


@pytest.mark.parametrize("bad", [b"[]", b"secret", b"{}", b'[[0,1,""]]', b'[[0,1,"a"],[0,2,"b"]]',
                                 b'[[0,28800001,"x"]]', b'[[true,46,"b"]]', b"[0]"])
def test_invalid_transcript_never_returns_text(tmp_path, monkeypatch, bad):
    _mock_asr(tmp_path, monkeypatch, bad)
    with pytest.raises(ValueError) as error:
        recording.transcribe(_wav(), ".wav", Mock())
    assert "secret" not in str(error.value)


def test_non_overlapping_timestamps_and_no_credential_inheritance(tmp_path, monkeypatch):
    data = [[0, 244000, "第一段"], [244000, 415000, "第二段"]]
    monkeypatch.setenv("OPENAI_COMPATIBLE_API_KEY", "never-pass-to-speech")
    reply = recording._run([
        sys.executable, "-I", "-B", "-c",
        "import os,sys;assert 'OPENAI_COMPATIBLE_API_KEY' not in os.environ;sys.stdout.buffer.write(sys.stdin.buffer.read())",
    ], b"input", Mock(), "failed", 5)
    assert reply == b"input"
    _mock_asr(tmp_path, monkeypatch, json.dumps(data).encode())
    assert recording.transcribe(_wav(), ".wav", Mock()) == [
        ("录音 · 00:00–00:15", "第一段"), ("录音 · 00:15–00:26", "第二段"),
    ]


def test_cancel_while_child_decodes():
    check = Mock(side_effect=[None, None, Cancelled("取消")])
    with pytest.raises(Cancelled):
        recording._run([sys.executable, "-I", "-B", "-c", "import time;time.sleep(30)"], b"pcm", check, "bad", 5)
    assert check.call_count == 3


def test_voice_only_creates_empty_recipes():
    assert studio_wish("帮我创建一个会议录音转写助手")
    assert not studio_wish("转写这个录音")
    assert not studio_wish("现在别创建录音转写工具")
