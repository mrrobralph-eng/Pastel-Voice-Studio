"""Pure-Python acoustic voice fingerprinting and consent-verified cloning."""

from __future__ import annotations

import array
import hashlib
import math
import re
import statistics
import uuid
from datetime import datetime, timezone
from pathlib import Path

from app.audio_engine import compute_rms, decode_audio_to_pcm, encode_wav
from app.config import (
    ANALYSIS_SAMPLE_RATE,
    CONSENTS_DIR,
    MIN_AUDIO_RMS,
    MIN_CONSENT_DURATION_SEC,
    MIN_REFERENCE_DURATION_SEC,
    VOICES_DIR,
    ensure_directories,
)
from app.models import (
    AcousticSummary,
    ConsentRecord,
    ConsentSummary,
    EqBand,
    VoiceAcousticProfile,
    VoiceInfo,
)
from app.voice_catalog import save_cloned_voice

_BAND_FREQS = [180.0, 450.0, 1100.0, 2600.0, 5200.0]
_BASE_ENGINE_F0_HZ = {
    "slt": 182.0,
    "rms": 106.0,
    "awb": 116.0,
    "kal16": 124.0,
}
_PASTEL_CLONE_SWATCHES = [
    "#E3DCF8",
    "#D7EFE8",
    "#FCE3DC",
    "#F8DFEC",
    "#DDEBF8",
    "#F9F0CE",
]


def _goertzel_power(samples: list[float], freq: float, sr: int) -> float:
    """Compute narrowband spectral magnitude at `freq` using the Goertzel algorithm."""
    n = len(samples)
    if n == 0:
        return 0.0
    k = int(round((n * freq) / sr))
    w = (2.0 * math.pi * k) / n
    coeff = 2.0 * math.cos(w)
    s_prev = 0.0
    s_prev2 = 0.0
    for x in samples:
        s = x + coeff * s_prev - s_prev2
        s_prev2 = s_prev
        s_prev = s
    power = s_prev2 * s_prev2 + s_prev * s_prev - coeff * s_prev * s_prev2
    return math.sqrt(max(0.0, power)) / n


def _estimate_frame_f0(frame: list[float], sr: int) -> float | None:
    """Estimate pitch F0 (70–350 Hz) via normalized autocorrelation."""
    n = len(frame)
    min_lag = max(16, sr // 350)
    max_lag = min(n // 2, sr // 70)
    if max_lag <= min_lag:
        return None

    energy = sum(x * x for x in frame)
    if energy < 1e-5:
        return None

    corrs: list[float] = []
    max_corr = 0.0
    for lag in range(min_lag, max_lag):
        num = 0.0
        den_a = 0.0
        den_b = 0.0
        limit = n - lag
        # Stride by 2 to keep pure-Python analysis snappy (~50ms for 10s audio)
        for i in range(0, limit, 2):
            a = frame[i]
            b = frame[i + lag]
            num += a * b
            den_a += a * a
            den_b += b * b
        denom = math.sqrt(den_a * den_b)
        corr = (num / denom) if denom > 1e-9 else 0.0
        corrs.append(corr)
        if corr > max_corr:
            max_corr = corr

    if max_corr < 0.42:
        return None

    # Select the earliest local maximum within 88% of the global peak to avoid octave-halving
    threshold = max(0.42, max_corr * 0.88)
    for idx in range(1, len(corrs) - 1):
        c = corrs[idx]
        if c >= threshold and c >= corrs[idx - 1] and c >= corrs[idx + 1]:
            return sr / float(min_lag + idx)

    best_idx = corrs.index(max_corr)
    return sr / float(min_lag + best_idx)


def analyze_voice_pcm(pcm_bytes: bytes, sr: int = ANALYSIS_SAMPLE_RATE) -> tuple[AcousticSummary, list[EqBand]]:
    """Extract pitch (F0), formant tilt, brightness, and cadence from mono s16le PCM."""
    n_samples = len(pcm_bytes) // 2
    if n_samples == 0:
        raise ValueError("Reference audio contains no samples.")

    int_samples = array.array("h")
    int_samples.frombytes(pcm_bytes[: n_samples * 2])
    inv = 1.0 / 32768.0
    floats = [s * inv for s in int_samples]
    duration_sec = n_samples / float(sr)

    overall_rms = math.sqrt(sum(x * x for x in floats) / n_samples)
    rms_db = 20.0 * math.log10(max(overall_rms, 1e-6))

    frame_len = int(sr * 0.04)  # 40ms
    hop_len = int(sr * 0.02)    # 20ms
    noise_floor = max(0.012, overall_rms * 0.35)

    f0_values: list[float] = []
    zcr_values: list[float] = []
    band_accum = [0.0] * len(_BAND_FREQS)
    voiced_frames = 0
    active_frames = 0
    total_frames = 0
    envelope: list[float] = []

    # Cap total analyzed frames at ~180 so long uploads still analyze instantaneously
    step_frames = max(1, ((n_samples - frame_len) // hop_len) // 180) if n_samples > frame_len else 1

    for start in range(0, max(1, n_samples - frame_len), hop_len):
        frame = floats[start : start + frame_len]
        if len(frame) < frame_len:
            break
        total_frames += 1
        frame_rms = math.sqrt(sum(x * x for x in frame) / frame_len)
        envelope.append(frame_rms)

        if frame_rms < noise_floor:
            continue
        active_frames += 1

        if (total_frames % step_frames) != 0:
            continue

        # Zero-crossing rate
        crossings = 0
        prev = frame[0]
        for x in frame[1:]:
            if (x >= 0 and prev < 0) or (x < 0 and prev >= 0):
                crossings += 1
            prev = x
        zcr = crossings / float(frame_len - 1)
        zcr_values.append(zcr)

        # Voiced pitch estimate (avoid strong unvoiced sibilants)
        if zcr < 0.28:
            f0 = _estimate_frame_f0(frame, sr)
            if f0 is not None:
                f0_values.append(f0)
                voiced_frames += 1
                # Analyze every 2nd voiced frame for spectral tilt
                if voiced_frames % 2 == 1:
                    sub = frame[: min(len(frame), 512)]
                    for bi, freq in enumerate(_BAND_FREQS):
                        band_accum[bi] += _goertzel_power(sub, freq, sr)

    active_ratio = (active_frames / float(total_frames)) if total_frames > 0 else 0.0

    # Fall back gracefully for tonal/clean synthetic inputs where autocorrelation may differ
    if f0_values:
        f0_sorted = sorted(f0_values)
        median_f0 = statistics.median(f0_sorted)
        q1 = f0_sorted[len(f0_sorted) // 4]
        q3 = f0_sorted[(len(f0_sorted) * 3) // 4]
        pitch_spread = max(0.0, q3 - q1)
    else:
        median_f0 = 155.0
        pitch_spread = 18.0

    avg_zcr = statistics.mean(zcr_values) if zcr_values else 0.08

    # Count envelope peaks per second as a cadence proxy (syllable rhythm)
    peaks = 0
    if len(envelope) >= 5:
        smooth = [
            sum(envelope[max(0, i - 1) : min(len(envelope), i + 2)]) / 3.0
            for i in range(len(envelope))
        ]
        peak_thresh = max(noise_floor * 1.1, overall_rms * 0.6)
        min_gap_frames = 5  # ~100ms
        last_peak = -min_gap_frames
        for i in range(1, len(smooth) - 1):
            if (
                smooth[i] > peak_thresh
                and smooth[i] >= smooth[i - 1]
                and smooth[i] >= smooth[i + 1]
                and (i - last_peak) >= min_gap_frames
            ):
                peaks += 1
                last_peak = i
    cadence = peaks / max(0.5, duration_sec)

    # Derive EQ tilt bands relative to speaker mean band energy
    eq_bands: list[EqBand] = []
    if voiced_frames > 0 and sum(band_accum) > 1e-9:
        avg_band = sum(band_accum) / len(band_accum)
        for freq, val in zip(_BAND_FREQS, band_accum):
            ratio = max(0.25, min(4.0, (val / max(avg_band, 1e-9))))
            gain_db = max(-5.5, min(5.5, 6.0 * math.log2(ratio)))
            # Damp extremes slightly for natural Flite articulation
            eq_bands.append(EqBand(freq=freq, q=1.15, gain_db=round(gain_db * 0.65, 2)))
    else:
        eq_bands = [
            EqBand(freq=220, q=1.1, gain_db=1.0),
            EqBand(freq=2600, q=1.1, gain_db=0.8),
        ]

    if median_f0 < 115:
        register_label = "Deep Bass / Baritone"
    elif median_f0 < 155:
        register_label = "Warm Tenor / Mid-Low"
    elif median_f0 < 205:
        register_label = "Balanced Alto / Mid"
    else:
        register_label = "Bright Soprano / High"

    if avg_zcr < 0.065:
        timbre_label = "Warm & Mellow"
    elif avg_zcr < 0.115:
        timbre_label = "Clear & Balanced"
    else:
        timbre_label = "Crisp & Airy"

    if cadence < 2.2:
        cadence_label = "Measured"
    elif cadence < 4.2:
        cadence_label = "Conversational"
    else:
        cadence_label = "Brisk"

    summary = AcousticSummary(
        detected_f0_hz=round(median_f0, 1),
        pitch_spread_hz=round(pitch_spread, 1),
        register_label=register_label,
        brightness_zcr=round(avg_zcr, 4),
        timbre_label=timbre_label,
        cadence_peaks_per_sec=round(cadence, 2),
        cadence_label=cadence_label,
        rms_db=round(rms_db, 1),
        duration_sec=round(duration_sec, 2),
        active_speech_ratio=round(active_ratio, 2),
    )
    return summary, eq_bands


def _choose_base_engine(summary: AcousticSummary) -> str:
    f0 = summary.detected_f0_hz
    if f0 >= 165.0:
        return "slt"
    if f0 < 126.0:
        return "rms"
    return "awb"


def _select_kokoro_blend(
    summary: AcousticSummary,
    accent: str,
) -> tuple[str, str, list[tuple[str, float]]]:
    """Select a weighted 2-voice Kokoro-82M embedding blend matching speaker pitch, timbre, and accent."""
    accent_l = (accent or "").lower()
    is_uk = any(tok in accent_l for tok in ("uk", "british", "english", "scottish", "london", "welsh", "irish"))
    f0 = summary.detected_f0_hz
    bright = summary.brightness_zcr >= 0.095

    if is_uk:
        lang = "en-gb"
        if f0 >= 195.0:
            pair = ("bf_alice", "bf_emma") if bright else ("bf_emma", "bf_isabella")
        elif f0 >= 155.0:
            pair = ("bf_isabella", "bf_lily") if bright else ("bf_isabella", "bf_emma")
        elif f0 >= 122.0:
            pair = ("bm_fable", "bm_lewis") if bright else ("bm_lewis", "bm_daniel")
        else:
            pair = ("bm_george", "bm_lewis")
    else:
        lang = "en-us"
        if f0 >= 205.0:
            pair = ("af_bella", "af_sky") if bright else ("af_heart", "af_bella")
        elif f0 >= 160.0:
            pair = ("af_heart", "af_sky") if bright else ("af_heart", "af_nicole")
        elif f0 >= 125.0:
            pair = ("am_adam", "am_puck") if bright else ("am_michael", "am_adam")
        else:
            pair = ("am_onyx", "am_michael")

    # Adjust blend ratio smoothly by pitch spread / brightness for more distinct personas
    w_primary = 0.65 if summary.brightness_zcr < 0.08 else 0.58
    w_secondary = round(1.0 - w_primary, 2)
    return pair[0], lang, [(pair[0], w_primary), (pair[1], w_secondary)]


def _slugify_voice_id(name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:24] or "voice"
    short = uuid.uuid4().hex[:6]
    return f"clone_{base}_{short}"


def verify_consent_and_clone(
    name: str,
    speaker_name: str,
    consent_phrase: str,
    consent_confirmed: bool,
    consent_audio_bytes: bytes,
    reference_audio_bytes: bytes,
    accent: str = "Custom Speaker",
    notes: str = "",
) -> tuple[VoiceInfo, ConsentSummary]:
    """Validate consent recording, extract acoustic fingerprint, and persist cloned voice."""
    ensure_directories()

    clean_name = (name or "").strip()
    clean_speaker = (speaker_name or "").strip()
    clean_phrase = (consent_phrase or "").strip()

    if not clean_name:
        raise ValueError("Please provide a name for the cloned voice.")
    if not clean_speaker:
        raise ValueError("Please enter the speaker's name for the consent record.")
    if not consent_confirmed:
        raise ValueError("You must confirm that the speaker granted explicit consent before cloning.")
    if len(clean_phrase) < 10:
        raise ValueError("Please provide the spoken consent statement.")

    # Decode & verify consent recording
    consent_pcm, consent_dur = decode_audio_to_pcm(consent_audio_bytes, ANALYSIS_SAMPLE_RATE)
    if consent_dur < MIN_CONSENT_DURATION_SEC:
        raise ValueError(
            f"Consent recording is too short ({consent_dur:.1f}s). "
            f"Please record at least {MIN_CONSENT_DURATION_SEC:.1f} seconds."
        )
    consent_rms = compute_rms(consent_pcm)
    if consent_rms < MIN_AUDIO_RMS:
        raise ValueError(
            "Consent recording appears silent or too quiet. Please check your microphone and re-record."
        )

    # Decode & verify reference audio
    ref_pcm, ref_dur = decode_audio_to_pcm(reference_audio_bytes, ANALYSIS_SAMPLE_RATE)
    if ref_dur < MIN_REFERENCE_DURATION_SEC:
        raise ValueError(
            f"Reference audio is too short ({ref_dur:.1f}s). "
            f"Please provide at least {MIN_REFERENCE_DURATION_SEC:.1f} seconds of clear speech."
        )
    ref_rms = compute_rms(ref_pcm)
    if ref_rms < MIN_AUDIO_RMS:
        raise ValueError(
            "Reference audio appears silent or too quiet. Please upload or record a clearer voice sample."
        )

    summary, eq_bands = analyze_voice_pcm(ref_pcm, ANALYSIS_SAMPLE_RATE)
    base_engine = _choose_base_engine(summary)
    base_f0 = _BASE_ENGINE_F0_HZ[base_engine]
    pitch_ratio = max(0.78, min(1.32, summary.detected_f0_hz / base_f0))
    kokoro_voice, kokoro_lang, kokoro_blend = _select_kokoro_blend(summary, accent)

    # Subtle speaking rate mapping centered around typical conversational cadence (3.4 peaks/s)
    rate_factor = max(0.86, min(1.18, 0.90 + (summary.cadence_peaks_per_sec / 18.0)))

    voice_id = _slugify_voice_id(clean_name)
    consent_id = f"consent_{uuid.uuid4().hex[:10]}"
    now_iso = datetime.now(timezone.utc).isoformat()
    consent_sha256 = hashlib.sha256(consent_audio_bytes).hexdigest()

    # Persist normalized WAV copies of consent and reference audio
    consent_audio_file = f"{consent_id}.wav"
    (CONSENTS_DIR / consent_audio_file).write_bytes(encode_wav(consent_pcm, ANALYSIS_SAMPLE_RATE))
    (VOICES_DIR / f"{voice_id}_ref.wav").write_bytes(encode_wav(ref_pcm, ANALYSIS_SAMPLE_RATE))

    consent_record = ConsentRecord(
        consent_id=consent_id,
        voice_id=voice_id,
        voice_name=clean_name,
        speaker_name=clean_speaker,
        consent_phrase=clean_phrase,
        consent_confirmed=True,
        created_at=now_iso,
        consent_audio_sha256=consent_sha256,
        consent_audio_duration_sec=round(consent_dur, 2),
        consent_audio_rms=round(consent_rms, 4),
        reference_audio_duration_sec=round(ref_dur, 2),
        reference_audio_rms=round(ref_rms, 4),
        consent_audio_file=consent_audio_file,
    )
    (CONSENTS_DIR / f"{consent_id}.json").write_text(
        consent_record.model_dump_json(indent=2),
        encoding="utf-8",
    )

    color_idx = int(consent_sha256[:4], 16) % len(_PASTEL_CLONE_SWATCHES)
    description = (
        f"Custom cloned voice ({summary.register_label}, {summary.timbre_label}). "
        + (notes.strip() if notes.strip() else f"Consent verified for {clean_speaker}.")
    )

    voice = VoiceInfo(
        id=voice_id,
        name=clean_name,
        description=description,
        accent=(accent or "Custom Speaker").strip(),
        gender_register=summary.register_label,
        archetype="Cloned Voice",
        tags=["Cloned", "Consent Verified", summary.timbre_label.split(" ")[0]],
        pastel_color=_PASTEL_CLONE_SWATCHES[color_idx],
        is_cloned=True,
        consent_id=consent_id,
        created_at=now_iso,
        acoustic_summary=summary,
        profile=VoiceAcousticProfile(
            base_engine=base_engine,  # type: ignore[arg-type]
            pitch_ratio=round(pitch_ratio, 3),
            rate_factor=round(rate_factor, 3),
            eq_bands=eq_bands,
            volume_db=0.4,
            kokoro_voice=kokoro_voice,
            kokoro_lang=kokoro_lang,
            kokoro_blend=kokoro_blend,
        ),
    )
    save_cloned_voice(voice)

    consent_summary = ConsentSummary(
        consent_id=consent_id,
        voice_id=voice_id,
        voice_name=clean_name,
        speaker_name=clean_speaker,
        created_at=now_iso,
        sha256_prefix=consent_sha256[:12],
        consent_duration_sec=round(consent_dur, 2),
    )
    return voice, consent_summary
