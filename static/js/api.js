/**
 * API client helpers for Pastel Voice Studio.
 */

async function requestJson(url, options = {}) {
  const res = await fetch(url, { credentials: "same-origin", ...options });
  if (!res.ok) {
    let detail = `Request failed (${res.status})`;
    try {
      const data = await res.json();
      if (data && data.detail) {
        detail = typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail);
      }
    } catch {
      // ignore non-JSON error body
    }
    throw new Error(detail);
  }
  return res.json();
}

export function fetchHealth() {
  return requestJson("/api/health", { cache: "no-store" });
}

export function fetchVoices() {
  return requestJson("/api/voices");
}

export function deleteVoice(voiceId) {
  return requestJson(`/api/voices/${encodeURIComponent(voiceId)}`, {
    method: "DELETE",
  });
}

export function fetchCharacters() {
  return requestJson("/api/characters");
}

export function createCharacter(payload) {
  return requestJson("/api/characters", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function deleteCharacter(charId) {
  return requestJson(`/api/characters/${encodeURIComponent(charId)}`, {
    method: "DELETE",
  });
}

export function parseSSML(payload) {
  return requestJson("/api/ssml/parse", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function startStreamJob(payload) {
  return requestJson("/api/tts/stream/start", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function fetchJobStatus(jobId) {
  return requestJson(`/api/tts/jobs/${encodeURIComponent(jobId)}/status`, {
    cache: "no-store",
  });
}

export function cancelStreamJob(jobId) {
  return requestJson(`/api/tts/jobs/${encodeURIComponent(jobId)}/cancel`, {
    method: "POST",
  });
}

export function cloneVoice(formData) {
  return requestJson("/api/clone", {
    method: "POST",
    body: formData,
  });
}

export function fetchConsents() {
  return requestJson("/api/consents");
}

export function fetchSampleNovel() {
  return requestJson("/api/samples/novel");
}
