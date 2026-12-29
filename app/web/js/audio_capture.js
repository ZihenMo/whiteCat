/** Browser 16kHz Int16 mono PCM capture with race-free PTT, hands-free wake streaming, and live RMS meter. */

const TARGET_SAMPLE_RATE = 16000;

function downsampleToInt16(float32Input, inputRate) {
  if (inputRate === TARGET_SAMPLE_RATE) {
    const out = new Int16Array(float32Input.length);
    for (let i = 0; i < float32Input.length; i++) {
      const s = Math.max(-1, Math.min(1, float32Input[i]));
      out[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
    }
    return out;
  }
  const ratio = inputRate / TARGET_SAMPLE_RATE;
  const newLen = Math.floor(float32Input.length / ratio);
  const out = new Int16Array(newLen);
  let offsetResult = 0;
  let offsetBuffer = 0;
  while (offsetResult < newLen) {
    const nextOffsetBuffer = Math.round((offsetResult + 1) * ratio);
    let accum = 0;
    let count = 0;
    for (let i = offsetBuffer; i < nextOffsetBuffer && i < float32Input.length; i++) {
      accum += float32Input[i];
      count++;
    }
    const sample = count > 0 ? accum / count : 0;
    const clamped = Math.max(-1, Math.min(1, sample));
    out[offsetResult] = clamped < 0 ? clamped * 0x8000 : clamped * 0x7fff;
    offsetResult++;
    offsetBuffer = nextOffsetBuffer;
  }
  return out;
}

export class MicStreamer {
  constructor(socket, onLevel = null) {
    this.socket = socket;
    this.onLevel = onLevel;
    this.audioCtx = null;
    this.mediaStream = null;
    this.processor = null;
    this.source = null;
    this.zeroGain = null;
    this.isActive = false;
    this.mode = null; // "ptt" | "stream" | null
    this.wakeLock = null;
    // Session counter prevents async getUserMedia() race where user releases finger before mic opens
    this._sessionId = 0;
    this._lastLevelEmit = 0;
  }

  static isSupported() {
    return Boolean(navigator.mediaDevices && navigator.mediaDevices.getUserMedia);
  }

  async start(mode = "ptt") {
    if (!MicStreamer.isSupported()) {
      throw new Error("当前非 HTTPS 环境，浏览器禁止网页使用麦克风，请用 https://win-desk.local:8443 访问。");
    }

    // Cancel any previous session cleanly before starting a new one
    if (this.isActive) {
      await this.stop();
    }

    const mySession = ++this._sessionId;

    const stream = await navigator.mediaDevices.getUserMedia({
      audio: {
        channelCount: 1,
        // iOS Safari disables AGC when echoCancellation is off, leaving mic input too quiet for wake detection.
        echoCancellation: true,
        noiseSuppression: true,
        autoGainControl: true,
      },
      video: false,
    });

    // Critical race guard: if stop() was called while awaiting getUserMedia(), abort immediately!
    if (mySession !== this._sessionId) {
      stream.getTracks().forEach((t) => t.stop());
      return false;
    }

    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    const ctx = new AudioCtx();
    if (ctx.state === "suspended") {
      try {
        await Promise.race([
          ctx.resume(),
          new Promise((_, reject) => setTimeout(() => reject(new Error("audio context suspended")), 700)),
        ]);
      } catch (_) {
        try { await ctx.close(); } catch (_) {}
        stream.getTracks().forEach((t) => t.stop());
        if (mySession !== this._sessionId) return false;
        throw new Error("浏览器需要先点按页面授权音频，请按住首页按钮说话");
      }
    }

    if (mySession !== this._sessionId) {
      stream.getTracks().forEach((t) => t.stop());
      try { await ctx.close(); } catch (_) {}
      return false;
    }

    this.mediaStream = stream;
    this.audioCtx = ctx;
    this.source = ctx.createMediaStreamSource(stream);
    this.processor = ctx.createScriptProcessor(2048, 1, 1);
    this.mode = mode;
    this.isActive = true;

    if (mode === "ptt") {
      this.socket.sendJson({ type: "ptt_start" });
    } else if (mode === "stream") {
      this.socket.sendJson({ type: "stream_mode_start" });
      await this._requestWakeLock();
    }

    this.processor.onaudioprocess = (event) => {
      if (!this.isActive || mySession !== this._sessionId) return;
      const input = event.inputBuffer.getChannelData(0);

      // Compute perceptual RMS voice level for vivid live ripple animation (~22Hz)
      const now = performance.now();
      if (this.onLevel && now - this._lastLevelEmit >= 45) {
        this._lastLevelEmit = now;
        let sumSq = 0;
        for (let i = 0; i < input.length; i += 4) {
          sumSq += input[i] * input[i];
        }
        const rms = Math.sqrt(sumSq / (input.length / 4));
        const boosted = Math.max(0, (rms - 0.0022) * 20.0);
        const normalized = Math.min(1, Math.pow(boosted, 0.60));
        this.onLevel(normalized);
      }

      const pcm16 = downsampleToInt16(input, ctx.sampleRate);
      if (pcm16.length > 0) {
        this.socket.sendBinary(pcm16.buffer);
      }
    };

    this.source.connect(this.processor);
    this.zeroGain = ctx.createGain();
    this.zeroGain.gain.value = 0;
    this.processor.connect(this.zeroGain);
    this.zeroGain.connect(ctx.destination);
    return true;
  }

  async stop() {
    // Always bump sessionId so any in-flight start() immediately self-cancels
    this._sessionId++;
    const wasActive = this.isActive;
    const prevMode = this.mode;
    this.isActive = false;
    this.mode = null;

    if (this.onLevel) this.onLevel(0);

    if (wasActive) {
      if (prevMode === "ptt") {
        this.socket.sendJson({ type: "ptt_stop" });
      } else if (prevMode === "stream") {
        this.socket.sendJson({ type: "stream_mode_stop" });
        await this._releaseWakeLock();
      }
    }

    try { if (this.processor) this.processor.disconnect(); } catch (_) {}
    try { if (this.source) this.source.disconnect(); } catch (_) {}
    try { if (this.zeroGain) this.zeroGain.disconnect(); } catch (_) {}
    try { if (this.mediaStream) this.mediaStream.getTracks().forEach((t) => t.stop()); } catch (_) {}
    try { if (this.audioCtx) await this.audioCtx.close(); } catch (_) {}
    this.processor = null;
    this.source = null;
    this.zeroGain = null;
    this.mediaStream = null;
    this.audioCtx = null;
  }

  async _requestWakeLock() {
    try {
      if ("wakeLock" in navigator) {
        this.wakeLock = await navigator.wakeLock.request("screen");
      }
    } catch (_) {}
  }

  async _releaseWakeLock() {
    try {
      if (this.wakeLock) {
        await this.wakeLock.release();
        this.wakeLock = null;
      }
    } catch (_) {}
  }
}
