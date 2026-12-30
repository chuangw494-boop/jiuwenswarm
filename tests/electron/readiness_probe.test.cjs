const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '../../jiuwenswarm/channels/desktop/electron/main.cjs'), 'utf8');

function probe({ fetchImpl, child = null, WebSocket }) {
  const start = source.indexOf('async function waitForAgentReady(');
  const end = source.indexOf('function runToExit(', start);
  assert.ok(start >= 0 && end > start, 'waitForAgentReady source not found');
  const context = vm.createContext({
    net: { fetch: fetchImpl },
    WebSocket,
    setTimeout,
    clearTimeout,
    AbortController,
    STARTUP_TIMEOUT_MS: 120_000,
    console: { warn() {} },
  });
  vm.runInContext(source.slice(start, end), context);
  return timeoutMs => context.waitForAgentReady('127.0.0.1', 19000, child, timeoutMs);
}

function answer(payload) {
  return async () => ({ ok: true, json: async () => payload });
}

test('waitForAgentReady accepts the enveloped status payload', async () => {
  const run = probe({ fetchImpl: answer({ ok: true, data: { agent_ready: true } }) });
  await run(500);
});

test('waitForAgentReady accepts a bare agent_ready payload', async () => {
  const run = probe({ fetchImpl: answer({ agent_ready: true }) });
  await run(500);
});

function personalProbe(status, reply) {
  const seen = [];
  class Socket {
    constructor(url) {
      seen.push(url);
      queueMicrotask(() => {
        this.onmessage({ data: JSON.stringify({ type: 'event', event: 'connection.ack' }) });
      });
    }
    send(line) {
      const { id, method } = JSON.parse(line);
      seen.push(method);
      this.onmessage({ data: JSON.stringify({ type: 'res', id: 'wrong', ok: true, payload: { agents: [] } }) });
      if (reply) this.onmessage({ data: JSON.stringify({ type: 'res', id, ...reply }) });
    }
    close() { seen.push('close'); }
  }
  return { run: probe({ fetchImpl: async () => ({ ok: false, status }), WebSocket: Socket }), seen };
}

test('personal WS gateway must execute a read on the live agent', async () => {
  const { run, seen } = personalProbe(404, { ok: true, payload: { agents: [] } });
  await run(500);
  assert.deepEqual(seen, ['ws://127.0.0.1:19000/ws', 'agents.list', 'close']);
});

test('personal WS probe rejects warmup, unrelated responses, incomplete payloads and hangs', async () => {
  for (const reply of [{ ok: false, payload: { agents: [] } }, { ok: true }, null]) {
    const { run, seen } = personalProbe(404, reply);
    await assert.rejects(run(45), /Timed out/);
    assert.equal(seen.at(-1), 'close');
  }
});

test('personal WS probe never substitutes for an authorization failure', async () => {
  const { run, seen } = personalProbe(403, { ok: true, payload: { agents: [] } });
  await assert.rejects(run(45), /Timed out/);
  assert.deepEqual(seen, []);
});

test('waitForAgentReady keeps polling while ok is false', async () => {
  const run = probe({ fetchImpl: answer({ ok: false, agent_ready: true }) });
  await assert.rejects(run(60), /Timed out waiting for agent readiness/);
});

test('waitForAgentReady fails fast when the service already exited', async () => {
  const run = probe({
    fetchImpl: answer({ ok: true, data: { agent_ready: true } }),
    child: { exitCode: 2, signalCode: null },
  });
  await assert.rejects(run(500), /exited with code 2/);
});

test('waitForAgentReady bounds a hung request by the remaining budget', async () => {
  const fetchImpl = (_url, options = {}) => new Promise((_resolve, reject) => {
    options.signal?.addEventListener('abort', () => reject(new Error('aborted')));
  });
  const run = probe({ fetchImpl });
  const started = Date.now();
  await assert.rejects(run(80), /Timed out waiting for agent readiness/);
  assert.ok(Date.now() - started < 1000, 'hung request must not outlive the startup budget');
});
