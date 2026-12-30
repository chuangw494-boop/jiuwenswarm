# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Opt-in transcription of a single local recording. No microphone, gateway or command parser."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import time
import wave
from collections.abc import Callable
from pathlib import Path

_RATE = 16_000
_SECONDS = 1800
_LIMIT = _RATE * _SECONDS * 2
_WAVE = {".wav", ".wave"}
_DEMUXERS = {".mp3": "mp3", ".m4a": "mov", ".flac": "flac", ".aac": "aac", ".ogg": "ogg", ".opus": "ogg"}
_NO_SPEECH = "本机语音引擎未就绪。请检查语音 Python 环境和本地语音模型。"
_INVALID = "无法转写这份录音。请选择有效的音频文件，或先转换为单声道 PCM WAV。"
_TOO_LONG = "仅支持 30 分钟以内的录音，请先分段。"
_CONVERT = "本机未配置音频转换组件，请先另存为 16 位单声道或双声道 PCM WAV。"


def _local(path: Path) -> bool:
    return path.is_absolute() and ".." not in path.parts and not str(path).startswith(("//", "\\\\"))


def _run(command: list[str], raw: bytes, check: Callable[[], None], error: str, timeout: int) -> bytes:
    """No source path, transcript, service credentials or user commands in the child's arguments."""
    check()
    env = {
        k: v for k, v in os.environ.items()
        if k.upper() in {"SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "TEMP", "TMP", "TMPDIR", "LANG"}
    }
    try:
        with tempfile.TemporaryDirectory(prefix="jiuwendive-recording-") as work, subprocess.Popen(
            command, shell=False, cwd=work, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            env=env | {"TMPDIR": work, "TEMP": work, "TMP": work},
            stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ) as child:
            try:
                data: bytes | None = raw
                until = time.monotonic() + timeout
                while time.monotonic() < until:
                    check()
                    try:
                        result, _ = child.communicate(data, timeout=0.25)
                    except subprocess.TimeoutExpired:
                        data = None
                        continue
                    if child.returncode:
                        raise ValueError(error)
                    return result
                raise ValueError("录音处理超时，请缩短录音后重试。")
            finally:
                if child.poll() is None:
                    child.kill()
                    child.communicate()
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError(error) from exc


def _convert(raw: bytes, ext: str, check: Callable[[], None]) -> tuple[bytes, int, int]:
    if ext in _WAVE:
        try:
            with wave.open(io.BytesIO(raw)) as source:
                hz, channels = source.getframerate(), source.getnchannels()
                if not (8000 <= hz <= 96000 and channels in (1, 2) and source.getsampwidth() == 2):
                    raise ValueError(_CONVERT)
                count = source.getnframes()
                if count > hz * _SECONDS:
                    raise ValueError(_TOO_LONG)
                pcm = source.readframes(count)
                if not pcm or len(pcm) != count * channels * 2:
                    raise ValueError(_INVALID)
                return pcm, hz, channels
        except (wave.Error, EOFError, OSError) as exc:
            raise ValueError(_INVALID) from exc
    if ext not in _DEMUXERS:
        raise ValueError(_INVALID)
    decoder = Path(os.environ.get("JIUWENDIVE_AUDIO_FFMPEG", ""))
    if not _local(decoder) or decoder.name.lower() not in ("ffmpeg", "ffmpeg.exe") or not decoder.is_file():
        raise ValueError(_CONVERT)
    # An M4A's sample offsets may follow its media data. Permit backward seeks over the
    # already verified pipe, never a path, network protocol or user-supplied argument.
    seek = ext == ".m4a"
    source = ["-read_ahead_limit", "67108864", "-i", "cache:pipe:0"] if seek else ["-i", "pipe:0"]
    args = [
        str(decoder), "-nostdin", "-loglevel", "error", "-xerror", "-max_alloc", "67108864",
        "-protocol_whitelist", "cache,pipe" if seek else "pipe", "-threads", "1", "-f", _DEMUXERS[ext], *source,
        "-map", "0:a:0", "-vn", "-sn", "-dn", "-ar", str(_RATE), "-ac", "1", "-t", str(_SECONDS + 1),
        "-fs", str(_LIMIT + 2 * _RATE), "-f", "s16le", "pipe:1",
    ]
    data = _run(args, raw, check, _INVALID, 90)
    if len(data) > _LIMIT:
        raise ValueError(_TOO_LONG)
    if not data or len(data) % 2:
        raise ValueError(_INVALID)
    return data, _RATE, 1


def _clock(seconds: int) -> str:
    return f"{seconds // 60:02d}:{seconds % 60:02d}"


def transcribe(raw: bytes, ext: str, check: Callable[[], None]) -> list[tuple[str, str]]:
    """Transcribe a verified in-memory source and return timestamped data only."""
    if not raw or len(raw) > 64 * 1024 * 1024:
        raise ValueError(_INVALID)
    check()
    pcm, hz, channels = _convert(raw, ext, check)
    base = Path.home() / ".jiuwendive"
    high_accuracy = os.environ.get("JIUWENDIVE_RECORDING_MODEL")
    directory = Path(high_accuracy or os.environ.get("JIUWENDIVE_ASR_DIR") or base / "asr")
    files = ["encoder.int8.onnx", "decoder.int8.onnx"]
    if high_accuracy:
        files.extend(("conv_frontend.onnx", "tokenizer/merges.txt", "tokenizer/vocab.json", "tokenizer/tokenizer_config.json"))
    else:
        files.append("tokens.txt")
    binary = "Scripts/python.exe" if os.name == "nt" else "bin/python"
    python = Path(os.environ.get("JIUWENDIVE_PYTHON") or base / "venv" / binary)
    if (not _local(python) or not _local(directory) or not python.is_file()
            or not all((directory / model).is_file() for model in files)):
        raise ValueError(_NO_SPEECH)
    reply = _run(
        [str(python), "-I", "-B", str(Path(__file__).resolve()), str(directory), str(hz), str(channels),
         "qwen3" if high_accuracy else "paraformer"],
        pcm, check, _NO_SPEECH, 900,
    )
    check()
    if len(reply) > 1024 * 1024:
        raise ValueError(_INVALID)
    try:
        rows = json.loads(reply)
    except (ValueError, RecursionError) as exc:
        raise ValueError(_INVALID) from exc
    if not isinstance(rows, list) or len(rows) > 500:
        raise ValueError(_INVALID)
    end = 0
    parts = []
    for position, row in enumerate(rows):
        if (not isinstance(row, list) or len(row) != 3 or type(row[0]) is not int or type(row[1]) is not int
                or not end <= row[0] < row[1] <= _SECONDS * _RATE or not isinstance(row[2], str)
                or not row[2].strip() or len(row[2]) > 2000):
            raise ValueError(_INVALID)
        start, end, text = row
        last = position == len(rows) - 1
        until = max(start // _RATE + 1, (end + (_RATE - 1 if last else 0)) // _RATE)
        parts.append((f"录音 · {_clock(start // _RATE)}–{_clock(until)}", text))
    if not parts:
        raise ValueError("没有识别到清晰的人声，未加入转写内容。")
    return parts


def local_qwen(directory: Path, max_tokens: int):
    """Load only local acoustic model files, shared by two independent opt-ins."""
    import sherpa_onnx

    files = ("encoder.int8.onnx", "decoder.int8.onnx", "conv_frontend.onnx", "tokenizer/merges.txt",
             "tokenizer/vocab.json", "tokenizer/tokenizer_config.json")
    if not _local(directory) or not all((directory / name).is_file() for name in files):
        raise ValueError(_NO_SPEECH)
    return sherpa_onnx.OfflineRecognizer.from_qwen3_asr(
        conv_frontend=str(directory / "conv_frontend.onnx"), encoder=str(directory / "encoder.int8.onnx"),
        decoder=str(directory / "decoder.int8.onnx"), tokenizer=str(directory / "tokenizer"),
        num_threads=4, max_new_tokens=max_tokens,
    )


def _decode(directory: Path, hz: int, channels: int, engine: str) -> None:
    """Isolated speech interpreter. Pick low-energy boundaries rather than cutting every word at 15 s."""
    import numpy as np
    import sherpa_onnx

    if not (8000 <= hz <= 96000 and channels in (1, 2)):
        raise ValueError
    data = sys.stdin.buffer.read(64 * 1024 * 1024 + 1)
    if not data or len(data) > min(64 * 1024 * 1024, _SECONDS * hz * 2 * channels):
        raise ValueError
    audio = np.frombuffer(data, dtype="<i2").reshape((-1, channels))
    if engine == "qwen3":
        recognizer = local_qwen(directory, 192)
    else:
        recognizer = sherpa_onnx.OnlineRecognizer.from_paraformer(
            tokens=str(directory / "tokens.txt"), encoder=str(directory / "encoder.int8.onnx"),
            decoder=str(directory / "decoder.int8.onnx"), num_threads=2,
        )
    cursor = 0
    results = []
    while cursor < len(audio):
        end = min(cursor + 16 * hz, len(audio))
        if end != len(audio):
            frame = hz // 10
            search = audio[end - 60 * frame:end].astype("float32").reshape((60, -1))
            energy = np.mean(search ** 2, axis=1)
            # Midpoint of the quietest adjacent 200 ms in the last six seconds.
            end -= (59 - int(np.argmin(energy[:-1] + energy[1:]))) * frame
        part = audio[cursor:end].astype("float32").mean(axis=1) / 32768
        if np.any(np.abs(part) > 0.0005):
            stream = recognizer.create_stream()
            stream.accept_waveform(hz, part)
            if engine == "qwen3":
                recognizer.decode_stream(stream)
                value = stream.result.text.strip()
            else:
                stream.accept_waveform(hz, np.zeros(hz, dtype=np.float32))
                stream.input_finished()
                while recognizer.is_ready(stream):
                    recognizer.decode_stream(stream)
                value = recognizer.get_result(stream).strip()
            if value:
                results.append([cursor * _RATE // hz, end * _RATE // hz, value])
        cursor = end
    sys.stdout.buffer.write(json.dumps(results, ensure_ascii=False).encode("utf-8"))


if __name__ == "__main__":
    _decode(Path(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3]), sys.argv[4])
