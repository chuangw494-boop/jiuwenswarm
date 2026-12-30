# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""A second acoustic reading may clarify the name, never the operation or its arguments."""

import sys
from unittest.mock import Mock

import pytest

from jiuwenswarm.channels.desktop.electron import jiuwendive_speech as speech
from jiuwenswarm.channels.desktop.electron.jiuwendive_apps import InstalledApp, spoken_catalog

pytestmark = pytest.mark.unit


@pytest.fixture
def names(monkeypatch, tmp_path):
    inventory = (
        InstalledApp("DevEco-Studio", "/DevEco-Studio.app", "com.huawei.devecostudio.ds"),
        InstalledApp("Android Studio", "/Android Studio.app", "com.google.android.studio"),
        InstalledApp("WeCom", "/WeCom.app", "com.tencent.WeWorkMac"),
        InstalledApp("HBuilderX", "/HBuilderX.app", "io.dcloud.HBuilderX"),
        InstalledApp("Other", "/Other.app", "org.test.other", aliases=("CustomProduct",)),
        InstalledApp("Terminal", "/Terminal.app", "com.apple.Terminal"),
        InstalledApp("VS Code", "/VS Code.app", "com.microsoft.VSCode"),
    )
    monkeypatch.setattr(speech, "discover_apps", Mock(return_value=inventory))
    reviewer = speech.AppNameReviewer(tmp_path)
    monkeypatch.setattr(reviewer, "_read", Mock(return_value=""))
    return reviewer


@pytest.mark.parametrize(("text", "alternate", "output"), [
    ("打开 deve inquo studi", "打开 DevEco Studio", "打开DevEco Studio"),
    ("启动 android studi", "启动Android Studio", "启动Android Studio"),
    ("请打开 h buldirec", "请打开《H BuilderX》", "请打开HBuilderX"),
    ("打开 safrey 浏览", "打开 Safari 浏览器", "打开Safari浏览器"),
    ("打开企业威信", "打开企业微信", "打开企业微信"),
])
def test_known_unique_local_names_monitored_in_one_slot(names, text, alternate, output, monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(speech, "_phonetic", lambda term: "qi ye wei xin" if term in ("企业微信", "企业威信") else "")
    names._read.return_value = alternate
    audio = bytearray(b"audio")
    assert names.review(text, audio) == output
    names._read.assert_called_once_with(audio)
    speech.discover_apps.assert_called_once_with()


@pytest.mark.parametrize("text", [
    "打开 DevEco Studio", "打开VSCode", "打开 Visual Studio", "打开 Visual Studio Co",
    "打开 Android Studio", "打开终端", "打开企业微信", "打开 CustomProduct", "打开 CustomProdu",
    "别打开 android studi", "请不要打开 android studi", "打开 android studi 然后运行", "安装 android studi",
    "请问能否打开 android studi", "打开 android studi.exe", "打开 android studi 插件", "打开 ../android studi",
    "打开 android studi ; run", "打开 android studi and run", "打开 android studi no",
    "打开开发者工具", "新建文件", "给他发消息", "打开浏览器", "停止", "打开", "打开A", "打开 xxxxx",
])
def test_no_second_read_for_clear_names_other_actions_or_unsafe_phrases(names, text):
    assert names.review(text, bytearray(b"audio")) == text
    names._read.assert_not_called()


@pytest.mark.parametrize("alternate", [
    "运行 Android Studio", "启动 Android Studio", "打开 Android Studio 并运行", "别打开Android Studio",
    "打开DevEco Studio", "打开Android Studio 帮我安装插件", "打开浏览器", "打开 Android Studio/file",
    "打开 Android Studio.exe", "打开 Android Studio 然后关机", "打开Android Studio1", "", "停止",
])
def test_full_alternate_must_agree_on_action_and_entire_name(names, alternate):
    names._read.return_value = alternate
    first = "打开 android studi"
    assert names.review(first, bytearray(b"voice")) == first
    names._read.assert_called_once()


@pytest.mark.parametrize("phrase", ["打开浏览", "请打开浏览器", "帮我打开默认浏览", "打开谷歌浏览器", "启动 Safari"])
def test_fixed_browser_launch_does_not_scan_the_installed_apps(names, phrase: str) -> None:
    assert names.review(phrase, bytearray(b"audio")) == phrase
    speech.discover_apps.assert_not_called()
    names._read.assert_not_called()


def test_ambiguous_and_third_party_aliases_cannot_become_review_candidates():
    known = InstalledApp("Android Studio", r"C:\Android\studio64.exe")
    other = InstalledApp("Other", r"C:\Other\unknown.exe", aliases=("Android Studio", "Android Studio Beta"))
    occupied, aliases = spoken_catalog([known, other])
    assert {"androidstudio", "androidstudiobeta"} <= occupied
    assert "androidstudio" not in aliases and "androidstudiobeta" not in aliases
    assert spoken_catalog([known])[1]["androidstudio"] == "Android Studio"


def test_unavailable_second_engine_is_not_restarted_or_used_to_invent_an_action(names):
    names._read.side_effect = ValueError("model missing")
    for _ in range(2):
        assert names.review("打开 android studi", bytearray(b"voice")) == "打开 android studi"
    names._read.assert_called_once()
    speech.discover_apps.assert_called_once_with()


def test_name_conflict_with_an_existing_label_skips_rereading(names, monkeypatch):
    installed = speech.discover_apps.return_value
    collision = InstalledApp("android studi", "/android studi.app", "org.example.test")
    monkeypatch.setattr(speech, "discover_apps", Mock(return_value=(*installed, collision)))
    assert names.review("打开 android studi", bytearray(b"voice")) == "打开 android studi"
    names._read.assert_not_called()
