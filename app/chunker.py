"""Novel-length SSML segment chunker preserving prosody and voice switches."""

from __future__ import annotations

import re
from typing import Dict, Optional

from app.config import MAX_CHUNK_CHARS, MIN_CHUNK_CHARS
from app.models import ChunkSpec, SSMLSegment, VoiceInfo

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?…])\s+")
_CLAUSE_SPLIT_RE = re.compile(r"(?<=[,;:])\s+")
_CHARS_PER_SECOND_BASE = 14.2


def _split_long_text(text: str, limit: int) -> list[str]:
    """Split a long string into pieces <= limit on sentence, clause, or word boundaries."""
    cleaned = text.strip()
    if len(cleaned) <= limit:
        return [cleaned] if cleaned else []

    pieces: list[str] = []
    sentences = _SENTENCE_SPLIT_RE.split(cleaned)

    current = ""
    for sent in sentences:
        sent = sent.strip()
        if not sent:
            continue
        if len(sent) > limit:
            if current:
                pieces.append(current)
                current = ""
            # Split long sentence by clauses
            clauses = _CLAUSE_SPLIT_RE.split(sent)
            for clause in clauses:
                clause = clause.strip()
                if not clause:
                    continue
                if len(clause) > limit:
                    if current:
                        pieces.append(current)
                        current = ""
                    # Final fallback: word boundaries
                    words = clause.split()
                    buf = ""
                    for w in words:
                        candidate = f"{buf} {w}".strip()
                        if buf and len(candidate) > limit:
                            pieces.append(buf)
                            buf = w
                        else:
                            buf = candidate
                    if buf:
                        pieces.append(buf)
                else:
                    candidate = f"{current} {clause}".strip()
                    if current and len(candidate) > limit:
                        pieces.append(current)
                        current = clause
                    else:
                        current = candidate
        else:
            candidate = f"{current} {sent}".strip()
            if current and len(candidate) > limit:
                pieces.append(current)
                current = sent
            else:
                current = candidate

    if current:
        pieces.append(current)

    return pieces


def _expand_long_segments(segments: list[SSMLSegment], max_chunk_chars: int) -> list[SSMLSegment]:
    expanded: list[SSMLSegment] = []
    for seg in segments:
        if seg.kind == "break" or len(seg.text) <= max_chunk_chars:
            expanded.append(seg)
            continue
        for piece in _split_long_text(seg.text, max_chunk_chars):
            expanded.append(seg.model_copy(update={"text": piece}))
    return expanded


def _estimate_duration(segments: list[SSMLSegment]) -> float:
    total = 0.0
    for seg in segments:
        if seg.kind == "break":
            total += seg.break_ms / 1000.0
        else:
            rate = max(0.45, seg.rate)
            total += len(seg.text) / (_CHARS_PER_SECOND_BASE * rate)
    return round(total, 2)


def chunk_segments(
    segments: list[SSMLSegment],
    max_chunk_chars: int = 450,
    voices_by_id: Optional[Dict[str, VoiceInfo]] = None,
) -> list[ChunkSpec]:
    """Group SSML segments into streamable chunks suited for novel-length narration."""
    if not segments:
        return []

    limit = max(MIN_CHUNK_CHARS, min(MAX_CHUNK_CHARS, int(max_chunk_chars)))
    expanded = _expand_long_segments(segments, limit)
    voices_lookup = voices_by_id or {}

    chunks: list[ChunkSpec] = []
    current_segs: list[SSMLSegment] = []
    current_chars = 0
    current_voice: Optional[str] = None

    def _flush() -> None:
        nonlocal current_segs, current_chars, current_voice
        if not current_segs:
            return
        # Trim leading/trailing break-only fluff
        while current_segs and current_segs[-1].kind == "break":
            current_segs.pop()
        if not current_segs:
            current_chars = 0
            current_voice = None
            return

        text_segs = [s for s in current_segs if s.kind == "text"]
        if not text_segs:
            current_segs = []
            current_chars = 0
            current_voice = None
            return

        primary = text_segs[0].voice_name
        primary_char = text_segs[0].character_name
        voice_info = voices_lookup.get(primary)
        full_preview = " ".join(s.text for s in text_segs)
        if len(full_preview) > 96:
            full_preview = full_preview[:93].rstrip() + "..."

        chunks.append(
            ChunkSpec(
                index=len(chunks),
                segments=list(current_segs),
                preview_text=full_preview,
                primary_voice=primary,
                primary_voice_name=voice_info.name if voice_info else primary,
                character_name=primary_char,
                pastel_color=voice_info.pastel_color if voice_info else "#E8E0F7",
                char_count=current_chars,
                estimated_duration_sec=_estimate_duration(current_segs),
            )
        )
        current_segs = []
        current_chars = 0
        current_voice = None

    for seg in expanded:
        seg_len = len(seg.text) if seg.kind == "text" else 0
        is_voice_switch = (
            seg.kind == "text"
            and current_voice is not None
            and seg.voice_name != current_voice
        )

        # Start a fresh chunk on voice switch when we already have a meaningful amount
        if is_voice_switch and current_chars >= int(limit * 0.35):
            _flush()

        # Flush if adding this segment exceeds max_chunk_chars
        if current_segs and seg.kind == "text" and (current_chars + seg_len) > limit:
            _flush()

        current_segs.append(seg)
        current_chars += seg_len
        if seg.kind == "text" and current_voice is None:
            current_voice = seg.voice_name

    _flush()
    return chunks
