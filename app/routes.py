"""FastAPI route definitions for Pastel Voice Studio."""

from __future__ import annotations

import asyncio
import re
from typing import Literal

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import Response, StreamingResponse

from app.audio_engine import encode_mp3, encode_wav
from app.chunker import chunk_segments
from app.config import MAX_AUDIO_UPLOAD_BYTES, TARGET_SAMPLE_RATE
from app.flite_backend import get_available_engines
from app.job_manager import (
    cancel_job,
    create_job,
    get_chunk_audio,
    get_full_audio,
    get_job,
    get_job_status,
    stream_job_events,
    synthesize_segments_to_pcm,
)

_RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$", re.IGNORECASE)


def _audio_response(
    request: Request,
    audio_bytes: bytes,
    media_type: str,
    cache_control: str = "no-cache",
) -> Response:
    """Serve audio bytes with Accept-Ranges, HEAD, and 206 Partial Content support."""
    total = len(audio_bytes)
    base_headers = {
        "Accept-Ranges": "bytes",
        "Cache-Control": cache_control,
    }

    if request.method == "HEAD":
        return Response(
            content=b"",
            status_code=200,
            media_type=media_type,
            headers={**base_headers, "Content-Length": str(total)},
        )

    range_header = request.headers.get("range", "").strip()
    if range_header and total > 0:
        m = _RANGE_RE.match(range_header)
        if m:
            start_str, end_str = m.group(1), m.group(2)
            if not start_str and end_str:
                # Suffix range: last N bytes
                length = int(end_str)
                if length <= 0:
                    return Response(
                        status_code=416,
                        headers={"Content-Range": f"bytes */{total}"},
                    )
                start = max(0, total - length)
                end = total - 1
            else:
                start = int(start_str) if start_str else 0
                end = int(end_str) if end_str else total - 1
                if start >= total or end < start:
                    return Response(
                        status_code=416,
                        headers={"Content-Range": f"bytes */{total}"},
                    )
                end = min(end, total - 1)

            sliced = audio_bytes[start : end + 1]
            return Response(
                content=sliced,
                status_code=206,
                media_type=media_type,
                headers={
                    **base_headers,
                    "Content-Range": f"bytes {start}-{end}/{total}",
                    "Content-Length": str(len(sliced)),
                },
            )

    return Response(
        content=audio_bytes,
        status_code=200,
        media_type=media_type,
        headers={**base_headers, "Content-Length": str(total)},
    )
from app.models import (
    CharacterCreateRequest,
    CharacterProfile,
    CloneResponse,
    ConsentSummary,
    SSMLParseRequest,
    SSMLParseResponse,
    StreamStartRequest,
    StreamStartResponse,
    SynthesizeRequest,
    VoiceInfo,
)
from app.ssml_parser import parse_ssml
from app.voice_catalog import (
    create_character,
    delete_character,
    delete_cloned_voice,
    get_voice,
    get_voices_map,
    list_characters,
    list_consent_summaries,
    list_voices,
    update_character,
)
from app.voice_cloner import verify_consent_and_clone

router = APIRouter(prefix="/api")

SAMPLE_NOVEL_SSML = """<speak>
  <p>
    <voice name="Narrator">
      Chapter One: The Lantern Above the Fog.
      <break time="550ms"/>
      Rain brushed the curved windows of the harbor observatory as midnight approached on <say-as interpret-as="date">2026-10-14</say-as>. Down below, the tide whispered against old timber pilings, and <emphasis level="moderate">three</emphasis> copper bells chimed the hour.
    </voice>
  </p>
  <p>
    <voice name="Elara">
      <prosody rate="105%">Rowan, look at the brass dial.</prosody>
      <break time="300ms"/>
      The needle has locked onto sector <say-as interpret-as="digits">407</say-as>, and it hasn't stopped humming since dusk.
    </voice>
  </p>
  <p>
    <voice name="Rowan">
      <prosody rate="94%">Aye, I hear it too.</prosody>
      <break time="350ms"/>
      My grandfather kept a journal about the <sub alias="Royal Observatory Astronomical Registry">ROAR</sub> beacon. He swore it only woke when someone stood on the eastern pier carrying a glass map.
    </voice>
  </p>
  <p>
    <voice name="Pip">
      <prosody rate="112%" pitch="+1st">Ooh! Glass maps! Adventure! Remember to bring snacks, please, this tiny clockwork wing dislikes chilly weather.</prosody>
    </voice>
  </p>
  <p>
    <voice name="Vesper">
      <prosody rate="86%" pitch="-1st">Patience, little spark.</prosody>
      <break time="600ms"/>
      <emphasis level="strong">Listen carefully.</emphasis> The fog is parting beyond the <say-as interpret-as="ordinal">2</say-as> breakwater. Whatever answered our lamp is already climbing the stone steps.
    </voice>
  </p>
  <p>
    <voice name="Narrator">
      <prosody rate="92%">Elara drew the lantern close, traced the silver compass rose with one trembling thumb, and opened the heavy oak door to the salt-bright night.</prosody>
    </voice>
  </p>
</speak>"""


@router.get("/health")
async def health() -> dict:
    from app.kokoro_backend import get_kokoro_status
    from app.tts_router import get_active_backend

    backend = get_active_backend()
    return {
        "status": "ok",
        "active_backend": backend,
        "sample_rate": TARGET_SAMPLE_RATE,
        "kokoro": get_kokoro_status(),
        "engines": get_available_engines(),
        "voice_count": len(list_voices()),
        "character_count": len(list_characters()),
    }


@router.get("/voices", response_model=list[VoiceInfo])
async def api_list_voices() -> list[VoiceInfo]:
    return list_voices()


@router.delete("/voices/{voice_id}")
async def api_delete_voice(voice_id: str) -> dict:
    try:
        deleted = delete_cloned_voice(voice_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail="Voice not found.")
    return {"deleted": True, "voice_id": voice_id}


@router.api_route("/voices/{voice_id}/preview", methods=["GET", "HEAD"])
async def api_preview_voice(
    request: Request,
    voice_id: str,
    fmt: Literal["wav", "mp3"] = Query(default="wav", alias="format"),
) -> Response:
    voice = get_voice(voice_id)
    if not voice:
        raise HTTPException(status_code=404, detail="Voice not found.")

    sample_text = (
        f"Hello, I am {voice.name}. "
        f"Welcome to Pastel Voice Studio, where every story finds its own warmth and cadence."
    )
    voices_map = get_voices_map()
    segments, _, _ = parse_ssml(sample_text, voice.id, list_characters(), list(voices_map.values()))
    pcm = await asyncio.to_thread(synthesize_segments_to_pcm, segments, voices_map, voice.id)
    if fmt == "mp3":
        audio_bytes = await asyncio.to_thread(encode_mp3, pcm, TARGET_SAMPLE_RATE)
        return _audio_response(request, audio_bytes, "audio/mpeg", cache_control="public, max-age=300")
    audio_bytes = encode_wav(pcm, TARGET_SAMPLE_RATE)
    return _audio_response(request, audio_bytes, "audio/wav", cache_control="public, max-age=300")


@router.get("/characters", response_model=list[CharacterProfile])
async def api_list_characters() -> list[CharacterProfile]:
    return list_characters()


@router.post("/characters", response_model=CharacterProfile)
async def api_create_character(req: CharacterCreateRequest) -> CharacterProfile:
    if not get_voice(req.voice_id):
        raise HTTPException(status_code=400, detail=f"Voice '{req.voice_id}' does not exist.")
    return create_character(req)


@router.put("/characters/{char_id}", response_model=CharacterProfile)
async def api_update_character(char_id: str, req: CharacterCreateRequest) -> CharacterProfile:
    if not get_voice(req.voice_id):
        raise HTTPException(status_code=400, detail=f"Voice '{req.voice_id}' does not exist.")
    updated = update_character(char_id, req)
    if not updated:
        raise HTTPException(status_code=404, detail="Character not found.")
    return updated


@router.delete("/characters/{char_id}")
async def api_delete_character(char_id: str) -> dict:
    deleted = delete_character(char_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Character not found.")
    return {"deleted": True, "id": char_id}


@router.post("/ssml/parse", response_model=SSMLParseResponse)
async def api_parse_ssml(req: SSMLParseRequest) -> SSMLParseResponse:
    voices = list_voices()
    voices_map = {v.id: v for v in voices}
    characters = list_characters()

    segments, warnings, xml_valid = parse_ssml(
        req.text,
        default_voice=req.default_voice,
        characters=characters,
        voices=voices,
        auto_dialogue=req.auto_dialogue,
    )
    chunks = chunk_segments(segments, max_chunk_chars=req.max_chunk_chars, voices_by_id=voices_map)

    detected_voices = sorted({s.voice_name for s in segments if s.kind == "text"})
    detected_chars = sorted({s.character_name for s in segments if s.kind == "text" and s.character_name})
    word_count = sum(len(s.text.split()) for s in segments if s.kind == "text")
    char_count = sum(len(s.text) for s in segments if s.kind == "text")
    est_dur = round(sum(c.estimated_duration_sec for c in chunks), 2)

    return SSMLParseResponse(
        xml_valid=xml_valid,
        warnings=warnings,
        char_count=char_count,
        word_count=word_count,
        segment_count=len(segments),
        chunk_count=len(chunks),
        estimated_duration_sec=est_dur,
        detected_voices=detected_voices,
        detected_characters=detected_chars,
        chunks=chunks,
    )


@router.post("/tts/synthesize")
async def api_synthesize(req: SynthesizeRequest) -> Response:
    voices = list_voices()
    voices_map = {v.id: v for v in voices}
    characters = list_characters()

    segments, _, _ = parse_ssml(
        req.text,
        default_voice=req.voice_id,
        characters=characters,
        voices=voices,
        base_rate=req.rate,
        base_pitch_st=req.pitch_semitones,
        base_volume_db=req.volume_db,
        auto_dialogue=req.auto_dialogue,
    )
    if not segments:
        raise HTTPException(status_code=400, detail="No speakable text found.")

    pcm = await asyncio.to_thread(synthesize_segments_to_pcm, segments, voices_map, req.voice_id)
    if req.format == "mp3":
        mp3_bytes = await asyncio.to_thread(encode_mp3, pcm, TARGET_SAMPLE_RATE)
        return Response(
            content=mp3_bytes,
            media_type="audio/mpeg",
            headers={"Content-Disposition": 'inline; filename="speech.mp3"'},
        )

    wav_bytes = encode_wav(pcm, TARGET_SAMPLE_RATE)
    return Response(
        content=wav_bytes,
        media_type="audio/wav",
        headers={"Content-Disposition": 'inline; filename="speech.wav"'},
    )


@router.post("/tts/stream/start", response_model=StreamStartResponse)
async def api_stream_start(req: StreamStartRequest) -> StreamStartResponse:
    try:
        job = create_job(req)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    chunk_meta = [
        {
            "index": c.index,
            "preview_text": c.preview_text,
            "primary_voice": c.primary_voice,
            "primary_voice_name": c.primary_voice_name,
            "character_name": c.character_name,
            "pastel_color": c.pastel_color,
            "char_count": c.char_count,
            "estimated_duration_sec": c.estimated_duration_sec,
            "audio_url": f"/api/tts/jobs/{job.job_id}/chunks/{c.index}?format=wav",
        }
        for c in job.chunks
    ]

    return StreamStartResponse(
        job_id=job.job_id,
        xml_valid=job.xml_valid,
        warnings=job.warnings,
        total_chunks=len(job.chunks),
        total_chars=job.total_chars,
        estimated_duration_sec=job.estimated_duration_sec,
        stream_url=f"/api/tts/jobs/{job.job_id}/stream",
        download_mp3_url=f"/api/tts/jobs/{job.job_id}/download?format=mp3",
        download_wav_url=f"/api/tts/jobs/{job.job_id}/download?format=wav",
        chunks=chunk_meta,
    )


@router.get("/tts/jobs/{job_id}/status")
async def api_job_status(job_id: str) -> Response:
    status_data = get_job_status(job_id)
    if status_data is None:
        raise HTTPException(status_code=404, detail="Synthesis job not found.")
    import json

    return Response(
        content=json.dumps(status_data),
        media_type="application/json",
        headers={"Cache-Control": "no-store"},
    )


@router.get("/tts/jobs/{job_id}/stream")
async def api_stream_job(job_id: str) -> StreamingResponse:
    if not get_job(job_id):
        raise HTTPException(status_code=404, detail="Synthesis job not found.")
    return StreamingResponse(
        stream_job_events(job_id),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.api_route("/tts/jobs/{job_id}/chunks/{index}", methods=["GET", "HEAD"])
async def api_get_chunk(
    request: Request,
    job_id: str,
    index: int,
    fmt: Literal["wav", "mp3"] = Query(default="wav", alias="format"),
) -> Response:
    audio_bytes = await asyncio.to_thread(get_chunk_audio, job_id, index, fmt)
    if audio_bytes is None:
        raise HTTPException(status_code=404, detail="Chunk audio not available.")
    media_type = "audio/mpeg" if fmt == "mp3" else "audio/wav"
    return _audio_response(request, audio_bytes, media_type, cache_control="public, max-age=3600")


@router.get("/tts/jobs/{job_id}/download")
async def api_download_job(
    job_id: str,
    fmt: Literal["mp3", "wav"] = Query(default="mp3", alias="format"),
) -> Response:
    job = get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Synthesis job not found.")
    audio_bytes = await asyncio.to_thread(get_full_audio, job_id, fmt)
    if audio_bytes is None:
        raise HTTPException(status_code=404, detail="No audio available to download.")
    media_type = "audio/mpeg" if fmt == "mp3" else "audio/wav"
    filename = f"pastel-narration-{job_id}.{fmt}"
    return Response(
        content=audio_bytes,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Content-Length": str(len(audio_bytes)),
        },
    )


@router.post("/tts/jobs/{job_id}/cancel")
async def api_cancel_job(job_id: str) -> dict:
    ok = cancel_job(job_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Synthesis job not found.")
    return {"cancelled": True, "job_id": job_id}


@router.post("/clone", response_model=CloneResponse)
async def api_clone_voice(
    name: str = Form(...),
    speaker_name: str = Form(...),
    consent_phrase: str = Form(...),
    consent_confirmed: bool = Form(...),
    accent: str = Form(default="Custom Speaker"),
    notes: str = Form(default=""),
    consent_audio: UploadFile = File(...),
    reference_audio: UploadFile = File(...),
) -> CloneResponse:
    consent_bytes = await consent_audio.read(MAX_AUDIO_UPLOAD_BYTES + 1)
    if len(consent_bytes) > MAX_AUDIO_UPLOAD_BYTES:
        raise HTTPException(status_code=400, detail="Consent audio exceeds 25 MB limit.")
    ref_bytes = await reference_audio.read(MAX_AUDIO_UPLOAD_BYTES + 1)
    if len(ref_bytes) > MAX_AUDIO_UPLOAD_BYTES:
        raise HTTPException(status_code=400, detail="Reference audio exceeds 25 MB limit.")

    try:
        voice, consent = await asyncio.to_thread(
            verify_consent_and_clone,
            name=name,
            speaker_name=speaker_name,
            consent_phrase=consent_phrase,
            consent_confirmed=consent_confirmed,
            consent_audio_bytes=consent_bytes,
            reference_audio_bytes=ref_bytes,
            accent=accent,
            notes=notes,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return CloneResponse(
        voice=voice,
        consent=consent,
        message=f"Cloned voice '{voice.name}' created with verified consent record {consent.consent_id}.",
    )


@router.get("/consents", response_model=list[ConsentSummary])
async def api_list_consents() -> list[ConsentSummary]:
    return list_consent_summaries()


@router.get("/samples/novel")
async def api_sample_novel() -> dict:
    return {
        "title": "Chapter One: The Lantern Above the Fog",
        "ssml": SAMPLE_NOVEL_SSML,
    }
