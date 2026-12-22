"""Pluggable TTS backend router selecting Kokoro-82M (neural) with Flite fallback."""

from __future__ import annotations

from app import config
from app.audio_engine import apply_neural_prosody, apply_voice_dsp
from app.flite_backend import get_available_engines, synthesize_raw_pcm
from app.kokoro_backend import get_kokoro_status, is_kokoro_available, synthesize_kokoro_pcm
from app.models import SSMLSegment, VoiceInfo


def get_active_backend() -> str:
    """Resolve the active TTS backend from TTS_BACKEND ('auto' | 'kokoro' | 'flite')."""
    mode = (config.TTS_BACKEND or "auto").strip().lower()
    if mode == "flite":
        return "flite"
    if mode == "kokoro":
        if not is_kokoro_available():
            status = get_kokoro_status()
            raise RuntimeError(
                status.get("reason")
                or "TTS_BACKEND=kokoro was requested, but Kokoro-82M is unavailable."
            )
        return "kokoro"
    # Default: 'auto' prefers neural Kokoro-82M and falls back gracefully to offline Flite
    return "kokoro" if is_kokoro_available() else "flite"


def warm_up_backend() -> dict:
    """Warm up the active speech synthesis backend on application startup."""
    backend = get_active_backend()
    if backend == "kokoro":
        return {"active_backend": "kokoro", "kokoro": get_kokoro_status()}
    engines = get_available_engines()
    return {"active_backend": "flite", "engines": engines, "kokoro": get_kokoro_status()}


def synthesize_segment_to_pcm(seg: SSMLSegment, voice: VoiceInfo) -> bytes:
    """Render one text SSMLSegment using the active backend into 24kHz mono s16le PCM."""
    backend = get_active_backend()
    if backend == "kokoro":
        raw_pcm, raw_sr = synthesize_kokoro_pcm(
            text=seg.text,
            voice_id=voice.profile.kokoro_voice or "af_heart",
            lang=voice.profile.kokoro_lang or "en-us",
            speed=seg.rate,
            blend=voice.profile.kokoro_blend or None,
        )
        if not raw_pcm:
            return b""
        return apply_neural_prosody(
            raw_pcm,
            in_sr=raw_sr,
            pitch_st=seg.pitch_semitones,
            volume_db=seg.volume_db,
            out_sr=config.TARGET_SAMPLE_RATE,
        )

    raw_pcm, raw_sr = synthesize_raw_pcm(seg.text, voice.profile.base_engine)
    if not raw_pcm:
        return b""
    return apply_voice_dsp(
        raw_pcm,
        in_sr=raw_sr,
        profile=voice.profile,
        rate_mult=seg.rate,
        pitch_st=seg.pitch_semitones,
        volume_db=seg.volume_db,
        out_sr=config.TARGET_SAMPLE_RATE,
    )
