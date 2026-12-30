// Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

const assert = require('node:assert/strict');
const { EventEmitter } = require('node:events');
const fs = require('node:fs/promises');
const { readFileSync } = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { test } = require('node:test');
const vm = require('node:vm');

const desktop = path.join(__dirname, '../../jiuwenswarm/channels/desktop/electron');
const source = name => readFileSync(path.join(desktop, name), 'utf8');
const main = source('main.cjs');

function mainSection(start, end) {
  const from = main.indexOf(start);
  const to = main.indexOf(end, from);
  assert.ok(from >= 0 && to > from, start);
  return main.slice(from, to);
}

function picker(home, env) {
  const context = { fs, path, app: { getPath: () => home }, process: { env } };
  vm.runInNewContext(mainSection('const LAST_FILE_PICKER_DIR_FILENAME', 'async function describeLocalFile'), context);
  return context;
}

test('trial and regular desktop read and write separate picker history', async t => {
  const home = await fs.mkdtemp(path.join(os.tmpdir(), 'jiuwendive-picker-'));
  t.after(() => fs.rm(home, { recursive: true, force: true }));
  const profile = path.join(home, 'trial', 'profile');
  const project = path.join(home, 'sample');
  await fs.mkdir(project);
  const regular = picker(home, { JIUWENSWARM_DATA_DIR: profile });
  await regular.rememberPickerDir(path.join(home, 'regular.txt'));
  const trial = picker(home, { JIUWENDIVE_LOCAL_TRIAL: '1', JIUWENSWARM_DATA_DIR: profile });
  assert.equal(await trial.readRememberedPickerDir(), null);
  await trial.rememberPickerDir(path.join(project, 'trial.txt'));
  assert.equal(await trial.readRememberedPickerDir(), project);
  assert.equal(await fs.readFile(path.join(profile, 'last_file_picker_dir.txt'), 'utf8'), project + '\n');
  for (const flag of [undefined, '0', 'true']) {
    const normal = picker(home, { JIUWENDIVE_LOCAL_TRIAL: flag, JIUWENSWARM_DATA_DIR: profile });
    assert.equal(await normal.readRememberedPickerDir(), home);
  }
  assert.equal(await fs.readFile(path.join(home, '.jiuwenswarm', 'last_file_picker_dir.txt'), 'utf8'), home + '\n');
});

test('a missing or relative trial directory never falls back to shared history', async () => {
  for (const value of [undefined, '', 'profile']) {
    const ctx = picker(desktop, { JIUWENDIVE_LOCAL_TRIAL: '1', JIUWENSWARM_DATA_DIR: value });
    let calls = 0;
    ctx.fs = new Proxy({}, { get() { calls++; throw new Error('unexpected file access'); } });
    assert.equal(await ctx.readRememberedPickerDir(), null);
    await ctx.rememberPickerDir(path.join(desktop, 'sample.txt'));
    assert.equal(calls, 0);
  }
});

test('trial ignores a profile or history file linked to the regular desktop', async t => {
  const home = await fs.mkdtemp(path.join(os.tmpdir(), 'jiuwendive-picker-links-'));
  t.after(() => fs.rm(home, { recursive: true, force: true }));
  const regular = picker(home, {});
  await regular.rememberPickerDir(path.join(home, 'regular.txt'));
  const shared = path.join(home, '.jiuwenswarm');
  const original = path.join(shared, 'last_file_picker_dir.txt');
  async function verify(profile) {
    const trial = picker(home, { JIUWENDIVE_LOCAL_TRIAL: '1', JIUWENSWARM_DATA_DIR: profile });
    assert.equal(await trial.readRememberedPickerDir(), null);
    await trial.rememberPickerDir(path.join(shared, 'trial.txt'));
    assert.equal(await regular.readRememberedPickerDir(), home);
  }
  await verify(shared);
  const redirect = path.join(home, 'redirect');
  await fs.symlink(shared, redirect, 'junction');
  await verify(redirect);
  const profile = path.join(home, 'profile');
  await fs.mkdir(profile);
  const history = path.join(profile, path.basename(original));
  await fs.link(original, history);
  await verify(profile);
  if (process.platform !== 'win32') {
    await fs.unlink(history);
    await fs.symlink(original, history);
    await verify(profile);
  }
});

// Exercise the real wrapper without launching Electron, binding a port or sending signals.
function launcher(flag) {
  const env = { JIUWENDIVE_LOCAL_TRIAL: flag, JIUWENSWARM_DATA_DIR: desktop, ELECTRON_RUN_AS_NODE: '1' };
  const host = Object.assign(new EventEmitter(), { argv: ['node', 'launch.cjs'], platform: 'darwin', env });
  const signals = [];
  const child = Object.assign(new EventEmitter(), {
    exitCode: null, connected: true, send: data => signals.push(data.type), kill: sig => signals.push(sig),
  });
  let listening;
  const server = Object.assign(new EventEmitter(), {
    unref() {}, listen(_options, ready) { listening = ready; }, address: () => ({ port: 54321 }),
    close(done) { done(); },
  });
  const timers = [];
  const spawns = [];
  const modules = {
    electron: 'mock-electron',
    'node:net': { createServer: () => server },
    'node:child_process': { spawn(_command, _args, options) { spawns.push(options); return child; } },
  };
  vm.runInNewContext(source('launch.cjs'), {
    process: host, __dirname: desktop, require: name => modules[name],
    setTimeout(run, delay) {
      const timer = { delay, run, unref() {} };
      timers.push(timer);
      return timer;
    },
    clearTimeout(timer) { timer.cleared = true; },
  });
  return {
    child, host, timers, signals, spawns,
    async ready() { listening(); await new Promise(resolve => setImmediate(resolve)); },
  };
}

test('only trial mode grants the resident worker 40 seconds to shut down', async () => {
  for (const flag of ['1', '0', 'true', undefined]) {
    const f = launcher(flag);
    await f.ready();
    f.host.emit('SIGTERM');
    f.host.emit('SIGINT');
    assert.deepEqual(f.signals, ['jiuwenswarm:shutdown']);
    assert.deepEqual(f.timers.map(timer => timer.delay), [flag === '1' ? 40_000 : 10_000]);
    f.timers[0].run();
    assert.deepEqual(f.signals, ['jiuwenswarm:shutdown', 'SIGKILL']);
  }
});

test('trial shutdown during port reservation never spawns an orphan desktop', async () => {
  const f = launcher('1');
  f.host.emit('SIGINT');
  await f.ready();
  assert.equal(f.host.exitCode, 130);
  assert.equal(f.spawns.length, 0);
});

test('launcher forwards trial settings through the main process to services and the voice worker', async () => {
  const f = launcher('1');
  await f.ready();
  const env = f.spawns[0].env;
  assert.equal(env.ELECTRON_RUN_AS_NODE, undefined);
  const process = { env, argv: ['electron', '.'], platform: 'darwin' };
  const context = {
    process, app: { isPackaged: false }, shuttingDown: false, hasCdp: false, forceManagedBrowser: false,
    BACKEND_HOST: '127.0.0.1',
    serviceCommand: () => ({ command: 'uv', args: [] }), serviceWorkingDirectory: () => desktop,
    ...require(path.join(desktop, 'ptc_runtime.cjs')),
    recoverySessionId: 'fixture', recoveryRestartSignalPath: '', startupDiagnosticsDir: '', VITE_DEV_MODE: false,
    serviceProcesses: new Map(), desktopLockToken: 'fixture', spawn: () => new EventEmitter(),
  };
  vm.runInNewContext(mainSection('function assertServiceStartAllowed', 'function waitForTcp'), context);
  const inherited = ['web', 'agent', 'gateway'].map(name => context.spawnService(name, {}).spawnEnvironment);
  const voice = { exports: {} };
  const child = Object.assign(new EventEmitter(), { stdin: new EventEmitter(), stdout: new EventEmitter() });
  child.stdout.setEncoding = () => {};
  child.stdin.end = () => child.emit('close');
  const modules = {
    'node:path': path, 'node:os': { homedir: () => desktop }, 'node:fs': { existsSync: () => false },
    'node:child_process': { spawn(_command, _args, options) { inherited.push(options.env); return child; } },
  };
  vm.runInNewContext(source('jiuwendive.cjs'), {
    module: voice, process, __dirname: desktop, require: name => modules[name], setTimeout, clearTimeout,
  });
  const worker = voice.exports.openWorker(() => {});
  assert.equal(await worker.stop(), 'stopped');
  assert.equal(inherited.length, 4);
  for (const values of inherited) {
    assert.equal(values.JIUWENDIVE_LOCAL_TRIAL, '1');
    assert.equal(values.JIUWENSWARM_DATA_DIR, desktop);
  }
  assert.equal(inherited[3].JIUWENDIVE_EDITOR_ACTIONS, '0');
  f.host.emit('SIGTERM');
  f.child.emit('exit', 0);
  assert.equal(f.timers[0].cleared, true);
});
