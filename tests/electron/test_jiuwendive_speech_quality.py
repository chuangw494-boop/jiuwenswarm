# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Exercise bilingual language recovery without a microphone, model download or desktop session."""

from __future__ import annotations

import base64
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from jiuwenswarm.channels.desktop.electron.jiuwendive_speech import LocalTranscriber, repair_technical_speech


@pytest.mark.parametrize(("first", "second", "expected"), [
    ("做一个会议导计", "做一个会议倒计时", "做一个会议倒计时"),
    ("制作一个双队计分", "制作一个双对记分牌", "制作一个双队计分牌"),
    ("制作一个双队计分", "制作一个四队记分牌", "制作一个双队计分"),
    ("制作活动倒计", "制作课程倒计时", "制作活动倒计"),
    ("帮我做一个计算", "帮我做一个计算题", "帮我做一个计算"),
    ("选中导计按", "选中倒计按钮", "选中导计按"),
])
def test_evidence_cannot_change_a_label_or_a_task(first: str, second: str, expected: str) -> None:
    assert repair_technical_speech(first, lambda: second) == expected


@pytest.mark.parametrize(("first", "second", "expected"), [
    ("创建一个叫星辰的 piython 项", "创建一个叫星辰的 python 项目", "创建一个叫星辰的 Python 项目"),
    ("创建一个叫晨光的 python 项", "创建一个叫晨光的 python 项目", "创建一个叫晨光的 Python 项目"),
    ("新建一个名为测试的 pisthon 文件", "新建一个名为测试的 python 文件", "新建一个名为测试的 Python 文件"),
    ("请新建叫 Demo 的 typscript 文", "请新建叫Demo的 typescript 文件", "请新建叫 Demo 的 TypeScript 文件"),
    ("创建一个叫星辰的 Go 项", "创建一个叫星辰的 go 项目", "创建一个叫星辰的 Go 项目"),
])
def test_named_creation_requires_a_complete_reading_with_identical_name(first, second, expected):
    read = Mock(return_value=second)
    assert repair_technical_speech(first, read) == expected
    read.assert_called_once_with()


@pytest.mark.parametrize("alternate", [
    "创建一个叫清风的 python 项目", "创建一个叫轻风的 python 文件", "创建一个叫轻风的 python 项",
    "创建一个叫轻风的 java 项目", "创建一个叫轻风的 pithon 项目", "新建一个叫轻风的 python 项目",
    "创建一个叫轻风的 python 项目并运行", "别创建一个叫轻风的 python 项目", "创建一个叫轻风的 python 项目。",
])
def test_no_changes_to_a_project_with_conflicting_evidence(alternate):
    text = "创建一个叫轻风的 piython 项"
    assert repair_technical_speech(text, lambda: alternate) == text


@pytest.mark.parametrize("text", [
    "新建一个名为 demoda piisthon 文件", "新建一个名为 demo 的 Python 文件",
    "不要新建一个叫测试的 pisthon 文件", "创建一个叫安装工具的 pisthon 项", "创建一个叫停止的 pythn 项",
    "新建叫 demo.txt 的 pythn 文件", "创建一个叫星辰的 piython 项并运行",
    "创建一个叫有权限的 pyhton 项", "创建一个叫替换的 java 项", "新建一个叫 demo 的未知文件",
])
def test_never_guess_a_literal_or_review_other_verb_phrases(text):
    decode = Mock(side_effect=AssertionError("unexpected reread"))
    assert repair_technical_speech(text, decode) == text
    decode.assert_not_called()


@pytest.mark.parametrize("utterance", [
    "帮我做一个对比合同的工具",
    "开发一个整理发票的智能体",
    "创建一个分析报表的助手",
    "请做一个文件工作台",
    "帮我创建一个合同知识库",
    "帮我写一个待办清单工具",
    "帮我做一个倒计时工具",
    "制作一个单位换算器",
    "帮我开发一个双队记分牌",
    "做个记账本",
    "帮我选中右上角的导入按钮",
    "把鼠标移到右边的提交按钮",
])
def test_clipped_noun_needs_identical_full_second_reading(utterance: str) -> None:
    clipped = utterance[:-1]
    decode = Mock(return_value=utterance)
    assert repair_technical_speech(clipped, decode) == utterance
    decode.assert_called_once_with()
    for other in (clipped, utterance + "然后启动", "不要" + utterance, "新建一个账单工具"):
        assert repair_technical_speech(clipped, lambda: other) == clipped


@pytest.mark.parametrize("utterance", [
    "不要做合同工", "帮我取消创建文件工", "帮我新建文件名叫工", "创建一个工具然后打开合同工",
    "创建用户工", "打开文件工作", "怎么做一个对比合同的工", "帮我新建一个 Python 文件工",
    "停止创建倒计", "创建工具然后运行计算", "我想看看这个计算", "删除记账", "选中删除按",
    "新建一个叫计算", "把鼠标移到保存按", "别创建单位换算", "执行记账", "创建记账/计算",
])
def test_clipped_end_never_invents_an_action(utterance: str) -> None:
    decode = Mock(return_value=utterance + "具")
    assert repair_technical_speech(utterance, decode) == utterance
    decode.assert_not_called()


@pytest.mark.parametrize(("heard", "reread", "expected"), [
    ("请查找 peason on 插", "请查找 piython 插件", "请查找 Python 插件"),
    ("请用 kissn 写一个时钟", "请用 python 写一个时钟", "请用 Python 写一个时钟"),
    ("用 pythn 写一个求和函数", "用 python 写另一个函数", "用 Python 写一个求和函数"),
    ("创建一个 swifts 文", "创建一个 swift 文件", "创建一个 Swift 文件"),
    ("新建一份 jason 文", "新建一份 j s o n 文件", "新建一份 JSON 文件"),
    ("搜索 rost 插件", "搜索 rust 插件", "搜索 Rust 插件"),
    ("查找 pyth 扩展", "查找 python 扩", "查找 Python 扩展"),
    ("新建一个 ces 文文", "新建一个 c s s 文", "新建一个 CSS 文件"),
    ("新建 css s 文", "新建 cs s 文", "新建 CSS 文件"),
    ("新建 javascriript 文件", "新建 javasscript 文件", "新建 JavaScript 文件"),
])
def test_one_acoustic_reread_changes_only_an_unquoted_language_slot(
    heard: str, reread: str, expected: str,
) -> None:
    decode = Mock(return_value=reread)
    assert repair_technical_speech(heard, decode) == expected
    decode.assert_called_once_with()


@pytest.mark.parametrize("text", [
    "打开 visual studi", "打开 vs co", "打开 VSCO", "启动 vs cod", "在打开终端", "在打开设置",
    "在打开日历之前先暂停", "在打开文本编辑时停止", "别再打开计算器", "不要安装 python 插件",
    "安装微软的 python 插", "帮我安装微软的 piython 插件", "安装 Microsoft Python 插件",
    "安装 ms-python.pythn 插件", "搜索微软的 pythn 扩展", "安装 pythn", "运行当前文", "运行当前文件",
    "帮我创建一个 foo.py 文件", "新建一个 demo 点 py 文件", "新建名为 jason 的文件", "新建 Jason 文件",
    "用 pythn 写一个名叫 demo 的程序", "用 pythn 写一个脚本然后运行", "用 pythn 写一个安装程序",
    "用 pythn 写一个不执行的脚本", "用 pythn 写 print(42)", "用 pythn 写一段 do not run",
    "输入“创建一个 pythn 文件”", "创建一个 typscript 文件，内容是代码", "不要用 pythn 写计算器",
    "使用 pythn 写一个脚本并执行", "使用 pythn 写一个脚本 no debugging",
    "创建一个 xyz 文件", "搜索 kites 插件", "创建一个 kissen 件", "停止", "取消",
])
def test_no_fuzzy_rewrite_of_literal_negative_publisher_or_execution_requests(text: str) -> None:
    decode = Mock(side_effect=AssertionError("unexpected acoustic reread"))
    assert repair_technical_speech(text, decode) == text
    decode.assert_not_called()


@pytest.mark.parametrize(("first", "other"), [
    ("搜索 piston 插件", "搜索 python 插件"),
    ("搜索 bison 插件", "搜索 python 插件"),
    ("搜索 swifties 插件", "搜索 swift 插件"),
    ("创建一个 person 文件", "创建一个 python 文件"),
    ("新建一个 goal 文件", "新建一个 go 文件"),
    ("新建一个 jason 文件", "新建一个 jason 文件"),
    ("创建一个 typscript 文件", "创建一个 java 文件"),
    ("创建一个 pythn 文件", "新建一个 python 文件"),
    ("用 pythn 写一个计时器", "用 python 实现一个计时器"),
    ("用 pythn 写一个计时器", "用 python 写一个程序并运行"),
    ("用 pythn 写一个计时器", "用 python 写一个安装脚本"),
    ("搜索 pythn 扩展", "安装 python 插件"),
    ("查找 pison 插件", "别查找 python 插件"),
    ("安装 pythn 插件", "安装微软的 python 插件"),
    ("在打开日历", "再打开计算器"),
    ("在打开日历", "再打开日历然后运行"),
    ("在打开日历", "在打开日历"),
])
def test_similar_words_and_inconsistent_alternates_cannot_introduce_a_new_task(first: str, other: str) -> None:
    decode = Mock(return_value=other)
    assert repair_technical_speech(first, decode) == first
    assert decode.call_count <= 1


@pytest.mark.parametrize(("text", "expected"), [
    ("启动 android studio", "启动 Android Studio"),
    ("请打开 v s codium", "请打开 VSCodium"),
    ("打开 visual studio", "打开 Visual Studio"),
    ("打开 py charm", "打开 PyCharm"),
    ("打开 visual studio code", "打开 Visual Studio Code"),
    ("新建一个 c s s 文", "新建一个 CSS 文件"),
    ("搜索 type script 扩展", "搜索 TypeScript 扩展"),
])
def test_known_spellings_are_canonicalized_without_a_second_decode(text: str, expected: str) -> None:
    decode = Mock()
    assert repair_technical_speech(text, decode) == expected
    decode.assert_not_called()


def test_repeat_requires_a_complete_alternate_for_the_same_builtin_tool() -> None:
    decode = Mock(return_value="再打开计算器")
    assert repair_technical_speech("在打开计算器", decode) == "再打开计算器"
    decode.assert_called_once_with()


@pytest.mark.parametrize(("first", "other", "query"), [
    ("帮我安装 kython 插", "帮我安装 python 插", "Python"),
    ("安装 swifts 插件", "安装 swift 插件", "Swift"),
    ("安装 rost 扩展", "安装 rust 扩展", "Rust"),
])
def test_repaired_bare_technology_can_only_search_the_marketplace(first: str, other: str, query: str) -> None:
    pytest.importorskip("openskydive")
    from jiuwenswarm.channels.desktop.electron.jiuwendive_actions import Action, plan_speech

    repaired = repair_technical_speech(first, lambda: other)
    assert plan_speech(repaired, in_editor=True) == [Action("editor", "search_extension", {"query": query})]


def _transcriber(monkeypatch: pytest.MonkeyPatch, *readings: str) -> tuple[LocalTranscriber, Mock]:
    recognizer = Mock()
    recognizer.create_stream.side_effect = Mock
    recognizer.is_ready.return_value = False
    recognizer.get_result.side_effect = readings
    factory = Mock(return_value=recognizer)
    stub = SimpleNamespace(OnlineRecognizer=SimpleNamespace(from_paraformer=factory))
    monkeypatch.setitem(sys.modules, "sherpa_onnx", stub)
    transcriber = LocalTranscriber(Path("unused"))
    factory.assert_called_once()
    return transcriber, recognizer


@pytest.mark.parametrize("first, reread, independent, expected", [
    ("找开浏览器", "打开浏览器", "打开浏览器", "打开浏览器"),
    ("早开浏览", "打开浏览", "打开浏览器", "打开浏览器"),
    ("找开浏览器", "打开浏览器", "打开浏览", "找开浏览器"),
    ("要开浏览器", "打开浏览器", "不要开浏览器", "要开浏览器"),
    ("要开浏览器", "打开浏览器", "打开浏览器吗？", "要开浏览器"),
    ("打看浏览器", "打开浏览器", "打开浏览器搜索新闻", "打看浏览器"),
    ("找开浏览器", "打开浏览器", "打开谷歌浏览器", "找开浏览器"),
    ("要开浏览器", "不打开浏览器", None, "要开浏览器"),
    ("小开浏览", "打开浏览记录", None, "小开浏览"),
    ("要开浏览器", "打开浏览器吗", None, "要开浏览器"),
    ("早开浏览", "早开浏览器", None, "早开浏览"),
])
def test_unclear_onset_requires_matching_acoustic_models(monkeypatch, first, reread, independent, expected):
    pytest.importorskip("numpy")
    monkeypatch.setenv("JIUWENDIVE_APP_ASR_DIR", "unused")
    transcriber, recognizer = _transcriber(monkeypatch, first, first, reread)
    second = Mock(return_value=independent)
    monkeypatch.setattr(transcriber.reviewer, "_read", second)
    sound = base64.b64encode(b"\x88\x02" * 3200).decode()
    assert transcriber.decode(sound, False) == first
    second.assert_not_called()
    assert transcriber.decode("", True) == expected
    assert recognizer.get_result.call_count == 3
    assert second.call_count == int(independent is not None)


@pytest.mark.parametrize("first", [
    "早开浏览器", "不开浏览器", "别开浏览器", "离开浏览器", "要开浏览器吗", "关掉浏览器", "搜索早开浏览",
    "取消", "打开浏览器吗", "要开浏览记录", "打看浏览器然后点第一个", "先不要开浏览器",
])
def test_no_verb_is_inferred_without_local_confirmation(monkeypatch, first):
    pytest.importorskip("numpy")
    monkeypatch.delenv("JIUWENDIVE_APP_ASR_DIR", raising=False)
    transcriber, recognizer = _transcriber(monkeypatch, first, "打开浏览器")
    sound = base64.b64encode(b"\x88\x02" * 3200).decode()
    assert transcriber.decode(sound, True) == first
    assert recognizer.get_result.call_count == 1


@pytest.mark.parametrize("prefix", ["打开", "帮我打开", "请打开一下", "启动默认", "打开谷歌"])
def test_only_a_matching_final_acoustic_read_can_recover_the_browser_noun(
    monkeypatch: pytest.MonkeyPatch, prefix: str,
) -> None:
    np = pytest.importorskip("numpy")
    first = prefix + "浏览"
    full = first + "器"
    transcriber, recognizer = _transcriber(monkeypatch, first, first, full, full, full)
    sound = base64.b64encode(np.asarray([0, 1800, -2000] * 320, dtype="<i2").tobytes()).decode()
    assert transcriber.decode(sound, False) == first
    assert recognizer.get_result.call_count == 1
    assert transcriber.decode("", True) == full
    assert recognizer.get_result.call_count == 3
    assert transcriber.decode(sound, True) == full
    assert recognizer.get_result.call_count == 5


@pytest.mark.parametrize("alternate", [
    "", "打开浏览", "打开浏", "打开流览器",
])
def test_unconfirmed_browser_audio_does_not_invent_a_transcript(alternate: str) -> None:
    again = Mock(return_value=alternate)
    assert repair_technical_speech("打开浏览", again) == "打开浏览"
    again.assert_called_once_with()


@pytest.mark.parametrize("first", ["打开浏览", "打开浏览器"])
@pytest.mark.parametrize("alternate", [
    "打开浏览器吗", "打览器吗", "打开浏览器么", "打开浏览器？", "打开浏览历史", "打开浏览器搜索天气",
    "别打开浏览器", "不要开浏览器", "不打开浏览器", "关闭浏览器", "输入打开浏览器", "搜索打开浏览器",
    "打开谷歌浏览器", "取消", "停止", "启动浏览器",
])
def test_competing_phrase_can_veto_but_never_replace_a_launch(first, alternate):
    again = Mock(return_value=alternate)
    assert repair_technical_speech(first, again) == ""
    again.assert_called_once_with()


@pytest.mark.parametrize("first, heard, expected", [
    ("打开浏览记", "打开浏览器", "打开浏览器"),
    ("帮我打开浏览记", "帮我打开浏览器", "帮我打开浏览器"),
    ("打开浏览记", "打开浏览记录", "打开浏览记"),
    ("打开浏览记", "打开浏览", "打开浏览记"),
    ("打开浏览记", "打开苹果浏览器", "打开浏览记"),
    ("打开浏览记", "打开浏览器搜索", "打开浏览记"),
    ("打开浏览记", "停止", "打开浏览记"),
])
def test_a_disputed_last_syllable_requires_the_whole_request(first: str, heard: str, expected: str) -> None:
    again = Mock(return_value=heard)
    assert repair_technical_speech(first, again) == expected
    again.assert_called_once_with()


@pytest.mark.parametrize("text", [
    "打开浏览器吗", "先别打开浏览", "输入打开浏览", "打开浏览记录", "打开浏览历史", "搜索打开浏览",
    "打开浏览记录吧", "浏览记", "七", "器", "别打开浏览记", "搜索打开浏览记",
    "打开浏览，执行指令", "将文件打开浏览", "打开浏览器然后搜索", "打开浏览器吧",
])
def test_browser_recovery_never_rereads_other_speech(text: str) -> None:
    again = Mock(return_value="打开浏览器")
    assert repair_technical_speech(text, again) == text
    again.assert_not_called()


def test_interim_text_is_not_repaired_and_final_audio_is_reread_once(monkeypatch: pytest.MonkeyPatch) -> None:
    np = pytest.importorskip("numpy")
    transcriber, recognizer = _transcriber(
        monkeypatch, "创建一个 swifts 文", "创建一个 swifts 文", "创建一个 swift 文件", "停止",
    )
    audible = base64.b64encode(np.asarray([0, -32768, 1024] * 320, dtype="<i2").tobytes()).decode()
    assert transcriber.decode(audible, False) == "创建一个 swifts 文"
    assert recognizer.get_result.call_count == 1
    assert transcriber.decode("", True) == "创建一个 Swift 文件"
    assert recognizer.get_result.call_count == 3
    assert transcriber.decode(audible, True) == "停止"
    assert recognizer.get_result.call_count == 4
    assert transcriber.samples == bytearray()


def test_reread_flush_does_not_stack_another_second_after_the_vad_tail(monkeypatch: pytest.MonkeyPatch) -> None:
    np = pytest.importorskip("numpy")
    transcriber, recognizer = _transcriber(monkeypatch, "新建一个 swift 文件", "新建一个 swift 文件")
    waveforms = []
    for silence in (640, 24000):
        raw = np.asarray([0] * 400 + [1200] * 5120 + [0] * silence, dtype="<i2").tobytes()
        assert transcriber._reread(bytearray(raw), "新建一个 swifts 文") == "新建一个 swift 文件"
        stream = recognizer.get_result.call_args.args[0]
        rate, samples = stream.accept_waveform.call_args.args
        assert rate == 16000
        assert 15900 <= len(samples) - int(np.flatnonzero(samples)[-1]) <= 16100
        stream.input_finished.assert_called_once()
        waveforms.append(samples)
    np.testing.assert_array_equal(*waveforms)


def test_long_audio_is_never_queued_for_an_extra_decode(monkeypatch: pytest.MonkeyPatch) -> None:
    np = pytest.importorskip("numpy")
    transcriber, recognizer = _transcriber(monkeypatch, "新建 swifts 文")
    oversized = np.ones((6 * 16000) + 1, dtype="<i2") * 100
    assert transcriber.decode(base64.b64encode(oversized.tobytes()).decode(), True) == "新建 swifts 文"
    assert recognizer.get_result.call_count == 1
    assert transcriber.samples == bytearray()
