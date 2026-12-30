---
id: B_20261230_1117_jiuwendive-browser-speech
title: jiuwendive 浏览器启动缺尾与收音中断恢复
type: B
author: chuangw494-boop
author_email: 363908361+chuangw494-boop@users.noreply.github.com
modules: [desktop, web-ui]
files:
  - jiuwenswarm/channels/desktop/electron/jiuwendive_speech.py
  - jiuwenswarm/channels/desktop/electron/jiuwendive_worker.py
  - jiuwenswarm/channels/desktop/electron/jiuwendive_browser.py
  - jiuwenswarm/channels/desktop/electron/jiuwendive_native.py
  - jiuwenswarm/channels/desktop/electron/jiuwendive_hud_preload.cjs
  - jiuwenswarm/channels/web/frontend/src/features/jiuwendive/session.ts
  - jiuwenswarm/channels/web/frontend/src/features/voice/pcmCapture.ts
  - tests/electron/test_jiuwendive_app_speech.py
  - tests/electron/test_jiuwendive_browser.py
  - tests/electron/test_jiuwendive_desktop_routes.py
  - tests/electron/test_jiuwendive_speech_quality.py
  - tests/electron/jiuwendive.test.cjs
  - jiuwenswarm/channels/web/frontend/tests/jiuwendive.test.mjs
designs: [D-20261229-0812-jiuwendive]
---

# jiuwendive 浏览器启动缺尾修复记录

## 现象与影响

用户说“打开浏览器”，浮条停在“打开浏览”，浏览器没有切到前台。修复前用本地语音引擎回放，66 条“打开浏览器”有 11 条漏掉末字，15 条“帮我打开浏览器”有 4 条漏字。混入噪声等条件的整组 201 条只有 178 条发出启动操作。构造标题包含“浏览”的搜索页时，20 组中出现 8 次意外点击。

## 关联设计与当前契约

沿用 D-20261229-0812-jiuwendive 的本地会话和桌面授权边界。临时文字只作反馈。收齐一句后，先检查停止、接管、敏感输入和应用排除规则，再确定动作。具体行为见[桌面语音规范](../../../../../specs/jiuwenswarm/channels/desktop/S_02_jiuwendive.md)。

## 根因与修复决策

- 软尾音贴近断句边界，预识别结果可能早于最后几帧完成。发现尾音能量回升就废弃旧结果，短暂保留尾部。两段复听前分别检查停止意图。只有复听得到前缀加“器”的完整句才释放合并动作，单独的“七”或“气”不产生操作。
- 将“打开浏览”作为无参数的独立短口令。仅在整段录音复听确认时补写末字。保留原始短句时，浮条显示将执行的动作。避免全局替换导致“浏览记录”、否定句或其他程序名被改写。
- 对明确启动走原生路径，跳过应用列表扫描、网页标题匹配和视觉推理。若首个动词可疑，需要本地两种引擎独立确认。没有独立模型或复听意见冲突时提示重说。问句和取消指令均不得触发启动。
- 输入设备静音或采集中的音频中断可能让旧句一直占用收音状态。丢弃中断前的半句，重用已有输入流。普通静默和执行中的任务没有收音超时限制。

## 回归证据与适用范围

2026-12-30 在 macOS 本地工作副本通过桌面启动器加载生产构建。使用合成语音、实际本地识别和受控桌面回放。201 条均只发出一次启动，7 条噪声样本保留短句。12 条断句样本均只启动一次。另用 9 种系统声线、每种 6 档语速，54 条均只启动一次，其中 53 条转写完整。90 条反例在模拟桌面没有误启动或点击。前述 20 组标题回放无误点。

复听时发现“不打开浏览器”可能误转为“我要开浏览”等短句，视觉模型仍有机会将它当成启动意图。在工作进程拦截可能丢失否定词的短句后，36 条否定句和 9 条问句均未触发视觉推理。用实际本地工作进程连续回放上述 54 条和 90 条，转写结果均与模拟测试一致。该轮断开桌面动作。

实际 Mac 工作进程用合成语音将 Safari 切到前台，再次启动返回“已在前台”。运行 Python 4,102 项、Electron 496 项和前端 529 项回归。前端视频双工套件在隔离副本运行，避免用户目录下无关的模块解析配置影响构建。另验证了页面刷新后的资源版本与入口状态。

## 防错模式与资料同步

增加收音中断、旧预览作废、拆句停止检查、已在前台、标题冲突和连续操作的回归测试。同步桌面规范、功能记录和中英文使用指南。后续检查须分别统计完整转写、启动次数、误触和下一条能否继续执行。

## 遗留与后续

尚未验证用户本人声线、真实噪声下的麦克风识别率或 Windows 真机。独立模型首次加载会增加等待时间。更换识别引擎、断句阈值或采集缓冲区后需复验尾音、取消和否定句。
