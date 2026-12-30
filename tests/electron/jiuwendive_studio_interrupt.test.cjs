// Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

const assert = require('node:assert/strict');
const { randomUUID } = require('node:crypto');
const { EventEmitter } = require('node:events');
const { test } = require('node:test');
const { pathToFileURL } = require('node:url');
const { registerJiuwenDive } = require('../../jiuwenswarm/channels/desktop/electron/jiuwendive.cjs');
const { createStudio } = require('../../jiuwenswarm/channels/desktop/electron/jiuwendive_studio.cjs');

const tick = () => new Promise(resolve => setImmediate(resolve));
const first = '在知识库里查报销要求';
const second = '在知识库里查差旅预算';
const wish = '创建一个文件助手';

// Drive both IPC handlers with isolated ports. The fake document engine
// deliberately keeps its slot until a test supplies a late reply.
async function fixture(t, { cold = false, load, run } = {}) {
  const origin = 'http://127.0.0.1:5173';
  const id = randomUUID();
  const handlers = new Map();
  const senderFrame = { url: origin + '/chat/a' };
  const sender = Object.assign(new EventEmitter(), {
    mainFrame: senderFrame, ipc: new EventEmitter(), isDestroyed: () => false, send() {},
  });
  const window = Object.assign(new EventEmitter(), {
    webContents: sender, isDestroyed: () => false, isFocused: () => true, isVisible: () => true,
  });
  const records = { requests: [], cancellations: [], signals: [], events: [], worker: [] };
  const owner = Object.assign(new EventEmitter(), {
    mainFrame: {}, isDestroyed: () => false, setWindowOpenHandler() {},
    send: (...args) => records.events.push(args),
    ipc: { handle: (_name, handle) => {
      records.manual = (method, args = {}) => handle({ sender: owner, senderFrame: owner.mainFrame }, method, args);
    } },
    session: { setPermissionRequestHandler() {}, setPermissionCheckHandler() {}, webRequest: { onBeforeRequest() {} } },
  });
  class FakeWindow extends EventEmitter {
    constructor() { super(); this.webContents = owner; }
    isDestroyed() { return false; }
    isVisible() { return true; }
    destroy() { this.emit('closed'); }
    async loadFile(file) {
      owner.mainFrame.url = pathToFileURL(file).href;
      if (load) await load;
      records.initial = await records.manual('state');
    }
  }
  let pending;
  const studio = createStudio({
    hidden: true, BrowserWindow: FakeWindow,
    start({ progress }) {
      records.progress = progress;
      return {
        request(method, args) {
          assert.equal(pending, undefined);
          if (method === 'state') return { messages: [] };
          const request = { method, args, ...Promise.withResolvers() };
          records.requests.push(request);
          pending = request;
          return request.promise.finally(() => { pending = undefined; });
        },
        cancel() { records.cancellations.push(pending); return !!pending; },
        stop() {},
      };
    },
  });
  const quit = registerJiuwenDive({
    app: Object.assign(new EventEmitter(), { getLocale: () => 'zh-CN' }),
    powerMonitor: new EventEmitter(), window, getFrontendUrl: () => origin,
    dialog: { showMessageBox: async () => ({ response: 1 }) },
    ipcMain: { handle: (name, handler) => handlers.set(name, handler) },
    display: () => ({ ready: Promise.resolve(), close() {}, update() {} }),
    openStudio: studio.open,
    openVoiceStudio(name, query, signal) {
      records.signals.push(signal);
      return studio.open(name, query, signal);
    },
    connect: () => ({
      ready: Promise.resolve('streaming'), listen() {},
      pause: () => records.worker.push('pause'),
      audio: () => 'next',
      run: run || (async text => text === wish ? { studio: text } : { study: text }),
      stop() { records.worker.push('stop'); return 'stopped'; },
    }),
  });
  t.after(async () => { await quit(); await studio.stop(); });
  records.call = (name, ...args) => handlers.get('desktop:jiuwendive:' + name)({ sender, senderFrame }, id, ...args);
  if (!cold) await studio.open();
  assert.equal(await records.call('start'), 'streaming');
  return records;
}

test('pause releases audio immediately, hands the engine to the next sentence once and drops stale results', async t => {
  const f = await fixture(t);
  const a = f.call('run', first);
  await tick();
  const old = f.requests[0];
  assert.deepEqual(await Promise.all([f.call('pause'), f.call('pause')]), [true, true]);
  assert.equal(await a, 'superseded');
  assert.deepEqual(f.cancellations, [old]);
  assert.equal(await f.call('audio', new Int16Array([7]), true), 'next');
  const b = f.call('run', second);
  await tick();
  assert.equal(f.requests.length, 1);
  assert.notEqual(f.signals[0], f.signals[1]);
  f.progress({ stage: 'stale progress' });
  old.resolve({ messages: ['stale message'] });
  await tick();
  assert.equal(f.requests.length, 2);
  assert.equal(f.requests[1].method, 'voiceAsk');
  assert.deepEqual(f.requests[1].args, { text: second });
  assert.equal(await f.call('run', first), 'busy');
  f.requests[1].resolve({ messages: ['answer'] });
  assert.match((await b).notice, /知识库/);
  assert.deepEqual(f.events.at(-1), ['jiuwendive:files-state', { messages: ['answer'] }]);
  assert.ok(!JSON.stringify(f.events).includes('stale'));
  assert.deepEqual(f.worker, []);
});

test('stop cancels only the active creation and ignores a late failure after restart', async t => {
  const f = await fixture(t);
  const creating = f.call('run', wish);
  await tick();
  assert.equal(f.requests[0].method, 'create');
  assert.equal(await f.call('stop'), 'stopped');
  assert.equal(await creating, 'superseded');
  assert.deepEqual(f.cancellations, [f.requests[0]]);
  assert.equal(await f.call('start'), 'streaming');
  f.requests[0].reject(new Error('stale failure'));
  await tick();
  assert.ok(!JSON.stringify(f.events).includes('stale'));
  assert.equal(await f.call('audio', new Int16Array([1]), true), 'next');
  assert.deepEqual(f.worker, ['stop']);
});

test('interrupting a queued follow-up never sends it to the engine', async t => {
  const f = await fixture(t);
  const a = f.call('run', first);
  await tick();
  await f.call('pause');
  const b = f.call('run', second);
  await tick();
  await f.call('stop');
  f.requests[0].reject(new Error('cancelled'));
  await tick();
  assert.deepEqual(await Promise.all([a, b]), ['superseded', 'superseded']);
  assert.equal(f.requests.length, 1);
  assert.deepEqual(f.cancellations, [f.requests[0]]);
});

test('a manual job never inherits a voice cancellation or a queued voice command', async t => {
  const f = await fixture(t);
  const manual = f.manual('ask', { text: 'manual' });
  assert.match((await f.call('run', first)).notice, /正在处理/);
  assert.equal(await f.call('pause'), true);
  assert.equal(await f.call('stop'), 'stopped');
  assert.deepEqual(f.cancellations, []);
  assert.equal(f.requests.length, 1);
  f.requests[0].resolve({ messages: ['manual'] });
  assert.deepEqual(await manual, { result: { messages: ['manual'] } });
  assert.equal(f.requests.length, 1);
});

test('pause before a delayed worker handoff prevents dispatch and leaves a simultaneous manual job alone', async t => {
  const plan = Promise.withResolvers();
  const f = await fixture(t, { run: () => plan.promise });
  const manual = f.manual('ask', { text: 'manual' });
  const speaking = f.call('run', first);
  const paused = f.call('pause');
  plan.resolve({ study: first });
  assert.equal(await speaking, 'superseded');
  assert.equal(await paused, true);
  assert.deepEqual(f.signals, []);
  assert.deepEqual(f.cancellations, []);
  f.requests[0].resolve('completed');
  assert.deepEqual(await manual, { result: 'completed' });
  assert.deepEqual(f.worker, ['pause']);
});

for (const queued of [true, false]) {
  test('cold launch recovers after cancelling ' + (queued ? 'before load' : 'during creation'), async t => {
    const loading = Promise.withResolvers();
    const f = await fixture(t, { cold: true, load: queued ? loading.promise : null });
    const creation = f.call('run', wish);
    await tick();
    assert.equal(await f.call('pause'), true);
    assert.equal(await creation, 'superseded');
    assert.equal(await f.call('audio', new Int16Array([1]), false), 'next');
    const next = f.call('run', second);
    await tick();
    assert.equal(f.requests.length, queued ? 0 : 1);
    assert.deepEqual(f.cancellations, queued ? [] : [f.requests[0]]);
    if (queued) loading.resolve();
    else f.requests[0].reject(new Error('cancelled'));
    await tick();
    assert.deepEqual(f.initial, { result: { messages: [] } });
    assert.equal(f.requests.at(-1).method, 'voiceAsk');
    f.requests.at(-1).resolve({ messages: ['answer'] });
    assert.match((await next).notice, /知识库/);
  });
}
