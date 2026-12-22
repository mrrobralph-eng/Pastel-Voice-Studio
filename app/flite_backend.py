"""Thread-safe CMU Flite ctypes speech synthesis backend."""

from __future__ import annotations

import ctypes
import re
import threading
from typing import Dict

_FLITE_LOCK = threading.Lock()
_INITIALIZED = False
_FLITE_LIB: ctypes.CDLL | None = None
_VOICES: Dict[str, ctypes.c_void_p] = {}
_VOICE_LIBS: Dict[str, ctypes.CDLL] = {}


class _CstWave(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_char_p),
        ("sample_rate", ctypes.c_int),
        ("num_samples", ctypes.c_int),
        ("num_channels", ctypes.c_int),
        ("samples", ctypes.POINTER(ctypes.c_short)),
    ]


_CHAR_REPLACEMENTS = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u201a": "'",
        "\u201b": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u201e": '"',
        "\u2013": ", ",
        "\u2014": ", ",
        "\u2015": ", ",
        "\u2026": "...",
        "\u00a0": " ",
        "\u2022": ", ",
        "\u00ab": '"',
        "\u00bb": '"',
    }
)

_WHITESPACE_RE = re.compile(r"\s+")
_HAS_ALNUM_RE = re.compile(r"[A-Za-z0-9]")


def sanitize_for_flite(text: str) -> str:
    """Normalize Unicode punctuation and whitespace into clean ASCII for Flite."""
    if not text:
        return ""
    cleaned = text.translate(_CHAR_REPLACEMENTS)
    # Remove any remaining non-ASCII bytes gently while preserving words
    cleaned = cleaned.encode("ascii", errors="ignore").decode("ascii")
    # Collapse repeated punctuation noise
    cleaned = re.sub(r"[*_`~#<>{}\[\]\\|]+", " ", cleaned)
    cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip()
    return cleaned


def _ensure_initialized() -> None:
    global _INITIALIZED, _FLITE_LIB
    if _INITIALIZED:
        return
    with _FLITE_LOCK:
        if _INITIALIZED:
            return

        flite = ctypes.CDLL("libflite.so.1", mode=ctypes.RTLD_GLOBAL)
        ctypes.CDLL("libflite_usenglish.so.1", mode=ctypes.RTLD_GLOBAL)
        ctypes.CDLL("libflite_cmulex.so.1", mode=ctypes.RTLD_GLOBAL)

        flite.flite_init.restype = ctypes.c_int
        flite.flite_init()

        flite.flite_text_to_wave.argtypes = [ctypes.c_char_p, ctypes.c_void_p]
        flite.flite_text_to_wave.restype = ctypes.POINTER(_CstWave)
        flite.delete_wave.argtypes = [ctypes.POINTER(_CstWave)]
        flite.delete_wave.restype = None

        for engine_name in ("slt", "rms", "awb", "kal16"):
            lib = ctypes.CDLL(f"libflite_cmu_us_{engine_name}.so.1", mode=ctypes.RTLD_GLOBAL)
            register_fn = getattr(lib, f"register_cmu_us_{engine_name}")
            register_fn.argtypes = [ctypes.c_char_p]
            register_fn.restype = ctypes.c_void_p
            voice_ptr = register_fn(None)
            if not voice_ptr:
                raise RuntimeError(f"Failed to register Flite voice '{engine_name}'")
            _VOICE_LIBS[engine_name] = lib
            _VOICES[engine_name] = voice_ptr

        _FLITE_LIB = flite
        _INITIALIZED = True


def get_available_engines() -> list[str]:
    """Return available CMU Flite base engine identifiers."""
    _ensure_initialized()
    return list(_VOICES.keys())


def synthesize_raw_pcm(text: str, base_engine: str = "slt") -> tuple[bytes, int]:
    """Synthesize text to signed 16-bit mono little-endian PCM bytes.

    Returns (pcm_bytes, sample_rate). Returns (b"", 16000) if text contains
    no speakable alphanumeric characters.
    """
    cleaned = sanitize_for_flite(text)
    if not cleaned or not _HAS_ALNUM_RE.search(cleaned):
        return b"", 16000

    _ensure_initialized()
    assert _FLITE_LIB is not None

    voice_ptr = _VOICES.get(base_engine) or _VOICES["slt"]
    encoded = cleaned.encode("ascii", errors="ignore")

    with _FLITE_LOCK:
        wave_ptr = _FLITE_LIB.flite_text_to_wave(encoded, voice_ptr)
        if not wave_ptr:
            return b"", 16000
        try:
            wave = wave_ptr.contents
            num_samples = int(wave.num_samples)
            sample_rate = int(wave.sample_rate) or 16000
            if num_samples <= 0 or not wave.samples:
                return b"", sample_rate
            pcm_bytes = ctypes.string_at(wave.samples, num_samples * 2)
            return pcm_bytes, sample_rate
        finally:
            _FLITE_LIB.delete_wave(wave_ptr)
