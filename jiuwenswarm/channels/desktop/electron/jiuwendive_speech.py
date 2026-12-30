# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Local streaming recognition with bounded acoustic checks for disputed words."""

from __future__ import annotations

import base64
import os
import re
import time
from collections.abc import Callable
from difflib import SequenceMatcher
from pathlib import Path

if __package__:
    from .jiuwendive_apps import discover_apps, spoken_catalog
    from .jiuwendive_browser import plan_browser, spoken_browser_names, spoken_launch
    from .jiuwendive_file_voice import studio_wish
    from .jiuwendive_recording import local_qwen
else:
    from jiuwendive_apps import discover_apps, spoken_catalog
    from jiuwendive_browser import plan_browser, spoken_browser_names, spoken_launch
    from jiuwendive_file_voice import studio_wish
    from jiuwendive_recording import local_qwen

# Keep the action verb, the rest of the utterance and all literals from the first reading.
# A second reading must never create an install ID, a filename, or an execution request.
_TECH = {
    item.casefold(): item for item in (
        "Python", "JavaScript", "TypeScript", "Markdown", "HTML", "Java", "Swift", "Rust", "JSON",
        "CSS", "Go", "Kotlin", "Ruby", "Scala", "Lua", "Dart", "Shell", "PowerShell", "SQL", "XML",
        "YAML", "TOML", "Golang", "PHP", "Bash", "Vue",
    )
}
_SUBJECT = r"(?P<term>[a-zA-Z](?: *[a-zA-Z]){1,18})"
_LEAD = r"^(?P<lead>(?:请|帮我|给我|麻烦你?)*)"
_SLOTS = (
    re.compile(_LEAD + r"(?P<verb>新建|创建)(?:一个|一份|个|1个)? *" + _SUBJECT + r" *(?P<tail>文(?:文|件)?|件)$"),
    re.compile(_LEAD + r"(?P<verb>搜索|查找|安装) *" + _SUBJECT + r" *(?P<tail>插(?:插|件)?|扩展?|件)$"),
    re.compile(_LEAD + r"(?P<verb>使用|用) *" + _SUBJECT + r" *(?P<tail>(?:写|开发|做|实现)[^，。,\n]{1,65})$"),
)
_PY_SOUND = re.compile(r"[pk][ieay]+s*(?:th|s+)[aoe]?n")
_NAMED_CREATE = re.compile(
    _LEAD + r"(?P<prefix>(?:新建|创建)(?:一个|个)?(?:名为|名叫|叫做?)) *"
    r"(?P<name>[\u3400-\u9fffa-zA-Z]{1,40}) *的 *(?P<term>[a-zA-Z]{2,18}) *(?P<noun>项目?|文件?)"
)
_AGAIN = re.compile(r"在打开(?:日历|计算器|文本编辑器?|记事本|预览|备忘录)")
_FILE_TOOLS = ("工具", "智能体", "助手", "工作台", "知识库")
_WIDGET_TAIL = re.compile(
    _LEAD + r"(?:做|制作|开发|写|创建|新建|生成|实现)(?:一?[个款])?"
    r"[\u3400-\u9fff]{0,22}?(?P<noun>[待代]办(?:清单|列表)工|倒计时工|秒表工|抽签工|"
    r"计算|换算|转换|计数|记账|[导倒]计|[计记]分)$"
)
_BUTTON_TAIL = re.compile(
    _LEAD + r"(?:选中|移到|移动到|悬停到|鼠标移到|把鼠标移到)[\u3400-\u9fff]{2,24}按$"
)
_PROTECTED = re.compile(
    r"[^\u3400-\u9fffa-zA-Z ]|不|别|禁止|取消|停止|勿|无需|没有|没让|然后|再|运行|执行|构建|调试|编译|"
    r"启动|打开|删除|安装到|并|覆盖|保存|替换|点|命名|叫|名为|名字|文件名|路径|目录|输入|粘贴|终端|权限|"
    r"\b(?:no|not|never|then|run|execute|debug|build|install|named|called|delete|overwrite)\b",
    re.ASCII | re.IGNORECASE,
)
# Casing and word spacing only. In particular, do not complete a truncated product
# name or infer that another editor is Visual Studio Code.
_PRODUCTS = {
    name.replace(" ", "").casefold(): name for name in (
        "Visual Studio Code", "Visual Studio", "VSCodium", "Android Studio", "DevEco Studio",
        "Sublime Text", "IntelliJ IDEA", "PyCharm", "WebStorm", "Xcode", "GoLand",
    )
}
_OPEN_PRODUCT = re.compile(_LEAD + r"(?:打开|启动) *" + _SUBJECT)


def _letters(term: str) -> str:
    """Collapse a repeated subword at a streaming boundary, but preserve spelled acronyms."""
    words = term.lower().split()
    compact = "".join(words)
    if compact not in _TECH and len(words) > 1 and len(words[-1]) <= 2 and words[-2].endswith(words[-1]):
        return "".join(words[:-1])
    return compact


def _plausible(first: str, name: str) -> bool:
    """Exclude names that share little more than their initial with a developer term."""
    if name == "python" and _PY_SOUND.fullmatch(first):
        return True
    if min(len(first), len(name)) < 3 or first[0] != name[0] or abs(len(first) - len(name)) > 2:
        return False
    if len(name) == 3:
        return len(first) == 3 and first[-1] == name[-1]
    if len(first) == len(name) >= 5 and first[:3] == name[:3]:
        return True
    return SequenceMatcher(None, first, name).ratio() >= 0.70


def _reread_timing(text: str) -> tuple[float, int]:
    """Pick one alternate tempo and leading silence in milliseconds. Never retry in a loop."""
    if text.endswith("项") and _NAMED_CREATE.fullmatch(text):
        return 0.95, 40
    if _WIDGET_TAIL.fullmatch(text) or _BUTTON_TAIL.fullmatch(text):
        return 0.86, 160
    if text.endswith("浏览记") or _AGAIN.fullmatch(text):
        return 0.90, 160
    token = re.search(r"[a-zA-Z]+(?: +[a-zA-Z]+)*", text)
    if not token:
        return 0.94, 160
    raw = token[0].replace(" ", "").lower()
    term = _letters(token[0])
    if term in _TECH:
        return 0.94, 160
    # A doubled subword or a lost initial consonant suggests a boundary problem.
    # Shift the acoustic frames instead of inserting or deleting letters.
    if raw != term or any(term[1:] == word[1:] for word in _TECH if len(word) >= 5):
        return 0.94, 440
    if len(term) <= 5 and not any(
        len(word) >= 6 and word[0] == term[0] and _plausible(term, word) for word in _TECH
    ):
        return 0.86, 160
    return 0.94, 160


def _candidate(first: str, second: str) -> str:
    if not first or not second:
        return ""
    # Chinese/English switching can split the initial diphthong and render /θ/ as /s/.
    # Require the second read to recover the stronger spelling. This slot cannot include
    # a publisher, so an extension request here is confined to a marketplace search.
    if _PY_SOUND.fullmatch(first) and re.fullmatch(r"pi?y?thon", second):
        return "Python"
    if second in _TECH:
        return _TECH[second] if _plausible(first, second) else ""
    # Only repair a longer word when both readings independently support the same near match.
    found = [
        value for name, value in _TECH.items() if len(name) >= 6 and name[0] == first[0] == second[0]
        and min(SequenceMatcher(None, first, name).ratio(), SequenceMatcher(None, second, name).ratio())
        >= (0.90 if first == second else 0.78)
    ]
    return found[0] if len(found) == 1 else ""


def _named_creation(text: str, match: re.Match[str], reread: Callable[[], str]) -> str:
    """Keep the literal and verb. Only complete a corroborated noun and its language."""
    first = match["term"].lower()
    if _PROTECTED.search(match["name"]) or re.search(r"发送|提交|安装|清空|关机|重启|修改", match["name"]):
        return text
    if first in _TECH and len(match["noun"]) == 2:
        return text
    if first not in _TECH and (not match["term"].islower() or not any(
        _plausible(first, key) for key in _TECH
    )):
        return text
    second = _NAMED_CREATE.fullmatch(reread())
    if not second or any(match[key] != second[key] for key in ("lead", "prefix", "name")):
        return text
    noun = second["noun"]
    if len(noun) != 2 or not noun.startswith(match["noun"]):
        return text
    language = second["term"].lower()
    if language not in _TECH or (first != language and (first in _TECH or not _plausible(first, language))):
        return text
    return text[:match.start("term")] + _TECH[language] + text[match.end("term"):match.start("noun")] + noun


def _widget_name(text: str) -> str:
    """Normalize only homophones at the end of an explicit offline widget request."""
    text = re.sub(r"导计(?=时?$)", "倒计", text)
    text = re.sub(r"(?<=[双两])对(?=[计记]分[板牌]?$)", "队", text)
    return re.sub(r"记分(?=[板牌]?$)", "计分", text)


def repair_technical_speech(text: str, reread: Callable[[], str]) -> str:
    """Only repair a complete, narrowly identified request. Never combine two commands."""
    if len(text) > 100:
        return text
    if text.endswith("浏览记") and spoken_launch(text[:-1]):
        complete = text[:-1] + "器"
        return complete if reread() == complete else text
    if text.endswith(("浏览", "浏览器")) and spoken_launch(text):
        # Paraformer can miss either 器 or a final question particle. One
        # shifted decoding may confirm the noun or veto, never add an action.
        heard = reread()
        prefix = text.removesuffix("器")
        if heard == prefix + "器":
            return heard
        if heard != prefix and (spoken_launch(heard) or re.search(
            r"[吗嘛么呢?？]|不|别|勿|禁止|取消|停止|关闭|关掉|输入|搜索|历史|记录|设置|下载|然后|点击", heard,
        )):
            return ""
        return text
    if _AGAIN.fullmatch(text):
        # 在/再 are homophones. Require the full second reading to agree on the
        # unchanged verb and exact built-in application, with no arguments.
        repeat = "再" + text[1:]
        return repeat if reread() == repeat else text
    product = _OPEN_PRODUCT.fullmatch(text)
    if product:
        key = product["term"].replace(" ", "").lower()
        return text[:product.start("term")] + _PRODUCTS[key] if key in _PRODUCTS else text
    named = _NAMED_CREATE.fullmatch(text)
    if named:
        return _named_creation(text, named, reread)
    if _PROTECTED.search(text):
        return text
    # For a clipped label or an offline widget, only accept a single missing
    # syllable confirmed in the original audio. No new verb, name or argument.
    widget = _WIDGET_TAIL.fullmatch(text)
    if _BUTTON_TAIL.fullmatch(text):
        return text + "钮" if reread() == text + "钮" else text
    if widget and not re.search(r"文件|安装|账号|支付|转账|权限|提交|发送|撤销|关机|重启|清空|退出", text):
        noun = _widget_name(widget["noun"])
        endings = {"记账": "本", "倒计": "时", "计分": "牌板"}
        suffix = endings.get(noun, "具" if noun.endswith("工") else "器")
        second = reread()
        if len(second) == len(text) + 1 and second[-1] in suffix and _widget_name(second[:-1]) == _widget_name(text):
            return text.removesuffix("导计") + "倒计时" if text.endswith("导计") else text + second[-1]
        return text
    # Keep clipped tool nouns out of desktop planning. Only a complete
    # non-executable file recipe may recover the last syllable, never a verb.
    for noun in _FILE_TOOLS:
        if text.endswith(noun[:-1]):
            complete = text + noun[-1]
            if studio_wish(complete) and studio_wish(text) is None:
                return complete if reread() == complete else text
    for pattern in _SLOTS:
        match = pattern.fullmatch(text)
        if not match or match["tail"] in ("件", "扩") or "安装" in match["tail"]:
            continue
        first = match["term"].replace(" ", "").lower()
        language = _TECH.get(first)
        if not language:
            if not match["term"].islower():
                return text
            first = _letters(match["term"])
            if not any(_plausible(first, word) for word in _TECH):
                return text
            second = reread()
            if len(second) > 100 or _PROTECTED.search(second):
                return text
            other = pattern.fullmatch(second)
            if not other or other["verb"] != match["verb"] or "安装" in other["tail"]:
                return text
            if match["verb"] in ("使用", "用") and other["tail"][0] != match["tail"][0]:
                return text
            language = _candidate(first, _letters(other["term"]))
        if not language:
            return text
        tail = {"文": "文件", "文文": "文件", "插": "插件", "插插": "插件"}.get(match["tail"], match["tail"])
        return text[:match.start("term")] + language + text[match.end("term"):match.start("tail")] + tail
    return text


_OPEN_NAME = re.compile(
    r"(?P<verb>(?:请|帮我|请帮我|麻烦你)?(?:打开|启动)) *(?P<name>[a-zA-Z ]{5,36}|[\u3400-\u9fff]{2,8})"
    r" *(?P<browser>浏览器?)?"
)
_RESTRICTED_NAME = re.compile(
    r"不|未|无|取消|退出|先|按|点|再|关|开|删|运行|执行|安装|构建|保存|输入|文件|支付|授权|设置|权限|终端|"
    r"\b(?:or|and|not|cancel|no|yes|to|open|never|install|run|execute|type|then|delete|build|debug)\b",
    re.I | re.ASCII,
)


def _phonetic(name: str) -> str:
    """A tone-preserving Mandarin key. On systems without it skip this lookup."""
    if not re.fullmatch(r"[\u3400-\u9fff]{2,8}", name):
        return ""
    try:
        from Foundation import NSString, NSStringTransformMandarinToLatin

        value = NSString.stringWithString_(name).stringByApplyingTransform_reverse_(NSStringTransformMandarinToLatin, False)
        return str(value) if value else ""
    except (ImportError, AttributeError, TypeError, ValueError, RuntimeError):
        return ""


def _similar_name(first: str, other: str) -> bool:
    if not first.isascii():
        sound = _phonetic(first)
        return bool(sound and sound == _phonetic(other))
    if first[:2] != other[:2] or not 5 <= len(first) <= 32 or abs(len(first) - len(other)) > 4:
        return False
    threshold = 0.66 if min(len(first), len(other)) >= 6 and first[:3] == other[:3] else 0.73
    return SequenceMatcher(None, first, other).ratio() >= threshold


def uncertain_browser_onset(text: str) -> bool:
    """Unresolved acoustic confusions, never aliases or instructions by themselves."""
    return re.fullmatch(r"(?:[找早召要小让网]开|打看)浏览器?", text) is not None


class AppNameReviewer:
    """A second local acoustic reading can only supply an isolated, unambiguous app label."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.recognizer = None
        self.occupied: set[str] = set()
        self.aliases: dict[str, str] = {}
        self.refresh_at = 0.0
        self.disabled = False

    def _read(self, samples: bytearray) -> str:
        import numpy as np

        if self.recognizer is None:
            self.recognizer = local_qwen(self.directory, 36)
        stream = self.recognizer.create_stream()
        stream.accept_waveform(16000, np.frombuffer(samples, dtype="<i2").astype("float32") / 32768)
        self.recognizer.decode_stream(stream)
        return stream.result.text.strip().rstrip("。.")

    def confirm_browser(self, samples: bytearray, reread: Callable[[], str]) -> bool:
        # No word substitution. Require both engines to independently hear
        # the exact verb and the independent recognizer to hear the full noun.
        if self.disabled or reread() not in ("打开浏览", "打开浏览器"):
            return False
        try:
            import numpy as np

            # The endpoint can vary by several streaming frames. Keep 20 ms
            # on either side and give the independent model symmetric context.
            pcm = np.frombuffer(samples, dtype="<i2")
            voice = np.flatnonzero((pcm < -16) | (pcm > 16))
            if not voice.size:
                return False
            audible = pcm[max(0, int(voice[0]) - 320):int(voice[-1]) + 321]
            padded = np.pad(audible, 320 * 16)
            return self._read(bytearray(padded.tobytes())) == "打开浏览器"
        except Exception:
            self.disabled = True
            return False

    def review(self, first: str, samples: bytearray) -> str:
        request = _OPEN_NAME.fullmatch(first)
        if not request or self.disabled or _RESTRICTED_NAME.search(request["name"]):
            return first
        key = request["name"].casefold().replace(" ", "")
        if not key or key in _PRODUCTS or key.startswith(("vs", "visualstudio", "code")):
            return first
        # A known browser has a native route. No synchronous application
        # inventory scan or second model load should delay the final packet.
        operation = plan_browser(first)
        if (operation and operation.op in ("open", "blocked")) or (
            first.endswith("浏览记") and spoken_launch(first[:-1])
        ):
            return first
        try:
            if time.monotonic() >= self.refresh_at:
                self.occupied, self.aliases = spoken_catalog(discover_apps())
                self.refresh_at = time.monotonic() + 90
            browsers = spoken_browser_names()
            if key in self.occupied or key in browsers:
                return first
            if request["browser"]:
                candidates = {name: label for name, label in browsers.items() if _similar_name(key, name)}
            else:
                candidates = {name: label for name, label in self.aliases.items()
                              if not _RESTRICTED_NAME.search(name) and _similar_name(key, name)}
            if len(candidates) != 1:
                return first
            # The second reading must have the same full verb and the exact registered name.
            # No prefix completion, arbitrary dictation, arguments, paths or compound commands.
            other = self._read(samples)
            if not other.startswith(request["verb"]):
                return first
            body = other[len(request["verb"]):].strip()
            if body.startswith("《") and body.endswith("》"):
                body = body[1:-1]
            title = body.casefold().replace(" ", "")
            browser = "浏览器" if request["browser"] else ""
            name, label = next(iter(candidates.items()))
            if title == name + browser:
                return request["verb"] + label + browser
        except Exception:
            # Optional model unavailable. Preserve the primary text and never retry it in this session.
            self.disabled = True
        return first


class LocalTranscriber:
    """Optional streaming Chinese/English recognizer. Audio never leaves the worker."""

    # Signed 16-bit mono PCM at 16 kHz. Retain the last 20 ms of soft onset
    # inside a fixed 160 ms lead-in, even across a packet boundary.
    _ONSET_BYTES = 320 * 2
    _LEAD_BYTES = 2560 * 2

    _MAX_AUDIO_BYTES = 6 * 16000 * 2

    def __init__(self, directory: Path) -> None:
        import sherpa_onnx

        self.recognizer = sherpa_onnx.OnlineRecognizer.from_paraformer(
            tokens=str(directory / "tokens.txt"),
            encoder=str(directory / "encoder.int8.onnx"),
            decoder=str(directory / "decoder.int8.onnx"),
        )
        self.reset()
        review_dir = os.environ.get("JIUWENDIVE_APP_ASR_DIR")
        self.reviewer = AppNameReviewer(Path(review_dir)) if review_dir else None

    def reset(self) -> None:
        """Discard only the current utterance, retaining the two loaded models."""
        self.stream = self.recognizer.create_stream()
        self.leading_pcm: bytes | None = b""
        self.trailing_quiet = 0
        self.samples: bytearray | None = bytearray()

    def decode(self, data: str, final: bool) -> str:
        import numpy as np

        raw = base64.b64decode(data, validate=True)
        pcm = np.frombuffer(raw, dtype="<i2")
        # Count silence already delivered by the voice detector in the decoder's flush budget.
        audible = np.flatnonzero((pcm < -16) | (pcm > 16))
        if self.leading_pcm is not None:
            # Noise below -66 dBFS should not move Paraformer's chunk boundary.
            # Compare both signs directly: abs(-32768) overflows signed int16.
            if not audible.size:
                self.leading_pcm = b"" if final else (self.leading_pcm + raw)[-self._ONSET_BYTES:]
                return ""
            start = int(audible[0]) * 2
            onset = (self.leading_pcm + raw[:start])[-self._ONSET_BYTES:]
            pcm = np.frombuffer(onset.rjust(self._LEAD_BYTES, b"\0") + raw[start:], dtype="<i2")
            self.leading_pcm = None
        self.trailing_quiet = len(raw) // 2 - int(audible[-1]) - 1 if audible.size else (
            self.trailing_quiet + len(pcm)
        )
        if self.samples is not None:
            if len(self.samples) + len(raw) > self._MAX_AUDIO_BYTES:
                self.samples = None
            else:
                self.samples.extend(raw)
        self.stream.accept_waveform(16000, pcm.astype(np.float32) / 32768)
        if final:
            self.stream.accept_waveform(16000, np.zeros(max(6400, 16000 - self.trailing_quiet), dtype=np.float32))
            self.stream.input_finished()
        while self.recognizer.is_ready(self.stream):
            self.recognizer.decode_stream(self.stream)
        result = self.recognizer.get_result(self.stream).strip()
        if final:
            samples = self.samples
            self.reset()
            if samples:
                if uncertain_browser_onset(result):
                    if self.reviewer and self.reviewer.confirm_browser(samples, lambda: self._reread(samples, result)):
                        return "打开浏览器"
                    return result
                result = repair_technical_speech(result, lambda: self._reread(samples, result))
                if self.reviewer:
                    result = self.reviewer.review(result, samples)
        return result

    def _reread(self, samples: bytearray, text: str = "") -> str:
        """Reuse the loaded model at a shifted tempo and streaming boundary."""
        import numpy as np

        pcm = np.frombuffer(samples, dtype="<i2")
        voice = np.flatnonzero((pcm < -16) | (pcm > 16))
        if not voice.size:
            return ""
        first = int(voice[0])
        start = max(first - self._ONSET_BYTES // 2, 0)
        # Keep the soft edge, but do not resample the entire VAD silence and
        # then add another second of silence on top of it.
        end = min(len(pcm), int(voice[-1]) + 1 + self._ONSET_BYTES // 2)
        rate, lead_ms = _reread_timing(text)
        if uncertain_browser_onset(text):
            # Give slow, incomplete words more left context.
            long_prefix = text.endswith("浏览") and end - start > 17_600
            rate, lead_ms = (1.20, 440) if long_prefix else (1.16, 96)
        elif text.endswith("浏览器") and spoken_launch(text):
            rate, lead_ms = 0.99, 430
        elif text.endswith("浏览") and end - start < 16000:
            rate, lead_ms = 0.96, 80
        positions = np.arange(start, end, rate)
        slower = np.interp(positions, np.arange(len(pcm)), pcm).astype(np.float32) / 32768
        tail = end - int(voice[-1]) - 1
        padded = np.pad(slower, (lead_ms * 16 - round((first - start) / rate), 16000 - tail))
        stream = self.recognizer.create_stream()
        stream.accept_waveform(16000, padded)
        stream.input_finished()
        while self.recognizer.is_ready(stream):
            self.recognizer.decode_stream(stream)
        return self.recognizer.get_result(stream).strip()
