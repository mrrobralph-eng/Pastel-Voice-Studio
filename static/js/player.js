/**
 * Chunk-aware streaming pastel audio player with blob-backed playback and live canvas visualizer.
 */

import { formatTime } from "./recorder.js";

const PLAYBACK_SPEEDS = [0.85, 1.0, 1.15, 1.25, 1.5];

export class StreamingAudioPlayer {
  constructor(dom) {
    this.audio = dom.audio;
    this.canvas = dom.canvas;
    this.ctx2d = this.canvas.getContext("2d");
    this.seek = dom.seek;
    this.timeCurrent = dom.timeCurrent;
    this.timeTotal = dom.timeTotal;
    this.btnPlayPause = dom.btnPlayPause;
    this.iconPlay = dom.iconPlay;
    this.iconPause = dom.iconPause;
    this.btnPrev = dom.btnPrev;
    this.btnNext = dom.btnNext;
    this.btnRewind = dom.btnRewind;
    this.btnForward = dom.btnForward;
    this.btnSpeed = dom.btnSpeed;
    this.volume = dom.volume;
    this.nowPlaying = dom.nowPlaying;
    this.chunkBadge = dom.chunkBadge;
    this.queueList = dom.queueList;
    this.queueSummary = dom.queueSummary;
    this.onNotice = dom.onNotice || null;

    this.chunks = [];
    this.currentIndex = -1;
    this.isPreviewMode = false;
    this.waitingForNext = false;
    this.speedIdx = 1;

    this.audioCtx = null;
    this.analyser = null;
    this.sourceNode = null;
    this.rafId = null;

    this.blobCache = new Map();
    this.inflightFetches = new Map();
    this.previewBlobUrl = null;
    this._loadToken = 0;

    this._bindEvents();
    this._drawIdleWave();
  }

  _bindEvents() {
    this.audio.volume = Number(this.volume.value);

    this.btnPlayPause.addEventListener("click", () => {
      this.unlockAudio();
      this.togglePlay();
    });
    this.btnPrev.addEventListener("click", () => {
      this.unlockAudio();
      this.prevChunk();
    });
    this.btnNext.addEventListener("click", () => {
      this.unlockAudio();
      this.nextChunk();
    });
    this.btnRewind.addEventListener("click", () => {
      if (Number.isFinite(this.audio.currentTime)) {
        this.audio.currentTime = Math.max(0, this.audio.currentTime - 10);
      }
    });
    this.btnForward.addEventListener("click", () => {
      if (Number.isFinite(this.audio.duration)) {
        this.audio.currentTime = Math.min(this.audio.duration, this.audio.currentTime + 10);
      }
    });

    this.btnSpeed.addEventListener("click", () => {
      this.speedIdx = (this.speedIdx + 1) % PLAYBACK_SPEEDS.length;
      const spd = PLAYBACK_SPEEDS[this.speedIdx];
      this.audio.playbackRate = spd;
      this.btnSpeed.textContent = `${spd.toFixed(spd % 1 === 0 ? 1 : 2)}×`;
    });

    this.volume.addEventListener("input", () => {
      this.audio.volume = Number(this.volume.value);
    });

    this.seek.addEventListener("input", () => {
      if (Number.isFinite(this.audio.duration) && this.audio.duration > 0) {
        this.audio.currentTime = (Number(this.seek.value) / 100) * this.audio.duration;
      }
    });

    this.audio.addEventListener("loadedmetadata", () => {
      const dur = Number.isFinite(this.audio.duration) ? this.audio.duration : 0;
      this.timeTotal.textContent = formatTime(dur);
      this.timeCurrent.textContent = formatTime(this.audio.currentTime || 0);
      this.seek.value = dur > 0 ? String(((this.audio.currentTime || 0) / dur) * 100) : "0";
    });

    this.audio.addEventListener("timeupdate", () => {
      const cur = this.audio.currentTime || 0;
      const dur = Number.isFinite(this.audio.duration) ? this.audio.duration : 0;
      this.timeCurrent.textContent = formatTime(cur);
      this.timeTotal.textContent = formatTime(dur);
      this.seek.value = dur > 0 ? String((cur / dur) * 100) : "0";
    });

    this.audio.addEventListener("play", () => {
      this._attachVisualizerIfRunning();
      this._setPlayingIcons(true);
      this._startVisualizerLoop();
      this._renderQueue();
    });

    this.audio.addEventListener("pause", () => {
      this._setPlayingIcons(false);
      this._stopVisualizerLoop();
      this._drawIdleWave();
    });

    this.audio.addEventListener("ended", () => {
      this._setPlayingIcons(false);
      if (this.isPreviewMode) {
        this._drawIdleWave();
        return;
      }
      this._advanceAfterChunk();
    });

    this.audio.addEventListener("error", () => {
      if (!this.audio.getAttribute("src")) return;
      this._setPlayingIcons(false);
      this._stopVisualizerLoop();
      this._drawIdleWave();
      const mediaErr = this.audio.error;
      const msg = mediaErr
        ? `Audio playback error (code ${mediaErr.code}).`
        : "Unable to play this audio clip.";
      this.nowPlaying.textContent = msg;
      this._notify(msg, "error");
    });
  }

  _notify(message, kind = "info") {
    if (typeof this.onNotice === "function") {
      this.onNotice(message, kind);
    }
  }

  /**
   * Call synchronously inside user click handlers so browsers unlock Web Audio safely.
   * Never attaches createMediaElementSource unless the AudioContext is actually running,
   * preventing a suspended AudioContext from silencing <audio>.
   */
  unlockAudio() {
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtx) return;
    try {
      if (!this.audioCtx) {
        this.audioCtx = new AudioCtx();
      }
      if (this.audioCtx.state === "suspended") {
        this.audioCtx.resume().then(() => {
          this._attachVisualizerIfRunning();
        }).catch(() => {});
      } else {
        this._attachVisualizerIfRunning();
      }
    } catch {
      this.audioCtx = null;
      this.analyser = null;
    }
  }

  _attachVisualizerIfRunning() {
    if (!this.audioCtx || this.audioCtx.state !== "running" || this.sourceNode) {
      return;
    }
    try {
      this.analyser = this.audioCtx.createAnalyser();
      this.analyser.fftSize = 64;
      this.sourceNode = this.audioCtx.createMediaElementSource(this.audio);
      this.sourceNode.connect(this.analyser);
      this.analyser.connect(this.audioCtx.destination);
    } catch {
      this.analyser = null;
      this.sourceNode = null;
    }
  }

  _startVisualizerLoop() {
    this._stopVisualizerLoop();
    const bars = 28;
    const data = this.analyser ? new Uint8Array(this.analyser.frequencyBinCount) : null;
    const palette = ["#9B7ED6", "#B79CE6", "#7EC5AD", "#E6A58A", "#7FB4DC", "#D890B2"];

    const draw = () => {
      const { width, height } = this.canvas;
      this.ctx2d.clearRect(0, 0, width, height);

      let hasSignal = false;
      if (this.analyser && data && this.audioCtx && this.audioCtx.state === "running") {
        this.analyser.getByteFrequencyData(data);
        for (let i = 0; i < data.length; i += 1) {
          if (data[i] > 2) {
            hasSignal = true;
            break;
          }
        }
      }

      const gap = 4;
      const barW = Math.max(3, (width - gap * (bars + 1)) / bars);
      const t = performance.now() * 0.004;

      for (let i = 0; i < bars; i += 1) {
        let ratio = 0.16;
        if (hasSignal && data) {
          const bin = Math.min(data.length - 1, Math.floor((i / bars) * (data.length * 0.78)));
          ratio = Math.max(0.12, data[bin] / 255);
        } else {
          ratio = 0.24 + 0.34 * Math.abs(Math.sin(t + i * 0.42));
        }
        const barH = Math.max(5, ratio * (height - 14));
        const x = gap + i * (barW + gap);
        const y = (height - barH) / 2;
        this.ctx2d.fillStyle = palette[i % palette.length];
        this._roundRect(x, y, barW, barH, barW / 2);
      }
      this.rafId = window.requestAnimationFrame(draw);
    };
    draw();
  }

  _stopVisualizerLoop() {
    if (this.rafId) {
      window.cancelAnimationFrame(this.rafId);
      this.rafId = null;
    }
  }

  _drawIdleWave() {
    const { width, height } = this.canvas;
    this.ctx2d.clearRect(0, 0, width, height);
    const bars = 28;
    const gap = 4;
    const barW = Math.max(3, (width - gap * (bars + 1)) / bars);
    for (let i = 0; i < bars; i += 1) {
      const barH = 7 + Math.sin(i * 0.52) * 5;
      const x = gap + i * (barW + gap);
      const y = (height - barH) / 2;
      this.ctx2d.fillStyle = "#E1D7EB";
      this._roundRect(x, y, barW, barH, barW / 2);
    }
  }

  _roundRect(x, y, w, h, r) {
    const radius = Math.min(r, w / 2, h / 2);
    this.ctx2d.beginPath();
    this.ctx2d.moveTo(x + radius, y);
    this.ctx2d.arcTo(x + w, y, x + w, y + h, radius);
    this.ctx2d.arcTo(x + w, y + h, x, y + h, radius);
    this.ctx2d.arcTo(x, y + h, x, y, radius);
    this.ctx2d.arcTo(x, y, x + w, y, radius);
    this.ctx2d.closePath();
    this.ctx2d.fill();
  }

  _setPlayingIcons(isPlaying) {
    this.iconPlay.hidden = isPlaying;
    this.iconPause.hidden = !isPlaying;
  }

  _setTransportEnabled(enabled) {
    this.btnPlayPause.disabled = !enabled;
    this.btnRewind.disabled = !enabled;
    this.btnForward.disabled = !enabled;
    this._updatePrevNext();
  }

  _updatePrevNext() {
    const readyCount = this.chunks.filter((c) => c.ready).length;
    this.btnPrev.disabled = this.isPreviewMode || this.currentIndex <= 0;
    this.btnNext.disabled =
      this.isPreviewMode ||
      readyCount === 0 ||
      this.currentIndex >= this.chunks.length - 1 ||
      !this.chunks[this.currentIndex + 1]?.ready;
  }

  _clearBlobCache() {
    if (this.previewBlobUrl) {
      URL.revokeObjectURL(this.previewBlobUrl);
      this.previewBlobUrl = null;
    }
    for (const url of this.blobCache.values()) {
      URL.revokeObjectURL(url);
    }
    this.blobCache.clear();
    this.inflightFetches.clear();
  }

  async _fetchAudioBlobUrl(url) {
    const res = await fetch(url, { credentials: "same-origin" });
    if (!res.ok) {
      throw new Error(`Failed to fetch audio (${res.status}).`);
    }
    const blob = await res.blob();
    if (!blob || blob.size === 0) {
      throw new Error("Received empty audio clip.");
    }
    return URL.createObjectURL(blob);
  }

  async _ensureChunkBlobUrl(idx) {
    if (this.blobCache.has(idx)) {
      return this.blobCache.get(idx);
    }
    if (this.inflightFetches.has(idx)) {
      return this.inflightFetches.get(idx);
    }
    const chunk = this.chunks[idx];
    if (!chunk || !chunk.ready || !chunk.audio_url) {
      throw new Error("Chunk audio is not ready yet.");
    }
    const promise = this._fetchAudioBlobUrl(chunk.audio_url)
      .then((objectUrl) => {
        this.inflightFetches.delete(idx);
        this.blobCache.set(idx, objectUrl);
        return objectUrl;
      })
      .catch((err) => {
        this.inflightFetches.delete(idx);
        throw err;
      });
    this.inflightFetches.set(idx, promise);
    return promise;
  }

  _prefetchChunk(idx) {
    const chunk = this.chunks[idx];
    if (!chunk || !chunk.ready || this.blobCache.has(idx) || this.inflightFetches.has(idx)) {
      return;
    }
    this._ensureChunkBlobUrl(idx).catch(() => {});
  }

  async _playCurrentSrc(labelOnSuccess) {
    try {
      await this.audio.play();
      if (labelOnSuccess) {
        this.nowPlaying.textContent = labelOnSuccess;
      }
    } catch (err) {
      this._setPlayingIcons(false);
      this._stopVisualizerLoop();
      this._drawIdleWave();
      if (err && err.name === "NotAllowedError") {
        this.nowPlaying.textContent = "Ready — click Play ▶ to listen";
        this._notify("Audio ready. Click Play to start playback.", "info");
      } else if (err && err.name !== "AbortError") {
        const msg = `Could not start playback: ${err.message || err.name}`;
        this.nowPlaying.textContent = msg;
        this._notify(msg, "error");
      }
    }
  }

  async loadPreview(url, title) {
    this.isPreviewMode = true;
    this.waitingForNext = false;
    const token = ++this._loadToken;

    this.audio.pause();
    this.nowPlaying.textContent = `Loading ${title}…`;
    this.chunkBadge.textContent = "Preview";
    this._setTransportEnabled(false);

    try {
      const objectUrl = await this._fetchAudioBlobUrl(url);
      if (token !== this._loadToken) {
        URL.revokeObjectURL(objectUrl);
        return;
      }
      if (this.previewBlobUrl) {
        URL.revokeObjectURL(this.previewBlobUrl);
      }
      this.previewBlobUrl = objectUrl;
      this.audio.src = objectUrl;
      this.audio.playbackRate = PLAYBACK_SPEEDS[this.speedIdx];
      this.audio.load();
      this.nowPlaying.textContent = title;
      this._setTransportEnabled(true);
      await this._playCurrentSrc(title);
    } catch (err) {
      if (token !== this._loadToken) return;
      this.nowPlaying.textContent = err.message || "Preview failed to load.";
      this._notify(err.message || "Preview failed to load.", "error");
    }
  }

  startQueue(chunkSpecs) {
    this._loadToken += 1;
    this.audio.pause();
    this.audio.removeAttribute("src");
    this.audio.load();
    this._clearBlobCache();

    this.isPreviewMode = false;
    this.waitingForNext = false;
    this.currentIndex = -1;
    this.chunks = chunkSpecs.map((c) => ({
      ...c,
      ready: false,
      duration_sec: c.estimated_duration_sec || 0,
    }));
    this.timeCurrent.textContent = "0:00";
    this.timeTotal.textContent = "0:00";
    this.seek.value = "0";
    this.chunkBadge.textContent = `0 / ${this.chunks.length}`;
    this.queueSummary.textContent = `Streaming ${this.chunks.length} chunk${this.chunks.length === 1 ? "" : "s"}…`;
    this.nowPlaying.textContent = "Waiting for first chunk…";
    this._setTransportEnabled(false);
    this._renderQueue();
  }

  markChunkReady(payload) {
    const idx = payload.index;
    if (!this.chunks[idx]) return;
    if (this.chunks[idx].ready) return;

    this.chunks[idx].ready = true;
    this.chunks[idx].audio_url = payload.audio_url;
    this.chunks[idx].duration_sec = payload.duration_sec;

    const readyTotal = this.chunks.filter((c) => c.ready).length;
    this.queueSummary.textContent = `${readyTotal} / ${this.chunks.length} ready`;

    // Auto-start playback as soon as Chunk 0 arrives, or resume if waiting on next chunk
    if (this.currentIndex === -1 && idx === 0) {
      this.playChunk(0);
    } else if (this.waitingForNext && idx === this.currentIndex + 1) {
      this.waitingForNext = false;
      this.playChunk(idx);
    } else {
      if (idx === this.currentIndex + 1) {
        this._prefetchChunk(idx);
      }
      this._updatePrevNext();
      this._renderQueue();
    }
  }

  async playChunk(idx) {
    const chunk = this.chunks[idx];
    if (!chunk || !chunk.ready) return;

    this.isPreviewMode = false;
    this.waitingForNext = false;
    this.currentIndex = idx;
    const token = ++this._loadToken;

    const speaker = chunk.character_name || chunk.primary_voice_name || chunk.primary_voice;
    const label = `Chunk ${idx + 1} · ${speaker}`;
    this.nowPlaying.textContent = `Loading ${label}…`;
    this.chunkBadge.textContent = `${idx + 1} / ${this.chunks.length}`;
    this._renderQueue();
    this._updatePrevNext();

    try {
      const objectUrl = await this._ensureChunkBlobUrl(idx);
      if (token !== this._loadToken) return;

      this.audio.src = objectUrl;
      this.audio.playbackRate = PLAYBACK_SPEEDS[this.speedIdx];
      this.audio.load();
      this._setTransportEnabled(true);
      this.nowPlaying.textContent = label;
      this._prefetchChunk(idx + 1);
      await this._playCurrentSrc(label);
    } catch (err) {
      if (token !== this._loadToken) return;
      this.nowPlaying.textContent = err.message || "Failed to load chunk audio.";
      this._notify(err.message || "Failed to load chunk audio.", "error");
    }
  }

  _advanceAfterChunk() {
    const nextIdx = this.currentIndex + 1;
    if (nextIdx >= this.chunks.length) {
      this._drawIdleWave();
      this.nowPlaying.textContent = "Finished playback";
      return;
    }
    if (this.chunks[nextIdx]?.ready) {
      this.playChunk(nextIdx);
    } else {
      this.waitingForNext = true;
      this.nowPlaying.textContent = `Buffering chunk ${nextIdx + 1}…`;
    }
  }

  prevChunk() {
    if (this.currentIndex > 0 && this.chunks[this.currentIndex - 1]?.ready) {
      this.playChunk(this.currentIndex - 1);
    }
  }

  nextChunk() {
    const nextIdx = this.currentIndex + 1;
    if (this.chunks[nextIdx]?.ready) {
      this.playChunk(nextIdx);
    }
  }

  togglePlay() {
    if (!this.audio.getAttribute("src")) return;
    if (this.audio.paused) {
      this._playCurrentSrc();
    } else {
      this.audio.pause();
    }
  }

  stop() {
    this._loadToken += 1;
    this.audio.pause();
    this.waitingForNext = false;
    this._setPlayingIcons(false);
    this._stopVisualizerLoop();
    this._drawIdleWave();
  }

  _renderQueue() {
    if (!this.chunks.length) {
      this.queueList.innerHTML = `<li class="queue-empty">Ready chunks stream in here for instant playback.</li>`;
      return;
    }

    const html = this.chunks
      .map((chunk) => {
        const isPlaying = !this.isPreviewMode && chunk.index === this.currentIndex;
        const speaker = escapeHtml(chunk.character_name || chunk.primary_voice_name || chunk.primary_voice);
        const preview = escapeHtml(chunk.preview_text || "");
        const stateText = isPlaying ? "Playing" : chunk.ready ? `${chunk.duration_sec.toFixed(1)}s` : "Queued";
        const cls = ["queue-item", isPlaying ? "is-playing" : "", chunk.ready ? "" : "is-pending"]
          .filter(Boolean)
          .join(" ");
        return `
          <li class="${cls}" data-chunk-idx="${chunk.index}" role="button" tabindex="${chunk.ready ? "0" : "-1"}">
            <span class="swatch-dot" style="background:${escapeHtml(chunk.pastel_color || "#E8E0F7")}"></span>
            <div class="queue-item-body">
              <div class="queue-item-top">
                <span>#${chunk.index + 1} · ${speaker}</span>
                <span class="queue-state-tag ${chunk.ready ? "is-ready" : ""}">${stateText}</span>
              </div>
              <div class="queue-item-preview">${preview}</div>
            </div>
          </li>
        `;
      })
      .join("");

    this.queueList.innerHTML = html;
    this.queueList.querySelectorAll(".queue-item").forEach((el) => {
      const idx = Number(el.dataset.chunkIdx);
      el.addEventListener("click", () => {
        if (this.chunks[idx]?.ready) {
          this.unlockAudio();
          this.playChunk(idx);
        }
      });
      el.addEventListener("keydown", (ev) => {
        if ((ev.key === "Enter" || ev.key === " ") && this.chunks[idx]?.ready) {
          ev.preventDefault();
          this.unlockAudio();
          this.playChunk(idx);
        }
      });
    });
  }
}

function escapeHtml(str) {
  return String(str)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}
