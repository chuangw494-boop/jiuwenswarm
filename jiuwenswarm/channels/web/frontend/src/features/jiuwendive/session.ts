import type { JiuwenDiveBridge } from '../../types/electron';
import type { SpeechDetection } from '../../utils/speechDetection/sileroVad';
import { transcribeTaskAudio } from '../taskAsr/useTaskAsr';
import { BrowserPcmCapture } from '../voice/pcmCapture';

const SAMPLE_RATE = 16_000;
const FRAME = 512; // One Silero v5 decision per 32 ms of mono PCM.
const FRAME_MS = (FRAME * 1000) / SAMPLE_RATE;
const BATCH_FRAMES = 6;
const VAD_QUEUE_PACKETS = Math.floor(400 / FRAME_MS); // Preserve the 4 × 100 ms queue budget.
const PRE_ROLL = 64 * FRAME;
const MAX_IPC_SAMPLES = 16_384;
const MAX_WAIT_MS = 20_000;
const MAX_REPLAY_SAMPLES = 6 * SAMPLE_RATE;
const CAPTURE_GAP_MS = 2_400;
const BROWSER_PREFIX = /(?:浏|浏览|浏览记|浏览历|浏览历史记)[。.!！…]*$/;
const BROWSER_TAIL = /^(?:请你?|麻烦你?)?(?:帮我|给我)?(?:打开|启动|唤起|切换到|切到)(?:一下|一个|个)?(?:(?:系统)?(?:默认的?)?|谷歌|苹果|微软|火狐)浏览$/;
const EDGE_SAMPLES = 3 * FRAME;

interface LocalPreview {
  expected: string;
  result?: string;
}

interface SpeechBatch {
  chunk: Int16Array;
  preview?: LocalPreview;
  prefix?: Int16Array;
}

export type JiuwenDiveStatus =
  | 'starting'
  | 'listening'
  | 'hearing'
  | 'partial'
  | 'transcribing'
  | 'running'
  | 'question'
  | 'retry'
  | 'notice';
export type JiuwenDiveError = 'setup' | 'microphone' | 'detection' | 'transcription' | 'backlog' | 'tooLong'
  | 'offline' | 'busy' | 'rejected' | 'interrupted' | 'uncertain' | 'model' | 'speechModel' | 'permissions' | 'blocked';

function wav(samples: Int16Array): Blob {
  const buffer = new ArrayBuffer(44 + samples.byteLength);
  const view = new DataView(buffer);
  const label = (at: number, text: string) =>
    new Uint8Array(buffer, at, text.length).set(new TextEncoder().encode(text));
  label(0, 'RIFF');
  view.setUint32(4, buffer.byteLength - 8, true);
  label(8, 'WAVEfmt ');
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true);
  view.setUint16(22, 1, true);
  view.setUint32(24, SAMPLE_RATE, true);
  view.setUint32(28, SAMPLE_RATE * 2, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  label(36, 'data');
  view.setUint32(40, samples.byteLength, true);
  samples.forEach((sample, i) => view.setInt16(44 + i * 2, sample, true));
  return new Blob([buffer], { type: 'audio/wav' });
}

/** The worker is asynchronous. Cut at the detected frame, not at the newest microphone packet. */
class Utterance {
  private samples = new Int16Array(30 * SAMPLE_RATE + PRE_ROLL);
  private offset = 0;
  private length = 0;
  private stale = 0;
  private sent = 0;
  private previousPartial?: string;
  private previewEligible = false;
  private stable = false;
  private quietMs = 0;
  private quietLevel = 0;
  private riseAt = -Infinity;
  private previewAttempted = false;
  private preview?: LocalPreview;

  append(pcm: Int16Array) {
    if (this.length + pcm.length > this.samples.length) return false;
    this.samples.set(pcm, this.length);
    this.length += pcm.length;
    return true;
  }

  reset(queuedFrames?: number) {
    // A manual cut leaves all undelivered decisions in flight. A VAD resync
    // invalidates those decisions and retains only its reported queue.
    this.length = queuedFrames === undefined ? this.length - this.offset : queuedFrames * FRAME;
    this.stale = this.length;
    this.offset = 0;
    this.sent = 0;
    this.previousPartial = undefined;
    this.preview = undefined;
    this.riseAt = -Infinity;
  }

  skipFrame(discarding: boolean) {
    if (!this.stale && !discarding) return false;
    this.stale = Math.max(0, this.stale - FRAME);
    this.offset += FRAME;
    this.discard(this.offset);
    return true;
  }

  partial(text: string, silenceMs: number) {
    if (this.previousPartial !== text) {
      // Paraformer can repeat an unfinished prefix for several packets. A
      // revision must include a full quiet batch before it can become stable.
      // Mixed-script terms may require a second acoustic pass at finalization.
      const mixed = /[a-z]/i.test(text) && /[\u3400-\u9fff]/.test(text);
      // The same clipped prefix can survive both a partial and a speculative flush.
      const compact = text.replace(/\s+/g, '');
      // A disputed opening verb must not start a second model on a partial.
      const disputed = /^(?!打开|启动|唤起)..浏览器$/.test(compact);
      const clipped = disputed || BROWSER_PREFIX.test(compact);
      this.previewEligible = !mixed && !clipped &&
        (this.previousPartial === undefined || silenceMs >= BATCH_FRAMES * FRAME_MS);
    }
    this.stable = this.previewEligible && this.previousPartial === text;
    this.previousPartial = text;
  }

  detect(
    { state, level, probability, silenceMs }: SpeechDetection,
    stream: boolean,
    previewAfterMs: number,
    batchFrames: number,
  ): SpeechBatch | false | undefined {
    if (this.offset + FRAME > this.length) return false;
    this.offset += FRAME;
    if (state === 'started') {
      this.previousPartial = undefined;
      this.previewEligible = false;
      this.stable = false;
      this.quietMs = 0;
      this.quietLevel = 0;
      this.riseAt = -Infinity;
      this.previewAttempted = false;
    }
    if (stream && (state === 'active' || state === 'ended')) {
      // A soft ending can be below the speech gate but louder than the recent
      // pause. Preserve it for the ordinary final without extending the gate.
      const rise = this.quietMs >= 3 * FRAME_MS && level > Math.max(16, this.quietLevel * 1.5);
      if (rise) this.riseAt = this.offset;
      const quiet = silenceMs > 0 && probability < 0.35 && level < 80 && !rise;
      if (quiet && !this.preview) this.quietLevel = this.quietMs ? (this.quietLevel * 3 + level) / 4 : level;
      this.quietMs = quiet ? this.quietMs + FRAME_MS : 0;
      const changed = this.preview?.result !== undefined && this.preview.result !== this.preview.expected;
      if (this.preview && (!quiet || changed)) {
        // A preview resets the local decoder. On disagreement, stream the
        // original PCM again during the remaining silence, never submit early.
        this.preview = undefined;
        this.sent = 0;
      }
    }
    if (state === 'ended') {
      if (!this.samples.subarray(0, this.offset).some(value => value !== 0)) return false;
      const preview = this.preview;
      this.preview = undefined;
      const chunk = this.samples.slice(preview ? 0 : this.sent, this.offset);
      // A consonant may already be audible before Silero confirms the next
      // vowel. Keep that edge with the next clip for its independent stop check.
      const overlap = stream && this.offset <= MAX_REPLAY_SAMPLES && this.offset - this.riseAt < EDGE_SAMPLES &&
        BROWSER_TAIL.test(this.previousPartial ?? '') ? EDGE_SAMPLES : 0;
      const prefix = overlap ? this.samples.slice(0, this.offset - overlap) : undefined;
      this.discard(this.offset - overlap);
      this.sent = 0;
      this.riseAt = -Infinity;
      return { chunk, preview, prefix };
    }
    // Overlap local decoding with the last part of the normal silence gate.
    // Never shorten that gate. Limit speculative work to one bounded replay.
    if (this.preview) return;
    if (
      stream &&
      state === 'active' &&
      !this.previewAttempted &&
      this.stable &&
      this.previousPartial &&
      this.offset <= MAX_REPLAY_SAMPLES &&
      previewAfterMs > 0 &&
      this.quietMs >= previewAfterMs
    ) {
      this.previewAttempted = true;
      this.preview = { expected: this.previousPartial };
      return { chunk: this.samples.slice(this.sent, this.offset), preview: this.preview };
    }
    if (stream && (state === 'started' || state === 'active') && this.offset - this.sent >= batchFrames * FRAME) {
      const chunk = this.samples.slice(this.sent, this.offset);
      this.sent = this.offset;
      return { chunk };
    }
    // Confirmation may lag the first syllable by over a second. Keep two
    // seconds even for long noisy candidates, without discarding newer PCM.
    if ((state === 'idle' || state === 'candidate') && this.offset > PRE_ROLL) {
      this.discard(this.offset - PRE_ROLL);
    }
  }

  private discard(count: number) {
    this.samples.copyWithin(0, count, this.length);
    this.offset -= count;
    this.length -= count;
  }
}

export class JiuwenDiveSession {
  readonly id = crypto.randomUUID();
  private readonly controller = new AbortController();
  private recognition = new AbortController();
  private readonly speech = new Utterance();
  private stream?: MediaStream;
  private capture?: BrowserPcmCapture;
  private vad?: { stop(): void };
  private unsubscribe?: () => void;
  private unsubscribeTakeover?: () => void;
  private streaming = false;
  private running?: number;
  private pausing = false;
  private revision = 0;
  private pending = 0;
  private earlier: { text: string; at: number; prefix?: Int16Array }[] = [];
  private edgeFrames = 0;
  private question?: string;
  private speaking = false;
  private discarding = false;
  private possibleStop = false;
  private candidate = false;
  private releaseCandidate?: () => void;
  private voicedFrames = 0;
  private quietFrames = 0;
  private processing = Promise.resolve();
  private deadline?: ReturnType<typeof setTimeout>;
  private captureWatch?: ReturnType<typeof setTimeout>;
  private lastPacketAt = 0;
  private resetting?: Promise<boolean>;

  constructor(
    private bridge: JiuwenDiveBridge,
    private status: (state: JiuwenDiveStatus, detail?: string) => void,
    private ended: (error?: JiuwenDiveError) => void,
    private readonly previewAfterMs = 384,
  ) {}

  private async prepareVad() {
    const { SileroVad } = await import('../../utils/speechDetection/sileroVad');
    if (this.controller.signal.aborted) return;
    const vad = new SileroVad(
      detection => this.detect(detection),
      () => void this.stop('detection'),
      (event, details) => {
        if (event === 'qwen_vad_resync') this.recover('detection', Number(details.queued_count));
      },
      VAD_QUEUE_PACKETS,
    );
    this.vad = vad;
    await vad.start();
    return vad;
  }

  async start() {
    const { signal } = this.controller;
    let failure: JiuwenDiveError = 'offline';
    try {
      this.unsubscribe = this.bridge.onInterrupted(id => {
        if (this.id === id) void this.stop();
      });
      this.unsubscribeTakeover = this.bridge.onTakeover?.((id, reason) => {
        if (this.id === id) this.recover(reason === 'resumed' ? 'resumed' : 'interrupted');
      });
      // Only bundled assets are loaded alongside the desktop consent/startup
      // flow. Neither a microphone nor a capture context is opened until both succeed.
      const starting = this.bridge.start(this.id);
      const detection = this.prepareVad().catch(() => undefined);
      const result = await starting;
      if (signal.aborted) return;
      if (result !== 'ready' && result !== 'streaming') {
        return this.stop(result === 'cancelled' ? undefined : result);
      }
      this.streaming = result === 'streaming';

      const vad = await detection;
      if (signal.aborted) return;
      if (!vad) return this.stop('detection');
      failure = 'microphone';
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      });
      if (signal.aborted) {
        stream.getTracks().forEach(track => track.stop());
        return;
      }
      this.stream = stream;
      const lost = () => void this.stop('microphone');
      const tracks = stream.getAudioTracks();
      if (!tracks.length || tracks.some(track => track.readyState === 'ended')) return lost();
      tracks.forEach(track => {
        track.onended = lost;
        track.onmute = () => this.interruptCapture();
        track.onunmute = () => this.resumeCapture();
      });
      this.capture = new BrowserPcmCapture(
        stream,
        pcm => {
          // A muted device may keep supplying zeros. They are not a real endpoint.
          if (tracks.some(track => track.muted)) return this.interruptCapture();
          const now = performance.now();
          // Returning silence must not complete an old partial or release a
          // queued command waiting on a tentative onset, even before timers run.
          if (now - this.lastPacketAt >= CAPTURE_GAP_MS) this.interruptCapture();
          this.lastPacketAt = now;
          if (!this.speech.append(pcm)) {
            this.recover('tooLong');
            if (!this.speech.append(pcm)) return;
          }
          vad.push(pcm);
        },
        lost,
        FRAME_MS,
      );
      await this.capture.start();
      if (!signal.aborted) this.status('listening');
    } catch {
      await this.stop(failure);
    }
  }

  private cancelQueue() {
    this.recognition.abort();
    clearTimeout(this.deadline);
    this.clearCaptureWatch();
    this.releaseCandidate?.();
    this.earlier = [];
    this.pending = 0;
    this.processing = Promise.resolve();
  }

  private discardSpeech(queuedFrames?: number) {
    // Never turn the tail of a discarded sentence into a new command. If
    // its endpoint already arrived, the next frame can start a fresh one.
    this.discarding ||= this.speaking || this.candidate;
    this.speech.reset(queuedFrames);
    this.speaking = this.candidate = this.possibleStop = false;
    this.edgeFrames = 0;
    this.quietFrames = this.voicedFrames = 0;
  }

  private recover(reason: JiuwenDiveError | 'resumed', queuedFrames?: number) {
    if (this.controller.signal.aborted) return;
    ++this.revision;
    this.cancelQueue();
    this.recognition = new AbortController();
    this.discardSpeech(queuedFrames);
    this.question = undefined;
    this.status('retry', reason);

    const pause = this.running !== undefined;
    this.running = undefined;
    // Capture continues during the reset, but no audio reaches the decoder
    // until the desktop acknowledges isolation from the previous request.
    this.pausing = true;
    this.resetting ??= this.resetAudio(pause).catch(() => false).finally(() => { this.resetting = undefined; });
    const reset = this.resetting;
    this.enqueue(performance.now(), async signal => {
      const ok = await reset;
      if (signal.aborted) return;
      this.pausing = false;
      if (!ok) await this.stop('offline');
    }, true);
  }

  private async resetAudio(pause: boolean) {
    const paused = !pause || await this.bridge.pause(this.id).catch(() => false);
    if (this.controller.signal.aborted) return false;
    // Only the remote path has no persistent decoder on an older bridge.
    return this.bridge.resetAudio?.(this.id) ?? (!this.streaming && paused);
  }

  private enqueue(at: number, work: (signal: AbortSignal) => Promise<void>, resetting = false) {
    const { signal } = this.recognition;
    this.processing = this.processing.then(async () => {
      if (signal.aborted) return;
      const remaining = (this.earlier[0]?.at ?? at) + MAX_WAIT_MS - performance.now();
      const expire = () => {
        if (signal.aborted) return;
        if (resetting) void this.stop('offline');
        else this.recover('backlog');
      };
      if (remaining <= 0) return expire();
      this.deadline = setTimeout(expire, remaining);
      try {
        await work(signal);
      } catch {
        if (signal.aborted) return;
        if (resetting) return this.stop('offline');
        this.recover('transcription');
      } finally {
        if (!signal.aborted) clearTimeout(this.deadline);
      }
    });
  }

  private interruptCapture() {
    if (this.controller.signal.aborted || (!this.speaking && !this.candidate)) return;
    // An isolated noise candidate must not cancel an unrelated action.
    if (this.running === undefined) this.recover('detection');
    else this.discardSpeech();
  }

  private resumeCapture() {
    // Reuse the consented stream. A failed resume can be retried on unmute.
    if (!this.controller.signal.aborted) void this.capture?.resume().catch(() => {});
  }

  private clearCaptureWatch() {
    clearTimeout(this.captureWatch);
    this.captureWatch = undefined;
  }

  private watchCapture() {
    // One timer only while collecting speech. Neither an idle microphone
    // nor a long-running desktop action has an audio delivery deadline.
    const check = () => {
      if ((!this.speaking && !this.candidate) || this.controller.signal.aborted) return;
      const remaining = this.lastPacketAt + CAPTURE_GAP_MS - performance.now();
      if (remaining > 0) {
        this.captureWatch = setTimeout(check, remaining);
        return;
      }
      // Missing PCM cannot be counted as silence or used to finalize a command.
      this.interruptCapture();
      this.resumeCapture();
    };
    this.captureWatch = setTimeout(check, CAPTURE_GAP_MS);
  }

  private beginSpeech() {
    ++this.revision;
    this.clearCaptureWatch();
    this.speaking = true;
    this.watchCapture();
    this.status('hearing');
    if (this.running === undefined) return;
    // Pause once, immediately. Keep the existing audio queue intact if more
    // speech arrives before the interrupted action has acknowledged the pause.
    this.running = undefined;
    this.pausing = true;
    const pause = this.bridge.pause(this.id).catch(() => null);
    this.enqueue(performance.now(), async signal => {
      const ok = await pause;
      if (signal.aborted) return;
      this.pausing = false;
      if (!ok) this.recover(ok === null ? 'uncertain' : 'interrupted');
    });
  }

  private waitForOnset() {
    // Only the head of the serial audio queue can wait here. Keep detecting
    // frames until this candidate becomes speech or falls out of the gate.
    return new Promise<void>(resolve => {
      this.releaseCandidate = () => {
        this.releaseCandidate = undefined;
        resolve();
      };
    });
  }

  private detect(detection: SpeechDetection) {
    if (this.controller.signal.aborted) return;
    const { probability, level, speechMs } = detection;
    let { state } = detection;
    const voiced = probability >= 0.45 && level >= 80;
    if (this.speech.skipFrame(this.discarding)) {
      this.discarding = state !== 'ended' && (state !== 'idle' || voiced);
      return;
    }
    let stopOnly = false;
    this.candidate = false;
    if (state === 'candidate' || state === 'idle') {
      // One-word stops may never reach the normal eight-frame speech gate.
      // Allow these to interrupt, but never send them to the action planner.
      this.voicedFrames = voiced ? this.voicedFrames + 1 : 0;
      const briefSpeech = (speechMs >= 64 && this.voicedFrames >= (this.edgeFrames ? 3 : 4)) ||
        (speechMs >= 32 && this.voicedFrames >= 5);
      if (!this.possibleStop && briefSpeech) {
        this.possibleStop = true;
        this.beginSpeech();
      }
      if (this.edgeFrames) {
        --this.edgeFrames;
        if (this.edgeFrames <= 5 && level < 80 && state === 'idle') this.edgeFrames = 0;
      }
      this.candidate = !this.possibleStop && (voiced || state === 'candidate' || this.edgeFrames > 0);
      if (this.possibleStop) {
        this.quietFrames = voiced ? 0 : this.quietFrames + 1;
        if (this.quietFrames >= 20) {
          state = 'ended';
          stopOnly = true;
        }
      }
    }
    if (state === 'started' && !this.possibleStop) this.beginSpeech();
    if (state === 'ended') {
      this.speaking = false;
      this.clearCaptureWatch();
    }
    if (!this.candidate) this.releaseCandidate?.();
    if (state === 'started' || state === 'ended') {
      this.edgeFrames = 0;
      this.possibleStop = false;
      this.voicedFrames = 0;
      this.quietFrames = 0;
    }
    const batch = this.speech.detect(
      stopOnly ? { ...detection, state } : detection,
      this.streaming,
      this.pending === 0 ? this.previewAfterMs : 0,
      // The worker has up to 3 s to acknowledge a pause. Batch blocked
      // packets in pairs so the 12-slot queue covers that interval. A final
      // always flushes immediately, and normal streaming keeps its cadence.
      this.pausing ? 2 * BATCH_FRAMES : BATCH_FRAMES,
    );
    if (batch === false) return this.recover('detection');
    if (!batch) return;
    const { chunk, preview, prefix } = batch;
    if (prefix && !stopOnly) {
      // Allow 160 ms for a vowel, or up to 320 ms if the consonant is
      // still audible. A short candidate can only interrupt or be rechecked.
      this.edgeFrames = 10;
      this.candidate = true;
      this.watchCapture();
    }
    const final = state === 'ended';
    if (!this.revision) return this.recover('detection');
    const revision = this.revision;
    const at = performance.now();
    if (++this.pending > (this.streaming ? 12 : 3)) return this.recover('backlog');
    this.enqueue(at, async signal => {
      if (final && !this.streaming && revision === this.revision) this.status('transcribing');
      let text: string | null = '';
      if (final && preview && preview.result === preview.expected) {
        // The queued preview has completed, the original endpoint is confirmed
        // and no further speech arrived. A changed result takes the normal path.
        text = preview.result;
      } else if (this.streaming) {
        for (let i = 0; i < chunk.length; i += MAX_IPC_SAMPLES) {
          const part = chunk.length <= MAX_IPC_SAMPLES ? chunk : chunk.slice(i, i + MAX_IPC_SAMPLES);
          const endOfBatch = i + part.length === chunk.length;
          const last = (final || !!preview) && endOfBatch;
          text = await this.bridge.audio(this.id, part, last);
          if (signal.aborted) return;
          if (text === null || (last && !text.trim())) return this.recover('transcription');
          if (!last && revision === this.revision && !stopOnly) {
            if (endOfBatch) this.speech.partial(text, detection.silenceMs);
            if (text) this.status('partial', text);
          }
        }
        if (preview && !final) preview.result = text;
      } else {
        text = await transcribeTaskAudio(wav(chunk), signal);
        if (signal.aborted) return;
      }
      this.pending--;
      if (!final) return;
      if (!text) return this.recover('transcription');
      const oldest = this.earlier[0]?.at ?? at;
      if (performance.now() - oldest > MAX_WAIT_MS) return this.recover('backlog');
      if (stopOnly || revision !== this.revision || this.candidate || this.earlier.length) {
        // Check each utterance on its own before joining. A standalone stop
        // can lose that meaning once it is part of a longer command.
        const result = await this.bridge.run(this.id, text, true).catch(() => 'uncertain' as const);
        if (result === 'voiceStop') return this.stop();
        if (signal.aborted) return;
        if (result !== 'superseded') {
          return this.recover(typeof result === 'string' && result !== 'done' ? result : 'uncertain');
        }
      }
      if (stopOnly) {
        const first = this.earlier.length === 1 ? this.earlier[0] : undefined;
        this.earlier = [];
        // A brief clip never becomes a command. Recheck the original full
        // recording only after BOTH segments have passed the stop check.
        if (first?.prefix && BROWSER_TAIL.test(first.text) && /^(器|七|气)$/.test(text) &&
          revision === this.revision && !this.candidate && first.prefix.length + chunk.length <= MAX_REPLAY_SAMPLES) {
          const joined = new Int16Array(first.prefix.length + chunk.length);
          joined.set(first.prefix);
          joined.set(chunk, first.prefix.length);
          let heard: string | null = null;
          for (let i = 0; i < joined.length; i += MAX_IPC_SAMPLES) {
            const part = joined.slice(i, i + MAX_IPC_SAMPLES);
            heard = await this.bridge.audio(this.id, part, i + part.length === joined.length);
            if (signal.aborted) return;
            if (heard === null) return this.recover('transcription');
          }
          if (revision !== this.revision || this.candidate) return;
          if (heard !== first.text + '器') return this.status('retry', 'transcription');
          void this.act(heard, revision);
          return;
        }
        if (revision === this.revision) this.listen();
        return;
      }
      // A final may arrive while the next word has only one or two voiced
      // frames. Never dispatch through that gap before onset confirmation.
      while (this.candidate && revision === this.revision && !signal.aborted) await this.waitForOnset();
      if (signal.aborted) return;
      if (performance.now() - oldest > MAX_WAIT_MS) return this.recover('backlog');
      if (revision !== this.revision) {
        // Only combine complete, unsubmitted phrases from uninterrupted speech.
        this.earlier.push({ text, at, prefix });
        if (this.earlier.length >= 3) return this.recover('backlog');
        return;
      }
      const command = [...this.earlier.map(item => item.text), text].join('\n');
      this.earlier = [];
      void this.act(command, revision);
    });
  }

  private listen() {
    if (this.question) this.status('question', this.question);
    else this.status('listening');
  }

  private async act(command: string, revision: number) {
    this.running = revision;
    this.question = undefined;
    // Show the selected operation, keeping the original command for the worker.
    const shortLaunch = /^(?:请|帮我|请帮我)?打开浏览$/.test(command);
    this.status('running', shortLaunch ? '打开默认浏览器' : command);
    try {
      const result = await this.bridge.run(this.id, command);
      if (this.controller.signal.aborted) return;
      if (result === 'voiceStop') return this.stop();
      if (revision !== this.revision) return;
      if (typeof result === 'object') {
        if ('notice' in result) {
          // Display only. Capture stays active and the next onset replaces this status.
          this.status('notice', result.notice);
        } else {
          this.question = result.question;
          this.listen();
        }
        return;
      }
      if (result !== 'done' && result !== 'superseded') return this.status('retry', result);
      this.listen();
    } catch {
      if (!this.controller.signal.aborted && revision === this.revision) this.status('retry', 'uncertain');
    } finally {
      if (this.running === revision) this.running = undefined;
    }
  }

  async stop(error?: JiuwenDiveError) {
    if (this.controller.signal.aborted) return;
    this.controller.abort();
    this.cancelQueue();
    this.unsubscribe?.();
    this.unsubscribeTakeover?.();
    this.capture?.stop();
    this.stream?.getTracks().forEach(track => {
      track.onended = null;
      track.onmute = null;
      track.onunmute = null;
      track.stop();
    });
    this.vad?.stop();
    const result = await this.bridge.stop(this.id).catch(() => 'uncertain');
    this.ended(result === 'uncertain' ? 'uncertain' : error);
  }
}
