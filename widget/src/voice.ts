// Real-time voice call client (decision 72). No dependencies; shared by the widget and the admin
// Playground (admin/src/lib/voiceCall.ts is a copy of this file: keep them the same).
//
// Mic → AudioWorklet → 16 kHz PCM16 frames of 100 ms → WebSocket (binary).
// WebSocket binary = the bot's voice, 24 kHz PCM16 → scheduled AudioBuffers; "interrupted" flushes them.

export type VoiceEvent = { type: string; [k: string]: any };
export type VoiceState = "connecting" | "live" | "ended";

const WORKLET = `
class Down extends AudioWorkletProcessor {
  constructor() { super(); this.ratio = sampleRate / 16000; this.acc = 0; this.sum = 0; this.n = 0; this.out = new Int16Array(1600); this.i = 0; }
  process(inputs) {
    const ch = inputs[0] && inputs[0][0];
    if (!ch) return true;
    for (let k = 0; k < ch.length; k++) {
      this.sum += ch[k]; this.n++; this.acc++;
      if (this.acc >= this.ratio) {
        const v = Math.max(-1, Math.min(1, this.sum / this.n));
        this.out[this.i++] = v < 0 ? v * 0x8000 : v * 0x7fff;
        this.acc -= this.ratio; this.sum = 0; this.n = 0;
        if (this.i === this.out.length) { this.port.postMessage(this.out.buffer.slice(0)); this.i = 0; }
      }
    }
    return true;
  }
}
registerProcessor("sb-down", Down);`;

export class VoiceCall {
  private ws: WebSocket | null = null;
  private ctx: AudioContext | null = null;
  private stream: MediaStream | null = null;
  private node: AudioWorkletNode | null = null;
  private playAt = 0;
  private playing: AudioBufferSourceNode[] = [];
  private live = false;
  state: VoiceState = "connecting";
  muted = false;

  constructor(private url: string, private start: Record<string, unknown>,
              private onEvent: (e: VoiceEvent) => void, private onState: (s: VoiceState, why?: string) => void,
              private workletUrl?: string) {}

  async begin(): Promise<void> {
    // Browsers only offer the microphone on https:// pages (and localhost).
    if (!window.isSecureContext || !navigator.mediaDevices?.getUserMedia) return this.finish("insecure");
    try {
      this.stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 } });
    } catch (e) {
      const name = (e as DOMException)?.name;
      return this.finish(name === "NotFoundError" || name === "OverconstrainedError" ? "mic_missing" : name === "NotReadableError" ? "mic_busy" : "mic_denied");
    }
    try {
      this.ctx = new AudioContext();
      await this.loadWorklet(this.ctx);
    } catch {
      return this.finish("audio_error");
    }
    const src = this.ctx.createMediaStreamSource(this.stream);
    this.node = new AudioWorkletNode(this.ctx, "sb-down");
    this.node.port.onmessage = (e) => { if (this.live && !this.muted && this.ws?.readyState === 1) this.ws.send(e.data); };
    src.connect(this.node);
    const ws = new WebSocket(this.url);
    ws.binaryType = "arraybuffer";
    this.ws = ws;
    ws.onopen = () => ws.send(JSON.stringify({ type: "start", ...this.start }));
    ws.onmessage = (m) => {
      if (typeof m.data !== "string") return this.play(m.data as ArrayBuffer);
      let e: VoiceEvent;
      try { e = JSON.parse(m.data); } catch { return; }
      if (e.type === "ready") { this.live = true; this.setState("live"); }
      else if (e.type === "interrupted") this.flush();
      else if (e.type === "ended") return this.finish(e.reason);
      else if (e.type === "error") { this.onEvent(e); return this.finish(e.code || "error"); }
      this.onEvent(e);
    };
    ws.onclose = () => this.finish(this.state === "connecting" ? "error" : "disconnected");
    ws.onerror = () => this.finish("error");
  }

  /** The served file first (works under a strict Content-Security-Policy), then an inline copy. */
  private async loadWorklet(ctx: AudioContext) {
    if (this.workletUrl) {
      try { await ctx.audioWorklet.addModule(this.workletUrl); return; } catch { /* fall back */ }
    }
    const url = URL.createObjectURL(new Blob([WORKLET], { type: "application/javascript" }));
    try { await ctx.audioWorklet.addModule(url); } finally { URL.revokeObjectURL(url); }
  }

  private play(buf: ArrayBuffer) {
    if (!this.ctx || !buf.byteLength) return;
    const pcm = new Int16Array(buf);
    const ab = this.ctx.createBuffer(1, pcm.length, 24000);
    const ch = ab.getChannelData(0);
    for (let i = 0; i < pcm.length; i++) ch[i] = pcm[i] / 0x8000;
    const s = this.ctx.createBufferSource();
    s.buffer = ab;
    s.connect(this.ctx.destination);
    this.playAt = Math.max(this.playAt, this.ctx.currentTime + 0.05);
    s.start(this.playAt);
    this.playAt += ab.duration;
    this.playing.push(s);
    s.onended = () => { this.playing = this.playing.filter((x) => x !== s); };
  }

  /** The caller spoke over the bot: stop its voice at once. */
  private flush() {
    for (const s of this.playing) { try { s.stop(); } catch { /* already stopped */ } }
    this.playing = [];
    this.playAt = 0;
  }

  send(e: VoiceEvent) { if (this.ws?.readyState === 1) this.ws.send(JSON.stringify(e)); }
  confirm(payload: string) { this.send({ type: "confirm", payload }); }
  text(text: string) { this.send({ type: "text", text }); }
  stop() { this.send({ type: "stop" }); this.finish("stopped"); }

  private setState(s: VoiceState, why?: string) { this.state = s; this.onState(s, why); }

  private finish(why: string) {
    if (this.state === "ended") return;
    this.live = false;
    this.flush();
    this.stream?.getTracks().forEach((t) => t.stop());
    this.node?.disconnect();
    this.ctx?.close().catch(() => undefined);
    if (this.ws && this.ws.readyState <= 1) { this.ws.onclose = null; this.ws.close(); }
    this.setState("ended", why);
  }
}

export function wsUrl(base: string, path: string): string {
  const u = new URL(path, base || location.href);
  u.protocol = u.protocol === "https:" ? "wss:" : "ws:";
  return u.toString();
}

/** Plain-language reason a call could not start or ended. */
export const CALL_ENDED_TEXT: Record<string, { en: string; hi: string }> = {
  mic_denied: { en: "The microphone is blocked. Click the lock or microphone icon in the address bar, allow the microphone, and try again.",
                hi: "माइक्रोफ़ोन बंद है। एड्रेस बार में ताले या माइक के निशान पर क्लिक करके माइक्रोफ़ोन की अनुमति दें और फिर से कोशिश करें।" },
  mic_missing: { en: "No microphone was found. Connect one (or check your sound settings) and try again.", hi: "कोई माइक्रोफ़ोन नहीं मिला। माइक्रोफ़ोन लगाकर फिर से कोशिश करें।" },
  mic_busy: { en: "Another app is using the microphone. Close it and try again.", hi: "माइक्रोफ़ोन कोई और ऐप इस्तेमाल कर रहा है। उसे बंद करके फिर से कोशिश करें।" },
  insecure: { en: "Voice needs a secure (https://) page. Open this page with https:// and try again.", hi: "आवाज़ के लिए सुरक्षित (https://) पेज चाहिए।" },
  audio_error: { en: "Your browser could not start audio for the call. Try an up-to-date Chrome, Edge or Safari.", hi: "ब्राउज़र ऑडियो शुरू नहीं कर पाया। नया Chrome, Edge या Safari आज़माएँ।" },
  time: { en: "Call time is up. You can start again.", hi: "कॉल का समय पूरा हुआ। आप फिर से शुरू कर सकते हैं।" },
};
