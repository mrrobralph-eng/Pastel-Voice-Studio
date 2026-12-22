"""Application configuration and filesystem paths."""

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("DATA_DIR", str(BASE_DIR / "data")))
VOICES_DIR = DATA_DIR / "voices"
CONSENTS_DIR = DATA_DIR / "consents"
JOBS_DIR = DATA_DIR / "jobs"
CHARACTERS_FILE = DATA_DIR / "characters.json"
STATIC_DIR = BASE_DIR / "static"

TARGET_SAMPLE_RATE = 24000
ANALYSIS_SAMPLE_RATE = 16000
MP3_BITRATE = 128000

TTS_BACKEND = os.environ.get("TTS_BACKEND", "auto").strip().lower()
MODELS_DIR = Path(os.environ.get("MODELS_DIR", str(BASE_DIR / "models")))
KOKORO_MODEL_PATH = Path(os.environ.get("KOKORO_MODEL_PATH", str(MODELS_DIR / "kokoro-v1.0.onnx")))
KOKORO_VOICES_PATH = Path(os.environ.get("KOKORO_VOICES_PATH", str(MODELS_DIR / "voices-v1.0.bin")))
KOKORO_MODEL_URL = (
    "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.onnx"
)
KOKORO_VOICES_URL = (
    "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin"
)
KOKORO_AUTO_DOWNLOAD = os.environ.get("KOKORO_AUTO_DOWNLOAD", "false").strip().lower() in (
    "1",
    "true",
    "yes",
)

MAX_TEXT_CHARS = 500_000
DEFAULT_CHUNK_CHARS = 450
MIN_CHUNK_CHARS = 150
MAX_CHUNK_CHARS = 2000

MIN_CONSENT_DURATION_SEC = 1.5
MIN_REFERENCE_DURATION_SEC = 2.0
MAX_AUDIO_UPLOAD_BYTES = 25 * 1024 * 1024  # 25 MB
MIN_AUDIO_RMS = 0.008

MAX_RETAINED_JOBS = 20


def ensure_directories() -> None:
    """Ensure all runtime data directories exist."""
    for directory in (DATA_DIR, VOICES_DIR, CONSENTS_DIR, JOBS_DIR, STATIC_DIR):
        directory.mkdir(parents=True, exist_ok=True)
