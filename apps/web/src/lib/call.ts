/**
 * The sound side of a call with ARIA: finding where he starts and stops
 * talking, and playing her sentences in order.
 *
 * Sound is only kept while he is saying something, and goes only to his own PC.
 */

const RATE = 16000; // what her ears work with
const QUIET_ENDS_S = 1.0; // this much silence means he has finished
const LEAD_IN_S = 0.4; // kept from before he was noticed, or the first word is clipped
const SHORTEST_S = 0.08; // a quick "yes" or "stop" is loud for only 0.15 s; less than this was a click
const LONGEST_S = 45;
const LOUDER_THAN_ROOM = 3;
const FAINTEST = 0.008;

/** Finds one thing he says in a stream of sound blocks. */
export class Listener {
  private room = 0.004;
  private kept: Float32Array[] = [];
  private keptS = 0;
  private spokenS = 0;
  private quietS = 0;
  talking = false;

  constructor(private readonly rate: number) {}

  reset() {
    this.kept = [];
    this.keptS = this.spokenS = this.quietS = 0;
    this.talking = false;
  }

  /** What he said, as soon as he has finished saying it. Otherwise null. */
  feed(block: Float32Array): Float32Array | null {
    const seconds = block.length / this.rate;
    const level = Math.sqrt(block.reduce((sum, x) => sum + x * x, 0) / block.length);
    const loud = level > Math.max(FAINTEST, this.room * LOUDER_THAN_ROOM);
    this.kept.push(block);
    this.keptS += seconds;

    if (!this.talking) {
      if (!loud) this.room = this.room * 0.95 + level * 0.05;
      while (this.keptS - this.kept[0].length / this.rate > LEAD_IN_S) {
        this.keptS -= this.kept.shift()!.length / this.rate;
      }
      if (!loud) return null;
      this.talking = true;
    }
    this.spokenS += loud ? seconds : 0;
    this.quietS = loud ? 0 : this.quietS + seconds;
    if (this.quietS < QUIET_ENDS_S && this.keptS < LONGEST_S) return null;

    const said = this.spokenS >= SHORTEST_S ? join(this.kept) : null;
    // Loud all the way to the limit is a noisy room, so learn that level.
    if (this.keptS >= LONGEST_S) this.room = level;
    this.reset();
    return said;
  }
}

function join(blocks: Float32Array[]): Float32Array {
  const all = new Float32Array(blocks.reduce((n, b) => n + b.length, 0));
  let at = 0;
  for (const block of blocks) {
    all.set(block, at);
    at += block.length;
  }
  return all;
}

/** A plain WAV file at the rate she hears, as base64. */
export function toWav(samples: Float32Array, rate: number): string {
  const step = rate / RATE;
  const length = Math.floor(samples.length / step);
  const view = new DataView(new ArrayBuffer(44 + length * 2));
  const text = (at: number, s: string) => [...s].forEach((c, i) => view.setUint8(at + i, c.charCodeAt(0)));
  text(0, "RIFF");
  view.setUint32(4, 36 + length * 2, true);
  text(8, "WAVEfmt ");
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true);
  view.setUint16(22, 1, true);
  view.setUint32(24, RATE, true);
  view.setUint32(28, RATE * 2, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  text(36, "data");
  view.setUint32(40, length * 2, true);
  for (let i = 0; i < length; i++) {
    // The average of what each new sample replaces, so high sounds do not turn into noise.
    const from = Math.floor(i * step);
    const to = Math.max(from + 1, Math.floor((i + 1) * step));
    let sum = 0;
    for (let j = from; j < to; j++) sum += samples[j];
    view.setInt16(44 + i * 2, Math.max(-1, Math.min(1, sum / (to - from))) * 0x7fff, true);
  }
  const bytes = new Uint8Array(view.buffer);
  let binary = "";
  for (let i = 0; i < bytes.length; i += 0x8000) binary += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(binary);
}

/** Plays her sentences one after another. */
export class Speaker {
  private last: Promise<void> = Promise.resolve();
  private playing: AudioBufferSourceNode | null = null;
  private turn = 0;

  /** `meter` only watches the sound, so the page can show it. */
  constructor(
    private readonly context: AudioContext,
    private readonly meter: AudioNode,
  ) {}

  /** `began` runs when this sentence is first heard. */
  say(mp3: string, began: () => void) {
    const turn = this.turn;
    const sound = this.context.decodeAudioData(Uint8Array.from(atob(mp3), (c) => c.charCodeAt(0)).buffer);
    sound.catch(() => {}); // reported below, when its turn comes
    this.last = this.last.then(async () => {
      const buffer = await sound.catch(() => null);
      if (!buffer || turn !== this.turn) return;
      began();
      await new Promise<void>((done) => {
        const source = this.context.createBufferSource();
        source.buffer = buffer;
        source.connect(this.context.destination);
        source.connect(this.meter);
        source.onended = () => done();
        this.playing = source;
        source.start();
      });
    });
  }

  finished() {
    return this.last;
  }

  hush() {
    this.turn++;
    this.playing?.stop();
    this.playing = null;
  }
}

export type Microphone = { close: () => void };

export async function openMicrophone(
  context: AudioContext,
  heard: (block: Float32Array) => void,
  meter: AudioNode,
): Promise<Microphone> {
  const stream = await navigator.mediaDevices.getUserMedia({
    audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
  });
  const close = () => stream.getTracks().forEach((track) => track.stop());
  try {
    await context.audioWorklet.addModule("/mic-worklet.js");
    const node = new AudioWorkletNode(context, "mic");
    node.port.onmessage = (event: MessageEvent<Float32Array>) => heard(event.data);
    const source = context.createMediaStreamSource(stream);
    source.connect(node);
    source.connect(meter);
    return {
      close() {
        node.port.onmessage = null;
        source.disconnect();
        close();
      },
    };
  } catch (err) {
    close();
    throw err;
  }
}
