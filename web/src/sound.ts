/** The sound of one call: what the front desk hears, what it says, and exactly how much of that was played. */

export interface Speech {
  id: number;
  from: number; // characters of the answer
  to: number;
  ms: number;
  last: boolean;
  bridge?: boolean; // said while the answer is still being worked out
}

interface Playing extends Speech {
  source: AudioBufferSourceNode;
  starts: number; // on the audio clock, in seconds
  ends: number;
}

interface Handlers {
  heard: (piece: ArrayBuffer) => void; // 16 kHz audio for the front desk
  played: (id: number) => void; // everything up to this sentence was played
  quiet: (bridge: boolean) => void; // nothing left to play; after a bridge, the answer is still to come
}

const SAY_RATE = 24_000;
let shared: AudioContext | null = null;

/** Browsers allow sound only after a click, so this has to be called from one. */
export async function openAudio(): Promise<AudioContext> {
  if (!shared) {
    shared = new AudioContext({ latencyHint: "interactive" });
    await shared.audioWorklet.addModule("/capture.js");
  }
  if (shared.state !== "running") await shared.resume();
  return shared;
}

/** True when a page that was just opened may already play sound. */
export const mayPlay = () => navigator.userActivation?.hasBeenActive ?? false;

export class Sound {
  private input: GainNode;
  private output: GainNode;
  private capture: AudioWorkletNode;
  private queue: Playing[] = [];
  private caller: AudioBufferSourceNode | null = null;
  private microphone: MediaStream | null = null;
  private lastPlayed = 0;
  private closed = false;

  constructor(
    private ctx: AudioContext,
    private on: Handlers,
  ) {
    this.input = new GainNode(ctx);
    this.output = new GainNode(ctx);
    this.output.connect(ctx.destination);
    this.capture = new AudioWorkletNode(ctx, "capture", {
      numberOfInputs: 1,
      numberOfOutputs: 1,
      channelCount: 1,
      channelCountMode: "explicit",
    });
    this.capture.port.onmessage = (event) => on.heard(event.data as ArrayBuffer);
    this.input.connect(this.capture);
    this.capture.connect(ctx.destination); // it puts out silence, but only connected nodes run
  }

  /** Queues a sentence. Returns in how many ms it will be heard. */
  play(speech: Speech, pcm: ArrayBuffer): number {
    const samples = new Int16Array(pcm);
    const buffer = this.ctx.createBuffer(1, Math.max(1, samples.length), SAY_RATE);
    const channel = buffer.getChannelData(0);
    for (let i = 0; i < samples.length; i++) channel[i] = samples[i] / 32768;
    const source = new AudioBufferSourceNode(this.ctx, { buffer });
    source.connect(this.output);
    const starts = Math.max(this.ctx.currentTime + 0.02, this.queue.at(-1)?.ends ?? 0);
    const item: Playing = { ...speech, source, starts, ends: starts + buffer.duration };
    this.queue.push(item);
    source.onended = () => {
      if (!this.queue.includes(item)) return; // it was stopped
      this.queue = this.queue.filter((other) => other !== item);
      this.lastPlayed = item.id;
      this.on.played(item.id);
      if (item.last && !this.queue.length) this.on.quiet(Boolean(item.bridge)); // else the next sentence is on its way
    };
    source.start(starts);
    return (starts - this.ctx.currentTime + this.delay) * 1000;
  }

  /** How long a sound takes from the program to the ear. */
  private get delay() {
    return this.ctx.outputLatency || this.ctx.baseLatency || 0;
  }

  /** The caller cut in. Says which sentence was playing, and how far it had got. */
  stop(): { id: number; ms: number } {
    const now = this.ctx.currentTime - this.delay;
    const current = this.queue.find((item) => item.ends > now);
    const at = current ? { id: current.id, ms: Math.max(0, (now - current.starts) * 1000) } : { id: this.lastPlayed, ms: 1e9 };
    const stopped = this.queue;
    this.queue = [];
    for (const item of stopped) item.source.stop();
    this.duck(false);
    if (stopped.length) this.on.quiet(stopped.every((item) => item.bridge));
    return at;
  }

  /** Quieter while the caller seems to be saying something. */
  duck(on: boolean) {
    this.output.gain.setTargetAtTime(on ? 0.25 : 1, this.ctx.currentTime, 0.03);
  }

  get speaking() {
    return this.queue.length > 0;
  }

  /** Lets the demo's caller say a line, so that both the visitor and the front desk hear it. */
  async say(url: string): Promise<void> {
    const answer = await fetch(url);
    if (!answer.ok) throw new Error(`${url}: ${answer.status}`);
    const buffer = await this.ctx.decodeAudioData(await answer.arrayBuffer());
    if (this.closed) return; // hung up while the line was loading
    const source = new AudioBufferSourceNode(this.ctx, { buffer });
    source.connect(this.input);
    source.connect(this.ctx.destination);
    this.caller = source;
    await new Promise<void>((done) => {
      source.onended = () => done();
      source.start();
    });
    if (this.caller === source) this.caller = null;
  }

  async useMicrophone(): Promise<void> {
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    });
    if (this.closed) {
      for (const track of stream.getTracks()) track.stop(); // hung up while the browser was asking
      return;
    }
    this.microphone = stream;
    this.caller?.stop();
    new MediaStreamAudioSourceNode(this.ctx, { mediaStream: this.microphone }).connect(this.input);
  }

  dropMicrophone() {
    for (const track of this.microphone?.getTracks() ?? []) track.stop();
    this.microphone = null;
  }

  close() {
    this.closed = true;
    const playing = this.queue;
    this.queue = [];
    for (const item of playing) item.source.stop();
    this.caller?.stop();
    this.dropMicrophone();
    this.capture.port.onmessage = null;
    for (const node of [this.input, this.capture, this.output]) node.disconnect();
  }
}
