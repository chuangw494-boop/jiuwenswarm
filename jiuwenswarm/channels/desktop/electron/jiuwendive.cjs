// One opt-in desktop session owns one child. No listening port, shell or renderer-supplied executable.
const { spawn } = require('node:child_process');
const { existsSync, lstatSync, realpathSync } = require('node:fs');
const os = require('node:os');
const path = require('node:path');

// Finder/Explorer launches need not inherit interactive-shell variables.
// Pin the choice for this process so a missing local model cannot send audio to a remote service.
const defaultSpeechDir = path.join(os.homedir(), '.jiuwendive', 'asr');
const speechDir = process.env.JIUWENDIVE_ASR_DIR || (existsSync(defaultSpeechDir) ? defaultSpeechDir : '');

const START_RESULTS = new Set(['ready', 'streaming', 'offline', 'model', 'speechModel', 'permissions']);
const COMMAND_RESULTS = new Set(['done', 'superseded', 'voiceStop', 'blocked', 'interrupted', 'uncertain']);

function isFeedback(result) {
  if (!result || typeof result !== 'object' || Object.keys(result).length !== 1) return false;
  const value = result.question ?? result.notice;
  return typeof value === 'string' && value.trim().length > 0 && value.length <= 500;
}

function isHandoff(value) {
  if (!value || typeof value !== 'object' || Object.keys(value).length !== 1) return false;
  if (typeof value.artifact === 'string') return /^JD-[0-9a-f]{16}\.html$/.test(value.artifact);
  if (typeof value.studio === 'string') return value.studio.length <= 600 && !/[\x00-\x1f]/.test(value.studio);
  if (typeof value.study === 'string') {
    return value.study.trim().length > 0 && value.study.length <= 600 && !/[\x00-\x1f]/.test(value.study);
  }
  return ['python', 'node', 'java', 'git', 'go', 'rust'].includes(value.setup);
}

function showTool(name, reveal, zh) {
  // Reveal only the file the host just created. Never execute generated HTML
  // or accept an arbitrary path, URL or opener from either IPC endpoint.
  const root = process.env.JIUWENDIVE_WORKSPACE || path.join(os.homedir(), 'JiuwenDive');
  try {
    if (!path.isAbsolute(root) || /^[/\\]{2}/.test(root) || lstatSync(root).isSymbolicLink()) return 'uncertain';
    const directory = path.join(realpathSync(root), 'Tools');
    const folder = lstatSync(directory);
    if (!folder.isDirectory() || folder.isSymbolicLink() || path.relative(directory, realpathSync(directory))) {
      return 'uncertain';
    }
    const target = path.join(directory, name);
    const file = lstatSync(target);
    if (!file.isFile() || file.nlink !== 1 || !file.size || file.size > 524288 ||
        file.isSymbolicLink() || path.relative(target, realpathSync(target))) return 'uncertain';
    if (reveal) reveal(target);
    else require('electron').shell.showItemInFolder(target);
  } catch {
    return { notice: zh ? '请在工作区的 Tools 目录检查新文件' : 'Check the Tools folder in your workspace.' };
  }
  return { notice: zh ? '已生成 Tools/' + name + '，请检查后打开' : 'Created Tools/' + name + '. Review before opening.' };
}

function openWorker(interrupt, launch = spawn, editorActions = false, overrides = {}, onTakeover = () => {}) {
  const python = process.env.JIUWENDIVE_PYTHON || path.join(
    os.homedir(), '.jiuwendive', 'venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python',
  );
  if (!path.isAbsolute(python)) throw new Error('Expected an absolute Python executable path');
  const child = launch(python, ['-I', '-u', path.join(__dirname, 'jiuwendive_worker.py')], {
    cwd: __dirname, windowsHide: true, shell: false, stdio: ['pipe', 'pipe', 'ignore'],
    env: {
      ...process.env,
      ...(overrides.PATH ? { PATH: overrides.PATH } : {}),
      ...(overrides.JAVA_HOME ? { JAVA_HOME: overrides.JAVA_HOME } : {}),
      JIUWENDIVE_ASR_DIR: speechDir,
      // The native consent dialog owns this bit, never a renderer or an inherited environment variable.
      JIUWENDIVE_EDITOR_ACTIONS: editorActions === true ? '1' : '0',
    },
  });
  let pending;
  let closing = false;
  let speechActive;
  let voiceStopped = false;
  let failed = false;
  let exited = false;
  let buffer = '';
  let stopping;

  function finish(result) {
    if (!pending) return;
    clearTimeout(pending.timer);
    pending.resolve(result);
    pending = null;
  }
  function wait(results, fallback, timeout) {
    const { promise, resolve } = Promise.withResolvers();
    pending = { results, fallback, resolve, promise, timer: setTimeout(disconnected, timeout) };
    return promise;
  }
  function disconnected() {
    // An unpaired or late message can never belong to the next utterance.
    if (failed || closing || voiceStopped) return;
    failed = true;
    const starting = pending?.results === START_RESULTS;
    if (pending) finish(pending.fallback);
    if (!starting) interrupt();
  }
  const ready = wait(START_RESULTS, 'offline', 30_000);
  const closed = new Promise(resolve => {
    child.once('close', () => {
      exited = true;
      disconnected();
      resolve();
    });
  });
  child.on('error', disconnected);
  child.stdin.on('error', disconnected);
  child.stdout.on('error', disconnected);
  child.stdout.setEncoding('utf8');
  child.stdout.on('data', chunk => {
    if (closing || failed || voiceStopped) return;
    buffer += chunk;
    // A manual takeover can be coalesced with a response or span two reads.
    // It is a signal, never an acknowledgement of the pending request.
    let end;
    while ((end = buffer.indexOf('\n')) !== -1) {
      if (end > 16_384) return disconnected();
      const result = buffer.slice(0, end).trimEnd();
      buffer = buffer.slice(end + 1);
      if (result === '{"takeover":true}') onTakeover();
      else receive(result);
      if (closing || failed || voiceStopped) return;
    }
    if (buffer.length > 16_384) disconnected();
  });

  function receive(result) {
    if (pending?.results === 'audio') {
      try {
        const { heard } = JSON.parse(result);
        if (heard === null) return finish(null);
        if (typeof heard === 'string' && heard.length <= 2000) return finish(heard);
      } catch {
        // A malformed result must never become an instruction.
      }
      return disconnected();
    }
    if (pending?.results === COMMAND_RESULTS && result.startsWith('{')) {
      try {
        const message = JSON.parse(result);
        if (isFeedback(message) || isHandoff(message)) return finish(message);
      } catch {
        // Treat invalid replies as an uncertain outcome, never retry.
      }
      return disconnected();
    }
    if (!pending || !pending.results.has(result)) return disconnected();
    // Close input before resolving. The child can still be releasing native resources.
    if (result === 'voiceStop') voiceStopped = true;
    finish(result);
  }

  return {
    ready,
    listen(active = false) {
      if (speechActive === active || closing || failed || voiceStopped || exited) return;
      speechActive = active;
      child.stdin.write(JSON.stringify({ listening: true, active }) + '\n');
    },
    pause() {
      if (closing || exited || pending?.results !== COMMAND_RESULTS || pending.paused) return;
      pending.paused = true;
      clearTimeout(pending.timer);
      pending.timer = setTimeout(disconnected, 3000);
      child.stdin.write('null\n');
    },
    async resetAudio() {
      // A partial may still be decoding. Drain it before discarding the stream.
      if (pending) await pending.promise;
      if (closing || failed || voiceStopped || exited || pending) return false;
      const result = wait(new Set(['audioReset']), null, 5000);
      child.stdin.write('{"resetAudio":true}\n');
      return (await result) === 'audioReset';
    },
    audio(pcm, final) {
      if (closing || failed || voiceStopped || exited || pending) return Promise.resolve(null);
      const result = wait('audio', null, 5000);
      const audio = Buffer.from(pcm.buffer, pcm.byteOffset, pcm.byteLength).toString('base64');
      child.stdin.write(JSON.stringify({ audio, final }) + '\n');
      return result;
    },
    run(text, stopOnly = false) {
      if (closing || failed || voiceStopped || exited || pending) return Promise.resolve('interrupted');
      const result = wait(COMMAND_RESULTS, 'uncertain', 5 * 60_000);
      child.stdin.write(JSON.stringify(stopOnly ? { stopOnly: text } : text) + '\n');
      return result;
    },
    stop() {
      if (stopping) return stopping;
      closing = true;
      finish(pending?.results === 'audio' ? null : 'interrupted');
      if (exited) return Promise.resolve('stopped');
      child.stdin.end(); // EOF cancels inference and releases held keys.
      let forced = false;
      const force = setTimeout(() => {
        forced = true;
        child.kill('SIGKILL');
      }, 3000);
      stopping = closed.then(() => {
        clearTimeout(force);
        return forced ? 'uncertain' : 'stopped';
      });
      return stopping;
    },
  };
}

function permissionPrompt(locale, signal) {
  const zh = locale.toLowerCase().startsWith('zh');
  return {
    type: 'question',
    title: 'jiuwendive',
    message: zh ? '允许 jiuwendive 用语音控制整台电脑吗？' : 'Allow jiuwendive to control this desktop by voice?',
    detail: zh
      ? '切换应用或最小化主窗口后会继续监听，附近的人也可能触发操作。语音交给本地模型或已配置的转写服务。屏幕截图会交给视觉模型和审核模型。jiuwendive 可以跨应用点击、输入和搜索，并按要求在工作区新建文件、工具和项目。\n\n手动接管只取消当前操作。说“关闭监听”、点击停止或连按两次 Esc 即可结束。刷新窗口后会重新询问。'
      : 'Listening continues when switching apps or minimizing this window. Nearby speech may trigger actions. The local recognizer or transcription service processes audio. Vision and review models receive screenshots. jiuwendive can click, type and search across apps and create files, tools and projects in your workspace.\n\nTaking over cancels only the current action. Say “stop listening”, click Stop or press Esc twice to end. Reloading requires consent again.',
    buttons: zh ? ['取消', '允许并开启'] : ['Cancel', 'Allow and start'],
    checkboxLabel: zh
      ? '允许安装明确指定发布者和名称的扩展，以及在 VS Code 等开发工具的当前项目中构建、运行和调试代码'
      : 'Allow extension installs by publisher and name, plus build, run and debug in the active IDE project (including VS Code)',
    checkboxChecked: false,
    defaultId: 0,
    cancelId: 0,
    signal,
  };
}

function showPanel({ BrowserWindow, screen, app }, onStop) {
  const { workArea } = screen.getDisplayNearestPoint(screen.getCursorScreenPoint());
  const width = Math.min(348, workArea.width);
  const height = 64;
  const panel = new BrowserWindow({
    show: false, frame: false, focusable: false, skipTaskbar: true, resizable: false, transparent: true,
    width, height, x: workArea.x + Math.round((workArea.width - width) / 2),
    y: workArea.y + workArea.height - height - 24,
    webPreferences: {
      contextIsolation: true, nodeIntegration: false, sandbox: true,
      preload: path.join(__dirname, 'jiuwendive_hud_preload.cjs'),
    },
  });
  const zh = app.getLocale().toLowerCase().startsWith('zh');
  const view = panel.webContents;
  panel.setAlwaysOnTop(true, 'floating');
  if (process.platform === 'darwin') panel.setVisibleOnAllWorkspaces?.(true, {
    visibleOnFullScreen: true, skipTransformProcessType: true,
  });
  panel.setContentProtection(true);
  panel.once('closed', onStop);
  view.setWindowOpenHandler(() => ({ action: 'deny' }));
  view.on('will-navigate', event => event.preventDefault());
  view.ipc.once('jiuwendive:stop', onStop);
  view.once('render-process-gone', onStop);
  view.once('preload-error', onStop);
  function update(phase, detail) {
    if (!panel.isDestroyed()) view.send('jiuwendive:show', zh, phase, detail);
  }
  const markup = `<!doctype html><meta charset="utf-8"><meta http-equiv="Content-Security-Policy"
    content="default-src 'none'; style-src 'unsafe-inline'"><title>jiuwendive</title><body></body>`;
  return {
    ready: panel.loadURL('data:text/html;charset=utf-8,' + encodeURIComponent(markup)),
    update,
    show() {
      if (panel.isDestroyed()) throw new Error('Status panel closed');
      update('starting');
      panel.showInactive();
    },
    close() {
      if (!panel.isDestroyed()) panel.destroy();
    },
  };
}

function registerJiuwenDive(options) {
  const { window, ipcMain, app, dialog, getFrontendUrl, connect = openWorker, display = showPanel } = options;
  const owner = window.webContents;
  let current = null;
  let consent = false;
  let editorActions = false;
  let setup = options.setup;
  let configuring = false;
  let setupRoute = null;
  let generation = 0;
  function revokePending() {
    generation++;
    if (setupRoute) {
      setupRoute = null;
      setup?.abort();
    }
  }
  const ownsFrame = event => !window.isDestroyed() && event.sender === owner &&
    Boolean(event.senderFrame) && event.senderFrame === owner.mainFrame;
  const trustedUrl = url => {
    const origin = getFrontendUrl();
    if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(origin) || !url.startsWith(origin + '/')) return false;
    const { pathname } = new URL(url);
    return /^\/(?:(?:chat|groups)(?:\/[^/]+)?|design\/[^/]+(?:\/[^/]+)?)?\/?$/.test(pathname);
  };
  const trusted = event => ownsFrame(event) && trustedUrl(event.senderFrame.url);

  function stop(session) {
    if (!session || current !== session) return Promise.resolve('stopped');
    if (!session.closing) {
      if (session.reviewing) revokePending();
      session.controller.abort();
      session.running?.controller.abort();
      session.ready = false;
      session.panel?.close();
      session.closing = Promise.resolve(session.worker?.stop() ?? 'stopped').finally(() => {
        if (current === session) current = null;
      });
    }
    return session.closing;
  }

  function interrupt(session) {
    if (!session || current !== session || session.controller.signal.aborted) return;
    if (!owner.isDestroyed()) owner.send('desktop:jiuwendive:interrupted', session.id);
    void stop(session);
  }

  function takeover(session, reason) {
    if (!session.ready || session !== current || owner.isDestroyed()) return;
    session.running?.controller.abort();
    owner.send('desktop:jiuwendive:takeover', session.id, reason);
  }

  function connectWorker(session) {
    const env = setup?.overrides() ?? {};
    session.env = env;
    return connect(() => interrupt(session), undefined, editorActions, env, () => takeover(session, 'interrupted'));
  }

  const reviewHint = () => ({ notice: app.getLocale().toLowerCase().startsWith('zh')
    ? '请手动确认环境设置，期间只响应关闭监听。'
    : 'Review setup manually. Only “stop listening” is available during review.' });

  async function reviewSetup(session, event, request) {
    // Gate all input before the native approval can appear. The child accepts
    // stop-only transcripts until the dialog is gone and old audio is drained.
    const snapshot = generation;
    setupRoute = session.route;
    session.reviewing = true;
    const drained = await session.worker.resetAudio().catch(() => false);
    if (!drained || session !== current || !session.ready || generation !== snapshot ||
        session.running?.controller.signal.aborted || !trusted(event)) {
      session.reviewing = false;
      setupRoute = null;
      if (!drained) interrupt(session);
      return 'interrupted';
    }
    setup ??= require('./jiuwendive_setup.cjs').createSetup({ window, app, dialog });
    configuring = true;
    void Promise.resolve().then(() => {
      if (generation === snapshot && session.ready && trusted(event)) return setup.request(request);
    }).catch(() => {}).finally(async () => {
      configuring = false;
      setupRoute = null;
      if (session.resetting) await session.resetting.catch(() => false);
      if (!session.ready || session !== current) return;
      session.reviewComplete = true;
      takeover(session, 'resumed');
    });
    return reviewHint();
  }

  async function resetDecoder(session) {
    const finishReview = session.reviewComplete;
    const env = setup?.overrides() ?? {};
    if (finishReview && (env.PATH !== session.env.PATH || env.JAVA_HOME !== session.env.JAVA_HOME)) {
      // Only the native setup flow can supply launch overrides. Do not pass
      // environment variables through a renderer or a voice command.
      if (await session.worker.stop() !== 'stopped' || session !== current || !session.ready) return false;
      session.worker = connectWorker(session);
      const result = await session.worker.ready;
      if (!session.ready || result !== (session.streaming ? 'streaming' : 'ready')) return false;
      session.worker.listen(Boolean(session.speechActive));
    } else if (!await session.worker.resetAudio()) {
      return false;
    }
    if (finishReview) {
      session.reviewComplete = false;
      session.reviewing = false;
    }
    return session.ready;
  }

  ipcMain.handle('desktop:jiuwendive:files', async event => {
    if (!trusted(event) || !window.isFocused() || current || configuring || !options.openStudio) return false;
    try {
      await options.openStudio('');
      return true;
    } catch {
      return false;
    }
  });
  ipcMain.handle('desktop:jiuwendive:start', async (event, id) => {
    if (!trusted(event) || !window.isFocused() || typeof id !== 'string' ||
        !/^[a-f0-9-]{36}$/.test(id)) return 'rejected';
    if (current || configuring) return 'busy';
    const route = event.senderFrame.url.split(/[?#]/, 1)[0];
    const session = { id, route, controller: new AbortController(), ready: false };
    current = session;
    const { signal } = session.controller;
    try {
      if (!consent) {
        const { response, checkboxChecked } = await dialog.showMessageBox(window, permissionPrompt(app.getLocale(), signal));
        if (response !== 1 || signal.aborted || !trusted(event)) return 'cancelled';
        editorActions = checkboxChecked === true;
      }
      session.worker = connectWorker(session);
      // Load the isolated, hidden HUD while the worker checks its model and
      // permissions. Neither side can independently show it or start listening.
      session.panel = display(options, () => interrupt(session));
      const cancelled = new Promise(resolve => signal.addEventListener('abort', () => resolve('cancelled'), {
        once: true,
      }));
      const loaded = session.panel.ready.then(() => session.worker.ready);
      // A refused permission or failed model need not wait for the renderer.
      const checked = session.worker.ready.then(status =>
        status === 'ready' || status === 'streaming' ? loaded : status);
      const status = await Promise.race([loaded, checked, cancelled]);
      if (signal.aborted || !trusted(event)) return 'cancelled';
      if (status !== 'ready' && status !== 'streaming') return status;
      session.panel.show?.();
      if (signal.aborted || !trusted(event)) return 'cancelled';
      session.streaming = status === 'streaming';
      session.ready = true;
      consent = true;
      return status;
    } catch {
      return signal.aborted ? 'cancelled' : 'offline';
    } finally {
      if (!session.ready) await stop(session);
    }
  });

  owner.ipc.on('desktop:jiuwendive:status', (event, id, phase, detail) => {
    if (!trusted(event) || !current?.ready || current.id !== id || typeof phase !== 'string' ||
        phase.length > 16 || (detail !== undefined && typeof detail !== 'string')) return;
    if (phase !== 'starting') {
      current.speechActive = ['hearing', 'partial', 'transcribing', 'running', 'question'].includes(phase);
      current.worker.listen(current.speechActive);
    }
    current.panel.update(phase, detail?.slice(0, 500));
  });
  async function pause(event, id) {
    const session = current;
    if (!trusted(event) || !session?.ready || session.id !== id) return false;
    const turn = session.running;
    if (turn) {
      turn.controller.abort();
      if (!turn.studio) session.worker.pause();
      await turn.finished.promise;
    }
    return session.ready && session === current;
  }
  ipcMain.handle('desktop:jiuwendive:pause', pause);
  ipcMain.handle('desktop:jiuwendive:reset-audio', async (event, id) => {
    const session = current;
    if (!trusted(event) || !session?.ready || session.id !== id) return false;
    if (!session.resetting) {
      session.resetting = pause(event, id)
        .then(ok => ok && resetDecoder(session))
        .finally(() => { session.resetting = null; });
    }
    return session.resetting;
  });
  ipcMain.handle('desktop:jiuwendive:audio', (event, id, pcm, final) => {
    const session = current;
    if (!trusted(event) || !session?.ready || !session.streaming || session.id !== id || session.running || session.resetting ||
        !(pcm instanceof Int16Array) || pcm.length > 16_384 || typeof final !== 'boolean') return null;
    return session.worker.audio(pcm, final);
  });
  ipcMain.handle('desktop:jiuwendive:run', async (event, id, text, stopOnly = false) => {
    const session = current;
    if (!trusted(event) || !session?.ready || session.id !== id ||
        typeof text !== 'string' || !text.trim() || text.length > 2000 || typeof stopOnly !== 'boolean') return 'rejected';
    if (session.running || session.resetting) return 'busy';
    const turn = { controller: new AbortController(), finished: Promise.withResolvers() };
    session.running = turn;
    const { signal } = turn.controller;
    let result = 'uncertain';
    try {
      const reviewing = session.reviewing;
      result = await session.worker.run(text.trim(), Boolean(stopOnly || reviewing));
      if (reviewing && result !== 'voiceStop') {
        // Never allow a spoken response or a stale handoff to approve setup.
        return stopOnly ? 'superseded' : reviewHint();
      }
      if (isHandoff(result)) {
        if (session !== current || session.controller.signal.aborted || stopOnly || !trusted(event)) return 'interrupted';
        if (signal.aborted) {
          result = 'superseded';
          return result;
        }
        if (typeof result.artifact === 'string') {
          result = showTool(result.artifact, options.revealTool, app.getLocale().toLowerCase().startsWith('zh'));
        } else if (typeof result.studio === 'string' || typeof result.study === 'string') {
          const request = result.study ?? result.studio;
          if ((!options.openVoiceStudio && !options.openStudio) || (request && request !== text.trim())) return 'rejected';
          // The desktop worker is idle now. Release audio on interruption even
          // if the independent document engine still needs time to unwind.
          turn.studio = true;
          const cancelled = new Promise(resolve => signal.addEventListener('abort', resolve, { once: true }));
          const task = options.openVoiceStudio
            ? options.openVoiceStudio(result.studio || '', result.study || '', signal)
            : result.study ? options.openStudio('', result.study) : options.openStudio(result.studio);
          await Promise.race([task, cancelled]);
          if (signal.aborted) {
            result = 'superseded';
            return result;
          }
          const zh = app.getLocale().toLowerCase().startsWith('zh');
          result = { notice: result.study
            ? (zh ? '已在本机知识库查询，结果见工作台' : 'See your local answer in File studio')
            : (zh ? '已打开文件智能体工作台' : 'File studio opened') };
        } else {
          result = await reviewSetup(session, event, result.setup);
        }
      }
    } catch (error) {
      // Never retry a command after a transport failure. It may already have executed.
      if (turn.studio && signal.aborted) result = 'superseded';
      else if (turn.studio && error?.code === 'STUDIO_BUSY') {
        result = { notice: app.getLocale().toLowerCase().startsWith('zh')
          ? '工作台正在处理其他任务，请稍后再试' : 'File studio is busy. Try again shortly.' };
      } else result = 'uncertain';
    } finally {
      if (session.running === turn) session.running = null;
      turn.finished.resolve();
      if (result === 'voiceStop' && await stop(session) === 'uncertain') result = 'uncertain';
    }
    return result;
  });
  // A component can unmount after pushState has already changed the route.
  // The owning frame must still be able to revoke its session in that gap.
  ipcMain.handle('desktop:jiuwendive:stop', (event, id) =>
    ownsFrame(event) && current?.id === id ? stop(current) : 'stopped');

  // The non-focusable HUD remains the stop control while another app owns
  // the foreground. Losing the main window's focus is ordinary desktop use.
  const background = () => {
    if (setupRoute) revokePending();
  };
  window.on('hide', () => { if (!window.isVisible()) background(); });
  window.on('close', () => { revokePending(); interrupt(current); });
  window.on('minimize', background);
  const hidden = () => { revokePending(); interrupt(current); };
  app.on('did-hide', background);
  window.on('unresponsive', hidden);
  const sleepEvents = ['lock-screen', 'suspend', 'user-did-resign-active'];
  for (const name of sleepEvents) options.powerMonitor?.on(name, hidden);
  function reset() {
    revokePending();
    consent = false;
    editorActions = false;
    void stop(current);
  }
  owner.on('render-process-gone', reset);
  owner.on('did-start-navigation', (event, _url, inPlace, mainFrame) => {
    if ((event.isMainFrame ?? mainFrame) && !(event.isSameDocument ?? inPlace)) reset();
  });
  owner.on('did-navigate-in-page', (_event, url, mainFrame) => {
    if (mainFrame && setupRoute && url.split(/[?#]/, 1)[0] !== setupRoute) revokePending();
    if (!mainFrame || !current || url.split(/[?#]/, 1)[0] === current.route) return;
    if (current.ready && trustedUrl(url)) {
      current.route = url.split(/[?#]/, 1)[0];
    } else interrupt(current);
  });
  owner.on('destroyed', () => {
    revokePending();
    app.removeListener('did-hide', background);
    for (const name of sleepEvents) options.powerMonitor?.removeListener(name, hidden);
    void stop(current);
  });
  return () => { revokePending(); return stop(current); };
}

module.exports = { registerJiuwenDive, openWorker, hasLocalSpeech: Boolean(speechDir) };
