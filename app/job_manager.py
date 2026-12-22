"""Background streaming TTS job manager for novel-length text synthesis."""

from __future__ import annotations

import asyncio
import json
import threading
import uuid
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import AsyncGenerator, Dict, Optional

from app.audio_engine import (
    encode_mp3,
    encode_wav,
    make_silence_pcm,
    pcm_duration_sec,
    stitch_pcm,
)
from app.chunker import chunk_segments
from app.config import MAX_RETAINED_JOBS, TARGET_SAMPLE_RATE
from app.models import ChunkSpec, SSMLSegment, StreamStartRequest, VoiceInfo
from app.ssml_parser import parse_ssml
from app.tts_router import synthesize_segment_to_pcm
from app.voice_catalog import get_voices_map, list_characters, list_voices

_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="tts-worker")
_JOBS_LOCK = threading.Lock()
_JOBS: "OrderedDict[str, SynthesisJob]" = OrderedDict()


def synthesize_segments_to_pcm(
    segments: list[SSMLSegment],
    voices_map: Dict[str, VoiceInfo],
    default_voice_id: str,
    cancel_event: Optional[threading.Event] = None,
) -> bytes:
    """Render an ordered list of SSMLSegments into mono 24kHz s16le PCM."""
    fallback_voice = voices_map.get(default_voice_id) or next(iter(voices_map.values()))
    rendered_parts: list[bytes] = []

    for seg in segments:
        if cancel_event is not None and cancel_event.is_set():
            break
        if seg.kind == "break":
            silence = make_silence_pcm(seg.break_ms, TARGET_SAMPLE_RATE)
            if silence:
                rendered_parts.append(silence)
            continue

        voice = voices_map.get(seg.voice_name) or fallback_voice
        dsp_pcm = synthesize_segment_to_pcm(seg, voice)
        if dsp_pcm:
            rendered_parts.append(dsp_pcm)

    if not rendered_parts:
        return b""
    return stitch_pcm(rendered_parts, gap_ms=0, crossfade_ms=6, sample_rate=TARGET_SAMPLE_RATE)


@dataclass
class SynthesisJob:
    job_id: str
    default_voice: str
    chunks: list[ChunkSpec]
    voices_snapshot: Dict[str, VoiceInfo]
    xml_valid: bool
    warnings: list[str]
    total_chars: int
    estimated_duration_sec: float
    status: str = "running"  # running | completed | cancelled | error
    error: Optional[str] = None
    chunks_pcm: Dict[int, bytes] = field(default_factory=dict)
    chunks_duration: Dict[int, float] = field(default_factory=dict)
    stitched_pcm: Optional[bytes] = None
    mp3_cache: Optional[bytes] = None
    wav_cache: Optional[bytes] = None
    cancel_event: threading.Event = field(default_factory=threading.Event)
    done_event: threading.Event = field(default_factory=threading.Event)
    chunk_events: Dict[int, threading.Event] = field(default_factory=dict)
    cond: threading.Condition = field(default_factory=threading.Condition)


def _prune_old_jobs() -> None:
    with _JOBS_LOCK:
        while len(_JOBS) > MAX_RETAINED_JOBS:
            oldest_id, oldest_job = _JOBS.popitem(last=False)
            if oldest_job.status == "running":
                oldest_job.cancel_event.set()


def _run_job(job: SynthesisJob) -> None:
    try:
        for chunk in job.chunks:
            if job.cancel_event.is_set():
                with job.cond:
                    job.status = "cancelled"
                    job.done_event.set()
                    job.cond.notify_all()
                return

            pcm = synthesize_segments_to_pcm(
                chunk.segments,
                job.voices_snapshot,
                job.default_voice,
                cancel_event=job.cancel_event,
            )
            dur = round(pcm_duration_sec(pcm, TARGET_SAMPLE_RATE), 2)

            with job.cond:
                job.chunks_pcm[chunk.index] = pcm
                job.chunks_duration[chunk.index] = dur
                evt = job.chunk_events.get(chunk.index)
                if evt:
                    evt.set()
                job.cond.notify_all()

        with job.cond:
            job.status = "cancelled" if job.cancel_event.is_set() else "completed"
            job.done_event.set()
            job.cond.notify_all()
    except Exception as exc:
        with job.cond:
            job.status = "error"
            job.error = str(exc)
            job.done_event.set()
            for evt in job.chunk_events.values():
                evt.set()
            job.cond.notify_all()


def create_job(req: StreamStartRequest) -> SynthesisJob:
    voices = list_voices()
    voices_map = {v.id: v for v in voices}
    characters = list_characters()

    segments, warnings, xml_valid = parse_ssml(
        req.text,
        default_voice=req.default_voice,
        characters=characters,
        voices=voices,
        base_rate=req.rate,
        base_pitch_st=req.pitch_semitones,
        base_volume_db=req.volume_db,
        auto_dialogue=req.auto_dialogue,
    )
    chunks = chunk_segments(
        segments,
        max_chunk_chars=req.max_chunk_chars,
        voices_by_id=voices_map,
    )
    if not chunks:
        raise ValueError("No speakable text found after parsing SSML.")

    job_id = uuid.uuid4().hex[:12]
    total_chars = sum(c.char_count for c in chunks)
    est_dur = round(sum(c.estimated_duration_sec for c in chunks), 2)

    job = SynthesisJob(
        job_id=job_id,
        default_voice=req.default_voice,
        chunks=chunks,
        voices_snapshot=voices_map,
        xml_valid=xml_valid,
        warnings=warnings,
        total_chars=total_chars,
        estimated_duration_sec=est_dur,
        chunk_events={c.index: threading.Event() for c in chunks},
    )

    with _JOBS_LOCK:
        _JOBS[job_id] = job
    _prune_old_jobs()

    _EXECUTOR.submit(_run_job, job)
    return job


def get_job(job_id: str) -> Optional[SynthesisJob]:
    with _JOBS_LOCK:
        return _JOBS.get(job_id)


def cancel_job(job_id: str) -> bool:
    job = get_job(job_id)
    if not job:
        return False
    job.cancel_event.set()
    with job.cond:
        if job.status == "running":
            job.status = "cancelled"
        job.done_event.set()
        for evt in job.chunk_events.values():
            evt.set()
        job.cond.notify_all()
    return True


def get_job_status(job_id: str) -> Optional[dict]:
    """Return a JSON-serializable snapshot of a synthesis job and its ready chunks."""
    job = get_job(job_id)
    if not job:
        return None

    total = len(job.chunks)
    with job.cond:
        chunk_items: list[dict] = []
        completed = 0
        actual_duration = 0.0
        for c in job.chunks:
            ready = c.index in job.chunks_pcm
            dur = job.chunks_duration.get(c.index, c.estimated_duration_sec) if ready else c.estimated_duration_sec
            if ready:
                completed += 1
                actual_duration += job.chunks_duration.get(c.index, 0.0)
            chunk_items.append(
                {
                    "index": c.index,
                    "ready": ready,
                    "duration_sec": dur,
                    "primary_voice": c.primary_voice,
                    "primary_voice_name": c.primary_voice_name,
                    "character_name": c.character_name,
                    "pastel_color": c.pastel_color,
                    "preview_text": c.preview_text,
                    "audio_url": f"/api/tts/jobs/{job.job_id}/chunks/{c.index}?format=wav",
                    "mp3_url": f"/api/tts/jobs/{job.job_id}/chunks/{c.index}?format=mp3",
                }
            )
        status = job.status
        err = job.error

    progress_pct = int(round((completed / max(1, total)) * 100))
    return {
        "job_id": job.job_id,
        "status": status,
        "error": err,
        "completed_chunks": completed,
        "total_chunks": total,
        "progress_pct": progress_pct,
        "estimated_duration_sec": job.estimated_duration_sec,
        "total_duration_sec": round(actual_duration, 2),
        "download_mp3_url": f"/api/tts/jobs/{job.job_id}/download?format=mp3",
        "download_wav_url": f"/api/tts/jobs/{job.job_id}/download?format=wav",
        "chunks": chunk_items,
    }


def _format_sse(event: str, payload: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(payload)}\n\n"


async def stream_job_events(job_id: str) -> AsyncGenerator[str, None]:
    """Yield Server-Sent Events as each chunk finishes synthesizing."""
    job = get_job(job_id)
    if not job:
        yield _format_sse("job_error", {"error": "Job not found."})
        return

    yield _format_sse(
        "job_init",
        {
            "job_id": job.job_id,
            "total_chunks": len(job.chunks),
            "estimated_duration_sec": job.estimated_duration_sec,
            "status": job.status,
        },
    )

    emitted: set[int] = set()
    total = len(job.chunks)

    while True:
        newly_ready: list[tuple[int, float]] = []
        status = ""
        err: Optional[str] = None

        with job.cond:
            for c in job.chunks:
                if c.index in job.chunks_pcm and c.index not in emitted:
                    emitted.add(c.index)
                    newly_ready.append((c.index, job.chunks_duration.get(c.index, c.estimated_duration_sec)))
            status = job.status
            err = job.error

        for idx, dur in newly_ready:
            chunk = job.chunks[idx]
            pct = int(round((len(emitted) / max(1, total)) * 100))
            yield _format_sse(
                "chunk_ready",
                {
                    "index": idx,
                    "duration_sec": dur,
                    "primary_voice": chunk.primary_voice,
                    "primary_voice_name": chunk.primary_voice_name,
                    "character_name": chunk.character_name,
                    "pastel_color": chunk.pastel_color,
                    "preview_text": chunk.preview_text,
                    "audio_url": f"/api/tts/jobs/{job.job_id}/chunks/{idx}?format=wav",
                    "mp3_url": f"/api/tts/jobs/{job.job_id}/chunks/{idx}?format=mp3",
                    "completed_chunks": len(emitted),
                    "total_chunks": total,
                    "progress_pct": pct,
                },
            )

        if status == "completed" and len(emitted) >= total:
            actual_total = round(sum(job.chunks_duration.values()), 2)
            yield _format_sse(
                "job_complete",
                {
                    "job_id": job.job_id,
                    "total_chunks": total,
                    "total_duration_sec": actual_total,
                    "download_mp3_url": f"/api/tts/jobs/{job.job_id}/download?format=mp3",
                    "download_wav_url": f"/api/tts/jobs/{job.job_id}/download?format=wav",
                },
            )
            return

        if status == "cancelled":
            yield _format_sse(
                "job_cancelled",
                {
                    "job_id": job.job_id,
                    "completed_chunks": len(emitted),
                    "total_chunks": total,
                },
            )
            return

        if status == "error":
            yield _format_sse("job_error", {"job_id": job.job_id, "error": err or "Synthesis error."})
            return

        await asyncio.sleep(0.08)


def get_chunk_audio(job_id: str, index: int, fmt: str = "wav", timeout_sec: float = 30.0) -> Optional[bytes]:
    job = get_job(job_id)
    if not job or index < 0 or index >= len(job.chunks):
        return None

    evt = job.chunk_events.get(index)
    if evt and not evt.is_set():
        evt.wait(timeout=timeout_sec)

    with job.cond:
        pcm = job.chunks_pcm.get(index)
    if pcm is None:
        return None

    if fmt == "mp3":
        return encode_mp3(pcm, TARGET_SAMPLE_RATE)
    return encode_wav(pcm, TARGET_SAMPLE_RATE)


def get_full_audio(job_id: str, fmt: str = "mp3", timeout_sec: float = 300.0) -> Optional[bytes]:
    job = get_job(job_id)
    if not job:
        return None

    # Wait until background job completes (or is cancelled) so available chunks are stitched
    if not job.done_event.is_set():
        job.done_event.wait(timeout=timeout_sec)

    with job.cond:
        if fmt == "mp3" and job.mp3_cache is not None:
            return job.mp3_cache
        if fmt == "wav" and job.wav_cache is not None:
            return job.wav_cache

        if job.stitched_pcm is None:
            ordered = [job.chunks_pcm[i] for i in sorted(job.chunks_pcm.keys()) if job.chunks_pcm[i]]
            if not ordered:
                return None
            job.stitched_pcm = stitch_pcm(ordered, gap_ms=110, crossfade_ms=0, sample_rate=TARGET_SAMPLE_RATE)

        stitched = job.stitched_pcm

    if fmt == "mp3":
        data = encode_mp3(stitched, TARGET_SAMPLE_RATE)
        with job.cond:
            job.mp3_cache = data
        return data

    data = encode_wav(stitched, TARGET_SAMPLE_RATE)
    with job.cond:
        job.wav_cache = data
    return data
