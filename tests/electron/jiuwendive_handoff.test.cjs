// Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

const assert = require('node:assert/strict');
const { randomUUID } = require('node:crypto');
const { EventEmitter } = require('node:events');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { test } = require('node:test');
const { openWorker, registerJiuwenDive } = require('../../jiuwenswarm/channels/desktop/electron/jiuwendive.cjs');

const origin = 'http://127.0.0.1:5173';
const turn = () => new Promise(resolve => setImmediate(resolve));

function deferred() {
  let resolve;
  const promise = new Promise(done => { resolve = done; });
  return { promise, resolve };
}

function desktop(t, { result, stop = 'stopped', reset = true, setupResult, studioResult } = {}) {
  const events = [];
  const handlers = new Map();
  const id = randomUUID();
  const senderFrame = { url: origin + '/chat/a' };
  const sender = Object.assign(new EventEmitter(), {
    mainFrame: senderFrame, ipc: new EventEmitter(), isDestroyed: () => false,
    send: (...args) => events.push(['send', ...args]),
  });
  const event = { sender, senderFrame };
  const window = Object.assign(new EventEmitter(), {
    webContents: sender, isVisible: () => true, isDestroyed: () => false, isFocused: () => true,
  });
  const powerMonitor = new EventEmitter();
  const app = Object.assign(new EventEmitter(), { getLocale: () => 'zh-CN' });
  let overrides = {};
  const quit = registerJiuwenDive({
    app, window, powerMonitor, getFrontendUrl: () => origin,
    ipcMain: { handle: (channel, handler) => handlers.set(channel, handler) },
    dialog: { showMessageBox: async () => {
      events.push(['consent']);
      return { response: 1, checkboxChecked: true };
    } },
    display: () => ({
      ready: Promise.resolve(), close: () => events.push(['close-panel']), update: () => {},
    }),
    connect: (_interrupt, _launch, editorActions, env) => {
      events.push(['connect', editorActions, env]);
      return {
        ready: Promise.resolve('streaming'),
        listen: () => events.push(['listen']),
        pause: () => events.push(['pause']),
        resetAudio: async () => { events.push(['reset-audio']); return reset; },
        audio: () => { events.push(['audio']); return 'mock'; },
        run: async (text, stopOnly) => {
          events.push(['run', text, stopOnly]);
          return text === '关闭监听' ? 'voiceStop' : result;
        },
        stop: async () => { events.push(['stop-worker']); return stop; },
      };
    },
    openStudio: async (...args) => { events.push(['studio', ...args]); return studioResult; },
    revealTool: file => events.push(['revealed', file]),
    setup: {
      abort: () => events.push(['abort-setup']),
      overrides: () => ({ ...overrides }),
      request: async tool => {
        events.push(['request', tool]);
        const response = await setupResult;
        if (response === 'approved') overrides = { PATH: '/mock/jdk/bin:/usr/bin', JAVA_HOME: '/mock/jdk' };
        return response;
      },
    },
  });
  t.after(quit);
  const invoke = (verb, from, ...args) => handlers.get('desktop:jiuwendive:' + verb)(from, id, ...args);
  const call = (verb, ...args) => invoke(verb, event, ...args);
  const calls = name => events.filter(data => data[0] === name);
  return { id, events, app, window, powerMonitor, event, handlers, invoke, call, calls, quit };
}

test('setup gates desktop input, keeps stop listening available and applies approved changes after discarding audio',
  async t => {
    const stopped = deferred();
    const approved = deferred();
    const f = desktop(t, { result: { setup: 'java' }, reset: stopped.promise, setupResult: approved.promise });
    assert.equal(await f.call('start'), 'streaming');
    const running = f.call('run', '配置 Java 开发环境');
    await turn();
    assert.deepEqual(f.events.slice(-1), [['reset-audio']]);
    assert.equal(f.calls('request').length, 0);
    assert.equal(await f.call('audio', new Int16Array([123]), true), null);
    assert.equal(await f.call('run', '继续'), 'busy');
    assert.equal(await f.call('start'), 'busy');
    stopped.resolve(true);
    assert.match((await running).notice, /手动确认/);
    assert.deepEqual(f.calls('request'), [['request', 'java']]);
    assert.equal(await f.call('start'), 'busy');
    assert.equal(f.calls('connect').length, 1);
    assert.equal(await f.call('audio', new Int16Array([123]), true), 'mock');
    assert.match((await f.call('run', '点击批准')).notice, /手动确认/);
    assert.deepEqual(f.calls('run').at(-1), ['run', '点击批准', true]);
    assert.equal(f.calls('request').length, 1);
    approved.resolve('approved');
    await turn();
    assert.equal(f.calls('connect').length, 1);
    assert.deepEqual(f.calls('send').at(-1), ['send', 'desktop:jiuwendive:takeover', f.id, 'resumed']);
    assert.equal(await f.call('reset-audio'), true);
    assert.equal(await f.call('start'), 'busy');
    assert.equal(f.calls('close-panel').length, 0);
    assert.deepEqual(f.calls('connect'), [
      ['connect', true, {}],
      ['connect', true, { PATH: '/mock/jdk/bin:/usr/bin', JAVA_HOME: '/mock/jdk' }],
    ]);
    assert.equal(f.calls('consent').length, 1);
    assert.equal(f.calls('audio').length, 1);
    assert.ok(![...f.handlers.keys()].some(name => /setup|approve|install|override/.test(name)));
  });

test('a voice worker that cannot confirm a clean boundary never yields installation consent', async t => {
  const f = desktop(t, { result: { setup: 'node' }, reset: false });
  await f.call('start');
  assert.equal(await f.call('run', '安装 Node'), 'interrupted');
  assert.equal(f.calls('request').length, 0);
  assert.equal(f.calls('stop-worker').length, 1);
});

test('a spoken stop ends listening and revokes an outstanding setup approval', async t => {
  const approval = deferred();
  const f = desktop(t, { result: { setup: 'node' }, setupResult: approval.promise });
  await f.call('start');
  assert.match((await f.call('run', '安装 Node')).notice, /手动确认/);
  assert.equal(await f.call('run', '关闭监听'), 'voiceStop');
  assert.equal(f.calls('abort-setup').length, 1);
  approval.resolve('cancelled');
  await turn();
  assert.equal(f.calls('connect').length, 1);
  assert.equal(f.calls('send').length, 0);
  assert.equal(f.calls('close-panel').length, 1);
});

for (const name of ['lock-screen', 'suspend', 'user-did-resign-active']) {
  test(name + ' revokes an in-flight transition between voice and setup', async t => {
    const stopped = deferred();
    const f = desktop(t, { result: { setup: 'git' }, reset: stopped.promise });
    await f.call('start');
    const running = f.call('run', '安装 Git');
    await turn();
    f.powerMonitor.emit(name);
    stopped.resolve(true);
    assert.equal(await running, 'interrupted');
    assert.equal(f.calls('request').length, 0);
    assert.equal(f.calls('abort-setup').length, 1);
    assert.equal(f.calls('connect').length, 1);
  });

  test(name + ' aborts pending native consent and never resumes listening on unlock', async t => {
    const approval = deferred();
    const f = desktop(t, { result: { setup: 'python' }, setupResult: approval.promise });
    await f.call('start');
    assert.match((await f.call('run', '安装 Python')).notice, /手动确认/);
    assert.equal(f.calls('request').length, 1);
    f.powerMonitor.emit(name);
    f.powerMonitor.emit('resume');
    approval.resolve('cancelled');
    await turn();
    assert.equal(f.calls('abort-setup').length, 1);
    assert.equal(f.calls('connect').length, 1);
    assert.equal(f.calls('listen').length, 0);
    assert.equal(await f.call('run', '继续'), 'rejected');
  });
}

for (const [name, revoke] of [
  ['close', f => f.window.emit('close')],
  ['app hidden', f => f.app.emit('did-hide')],
  ['unresponsive', f => f.window.emit('unresponsive')],
  ['render process gone', f => f.event.sender.emit('render-process-gone')],
  ['navigation', f => f.event.sender.emit('did-start-navigation', { isMainFrame: true, isSameDocument: false })],
  ['owner destroyed', f => f.event.sender.emit('destroyed')],
]) {
  test(name + ' invalidates pending setup without any automatic approval', async t => {
    const approval = deferred();
    const f = desktop(t, { result: { setup: 'go' }, setupResult: approval.promise });
    await f.call('start');
    assert.match((await f.call('run', '安装 Go')).notice, /手动确认/);
    revoke(f);
    assert.equal(f.calls('abort-setup').length, 1);
    approval.resolve('cancelled');
    await turn();
    assert.equal(f.calls('connect').length, 1);
    if (name === 'owner destroyed') {
      assert.equal(f.app.listenerCount('did-hide'), 0);
      for (const event of ['lock-screen', 'suspend', 'user-did-resign-active']) {
        assert.equal(f.powerMonitor.listenerCount(event), 0);
      }
    }
  });
}

test('same-document navigation away from the trusted route invalidates pending setup', async t => {
  const approval = deferred();
  const f = desktop(t, { result: { setup: 'java' }, setupResult: approval.promise });
  await f.call('start');
  assert.match((await f.call('run', '安装 Java')).notice, /手动确认/);
  f.event.senderFrame.url = origin + '/settings';
  f.event.sender.emit('did-navigate-in-page', {}, f.event.senderFrame.url, true);
  approval.resolve('cancelled');
  await turn();
  assert.equal(f.calls('abort-setup').length, 1);
});

test('only the originating trusted owner can hand off a request', async t => {
  const f = desktop(t, { result: { setup: 'git' } });
  await f.call('start');
  const wrong = { sender: f.event.sender, senderFrame: { url: f.event.senderFrame.url } };
  assert.equal(await f.invoke('run', wrong, '安装 Git'), 'rejected');
  assert.equal(await f.call('run', { setup: 'git', approved: 'yes' }), 'rejected');
  assert.equal(await f.call('run', '安装 Git', true), 'interrupted');
  assert.equal(f.calls('request').length, 0);
});

for (const text of ['', '做一个 PDF 检索助手']) {
  test('studio accepts only the original wish or explicit empty launch and keeps the same session ' + text, async t => {
    const f = desktop(t, { result: { studio: text } });
    await f.call('start');
    const response = await f.call('run', text || '打开文件工作台');
    assert.deepEqual(f.calls('studio'), [['studio', text]]);
    assert.match(response.notice, /工作台/);
    assert.equal(f.calls('stop-worker').length, 0);
    assert.equal(await f.call('audio', new Int16Array([1]), true), 'mock');
  });
}

test('the file toolbar button only opens a local workspace from a focused owner before listening', async t => {
  const f = desktop(t);
  assert.equal(await f.call('files'), true);
  assert.deepEqual(f.calls('studio'), [['studio', '']]);
  assert.equal(f.calls('consent').length, 0);
  f.window.isFocused = () => false;
  assert.equal(await f.call('files'), false);
  f.window.isFocused = () => true;
  assert.equal(await f.invoke('files', { ...f.event, senderFrame: { ...f.event.senderFrame } }), false);
  await f.call('start');
  assert.equal(await f.call('files'), false);
  assert.equal(f.calls('studio').length, 1);
});

test('a spoken knowledge question remains local and never returns document content to the voice session', async t => {
  const text = '在知识库里查询报销日期';
  const f = desktop(t, { result: { study: text }, studioResult: { private: 'internal-only' } });
  await f.call('start');
  assert.match((await f.call('run', text)).notice, /知识库/);
  assert.deepEqual(f.calls('studio'), [['studio', '', text]]);
  assert.equal(f.calls('stop-worker').length, 0);
  assert.equal(await f.call('run', '在知识库里查询其他问题'), 'rejected');
  assert.equal(f.calls('studio').length, 1);
});

test('a rewritten studio request never reaches the workbench', async t => {
  const f = desktop(t, { result: { studio: '制作另一个 PDF 助手' } });
  await f.call('start');
  assert.equal(await f.call('run', '做一个 PDF 助手'), 'rejected');
  assert.equal(f.calls('studio').length, 0);
});

test('suspending while the worker is still planning discards its late studio reply', async t => {
  const reply = deferred();
  const f = desktop(t, { result: reply.promise });
  await f.call('start');
  const running = f.call('run', '打开文件工作台');
  f.powerMonitor.emit('suspend');
  reply.resolve({ studio: '' });
  assert.equal(await running, 'interrupted');
  assert.equal(f.calls('studio').length, 0);
  assert.equal(f.calls('stop-worker').length, 1);
});

for (const mode of ['saved', 'empty', 'large', 'directory', 'hard link', 'redirect', 'stopped']) {
  test('only reveal freshly generated tools in the local workspace · ' + mode, async t => {
    const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'jd-generated-'));
    const base = fs.realpathSync(tmp);
    const original = process.env.JIUWENDIVE_WORKSPACE;
    process.env.JIUWENDIVE_WORKSPACE = base;
    t.after(() => {
      if (original === undefined) delete process.env.JIUWENDIVE_WORKSPACE;
      else process.env.JIUWENDIVE_WORKSPACE = original;
      fs.rmSync(tmp, { force: true, recursive: true });
    });
    const root = path.join(base, 'Tools');
    if (mode === 'redirect') {
      fs.mkdirSync(path.join(base, 'other'));
      try {
        fs.symlinkSync(path.join(base, 'other'), root, 'junction');
      } catch {
        return t.skip('No symlink permission');
      }
    } else fs.mkdirSync(root);
    const artifact = 'JD-0123456789abcdef.html';
    const file = path.join(root, artifact);
    if (mode === 'directory') fs.mkdirSync(file);
    else fs.writeFileSync(file, mode === 'empty' ? '' : mode === 'large' ? 'a'.repeat(524289) : '<p>Fresh tool</p>');
    if (mode === 'hard link') fs.linkSync(file, path.join(base, 'other.html'));
    const f = desktop(t, { result: { artifact } });
    await f.call('start');
    const answer = await f.call('run', '做个倒计时工具', mode === 'stopped');
    if (mode === 'saved') {
      assert.deepEqual(f.calls('revealed'), [['revealed', file]]);
      assert.match(answer.notice, /Tools\/JD-0123456789abcdef.html/);
      assert.equal(f.calls('stop-worker').length, 0);
    } else {
      assert.deepEqual(f.calls('revealed'), []);
      assert.equal(answer, mode === 'stopped' ? 'interrupted' : 'uncertain');
    }
    assert.equal(f.calls('studio').length, 0);
  });
}

test('worker output allows only one bounded request or host-generated artifact ID', async t => {
  const cases = [
    [{ setup: 'java' }, { setup: 'java' }], [{ studio: '' }, { studio: '' }],
    [{ studio: '制作一个 PDF 助手' }, { studio: '制作一个 PDF 助手' }],
    [{ setup: 'java', approved: 'x' }, 'uncertain'], [{ setup: 'java', studio: '' }, 'uncertain'],
    [{ setup: 'java; extra' }, 'uncertain'], [{ setup: ['git'] }, 'uncertain'],
    [{ studio: 'x'.repeat(601) }, 'uncertain'], [{ studio: 'line\nbreak' }, 'uncertain'],
    [{ artifact: 'JD-0123456789abcdef.html' }, { artifact: 'JD-0123456789abcdef.html' }],
    [{ artifact: '../JD-0123456789abcdef.html' }, 'uncertain'],
    [{ artifact: 'JD-0123456789abcdef.html\n' }, 'uncertain'],
    [{ artifact: 'JD-0123456789abcdef.html.exe' }, 'uncertain'],
    [{ artifact: 'JD-0123456789abcdef.html', setup: 'python' }, 'uncertain'],
  ];
  for (const [output, expected] of cases) {
    const child = new EventEmitter();
    child.stdin = new EventEmitter();
    child.stdout = new EventEmitter();
    child.stdout.setEncoding = () => {};
    child.stdin.write = () => {
      const line = JSON.stringify(output);
      child.stdout.emit('data', line.slice(0, 4));
      child.stdout.emit('data', line.slice(4) + '\n');
    };
    child.stdin.end = () => child.emit('close', 0);
    const worker = openWorker(() => {}, (_exe, _args, options) => {
      assert.equal(options.env.JIUWENDIVE_EDITOR_ACTIONS, '0');
      assert.equal(options.env.JAVA_HOME, '/mock/java');
      assert.equal(options.env.PATH, '/mock/bin:/usr/bin');
      assert.notEqual(options.env.FAKE_OVERRIDE, 'reject');
      queueMicrotask(() => child.stdout.emit('data', 'ready\n'));
      return child;
    }, false, { JAVA_HOME: '/mock/java', PATH: '/mock/bin:/usr/bin', FAKE_OVERRIDE: 'reject' });
    t.after(() => worker.stop());
    assert.equal(await worker.ready, 'ready');
    assert.deepEqual(await worker.run('fixture'), expected);
    await worker.stop();
  }
});


test('changing chats while audio drains revokes setup even when both URLs are trusted', async t => {
  const stopped = deferred();
  const f = desktop(t, { result: { setup: 'java' }, reset: stopped.promise });
  await f.call('start');
  const running = f.call('run', '配置 Java');
  await turn();
  f.event.senderFrame.url = origin + '/chat/b';
  f.event.sender.emit('did-navigate-in-page', {}, f.event.senderFrame.url, true);
  stopped.resolve(true);
  assert.equal(await running, 'interrupted');
  assert.equal(f.calls('request').length, 0);
  assert.equal(f.calls('abort-setup').length, 1);
});

test('query, fragment and subframe changes preserve the same owner during setup', async t => {
  const approval = deferred();
  const f = desktop(t, { result: { setup: 'java' }, setupResult: approval.promise });
  await f.call('start');
  assert.match((await f.call('run', '配置 Java')).notice, /手动确认/);
  f.event.sender.emit('did-navigate-in-page', {}, origin + '/untrusted', false);
  f.event.senderFrame.url = origin + '/chat/a?tab=details#anchor';
  f.event.sender.emit('did-navigate-in-page', {}, f.event.senderFrame.url, true);
  approval.resolve('cancelled');
  await turn();
  assert.equal(f.calls('abort-setup').length, 0);
  assert.equal(f.calls('request').length, 1);
});
