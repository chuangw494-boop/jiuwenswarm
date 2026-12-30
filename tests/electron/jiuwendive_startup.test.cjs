// Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

const assert = require('node:assert/strict');
const { randomUUID } = require('node:crypto');
const { EventEmitter } = require('node:events');
const { test } = require('node:test');
const { registerJiuwenDive } = require('../../jiuwenswarm/channels/desktop/electron/jiuwendive.cjs');

const next = () => new Promise(resolve => setImmediate(resolve));

function fixture(t) {
  const origin = 'http://127.0.0.1:5173';
  const handlers = new Map();
  const events = [];
  const senderFrame = { url: origin + '/' };
  const sender = Object.assign(new EventEmitter(), {
    ipc: new EventEmitter(), mainFrame: senderFrame, isDestroyed: () => false,
    send: () => events.push('interrupted'),
  });
  const owner = Object.assign(new EventEmitter(), {
    webContents: sender, isDestroyed: () => false, isFocused: () => true, isVisible: () => true,
  });
  const approval = Promise.withResolvers();
  const workers = [];
  const panels = [];
  const powerMonitor = new EventEmitter();
  const quit = registerJiuwenDive({
    window: owner, app: Object.assign(new EventEmitter(), { getLocale: () => 'zh' }),
    powerMonitor, getFrontendUrl: () => origin,
    ipcMain: { handle: (channel, method) => handlers.set(channel, method) },
    dialog: { showMessageBox: () => approval.promise },
    connect(onStop) {
      const ready = Promise.withResolvers();
      workers.push({ ...ready, onStop });
      return {
        ready: ready.promise, listen: () => events.push('listen'), run: () => events.push('run'),
        audio: () => events.push('audio'), stop: () => { events.push('stop'); return 'stopped'; },
      };
    },
    // Exercise the real showPanel implementation with an entirely virtual window.
    screen: { getCursorScreenPoint: () => ({}), getDisplayNearestPoint: () => ({
      workArea: { x: 0, y: 0, width: 1280, height: 720 },
    }) },
    BrowserWindow: class extends EventEmitter {
      constructor(options) {
        super();
        assert.equal(options.show, false);
        assert.equal(options.focusable, false);
        assert.equal(options.webPreferences.sandbox, true);
        this.webContents = Object.assign(new EventEmitter(), {
          ipc: new EventEmitter(), setWindowOpenHandler() {},
          send: (_name, _zh, status) => events.push(status),
        });
        this.ready = Promise.withResolvers();
        panels.push(this);
      }
      setAlwaysOnTop() {}
      setContentProtection(value) { assert.equal(value, true); }
      loadURL(url) { assert.ok(url.startsWith('data:text/html')); return this.ready.promise; }
      isDestroyed() { return !!this.destroyed; }
      destroy() { this.destroyed = true; this.emit('closed'); }
      showInactive() { events.push('show'); }
    },
  });
  t.after(quit);
  const call = (id, verb, ...args) => handlers.get('desktop:jiuwendive:' + verb)({ sender, senderFrame }, id, ...args);
  return { call, panels, workers, events, approval, powerMonitor };
}

for (const hudFirst of [true, false]) {
  test('consent precedes overlap and the HUD stays hidden until both are ready, HUD first = ' + hudFirst, async t => {
    const f = fixture(t);
    const id = randomUUID();
    const start = f.call(id, 'start');
    await next();
    assert.equal(f.workers.length + f.panels.length, 0);
    f.approval.resolve({ response: 1 });
    await next();
    assert.equal(f.workers.length, 1);
    assert.equal(f.panels.length, 1);
    if (hudFirst) f.panels[0].ready.resolve();
    else f.workers[0].resolve('streaming');
    await next();
    assert.equal(await f.call(id, 'run', '不可执行'), 'rejected');
    assert.equal(await f.call(id, 'audio', new Int16Array([7]), true), null);
    assert.deepEqual(f.events, []);
    if (hudFirst) f.workers[0].resolve('streaming');
    else f.panels[0].ready.resolve();
    assert.equal(await start, 'streaming');
    assert.deepEqual(f.events, ['starting', 'show']);
  });
}

for (const failure of ['model', 'permissions', 'speechModel', 'hud', 'lock', 'stop']) {
  test('startup leaves no visible panel or armed worker after ' + failure, async t => {
    const f = fixture(t);
    const id = randomUUID();
    f.approval.resolve({ response: 1 });
    const start = f.call(id, 'start');
    await next();
    if (failure === 'hud') f.panels[0].ready.reject(new Error('fixture load failed'));
    else if (failure === 'lock') f.powerMonitor.emit('lock-screen');
    else if (failure === 'stop') await f.call(id, 'stop');
    else f.workers[0].resolve(failure);
    const expected = { hud: 'offline', lock: 'cancelled', stop: 'cancelled' };
    assert.equal(await start, expected[failure] || failure);
    assert.ok(f.panels[0].isDestroyed());
    assert.deepEqual(f.events, failure === 'lock' ? ['interrupted', 'stop'] : ['stop']);
    const replacement = randomUUID();
    const restart = f.call(replacement, 'start');
    await next();
    f.panels[0].ready.resolve();
    f.workers[0].resolve('streaming');
    f.workers[0].onStop();
    f.panels[1].ready.resolve();
    f.workers[1].resolve('ready');
    assert.equal(await restart, 'ready');
    assert.equal(f.events.filter(x => x === 'show').length, 1);
    assert.equal(f.events.filter(x => x === 'stop').length, 1);
  });
}
