// Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

// Main process only. The private child retains the plan. A native dialog may
// return its opaque one-use id, never a modified command or environment.
const { spawn } = require('node:child_process');
const os = require('node:os');
const path = require('node:path');

const tools = new Set(['python', 'node', 'java', 'git', 'go', 'rust']);
const statuses = new Set(['ready', 'unavailable', 'denied', 'stale', 'interrupted', 'uncertain']);
const variables = new Set(['PATH', 'JAVA_HOME']);
const inherited = new Set([
  'HOME', 'LANG', 'TMPDIR', 'SYSTEMROOT', 'WINDIR', 'SYSTEMDRIVE', 'USERPROFILE', 'LOCALAPPDATA',
  'APPDATA', 'PROGRAMDATA', 'PROGRAMFILES', 'PROGRAMFILES(X86)', 'PROGRAMW6432', 'TEMP', 'TMP',
  'PATH', 'JAVA_HOME', 'JIUWENDIVE_WORKSPACE',
]);

function setupEnvironment(changes) {
  const env = {};
  for (const [name, value] of Object.entries(process.env)) {
    const key = process.platform === 'win32' ? name.toUpperCase() : name;
    if (inherited.has(key)) env[key] = value;
  }
  return { ...env, ...changes };
}

function record(value) {
  return value && typeof value === 'object' && !Array.isArray(value);
}

function fields(value, required) {
  return record(value) && Object.keys(value).length === required.length && required.every(k => Object.hasOwn(value, k));
}

function clean(value) {
  return typeof value === 'string' && value.length > 0 && value.length <= 2048 &&
    !/[\0-\x1f\x7f-\x9f\u2028-\u202e\u2066-\u2069]/u.test(value);
}

function localPath(value) {
  return clean(value) && path.isAbsolute(value) && !/^[/\\]{2}/.test(value) && !value.includes(path.delimiter) &&
    !value.includes('"') && !value.split(/[/\\]/).includes('..');
}

function validPlan(plan, tool) {
  if (!fields(plan, ['tool', 'id', 'action', 'summary', 'executable', 'args', 'updates']) ||
      plan.tool !== tool || typeof plan.id !== 'string' || !/^[0-9a-f]{32}$/.test(plan.id) ||
      !clean(plan.summary) || !localPath(plan.executable) || !Array.isArray(plan.args) || !record(plan.updates)) {
    return false;
  }
  const keys = Object.keys(plan.updates);
  if (plan.action === 'path') {
    return plan.args.length === 0 && keys.length > 0 &&
      keys.every(key => variables.has(key) && (key !== 'JAVA_HOME' || tool === 'java') && localPath(plan.updates[key]));
  }
  const manager = process.platform === 'win32' ? 'winget.exe' : 'brew';
  return plan.action === 'install' && keys.length === 0 && path.basename(plan.executable).toLowerCase() === manager &&
    plan.args[0] === 'install' && plan.args.length >= 3 && plan.args.length <= 12 &&
    plan.args.every(arg => typeof arg === 'string' && /^[\w./@+-]{1,128}$/.test(arg));
}

function verifiedUpdates(result, approved, env) {
  if (!fields(result, ['status', 'detail', 'updates']) || !statuses.has(result.status) ||
      !clean(result.detail) || !record(result.updates)) return null;
  const expected = approved?.action === 'path' && result.status === 'ready' ? approved.updates : {};
  const keys = Object.keys(expected);
  if (!fields(result.updates, keys)) return null;
  const changes = {};
  for (const key of keys) {
    const value = result.updates[key];
    if (key === 'PATH') {
      if (typeof value !== 'string' || value.length > 65536) return null;
      const [first, ...remaining] = value.split(path.delimiter);
      if (first !== expected.PATH) return null;
      // The child filters relative, duplicate, network and workspace entries.
      // No other directory may be inserted beyond the approved first item.
      const previous = (env.PATH || '').split(path.delimiter);
      let at = 0;
      for (const directory of remaining) {
        if (!localPath(directory)) return null;
        const index = previous.indexOf(directory, at);
        if (index < 0) return null;
        at = index + 1;
      }
    } else if (value !== expected[key]) {
      return null;
    }
    changes[key] = value;
  }
  return changes;
}

function openSetup(launch, env, onDisconnect) {
  const python = process.env.JIUWENDIVE_PYTHON || path.join(
    os.homedir(), '.jiuwendive', 'venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python',
  );
  if (!localPath(python)) throw new Error('Expected a local Python executable');
  const child = launch(python, ['-I', '-u', path.join(__dirname, 'jiuwendive_setup.py')], {
    cwd: __dirname, windowsHide: true, shell: false, stdio: ['pipe', 'pipe', 'ignore'], env,
  });
  let buffer = '';
  let pending;
  let failed = false;
  let exited = false;
  let final = false;
  let stopping;

  function finish(value) {
    if (!pending) return;
    clearTimeout(pending.timer);
    pending.resolve(value);
    pending = null;
  }

  function fail() {
    failed = true;
    finish(null);
    onDisconnect();
  }

  const closed = new Promise(resolve => {
    child.once('close', code => {
      exited = true;
      if (!stopping && !final) fail();
      resolve(code === 0 && !failed && final);
    });
  });
  child.on('error', fail);
  child.stdin.on('error', fail);
  child.stdout.on('error', fail);
  child.stdout.setEncoding('utf8');
  child.stdout.on('data', chunk => {
    if (!pending || failed || final) return fail();
    buffer += chunk;
    if (buffer.length > 131072) return fail();
    const newline = buffer.indexOf('\n');
    if (newline < 0) return;
    if (newline !== buffer.length - 1) return fail();
    try {
      const reply = JSON.parse(buffer);
      buffer = '';
      final = fields(reply, ['status', 'detail', 'updates']);
      if (!final && !fields(reply, ['plan'])) return fail();
      finish(reply);
    } catch {
      fail();
    }
  });

  return {
    send(message, timeout) {
      if (failed || exited || final || stopping || pending) return Promise.resolve(null);
      return new Promise(resolve => {
        pending = { resolve, timer: setTimeout(fail, timeout) };
        try {
          child.stdin.write(JSON.stringify(message) + '\n');
        } catch {
          fail();
        }
      });
    },
    stop() {
      if (stopping) return stopping;
      finish(null);
      if (exited) return closed;
      // EOF lets the Python side stop the installer and wait for its children.
      // Force only a non-responsive setup worker, after the cleanup grace period.
      const fallback = new Promise(resolve => {
        const timer = setTimeout(() => {
          try { child.kill('SIGKILL'); } catch { /* Already gone. */ }
          resolve(false);
        }, 4000);
        closed.then(() => clearTimeout(timer));
      });
      stopping = Promise.race([closed, fallback]);
      try { child.stdin.end(); } catch { fail(); }
      return stopping;
    },
  };
}


function confirmation(plan, afterInstall, zh) {
  const install = plan.action === 'install';
  const details = [];
  if (afterInstall) details.push(zh ? '已检测到新安装的工具。' : 'The newly installed tool was found.');
  details.push(plan.summary, '');
  if (install) {
    const executable = /\s/.test(plan.executable) ? '"' + plan.executable + '"' : plan.executable;
    details.push([executable, ...plan.args].join(' '), '');
    details.push(zh
      ? '请自行处理安装器或系统的授权提示。调整进程环境变量需要另行确认。'
      : 'Respond to any installer or system prompts yourself. Process environment changes need separate approval.');
  } else {
    details.push(plan.executable, '');
    if (plan.updates.PATH) details.push((zh ? 'PATH 首项　' : 'Prepend to PATH  ') + plan.updates.PATH);
    if (plan.updates.JAVA_HOME) details.push('JAVA_HOME = ' + plan.updates.JAVA_HOME);
    details.push('', zh
      ? '仅对新启动的 jiuwendive 工作进程生效，退出应用后失效。保留安全的本机搜索路径。已打开的编辑器仍可能使用旧环境。'
      : 'Applies to new jiuwendive workers until the app exits. Existing safe local search paths are kept. ' +
        'Open editors may keep the old environment.');
  }
  return {
    type: install ? 'warning' : 'question',
    title: 'jiuwendive',
    message: install
      ? (zh ? '允许本次安装吗？' : 'Allow this installation?')
      : (zh ? '允许调整开发工具的进程环境吗？' : 'Allow this process environment change?'),
    detail: details.join('\n'),
    buttons: [zh ? '取消' : 'Cancel', install ? (zh ? '安装' : 'Install') : (zh ? '应用更改' : 'Apply changes')],
    defaultId: 0, cancelId: 0, noLink: true,
  };
}

function createSetup({ window, dialog, app, launch = spawn }) {
  const changes = {};
  let active;

  function visible() {
    return !window.isDestroyed() && window.isVisible?.() !== false;
  }

  async function show(operation, options, timeout) {
    if (operation.revoked || !visible()) return false;
    const prompt = new AbortController();
    operation.prompt = prompt;
    const cancelled = new Promise(resolve => {
      prompt.signal.addEventListener('abort', () => resolve(null), { once: true });
    });
    const timer = timeout && setTimeout(() => prompt.abort(), timeout);
    try {
      const answer = await Promise.race([
        dialog.showMessageBox(window, { ...options, signal: prompt.signal }), cancelled,
      ]);
      return !operation.revoked && !prompt.signal.aborted && visible() && answer?.response === 1;
    } finally {
      clearTimeout(timer);
      operation.prompt = null;
    }
  }

  async function run(operation, tool, zh) {
    const env = setupEnvironment(changes);
    const channel = openSetup(launch, env, () => {
      operation.failed = true;
      operation.prompt?.abort();
    });
    operation.channel = channel;
    let reply = await channel.send({ tool, zh }, 15000);
    let approved;
    let prompted = false;
    while (reply?.plan) {
      const plan = reply.plan;
      if (operation.revoked || operation.failed || !visible() || !validPlan(plan, tool)) return null;
      if (prompted && (approved?.action !== 'install' || plan.action !== 'path' || approved.id === plan.id)) {
        return null;
      }
      const consent = await show(operation, confirmation(plan, prompted, zh), 180000);
      if (operation.revoked || operation.failed || !visible()) return null;
      prompted = true;
      approved = consent ? plan : null;
      const timeout = approved?.action === 'install' ? 240000 : 15000;
      reply = await channel.send({ approved: approved?.id ?? null }, timeout);
      if (!consent && reply?.status !== 'denied') return null;
    }
    const updates = verifiedUpdates(reply, approved, env);
    if (!updates || !await channel.stop() || operation.revoked || operation.failed || !visible()) return null;
    Object.assign(changes, updates);
    return reply;
  }

  async function request(tool) {
    const zh = app.getLocale().toLowerCase().startsWith('zh');
    const interrupted = zh ? '已停止环境设置，请检查是否有未完成的更改。'
      : 'Setup stopped. Check for incomplete changes.';
    if (!tools.has(tool)) return zh ? '不支持此开发工具。' : 'Unsupported development tool.';
    if (active) return zh ? '已有一项环境设置正在进行。' : 'Another setup is in progress.';
    if (!visible()) return interrupted;
    const operation = { revoked: false, failed: false };
    active = operation;
    try {
      let result;
      try {
        result = await run(operation, tool, zh);
      } catch {
        // A lost response may follow a completed action. Never submit it again.
      } finally {
        await operation.channel?.stop();
      }
      if (operation.revoked || !visible()) return interrupted;
      const detail = result?.detail ?? (zh
        ? '无法确认环境设置结果，请检查安装状态。未自动重试。'
        : 'Setup could not be verified. Check the installation. No automatic retry was made.');
      try {
        await show(operation, {
          type: result?.status === 'ready' || result?.status === 'denied' ? 'info' : 'warning',
          title: 'jiuwendive', message: detail, buttons: [zh ? '知道了' : 'OK'], defaultId: 0, cancelId: 0,
        });
      } catch {
        // Failure to display the result cannot authorize another action.
      }
      return detail;
    } finally {
      if (active === operation) active = null;
    }
  }

  function abort() {
    if (!active) return;
    active.revoked = true;
    active.prompt?.abort();
    active.channel?.stop();
  }

  return { request, overrides: () => ({ ...changes }), abort };
}

module.exports = { createSetup };
