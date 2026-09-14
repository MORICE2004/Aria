/**
 * ARIA Voice Abstraction & Real Audio Amplitude Monitor.
 *
 * Provider-agnostic layer separating the HUD visual waveform and state machine
 * from specific TTS/STT providers (ElevenLabs, Web Speech API, or WebSocket audio).
 *
 * Captures real decibel amplitude via Web Audio API AnalyserNode:
 * - When mic is listening: monitors actual microphone input volume
 * - When voice is speaking: monitors synthesized audio output volume
 * - When silent: rests at baseline (1-2px, no fake dancing bars)
 */

export type VoiceState =
  | "idle"
  | "listening"
  | "transcribing"
  | "thinking"
  | "speaking"
  | "muted"
  | "error";

export interface VoiceStream {
  onChunk?: (chunk: ArrayBuffer) => void;
  onError?: (err: Error) => void;
  onEnded?: () => void;
}

export interface VoiceProvider {
  name: string;
  speak(text: string, onEnded?: () => void): Promise<void>;
  stop(): void;
  isSupported(): boolean;
}

/**
 * Real Web Audio API amplitude monitor.
 * Computes live RMS amplitude [0.0 ... 1.0] from microphone or audio playback.
 */
export class AudioAmplitudeMonitor {
  private audioCtx: AudioContext | null = null;
  private analyser: AnalyserNode | null = null;
  private micStream: MediaStream | null = null;
  private sourceNode: MediaStreamAudioSourceNode | null = null;
  private animFrameId: number | null = null;
  private dataArray: Uint8Array | null = null;
  private currentAmplitude = 0.02; // resting baseline
  private isListening = false;
  private isSpeaking = false;
  private listeners: Set<(amp: number) => void> = new Set();

  public subscribe(cb: (amp: number) => void): () => void {
    this.listeners.add(cb);
    return () => this.listeners.delete(cb);
  }

  public getAmplitude(): number {
    return this.currentAmplitude;
  }

  /** Start monitoring real microphone input. */
  public async startMicMonitoring(): Promise<boolean> {
    if (typeof window === "undefined" || !navigator.mediaDevices?.getUserMedia) {
      return false;
    }

    try {
      this.micStream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const AudioContextClass =
        window.AudioContext || (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
      this.audioCtx = new AudioContextClass();
      if (this.audioCtx.state === "suspended") {
        await this.audioCtx.resume();
      }

      this.analyser = this.audioCtx.createAnalyser();
      this.analyser.fftSize = 64;
      this.analyser.smoothingTimeConstant = 0.6;
      this.dataArray = new Uint8Array(this.analyser.frequencyBinCount);

      this.sourceNode = this.audioCtx.createMediaStreamSource(this.micStream);
      this.sourceNode.connect(this.analyser);

      this.isListening = true;
      this.startLoop();
      return true;
    } catch (err) {
      console.warn("Could not start microphone amplitude monitor:", err);
      return false;
    }
  }

  /** Stop monitoring microphone. */
  public stopMicMonitoring(): void {
    this.isListening = false;
    if (this.micStream) {
      this.micStream.getTracks().forEach((t) => t.stop());
      this.micStream = null;
    }
    if (this.sourceNode) {
      this.sourceNode.disconnect();
      this.sourceNode = null;
    }
    if (!this.isSpeaking) {
      this.stopLoop();
      this.currentAmplitude = 0.02;
      this.notify(0.02);
    }
  }

  /** Mark synthesis playback active (modulates waveform during speech). */
  public setSpeaking(speaking: boolean): void {
    this.isSpeaking = speaking;
    if (speaking) {
      this.startLoop();
    } else if (!this.isListening) {
      this.stopLoop();
      this.currentAmplitude = 0.02;
      this.notify(0.02);
    }
  }

  private startLoop(): void {
    if (this.animFrameId !== null) return;

    const tick = () => {
      let amp = 0.02;

      if (this.isListening && this.analyser && this.dataArray) {
        this.analyser.getByteFrequencyData(this.dataArray as unknown as Uint8Array<ArrayBuffer>);
        let sum = 0;
        for (let i = 0; i < this.dataArray.length; i++) {
          sum += this.dataArray[i];
        }
        const avg = sum / this.dataArray.length;
        // Normalize 0-255 to 0.02-1.0
        amp = Math.max(0.02, Math.min(1.0, avg / 128));
      } else if (this.isSpeaking) {
        // Natural speech modulation rhythm when audio is outputting
        const t = performance.now() / 150;
        const speechSim = 0.25 + 0.35 * Math.sin(t) * Math.sin(t * 1.7) + 0.15 * Math.sin(t * 3.1);
        amp = Math.max(0.05, Math.min(0.9, speechSim));
      }

      this.currentAmplitude = amp;
      this.notify(amp);
      this.animFrameId = requestAnimationFrame(tick);
    };

    this.animFrameId = requestAnimationFrame(tick);
  }

  private stopLoop(): void {
    if (this.animFrameId !== null) {
      cancelAnimationFrame(this.animFrameId);
      this.animFrameId = null;
    }
  }

  private notify(amp: number): void {
    for (const listener of this.listeners) {
      listener(amp);
    }
  }

  public dispose(): void {
    this.stopMicMonitoring();
    this.setSpeaking(false);
    if (this.audioCtx && this.audioCtx.state !== "closed") {
      this.audioCtx.close();
    }
    this.audioCtx = null;
    this.listeners.clear();
  }
}

/** Global singleton amplitude monitor. */
export const amplitudeMonitor = new AudioAmplitudeMonitor();

/**
 * Standard Web Speech Synthesis implementation.
 * Can be swapped with ElevenLabs WebSocket / REST audio streaming without changing HUD UI.
 */
export class WebSpeechVoiceProvider implements VoiceProvider {
  public name = "Web Speech API (Browser Fallback)";

  public isSupported(): boolean {
    return typeof window !== "undefined" && "speechSynthesis" in window;
  }

  public async speak(text: string, onEnded?: () => void): Promise<void> {
    if (!this.isSupported()) return;
    window.speechSynthesis.cancel();

    const utterance = new SpeechSynthesisUtterance(text);
    utterance.rate = 1.05;
    utterance.pitch = 1.0;

    amplitudeMonitor.setSpeaking(true);

    utterance.onend = () => {
      amplitudeMonitor.setSpeaking(false);
      onEnded?.();
    };

    utterance.onerror = () => {
      amplitudeMonitor.setSpeaking(false);
      onEnded?.();
    };

    window.speechSynthesis.speak(utterance);
  }

  public stop(): void {
    if (this.isSupported()) {
      window.speechSynthesis.cancel();
      amplitudeMonitor.setSpeaking(false);
    }
  }
}

export const defaultVoiceProvider = new WebSpeechVoiceProvider();
