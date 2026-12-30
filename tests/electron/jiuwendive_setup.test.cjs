// Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

const assert = require('node:assert/strict');
const { EventEmitter } = require('node:events');
const { readFileSync } = require('node:fs');
const path = require('node:path');
const { test } = require('node:test');
const { runInNewContext } = require('node:vm');

const script = path.resolve(__dirname, '../../jiuwenswarm/channels/desktop/electron/jiuwendive_setup.cjs');
const first = 'a'.repeat(32);
const second = 'b'.repeat(32);
const install = {
  tool: 'java', id: first, action: 'install', summary: 'Download the JDK and dependencies.',
  executable: '/opt/homebrew/bin/brew', args: ['install', '--formula', 'homebrew/core/openjdk@21'], updates: {},
};
const adjust = {
  tool: 'java', id: second, action: 'path', summary: 'Process only.',
  executable: '/jdk/bin/javac', args: [], updates: { PATH: '/jdk/bin', JAVA_HOME: '/jdk' },
};
const ready = { status: 'ready', detail: 'Verified.', updates: {} };
const denied = { status: 'denied', detail: 'No approval.', updates: {} };
const changed = { PATH: '/jdk/bin:/usr/bin:/bin', JAVA_HOME: '/jdk' };
const inspect = value => JSON.parse(JSON.stringify(value));

function fixture({ replies = [], consent = [], win = false, locale = 'en-US', python, show, closeCode = 0 } = {}) {
  const launches = [];
  const prompts = [];
  const messages = [];
  const window = { isDestroyed: () => false, isVisible: () => true };
  const module = { exports: {} };
  const env = {
    HOME: '/fixture', PATH: win ? 'C:\\Windows\\System32;C:\\Windows' : '/usr/bin:/bin',
    OPENAI_API_KEY: 'never-inherit', PYTHONPATH: '/untrusted', DYLD_INSERT_LIBRARIES: 'untrusted',
    JIUWENDIVE_PYTHON: python ?? (win ? 'C:\\Users\\Test\\python.exe' : '/mock/bin/python'),
  };
  runInNewContext(readFileSync(script, 'utf8'), {
    module, AbortController, setTimeout, clearTimeout,
    __dirname: win ? 'C:\\Desktop\\electron' : '/Desktop/electron',
    process: { env, platform: win ? 'win32' : 'darwin' },
    require: name => {
      if (name === 'node:path') return win ? path.win32 : path.posix;
      if (name === 'node:os') return { homedir: () => '/fixture' };
      if (name === 'node:child_process') return { spawn() { assert.fail('No live worker should start'); } };
      assert.fail('Unexpected module ' + name);
    },
  });
  const launch = (executable, args, options) => {
    const child = new EventEmitter();
    child.stdin = new EventEmitter();
    child.stdout = new EventEmitter();
    child.stdout.setEncoding = () => {};
    child.stdin.write = data => {
      messages.push(JSON.parse(data));
      const reply = replies.shift();
      queueMicrotask(() => {
        if (typeof reply === 'function') return reply(child);
        const line = typeof reply === 'string' ? reply : JSON.stringify(reply) + '\n';
        child.stdout.emit('data', line.slice(0, 6));
        child.stdout.emit('data', line.slice(6));
      });
    };
    child.stdin.end = () => {
      child.ended = true;
      queueMicrotask(() => child.emit('close', closeCode));
    };
    child.kill = () => assert.fail('The mock worker should stop on EOF');
    launches.push({ executable, args: inspect(args), options: inspect(options), child });
    return child;
  };
  const dialog = {
    showMessageBox: async (owner, options) => {
      assert.equal(owner, window);
      prompts.push(options);
      if (show) return show(options);
      return { response: options.buttons.length === 2 ? consent.shift() : 0 };
    },
  };
  const app = { getLocale: () => locale };
  const setup = module.exports.createSetup({ window, app, dialog, launch });
  return { setup, launches, prompts, messages, window, env };
}

test('host starts an isolated script and approves only the id shown by the native dialog', async () => {
  const f = fixture({ replies: [{ plan: install }, ready], consent: [1] });
  assert.equal(await f.setup.request('java'), 'Verified.');
  const [{ executable, args, options, child }] = f.launches;
  assert.equal(executable, '/mock/bin/python');
  assert.deepEqual(args, ['-I', '-u', '/Desktop/electron/jiuwendive_setup.py']);
  assert.deepEqual(options.stdio, ['pipe', 'pipe', 'ignore']);
  assert.equal(options.shell, false);
  assert.equal(options.windowsHide, true);
  assert.deepEqual(options.env, { HOME: '/fixture', PATH: '/usr/bin:/bin' });
  assert.deepEqual(f.messages, [{ tool: 'java', zh: false }, { approved: first }]);
  assert.equal(f.prompts.length, 2);
  const [confirm, result] = f.prompts;
  assert.equal(confirm.defaultId, 0);
  assert.equal(confirm.cancelId, 0);
  assert.deepEqual(inspect(confirm.buttons), ['Cancel', 'Install']);
  assert.match(confirm.detail, /\/opt\/homebrew\/bin\/brew install --formula homebrew\/core\/openjdk@21/);
  assert.equal(result.message, 'Verified.');
  assert.equal(result.type, 'info');
  assert.deepEqual(inspect(f.setup.overrides()), {});
  assert.ok(child.ended);
});

test('installation and PATH are separate confirmations and only verified values survive', async () => {
  const f = fixture({
    replies: [{ plan: install }, { plan: adjust }, { ...ready, updates: changed }, ready], consent: [1, 1],
  });
  assert.equal(await f.setup.request('java'), 'Verified.');
  assert.deepEqual(f.messages, [{ tool: 'java', zh: false }, { approved: first }, { approved: second }]);
  assert.equal(f.prompts.length, 3);
  assert.equal(f.prompts[1].defaultId, 0);
  assert.equal(f.prompts[1].cancelId, 0);
  assert.match(f.prompts[1].detail, /newly installed/);
  assert.match(f.prompts[1].detail, /\/jdk\/bin/);
  assert.match(f.prompts[1].detail, /JAVA_HOME = \/jdk/);
  assert.match(f.prompts[1].detail, /new jiuwendive workers/);
  assert.match(f.prompts[1].detail, /Open editors may keep the old environment/);
  const clone = f.setup.overrides();
  assert.deepEqual(inspect(clone), changed);
  clone.PATH = '/wrong';
  assert.equal(f.setup.overrides().PATH, changed.PATH);
  assert.equal(f.env.PATH, '/usr/bin:/bin');
  assert.equal(await f.setup.request('git'), 'Verified.');
  assert.deepEqual(f.launches[1].options.env, { HOME: '/fixture', ...changed });
});

test('path refusal after installation never inherits the first consent', async () => {
  const f = fixture({ replies: [{ plan: install }, { plan: adjust }, denied], consent: [1, 0], locale: 'zh-CN' });
  assert.equal(await f.setup.request('java'), 'No approval.');
  assert.deepEqual(f.messages, [{ tool: 'java', zh: true }, { approved: first }, { approved: null }]);
  assert.equal(f.prompts[1].buttons[0], '取消');
  assert.match(f.prompts[1].detail, /新启动的 jiuwendive 工作进程/);
  assert.match(f.prompts[1].detail, /已打开的编辑器仍可能使用旧环境/);
  assert.deepEqual(inspect(f.setup.overrides()), {});
});

test('renderer-shaped values, extra options and a truthy response cannot authorize setup', async () => {
  const f = fixture({ replies: [{ plan: install }, denied], consent: [true] });
  for (const tool of [{ tool: 'java', approved: first }, 'java --flag', 'install java', null, ['java']]) {
    assert.match(await f.setup.request(tool), /Unsupported/);
  }
  assert.equal(f.launches.length, 0);
  assert.equal(await f.setup.request('java', { approved: first }), 'No approval.');
  assert.deepEqual(f.messages[1], { approved: null });
});

test('Windows displays the full executable with spaces and passes no user text to the shell', async () => {
  const winget = {
    ...install, executable: 'C:\\Program Files\\WindowsApps\\Microsoft.DesktopAppInstaller\\winget.exe',
    args: ['install', '--id', 'EclipseAdoptium.Temurin.21.JDK', '--exact', '--source', 'winget', '--interactive'],
  };
  const f = fixture({ replies: [{ plan: winget }, ready], win: true, consent: [1] });
  assert.equal(await f.setup.request('java'), 'Verified.');
  assert.equal(f.launches[0].options.shell, false);
  assert.ok(f.prompts[0].detail.includes('"' + winget.executable + '" ' + winget.args.join(' ')));
  assert.deepEqual(f.messages[1], { approved: first });
});

test('a pending native dialog is revocable and cannot be re-entered or approved later', async () => {
  let finish;
  const f = fixture({ replies: [{ plan: install }], show: () => new Promise(resolve => { finish = resolve; }) });
  const current = f.setup.request('java');
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(f.prompts.length, 1);
  assert.match(await f.setup.request('git'), /in progress/);
  assert.equal(f.launches.length, 1);
  f.setup.abort();
  assert.ok(f.prompts[0].signal.aborted);
  finish({ response: 1 });
  assert.match(await current, /stopped/);
  assert.ok(f.launches[0].child.ended);
  assert.deepEqual(f.messages, [{ tool: 'java', zh: false }]);
  assert.deepEqual(inspect(f.setup.overrides()), {});
});

test('abort during installation closes the pipe and never reports a verified update', async () => {
  const f = fixture({ replies: [{ plan: install }, () => {}], consent: [1] });
  const current = f.setup.request('java');
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(f.messages.length, 2);
  f.setup.abort();
  assert.match(await current, /stopped/);
  assert.ok(f.launches[0].child.ended);
  assert.equal(f.prompts.length, 1);
});

test('malformed or unexpected child replies cannot result in extra approvals', async () => {
  for (const reply of [
    'not-json\n', '{}\n{}\n', 'x'.repeat(132000), { plan: { ...install, tool: 'python' } },
    { plan: { ...install, id: 'x' } }, { plan: { ...install, executable: '/bin/sh' } },
    { plan: { ...adjust, updates: { NODE_OPTIONS: '--foo' } } },
    { plan: { ...adjust, updates: { PATH: '/safe:/also' } } }, { plan: { ...adjust, updates: { PATH: 'relative' } } },
    { ...ready, updates: changed }, { ...ready, extra: true }, child => child.emit('error', new Error('lost')),
  ]) {
    const f = fixture({ replies: [reply], consent: [1] });
    assert.match(await f.setup.request('java'), /could not be verified/);
    assert.equal(f.launches.length, 1);
    assert.equal(f.messages.length, 1);
    assert.equal(f.prompts.length, 1);
    assert.equal(f.prompts[0].type, 'warning');
    assert.deepEqual(inspect(f.setup.overrides()), {});
  }
});

test('replayed proposals and unauthorized PATH suffixes are never accepted', async () => {
  for (const [plan, reply] of [
    [install, { plan: install }], [install, { plan: { ...adjust, id: first } }],
    [install, { ...ready, updates: changed }], [adjust, { plan: install }],
    [adjust, { ...ready, updates: { ...changed, PATH: '/jdk/bin:/malicious:/usr/bin' } }],
    [adjust, { ...ready, updates: { ...changed, JAVA_HOME: '/elsewhere' } }],
    [adjust, { ...denied, updates: changed }], [adjust, ready],
  ]) {
    const f = fixture({ replies: [{ plan }, reply], consent: [1] });
    assert.match(await f.setup.request('java'), /could not be verified/);
    assert.equal(f.launches.length, 1);
    assert.equal(f.messages.length, 2);
    assert.deepEqual(inspect(f.setup.overrides()), {});
  }
});

test('an abnormal worker exit invalidates otherwise plausible results', async () => {
  const f = fixture({ replies: [{ plan: adjust }, { ...ready, updates: changed }], consent: [1], closeCode: 1 });
  assert.match(await f.setup.request('java'), /could not be verified/);
  assert.deepEqual(inspect(f.setup.overrides()), {});
});

test('relative interpreter paths and hidden windows cannot trigger a launch', async () => {
  const f = fixture({ python: 'python' });
  assert.match(await f.setup.request('java'), /could not be verified/);
  f.window.isVisible = () => false;
  assert.match(await f.setup.request('java'), /stopped/);
  assert.equal(f.launches.length, 0);
});
