// Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

// A trusted local document can request specific operations, never a shell,
// model address, arbitrary import path, file URL navigation or permission override.
const { spawn } = require('node:child_process');
const { promises: fs, constants: fsConstants, existsSync } = require('node:fs');
const { pathToFileURL } = require('node:url');
const os = require('node:os');
const path = require('node:path');

const page = path.join(__dirname, 'studio', 'index.html');
const channel = 'jiuwendive:files';
const officeFormats = new Set(['docx', 'xlsx']);
const formats = new Set(['md', 'txt', 'json', 'csv', ...officeFormats]);
const methods = new Set([
  'indexArchive', 'indexRecording',
  'state', 'create', 'rename', 'select', 'ask', 'analyze', 'preview', 'refresh', 'example', 'reindex', 'remove',
]);
const disconnected = '文件引擎未就绪，请检查本地 Python、Pillow 和 lxml，然后重新打开工作台';
const busy = '已有任务正在处理，请等待完成或取消后重试';
const MAX_RESPONSE = 16 * 1024 * 1024;

function engineEnvironment(source = process.env) {
  const inherited = new Set([
    'HOME', 'LANG', 'LC_ALL', 'PATH', 'TMP', 'TEMP', 'TMPDIR', 'USERPROFILE', 'LOCALAPPDATA', 'APPDATA',
    'SYSTEMROOT', 'WINDIR', 'SYSTEMDRIVE', 'PROGRAMFILES', 'PROGRAMFILES(X86)', 'PROGRAMW6432',
    'JIUWENDIVE_EMBEDDING_DIR', 'JIUWENDIVE_PYTHON', 'JIUWENDIVE_STUDIO_START',
    'JIUWENDIVE_ASR_DIR', 'JIUWENDIVE_AUDIO_FFMPEG', 'JIUWENDIVE_RECORDING_MODEL',
  ]);
  const env = {};
  for (const [name, value] of Object.entries(source)) {
    const key = process.platform === 'win32' ? name.toUpperCase() : name;
    if (inherited.has(key)) env[key] = value;
  }
  const address = source.OPENSKYDIVE_OPENAI_COMPATIBLE_BASE_URL;
  const local = typeof address === 'string' &&
    /^http:\/\/(?:127\.0\.0\.1|\[::1\]):([1-9]\d{0,4})(?:\/v1)?\/?$/.exec(address);
  if (local && Number(local[1]) <= 65535) {
    env.OPENSKYDIVE_OPENAI_COMPATIBLE_BASE_URL = address;
    env.OPENSKYDIVE_PROVIDER = source.OPENSKYDIVE_PROVIDER || '';
    env.OPENAI_COMPATIBLE_API_KEY = source.OPENAI_COMPATIBLE_API_KEY || '';
  }
  return { ...env, TOKENIZERS_PARALLELISM: 'false', NO_PROXY: '127.0.0.1,localhost,::1' };
}

function filePython() {
  const binary = process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python';
  const fileEnv = path.join(os.homedir(), '.jiuwendive', 'files-venv', binary);
  const fallback = process.env.JIUWENDIVE_PYTHON || path.join(os.homedir(), '.jiuwendive', 'venv', binary);
  const py = process.env.JIUWENDIVE_FILE_PYTHON || (existsSync(fileEnv) ? fileEnv : fallback);
  if (!path.isAbsolute(py) || /^[/\\]{2}/.test(py)) throw new Error(disconnected);
  return py;
}

function startEngine({ progress, selected = '', launch = spawn } = {}) {
  if (typeof selected !== 'string' || (selected && !/^[a-f0-9]{32}$/.test(selected))) throw new Error('工具标识不正确');
  const argv = ['-I', '-B', '-u', path.join(__dirname, 'jiuwendive_studio.py')];
  if (selected) argv.push('--agent', selected);
  const child = launch(filePython(), argv, {
    cwd: __dirname, windowsHide: true, shell: false, stdio: ['pipe', 'pipe', 'ignore'], env: engineEnvironment(),
  });
  let serial = 0;
  let pending;
  let ended = false;
  let buffer = '';
  let force;
  const exited = new Promise(resolve => {
    child.once('close', () => {
      clearTimeout(force);
      end();
      resolve();
    });
  });

  function finish(result, error) {
    if (!pending) return;
    clearTimeout(pending.timer);
    clearTimeout(pending.grace);
    if (error) pending.reject(new Error(error));
    else pending.resolve(result);
    pending = undefined;
  }
  function end() {
    ended = true;
    finish(null, disconnected);
  }
  function stop() {
    if (!ended) {
      end();
      child.stdin.end();
      force = setTimeout(() => child.kill('SIGKILL'), 3500);
      force.unref?.();
    }
    return exited;
  }
  function cancel() {
    if (ended || !pending) return false;
    if (!pending.grace) {
      child.stdin.write(JSON.stringify({ id: pending.id, cancel: true }) + '\n');
      pending.grace = setTimeout(() => {
        finish(null, '任务已中止，请重新打开工作台');
        void stop();
      }, 6500);
    }
    return true;
  }
  for (const stream of [child, child.stdout, child.stdin]) stream.on('error', () => void stop());
  child.stdout.setEncoding('utf8');
  child.stdout.on('data', block => {
    if (ended) return;
    buffer += block;
    if (buffer.length > MAX_RESPONSE) return void stop();
    try {
      let index;
      while ((index = buffer.indexOf('\n')) >= 0) {
        const frame = JSON.parse(buffer.slice(0, index));
        buffer = buffer.slice(index + 1);
        if (!pending || !frame || frame.id !== pending.id || Object.keys(frame).length !== 2) return void stop();
        if (frame.progress && typeof frame.progress.stage === 'string') {
          progress?.(frame.progress);
        } else if (typeof frame.error === 'string' && frame.error) {
          finish(null, frame.error.slice(0, 300));
        } else if (Object.hasOwn(frame, 'result')) {
          finish(frame.result);
        } else return void stop();
      }
    } catch {
      void stop();
    }
  });
  function request(method, args = {}) {
    if (ended) return Promise.reject(new Error(disconnected));
    if (pending) return Promise.reject(new Error(busy));
    const id = ++serial;
    const line = JSON.stringify({ id, method, args }) + '\n';
    if (Buffer.byteLength(line) > 2097152) return Promise.reject(new Error('请求过大，请分批导入'));
    return new Promise((resolve, reject) => {
      pending = { id, resolve, reject, timer: setTimeout(cancel, 45 * 60 * 1000) };
      child.stdin.write(line);
    });
  }
  return { request, cancel, stop };
}

function localFilename(value) {
  return typeof value === 'string' && path.isAbsolute(value) && !/^[/\\]{2}/.test(value) &&
    !value.includes('\0') && value.length <= 8192;
}

async function readTemplate(file) {
  if (!localFilename(file) || path.extname(file).toLowerCase() !== '.jiuwenagent') throw new Error('请选择助手模板');
  const info = await fs.lstat(file);
  if (!info.isFile() || info.nlink !== 1 || info.size > 16384) throw new Error('模板无效或超过 16 KB');
  const input = await fs.open(file, fsConstants.O_RDONLY | (fsConstants.O_NOFOLLOW || 0));
  try {
    const current = await input.stat();
    if (current.dev !== info.dev || current.ino !== info.ino || !current.isFile()) throw new Error('模板已变化');
    const block = Buffer.alloc(16385);
    const { bytesRead } = await input.read(block, 0, block.length, 0);
    if (bytesRead !== info.size || bytesRead > 16384) throw new Error('模板内容已变化');
    return block.toString('utf8', 0, bytesRead);
  } finally {
    await input.close();
  }
}

function exportContent(ext, result) {
  const invalid = '无法验证导出内容，请重试';
  if (!officeFormats.has(ext)) {
    if (typeof result !== 'string') throw new Error(invalid);
    return result;
  }
  // Only the trusted document engine can supply bytes. Never take content or a target path from the renderer.
  if (result?.format !== ext || typeof result.base64 !== 'string' || result.base64.length > 6 * 1024 * 1024) {
    throw new Error(invalid);
  }
  const bytes = Buffer.from(result.base64, 'base64');
  if (bytes.length < 22 || bytes.length > 4 * 1024 * 1024 || bytes.readUInt32LE(0) !== 0x04034b50 ||
      bytes.toString('base64') !== result.base64) throw new Error(invalid);
  return bytes;
}

async function exportFile({ view, engine, dialog, alive }, method, args) {
  const template = method === 'exportTemplate';
  const bundle = method === 'exportBundle';
  const ext = template ? 'jiuwenagent' : bundle ? 'zip' : args.format;
  if (!template && !bundle && !formats.has(ext)) throw new Error('请选择支持的导出格式');
  if (bundle && (!Array.isArray(args.ids) || args.ids.length > 4000 ||
      args.ids.some(id => typeof id !== 'string' || !/^[0-9a-f]{32}$/.test(id)))) throw new Error('请重新选择资料');
  if (bundle && args.originals !== undefined && typeof args.originals !== 'boolean') throw new Error('请重新选择是否附带原件');
  const title = template ? '文件助手模板' : bundle ? '资料整理包' : '文件分析结果';
  const { canceled, filePath } = await dialog.showSaveDialog(view, {
    title: '导出' + title + (bundle && args.originals ? '（含原件副本）' : ''), defaultPath: title + '.' + ext,
    filters: [{ name: title, extensions: [ext] }], properties: ['createDirectory', 'showOverwriteConfirmation'],
  });
  if (canceled || !filePath || !alive()) return null;
  if (!localFilename(filePath) || path.extname(filePath).toLowerCase() !== '.' + ext) {
    throw new Error('请选择本地文件夹，保留 .' + ext + ' 后缀');
  }
  if (bundle) return engine.request(method, { ids: args.ids, target: filePath, originals: args.originals === true });
  const result = await engine.request(method, template ? {} : { resultId: args.resultId, format: ext });
  if (!alive()) return null;
  const content = exportContent(ext, result);
  try {
    await fs.writeFile(filePath, content, { flag: 'wx', mode: 0o600 });
    return path.basename(filePath);
  } catch (error) {
    if (error.code === 'EEXIST') throw new Error('同名文件已存在，为保留原件，请换一个文件名');
    throw new Error('未能导出，请检查文件夹权限和可用空间');
  }
}

async function dispatch(host, method, args) {
  const { view, engine, dialog, shell, alive } = host;
  if (!args || typeof args !== 'object' || Array.isArray(args)) throw new Error('操作参数无效');
  if (methods.has(method)) return engine.request(method, args);
  if (method === 'reveal' || method === 'revealAgent') {
    const file = await engine.request(method, args);
    if (!alive() || !localFilename(file)) return false;
    if (method === 'revealAgent') {
      if (!(await fs.lstat(file)).isDirectory() || !alive()) return false;
      return !(await shell.openPath(file));
    }
    shell.showItemInFolder(file);
    return true;
  }
  if (['exportTemplate', 'exportBundle', 'exportResult'].includes(method)) return exportFile(host, method, args);
  if (method === 'importTemplate') {
    const choice = await dialog.showOpenDialog(view, {
      title: '导入助手模板', properties: ['openFile', 'noResolveAliases'],
      filters: [{ name: '文件助手模板', extensions: ['jiuwenagent'] }],
    });
    if (choice.canceled || !choice.filePaths.length || !alive()) return null;
    const content = await readTemplate(choice.filePaths[0]);
    return alive() ? engine.request(method, { content }) : null;
  }
  if (method === 'pick' || method === 'drop') {
    let paths = args.paths;
    if (method === 'pick') {
      const choice = await dialog.showOpenDialog(view, {
        title: args.folder ? '选择资料文件夹' : '选择本机文件',
        properties: [args.folder ? 'openDirectory' : 'openFile', 'multiSelections', 'noResolveAliases'],
      });
      if (choice.canceled || !choice.filePaths.length || !alive()) return null;
      paths = choice.filePaths;
    }
    if (!Array.isArray(paths) || !paths.length || paths.length > 4000 || !paths.every(localFilename)) {
      throw new Error('请选择本机资料，一次不超过 4000 项');
    }
    return engine.request('import', { paths, ocr: args.ocr === true });
  }
  if (method === 'downloadModel') {
    const { response } = await dialog.showMessageBox(view, {
      type: 'question', message: '下载本机向量检索模型？',
      detail: '将从 Hugging Face 下载约 95 MB 的 BGE-small-zh-v1.5 和分词器，校验后保存在当前用户的 .jiuwendive/models 下。不会上传文件或提问。',
      buttons: ['取消', '下载并建立索引'], defaultId: 0, cancelId: 0, noLink: true,
    });
    if (response !== 1 || !alive()) return null;
    return engine.request('downloadModel');
  }
  throw new Error('此操作不可用');
}

function createStudio(options) {
  const { BrowserWindow, dialog, shell, powerMonitor, start = startEngine } = options;
  let active;
  function connect(view, firstTask) {
    const owner = view.webContents;
    const alive = () => active?.view === view && !view.isDestroyed() && !owner.isDestroyed();
    let busyNow;
    const engine = start({
      selected: options.selected || '',
      progress: data => {
        if (alive() && !busyNow?.signal?.aborted) owner.send(channel + '-progress', data);
      },
    });
    const host = { view, engine, dialog, shell, alive };
    let queued = firstTask;
    // Only a voice request holding the engine owns its cancellation handle.
    // Another utterance can wait for that request to drain, never for a manual job.
    function acquire(task) {
      const finished = Promise.withResolvers();
      const lease = { signal: task?.signal, done: finished.promise };
      busyNow = lease;
      const cancel = () => { if (busyNow === lease) engine.cancel(); };
      lease.signal?.addEventListener('abort', cancel, { once: true });
      return () => {
        lease.signal?.removeEventListener('abort', cancel);
        if (busyNow === lease) busyNow = undefined;
        finished.resolve();
      };
    }
    let initialized = false;
    let epoch = 0;
    let wake;
    const ready = new Promise(resolve => { wake = resolve; });
    const suspend = () => {
      epoch++;
      if (queued) wake(false);
      queued = null;
      engine.cancel();
    };
    const lockEvents = ['lock-screen', 'suspend', 'user-did-resign-active'];
    for (const name of lockEvents) powerMonitor?.on(name, suspend);
    view.once('closed', () => {
      for (const name of lockEvents) powerMonitor?.removeListener(name, suspend);
      wake(false);
      if (active?.view === view) active = undefined;
      void engine.stop();
    });
    owner.on('will-navigate', event => event.preventDefault());
    owner.on('will-attach-webview', event => event.preventDefault());
    owner.setWindowOpenHandler(() => ({ action: 'deny' }));
    owner.on('render-process-gone', () => { if (alive()) view.destroy(); });
    owner.ipc.handle(channel, async (event, method, args) => {
      if (!alive() || event.sender !== owner || !event.senderFrame || event.senderFrame !== owner.mainFrame ||
          event.senderFrame.url !== pathToFileURL(page).href) return { error: '请从工作台操作' };
      if (method === 'cancel') return { result: engine.cancel() };
      if (busyNow) return { error: busy };
      const started = method === 'state';
      const task = started && queued;
      if (task) queued = null;
      const release = acquire(task);
      const observed = epoch;
      try {
        const scoped = { ...host, alive: () => observed === epoch && alive() };
        let result;
        if (task && !task.signal?.aborted) {
          try {
            result = await engine.request(task.method, task.args);
          } catch (error) {
            if (!task.signal?.aborted) throw error;
          }
        }
        // An interrupted first launch must still finish the renderer's state
        // request, without resubmitting the original question or creation.
        if ((!task || task.signal?.aborted) && scoped.alive()) result = await dispatch(scoped, method, args);
        if (!scoped.alive()) throw new Error('工作台已暂停，请重试');
        if (started) {
          initialized = true;
          wake(true);
        }
        return { result };
      } catch (error) {
        if (method === 'state') wake(false);
        return { error: error?.code ? '无法访问该文件，请检查本机权限' : String(error?.message || disconnected).slice(0, 300) };
      } finally {
        release();
      }
    });
    return {
      ...host, ready,
      async fromLauncher(task) {
        const observed = epoch;
        if (!initialized && !(await ready)) throw new Error('请先在工作台重新加载');
        if (busyNow?.signal?.aborted) await busyNow.done;
        if (task.signal?.aborted) return;
        if (!alive() || observed !== epoch) throw new Error('工作台已暂停，请重试');
        if (busyNow) throw Object.assign(new Error(busy), { code: 'STUDIO_BUSY' });
        const release = acquire(task);
        try {
          owner.send(channel + '-progress', {
            stage: task.method === 'select' ? '正在切换助手' : '语音任务',
            done: 0, total: 0, detail: task.args.wish || task.args.text || '',
          });
          const state = await engine.request(task.method, task.args);
          if (!alive() || observed !== epoch) throw new Error('工作台已暂停，请重试');
          if (task.signal?.aborted) throw new Error('语音任务已取消');
          owner.send(channel + '-state', state);
        } catch (error) {
          if (alive()) owner.send(channel + '-progress', {
            stage: '', done: 0, total: 0,
            detail: task.signal?.aborted ? '语音任务已取消' : String(error?.message || disconnected).slice(0, 300),
          });
          throw error;
        } finally {
          release();
        }
      },
    };
  }

  async function open(wish = '', query = '', signal, agentId = '') {
    if (typeof agentId !== 'string' || (agentId && (wish || query || !/^[a-f0-9]{32}$/.test(agentId)))) {
      throw new Error('工具标识不正确');
    }
    if ((wish && query) || [wish, query].some(x => typeof x !== 'string' || x.length > 600 || /[\x00-\x1f]/.test(x))) {
      throw new Error('请提供一个不超过 600 字的任务');
    }
    if (signal?.aborted) return;
    const task = agentId ? { method: 'select', args: { agentId }, signal }
      : query ? { method: 'voiceAsk', args: { text: query }, signal }
      : wish ? { method: 'create', args: { wish }, signal } : null;
    if (active?.alive()) {
      const host = active;
      if (!options.hidden) {
        if (host.view.isMinimized()) host.view.restore();
        host.view.show();
        host.view.focus();
      }
      if (task) await host.fromLauncher(task);
      return host.view;
    }
    const view = new BrowserWindow({
      width: 1080, height: 760, minWidth: 780, minHeight: 560, title: 'jiuwendive · 文件工作台',
      show: false, backgroundColor: '#ffffff', autoHideMenuBar: true,
      webPreferences: {
        preload: path.join(__dirname, 'jiuwendive_studio_preload.cjs'),
        sandbox: true, contextIsolation: true, nodeIntegration: false, webSecurity: true,
        webviewTag: false, allowRunningInsecureContent: false, partition: 'jiuwendive-local-files',
      },
    });
    try {
      const host = connect(view, task);
      active = host;
      view.webContents.once('preload-error', () => { if (host.alive()) view.destroy(); });
      view.webContents.session.setPermissionRequestHandler((_wc, _permission, callback) => callback(false));
      view.webContents.session.setPermissionCheckHandler(() => false);
      view.webContents.session.webRequest.onBeforeRequest({ urls: ['http://*/*', 'https://*/*', 'ws://*/*', 'wss://*/*'] },
        (_details, callback) => callback({ cancel: true }));
      await view.loadFile(page);
      if (!host.alive()) throw new Error('工作台已关闭');
      if (!options.hidden && !signal?.aborted) view.show();
      if (task && !(await host.ready)) throw new Error('任务未完成，请查看工作台提示');
      return view;
    } catch (error) {
      if (!view.isDestroyed() && (!active || active.view !== view || !view.isVisible())) view.destroy();
      throw error;
    }
  }
  async function stop() {
    const host = active;
    if (!host) return;
    if (host.alive()) host.view.destroy();
    await host.engine.stop();
  }
  return { open, stop };
}

module.exports = { createStudio, startEngine, engineEnvironment, dispatch, readTemplate, exportFile };
