#!/usr/bin/env python3
"""Download Kokoro-82M ONNX model weights and voice embeddings into ./models/."""

from __future__ import annotations

import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

from app.config import MODELS_DIR  # noqa: E402
from app.kokoro_backend import download_kokoro_models  # noqa: E402


def main() -> int:
    print(f"Downloading Kokoro-82M model files into {MODELS_DIR} ...")
    model_path, voices_path = download_kokoro_models(MODELS_DIR)
    model_mb = model_path.stat().st_size / (1024 * 1024)
    voices_mb = voices_path.stat().st_size / (1024 * 1024)
    print(f"  OK: {model_path.name} ({model_mb:.1f} MB)")
    print(f"  OK: {voices_path.name} ({voices_mb:.1f} MB)")
    print("Kokoro-82M is ready. Start the server and verify /api/health reports active_backend='kokoro'.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
