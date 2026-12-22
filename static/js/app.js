/**
 * Pastel Voice Studio — Main frontend controller.
 */

import * as api from "./api.js";
import { AudioCapture, formatTime } from "./recorder.js";
import { StreamingAudioPlayer } from "./player.js";

const state = {
  voices: [],
  characters: [],
  consents: [],
  selectedVoiceId: "clara_warm",
  selectedCharacterName: "Narrator",
  activeJobId: null,
  activeEventSource: null,
  pollTimer: null,
  jobRunToken: 0,
  consentFile: null,
  refFile: null,
  metricsTimer: null,
};

const el = (id) => document.getElementById(id);

function showToast(message, kind = "info") {
  const region = el("toast-region");
  const node = document.createElement("div");
  node.className = `toast ${kind === "error" ? "is-error" : kind === "success" ? "is-success" : ""}`;
  node.textContent = message;
  region.appendChild(node);
  window.setTimeout(() => {
    node.remove();
  }, 4200);
}

function setStatusPill(text, tone = "ready") {
  const pill = el("engine-status");
  pill.textContent = text;
  pill.classList.remove("is-busy", "is-error");
  if (tone === "busy") pill.classList.add("is-busy");
  if (tone === "error") pill.classList.add("is-error");
}

function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

// Initialize player
const player = new StreamingAudioPlayer({
  audio: el("audio-element"),
  canvas: el("visualizer-canvas"),
  seek: el("player-seek"),
  timeCurrent: el("time-current"),
  timeTotal: el("time-total"),
  btnPlayPause: el("btn-play-pause"),
  iconPlay: el("icon-play"),
  iconPause: el("icon-pause"),
  btnPrev: el("btn-prev-chunk"),
  btnNext: el("btn-next-chunk"),
  btnRewind: el("btn-rewind"),
  btnForward: el("btn-forward"),
  btnSpeed: el("btn-playback-speed"),
  volume: el("player-volume"),
  nowPlaying: el("player-now-playing"),
  chunkBadge: el("player-chunk-badge"),
  queueList: el("chunk-queue"),
  queueSummary: el("queue-summary"),
  onNotice: showToast,
});

// Initialize recorders for Voice Cloning Lab
const consentCapture = new AudioCapture({
  buttonEl: el("btn-record-consent"),
  timerEl: el("consent-timer"),
  levelBarEl: el("consent-level-bar"),
  statusEl: el("consent-file-status"),
  previewAudioEl: el("consent-preview-audio"),
  minSec: 1.5,
  label: "Consent Audio",
  onCaptured: (file) => {
    state.consentFile = file;
  },
  onError: (msg) => showToast(msg, "error"),
});

const refCapture = new AudioCapture({
  buttonEl: el("btn-record-ref"),
  timerEl: el("ref-timer"),
  levelBarEl: el("ref-level-bar"),
  statusEl: el("ref-file-status"),
  previewAudioEl: el("ref-preview-audio"),
  minSec: 2.0,
  label: "Reference Audio",
  onCaptured: (file) => {
    state.refFile = file;
  },
  onError: (msg) => showToast(msg, "error"),
});

function updateConsentPhrase() {
  const speaker = el("clone-speaker-name").value.trim() || "[Your Name]";
  const dateStr = new Date().toISOString().slice(0, 10);
  const phrase = `I, ${speaker}, give explicit permission on ${dateStr} to create and use a custom local voice profile from my voice recording.`;
  el("consent-phrase-display").textContent = `“${phrase}”`;
  el("clone-consent-phrase").value = phrase;
}

// Navigation tabs
function switchMainTab(tab) {
  const isStudio = tab === "studio";
  el("tab-studio").classList.toggle("is-active", isStudio);
  el("tab-studio").setAttribute("aria-selected", String(isStudio));
  el("tab-cloning").classList.toggle("is-active", !isStudio);
  el("tab-cloning").setAttribute("aria-selected", String(!isStudio));
  el("view-studio").hidden = !isStudio;
  el("view-cloning").hidden = isStudio;
}

// Voice/Character selector toggle
function switchSelectorMode(mode) {
  const isVoices = mode === "voices";
  el("mode-voices").classList.toggle("is-active", isVoices);
  el("mode-voices").setAttribute("aria-selected", String(isVoices));
  el("mode-characters").classList.toggle("is-active", !isVoices);
  el("mode-characters").setAttribute("aria-selected", String(!isVoices));
  el("panel-voices").hidden = !isVoices;
  el("panel-characters").hidden = isVoices;
}

function renderVoices() {
  const builtin = state.voices.filter((v) => !v.is_cloned);
  const cloned = state.voices.filter((v) => v.is_cloned);

  const buildOptions = (selectedId) => {
    let html = `<optgroup label="Built-in Diverse Voices">`;
    for (const v of builtin) {
      const sel = v.id === selectedId ? "selected" : "";
      html += `<option value="${escapeHtml(v.id)}" ${sel}>${escapeHtml(v.name)} — ${escapeHtml(v.gender_register)}</option>`;
    }
    html += `</optgroup>`;
    if (cloned.length) {
      html += `<optgroup label="Your Cloned Voices">`;
      for (const v of cloned) {
        const sel = v.id === selectedId ? "selected" : "";
        html += `<option value="${escapeHtml(v.id)}" ${sel}>${escapeHtml(v.name)} (Cloned)</option>`;
      }
      html += `</optgroup>`;
    }
    return html;
  };

  if (!state.voices.some((v) => v.id === state.selectedVoiceId) && state.voices.length) {
    state.selectedVoiceId = state.voices[0].id;
  }

  el("voice-select").innerHTML = buildOptions(state.selectedVoiceId);
  el("char-voice-select").innerHTML = buildOptions(state.selectedVoiceId);
  updateActiveVoiceCard();
  renderClonedVoicesGallery();
}

function updateActiveVoiceCard() {
  const voice = state.voices.find((v) => v.id === state.selectedVoiceId) || state.voices[0];
  if (!voice) return;
  el("voice-swatch").style.background = voice.pastel_color;
  el("voice-card-name").textContent = voice.name + (voice.is_cloned ? " (Cloned)" : "");
  el("voice-card-meta").textContent = `${voice.accent} · ${voice.gender_register}`;
  el("voice-card-desc").textContent = voice.description;
}

function renderCharacters() {
  const container = el("character-list");
  if (!state.characters.length) {
    container.innerHTML = `<p class="empty-note">No characters yet. Click “+ New Character” to build a cast.</p>`;
    return;
  }

  container.innerHTML = state.characters
    .map((ch) => {
      const voice = state.voices.find((v) => v.id === ch.voice_id);
      const voiceLabel = voice ? voice.name : ch.voice_id;
      const isSelected = ch.name === state.selectedCharacterName;
      return `
        <div class="char-item ${isSelected ? "is-selected" : ""}" data-char-name="${escapeHtml(ch.name)}">
          <div class="char-left">
            <span class="swatch-dot" style="background:${escapeHtml(ch.pastel_color)}"></span>
            <div class="char-info">
              <strong>${escapeHtml(ch.name)}</strong>
              <span>${escapeHtml(ch.role)} · ${escapeHtml(voiceLabel)}</span>
            </div>
          </div>
          <div class="char-actions">
            <button class="btn btn-soft btn-xs" type="button" data-insert-char="${escapeHtml(ch.name)}" title="Insert voice tag">Tag</button>
            ${
              ch.id !== "narrator"
                ? `<button class="btn btn-ghost btn-xs" type="button" data-del-char="${escapeHtml(ch.id)}" title="Remove character">×</button>`
                : ""
            }
          </div>
        </div>
      `;
    })
    .join("");

  container.querySelectorAll(".char-item").forEach((item) => {
    item.addEventListener("click", (ev) => {
      if (ev.target.closest("button")) return;
      state.selectedCharacterName = item.dataset.charName;
      renderCharacters();
      showToast(`Selected character: ${state.selectedCharacterName}`);
    });
  });

  container.querySelectorAll("[data-insert-char]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.selectedCharacterName = btn.dataset.insertChar;
      wrapSelectionWithTag(`<voice name="${state.selectedCharacterName}">`, `</voice>`);
      renderCharacters();
    });
  });

  container.querySelectorAll("[data-del-char]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      try {
        await api.deleteCharacter(btn.dataset.delChar);
        state.characters = await api.fetchCharacters();
        renderCharacters();
        showToast("Character removed.");
      } catch (err) {
        showToast(err.message, "error");
      }
    });
  });
}

function renderClonedVoicesGallery() {
  const grid = el("cloned-voices-grid");
  const cloned = state.voices.filter((v) => v.is_cloned);
  if (!cloned.length) {
    grid.innerHTML = `<p class="empty-note">No custom cloned voices yet. Record a consent clip and reference sample above to create your first one.</p>`;
    return;
  }

  grid.innerHTML = cloned
    .map((v) => {
      const ac = v.acoustic_summary;
      return `
        <article class="cloned-card">
          <div class="cloned-card-head">
            <div class="cloned-title">
              <span class="swatch-dot" style="background:${escapeHtml(v.pastel_color)}"></span>
              <span>${escapeHtml(v.name)}</span>
            </div>
            <span class="mini-tag tag-mint">Consent Verified</span>
          </div>
          <p class="micro-copy">${escapeHtml(v.description)}</p>
          ${
            ac
              ? `<div class="acoustic-stats">
                  <div>Pitch: <strong>${ac.detected_f0_hz} Hz</strong></div>
                  <div>Spread: <strong>${ac.pitch_spread_hz} Hz</strong></div>
                  <div>Timbre: <strong>${escapeHtml(ac.timbre_label)}</strong></div>
                  <div>Cadence: <strong>${escapeHtml(ac.cadence_label)}</strong></div>
                </div>`
              : ""
          }
          <div class="cloned-actions">
            <button class="btn btn-soft btn-xs" type="button" data-preview-voice="${escapeHtml(v.id)}">Audition</button>
            <button class="btn btn-primary btn-xs" type="button" data-use-voice="${escapeHtml(v.id)}">Use in Studio</button>
            <button class="btn btn-ghost btn-xs" type="button" data-delete-voice="${escapeHtml(v.id)}">Delete</button>
          </div>
        </article>
      `;
    })
    .join("");

  grid.querySelectorAll("[data-preview-voice]").forEach((btn) => {
    btn.addEventListener("click", () => auditionVoice(btn.dataset.previewVoice));
  });

  grid.querySelectorAll("[data-use-voice]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.selectedVoiceId = btn.dataset.useVoice;
      el("voice-select").value = state.selectedVoiceId;
      updateActiveVoiceCard();
      switchMainTab("studio");
      switchSelectorMode("voices");
      showToast("Cloned voice selected in Narrative Studio.", "success");
    });
  });

  grid.querySelectorAll("[data-delete-voice]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      try {
        await api.deleteVoice(btn.dataset.deleteVoice);
        await refreshCatalog();
        showToast("Cloned voice deleted.");
      } catch (err) {
        showToast(err.message, "error");
      }
    });
  });
}

function renderConsentsLedger() {
  const tbody = el("consent-ledger-body");
  if (!state.consents.length) {
    tbody.innerHTML = `<tr><td colspan="5" class="empty-cell">No verified consent records stored yet.</td></tr>`;
    return;
  }
  tbody.innerHTML = state.consents
    .map(
      (c) => `
      <tr>
        <td>${escapeHtml(c.speaker_name)}</td>
        <td>${escapeHtml(c.voice_name)}</td>
        <td>${Number(c.consent_duration_sec).toFixed(1)}s</td>
        <td><code>${escapeHtml(c.sha256_prefix)}…</code></td>
        <td>${escapeHtml(c.created_at.replace("T", " ").slice(0, 19))}</td>
      </tr>
    `
    )
    .join("");
}

function auditionVoice(voiceId) {
  player.unlockAudio();
  const voice = state.voices.find((v) => v.id === voiceId);
  const label = voice ? `Preview · ${voice.name}` : "Voice Preview";
  player.loadPreview(`/api/voices/${encodeURIComponent(voiceId)}/preview?format=wav`, label);
  switchMainTab("studio");
}

// Textarea SSML Insertion Helpers
function insertAtCursor(snippet) {
  const ta = el("manuscript-input");
  const start = ta.selectionStart;
  const end = ta.selectionEnd;
  ta.value = ta.value.slice(0, start) + snippet + ta.value.slice(end);
  ta.focus();
  ta.selectionStart = ta.selectionEnd = start + snippet.length;
  scheduleMetrics();
}

function wrapSelectionWithTag(openTag, closeTag, placeholder = "spoken text") {
  const ta = el("manuscript-input");
  const start = ta.selectionStart;
  const end = ta.selectionEnd;
  const selected = ta.value.slice(start, end) || placeholder;
  const replacement = `${openTag}${selected}${closeTag}`;
  ta.value = ta.value.slice(0, start) + replacement + ta.value.slice(end);
  ta.focus();
  ta.selectionStart = start + openTag.length;
  ta.selectionEnd = start + openTag.length + selected.length;
  scheduleMetrics();
}

function updateFastMetrics() {
  const text = el("manuscript-input").value;
  const charCount = text.length;
  const words = text.trim() ? text.trim().split(/\s+/).length : 0;
  const chunkSize = Number(el("chunk-size-select").value) || 450;
  const estChunks = charCount ? Math.max(1, Math.ceil(charCount / chunkSize)) : 0;
  const estSecs = Math.round(charCount / 14.2);
  el("metric-chars").textContent = charCount.toLocaleString();
  el("metric-words").textContent = words.toLocaleString();
  el("metric-chunks").textContent = String(estChunks);
  el("metric-duration").textContent = formatTime(estSecs);
}

function scheduleMetrics() {
  if (state.metricsTimer) window.clearTimeout(state.metricsTimer);
  state.metricsTimer = window.setTimeout(updateFastMetrics, 120);
}

async function inspectSSML(openPanel = true) {
  const text = el("manuscript-input").value.trim();
  if (!text) {
    showToast("Enter some text or load the sample chapter first.");
    return;
  }
  try {
    const res = await api.parseSSML({
      text,
      default_voice: state.selectedVoiceId,
      auto_dialogue: el("toggle-auto-dialogue").checked,
      max_chunk_chars: Number(el("chunk-size-select").value) || 450,
    });

    el("metric-chars").textContent = res.char_count.toLocaleString();
    el("metric-words").textContent = res.word_count.toLocaleString();
    el("metric-chunks").textContent = String(res.chunk_count);
    el("metric-duration").textContent = formatTime(res.estimated_duration_sec);

    const badge = el("ssml-badge");
    badge.classList.remove("is-valid", "is-warning");
    if (res.xml_valid && !res.warnings.length) {
      badge.classList.add("is-valid");
      badge.textContent = "SSML Valid";
    } else {
      badge.classList.add("is-warning");
      badge.textContent = res.xml_valid ? `${res.warnings.length} Notice` : "Fallback Text";
    }

    const warnBox = el("ssml-warnings");
    if (res.warnings.length) {
      warnBox.hidden = false;
      warnBox.textContent = res.warnings.join(" • ");
    } else {
      warnBox.hidden = true;
      warnBox.textContent = "";
    }

    el("inspector-meta").textContent = `${res.chunk_count} chunk${res.chunk_count === 1 ? "" : "s"} · ${res.detected_characters.length || res.detected_voices.length} speaker(s)`;
    el("inspector-body").innerHTML = res.chunks
      .map(
        (c) => `
        <div class="inspector-row">
          <span class="inspector-idx">#${c.index + 1}</span>
          <span class="swatch-dot" style="background:${escapeHtml(c.pastel_color)};margin-top:0.2rem"></span>
          <div class="inspector-text">
            <strong>${escapeHtml(c.character_name || c.primary_voice_name)}</strong>: ${escapeHtml(c.preview_text)}
          </div>
          <span class="inspector-dur">~${c.estimated_duration_sec.toFixed(1)}s</span>
        </div>
      `
      )
      .join("");

    if (openPanel) {
      el("chunk-inspector-panel").open = true;
    }
  } catch (err) {
    showToast(err.message, "error");
  }
}

function stopTrackingJob() {
  if (state.activeEventSource) {
    state.activeEventSource.close();
    state.activeEventSource = null;
  }
  if (state.pollTimer) {
    window.clearInterval(state.pollTimer);
    state.pollTimer = null;
  }
}

function resetJobButtons(statusText = "Ready", tone = "ready") {
  el("btn-generate").disabled = false;
  el("btn-cancel-job").hidden = true;
  setStatusPill(statusText, tone);
}

async function handleGenerateStream() {
  const text = el("manuscript-input").value.trim();
  if (!text) {
    showToast("Write or import text before generating speech.", "error");
    return;
  }

  // Unlock Web Audio synchronously within the click gesture
  player.unlockAudio();

  stopTrackingJob();
  const runToken = ++state.jobRunToken;
  player.stop();
  setStatusPill("Streaming…", "busy");
  el("btn-generate").disabled = true;
  el("btn-cancel-job").hidden = false;
  el("stream-progress-wrap").hidden = false;
  el("stream-status-text").textContent = "Parsing script & queuing chunks…";
  el("stream-pct-text").textContent = "0%";
  el("stream-progress-bar").style.width = "0%";
  el("btn-download-mp3").disabled = true;
  el("btn-download-wav").disabled = true;

  try {
    const startRes = await api.startStreamJob({
      text,
      default_voice: state.selectedVoiceId,
      rate: Number(el("rate-slider").value),
      pitch_semitones: Number(el("pitch-slider").value),
      volume_db: 0.0,
      auto_dialogue: el("toggle-auto-dialogue").checked,
      max_chunk_chars: Number(el("chunk-size-select").value) || 450,
    });

    if (runToken !== state.jobRunToken) return;

    state.activeJobId = startRes.job_id;
    el("metric-chunks").textContent = String(startRes.total_chunks);
    el("metric-duration").textContent = formatTime(startRes.estimated_duration_sec);

    if (startRes.warnings.length) {
      el("ssml-warnings").hidden = false;
      el("ssml-warnings").textContent = startRes.warnings.join(" • ");
    } else {
      el("ssml-warnings").hidden = true;
    }

    player.startQueue(startRes.chunks);
    // Enable downloads once job exists (server stitches cleanly on completion)
    el("btn-download-mp3").disabled = false;
    el("btn-download-wav").disabled = false;

    const totalChunks = startRes.total_chunks;
    const seenReady = new Set();
    let finalized = false;

    const handleChunkReady = (chunkData) => {
      if (finalized || runToken !== state.jobRunToken) return;
      if (seenReady.has(chunkData.index)) return;
      seenReady.add(chunkData.index);
      player.markChunkReady(chunkData);
      const completed = seenReady.size;
      const pct = Math.min(100, Math.round((completed / Math.max(1, totalChunks)) * 100));
      el("stream-progress-bar").style.width = `${pct}%`;
      el("stream-pct-text").textContent = `${pct}%`;
      el("stream-status-text").textContent = `Synthesized chunk ${completed} of ${totalChunks}`;
    };

    const finalizeComplete = (totalDurSec) => {
      if (finalized || runToken !== state.jobRunToken) return;
      finalized = true;
      stopTrackingJob();
      resetJobButtons("Ready", "ready");
      el("stream-progress-bar").style.width = "100%";
      el("stream-pct-text").textContent = "100%";
      el("stream-status-text").textContent = `Complete (${formatTime(totalDurSec)} total)`;
      el("queue-summary").textContent = `${totalChunks} ready`;
      showToast("Narration ready for streaming and download.", "success");
    };

    const finalizeCancelled = () => {
      if (finalized || runToken !== state.jobRunToken) return;
      finalized = true;
      stopTrackingJob();
      resetJobButtons("Ready", "ready");
      el("stream-status-text").textContent = "Cancelled";
      showToast("Streaming generation cancelled.");
    };

    const finalizeError = (msg) => {
      if (finalized || runToken !== state.jobRunToken) return;
      finalized = true;
      stopTrackingJob();
      resetJobButtons("Error", "error");
      el("stream-status-text").textContent = msg;
      showToast(msg, "error");
    };

    // Primary guaranteed delivery channel: lightweight JSON status polling (works through all proxies)
    let pollInFlight = false;
    const pollOnce = async () => {
      if (finalized || pollInFlight || runToken !== state.jobRunToken) return;
      pollInFlight = true;
      try {
        const snap = await api.fetchJobStatus(startRes.job_id);
        if (finalized || runToken !== state.jobRunToken) return;
        for (const ch of snap.chunks) {
          if (ch.ready) {
            handleChunkReady({
              ...ch,
              completed_chunks: snap.completed_chunks,
              total_chunks: snap.total_chunks,
              progress_pct: snap.progress_pct,
            });
          }
        }
        if (snap.status === "completed" && snap.completed_chunks >= snap.total_chunks) {
          finalizeComplete(snap.total_duration_sec);
        } else if (snap.status === "cancelled") {
          finalizeCancelled();
        } else if (snap.status === "error") {
          finalizeError(snap.error || "Synthesis encountered an error.");
        }
      } catch {
        // Transient network hiccup — next poll tick will retry
      } finally {
        pollInFlight = false;
      }
    };

    pollOnce();
    state.pollTimer = window.setInterval(pollOnce, 250);

    // Optional fast-path SSE stream (if blocked by a proxy, polling drives completion silently)
    if (typeof EventSource !== "undefined") {
      try {
        const es = new EventSource(startRes.stream_url, { withCredentials: true });
        state.activeEventSource = es;

        es.addEventListener("chunk_ready", (ev) => {
          try {
            handleChunkReady(JSON.parse(ev.data));
          } catch {
            // ignore malformed SSE chunk
          }
        });

        es.addEventListener("job_complete", (ev) => {
          try {
            const data = JSON.parse(ev.data);
            finalizeComplete(data.total_duration_sec);
          } catch {
            finalizeComplete(startRes.estimated_duration_sec);
          }
        });

        es.addEventListener("job_cancelled", () => {
          finalizeCancelled();
        });

        es.addEventListener("job_error", (ev) => {
          let msg = "Synthesis encountered an error.";
          try {
            const data = JSON.parse(ev.data);
            if (data.error) msg = data.error;
          } catch {
            // ignore parse failure
          }
          finalizeError(msg);
        });

        es.onerror = () => {
          // Do not abort the job — close broken SSE quietly and let JSON polling continue
          if (state.activeEventSource === es) {
            es.close();
            state.activeEventSource = null;
          }
        };
      } catch {
        // EventSource unavailable; polling handles everything
      }
    }
  } catch (err) {
    if (runToken !== state.jobRunToken) return;
    stopTrackingJob();
    resetJobButtons("Error", "error");
    el("stream-progress-wrap").hidden = true;
    showToast(err.message, "error");
  }
}

async function handleDownload(fmt) {
  if (!state.activeJobId) {
    showToast("Generate narration first before downloading.");
    return;
  }
  const btn = fmt === "mp3" ? el("btn-download-mp3") : el("btn-download-wav");
  const origLabel = btn.textContent;
  btn.disabled = true;
  btn.textContent = `Preparing ${fmt.toUpperCase()}…`;

  try {
    const url = `/api/tts/jobs/${encodeURIComponent(state.activeJobId)}/download?format=${fmt}`;
    const res = await fetch(url);
    if (!res.ok) {
      throw new Error(`Download failed (${res.status}).`);
    }
    const blob = await res.blob();
    const objUrl = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = objUrl;
    a.download = `pastel-narration-${state.activeJobId}.${fmt}`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(objUrl);
    showToast(`Downloaded ${fmt.toUpperCase()} (${Math.max(1, Math.round(blob.size / 1024))} KB).`, "success");
  } catch (err) {
    showToast(err.message, "error");
  } finally {
    btn.disabled = false;
    btn.textContent = origLabel;
  }
}

async function handleCloneSubmit(ev) {
  ev.preventDefault();
  const feedback = el("clone-feedback");
  feedback.textContent = "";
  feedback.className = "clone-feedback";

  if (!el("clone-consent-confirm").checked) {
    feedback.textContent = "Please confirm explicit speaker consent before cloning.";
    feedback.classList.add("is-error");
    return;
  }
  if (!state.consentFile) {
    feedback.textContent = "Please record or upload a consent audio clip first.";
    feedback.classList.add("is-error");
    return;
  }
  if (!state.refFile) {
    feedback.textContent = "Please record or upload a reference voice sample first.";
    feedback.classList.add("is-error");
    return;
  }

  const fd = new FormData();
  fd.append("name", el("clone-voice-name").value.trim());
  fd.append("speaker_name", el("clone-speaker-name").value.trim());
  fd.append("consent_phrase", el("clone-consent-phrase").value.trim());
  fd.append("consent_confirmed", "true");
  fd.append("accent", el("clone-accent").value.trim() || "Custom Speaker");
  fd.append("notes", el("clone-notes").value.trim());
  fd.append("consent_audio", state.consentFile);
  fd.append("reference_audio", state.refFile);

  const btn = el("btn-submit-clone");
  btn.disabled = true;
  btn.textContent = "Profiling Voice…";

  try {
    const res = await api.cloneVoice(fd);
    feedback.textContent = res.message;
    feedback.classList.add("is-success");
    showToast(`Cloned voice “${res.voice.name}” created!`, "success");

    el("clone-voice-name").value = "";
    el("clone-notes").value = "";
    el("clone-consent-confirm").checked = false;
    state.consentFile = null;
    state.refFile = null;
    consentCapture.reset();
    refCapture.reset();
    await refreshCatalog();
  } catch (err) {
    feedback.textContent = err.message;
    feedback.classList.add("is-error");
    showToast(err.message, "error");
  } finally {
    btn.disabled = false;
    btn.textContent = "Create Cloned Voice";
  }
}

async function refreshCatalog() {
  const [voices, characters, consents] = await Promise.all([
    api.fetchVoices(),
    api.fetchCharacters(),
    api.fetchConsents(),
  ]);
  state.voices = voices;
  state.characters = characters;
  state.consents = consents;
  renderVoices();
  renderCharacters();
  renderConsentsLedger();
}

function wireEvents() {
  el("tab-studio").addEventListener("click", () => switchMainTab("studio"));
  el("tab-cloning").addEventListener("click", () => switchMainTab("cloning"));
  el("mode-voices").addEventListener("click", () => switchSelectorMode("voices"));
  el("mode-characters").addEventListener("click", () => switchSelectorMode("characters"));

  el("voice-select").addEventListener("change", (ev) => {
    state.selectedVoiceId = ev.target.value;
    updateActiveVoiceCard();
  });

  el("btn-audition-voice").addEventListener("click", () => auditionVoice(state.selectedVoiceId));

  el("rate-slider").addEventListener("input", (ev) => {
    el("rate-val").textContent = `${Number(ev.target.value).toFixed(2)}×`;
  });
  el("pitch-slider").addEventListener("input", (ev) => {
    const val = Number(ev.target.value);
    el("pitch-val").textContent = `${val > 0 ? "+" : ""}${val.toFixed(1)}st`;
  });

  el("chunk-size-select").addEventListener("change", scheduleMetrics);
  el("manuscript-input").addEventListener("input", scheduleMetrics);

  el("btn-load-sample").addEventListener("click", async () => {
    try {
      const sample = await api.fetchSampleNovel();
      el("manuscript-input").value = sample.ssml;
      updateFastMetrics();
      await inspectSSML(false);
      showToast(`Loaded “${sample.title}”.`);
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  el("input-import-text").addEventListener("change", async (ev) => {
    const file = ev.target.files?.[0];
    if (!file) return;
    const text = await file.text();
    el("manuscript-input").value = text;
    updateFastMetrics();
    showToast(`Imported ${file.name} (${text.length.toLocaleString()} chars).`);
    ev.target.value = "";
  });

  el("btn-clear-text").addEventListener("click", () => {
    el("manuscript-input").value = "";
    el("ssml-warnings").hidden = true;
    updateFastMetrics();
  });

  el("btn-validate-ssml").addEventListener("click", () => inspectSSML(true));

  document.querySelectorAll("[data-ssml]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const kind = btn.dataset.ssml;
      if (kind === "pause") insertAtCursor('<break time="500ms"/>');
      else if (kind === "emphasis") wrapSelectionWithTag('<emphasis level="strong">', "</emphasis>");
      else if (kind === "slow") wrapSelectionWithTag('<prosody rate="85%">', "</prosody>");
      else if (kind === "fast") wrapSelectionWithTag('<prosody rate="120%">', "</prosody>");
      else if (kind === "pitch") wrapSelectionWithTag('<prosody pitch="+2st">', "</prosody>");
      else if (kind === "sayas") wrapSelectionWithTag('<say-as interpret-as="digits">', "</say-as>", "2048");
    });
  });

  el("btn-wrap-character").addEventListener("click", () => {
    wrapSelectionWithTag(`<voice name="${state.selectedCharacterName}">`, "</voice>");
  });

  // Character form
  el("btn-toggle-char-form").addEventListener("click", () => {
    const form = el("character-form");
    form.hidden = !form.hidden;
  });
  el("btn-cancel-char").addEventListener("click", () => {
    el("character-form").hidden = true;
  });
  el("char-pitch-input").addEventListener("input", (ev) => {
    const v = Number(ev.target.value);
    el("char-pitch-val").textContent = `${v > 0 ? "+" : ""}${v}st`;
  });
  el("char-rate-input").addEventListener("input", (ev) => {
    el("char-rate-val").textContent = `${Number(ev.target.value).toFixed(2)}×`;
  });
  el("character-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    try {
      const created = await api.createCharacter({
        name: el("char-name-input").value.trim(),
        role: el("char-role-input").value.trim() || "Character",
        voice_id: el("char-voice-select").value,
        pitch_offset_st: Number(el("char-pitch-input").value),
        rate_multiplier: Number(el("char-rate-input").value),
        pastel_color: ["#FBE6DC", "#E0EEFA", "#DCF2EA", "#FAE1EB", "#FCF2D2"][
          state.characters.length % 5
        ],
      });
      state.selectedCharacterName = created.name;
      el("character-form").reset();
      el("character-form").hidden = true;
      el("char-pitch-val").textContent = "0st";
      el("char-rate-val").textContent = "1.0×";
      state.characters = await api.fetchCharacters();
      renderCharacters();
      showToast(`Added character “${created.name}”.`, "success");
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  // Streaming & Download
  el("btn-generate").addEventListener("click", handleGenerateStream);
  el("btn-cancel-job").addEventListener("click", () => {
    const jobId = state.activeJobId;
    state.jobRunToken += 1;
    stopTrackingJob();
    player.stop();
    resetJobButtons("Ready", "ready");
    el("stream-status-text").textContent = "Cancelled";
    showToast("Streaming generation cancelled.");
    if (jobId) {
      api.cancelStreamJob(jobId).catch(() => {});
    }
  });
  el("btn-download-mp3").addEventListener("click", () => handleDownload("mp3"));
  el("btn-download-wav").addEventListener("click", () => handleDownload("wav"));

  // Voice Cloning Lab
  el("clone-speaker-name").addEventListener("input", updateConsentPhrase);
  el("input-consent-file").addEventListener("change", (ev) => {
    const file = ev.target.files?.[0];
    if (file) consentCapture.setFile(file);
  });
  el("input-ref-file").addEventListener("change", (ev) => {
    const file = ev.target.files?.[0];
    if (file) refCapture.setFile(file);
  });
  el("clone-form").addEventListener("submit", handleCloneSubmit);
}

async function bootstrap() {
  wireEvents();
  updateConsentPhrase();
  try {
    const [health] = await Promise.all([api.fetchHealth(), refreshCatalog()]);
    const sample = await api.fetchSampleNovel();
    if (!el("manuscript-input").value.trim()) {
      el("manuscript-input").value = sample.ssml;
    }
    updateFastMetrics();
    await inspectSSML(false);
    const pill = el("engine-status");
    if (health && health.active_backend === "kokoro") {
      setStatusPill("Ready · Kokoro", "ready");
      pill.title = "Neural Kokoro-82M voice synthesis active (24 kHz)";
    } else {
      setStatusPill("Ready · Offline", "ready");
      pill.title =
        (health && health.kokoro && health.kokoro.reason) ||
        "Using offline fallback voices (install Kokoro-82M for neural quality)";
    }
  } catch (err) {
    setStatusPill("Offline", "error");
    showToast(`Failed to connect to studio backend: ${err.message}`, "error");
  }
}

bootstrap();
