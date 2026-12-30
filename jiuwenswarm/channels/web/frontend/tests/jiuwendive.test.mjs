import assert from 'node:assert/strict';
import { getEventListeners } from 'node:events';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, test } from 'node:test';
import { pathToFileURL } from 'node:url';
import { runInNewContext } from 'node:vm';
import { build } from 'esbuild';
import { JSDOM } from 'jsdom';
import { act, createElement } from 'react';
import { createRoot } from 'react-dom/client';
import { I18nextProvider } from 'react-i18next';
import i18next from 'i18next';

const outfile = resolve('node_modules/.cache/jiuwendive/button.mjs');
await build({
  stdin: {
    contents: `
      export { JiuwenDiveButton } from './src/features/jiuwendive/JiuwenDiveButton';
      export { JiuwenDiveSession } from './src/features/jiuwendive/session';
      export { BrowserPcmCapture } from './src/features/voice/pcmCapture';
      export { SpeechGate } from './src/utils/speechDetection/speechGate';
    `,
    resolveDir: resolve('.'),
  },
  outfile, bundle: true, format: 'esm', platform: 'node', packages: 'external',
  jsx: 'automatic', loader: { '.css': 'empty' },
  plugins: [{
    name: 'voice-boundaries',
    setup(builder) {
      builder.onResolve({ filter: /\/webClient$/ }, ({ path }) => ({ path, namespace: 'voice' }));
      builder.onLoad({ filter: /.*/, namespace: 'voice' }, () => ({
        contents: 'export const webRequest = (...args) => globalThis.voice.request(...args)',
      }));
    },
  }],
});
const { JiuwenDiveButton, JiuwenDiveSession, SpeechGate, BrowserPcmCapture } = await import(pathToFileURL(outfile));
const clientFile = resolve('node_modules/.cache/jiuwendive/webClient.mjs');
await build({
  entryPoints: ['src/services/webClient.ts'],
  outfile: clientFile, bundle: true, format: 'esm', platform: 'node', packages: 'external',
  define: { 'import.meta.env': '{"DEV":true,"VITE_WEB_TRANSPORT":"websocket"}', 'import.meta.glob': '__testAssetGlob' },
  banner: { js: 'const __testAssetGlob = () => ({});' },
  loader: { '.svg': 'dataurl', '.css': 'empty', '.png': 'dataurl', '.webp': 'dataurl' },
});
const t = i18next.createInstance();
await t.init({
  lng: 'zh',
  interpolation: { escapeValue: false },
  resources: {
    zh: { translation: JSON.parse(readFileSync('src/i18n/locales/zh.json')) },
    en: { translation: JSON.parse(readFileSync('src/i18n/locales/en.json')) },
  },
});

const originals = new Map();
let root, voice, dom;
const button = () => document.querySelector('[data-testid="chat-panel-input-jiuwendive"]');
const diveStatus = () => document.querySelector('[data-testid="chat-panel-jiuwendive-status"]');
const click = () => act(async () => { button().click(); });
const render = (configured = true, key = 'a') => act(async () => root.render(
  createElement(I18nextProvider, { i18n: t }, createElement(JiuwenDiveButton, {
    key, bridge: voice.bridge, configured, onActive: voice.onActive, onError: voice.onError,
  })),
));

// Exercise the shipped capture processor with synthetic 128-sample audio quanta.
// Tests can also inject exact PCM packets at the processor's output port.
let Processor;
runInNewContext(readFileSync('public/worklets/pcm-capture.js', 'utf8'), {
  AudioWorkletProcessor: class {},
  registerProcessor(name, processor) { assert.equal(name, 'jiuwen-pcm-capture'); Processor = processor; },
  sampleRate: 16000,
});

class AudioNode {
  connect(node) { return node; }
  disconnect() {}
}

class CaptureNode extends AudioNode {
  constructor(context, name, options) {
    super();
    assert.equal(name, 'jiuwen-pcm-capture');
    this.port = { close() {} };
    const processor = new Processor(options);
    processor.port = { postMessage: data => this.port.onmessage?.({ data }) };
    voice.process = samples => processor.process([[samples]]);
    voice.capture = pcm => this.port.onmessage?.({ data: pcm.buffer });
  }
}

class CaptureContext {
  sampleRate = 16000;
  state = 'running';
  constructor() { voice.context = this; }
  audioWorklet = { async addModule() {} };
  createMediaStreamSource() { return new AudioNode(); }
  createGain() { return Object.assign(new AudioNode(), { gain: {} }); }
  async resume() {}
  async close() { voice.closed++; }
}

// Keep the real worker queue and frame gate. As in the real worker, incomplete
// 512-sample frames are carried into the next capture packet.
class VadWorker {
  gate = new SpeechGate();
  remaining = new Int16Array(0);

  postMessage(packet) {
    if (packet.type === 'init') {
      const ready = () => this.onmessage({ data: { type: 'ready' } });
      return voice.startVad ? voice.startVad(ready) : ready();
    }
    const deliver = () => {
      if (packet.reset) {
        this.gate = new SpeechGate();
        this.remaining = new Int16Array(0);
      }
      const pcm = new Int16Array(this.remaining.length + packet.pcm.byteLength / 2);
      pcm.set(this.remaining);
      pcm.set(new Int16Array(packet.pcm), this.remaining.length);
      this.remaining = pcm.slice(pcm.length - pcm.length % 512);
      const detections = [];
      for (let i = 0; i + 512 <= pcm.length; i += 512) {
        const level = pcm[i];
        const probability = voice.probability?.(level) ?? (level ? 0.95 : 0);
        detections.push(this.gate.process(probability, level));
      }
      const { generation, capturedAt } = packet;
      this.onmessage({ data: { type: 'detections', generation, capturedAt, detections } });
    };
    if (voice.deferVad) voice.releaseVad = deliver;
    else deliver();
  }

  terminate() { voice.closed++; }
}

beforeEach(async () => {
  dom = new JSDOM('<div id="root"></div>', { url: 'http://localhost/', pretendToBeVisual: true });
  const track = { stop() { voice.closed++; } };
  const stream = { getTracks: () => [track], getAudioTracks: () => [track] };
  voice = {
    track, stream, closed: 0, calls: [], clips: [], errors: [], active: [], commands: [],
    checks: [], audio: [], phases: [], mode: 'ready', resets: 0,
    onActive: value => voice.active.push(value),
    onError: value => voice.errors.push(value),
    bridge: {
      onInterrupted(handler) { voice.interrupt = handler; return () => { voice.interrupt = null; }; },
      onTakeover(handler) { voice.takeover = handler; return () => { voice.takeover = null; }; },
      async resetAudio(id) { assert.equal(id, voice.id); voice.resets++; return true; },
      async start(id) { voice.calls.push('start'); voice.id = id; return voice.mode; },
      status(id, phase, detail) {
        assert.equal(id, voice.id);
        voice.phases.push([phase, detail]);
      },
      async pause(id) { assert.equal(id, voice.id); voice.calls.push('pause'); return true; },
      async audio(id, pcm, final) {
        assert.equal(id, voice.id);
        voice.audio.push({ pcm, final });
        return final ? '本机识别结果' : '正在识别';
      },
      async run(id, text, stopOnly) {
        assert.equal(id, voice.id);
        if (stopOnly) {
          voice.checks.push(text);
          return 'superseded';
        }
        voice.commands.push(text);
        return 'done';
      },
      async stop(id) { assert.equal(id, voice.id); voice.calls.push('stop'); return 'stopped'; },
    },
    async request(method, params) {
      assert.equal(method, 'task.asr.transcribe');
      assert.equal(params.mime_type, 'audio/wav');
      voice.clips.push(Buffer.from(params.audio_base64, 'base64'));
      return { text: '  自然语言指令 ' + voice.clips.length + '  ' };
    },
  };
  for (const [key, value] of Object.entries({
    voice, Worker: VadWorker, window: dom.window, document: dom.window.document, IS_REACT_ACT_ENVIRONMENT: true,
    AudioContext: CaptureContext, AudioWorkletNode: CaptureNode,
    navigator: { mediaDevices: { getUserMedia: async () => stream } },
    FileReader: class {
      async readAsDataURL(blob) {
        this.result = 'data:audio/wav;base64,' + Buffer.from(await blob.arrayBuffer()).toString('base64');
        this.onload();
      }
    },
  })) {
    originals.set(key, Object.getOwnPropertyDescriptor(globalThis, key));
    Object.defineProperty(globalThis, key, { value, configurable: true });
  }
  root = createRoot(document.getElementById('root'));
  await render();
});

afterEach(async () => {
  await act(async () => window.dispatchEvent(new window.Event('pagehide')));
  await act(async () => root.unmount());
  if (t.language !== 'zh') await t.changeLanguage('zh');
  await voice.client?.disconnect();
  dom.window.close();
  for (const [key, descriptor] of originals) {
    if (descriptor) Object.defineProperty(globalThis, key, descriptor);
    else delete globalThis[key];
  }
  originals.clear();
});

function frames(level, count) {
  for (let i = 0; i < count; i++) voice.capture(new Int16Array(512).fill(level));
}

function speak() {
  frames(960, 22);
  frames(0, 24);
}

function assertListeningAfter(reason) {
  const detail = t.t('chat.jiuwendive.recovery.' + reason);
  assert.ok(t.exists('chat.jiuwendive.recovery.' + reason));
  assert.deepEqual(voice.phases.at(-1), ['retry', detail]);
  assert.equal(diveStatus().dataset.variant, 'retry');
  assert.ok(diveStatus().textContent.includes(detail));
  assert.equal(button().getAttribute('aria-pressed'), 'true');
  assert.equal(voice.closed, 0);
  assert.deepEqual(voice.errors, []);
}

// Virtual time makes packet buffering and overlapping startup/finalization
// measurable independently of host speed. Delays are fixtures, not model timings.
async function measureResponse(context, mode, spokenMs) {
  let now = 0;
  const jobs = [];
  const marks = {};
  const commands = [];
  const delay = ms => new Promise(resolve => jobs.push({ time: now + ms, resolve }));
  const advance = async until => {
    while (jobs.length) {
      jobs.sort((a, b) => a.time - b.time);
      if (jobs[0].time > until) break;
      const { time, resolve } = jobs.shift();
      now = time;
      await act(async () => resolve());
    }
    now = until;
  };
  const clock = context.mock.method(performance, 'now', () => now);
  voice.bridge.start = async id => {
    voice.id = id;
    await delay(800);
    return mode;
  };
  voice.startVad = ready => delay(320).then(ready);
  navigator.mediaDevices.getUserMedia = async () => {
    marks.micAt = now;
    await delay(80);
    return voice.stream;
  };
  voice.bridge.status = (_, phase) => {
    if (phase === 'listening') marks.listeningAt ??= now;
    if (phase === 'hearing') marks.hearingAt ??= now - marks.listeningAt;
  };
  const transcript = '打开浏览器';
  const finalize = async () => {
    marks.finalAt = now - marks.listeningAt - spokenMs;
    await delay(160);
    return transcript;
  };
  voice.bridge.audio = async (_, pcm, final) => {
    voice.audio.push({ pcm, final });
    return final ? finalize() : transcript;
  };
  voice.request = async () => ({ text: await finalize() });
  voice.bridge.run = async (_, text) => {
    marks.commandAt = now - marks.listeningAt - spokenMs;
    commands.push(text);
    return 'done';
  };
  await click();
  while (jobs.length && !marks.listeningAt) await advance(Math.min(...jobs.map(job => job.time)));
  assert.ok(marks.listeningAt);
  for (let elapsed = 0; elapsed < spokenMs + 1120; elapsed += 8) {
    await advance(now + 8);
    const samples = new Float32Array(128).fill(elapsed < spokenMs ? 0.04 : 0);
    await act(async () => voice.process(samples));
  }
  await click();
  clock.mock.restore();
  assert.deepEqual(commands, [transcript]);
  assert.deepEqual(voice.errors, []);
  return marks;
}

for (const mode of ['streaming', 'ready']) {
  test('speech response timeline in ' + mode + ' mode', async context => {
    // Sweep every alignment of a 32 ms frame against the original 100 ms packet.
    for (let spokenFrames = 8; spokenFrames <= 32; spokenFrames++) {
      const marks = await measureResponse(context, mode, spokenFrames * 32);
      assert.equal(marks.micAt, 800);
      assert.equal(marks.listeningAt, 880);
      assert.equal(marks.hearingAt, 128);
      assert.equal(marks.finalAt, mode === 'streaming' ? 384 : 640);
      assert.equal(marks.commandAt, mode === 'streaming' ? 640 : 800);
    }
  });
}

test('shared PCM capture still defaults to the ordinary 100 ms packets', async () => {
  const sizes = [];
  const capture = new BrowserPcmCapture(voice.stream, pcm => sizes.push(pcm.length), assert.fail);
  await capture.start();
  for (let i = 0; i < 25; i++) voice.process(new Float32Array(128));
  capture.stop();
  assert.deepEqual(sizes, [1600, 1600]);
});

test('cancelled consent releases a warming detector without opening the microphone', async () => {
  const consent = Promise.withResolvers();
  let detectorReady;
  let micRequests = 0;
  voice.bridge.start = id => { voice.id = id; return consent.promise; };
  voice.startVad = ready => { detectorReady = ready; };
  navigator.mediaDevices.getUserMedia = async () => { micRequests++; return voice.stream; };
  await click();
  assert.equal(typeof detectorReady, 'function');
  await act(async () => consent.resolve('cancelled'));
  await act(async () => detectorReady());
  assert.equal(micRequests, 0);
  assert.equal(voice.closed, 1);
  assert.deepEqual(voice.active, [true, false]);
  assert.deepEqual(voice.errors, []);
});

test('a failed detector never captures audio even if the desktop is ready', async () => {
  voice.startVad = () => { throw new Error('worker startup failed'); };
  await click();
  assert.equal(voice.capture, undefined);
  assert.equal(voice.closed, 1);
  assert.deepEqual(voice.calls, ['start', 'stop']);
  assert.deepEqual(voice.errors, [t.t('chat.jiuwendive.errors.detection')]);
});

test('a short detector stall within the prior 400 ms queue budget still recovers', async () => {
  await click();
  voice.deferVad = true;
  await act(async () => frames(800, 13)); // One in flight and twelve queued.
  assert.equal(voice.closed, 0);
  voice.deferVad = false;
  await act(async () => { voice.releaseVad(); frames(0, 20); });
  assert.deepEqual(voice.commands, ['自然语言指令 1']);
  assert.deepEqual(voice.errors, []);
});

// Give each streaming batch a chance to complete before the next audio frame.
async function liveFrames(level, count) {
  for (let i = 0; i < count; i++) await act(async () => frames(level, 1));
}

function localRecognition(partial, ...finals) {
  voice.mode = 'streaming';
  const recordings = [];
  let parts = [];
  voice.bridge.audio = async (_, pcm, final) => {
    voice.audio.push({ pcm, final });
    parts.push(Buffer.from(pcm.buffer, pcm.byteOffset, pcm.byteLength));
    if (!final) return typeof partial === 'function' ? partial() : partial;
    recordings.push(Buffer.concat(parts));
    parts = [];
    return finals.shift() ?? null;
  };
  return recordings;
}

const sampleBytes = (level, count) => Buffer.from(new Int16Array(count * 512).fill(level).buffer);

test('608 ms of silence and a correction preserve the full sentence and never execute the first phrase', async () => {
  const first = '打开浏览器';
  const corrected = '打开浏览器，不对，改成备忘录';
  const recordings = localRecognition(first, first, corrected);
  await click();
  await liveFrames(900, 22);
  await liveFrames(0, 19);
  assert.deepEqual(recordings, [Buffer.concat([sampleBytes(900, 22), sampleBytes(0, 12)])]);
  assert.deepEqual(voice.commands, []);
  assert.deepEqual(voice.checks, []);
  await liveFrames(720, 14);
  await liveFrames(0, 19);
  assert.deepEqual(voice.commands, []);
  await liveFrames(0, 1);
  assert.equal(recordings.length, 2);
  assert.deepEqual(recordings[1], Buffer.concat([
    sampleBytes(900, 22), sampleBytes(0, 19), sampleBytes(720, 14), sampleBytes(0, 20),
  ]));
  assert.ok(voice.audio.every(({ pcm }) => pcm.length > 0 && pcm.length <= 16_384));
  assert.deepEqual(voice.commands, [corrected]);
  assert.deepEqual(voice.errors, []);
});

test('a confirmed short command can use local preview but cannot run early', async () => {
  const recordings = localRecognition('返回', '返回');
  await click();
  await liveFrames(950, 8);
  await liveFrames(0, 19);
  assert.equal(recordings.length, 1);
  assert.deepEqual(voice.commands, []);
  await liveFrames(0, 1);
  assert.deepEqual(voice.commands, ['返回']);
  assert.deepEqual(voice.checks, []);
  assert.equal(recordings.length, 1);
});

test('a completed short alias shows the action without rewriting its transcript', async () => {
  localRecognition('打开浏览', '打开浏览');
  await click();
  await liveFrames(900, 18);
  assert.deepEqual(voice.phases.at(-1), ['partial', '打开浏览']);
  assert.deepEqual(voice.commands, []);
  await liveFrames(0, 20);
  assert.deepEqual(voice.commands, ['打开浏览']);
  assert.deepEqual(voice.phases.filter(([phase]) => phase === 'running'), [['running', '打开默认浏览器']]);
});

test('an uncertain first syllable does not warm up another model during speculative decoding', async () => {
  const clips = localRecognition('找开浏览器', '打开浏览器');
  await click();
  await liveFrames(900, 22);
  await liveFrames(0, 19);
  assert.equal(clips.length, 0);
  await liveFrames(0, 1);
  assert.equal(clips.length, 1);
  assert.deepEqual(voice.commands, ['打开浏览器']);
});

for (const [partial, complete] of [
  ['打开浏览', '打开浏览器'],
  ['请打开 浏 览', '请打开浏览历史'],
  ['查看浏览历', '查看浏览历史'],
]) {
  test('a repeated incomplete browser term waits for the complete recording: ' + partial, async () => {
    const recordings = localRecognition(partial, complete);
    await click();
    await liveFrames(850, 22);
    await liveFrames(0, 19);
    assert.deepEqual(recordings, []);
    assert.deepEqual(voice.commands, []);
    await liveFrames(0, 1);
    assert.deepEqual(recordings, [Buffer.concat([sampleBytes(850, 22), sampleBytes(0, 20)])]);
    assert.deepEqual(voice.commands, [complete]);
  });
}

async function clippedBrowserWord() {
  voice.probability = level => level === 1050 ? 0.05 : undefined;
  await click();
  await liveFrames(850, 22);
  await liveFrames(0, 18);
  await liveFrames(1050, 2);
}

test('a syllable starting inside the browser endpoint is checked independently and replayed once', async () => {
  const recordings = localRecognition('打开浏览', '打开浏览', '七', '打开浏览器');
  await clippedBrowserWord();
  assert.deepEqual(voice.commands, []);
  await liveFrames(1050, 2);
  await liveFrames(950, 6);
  await liveFrames(0, 20);
  assert.deepEqual(voice.checks, ['打开浏览', '七']);
  assert.equal(recordings.length, 3);
  assert.deepEqual(recordings[2], Buffer.concat([
    sampleBytes(850, 22), sampleBytes(0, 18), sampleBytes(1050, 4), sampleBytes(950, 6), sampleBytes(0, 20),
  ]));
  assert.ok(voice.audio.every(({ pcm }) => pcm.length <= 16_384));
  assert.deepEqual(voice.commands, ['打开浏览器']);
  assert.equal(voice.closed, 0);
});

for (const [tail, combined] of [
  ['停止', '打开浏览器'], ['不', '打开浏览器'], ['打开', '打开浏览器'],
  ['七', '打开浏览'], ['七', '打开浏览记录'], ['七', '打开浏览器然后支付'], ['七', '打开谷歌浏览器'],
]) {
  test('a boundary syllable cannot change the action or its arguments: ' + tail + '/' + combined, async () => {
    const recordings = localRecognition('打开浏览', '打开浏览', tail, combined);
    const run = voice.bridge.run;
    voice.bridge.run = async (id, text, stopOnly) => {
      const response = await run(id, text, stopOnly);
      return stopOnly && text === '停止' ? 'voiceStop' : response;
    };
    await clippedBrowserWord();
    await liveFrames(950, 6);
    await liveFrames(0, 20);
    assert.deepEqual(voice.commands, []);
    assert.deepEqual(voice.checks, ['打开浏览', tail]);
    assert.equal(recordings.length, tail === '七' ? 3 : 2);
    assert.equal(voice.calls.includes('stop'), tail === '停止');
  });
}

test('an isolated pulse at the browser endpoint has a bounded wait and no second action', async () => {
  const recordings = localRecognition('打开浏览', '打开浏览');
  await clippedBrowserWord();
  await liveFrames(0, 6);
  assert.deepEqual(voice.commands, ['打开浏览']);
  assert.equal(recordings.length, 1);
  assert.equal(voice.closed, 0);
});

test('a late vowel after a sustained consonant can still cancel the clipped prefix', async () => {
  localRecognition('打开浏览', '打开浏览', '不');
  await clippedBrowserWord();
  await liveFrames(1050, 7);
  await liveFrames(950, 3);
  await liveFrames(0, 20);
  assert.deepEqual(voice.commands, []);
  assert.deepEqual(voice.checks, ['打开浏览', '不']);
  assert.equal(voice.closed, 0);
});

test('a short unresolved tail reports transcription trouble and listens for the next command', async () => {
  localRecognition('打开浏览', '打开浏览', '七', '打开浏览记录', '返回');
  await clippedBrowserWord();
  await liveFrames(950, 6);
  await liveFrames(0, 20);
  assert.deepEqual(voice.commands, []);
  assertListeningAfter('transcription');
  await act(async () => speak());
  assert.deepEqual(voice.commands, ['返回']);
});

test('disabling the session during a browser recheck drops the late result', async () => {
  const late = Promise.withResolvers();
  localRecognition('打开浏览', '打开浏览', '七', late.promise);
  await clippedBrowserWord();
  await liveFrames(950, 6);
  await liveFrames(0, 20);
  assert.equal(voice.audio.filter(entry => entry.final).length, 3);
  await click();
  await act(async () => late.resolve('打开浏览器'));
  assert.deepEqual(voice.commands, []);
});

test('a weak ending below the VAD threshold invalidates a matching preview', async () => {
  const recordings = localRecognition('查看历史', '查看历史', '查看历史记录');
  voice.probability = level => level === 66 ? 0.12 : undefined;
  await click();
  await liveFrames(950, 22);
  await liveFrames(0, 12);
  assert.equal(recordings.length, 1);
  await liveFrames(66, 2);
  await liveFrames(0, 5);
  assert.deepEqual(voice.commands, []);
  await liveFrames(0, 1);
  assert.equal(recordings.length, 2);
  assert.deepEqual(recordings[1], Buffer.concat([
    sampleBytes(950, 22), sampleBytes(0, 12), sampleBytes(66, 2), sampleBytes(0, 6),
  ]));
  assert.deepEqual(voice.commands, ['查看历史记录']);
});

test('steady room noise preserves the single preview and the normal endpoint', async () => {
  const recordings = localRecognition('打开浏览器', '打开浏览器');
  voice.probability = level => level < 80 ? 0.12 : undefined;
  await click();
  await liveFrames(920, 22);
  await liveFrames(28, 12);
  assert.equal(recordings.length, 1);
  await liveFrames(34, 7);
  assert.deepEqual(voice.commands, []);
  await liveFrames(25, 1);
  assert.equal(recordings.length, 1);
  assert.deepEqual(voice.commands, ['打开浏览器']);
});

test('a zero preview budget keeps even stable local commands on the regular endpoint', async () => {
  const recordings = localRecognition('返回', '返回');
  const session = new JiuwenDiveSession(voice.bridge, () => {}, error => {
    if (error) voice.errors.push(error);
  }, 0);
  try {
    await session.start();
    await liveFrames(950, 8);
    await liveFrames(0, 19);
    assert.equal(recordings.length, 0);
    await liveFrames(0, 1);
    assert.deepEqual(recordings, [Buffer.concat([sampleBytes(950, 8), sampleBytes(0, 20)])]);
    assert.deepEqual(voice.commands, ['返回']);
  } finally {
    await session.stop();
  }
  assert.deepEqual(voice.errors, []);
});

test('speech resuming while preview is in flight cannot reuse its late result', async () => {
  const delayed = Promise.withResolvers();
  const recordings = localRecognition('搜上海', delayed.promise, '搜上海，不，搜杭州');
  await click();
  await liveFrames(960, 22);
  await liveFrames(0, 14);
  await liveFrames(780, 10);
  await liveFrames(0, 20);
  assert.equal(recordings.length, 1);
  assert.deepEqual(voice.commands, []);
  await act(async () => delayed.resolve('搜上海'));
  assert.equal(recordings.length, 2);
  assert.deepEqual(recordings[1], Buffer.concat([
    sampleBytes(960, 22), sampleBytes(0, 14), sampleBytes(780, 10), sampleBytes(0, 20),
  ]));
  assert.deepEqual(voice.commands, ['搜上海，不，搜杭州']);
  assert.deepEqual(voice.checks, []);
  assert.deepEqual(voice.errors, []);
});

test('a changing preview is discarded and the full recording determines the single command', async () => {
  const recordings = localRecognition('打开网页', '打开音乐', '打开邮箱');
  await click();
  await liveFrames(850, 22);
  await liveFrames(0, 19);
  assert.deepEqual(voice.commands, []);
  await liveFrames(0, 1);
  assert.equal(recordings.length, 2);
  assert.deepEqual(recordings[1], Buffer.concat([sampleBytes(850, 22), sampleBytes(0, 20)]));
  assert.deepEqual(voice.commands, ['打开邮箱']);
});

test('a disagreement restarts a long local recording during silence without submitting or duplicating audio', async () => {
  const recordings = localRecognition('打开网页', '打开音乐', '打开邮箱');
  await click();
  await liveFrames(850, 142);
  await liveFrames(0, 12);
  assert.equal(recordings.length, 1);
  const previewEnd = voice.audio.length;
  await liveFrames(0, 1);
  const replay = voice.audio.slice(previewEnd);
  assert.ok(replay.length > 1 && replay.every(({ pcm, final }) => !final && pcm.length <= 16_384));
  assert.equal(replay.reduce((n, part) => n + part.pcm.length, 0), (142 + 13) * 512);
  await liveFrames(0, 6);
  assert.deepEqual(voice.commands, []);
  assert.equal(recordings.length, 1);
  await liveFrames(0, 1);
  assert.deepEqual(recordings[1], Buffer.concat([sampleBytes(850, 142), sampleBytes(0, 20)]));
  assert.deepEqual(voice.commands, ['打开邮箱']);
  assert.deepEqual(voice.errors, []);
});

test('a correction after a disputed preview keeps both pauses and uses just one replay', async () => {
  const recordings = localRecognition('找日历', '找日记', '找日历，改成找图片');
  await click();
  await liveFrames(850, 22);
  await liveFrames(0, 19);
  await liveFrames(790, 15);
  await liveFrames(0, 19);
  assert.deepEqual(voice.commands, []);
  assert.equal(recordings.length, 1);
  await liveFrames(0, 1);
  assert.equal(recordings.length, 2);
  assert.deepEqual(recordings[1], Buffer.concat([
    sampleBytes(850, 22), sampleBytes(0, 19), sampleBytes(790, 15), sampleBytes(0, 20),
  ]));
  assert.deepEqual(voice.commands, ['找日历，改成找图片']);
  assert.deepEqual(voice.errors, []);
});

test('stop during a disputed replay discards the remaining packets and any late reply', async () => {
  const recordings = localRecognition('打开网页', '打开音乐');
  const delayed = Promise.withResolvers();
  await click();
  await liveFrames(850, 72);
  await liveFrames(0, 12);
  assert.equal(recordings.length, 1);
  let packets = 0;
  voice.bridge.audio = async () => { packets++; return delayed.promise; };
  await liveFrames(0, 8);
  assert.equal(packets, 1);
  await act(async () => voice.interrupt(voice.id));
  await act(async () => delayed.resolve('打开过期的文档'));
  assert.equal(packets, 1);
  assert.deepEqual(voice.commands, []);
  assert.deepEqual(voice.errors, []);
});

test('an unchanged old fragment or a mixed-language revision waits for one ordinary final', async () => {
  let parts = 0;
  let mixed = false;
  const recordings = localRecognition(() => {
    if (mixed) return '创建 Python 文件';
    return ++parts === 1 ? '打开' : '打开浏览';
  }, '打开浏览器', '创建 Python 文件');
  await click();
  for (let i = 0; i < 2; i++) {
    mixed = i === 1;
    await liveFrames(850, 22);
    await liveFrames(0, 19);
    assert.equal(recordings.length, i);
    await liveFrames(0, 1);
    assert.equal(recordings.length, i + 1);
  }
  assert.deepEqual(voice.commands, ['打开浏览器', '创建 Python 文件']);
  assert.deepEqual(voice.errors, []);
});

test('a newly revised prefix can qualify after a full quiet packet and a matching partial', async () => {
  let parts = 0;
  const recordings = localRecognition(() => ++parts < 4 ? '打开' : '打开浏览器', '打开浏览器');
  await click();
  await liveFrames(850, 20);
  await liveFrames(0, 19);
  assert.equal(recordings.length, 1);
  assert.deepEqual(voice.commands, []);
  await liveFrames(0, 1);
  assert.equal(recordings.length, 1);
  assert.deepEqual(voice.commands, ['打开浏览器']);
});

test('uncertain partials, noisy pauses and long recordings stay on the regular endpoint', async () => {
  let changing = true;
  let n = 0;
  const recordings = localRecognition(() => changing ? String(++n) : '继续', '一', '二', '三');
  voice.probability = level => level === 120 ? 0.1 : undefined;
  await click();
  for (const [i, [spoken, quiet]] of [[22, 0], [22, 120], [190, 0]].entries()) {
    await liveFrames(890, spoken);
    await liveFrames(quiet, 19);
    assert.equal(recordings.length, i);
    await liveFrames(quiet, 1);
    assert.equal(recordings.length, i + 1);
    assert.equal(recordings[i].length, (spoken + 20) * 1024);
    changing = false;
  }
  assert.deepEqual(voice.commands, ['一', '二', '三']);
});

test('a late preview checks for a stop before joining successive unsubmitted speech', async () => {
  const delayed = Promise.withResolvers();
  localRecognition('打开浏览器', delayed.promise, '再搜一下杭州天气');
  await click();
  await liveFrames(960, 22);
  await liveFrames(0, 20);
  await act(async () => speak());
  assert.deepEqual(voice.commands, []);
  await act(async () => delayed.resolve('打开浏览器'));
  assert.deepEqual(voice.checks, ['打开浏览器', '再搜一下杭州天气']);
  assert.deepEqual(voice.commands, ['打开浏览器\n再搜一下杭州天气']);
  assert.deepEqual(voice.errors, []);
});

test('interrupting during local preview drops even a late final and the queued endpoint', async () => {
  const delayed = Promise.withResolvers();
  const recordings = localRecognition('打开浏览器', delayed.promise);
  await click();
  await liveFrames(960, 22);
  await liveFrames(0, 20);
  assert.equal(recordings.length, 1);
  await act(async () => voice.interrupt(voice.id));
  await act(async () => delayed.resolve('打开浏览器'));
  assert.deepEqual(voice.commands, []);
  assert.deepEqual(voice.checks, []);
  assert.equal(voice.closed, 3);
  assert.deepEqual(voice.errors, []);
});

// Exercise webRequest and its development logger with the actual ASR call.
// Hold the handshake until the test decides which side of Stop it belongs on.
async function useMemoryTransport() {
  const requests = [];
  const logs = [];
  class VoiceSocket extends EventTarget {
    static OPEN = 1;
    readyState = 0;
    constructor() { super(); voice.socket = this; }
    open() { this.readyState = VoiceSocket.OPEN; this.onopen(); }
    send(raw) {
      const request = JSON.parse(raw);
      requests.push(request);
      const response = { type: 'res', id: request.id, ok: true, payload: { text: '私密语音内容' } };
      this.onmessage({ data: JSON.stringify(response) });
    }
    close(code, reason) {
      this.readyState = 3;
      this.onclose({ code, reason, wasClean: true });
      this.dispatchEvent(new Event('close'));
    }
  }
  for (const [key, value] of Object.entries({
    WebSocket: VoiceSocket,
    localStorage: dom.window.localStorage,
    fetch: async (url, options) => {
      logs.push({ url, body: JSON.parse(options.body) });
      return new Response();
    },
  })) {
    originals.set(key, Object.getOwnPropertyDescriptor(globalThis, key));
    Object.defineProperty(globalThis, key, { value, configurable: true });
  }
  const { webClient, webRequest } = await import(pathToFileURL(clientFile));
  voice.client = webClient;
  voice.request = webRequest;
  return { requests, logs };
}

test('two complete utterances survive a single Escape until the desktop signals a stop', async () => {
  assert.equal(button().getAttribute('aria-label'), t.t('chat.jiuwendive.open'));
  await click();
  await act(async () => { frames(0, 100); frames(200, 3); frames(0, 20); });
  assert.equal(voice.clips.length, 0);
  await act(async () => speak());
  await act(async () => speak());
  assert.deepEqual(voice.commands, ['自然语言指令 1', '自然语言指令 2']);
  const clip = voice.clips[0];
  assert.equal(clip.toString('ascii', 0, 4), 'RIFF');
  assert.equal(clip.readUInt32LE(24), 16000);
  assert.equal(clip.readUInt16LE(22), 1);
  assert.equal(clip.readUInt32LE(40), clip.length - 44);
  assert.equal(clip.readInt16LE(clip.length - 42 * 1024), 960);
  assert.equal(clip.readInt16LE(clip.length - 20 * 1024), 0);
  assert.equal(document.querySelector('[role=status]').textContent, t.t('chat.jiuwendive.listening'));
  await act(async () => window.dispatchEvent(new window.KeyboardEvent('keydown', { key: 'Escape' })));
  assert.deepEqual(voice.calls, ['start']);
  assert.equal(voice.closed, 0);
  await act(async () => voice.interrupt(voice.id));
  assert.deepEqual(voice.active, [true, false]);
  assert.deepEqual(voice.calls, ['start', 'stop']);
  assert.equal(voice.closed, 3);
  assert.equal(voice.interrupt, null);
  assert.equal(voice.takeover, null);
});

test('a notice stays visible while listening, never enters task traffic and clears on the next onset', async () => {
  const { requests, logs } = await useMemoryTransport();
  const notice = '已创建文件「项目说明.md」';
  voice.bridge.run = async (_, text) => {
    voice.commands.push(text);
    return voice.commands.length === 1 ? { notice } : 'done';
  };
  await click();
  await act(async () => speak());
  await act(async () => voice.socket.open());
  await act(async () => frames(0, 150));
  assert.deepEqual(voice.phases.at(-1), ['notice', notice]);
  assert.equal(diveStatus().dataset.variant, 'notice');
  assert.equal(diveStatus().textContent, notice + ' · 正在听');
  assert.equal(diveStatus().querySelector('span').title, diveStatus().textContent);
  assert.equal(button().getAttribute('aria-pressed'), 'true');
  assert.deepEqual(voice.active, [true]);
  assert.equal(voice.closed, 0);
  await act(async () => frames(960, 4));
  assert.equal(diveStatus().dataset.variant, 'hearing');
  assert.ok(!diveStatus().textContent.includes(notice));
  await act(async () => { frames(960, 18); frames(0, 20); });
  assert.equal(diveStatus().dataset.variant, 'listening');
  assert.deepEqual(voice.commands, ['私密语音内容', '私密语音内容']);
  assert.deepEqual(voice.calls, ['start']);
  assert.deepEqual(requests.map(request => request.method), ['task.asr.transcribe', 'task.asr.transcribe']);
  assert.ok(!JSON.stringify([requests, logs]).includes(notice));
  assert.deepEqual(voice.errors, []);
});

test('a local build notice is literal, preserves uncertainty and disappears on stop', async () => {
  await act(async () => { await t.changeLanguage('en'); });
  const notice = 'Build started for <demo> & tools. Result not verified.';
  voice.mode = 'streaming';
  voice.bridge.run = async () => ({ notice });
  await click();
  await act(async () => speak());
  assert.equal(diveStatus().textContent, notice + ' · Listening');
  assert.equal(diveStatus().querySelector('demo'), null);
  assert.deepEqual(voice.phases.at(-1), ['notice', notice]);
  assert.deepEqual(voice.clips, []);
  assert.deepEqual(voice.checks, []);
  await click();
  assert.equal(diveStatus(), null);
  assert.equal(voice.closed, 3);
  assert.deepEqual(voice.active, [true, false]);
  assert.deepEqual(voice.errors, []);
});

test('a superseded notice cannot replace a question and the answer can produce a fresh notice', async () => {
  const late = Promise.withResolvers();
  const question = '需要查看哪个扩展？';
  const notice = '已启用此扩展';
  const results = [late.promise, { question }, { notice }];
  voice.bridge.run = async (_, text) => { voice.commands.push(text); return results.shift(); };
  await click();
  await act(async () => speak());
  await act(async () => speak());
  await act(async () => late.resolve({ notice: '过期的结果' }));
  assert.deepEqual(voice.phases.at(-1), ['question', question]);
  assert.equal(diveStatus().dataset.variant, 'question');
  assert.equal(voice.phases.some(([phase]) => phase === 'notice'), false);
  await act(async () => speak());
  assert.deepEqual(voice.phases.at(-1), ['notice', notice]);
  assert.equal(diveStatus().dataset.variant, 'notice');
  assert.deepEqual(voice.calls, ['start', 'pause']);
  assert.deepEqual(voice.errors, []);
});

test('queued speech is not submitted after a desktop stop during a task', async () => {
  const task = Promise.withResolvers();
  const pause = Promise.withResolvers();
  voice.bridge.run = async (_, command) => { voice.commands.push(command); return task.promise; };
  voice.bridge.pause = () => pause.promise;
  await click();
  await act(async () => speak());
  await act(async () => speak());
  assert.equal(voice.clips.length, 1);
  await act(async () => voice.interrupt(voice.id));
  await act(async () => { task.resolve('interrupted'); pause.resolve(true); });
  assert.deepEqual(voice.commands, ['自然语言指令 1']);
  assert.deepEqual(voice.errors, []);
  assert.equal(voice.closed, 3);
});

test('remounting the composer preserves the same live session and its stop control', async () => {
  await click();
  const id = voice.id;
  await act(async () => root.render(null));
  assert.equal(voice.closed, 0);
  await act(async () => speak());
  await render(true, 'b');
  assert.equal(voice.id, id);
  assert.equal(button().getAttribute('aria-pressed'), 'true');
  assert.equal(diveStatus().dataset.variant, 'listening');
  assert.ok(voice.active.every(Boolean));
  await act(async () => speak());
  assert.deepEqual(voice.commands, ['自然语言指令 1', '自然语言指令 2']);
  assert.deepEqual(voice.calls, ['start']);
  await click();
  assert.deepEqual(voice.calls, ['start', 'stop']);
  assert.equal(voice.active.at(-1), false);
  assert.equal(voice.closed, 3);
});

test('pagehide invalidates a late transcript and releases capture even with the composer unmounted', async () => {
  const asr = Promise.withResolvers();
  let signal;
  voice.request = (_method, _params, options) => { signal = options.signal; return asr.promise; };
  await click();
  await act(async () => speak());
  assert.equal(signal.aborted, false);
  await act(async () => root.render(null));
  assert.equal(signal.aborted, false);
  await act(async () => window.dispatchEvent(new window.Event('pagehide')));
  assert.equal(signal.aborted, true);
  await act(async () => asr.resolve({ text: '迟到的结果' }));
  assert.deepEqual(voice.commands, []);
  assert.equal(voice.closed, 3);
  await render(true, 'b');
  assert.equal(button().getAttribute('aria-pressed'), 'false');
});

test('development WebSocket logs keep ASR metadata without recording audio or the transcript', async () => {
  const { requests, logs } = await useMemoryTransport();
  await click();
  await act(async () => speak());
  await act(async () => voice.socket.open());
  assert.equal(requests.length, 1);
  const { id, method, params } = requests[0];
  assert.equal(method, 'task.asr.transcribe');
  assert.equal(Buffer.from(params.audio_base64, 'base64').toString('ascii', 0, 4), 'RIFF');
  assert.deepEqual(voice.commands, ['私密语音内容']);
  const traffic = logs.filter(log => log.url === '/__dev/ws-log').map(log => log.body);
  assert.deepEqual(traffic.filter(entry => entry.direction === 'outgoing').map(entry => entry.data), [
    { type: 'req', id, method },
  ]);
  assert.deepEqual(traffic.filter(entry => entry.direction === 'incoming').map(entry => entry.data), [
    { type: 'res', id, ok: true },
  ]);
  assert.ok(!JSON.stringify(logs).includes(params.audio_base64));
  assert.doesNotMatch(JSON.stringify(logs), /audio_base64|私密语音内容/);
});

test('stopping before the WebSocket is ready prevents sending or logging the queued recording', async () => {
  const { requests, logs } = await useMemoryTransport();
  await click();
  await act(async () => speak());
  assert.equal(voice.client.getState(), 'connecting');
  await click();
  await act(async () => voice.socket.open());
  assert.equal(voice.client.getState(), 'ready');
  assert.deepEqual(requests, []);
  assert.ok(!logs.some(log => log.body.direction === 'outgoing'));
  assert.deepEqual(voice.commands, []);
  assert.deepEqual(voice.errors, []);
  assert.equal(voice.closed, 3);
});

test('a continuous listening session releases the abort listener after each successful transcription', async () => {
  const { requests } = await useMemoryTransport();
  const request = voice.request;
  const signals = [];
  voice.request = (method, params, options) => {
    signals.push(options.signal);
    return request(method, params, options);
  };
  await click();
  for (let i = 0; i < 15; i++) {
    await act(async () => speak());
    if (i === 0) await act(async () => voice.socket.open());
    assert.equal(requests.length, i + 1);
    assert.equal(signals[i], signals[0]);
    assert.equal(signals[i].aborted, false);
    assert.equal(getEventListeners(signals[i], 'abort').length, 0);
  }
  assert.equal(voice.commands.length, 15);
  await click();
  assert.equal(signals[0].aborted, true);
});

test('stopping during audio encoding prevents even starting the transcription request', async context => {
  let finish;
  const read = FileReader.prototype.readAsDataURL;
  context.mock.method(FileReader.prototype, 'readAsDataURL', function (blob) {
    finish = () => read.call(this, blob);
  });
  await click();
  await act(async () => speak());
  assert.equal(typeof finish, 'function');
  await click();
  await act(async () => finish());
  assert.deepEqual(voice.clips, []);
  assert.deepEqual(voice.commands, []);
  assert.deepEqual(voice.errors, []);
});

test('stop while permission is pending immediately closes any late microphone', async () => {
  const mic = Promise.withResolvers();
  navigator.mediaDevices.getUserMedia = () => mic.promise;
  await click();
  await click();
  await act(async () => mic.resolve(voice.stream));
  assert.equal(voice.capture, undefined);
  assert.equal(voice.closed, 2);
  assert.deepEqual(voice.commands, []);
});

test('missing setup or skipped transcription cannot trigger an action', async () => {
  await render(false);
  await click();
  assert.deepEqual(voice.calls, []);
  assert.deepEqual(voice.errors.splice(0), [t.t('chat.jiuwendive.errors.setup')]);
  await render();
  const request = voice.request;
  voice.request = async () => ({ skipped: true, text: 'ignore this' });
  await click();
  await act(async () => speak());
  assert.deepEqual(voice.commands, []);
  assertListeningAfter('transcription');
  voice.request = request;
  await act(async () => speak());
  assert.deepEqual(voice.commands, ['自然语言指令 1']);
});

test('turning ASR off mid-session clears the recording indicator and stops capture', async () => {
  await click();
  await render(false);
  assert.equal(button().getAttribute('aria-pressed'), 'false');
  assert.deepEqual(voice.active, [true, false]);
  assert.equal(voice.closed, 3);
  assert.equal(voice.errors.length, 1);
});

test('losing the microphone still tears down capture without submitting partial audio', async () => {
  await click();
  await act(async () => { frames(800, 10); voice.track.onended(); });
  assert.equal(button().getAttribute('aria-pressed'), 'false');
  assert.deepEqual(voice.clips, []);
  assert.deepEqual(voice.commands, []);
  assert.equal(voice.closed, 3);
  assert.deepEqual(voice.errors, [t.t('chat.jiuwendive.errors.microphone')]);
});

function captureClock(context) {
  let now = 0;
  context.mock.method(performance, 'now', () => now);
  context.mock.timers.enable({ apis: ['setTimeout'] });
  return (ms, fire = true) => act(async () => {
    now += ms;
    if (fire) context.mock.timers.tick(ms);
  });
}

test('a missing PCM stream clears partial speech once and resumes the same microphone context', async context => {
  const advance = captureClock(context);
  voice.mode = 'streaming';
  const audio = voice.bridge.audio;
  voice.bridge.audio = async (id, pcm, final) => {
    await audio(id, pcm, final);
    return final ? '新指令' : '打开浏览';
  };
  await click();
  const resume = context.mock.method(voice.context, 'resume', async () => { voice.context.state = 'running'; });
  await liveFrames(920, 22);
  assert.deepEqual(voice.phases.at(-1), ['partial', '打开浏览']);
  voice.context.state = 'suspended';
  await advance(2401);
  assertListeningAfter('detection');
  assert.equal(resume.mock.callCount(), 1);
  await advance(60_000);
  assert.equal(voice.resets, 1);
  assert.equal(voice.phases.filter(([phase]) => phase === 'retry').length, 1);
  assert.deepEqual(voice.commands, []);
  assert.deepEqual(voice.checks, []);
  assert.ok(voice.audio.every(packet => !packet.final));
  voice.audio = [];
  // Ignore a resumed tail until a real endpoint, then accept the fresh sentence.
  await act(async () => { frames(810, 8); frames(0, 20); });
  assert.deepEqual(voice.audio, []);
  await act(async () => speak());
  assert.deepEqual(voice.commands, ['新指令']);
  assert.deepEqual(voice.calls, ['start']);
  assert.equal(voice.closed, 0);
});

test('returning packets cannot finalize a stale preview before a delayed timer', async context => {
  const advance = captureClock(context);
  const preview = Promise.withResolvers();
  const recordings = localRecognition('旧指令', preview.promise, '新指令');
  await click();
  await liveFrames(910, 22);
  await liveFrames(0, 12);
  assert.equal(recordings.length, 1);
  await advance(3000, false);
  await act(async () => frames(0, 8));
  assertListeningAfter('detection');
  await act(async () => preview.resolve('旧指令'));
  await advance(6000);
  assert.equal(voice.resets, 1);
  assert.deepEqual(voice.commands, []);
  await act(async () => speak());
  assert.deepEqual(voice.commands, ['新指令']);
});

test('returning silence cannot release a previous command waiting on a tentative onset', async context => {
  const advance = captureClock(context);
  const previous = Promise.withResolvers();
  localRecognition('', previous.promise, '新指令');
  await click();
  await act(async () => { speak(); frames(910, 2); });
  await act(async () => previous.resolve('旧指令'));
  assert.deepEqual(voice.checks, ['旧指令']);
  await advance(3000);
  await act(async () => frames(0, 20));
  assertListeningAfter('detection');
  assert.deepEqual(voice.commands, []);
  await act(async () => speak());
  assert.deepEqual(voice.commands, ['新指令']);
});

test('a muted track producing zeros cannot turn a partial into a final command', async context => {
  const advance = captureClock(context);
  voice.mode = 'streaming';
  await click();
  await liveFrames(950, 18);
  assert.equal(voice.phases.at(-1)[0], 'partial');
  await act(async () => {
    voice.track.muted = true;
    voice.track.onmute();
    frames(0, 80);
  });
  await advance(3000);
  assertListeningAfter('detection');
  assert.equal(voice.resets, 1);
  assert.ok(voice.audio.every(packet => !packet.final));
  assert.deepEqual(voice.commands, []);
  await act(async () => {
    voice.track.muted = false;
    voice.track.onunmute();
    frames(0, 20);
    speak();
  });
  assert.deepEqual(voice.commands, ['本机识别结果']);
  await click();
  assert.equal(voice.track.onmute, null);
});

test('a disconnected stop candidate cannot close the session and unmute retries a refused resume', async context => {
  const advance = captureClock(context);
  await click();
  voice.context.state = 'interrupted';
  const resume = context.mock.method(voice.context, 'resume', async () => {
    if (voice.context.state === 'interrupted') throw new Error('still interrupted');
    voice.context.state = 'running';
  });
  await act(async () => frames(940, 5));
  await advance(3000);
  assertListeningAfter('detection');
  assert.equal(resume.mock.callCount(), 1);
  voice.context.state = 'suspended';
  await act(async () => voice.track.onunmute());
  assert.equal(resume.mock.callCount(), 2);
  assert.equal(voice.context.state, 'running');
  assert.equal(voice.resets, 1);
  await act(async () => { frames(0, 20); speak(); });
  assert.deepEqual(voice.checks, []);
  assert.deepEqual(voice.commands, ['自然语言指令 1']);
  await click();
  assert.equal(voice.track.onunmute, null);
});

test('idle time, continuing audio, running commands and manual stop have no capture timeout', async context => {
  const advance = captureClock(context);
  const task = Promise.withResolvers();
  voice.bridge.run = async () => task.promise;
  await click();
  await advance(60_000);
  assert.equal(voice.phases.at(-1)[0], 'listening');
  await act(async () => frames(870, 12));
  await advance(1500);
  await act(async () => frames(870, 12));
  await advance(1400);
  assert.equal(voice.phases.at(-1)[0], 'hearing');
  await act(async () => frames(0, 20));
  await advance(60_000);
  assert.equal(voice.phases.at(-1)[0], 'running');
  await act(async () => frames(820, 2));
  await advance(3000);
  await act(async () => frames(0, 20));
  assert.equal(voice.phases.at(-1)[0], 'running');
  assert.deepEqual(voice.calls, ['start']);
  await act(async () => task.resolve('done'));
  await act(async () => frames(940, 12));
  await click();
  await advance(60_000);
  assert.equal(voice.resets, 0);
  assert.deepEqual(voice.calls, ['start', 'stop']);
  assert.equal(voice.closed, 3);
});

test('a VAD overflow discards partial speech and realigns the next PCM with the retained worker frame', async () => {
  await click();
  await act(async () => { frames(800, 10); voice.deferVad = true; frames(0, 14); });
  assertListeningAfter('detection');
  voice.deferVad = false;
  await act(async () => voice.releaseVad());
  assert.deepEqual(voice.clips, []);
  await act(async () => speak());
  assert.deepEqual(voice.commands, ['自然语言指令 1']);
  assert.deepEqual(voice.clips[0].subarray(44), Buffer.concat([sampleBytes(960, 22), sampleBytes(0, 20)]));
});

test('a full queue drops every old phrase, then accepts a new command without reopening', async () => {
  const asr = Promise.withResolvers();
  const request = voice.request;
  let signal;
  voice.request = (_, __, options) => { signal = options.signal; return asr.promise; };
  await click();
  await act(async () => speak());
  await act(async () => { speak(); speak(); speak(); });
  assertListeningAfter('backlog');
  assert.equal(signal.aborted, true);
  voice.request = request;
  await act(async () => speak());
  await act(async () => asr.resolve({ text: '迟到的指令' }));
  assert.deepEqual(voice.commands, ['自然语言指令 1']);
  assert.deepEqual(voice.checks, []);
  assert.deepEqual(voice.calls, ['start']);
});

test('takeover aborts pending recognition and holds only fresh speech until reset succeeds', async () => {
  const asr = Promise.withResolvers();
  const reset = Promise.withResolvers();
  const request = voice.request;
  let signal;
  voice.request = (_, __, options) => { signal = options.signal; return asr.promise; };
  voice.bridge.resetAudio = async () => { voice.resets++; return reset.promise; };
  await click();
  await act(async () => speak());
  await act(async () => speak());
  await act(async () => voice.takeover('other-session'));
  assert.equal(signal.aborted, false);
  assert.equal(voice.resets, 0);
  await act(async () => { voice.takeover(voice.id); voice.takeover(voice.id); });
  assertListeningAfter('interrupted');
  assert.equal(signal.aborted, true);
  assert.equal(voice.resets, 1);
  voice.request = request;
  await act(async () => speak());
  assert.deepEqual(voice.clips, []);
  await act(async () => reset.resolve(true));
  assert.deepEqual(voice.commands, ['自然语言指令 1']);
  await act(async () => asr.resolve({ text: '旧指令' }));
  assert.deepEqual(voice.commands, ['自然语言指令 1']);
  assert.deepEqual(voice.checks, []);
  assert.deepEqual(voice.calls, ['start']);
  assert.equal(diveStatus().dataset.variant, 'listening');
});

test('takeover pauses a running task once and a late failure cannot erase the new question', async () => {
  const task = Promise.withResolvers();
  const pause = Promise.withResolvers();
  const question = '哪一个？';
  voice.bridge.run = async (_, command) => {
    voice.commands.push(command);
    return voice.commands.length === 1 ? task.promise : { question };
  };
  voice.bridge.pause = async () => { voice.calls.push('pause'); return pause.promise; };
  await click();
  await act(async () => speak());
  await act(async () => { voice.takeover(voice.id); speak(); });
  assert.deepEqual(voice.calls, ['start', 'pause']);
  assert.equal(voice.clips.length, 1);
  await act(async () => pause.resolve(true));
  assert.equal(voice.resets, 1);
  await act(async () => task.reject(new Error('old transport')));
  assert.deepEqual(voice.commands, ['自然语言指令 1', '自然语言指令 2']);
  assert.deepEqual(voice.phases.at(-1), ['question', question]);
  await act(async () => voice.takeover(voice.id));
  assertListeningAfter('interrupted');
  assert.equal(voice.resets, 2);
});

test('a manual cut during VAD inference discards old frames and the remainder of that sentence', async () => {
  await click();
  voice.deferVad = true;
  await act(async () => { frames(710, 10); voice.takeover(voice.id); });
  voice.deferVad = false;
  await act(async () => { voice.releaseVad(); frames(710, 12); frames(0, 20); });
  assertListeningAfter('interrupted');
  assert.deepEqual(voice.clips, []);
  await act(async () => speak());
  assert.deepEqual(voice.clips[0].subarray(44), Buffer.concat([sampleBytes(960, 22), sampleBytes(0, 20)]));
  assert.deepEqual(voice.commands, ['自然语言指令 1']);
});

test('a local preview awaiting a result cannot be replayed after manual takeover', async () => {
  const stale = Promise.withResolvers();
  const recordings = localRecognition('旧指令', stale.promise, '新指令');
  await click();
  await liveFrames(750, 22);
  await liveFrames(0, 20);
  assert.equal(recordings.length, 1);
  await act(async () => { voice.takeover(voice.id); speak(); });
  await act(async () => stale.resolve('旧指令'));
  assert.deepEqual(voice.commands, ['新指令']);
  assert.deepEqual(voice.checks, []);
  assert.equal(voice.resets, 1);
  assert.equal(recordings.length, 2);
  assert.deepEqual(recordings[1], Buffer.concat([sampleBytes(960, 22), sampleBytes(0, 20)]));
  assert.deepEqual(voice.errors, []);
});

test('a spoken veto during the stop check drops the entire group of unsubmitted phrases', async () => {
  const run = voice.bridge.run;
  voice.bridge.run = async (id, text, stopOnly) => {
    const result = await run(id, text, stopOnly);
    return stopOnly && voice.checks.length === 2 ? 'interrupted' : result;
  };
  await click();
  await act(async () => { speak(); speak(); speak(); });
  assertListeningAfter('interrupted');
  assert.deepEqual(voice.checks, ['自然语言指令 1', '自然语言指令 2']);
  assert.deepEqual(voice.commands, []);
  await act(async () => speak());
  assert.deepEqual(voice.commands, ['自然语言指令 3']);
});

test('an overlong segment cannot turn its final seconds into a separate command', async () => {
  await click();
  await act(async () => { frames(880, 1080); frames(0, 20); });
  assertListeningAfter('tooLong');
  assert.deepEqual(voice.clips, []);
  await act(async () => speak());
  assert.deepEqual(voice.clips[0].subarray(44), Buffer.concat([sampleBytes(960, 22), sampleBytes(0, 20)]));
  assert.deepEqual(voice.commands, ['自然语言指令 1']);
});

test('a local decoding error drops the partial stream before admitting another utterance', async () => {
  voice.mode = 'streaming';
  const audio = voice.bridge.audio;
  voice.bridge.audio = async () => null;
  await click();
  await act(async () => frames(760, 12));
  assertListeningAfter('transcription');
  assert.equal(voice.resets, 1);
  voice.bridge.audio = audio;
  await act(async () => { frames(760, 22); frames(0, 20); });
  assert.deepEqual(voice.audio, []);
  await act(async () => speak());
  assert.deepEqual(voice.commands, ['本机识别结果']);
});

test('failed remote recognition cancels the queued correction even on an older bridge', async () => {
  const asr = Promise.withResolvers();
  const request = voice.request;
  delete voice.bridge.resetAudio;
  voice.request = () => asr.promise;
  await click();
  await act(async () => { speak(); speak(); });
  await act(async () => asr.reject(new Error('remote service unavailable')));
  assertListeningAfter('transcription');
  voice.request = request;
  await act(async () => speak());
  assert.deepEqual(voice.commands, ['自然语言指令 1']);
  assert.deepEqual(voice.checks, []);
});

for (const blocked of ['transcription', 'stop check', 'candidate']) {
  test('the queue deadline releases a stalled ' + blocked + ' without dispatching stale speech', async context => {
    const late = Promise.withResolvers();
    const request = voice.request;
    const run = voice.bridge.run;
    let signal;
    context.mock.timers.enable({ apis: ['setTimeout'] });
    voice.request = async (_, __, options) => {
      signal = options.signal;
      return blocked === 'transcription' ? late.promise : { text: '原始请求' };
    };
    if (blocked === 'stop check') voice.bridge.run = () => late.promise;
    await click();
    await act(async () => { speak(); if (blocked !== 'transcription') frames(900, 1); });
    assert.equal(signal.aborted, false);
    await act(async () => context.mock.timers.tick(20_001));
    assertListeningAfter('backlog');
    assert.equal(signal.aborted, true);
    voice.request = request;
    voice.bridge.run = run;
    await act(async () => { frames(0, 20); speak(); });
    await act(async () => late.resolve(blocked === 'transcription' ? { text: '迟到的指令' } : 'superseded'));
    assert.deepEqual(voice.commands, ['自然语言指令 1']);
    assert.equal(diveStatus().dataset.variant, 'listening');
  });
}

test('a damaged local stream cannot continue on a bridge unable to reset its decoder', async () => {
  voice.mode = 'streaming';
  delete voice.bridge.resetAudio;
  voice.bridge.audio = async () => null;
  await click();
  await act(async () => speak());
  assert.deepEqual(voice.commands, []);
  assert.deepEqual(voice.calls, ['start', 'stop']);
  assert.deepEqual(voice.errors, [t.t('chat.jiuwendive.errors.offline')]);
});

for (const outcome of ['failed', 'rejected', 'cancelled', 'timeout']) {
  test('no action escapes an incomplete decoder reset, ' + outcome, async context => {
    const reset = Promise.withResolvers();
    context.mock.timers.enable({ apis: ['setTimeout'] });
    voice.mode = 'streaming';
    voice.bridge.resetAudio = () => reset.promise;
    await click();
    await act(async () => { voice.takeover(voice.id); speak(); });
    assert.deepEqual(voice.audio, []);
    if (outcome === 'cancelled') await click();
    if (outcome === 'timeout') await act(async () => context.mock.timers.tick(20_001));
    await act(async () => {
      if (outcome === 'rejected' || outcome === 'cancelled') reset.reject(new Error('decoder unavailable'));
      else reset.resolve(outcome !== 'failed');
    });
    assert.deepEqual(voice.audio, []);
    assert.deepEqual(voice.commands, []);
    assert.deepEqual(voice.calls, ['start', 'stop']);
    assert.equal(voice.takeover, null);
    assert.equal(voice.closed, 3);
    assert.deepEqual(voice.errors, outcome === 'cancelled' ? [] : [t.t('chat.jiuwendive.errors.offline')]);
  });
}

for (const result of ['blocked', 'interrupted', 'uncertain', 'rejected', 'busy', 'exception']) {
  test('a task returning ' + result + ' keeps listening without replaying the action', async () => {
    if (result === 'busy') await act(async () => { await t.changeLanguage('en'); });
    voice.bridge.run = async (_, command) => {
      voice.commands.push(command);
      if (voice.commands.length > 1) return 'done';
      if (result === 'exception') throw new Error('transport lost the reply');
      return result;
    };
    await click();
    await act(async () => speak());
    await act(async () => frames(0, 70));
    assertListeningAfter(result === 'exception' ? 'uncertain' : result);
    assert.deepEqual(voice.commands, ['自然语言指令 1']);
    await act(async () => speak());
    assert.deepEqual(voice.commands, ['自然语言指令 1', '自然语言指令 2']);
    assert.equal(diveStatus().dataset.variant, 'listening');
    assert.deepEqual(voice.calls, ['start']);
  });
}

test('a packet that expires while dispatching an earlier VAD result invalidates the PCM buffer', async context => {
  let clock = 500;
  let deliver = false;
  context.mock.method(performance, 'now', () => deliver ? clock++ : 0);
  voice.deferVad = true;
  await click();
  await act(async () => {
    frames(960, 2);
    // The first result is still valid at 500 ms. Its queued successor is
    // already 501 ms old when the worker checks the queue again.
    deliver = true;
    voice.releaseVad();
  });
  assertListeningAfter('detection');
  assert.deepEqual(voice.clips, []);
  voice.deferVad = false;
  deliver = false;
  await act(async () => { frames(0, 20); speak(); });
  assert.deepEqual(voice.commands, ['自然语言指令 1']);
});

test('late speech onset retains soft consonants, bounds noisy candidates and splits streaming IPC', async () => {
  voice.mode = 'streaming';
  voice.probability = level => level === 91 ? 0.25 : undefined;
  await click();
  await act(async () => {
    // One candidate every 256 ms never confirms speech, even after 35 s.
    for (let i = 0; i < 140; i++) {
      frames(400, 1);
      frames(0, 7);
    }
    frames(0, 80);
    frames(91, 30);
    frames(960, 22);
    frames(0, 20);
  });
  assert.equal(voice.audio.filter(entry => entry.final).length, 1);
  assert.equal(voice.audio.at(-1).final, true);
  assert.ok(voice.audio.every(({ pcm }) => pcm.length > 0 && pcm.buffer.byteLength <= 16_384 * 2));
  const samples = voice.audio.flatMap(({ pcm }) => Array.from(pcm));
  assert.ok(samples.length <= (65 + 14 + 20) * 512);
  assert.deepEqual(samples.slice(-72 * 512), [
    ...Array(30 * 512).fill(91), ...Array(22 * 512).fill(960), ...Array(20 * 512).fill(0),
  ]);
  assert.deepEqual(voice.commands, ['本机识别结果']);
  assert.ok(voice.phases.some(([phase, detail]) => phase === 'partial' && detail === '正在识别'));
  assert.deepEqual(voice.errors, []);
});

test('an ending and three new voiced frames in one packet hold the first phrase without duplication', async () => {
  await click();
  await act(async () => {
    frames(700, 12);
    frames(0, 19);
    const packet = new Int16Array(4 * 512);
    packet.fill(1100, 512);
    voice.capture(packet);
  });
  assert.deepEqual(voice.commands, []);
  await act(async () => { frames(1100, 9); frames(0, 20); });
  const expected = level => Buffer.from(new Int16Array(32 * 512).fill(level, 0, 12 * 512).buffer);
  assert.deepEqual(voice.clips.map(wav => wav.subarray(44)), [expected(700), expected(1100)]);
  assert.deepEqual(voice.checks, ['自然语言指令 1', '自然语言指令 2']);
  assert.deepEqual(voice.commands, ['自然语言指令 1\n自然语言指令 2']);
});

test('a later utterance during transcription supersedes the incomplete request and checks stop first', async () => {
  const first = Promise.withResolvers();
  let requests = 0;
  voice.request = async () => ++requests === 1 ? first.promise : { text: '再搜索明天的天气' };
  await click();
  await act(async () => speak());
  await act(async () => speak());
  assert.deepEqual(voice.commands, []);
  await act(async () => first.resolve({ text: '打开浏览器' }));
  assert.deepEqual(voice.checks, ['打开浏览器', '再搜索明天的天气']);
  assert.deepEqual(voice.commands, ['打开浏览器\n再搜索明天的天气']);
});

test('a pending stop wins over a later command before the next transcription begins', async () => {
  voice.bridge.run = async (_, text, stopOnly) => {
    if (stopOnly) voice.checks.push(text);
    else voice.commands.push(text);
    return 'voiceStop';
  };
  await click();
  await act(async () => { speak(); speak(); });
  assert.equal(voice.clips.length, 1);
  assert.deepEqual(voice.checks, ['自然语言指令 1']);
  assert.deepEqual(voice.commands, []);
  assert.equal(voice.closed, 3);
  assert.deepEqual(voice.errors, []);
});

for (const count of [1, 2, 3]) {
  test('a late command must wait behind ' + count + ' candidate frames of a spoken stop', async () => {
    const first = Promise.withResolvers();
    localRecognition('', first.promise, '停下来');
    const run = voice.bridge.run;
    voice.bridge.run = async (id, text, stopOnly) => {
      const result = await run(id, text, stopOnly);
      return stopOnly && text === '停下来' ? 'voiceStop' : result;
    };
    await click();
    await act(async () => speak());
    await act(async () => frames(900, count));
    await act(async () => first.resolve('运行当前文件'));
    assert.deepEqual(voice.commands, []);
    assert.deepEqual(voice.checks, ['运行当前文件']);
    await act(async () => { frames(900, 10); frames(0, 20); });
    assert.deepEqual(voice.commands, []);
    assert.deepEqual(voice.checks, ['运行当前文件', '停下来']);
    assert.deepEqual(voice.calls, ['start', 'stop']);
    assert.equal(voice.closed, 3);
    assert.deepEqual(voice.errors, []);
  });
}

test('an isolated noise candidate releases the preceding late command exactly once', async () => {
  const first = Promise.withResolvers();
  localRecognition('', first.promise);
  await click();
  await act(async () => speak());
  await act(async () => frames(900, 1));
  await act(async () => first.resolve('打开日历'));
  assert.deepEqual(voice.commands, []);
  await act(async () => frames(0, 9));
  assert.deepEqual(voice.commands, []);
  await act(async () => frames(0, 32));
  assert.deepEqual(voice.commands, ['打开日历']);
  assert.deepEqual(voice.errors, []);
});

test('manual cancellation releases an unresolved onset and drops the late transcript', async () => {
  const first = Promise.withResolvers();
  localRecognition('', first.promise);
  await click();
  await act(async () => speak());
  await act(async () => frames(900, 1));
  await act(async () => first.resolve('打开日历'));
  await click();
  assert.deepEqual(voice.commands, []);
  assert.deepEqual(voice.calls, ['start', 'stop']);
  assert.deepEqual(voice.errors, []);
  assert.equal(voice.closed, 3);
});

test('a late stop is checked immediately even while a fresh onset remains tentative', async () => {
  const first = Promise.withResolvers();
  localRecognition('', first.promise);
  voice.bridge.run = async (_, text, stopOnly) => {
    if (stopOnly) voice.checks.push(text);
    else voice.commands.push(text);
    return 'voiceStop';
  };
  await click();
  await act(async () => speak());
  await act(async () => frames(900, 1));
  await act(async () => first.resolve('停止'));
  assert.deepEqual(voice.commands, []);
  assert.deepEqual(voice.checks, ['停止']);
  assert.deepEqual(voice.calls, ['start', 'stop']);
});

test('a short candidate goes only to the stop detector, even with a full pre-roll buffer', async () => {
  voice.mode = 'streaming';
  voice.probability = level => level === 250 ? 0.6 : undefined;
  await click();
  await act(async () => { frames(0, 100); frames(250, 3); frames(900, 2); frames(0, 20); });
  assert.deepEqual(voice.checks, ['本机识别结果']);
  assert.deepEqual(voice.commands, []);
  assert.equal(voice.audio.filter(entry => entry.final).length, 1);
  assert.ok(voice.audio.every(({ pcm }) => pcm.length <= 16_384));
  assert.equal(voice.closed, 0);
  await act(async () => speak());
  assert.deepEqual(voice.commands, ['本机识别结果']);
});

test('one high-confidence frame in a five-frame word can interrupt but cannot trigger a new action', async () => {
  voice.mode = 'streaming';
  voice.probability = level => level === 250 ? 0.72 : undefined;
  await click();
  await act(async () => { frames(250, 1); frames(900, 1); frames(250, 3); frames(0, 20); });
  assert.deepEqual(voice.checks, ['本机识别结果']);
  assert.deepEqual(voice.commands, []);
  assert.equal(voice.audio.filter(entry => entry.final).length, 1);
  assert.equal(voice.closed, 0);
});

test('an interrupted task cannot overwrite a newer question or suppress its answer', async () => {
  const task = Promise.withResolvers();
  voice.bridge.run = async (_, command) => {
    voice.commands.push(command);
    if (voice.commands.length === 1) return task.promise;
    if (voice.commands.length === 2) return { question: '选择哪个窗口？' };
    return 'done';
  };
  await click();
  await act(async () => speak());
  await act(async () => speak());
  await act(async () => task.resolve({ question: '旧的问题' }));
  assert.deepEqual(voice.calls, ['start', 'pause']);
  assert.equal(voice.closed, 0);
  assert.equal(document.querySelector('[role=status]').textContent, t.t('chat.jiuwendive.question', {
    command: '选择哪个窗口？',
  }));
  await act(async () => speak());
  assert.deepEqual(voice.commands, ['自然语言指令 1', '自然语言指令 2', '自然语言指令 3']);
  assert.equal(document.querySelector('[role=status]').textContent, t.t('chat.jiuwendive.listening'));
});

test('late streaming audio is ignored after stopping, including the remaining pre-roll fragments', async () => {
  voice.mode = 'streaming';
  const firstPacket = Promise.withResolvers();
  voice.bridge.audio = async (_, pcm, final) => {
    voice.audio.push({ pcm, final });
    return firstPacket.promise;
  };
  await click();
  await act(async () => { frames(0, 100); speak(); });
  await click();
  await act(async () => firstPacket.resolve('迟到的指令'));
  assert.equal(voice.audio.length, 1);
  assert.equal(voice.audio[0].final, false);
  assert.deepEqual(voice.commands, []);
  assert.deepEqual(voice.checks, []);
  assert.equal(voice.closed, 3);
});

test('repeated speech during a pause preserves the queue without replaying the interrupted request', async () => {
  const task = Promise.withResolvers();
  const pause = Promise.withResolvers();
  const run = voice.bridge.run;
  voice.bridge.run = async (id, text, stopOnly) => {
    if (voice.commands.length) return run(id, text, stopOnly);
    voice.commands.push(text);
    return task.promise;
  };
  voice.bridge.pause = async () => { voice.calls.push('pause'); return pause.promise; };
  await click();
  await act(async () => speak());
  await act(async () => { speak(); speak(); });
  assert.deepEqual(voice.calls, ['start', 'pause']);
  assert.equal(voice.clips.length, 1);
  await act(async () => { task.resolve('superseded'); pause.resolve(true); });
  assert.deepEqual(voice.checks, ['自然语言指令 2', '自然语言指令 3']);
  assert.deepEqual(voice.commands, ['自然语言指令 1', '自然语言指令 2\n自然语言指令 3']);
  assert.deepEqual(voice.errors, []);
});

for (const outcome of ['acknowledged', 'rejected', 'cancelled']) {
  test('streaming preserves the full interruption through a 2944 ms pause, ' + outcome, async () => {
    const task = Promise.withResolvers();
    const pause = Promise.withResolvers();
    const recordings = localRecognition('', '上一句', '重新打开日历');
    const run = voice.bridge.run;
    voice.bridge.run = async (id, text, stopOnly) => {
      if (voice.commands.length) return run(id, text, stopOnly);
      voice.commands.push(text);
      return task.promise;
    };
    voice.bridge.pause = async () => { voice.calls.push('pause'); return pause.promise; };
    await click();
    await act(async () => speak());
    // Four voiced frames trigger the pause. Its 3 s acknowledgement budget
    // must not be cut short by buffering the following 92 × 32 ms.
    await act(async () => frames(1100, 96));
    assert.deepEqual(voice.calls, ['start', 'pause']);
    assert.equal(recordings.length, 1);
    const previous = voice.audio.length;
    if (outcome === 'cancelled') await click();
    await act(async () => { task.resolve('superseded'); pause.resolve(outcome !== 'rejected'); });
    if (outcome === 'acknowledged') {
      await act(async () => frames(0, 20));
      assert.deepEqual(voice.commands, ['上一句', '重新打开日历']);
      assert.deepEqual(recordings[1], Buffer.concat([
        sampleBytes(0, 4), sampleBytes(1100, 96), sampleBytes(0, 20),
      ]));
      assert.ok(voice.audio.every(({ pcm }) => pcm.length <= 16_384));
      assert.deepEqual(voice.errors, []);
      return;
    }
    assert.deepEqual(voice.commands, ['上一句']);
    assert.equal(voice.audio.length, previous);
    if (outcome === 'rejected') {
      assertListeningAfter('interrupted');
      assert.deepEqual(voice.calls, ['start', 'pause']);
      assert.equal(voice.resets, 1);
      await act(async () => { frames(0, 20); speak(); });
      assert.deepEqual(voice.commands, ['上一句', '重新打开日历']);
      assert.deepEqual(recordings[1], Buffer.concat([sampleBytes(960, 22), sampleBytes(0, 20)]));
      return;
    }
    assert.deepEqual(voice.calls, ['start', 'pause', 'stop']);
    assert.equal(voice.closed, 3);
    assert.deepEqual(voice.errors, []);
  });
}

test('the streaming queue limit drops the entire overrun including its unrecognized tail', async () => {
  const blocked = Promise.withResolvers();
  voice.mode = 'streaming';
  const audio = voice.bridge.audio;
  voice.bridge.audio = () => blocked.promise;
  await click();
  await act(async () => frames(1000, 8));
  await act(async () => frames(1000, 76));
  assertListeningAfter('backlog');
  voice.bridge.audio = audio;
  await act(async () => { frames(1000, 15); frames(0, 20); });
  assert.deepEqual(voice.audio, []);
  await act(async () => speak());
  await act(async () => blocked.resolve('迟到的结果'));
  assert.deepEqual(voice.commands, ['本机识别结果']);
  assert.deepEqual(voice.calls, ['start']);
  assert.equal(voice.resets, 1);
});

test('a brief stop interrupts running work before the short transcript is finalized', async () => {
  voice.mode = 'streaming';
  const task = Promise.withResolvers();
  voice.bridge.audio = async (_, _pcm, final) => {
    if (!final) return '过时的中间结果';
    return voice.commands.length ? '停一下' : '打开应用';
  };
  voice.bridge.run = async (_, text, stopOnly) => {
    if (stopOnly) {
      voice.checks.push(text);
      return 'voiceStop';
    }
    voice.commands.push(text);
    return task.promise;
  };
  await click();
  await act(async () => speak());
  await act(async () => frames(900, 4));
  assert.deepEqual(voice.calls, ['start', 'pause']);
  assert.deepEqual(voice.checks, []);
  await act(async () => { task.resolve('superseded'); frames(0, 20); });
  assert.deepEqual(voice.commands, ['打开应用']);
  assert.deepEqual(voice.checks, ['停一下']);
  assert.deepEqual(voice.calls, ['start', 'pause', 'stop']);
  assert.equal(voice.closed, 3);
  assert.deepEqual(voice.errors, []);
});
