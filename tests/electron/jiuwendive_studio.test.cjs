// Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.
'use strict';

const assert = require('node:assert/strict');
const { EventEmitter } = require('node:events');
const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');
const { PassThrough } = require('node:stream');
const { test } = require('node:test');
const { pathToFileURL } = require('node:url');
const {
  createStudio, startEngine, engineEnvironment, dispatch, readTemplate,
} = require('../../jiuwenswarm/channels/desktop/electron/jiuwendive_studio.cjs');

const id = '09af'.repeat(8);
const channel = 'jiuwendive:files';
const endpoint = 'OPENSKYDIVE_OPENAI_COMPATIBLE_BASE_URL';

for (const address of ['http://127.0.0.1:8381/v1', 'http://[::1]:2000/']) {
  test('forwards only local provider configuration to the isolated engine ' + address, () => {
    const env = engineEnvironment({
      [endpoint]: address, OPENSKYDIVE_PROVIDER: 'openai-compatible:demo',
      OPENAI_COMPATIBLE_API_KEY: 'local-only', JIUWENSWARM_DATA_DIR: '/other',
      PYTHONPATH: '/other', HTTP_PROXY: 'http://example.invalid', API_KEY: 'unused', HOME: '/my-scope',
    });
    assert.equal(env[endpoint], address);
    assert.equal(env.OPENAI_COMPATIBLE_API_KEY, 'local-only');
    assert.equal(env.HOME, '/my-scope');
    for (const name of ['JIUWENSWARM_DATA_DIR', 'API_KEY', 'PYTHONPATH', 'HTTP_PROXY']) assert(!(name in env));
  });
}
for (const address of [
  'https://api.example.org/v1', 'http://127.0.0.1:7777@outside.invalid', 'http://127.0.0.1:0',
  'http://localhost:8080', 'http://[::1]:65536', 'http://127.0.0.1:8080/v1?proxy=1', 'http://127.0.0.1:80/v1\n',
]) {
  test('untrusted endpoints are dropped with the service key ' + address.trim(), () => {
    const env = engineEnvironment({ [endpoint]: address, OPENAI_COMPATIBLE_API_KEY: 'unused' });
    assert(!(endpoint in env));
    assert(!('OPENAI_COMPATIBLE_API_KEY' in env));
  });
}

function recordingChild(t) {
  const lines = [], updates = [];
  const child = Object.assign(new EventEmitter(), { stdin: new PassThrough(), stdout: new PassThrough() });
  child.stdin.on('data', block => lines.push(JSON.parse(block.toString())));
  child.stdin.on('finish', () => child.emit('close', 0));
  const engine = startEngine({
    selected: id, progress: info => updates.push(info),
    launch: (exe, args, options) => {
      assert(path.isAbsolute(exe));
      assert.deepEqual(args.slice(0, 3), ['-I', '-B', '-u']);
      assert.deepEqual(args.slice(-2), ['--agent', id]);
      assert.equal(options.shell, false);
      return child;
    },
  });
  t.after(() => engine.stop());
  return { engine, child, lines, updates };
}

test('backend streams split UTF-8 frames and keeps only one active command', async t => {
  const { engine, child, updates, lines } = recordingChild(t);
  const waiting = engine.request('state');
  await assert.rejects(engine.request('preview'), /已有任务/);
  assert.deepEqual(lines, [{ method: 'state', id: 1, args: {} }]);
  const block = Buffer.from('{"id":1,"progress":{"stage":"读取"}}\n{"id":1,"result":"资料"}\n');
  for (const byte of block) child.stdout.write(Buffer.from([byte]));
  assert.equal(await waiting, '资料');
  assert.deepEqual(updates, [{ stage: '读取' }]);
  assert(!engine.cancel());
  await assert.rejects(engine.request('ask', { query: 'x'.repeat(2097152) }), /分批/);
  assert.equal(lines.length, 1);
});

test('cancellation targets the current command once, then the same tool can be reused', async t => {
  const { engine, child, lines } = recordingChild(t);
  const waiting = engine.request('ask', { query: 'question' });
  assert(engine.cancel());
  assert(engine.cancel());
  assert.deepEqual(lines.slice(1), [{ id: 1, cancel: true }]);
  child.stdout.write('{"id":1,"error":"已取消"}\n');
  await assert.rejects(waiting, /已取消/);
  const retry = engine.request('state');
  child.stdout.write('{"id":2,"result":false}\n');
  assert.equal(await retry, false);
});

for (const message of [
  'malformed', '{"id":2,"result":1}', '{"id":1,"result":1,"error":"mixed"}', '{"id":1,"progress":true}',
]) {
  test('stops on a malformed or out-of-order frame ' + message, async t => {
    const { engine, child } = recordingChild(t);
    const waiting = engine.request('ask');
    child.stdout.write(message + '\n');
    await assert.rejects(waiting, /文件引擎/);
    await assert.rejects(engine.request('state'), /文件引擎/);
  });
}
test('worker selection cannot be turned into a path, additional switches or another interpreter', () => {
  for (const selected of ['../other', '--agent', [id], '-c', 'A'.repeat(32)]) {
    assert.throws(() => startEngine({ selected, launch: () => assert.fail() }), /标识/);
  }
});

function host() {
  const events = [];
  return {
    alive: () => true, view: {}, events,
    dialog: { showSaveDialog: async () => ({ canceled: true }), showMessageBox: async () => ({ response: 0 }) },
    engine: { request: async (...args) => { events.push(args); return 'generated'; } },
  };
}

test('sensitive methods cannot be passed from the page to the file service', async () => {
  const h = host();
  for (const action of ['import', 'voiceAsk', 'openPath', 'shell', '__proto__']) {
    await assert.rejects(dispatch(h, action, { paths: [process.cwd()] }), /不可用/);
  }
  await assert.rejects(dispatch(h, 'drop', { paths: ['relative'] }), /本机资料/);
  await assert.rejects(dispatch(h, 'exportBundle', { ids: ['../other'] }), /重新选择/);
  await assert.rejects(dispatch(h, 'exportResult', { format: 'command' }), /导出/);
  assert.equal(await dispatch(h, 'downloadModel', {}), null);
  assert.equal(await dispatch(h, 'exportTemplate', {}), null);
  assert.deepEqual(h.events, []);
});

test('Word and Excel are saved as raw package bytes only after a matching native save dialog', async t => {
  const h = host();
  const folder = await fs.mkdtemp(path.join(os.tmpdir(), 'jd-office-'));
  t.after(() => fs.rm(folder, { recursive: true, force: true }));
  const bytes = Buffer.from('PK\x03\x04' + 'Office document fixture');
  const base64 = bytes.toString('base64');
  for (const format of ['xlsx', 'docx']) {
    const target = path.join(folder, '分析.' + format);
    const args = { format, resultId: id, base64: 'forged', target: 'other' };
    h.dialog.showSaveDialog = async () => ({ canceled: true });
    assert.equal(await dispatch(h, 'exportResult', args), null);
    h.dialog.showSaveDialog = async () => ({ filePath: target + '.txt' });
    await assert.rejects(dispatch(h, 'exportResult', args), /后缀/);
    h.dialog.showSaveDialog = async () => ({ filePath: target });
    for (const result of ['text', { format: 'zip', base64 }, { format, base64: base64 + '!' },
      { format, base64: Buffer.alloc(22).toString('base64') }]) {
      h.engine.request = async () => result;
      await assert.rejects(dispatch(h, 'exportResult', args), /导出内容/);
    }
    await assert.rejects(fs.stat(target), { code: 'ENOENT' });
    h.engine.request = async (action, payload) => {
      assert.deepEqual([action, payload], ['exportResult', { format, resultId: id }]);
      return { format, base64 };
    };
    assert.equal(await dispatch(h, 'exportResult', args), path.basename(target));
    assert.deepEqual(await fs.readFile(target), bytes);
    await assert.rejects(dispatch(h, 'exportResult', args), /同名/);
    assert.deepEqual(await fs.readFile(target), bytes);
  }
});

test('save and open paths come from native dialogs, never template contents or renderer arguments', async t => {
  const h = host();
  const folder = await fs.mkdtemp(path.join(os.tmpdir(), 'jd-office-'));
  t.after(() => fs.rm(folder, { recursive: true, force: true }));
  const template = path.join(folder, 'one.jiuwenagent');
  h.dialog.showSaveDialog = async () => ({ filePath: template });
  assert.equal(await dispatch(h, 'exportTemplate', { target: 'other' }), 'one.jiuwenagent');
  assert.equal(await fs.readFile(template, 'utf8'), 'generated');
  await assert.rejects(dispatch(h, 'exportTemplate', {}), /同名/);
  h.dialog.showOpenDialog = async () => ({ filePaths: [template] });
  await dispatch(h, 'importTemplate', { content: 'untrusted' });
  assert.deepEqual(h.events.at(-1), ['importTemplate', { content: 'generated' }]);
  await fs.writeFile(template, 'x'.repeat(16385));
  await assert.rejects(readTemplate(template), /16 KB/);
  const destination = path.join(folder, '复制件.zip');
  h.dialog.showSaveDialog = async () => ({ filePath: destination });
  await dispatch(h, 'exportBundle', { ids: [id], target: 'other' });
  assert.deepEqual(h.events.at(-1), ['exportBundle', { ids: [id], target: destination, originals: false }]);
  await dispatch(h, 'exportBundle', { ids: [id], originals: true });
  assert.deepEqual(h.events.at(-1), ['exportBundle', { ids: [id], target: destination, originals: true }]);
  await assert.rejects(dispatch(h, 'exportBundle', { ids: [id], originals: 'false' }), /附带原件/);
  await dispatch(h, 'pick', { paths: ['other'], ocr: true });
  assert.deepEqual(h.events.at(-1), ['import', { paths: [template], ocr: true }]);
  h.alive = () => false;
  const count = h.events.length;
  assert.equal(await dispatch(h, 'pick', {}), null);
  assert.equal(await dispatch(h, 'exportBundle', { ids: [] }), null);
  assert.equal(h.events.length, count);
});

function screen(t, behaviour) {
  const events = [], monitor = new EventEmitter(), calls = [];
  const w = { handle() {}, destroyed: false, events, monitor, calls };
  const owner = Object.assign(new EventEmitter(), {
    ipc: { handle: (topic, handler) => { assert.equal(topic, channel); w.handle = handler; } },
    mainFrame: {}, isDestroyed: () => w.destroyed, setWindowOpenHandler: h => { w.popup = h; },
    send: (...args) => events.push(args),
    session: { setPermissionRequestHandler() {}, setPermissionCheckHandler() {}, webRequest: {
      onBeforeRequest: (filter, handler) => { w.rejectNetwork = handler; },
    } },
  });
  w.event = { sender: owner, senderFrame: owner.mainFrame };
  w.invoke = (method, args = {}) => w.handle(w.event, method, args);
  class Window extends EventEmitter {
    constructor(options) {
      super();
      this.webContents = owner;
      this.isDestroyed = owner.isDestroyed;
      this.isVisible = () => true;
      assert.equal(options.webPreferences.sandbox, true);
      assert.equal(options.webPreferences.nodeIntegration, false);
      assert.equal(options.webPreferences.contextIsolation, true);
    }
    async loadFile(file) {
      owner.mainFrame.url = pathToFileURL(file).href;
      w.first = await w.invoke('state');
    }
    destroy() { w.destroyed = true; this.emit('closed'); }
  }
  const engine = {
    request: async (name, args) => {
      calls.push([name, args]);
      return behaviour ? behaviour(name, args) : { ready: true };
    },
    cancel: () => { events.push(['cancel']); return true; },
    stop: () => {},
  };
  w.studio = createStudio({ BrowserWindow: Window, start: () => engine, powerMonitor: monitor, hidden: true });
  t.after(() => w.studio.stop());
  return w;
}

test('only the exact local top frame can issue requests and no external navigation is allowed', async t => {
  const w = screen(t);
  await w.studio.open();
  assert.deepEqual(w.popup(), { action: 'deny' });
  w.rejectNetwork({}, reply => assert.deepEqual(reply, { cancel: true }));
  for (const request of [{}, { ...w.event, senderFrame: { ...w.event.senderFrame } }]) {
    assert.match((await w.handle(request, 'ask')).error, /工作台/);
  }
  const frame = w.event.senderFrame;
  const url = frame.url;
  frame.url = 'https://example.invalid';
  assert.match((await w.invoke('state')).error, /工作台/);
  frame.url = url;
  assert.deepEqual(w.calls, [['state', {}]]);
  w.monitor.emit('suspend');
  assert.equal(w.events.at(-1)[0], 'cancel');
  await w.studio.stop();
  assert.equal(w.monitor.listenerCount('suspend'), 0);
  assert.match((await w.invoke('ask')).error, /工作台/);
});

test('a failed or cancelled first launch can reload and process a second voice request', async t => {
  const w = screen(t, name => {
    if (name === 'create') throw new Error('已取消');
    return { messages: [] };
  });
  await assert.rejects(w.studio.open('create invoice assistant'), /工作台/);
  assert.match(w.first.error, /取消/);
  assert.deepEqual((await w.invoke('state')).result.messages, []);
  await w.studio.open('', '查一下我的知识库，报销要求');
  assert.deepEqual(w.calls.at(-1), ['voiceAsk', { text: '查一下我的知识库，报销要求' }]);
  assert.equal(w.events.at(-1)[0], channel + '-state');
  await assert.rejects(w.studio.open('create invoice assistant'), /取消/);
  assert.equal(w.events.at(-1)[1].stage, '');
  assert.match(w.events.at(-1)[1].detail, /取消/);
});

test('a lock between request and response cancels the task and suppresses late document content', async t => {
  let finish;
  const w = screen(t, name => name === 'voiceAsk' ? new Promise(resolve => { finish = resolve; }) : {});
  await w.studio.open();
  const inFlight = w.studio.open('', '文件助手，当前周报');
  assert.match((await w.invoke('state')).error, /已有任务/);
  w.monitor.emit('lock-screen');
  finish({ messages: [{ content: 'private' }] });
  await assert.rejects(inFlight, /暂停/);
  assert(!JSON.stringify(w.events).includes('private'));
});
