"""Thread-safe Kokoro-82M (kokoro-onnx) neural speech synthesis backend."""

from __future__ import annotations

import array
import re
import threading
import urllib.request
from pathlib import Path
from typing import Any, Optional

from app.config import (
    KOKORO_AUTO_DOWNLOAD,
    KOKORO_MODEL_PATH,
    KOKORO_MODEL_URL,
    KOKORO_VOICES_PATH,
    KOKORO_VOICES_URL,
    MODELS_DIR,
    TARGET_SAMPLE_RATE,
)

_KOKORO_LOCK = threading.Lock()
_KOKORO_INSTANCE: Any = None
_UNAVAILABLE_REASON: Optional[str] = None
_LOAD_ATTEMPTED = False

_CHAR_REPLACEMENTS = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u201a": "'",
        "\u201b": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u201e": '"',
        "\u2013": " - ",
        "\u2014": ", ",
        "\u2015": ", ",
        "\u2026": "...",
        "\u00a0": " ",
        "\u2022": ", ",
        "\u00ab": '"',
        "\u00bb": '"',
    }
)
_MARKDOWN_NOISE_RE = re.compile(r"[*_`~#]+")
_WHITESPACE_RE = re.compile(r"\s+")
_HAS_ALNUM_RE = re.compile(r"[A-Za-z0-9]")


def sanitize_for_kokoro(text: str) -> str:
    """Clean markdown symbols and normalize typography so Kokoro reads naturally."""
    if not text:
        return ""
    cleaned = text.translate(_CHAR_REPLACEMENTS)
    cleaned = _MARKDOWN_NOISE_RE.sub("", cleaned)
    cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip()
    return cleaned


def float_samples_to_pcm16(samples: Any) -> bytes:
    """Convert normalized float samples ([-1.0, 1.0]) into signed 16-bit mono LE PCM bytes."""
    if samples is None:
        return b""

    # Fast vectorized path when NumPy is installed
    try:
        import numpy as np

        arr = np.asarray(samples, dtype=np.float32).reshape(-1)
        if arr.size == 0:
            return b""
        clipped = np.clip(arr, -1.0, 1.0)
        return (clipped * 32767.0).astype("<i2").tobytes()
    except ImportError:
        pass

    # Pure-Python fallback (useful for unit tests without NumPy)
    out = array.array("h")
    for raw in samples:
        val = float(raw)
        if val > 1.0:
            val = 1.0
        elif val < -1.0:
            val = -1.0
        out.append(int(round(val * 32767.0)))
    return out.tobytes()


def _download_file_atomic(url: str, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = dest.with_suffix(dest.suffix + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "pastel-voice-studio/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=180) as resp, open(tmp_path, "wb") as out:
            while True:
                chunk = resp.read(1024 * 1024)
                if not chunk:
                    break
                out.write(chunk)
        tmp_path.replace(dest)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def download_kokoro_models(
    dest_dir: Path = MODELS_DIR,
    model_url: str = KOKORO_MODEL_URL,
    voices_url: str = KOKORO_VOICES_URL,
) -> tuple[Path, Path]:
    """Download Kokoro-82M ONNX weights and voice style embeddings into `dest_dir`."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    model_path = dest_dir / "kokoro-v1.0.onnx"
    voices_path = dest_dir / "voices-v1.0.bin"

    if not model_path.exists() or model_path.stat().st_size == 0:
        _download_file_atomic(model_url, model_path)
    if not voices_path.exists() or voices_path.stat().st_size == 0:
        _download_file_atomic(voices_url, voices_path)

    return model_path, voices_path


def set_kokoro_instance_for_testing(instance: Any, reason: Optional[str] = None) -> None:
    """Inject or clear a mock Kokoro instance for automated tests."""
    global _KOKORO_INSTANCE, _UNAVAILABLE_REASON, _LOAD_ATTEMPTED
    with _KOKORO_LOCK:
        _KOKORO_INSTANCE = instance
        _UNAVAILABLE_REASON = reason
        _LOAD_ATTEMPTED = instance is not None or reason is not None


def _ensure_kokoro() -> Any:
    global _KOKORO_INSTANCE, _UNAVAILABLE_REASON, _LOAD_ATTEMPTED
    if _KOKORO_INSTANCE is not None:
        return _KOKORO_INSTANCE
    with _KOKORO_LOCK:
        if _KOKORO_INSTANCE is not None:
            return _KOKORO_INSTANCE
        if _LOAD_ATTEMPTED:
            return None

        _LOAD_ATTEMPTED = True
        try:
            from kokoro_onnx import Kokoro
        except ImportError:
            _UNAVAILABLE_REASON = (
                "Package 'kokoro-onnx' is not installed. Run: pip install -r requirements.txt"
            )
            return None

        model_path = KOKORO_MODEL_PATH
        voices_path = KOKORO_VOICES_PATH

        if (not model_path.exists() or not voices_path.exists()) and KOKORO_AUTO_DOWNLOAD:
            try:
                model_path, voices_path = download_kokoro_models(model_path.parent)
            except Exception as exc:
                _UNAVAILABLE_REASON = f"Failed to auto-download Kokoro-82M weights: {exc}"
                return None

        if not model_path.exists() or not voices_path.exists():
            _UNAVAILABLE_REASON = (
                f"Kokoro-82M model files missing at {model_path.parent}. "
                "Run: python3 scripts/download_kokoro.py"
            )
            return None

        try:
            _KOKORO_INSTANCE = Kokoro(str(model_path), str(voices_path))
            _UNAVAILABLE_REASON = None
            return _KOKORO_INSTANCE
        except Exception as exc:
            _UNAVAILABLE_REASON = f"Failed to load Kokoro-82M model: {exc}"
            return None


def is_kokoro_available() -> bool:
    return _ensure_kokoro() is not None


def get_kokoro_status() -> dict:
    available = is_kokoro_available()
    model_exists = KOKORO_MODEL_PATH.exists()
    voices_exists = KOKORO_VOICES_PATH.exists()
    available_voices: list[str] = []
    if available and hasattr(_KOKORO_INSTANCE, "get_voices"):
        try:
            available_voices = list(_KOKORO_INSTANCE.get_voices())
        except Exception:
            available_voices = []

    return {
        "available": available,
        "model_present": model_exists,
        "voices_present": voices_exists,
        "model_path": str(KOKORO_MODEL_PATH),
        "voices_path": str(KOKORO_VOICES_PATH),
        "voice_count": len(available_voices),
        "reason": None if available else _UNAVAILABLE_REASON,
    }


def _resolve_voice_arg(
    kokoro: Any,
    voice_id: str,
    blend: Optional[list[tuple[str, float]]],
) -> Any:
    """Resolve either a single Kokoro voice name or a weighted voice-style embedding blend."""
    known: set[str] = set()
    if hasattr(kokoro, "get_voices"):
        try:
            known = set(kokoro.get_voices())
        except Exception:
            known = set()

    if blend and hasattr(kokoro, "get_voice_style"):
        valid_pairs = [
            (v_name, float(weight))
            for v_name, weight in blend
            if float(weight) > 0.0 and (not known or v_name in known)
        ]
        if valid_pairs:
            total_w = sum(w for _, w in valid_pairs)
            if total_w > 0.0:
                if len(valid_pairs) == 1:
                    return valid_pairs[0][0]
                blended = None
                for v_name, weight in valid_pairs:
                    style = kokoro.get_voice_style(v_name)
                    norm_w = weight / total_w
                    weighted = style * norm_w
                    blended = weighted if blended is None else (blended + weighted)
                if blended is not None:
                    return blended

    if known and voice_id not in known:
        if "af_heart" in known:
            return "af_heart"
        return sorted(known)[0]
    return voice_id


def synthesize_kokoro_pcm(
    text: str,
    voice_id: str = "af_heart",
    lang: str = "en-us",
    speed: float = 1.0,
    blend: Optional[list[tuple[str, float]]] = None,
) -> tuple[bytes, int]:
    """Synthesize speech using Kokoro-82M ONNX into mono s16le PCM bytes and sample rate."""
    cleaned = sanitize_for_kokoro(text)
    if not cleaned or not _HAS_ALNUM_RE.search(cleaned):
        return b"", TARGET_SAMPLE_RATE

    kokoro = _ensure_kokoro()
    if kokoro is None:
        raise RuntimeError(_UNAVAILABLE_REASON or "Kokoro-82M backend is unavailable.")

    clamped_speed = max(0.55, min(1.85, float(speed)))
    with _KOKORO_LOCK:
        voice_arg = _resolve_voice_arg(kokoro, voice_id, blend)
        samples, sample_rate = kokoro.create(
            cleaned,
            voice=voice_arg,
            speed=clamped_speed,
            lang=lang or "en-us",
        )

    pcm_bytes = float_samples_to_pcm16(samples)
    return pcm_bytes, int(sample_rate or TARGET_SAMPLE_RATE)
