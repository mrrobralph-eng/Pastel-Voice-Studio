/**
 * Microphone recorder with live level meter and timer for consent and reference audio.
 */

export function formatTime(seconds) {
  const s = Math.max(0, Math.floor(seconds || 0));
  const mins = Math.floor(s / 60);
  const secs = s % 60;
  return `${mins}:${secs.toString().padStart(2, "0")}`;
}

export class AudioCapture {
  constructor({ buttonEl, timerEl, levelBarEl, statusEl, previewAudioEl, minSec, label, onCaptured, onError }) {
    this.buttonEl = buttonEl;
    this.timerEl = timerEl;
    this.levelBarEl = levelBarEl;
    this.statusEl = statusEl;
    this.previewAudioEl = previewAudioEl;
    this.minSec = minSec;
    this.label = label;
    this.onCaptured = onCaptured;
    this.onError = onError;

    this.mediaRecorder = null;
    this.stream = null;
    this.audioCtx = null;
    this.analyser = null;
    this.rafId = null;
    this.timerId = null;
    this.startTs = 0;
    this.chunks = [];
    this.isRecording = false;
    this.blob = null;
    this.previewUrl = null;
    this.idleText = buttonEl.textContent;

    this.buttonEl.addEventListener("click", () => this.toggle());
  }

  async toggle() {
    if (this.isRecording) {
      this.stop();
    } else {
      await this.start();
    }
  }

  setFile(file) {
    if (!file) return;
    if (this.isRecording) this.stop();
    this.blob = file;
    this._setPreview(file);
    this.statusEl.textContent = `Loaded file: ${file.name} (${Math.round(file.size / 1024)} KB)`;
    this.onCaptured(file);
  }

  reset() {
    if (this.isRecording) this.stop();
    this.blob = null;
    if (this.previewUrl) {
      URL.revokeObjectURL(this.previewUrl);
      this.previewUrl = null;
    }
    this.previewAudioEl.hidden = true;
    this.previewAudioEl.removeAttribute("src");
    this.timerEl.textContent = "0:00";
    this.levelBarEl.style.width = "0%";
    this.statusEl.textContent = `No ${this.label.toLowerCase()} captured yet (min ${this.minSec.toFixed(1)}s).`;
  }

  _setPreview(blob) {
    if (this.previewUrl) URL.revokeObjectURL(this.previewUrl);
    this.previewUrl = URL.createObjectURL(blob);
    this.previewAudioEl.src = this.previewUrl;
    this.previewAudioEl.hidden = false;
  }

  async start() {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      this.onError("Microphone recording is unavailable in this browser. Please upload an audio file instead.");
      return;
    }

    try {
      this.stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch (err) {
      this.onError(`Microphone permission denied or unavailable (${err.message}). You can upload an audio file instead.`);
      return;
    }

    const mimeCandidates = ["audio/webm;codecs=opus", "audio/webm", "audio/ogg;codecs=opus", "audio/mp4"];
    let mimeType = "";
    if (typeof MediaRecorder !== "undefined") {
      for (const candidate of mimeCandidates) {
        if (MediaRecorder.isTypeSupported(candidate)) {
          mimeType = candidate;
          break;
        }
      }
    }

    this.chunks = [];
    this.mediaRecorder = mimeType
      ? new MediaRecorder(this.stream, { mimeType })
      : new MediaRecorder(this.stream);

    this.mediaRecorder.ondataavailable = (ev) => {
      if (ev.data && ev.data.size > 0) this.chunks.push(ev.data);
    };

    this.mediaRecorder.onstop = () => {
      const durationSec = (Date.now() - this.startTs) / 1000;
      const type = this.mediaRecorder?.mimeType || "audio/webm";
      const ext = type.includes("ogg") ? "ogg" : type.includes("mp4") ? "m4a" : "webm";
      const blob = new Blob(this.chunks, { type });
      const file = new File([blob], `${this.label.toLowerCase().replace(/\s+/g, "_")}.${ext}`, { type });
      this.blob = file;
      this._setPreview(file);
      this.statusEl.textContent = `Recorded ${durationSec.toFixed(1)}s (${Math.round(file.size / 1024)} KB)`;
      this.onCaptured(file);
      this._cleanupStream();
    };

    this._startMeter();
    this.startTs = Date.now();
    this.isRecording = true;
    this.buttonEl.textContent = "Stop Recording";
    this.buttonEl.classList.add("is-recording");
    this.statusEl.textContent = `Recording ${this.label.toLowerCase()}… speak clearly.`;
    this.mediaRecorder.start(200);

    this.timerId = window.setInterval(() => {
      const elapsed = (Date.now() - this.startTs) / 1000;
      this.timerEl.textContent = formatTime(elapsed);
      if (elapsed >= 60) {
        this.stop();
      }
    }, 200);
  }

  stop() {
    if (!this.isRecording) return;
    this.isRecording = false;
    this.buttonEl.textContent = this.idleText;
    this.buttonEl.classList.remove("is-recording");
    if (this.timerId) {
      window.clearInterval(this.timerId);
      this.timerId = null;
    }
    if (this.mediaRecorder && this.mediaRecorder.state !== "inactive") {
      this.mediaRecorder.stop();
    } else {
      this._cleanupStream();
    }
  }

  _startMeter() {
    try {
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      this.audioCtx = new AudioCtx();
      const source = this.audioCtx.createMediaStreamSource(this.stream);
      this.analyser = this.audioCtx.createAnalyser();
      this.analyser.fftSize = 256;
      source.connect(this.analyser);
      const data = new Uint8Array(this.analyser.frequencyBinCount);

      const draw = () => {
        if (!this.isRecording || !this.analyser) return;
        this.analyser.getByteTimeDomainData(data);
        let sum = 0;
        for (let i = 0; i < data.length; i += 1) {
          const v = (data[i] - 128) / 128;
          sum += v * v;
        }
        const rms = Math.sqrt(sum / data.length);
        const pct = Math.min(100, Math.round(rms * 280));
        this.levelBarEl.style.width = `${pct}%`;
        this.rafId = window.requestAnimationFrame(draw);
      };
      draw();
    } catch {
      // Meter optional if Web Audio is blocked
    }
  }

  _cleanupStream() {
    if (this.rafId) {
      window.cancelAnimationFrame(this.rafId);
      this.rafId = null;
    }
    this.levelBarEl.style.width = "0%";
    if (this.stream) {
      this.stream.getTracks().forEach((t) => t.stop());
      this.stream = null;
    }
    if (this.audioCtx) {
      this.audioCtx.close().catch(() => {});
      this.audioCtx = null;
      this.analyser = null;
    }
  }
}
