# jiuwendive voice control and file studio

This local iteration targets the full JiuwenSwarm desktop app on macOS and Windows. Start speaking once and continue with follow-up requests. You can also open the file studio without turning on the microphone.

Set up the engines you need using the instructions below. To take over immediately, click **Stop** on the floating panel or press **Esc** twice. Stopping leaves completed actions in place.

## Try a task

| Goal | What to say | What to check |
| --- | --- | --- |
| Move the system pointer | “Move the mouse to the center of the screen.” Then “Move the mouse right 80 pixels.” | Watch the pointer move. It should stop if the target is outside this display. |
| Target a control | “Move the mouse to the Import button.” | Check the location before asking it to click. |
| Read a screen | “Describe the screen.” | The panel displays an answer from one screen observation. The answer cannot issue input events. |
| Browse | “Open the browser and search for weather in Shanghai.” “Open the second result.” “Bookmark this page.” “Open downloads.” | Wait for each page to respond. Choose a visible heading by title or position. Check where the bookmark is saved. |
| Move through a page | “Scroll down.” “Go to the top.” “Next page.” “Go to page 3.” “What page am I on?” | Scrolling moves the viewport. Pagination changes the search results. Wait for the list to refresh before selecting. |
| Write code | “Open VS Code.” “Create a Python project called Garden.” “Create a Python file named Report.” | Inspect the new files in the workspace. The editor also accepts VSCode and Visual Studio Code. |
| Create a local tool | Outside the editor, say “Make a scoreboard for two teams.” | Inspect the new `Tools/JD-….html` in the workspace before opening it. Each request saves a separate file. |
| Inspect the environment | “Check the Python environment.” | Review the result. Installation and changes to the process path require confirmation. |
| Create a file assistant | “Create a tool to compare contracts.” | Check its name, purpose and suggested questions. Drag files into the library. |
| Ask by voice | “Ask the knowledge base how long I have to file an expense report.” | Read the answer and follow the citations in the open assistant. Sample documents are available. |

jiuwendive checks the front window and uses native controls and positions when available. The visual planner handles other interfaces and may ask for clarification. Application discovery uses the operating system. Support varies with the version, keyboard shortcuts and accessibility information each app provides. Check the actual output in the target application whenever jiuwendive reports that an action was requested.

### Choosing results and moving around a browser

On supported search pages, say “open the first result”, “click the second link”, or “open” followed by a unique title. Counting starts with the top visible heading in the main column. Sponsored headings can count. Sidebars, snippets and offscreen entries are excluded. Scrolling starts a new count. When several titles match, give a longer title or an ordinal. The pointer checks the target before pressing. If the page changes or the heading is covered, the gesture stops.

Use “scroll up”, “scroll down”, “page up”, “page down”, “scroll to the top” or “scroll to the bottom” to move within a document. On search pages with verifiable pagination, try “next page”, “previous page”, “go to page 3” and “what page am I on?”. Say “go back” for browser history. On ordinary pages without recognized search pagination, next and previous move one screen. Page keys pause while a text field has focus.

For a single Chinese search and selection, say “在百度搜索鸿蒙开发文档然后打开第一个”. The second action requires a matching search and a stable heading. For a distant page without a visible button, the browser may resubmit the same terms and numeric offset to the original search site. Additional search filters may be lost. Search sites can limit the number of available pages.

### Recognizing application names

macOS can use localized names in installed application bundles. Windows uses registered applications and eligible shortcuts. Names need to resolve to a unique target. Try the full product name in case of ambiguity. For example, “打开鸿蒙开发工具” and “打开安卓开发工具” can open DevEco Studio and Android Studio respectively.

If the local Qwen3-ASR files described below are available, point `JIUWENDIVE_APP_ASR_DIR` to their directory to enable a second local model. For a single unresolved app name, the second reading must confirm the original verb and the complete registered name. If the first syllables of “打开浏览器” are unclear, both models must independently confirm the launch request and Qwen3-ASR must hear the full phrase. A disagreement prompts a retry. Clear browser launches skip the second model. A second reading cannot add file paths, installation arguments or other actions. The first use adds model loading time. Unset this variable to disable the second model.

## Development and approval

Local pages can implement calculators, timers, lists, counters and other offline utilities. Generation does not execute their scripts. For native apps, backends and network services, specify an editor and technology stack. Browser data can disappear when private sessions end or site data is cleared.

- The default development workspace is `JiuwenDive` under the current home directory. Set `JIUWENDIVE_WORKSPACE` to a local directory to override it. A trial launcher can supply an isolated workspace and VS Code profile. New files and projects never overwrite an existing target. Review generated code before use.
- The desktop consent prompt has an independent developer option. Enable it to request an extension with a precise publisher ID or to trigger build, run and debug operations in the verified active project. “Install the Python extension” starts a search. Check the publisher and product. Reload the window to review the permission again.
- Environment checks cover Python, Node.js, Java, Git, Go and Rust. Review each proposed change before installation. Complete any OS authentication and installer prompts yourself. Adjustments to the process environment affect subsequent related processes that the app starts.
- A file assistant is saved as a local configuration with document processing steps. Creating it does not install packages, deploy a service or run project code.

## File studio

Click **Open file studio** in the composer. The studio currently uses Chinese labels. Choose **新建智能体** to describe the task, or try **试试示例资料** in the default assistant.

1. Drop files or folders into **资料库**. The engine reads supported versions of PDF, Word, Excel, PowerPoint, OpenDocument, CSV, email, ebooks, source code and text. Some older, protected, oversized or invalid formats only yield metadata. Check any warnings.
2. Ask a question in **对话** and open the references below the answer to inspect the source locations. The library stores excerpts locally and retrieves relevant passages for the local model. Refresh after changing or removing files. Stale sources cannot serve as valid citations once detected.
3. **分析工具** provides duplicate detection, extraction, comparisons, organization and export. Ask for a visible worksheet and a named column to calculate CSV, TSV or XLSX totals. Verify formulas, mixed units and ambiguous headers first. For Excel 97–2003 `.xls` files up to 6 MiB, the reader indexes verifiable visible constants only. Save as XLSX and import it before requesting exact arithmetic.
4. Export Word, Excel, Markdown, plain text, CSV or JSON. The organized archive includes text and a manifest by default. You can explicitly include eligible originals. Files with scripts, macros or unsupported formats may only yield text or metadata. Review the archive before sharing.
5. Enable local OCR explicitly for scans and images. macOS uses Vision. Each source can use OCR on up to eight pages or images. Archives initially show their contents as a listing. Confirm separately to index supported text without executing code inside the archive.
6. Create a meeting assistant or import an audio recording into an existing assistant. Select **待转写** and **本机转写录音**, check the file name and confirm. Ask about a decision or a budget and open a citation to see the time range. Verify critical names and figures against the original.

Each library supports up to 4,000 files and 80,000 passages. The maximum input is 64 MiB per file and 1 GiB per batch. Split large collections by project. Protect the database like the originals. It contains local paths, excerpts, vectors and question history. Removing a source from the library leaves the original file in place.

### Transcribe a local recording

Import and refresh only register the recording. Each confirmation applies to one version of one file in the current assistant. Spoken words in a recording cannot operate the desktop. Refresh and confirm again after replacing the source. Only process recordings you are entitled to use.

- The maximum duration is 30 minutes and the size limit is 64 MiB. The reader supports 16-bit mono or stereo PCM WAV at 8–96 kHz.
- Transcription uses the speech worker's Python interpreter and local Paraformer by default. For optional Qwen3-ASR, set `JIUWENDIVE_RECORDING_MODEL` to an absolute local directory containing `conv_frontend.onnx`, `encoder.int8.onnx`, `decoder.int8.onnx` and `tokenizer/`. This option only affects recordings and requires a sherpa-onnx version with `from_qwen3_asr`.
- To read MP3, M4A, AAC, FLAC, Ogg and Opus, set `JIUWENDIVE_AUDIO_FFMPEG` to the absolute path to a trusted local FFmpeg executable. Format support depends on the build. M4A needs the cache and pipe protocols. Convert unsupported recordings to PCM WAV first. The studio does not automatically install these components.

### Local indexes for each user

The first import builds an index for that assistant under the current OS account. People using the same account share its data. There is no automatic sync across computers. To recreate the assistant elsewhere, import its `.jiuwenagent` template and add local documents. Templates contain settings such as the name and purpose, which may include sensitive information. They exclude library contents, chat history and models.

| OS | Storage |
| --- | --- |
| macOS | `~/Library/Application Support/JiuwenDive/Local/profile/file-tools/<id>/` |
| Windows | `%LOCALAPPDATA%\JiuwenDive\Local\profile\file-tools\<id>\` |

Retrieval combines local keywords with 512-dimensional BGE-small-zh-v1.5 embeddings when available. Keyword search still works without the vector model. In **检索与设置** you can confirm a verified download to `~/.jiuwendive/models/bge-small-zh-v1.5`. Alternatively set `JIUWENDIVE_EMBEDDING_DIR` to an absolute directory containing the matching `tokenizer.json` and `model.onnx`. The download requires a network connection and does not include document content. Rebuild the index after adding the model.

Document Q&A connects to loopback only. Before starting the desktop client, set `OPENSKYDIVE_PROVIDER=openai-compatible:MODEL` and `OPENSKYDIVE_OPENAI_COMPATIBLE_BASE_URL=http://127.0.0.1:PORT/v1`. Provide `OPENAI_COMPATIBLE_API_KEY` if required. If the service is unavailable, you can still retrieve excerpts. Check how the local service handles data. Desktop vision is configured separately. An online vision model may receive screenshots containing visible document text.

### Set up the file engine on a second computer

From the repository root, use 64-bit CPython 3.12 to preview the dependency plan and destination. To install, append `--install` and type `INSTALL` after reviewing the plan. The installer targets `~/.jiuwendive/files-venv` and refuses to overwrite an existing environment. To use another environment set `JIUWENDIVE_FILE_PYTHON` to its absolute interpreter path.

| OS | Preview |
| --- | --- |
| macOS | `python3.12 -I -B scripts/setup_jiuwendive_files.py` |
| Windows PowerShell | `py -3.12 -I -B scripts\setup_jiuwendive_files.py` |

The full plan targets Windows x64 and ARM64, and native Apple silicon on macOS 14 or later. For Intel Macs and other compatible Macs on macOS 13 or later, add `--keyword-only` to omit vector dependencies. The file engine is separate from the desktop worker described below.

## Start desktop control

In the full JiuwenSwarm desktop app, click **Open jiuwendive** next to the microphone. Review the desktop access prompt before starting. After accepting, you can stop and restart from that button in the same document. Reloading the window requires a new confirmation.

![The jiuwendive button in the desktop composer](../images/jiuwendive-open.png)

## Try a short session

Set up the worker and models below first. Close sensitive windows and silence notifications. Each turn starts on the display under the pointer by default. Keep the target app and pointer together, or set `display = 1` above `[base_urls]` in the TOML file to select the primary display. Once the floating panel says **Listening**, try each of these in turn.

Try “打开浏览器” first. The panel marks a partial transcript with an ellipsis and waits for the utterance to finish. The standalone short form “打开浏览” also brings the default browser forward. If it already has focus, the panel reports that status. When asked to repeat, simply say the command again.

1. “Open the browser and search for weather in Shanghai.” Check that the browser comes forward and shows results.
2. “Change that city to Hangzhou and search again.” Keep the same session open. You do not have to pick a window.
3. “Cancel.” Check that the action stops and the panel stays visible. Click elsewhere, switch apps or minimize the chat window.
4. “Move the mouse to the center of the screen.” Watch the system pointer move without restarting the session.
5. “Stop listening.” Check that the panel disappears and the microphone turns off.

A manual click or keystroke during an action interrupts that action. If the assistant mishears you, say “Cancel” or “Pause.” After a missed command, a missing target or a recoverable transcription error, wait for **Listening** and speak again. Failed actions are never replayed automatically. Confirm installation and environment changes on screen. Voice commands cannot approve them.

![The floating panel showing a voice command in progress](../images/jiuwendive-active.png)

Click **Stop** in the panel or press **Esc** twice for immediate takeover. Speech recognition may be delayed or inaccurate. Use the keyboard in an emergency. If the app cannot verify an action, check the screen before retrying. Stopping does not undo an action already performed.

If the model tries to type the same text twice in the same field, the second attempt is blocked. The session can recheck the screen and focus once before planning the next step.

## Install the isolated worker

Use the full Electron app. The button is hidden on Linux, in ordinary web browsers and in frontend-only previews. You need Git and Python 3.11 or newer. The examples use Python 3.12. The app looks up a separate virtual environment in your home directory. It does not install software or grant itself OS permissions.

macOS terminal

```sh
python3.12 -m venv "$HOME/.jiuwendive/venv"
"$HOME/.jiuwendive/venv/bin/python" -m pip install "git+https://github.com/Anil-matcha/open-skydive.git@6bfd3c241493bc6109068fadbc0887607bf60f04"
```

Windows PowerShell

```powershell
py -3.12 -m venv "$HOME\.jiuwendive\venv"
& "$HOME\.jiuwendive\venv\Scripts\python.exe" -m pip install "git+https://github.com/Anil-matcha/open-skydive.git@6bfd3c241493bc6109068fadbc0887607bf60f04"
& "$HOME\.jiuwendive\venv\Scripts\python.exe" -m pip install "comtypes==1.5.1"
```

If you already have a suitable environment, set `JIUWENDIVE_PYTHON` to its **absolute interpreter path**. The worker uses [Open Skydive v0.1.5](https://github.com/Anil-matcha/open-skydive/tree/6bfd3c241493bc6109068fadbc0887607bf60f04) under the [MIT license from the Freefall and Open Skydive contributors](https://github.com/Anil-matcha/open-skydive/blob/6bfd3c241493bc6109068fadbc0887607bf60f04/LICENSE). The upstream Python package, settings path and environment variables keep their original names. The worker rejects incompatible versions.

## Configure vision and speech

Set an image-capable provider in `.config/openskydive/config.toml` in your home directory. Preserve unrelated settings if the file already exists. This example assumes a local Chat Completions endpoint with vision support. Replace the model name and port with your own.

```toml
provider = "openai-compatible:my-vision-model"
decider = "local"
stt_language = "en"
coordinate_space = "norm1000"
max_turns = 12

[base_urls]
openai-compatible = "http://127.0.0.1:8000/v1"
```

Match `coordinate_space` to the model, using `pixels` or `auto` when appropriate. `OPENSKYDIVE_PROVIDER` and `OPENSKYDIVE_OPENAI_COMPATIBLE_BASE_URL` override the file. For remote services, use HTTPS and the provider's API key environment variable. The worker requires an explicit vision provider. The chat model does not automatically receive screenshots.

Choose a speech recognition route.

- **Task transcription**. Configure and enable task transcription under **Settings → Voice**. The JiuwenSwarm gateway forwards each utterance to your configured service.
- **Local streaming**. The pinned packages below require Python 3.12 or later. Extract the [Sherpa bilingual streaming Paraformer model](https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-streaming-paraformer-bilingual-zh-en.tar.bz2). Place `tokens.txt`, `encoder.int8.onnx` and `decoder.int8.onnx` directly in `.jiuwendive/asr/` in your home directory. Alternatively set `JIUWENDIVE_ASR_DIR` to the directory containing those files. This route takes precedence. If the local model fails to load, the session stops without forwarding the audio to the gateway.

For local streaming, install the following packages in the worker environment.

macOS

```sh
"$HOME/.jiuwendive/venv/bin/python" -m pip install "sherpa-onnx==2.0.4" "numpy==2.6.0"
```

Windows PowerShell

```powershell
& "$HOME\.jiuwendive\venv\Scripts\python.exe" -m pip install "sherpa-onnx==2.0.4" "numpy==2.6.0"
```

Quit the desktop app completely and relaunch it in an environment that can see these settings. `decider = "local"` selects local risk assessment only. To keep audio and screenshots on the computer, configure local speech recognition, vision and risk assessment together.

## Scope and privacy

- On Windows use the same regular desktop session for JiuwenSwarm and the target app. Enable microphone access for desktop apps. The worker checks Windows UI Automation for focus and password fields. It stops if it cannot verify the target. Windows cannot apply Mac exclusions. If `exclude_bundle_ids` is set, the worker refuses to capture on Windows.
- macOS requires microphone, screen recording, accessibility and input monitoring permissions. Verify which desktop app and Python process are requesting them. To exclude a Mac application add `exclude_bundle_ids = ["com.example.Private"]` before the `[base_urls]` table, using its actual bundle ID. The worker requires ScreenCaptureKit for exclusions and stops if it cannot filter the screen.
- Each task uses the active display. Opening and interacting with an application depends on the OS, accessibility support and vision model. Close sensitive windows and keep passwords and one-time codes off the display. Stay with your computer during operation.
- Nearby speech can trigger actions. Screenshots, transcripts and recent task context may be sent to your configured models. Check retention policies for any remote service. Stopping cannot recall a request already sent.
- Say “Stop listening,” “Close” or “Stop” as a standalone command, click **Stop** or press **Esc** twice to end listening. The session stays active when you switch between trusted chat views in the same window. Locking the screen, putting the machine to sleep, switching system users, closing or reloading the window, leaving trusted chat views or losing the microphone or worker permanently ends the session. Click the button again when ready.
