FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PORT=8080 \
    HOST=0.0.0.0 \
    DATA_DIR=/app/data \
    TTS_BACKEND=auto \
    MODELS_DIR=/app/models \
    KOKORO_MODEL_PATH=/app/models/kokoro-v1.0.onnx \
    KOKORO_VOICES_PATH=/app/models/voices-v1.0.bin

# espeak-ng provides G2P phonemization for Kokoro-82M;
# libflite1 provides the lightweight offline fallback voices.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        espeak-ng \
        libespeak-ng1 \
        libflite1 \
        curl \
        ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Install Python dependencies first for better layer caching
# PyAV (>=12) binary wheels bundle FFmpeg and libmp3lame
COPY requirements.txt ./
RUN pip install --no-cache-dir --prefer-binary -r requirements.txt

# Bake Kokoro-82M v1.0 ONNX weights & voice embeddings into the image for fast cold starts
ARG KOKORO_MODEL_URL=https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.onnx
ARG KOKORO_VOICES_URL=https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin
RUN mkdir -p /app/models \
    && curl -fsSL "${KOKORO_MODEL_URL}" -o /app/models/kokoro-v1.0.onnx \
    && curl -fsSL "${KOKORO_VOICES_URL}" -o /app/models/voices-v1.0.bin

# Copy application source
COPY main.py ./
COPY app/ ./app/
COPY static/ ./static/
COPY scripts/ ./scripts/

# Run as a non-root user with writable data directory
RUN useradd --create-home --shell /usr/sbin/nologin appuser \
    && mkdir -p /app/data/voices /app/data/consents /app/data/jobs \
    && chown -R appuser:appuser /app

USER appuser

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=25s --retries=3 \
    CMD python3 -c "import os, urllib.request; port = os.environ.get('PORT', '8080'); urllib.request.urlopen(f'http://127.0.0.1:{port}/api/health', timeout=4).read()" || exit 1

# Single worker keeps in-memory SSE/polling streaming jobs and Kokoro ONNX model shared in one process;
# exec forwards SIGTERM directly to uvicorn for clean shutdowns.
CMD ["sh", "-c", "exec uvicorn main:app --host 0.0.0.0 --port ${PORT:-8080} --workers 1 --proxy-headers --forwarded-allow-ips='*'"]
