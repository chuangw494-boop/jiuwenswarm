---
id: D-20261229-0812-jiuwendive
type: D
title: jiuwendive 桌面语音控制
slug: jiuwendive
status: draft
stage: proposals
author: chuangw494-boop
author_email: 363908361+chuangw494-boop@users.noreply.github.com
reviewers: []
created: 2026-12-29
updated: 2026-12-30
domain: tooling
modules: [desktop, web-ui]
files:
  - jiuwenswarm/channels/desktop/electron/jiuwendive.cjs
  - jiuwenswarm/channels/desktop/electron/jiuwendive_actions.py
  - jiuwenswarm/channels/desktop/electron/jiuwendive_analysis.py
  - jiuwenswarm/channels/desktop/electron/jiuwendive_apps.py
  - jiuwenswarm/channels/desktop/electron/jiuwendive_browser.py
  - jiuwenswarm/channels/desktop/electron/jiuwendive_results.py
  - jiuwenswarm/channels/desktop/electron/jiuwendive_results_mac.py
  - jiuwenswarm/channels/desktop/electron/jiuwendive_results_win.py
  - jiuwenswarm/channels/desktop/electron/jiuwendive_bundles.py
  - jiuwenswarm/channels/desktop/electron/jiuwendive_controls.py
  - jiuwenswarm/channels/desktop/electron/jiuwendive_documents.py
  - jiuwenswarm/channels/desktop/electron/jiuwendive_editor.py
  - jiuwenswarm/channels/desktop/electron/jiuwendive_environment.py
  - jiuwenswarm/channels/desktop/electron/jiuwendive_file_voice.py
  - jiuwenswarm/channels/desktop/electron/jiuwendive_hud_preload.cjs
  - jiuwenswarm/channels/desktop/electron/jiuwendive_library.py
  - jiuwenswarm/channels/desktop/electron/jiuwendive_native.py
  - jiuwenswarm/channels/desktop/electron/jiuwendive_office.py
  - jiuwenswarm/channels/desktop/electron/jiuwendive_offline.py
  - jiuwenswarm/channels/desktop/electron/jiuwendive_pointer.py
  - jiuwenswarm/channels/desktop/electron/jiuwendive_recipes.py
  - jiuwenswarm/channels/desktop/electron/jiuwendive_recording.py
  - jiuwenswarm/channels/desktop/electron/jiuwendive_routing.py
  - jiuwenswarm/channels/desktop/electron/jiuwendive_setup.cjs
  - jiuwenswarm/channels/desktop/electron/jiuwendive_setup.py
  - jiuwenswarm/channels/desktop/electron/jiuwendive_speech.py
  - jiuwenswarm/channels/desktop/electron/jiuwendive_studio.cjs
  - jiuwenswarm/channels/desktop/electron/jiuwendive_studio.py
  - jiuwenswarm/channels/desktop/electron/jiuwendive_studio_app.cjs
  - jiuwenswarm/channels/desktop/electron/jiuwendive_studio_preload.cjs
  - jiuwenswarm/channels/desktop/electron/jiuwendive_tables.py
  - jiuwenswarm/channels/desktop/electron/jiuwendive_vectors.py
  - jiuwenswarm/channels/desktop/electron/jiuwendive_vision.py
  - jiuwenswarm/channels/desktop/electron/jiuwendive_widgets.py
  - jiuwenswarm/channels/desktop/electron/jiuwendive_worker.py
  - jiuwenswarm/channels/desktop/electron/jiuwendive_xls.py
  - jiuwenswarm/channels/desktop/electron/launch.cjs
  - jiuwenswarm/channels/desktop/electron/main.cjs
  - jiuwenswarm/channels/desktop/electron/preload.cjs
  - jiuwenswarm/channels/desktop/electron/studio/index.html
  - jiuwenswarm/channels/desktop/electron/studio/studio.css
  - jiuwenswarm/channels/desktop/electron/studio/studio.js
  - jiuwenswarm/channels/web/frontend/package.json
  - jiuwenswarm/channels/web/frontend/src/applicationPlugins/types.ts
  - jiuwenswarm/channels/web/frontend/src/components/ChatPanel/InputArea.tsx
  - jiuwenswarm/channels/web/frontend/src/features/jiuwendive/JiuwenDiveButton.css
  - jiuwenswarm/channels/web/frontend/src/features/jiuwendive/JiuwenDiveButton.tsx
  - jiuwenswarm/channels/web/frontend/src/features/jiuwendive/session.ts
  - jiuwenswarm/channels/web/frontend/src/features/taskAsr/useTaskAsr.ts
  - jiuwenswarm/channels/web/frontend/src/features/voice/pcmCapture.ts
  - jiuwenswarm/channels/web/frontend/src/i18n/locales/en.json
  - jiuwenswarm/channels/web/frontend/src/i18n/locales/zh.json
  - jiuwenswarm/channels/web/frontend/src/services/webClient.ts
  - jiuwenswarm/channels/web/frontend/src/types/electron.ts
  - jiuwenswarm/channels/web/frontend/src/utils/speechDetection/sileroVad.ts
  - jiuwenswarm/extensions/video_duplex/frontend/TaskFullDuplexAction.tsx
  - scripts/build-electron-exe.ps1
  - scripts/build-electron-exe.sh
  - scripts/requirements-jiuwendive-files.txt
  - scripts/setup_jiuwendive_files.py
tags: [electron, voice, local-retrieval]
scope: 桌面聊天输入区、语音转写、本机桌面控制、开发工具和个人文件工作台
related: []
---

# jiuwendive 桌面语音控制

[实施记录](../../../feature-impl/F_20261229_1023_jiuwendive.md) · [接口约定](../../../specs/jiuwenswarm/channels/desktop/S_02_jiuwendive.md)

## 使用场景

用户在桌面端明确开始一次，口述跨应用目标，看到实际操作，再说“把刚才的城市改成杭州”或“先停一下”。控制期间可以收起被其他窗口遮挡的聊天内容，状态和停止入口仍需可见。保留原有听写和全双工聊天功能。在普通网页、嵌入子框架和仅前端预览中隐藏控制入口。

## 选择与取舍

- **语音。** 复用 BrowserPcmCapture、SileroVad 和任务转写。可选本机 Paraformer 做中英流式识别。中间识别只更新浮条，完整语句才驱动桌面。短促的停词独立判断，以免误识别直接触发动作。先暂停当前动作，再处理改口。保留近期目标、动作和结果，取消已经过期的语音。
- **交互。** 用户无需选择窗口。主窗口负责采集，浮条不可聚焦，只有状态展示和停止能力。点击按钮后由主进程说明会话范围、音频和屏幕去向。授权随文档失效。锁屏、休眠、切换会话、退出和用户接管均会停止控制。
- **执行。** 复用 [Open Skydive 0.1.5](https://github.com/Anil-matcha/open-skydive/tree/6bfd3c241493bc6109068fadbc0887607bf60f04) 的屏幕捕获、视觉规划、动作执行及安全决策。独立进程隔离 Python 依赖，通过标准输入输出配对请求和应答，停止时只回收本次进程。放弃连接既有的全局 MCP 会话，以避免影响其他客户端的活动任务和引入常驻控制端口。
- **边界。** 只有指定的本地聊天主框架能申请开启。渲染端无法传入可执行文件或命令行。模型每次改变桌面后需要新观察。用户接管、无法确认焦点、重复提交或风险动作均有独立保护。屏幕可能包含私人信息，语音也可能来自旁人，必须允许立即停止，明确说明视觉模型的处理范围。

## 本地迭代方案

在同一个会话中，系统能够核实的目标优先使用本地操作，复杂的界面任务继续用视觉规划。应用别名只用于定位，不能替代目标核实。光标从当前位置逐步移动，读取系统位置后才按下鼠标。显示器、前台或焦点在过程中发生变化时交还控制权。

编辑器使用受限的操作接口。用户可以说出应用名、文件名、语言和开发需求，后续指令复用本轮已确认的项目。工作目录来自本机配置，语音和模型都不能把未经核实的路径或命令送入 shell。安装扩展、构建或运行需区分请求已发出和操作已完成。缺少目标时提问，不创建重复文件。

验收时分别测量语音端点、首次动作和可观察结果。先检查 macOS 的光标、前台和独立 VS Code 工作目录，再验证 Windows 对应执行路径。既有入口、主动停止、人工接管、重复输入保护和语音隐私仍需覆盖。

### 应用、浏览器和开发环境

应用清单来自本机安装目录。程序路径由系统提供，语音只做名称匹配。导航、收藏、历史、下载、查找等浏览器操作需要核实目标应用和输入控件。开发工具涉及运行、调试和构建时必须确认当前项目。缺少运行时先做只读探测，逐项显示安装来源、参数和环境变量影响。只有用户本人确认该次计划后才执行，再检查工具是否就绪。环境变量只用于明确授权的开发进程。

### 桌面浏览器导航

语音解析区分选结果、滚动、搜索分页和浏览器历史。AX 与 UIA 适配层从前台浏览器取得可见标题和分页信息，公共模块负责次序、标题匹配、来源与页码验证。指针移动前后复核目标，避免页面刷新时点到相邻链接。原生滚轮作用于页面内容区域。翻页后等新内容就绪再确认结果，慢刷新不补点。查询当前页码不触发鼠标和键盘操作。

### 文件智能体与知识库

用户可以用一句话生成文件工具。通过结构化配置保存工作目标和可用处理步骤，每个工具有独立资料库和可重复启动的入口。文件和文件夹由桌面文件选择器或拖放提供，解析内容只作为数据。命中文本保留文件名、位置和片段。模型在本机完成向量化与资料问答，模型不可用时明确标示检索方式。检索、查重、对比、整理和导出不会覆盖原件。

资料和索引使用本机当前用户的独立数据目录，跟随系统账号与工具隔离。临时测试使用独立目录。新电脑只带模板和模型，不包含原用户的文档、索引、密钥或本机绝对路径。校验跨目录隔离、重启读取、来源跳转、增量更新、移除资料和导出路径边界，测试不修改真实业务文件。

### 延迟、纠错与录音边界

桌面语音的人声检测、流式识别、局部复核和操作规划分开计时。复用识别流，短句只在收尾检查候选，常用软件名直接命中时跳过第二引擎。可选本机复听只修正明确启动应用的名称。复听文本不能扩大权限、添加后续动作或变更参数。无法辨认停止口令时保留浮条和全局双击 Esc 作为独立停止入口。

工作台转写使用独立进程。录音未单项确认前只登记元数据，确认后按版本验证原件。分段文本沿用本机片段、索引和引用逻辑，禁止回送桌面执行通道。转写中取消、超时或来源变化时撤回当次索引变更。转写引擎、应用名复听与资料向量模型都可独立配置。

## 验证和评审

通过桌面事件、真实进程通信、前端语音流、故障注入和应用间回放覆盖成功与异常路径。实际桌面验收独立记录，区分系统输入、模型回放与未覆盖平台。维护者评审待进行，验收详情以实施记录为准。
