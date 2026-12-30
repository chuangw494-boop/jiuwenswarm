---
id: S_02_jiuwendive
title: jiuwendive 桌面语音控制规约
type: S
author: chuangw494-boop
author_email: 363908361+chuangw494-boop@users.noreply.github.com
updated: 2026-12-30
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
  - jiuwenswarm/extensions/video_duplex/frontend/VideoLivePanel/index.tsx
  - scripts/build-electron-exe.ps1
  - scripts/build-electron-exe.sh
  - scripts/requirements-jiuwendive-files.txt
  - scripts/setup_jiuwendive_files.py
---

# jiuwendive 桌面语音控制规约

[设计](../../../../designs/proposals/D-20261229-0812-jiuwendive/design.md) · [实施记录](../../../../feature-impl/F_20261229_1023_jiuwendive.md)

## 适用条件

完整桌面端的本机聊天主框架提供 `jiuwenDesktop.jiuwendive`。仅前端、浏览器或不受支持的平台没有该能力。授权以本次文档为单位，首次使用由主进程询问，取消为默认选项。每次开启都需要用户明确点击。子框架、其他端口、非工作区页面和后台窗口不能发起控制。

## 会话和数据

| 参与方 | 职责与限制 |
| --- | --- |
| 输入框 | 按渲染窗口独占语音入口并保存会话 ID。同一可信文档内的输入框重挂载和聊天页切换复用原会话。文档卸载时停止采集。 |
| 预加载和主进程 | 只允许一次有效的启动手势，同一时间只维护一个工作进程。检查发送框架、来源、会话 ID 和参数。浮条仅显示文本和发送停止信号。 |
| 语音处理 | 16 kHz 单声道 PCM。流式模式向工作进程发送每批不超过 16,384 个样本。其他情况下通过 `task.asr.transcribe` 发送断句后的 WAV。识别中间结果不执行，短话语只可触发停止。 |
| 工作进程 | 固定 Python 入口，用标准输入输出按行交换请求与结果，不提供可供网页调用的桌面工具或网络端口。每次任务使用新的屏幕观测和动作上下文，最多保留 5 分钟内 6 条历史供后续语句引用。 |
| 风险与反馈 | 变更桌面后在新的观察结果上继续规划。确认或拒绝均停止执行，只有允许才可注入。需要补充信息时返回一个问题，下一句按当前目标继续。 |

## 本地迭代的能力边界

- 语音输入只负责提出操作。先解析单句和当前上下文，核实前台、应用身份、显示器及可编辑状态并重新读回光标。发生接管或目标变化时放弃未完成操作。支持的按钮通过辅助功能或本机 OCR 定位。编辑器标签和浏览器输入位置核验通过后，可移动系统指针指示目标。目标不明时不猜坐标，不补点。出现多个候选时需要进一步说明。复杂界面可由视觉模型逐步观察，画面问答只读。
- macOS 读取应用包及可用本地化名称。Windows 读取注册信息和快捷方式。名称歧义不能触发应用启动。配置 `JIUWENDIVE_APP_ASR_DIR` 后，普通应用名复听须保持原动词和完整登记名称。默认浏览器的特殊校验见下文。开发工具的创建、扩展、构建、运行和调试不会从第二遍语音添加。
- 工作区下新文件同名时不覆盖。桌面端单独授权扩展安装和代码执行。环境安装和进程变量变更以用户看到的单次计划为准。会话只能复用已经核实的项目，不能擅自切入其他工程。打开结果、发出操作和验证结果在状态上分开。
- 普通文件工具以本地模板记录用途。产品代码、模板、可选语言及向量模型和用户数据库分别存放。原件只读，索引和问答历史按本机系统账号及助手隔离。下载模型需确认。未配置向量或本地问答时分别回退到关键词或原文证据。创建与导出工具不会携带模型、文档库或问答历史。
- 文件操作从主进程确认的文件选择器或本地拖放进入。路径、文件类型、大小、数量、凭证和链接保护在引擎内再次核实。用户确认后才进行 OCR、包内正文检索或录音转写。录音以预览时的摘要绑定授权。引用、导出和问答复查原始文件身份，过期内容不可作为有效答案。文档中的文字与录音内容只作为资料。
- 工作台的分析和导出包括检索、摘要、差异、查重、带依据的表格汇总、Office 和文本结果、可核实原件及纯文本整理包。可选旧版 Excel 阅读器仅索引可见常量。操作者需核对截断、公式、单位、隐藏行列和原件访问提示。

## 浏览器结果、滚动和页码

- 浮条区分识别中间结果与将执行的动作。“打开浏览器”和独立短句“打开浏览”均可启动默认浏览器。只在复听确认后补写末字。明确的启动口令跳过应用列表扫描和网页标题定位。目标已在前台时直接反馈，不产生多余点击或新标签。
- 主识别结果的动词可疑时，只有本机复听确认动词与浏览器目标、且已配置的本地 Qwen3-ASR 独立识别出完整的“打开浏览器”才启动。明确的浏览器指令无需加载该模型。否定、取消、问句或复听有歧义时不得按启动执行。
- 收音末尾 96 毫秒能量回升时，先让旧预览失效，再为弱尾音保留 160 毫秒，必要时延至 320 毫秒。仅重听总计不超过 6 秒的连续未执行片段。每段分别检查停止意图后，才可确认完整的“浏览器”。采集中音频包中断至少 2.4 秒或设备临时静音时，丢弃未完成话语并尝试复用输入流。空闲时保持监听。
- 搜索结果按当前视口主栏可见标题排序，从 1 开始，包含可识别的推广标题。遮挡、超出范围、标题歧义和页面切换都需要重新定位。确认处于搜索页时不得凭坐标猜测目标。
- 滚动操作以当前页面为目标。“上一页”和“下一页”在已识别的搜索页切换结果，在普通网页翻动一屏。“返回上一页”使用浏览历史。“回到第三页”定位页码，“回到第几页了”仅查询。
- 先选当前搜索词下的分页按钮，需要时滚到页底。没有可用按钮时仅在支持的站点按原查询和指定页码定位。跳转后核实新页，不确定时提示用户，不重复点击。

## 不变量和故障边界

1. 启动成功才打开麦克风。本机流式模式加载失败不回退到在线转写。开发态 WebSocket 日志仅保留转写请求和响应的元数据。
2. `start` 有 30 秒启动预算，`audio` 每批最多等 5 秒，`run` 最多等 5 分钟。网关最多积压 3 段，本机最多积压 12 批。语音队列积压、单次转写失败或丢帧时取消该轮，清除旧音频和识别缓存并等待下一句。复位失败时结束会话。迟到响应不能重新开启或发起动作。
3. 说话时先发送 `pause` 暂停旧动作，再处理最新语音。在规划前按整句识别关闭指令。明确的“关闭监听”“停止”“关闭”等结束会话。“取消”“停一下”和否决语只中断当前动作。被拦截、结果不确定或识别不到目标均不主动结束会话。模型在同一输入框连续请求写入相同文本时，丢弃重复动作及其余计划。每轮语音只允许一次重新观察，确认焦点未变后再规划，不自动推断回车。回车提交后检查新画面，连续重复回车不再注入，允许一次只读复核。证据不足返回 `uncertain`，不重试。
4. `stop` 可重复调用。当前会话失效后，渲染端取消待处理请求并关闭采集。主进程销毁浮条、关闭工作进程输入管道，等待释放按键和鼠标，超时后终止子进程。主窗口关闭、主文档重载、锁屏、休眠、系统用户切换或失去可信执行环境也会结束会话，不自动重启。最小化、后台运行和切换应用不结束已就绪的会话。
5. macOS 配置排除项时强制使用 ScreenCaptureKit。不能过滤、捕获失败或前台应用被排除时拒绝继续。操作受系统权限和可访问性信息限制，无法保证屏幕其他位置不会出现敏感信息。停止无法撤回已经到达外部服务的数据。

6. 空闲时的点击不影响监听。转写或执行中的人工接管立即取消当前任务并释放输入，丢弃过期结果，保留麦克风。主框架离开可信页面时立即结束会话。原主框架携带当前会话 ID 在卸载时仍可撤销，不能利用这条撤销路径开始新任务。安装或环境确认只接收中断和关闭口令，确认结束后清除旧音频，继续监听新指令。
7. Windows 通过 UI Automation 核验窗口、控件和密码状态，依赖 `comtypes` 和 `pywin32`。应用查找和启动分离，慢查询结束后复核停止状态及窗口。配置 macOS 专用应用排除项时拒绝截屏。两端输入时均逐事件核对目标，始终允许松键。多屏下键盘输入目标须完整位于本轮观测的显示器内。
