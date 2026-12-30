# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Identify read-only local file requests without importing desktop control or model code."""

from __future__ import annotations

import re
import unicodedata


_STUDIO = re.compile(
    r"(?:文件|文档|资料|知识库|向量库|发票|合同|协议|票据|报销|报账|财务凭证|档案|报表|表格|简历|周报|"
    r"图[片像]|扫描件|会议纪要|会议录音|录音转写|音频转写|开发规范|接口手册|研发手册|项目源码|账单核对|稳点流|"
    r"\b(?:audio recordings?|meeting recordings?|audio transcripts?)\b|"
    r"\b(?:pdf|word|ppt|excel|csv|xlsx?|docx?|files?|knowledge base|documents?|invoices?|spreadsheets?|rag|"
    r"contracts?|agreements?|r[eé]sum[eé]s?|meeting minutes|scanned pages?|ocr|receipts?|"
    r"reimbursements?|expense reports?)(?!\w))", re.I | re.ASCII,
)
_TOOL = re.compile(
    r"(?:工具|助手|智能体|程序|平台|系统|应用|工作台|知识库|向量库|"
    r"\b(?:agents?|assistants?|apps?|applications?|tools?|knowledge base)\b(?!\.[a-z0-9]))", re.I | re.ASCII,
)
# The file engine only stores a local document recipe. Explicit source files
# and language projects must reach the editor planner with their original text.
_SOURCE_LANGUAGE = (
    r"(?:派森|爬森|c语言|\b(?:python(?: *3)?|javascript|typescript|java|golang|go|rust|kotlin|swift|html|c|"
    r"dart|ruby|php|scala|lua|shell|bash|powershell|vue|jsx?|tsx?|cpp|node\.?js)\b(?:\+\+|#)?)"
)
_DEVELOPMENT = re.compile(
    r"(?:在|用|通过|\b(?:in|with|using) +) *(?:visual *studio *code|v *s *(?:code|扣[德得的]?)|"
    r"android *studio|deveco *studio|intellij|xcode|cursor)|"
    rf"(?:用|\b(?:in|with|using) +) *{_SOURCE_LANGUAGE}|"
    rf"^ *(?:(?:一[份个]|个|an?\b|new\b) *){{0,2}}{_SOURCE_LANGUAGE} *(?:源?文件|(?:source +)?file\b)|"
    rf"{_SOURCE_LANGUAGE} *(?:项目|工程|程序|代码|脚本|应用|工具|(?:project|program|script|app|tool|application)\b)|"
    r"(?:文件(?:名)?(?:叫做?|为|是)?|(?:file|script) +(?:(?:named|called) +)?) *[“\"']?[^，,;；。]{1,96}"
    r"(?:\.|点| +dot +) *(?:py|js|ts|tsx|jsx|java|rs|go|html?|css|cpp|c|cs|kt|swift|sh|rb|php|vue)\b",
    re.I | re.ASCII,
)
_TRANSACTION = re.compile(
    r"入账|转账|汇款|代付|打款|自动登录|(?:执行|自动|直接|确认|发起)(?:办理)?(?:付款|支付|报销|报账)|"
    r"(?:提交|审批通过|批准)(?:我的|这笔|该笔|这份)?(?:报销|报账|款项|审批|付款|申请)|"
    r"\b(?:wire funds|transfer money|make payments?|submit expenses?|approve reimbursements?)\b", re.I,
)
_CREATE = re.compile(
    r"^(?:(?:你好|麻烦你?|请你?|帮我|给我|我要|我想要?|可以帮我|想让你|先|新|please|can you|could you)[，, ]*){0,5}"
    r"(?:做|制作|搞|写|搭建|建立|创建|新建|生成|开发|实现|构建|设计|打造|定制|build\b|create\b|make\b|develop\b)", re.I,
)
_LAUNCH = re.compile(
    r"^(?:(?:麻烦你?|请你?|帮我|给我|please) *)*(?:打开|启动|进入|open|launch) *"
    r"(?:jiuwendive *的? *)?(?:我的|当前|本地|the |my )?(?:本地|local )?"
    r"(?:文件智能体(?:工作台)?|文件助手|文件工作台|文档助手|知识库|资料库|"
    r"file (?:studio|assistant|agent)|document assistant|knowledge base)[!！。.]?$", re.I,
)
_NEGATIVE = re.compile(
    r"(?:别(?:再)?(?:做|开发|创建|写|生成)|不(?:要|用|想|需要)|禁止|停止|取消|如何|怎么|为什么|"
    r"只(?:用)?(?:分析|讲|解释|说|告诉|看看)|[?？]|(?:吗|呢)$|\b(?:not|don't|cancel|stop|how|why|explain)\b)", re.I,
)


def studio_wish(text: str) -> str | None:
    """Return an empty value to open the studio, or a non-executable tool description to save."""
    if not isinstance(text, str) or not 1 <= len(text) <= 600 or not text.isprintable():
        return None
    text = text.strip()
    if _LAUNCH.fullmatch(text) or _addressed_text(text) == "":
        return ""
    intent = unicodedata.normalize("NFKC", text)
    creating = _CREATE.match(intent)
    if (creating and _STUDIO.search(intent) and _TOOL.search(intent) and not _NEGATIVE.search(intent)
            and not _DEVELOPMENT.search(intent[creating.end():]) and not _TRANSACTION.search(intent)):
        return text
    return None


_QUERY = re.compile(
    r"^(?:(?:你好|麻烦你?|请问一下|请问下|请你?|帮我|给我|请帮我|我想知道|我想要?|可以帮我|请问|please)[，, ]*){0,4}"
    r"(?:"
    r"(?:(?:打开|启动|进入|从|使用|用|在|到|通过|问一问|问一下|问下|问问?|让|请|查一下|查一查|查查|查询|搜一下|搜索|检索|"
    r"查找|找一下|查|搜|看看) *)?"
    r"(?:我的|当前|我们的)?(?:本地)?(?:文件助手|文件工作台|文件智能体|文档助手|知识库|资料库)"
    r"(?:里面的?|里的?|中的?|内)?[，,：: ]*"
    r"|(?:ask|search|query) (?:the |my )?(?:local )?"
    r"(?:file (?:studio|agent|assistant)|document assistant|knowledge base)(?=\s|[,.:!?]|$)[,: ]*)", re.I,
)
_FILLER = re.compile(
    r"^(?:(?:麻烦你?|然后|并且|并|帮我|请问一下|请问下|请问|请你|请(?=查|搜|找|看|回答|给我|帮我|[，,：: ])|给我|我想知道|"
    r"查一下|查一查|查找|查查|查询|搜一下|搜索|"
    r"检索|找一下|找找|搜搜|回答|看一下|看看|搜|查|找|for\b|please\b|to\b)[，,：: ]*){0,6}", re.I,
)
_UNSUPPORTED = re.compile(
    r"不要|不想|不用|停止|取消|先别|关[闭掉]|删[掉除]|清[空理]|移除|导[出入]|下载|安装|上传|执行|"
    r"发给|转发|发送|外发|分享给|改写|重新写|重写|改成|改为|修改|写入|覆盖|打开|重命名|更新到|换成|新建|创建|"
    r"^(?:运行|开发|更新(?:一下)?$)|(?:https?|file)://|(?:[A-Za-z]:[\\/]|~/|\\\\)|(?<![a-z0-9])/(?:[\w.-]+/|[a-z])|\.\.[\\/]|"
    r"\b(?:delete|remove|export|import|run|install|open|rewrite|overwrite|write|execute|upload|"
    r"download|update|create|replace|send|share|cancel|stop|don't)\b", re.I,
)


def _addressed_text(text: str) -> str | None:
    """Consume the address separately from the question, without backtracking into a filler."""
    if not isinstance(text, str) or not 1 <= len(text) <= 600 or not text.isprintable():
        return None
    text = text.strip()
    intro = _QUERY.match(text)
    if not intro:
        return None
    question = _FILLER.sub("", text[intro.end():], count=1).strip(" ，,：:")
    return question if question.strip("。！？?.! ") else ""


def studio_addressed(text: str) -> bool:
    return isinstance(text, str) and bool(_QUERY.match(text.strip()))


def studio_query(text: str) -> str | None:
    """Only explicitly addressed questions reach the active local knowledge base."""
    question = _addressed_text(text)
    if not question or _UNSUPPORTED.search(question):
        return None
    return question
