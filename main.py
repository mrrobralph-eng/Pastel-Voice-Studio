"""Pastel Voice Studio — FastAPI application entrypoint."""

from __future__ import annotations

import os
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.config import STATIC_DIR, ensure_directories
from app.routes import router as api_router
from app.tts_router import warm_up_backend


@asynccontextmanager
async def lifespan(_app: FastAPI):
    ensure_directories()
    # Warm up the active speech backend (Kokoro-82M neural if installed, else Flite fallback)
    warm_up_backend()
    yield


app = FastAPI(
    title="Pastel Voice Studio",
    description="Local SSML narrative speech synthesizer, streaming chunk player, and consent-verified voice cloning studio.",
    version="1.0.0",
    lifespan=lifespan,
)

ensure_directories()
app.include_router(api_router)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/", include_in_schema=False)
async def serve_index() -> FileResponse:
    return FileResponse(str(STATIC_DIR / "index.html"))


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8080"))
    default_host = "0.0.0.0" if (os.environ.get("K_SERVICE") or os.environ.get("RENDER")) else "127.0.0.1"
    host = os.environ.get("HOST", default_host)
    uvicorn.run(
        "main:app",
        host=host,
        port=port,
        reload=False,
        proxy_headers=True,
        forwarded_allow_ips="*",
    )
