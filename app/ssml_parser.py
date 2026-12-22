"""SSML parser with prosody inheritance, say-as expansion, and dialogue detection."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import Dict, Optional

from app.models import CharacterProfile, SSMLSegment, VoiceInfo

_STRAY_AMP_RE = re.compile(r"&(?!amp;|lt;|gt;|quot;|apos;|#\d+;|#x[0-9a-fA-F]+;)")
_SPEAK_TAG_RE = re.compile(r"^\s*(?:<\?xml[^>]*\?>\s*)?<speak\b", re.IGNORECASE)
_TAG_STRIP_RE = re.compile(r"<[^>]+>")
_WHITESPACE_RE = re.compile(r"\s+")
_BREAK_TIME_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(ms|s)?\s*$", re.IGNORECASE)
_NUMBER_RE = re.compile(r"^-?\d+(?:\.\d+)?$")
_DIALOGUE_LINE_RE = re.compile(r"^([A-Za-z][A-Za-z0-9 '\-]{0,30})\s*:\s*(.+)$")

_BREAK_STRENGTH_MS: Dict[str, int] = {
    "none": 0,
    "x-weak": 120,
    "weak": 240,
    "medium": 420,
    "strong": 700,
    "x-strong": 1100,
}

_RATE_KEYWORDS: Dict[str, float] = {
    "x-slow": 0.65,
    "slow": 0.82,
    "medium": 1.0,
    "default": 1.0,
    "fast": 1.22,
    "x-fast": 1.48,
}

_PITCH_KEYWORDS_ST: Dict[str, float] = {
    "x-low": -4.0,
    "low": -2.0,
    "medium": 0.0,
    "default": 0.0,
    "high": 2.0,
    "x-high": 4.0,
}

_VOLUME_KEYWORDS_DB: Dict[str, float] = {
    "silent": -24.0,
    "x-soft": -8.0,
    "soft": -4.0,
    "medium": 0.0,
    "default": 0.0,
    "loud": 3.5,
    "x-loud": 6.5,
}

_ONES = [
    "zero",
    "one",
    "two",
    "three",
    "four",
    "five",
    "six",
    "seven",
    "eight",
    "nine",
    "ten",
    "eleven",
    "twelve",
    "thirteen",
    "fourteen",
    "fifteen",
    "sixteen",
    "seventeen",
    "eighteen",
    "nineteen",
]
_TENS = ["", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]
_SCALES = [(1_000_000_000, "billion"), (1_000_000, "million"), (1_000, "thousand")]
_ORDINAL_IRREG = {
    "one": "first",
    "two": "second",
    "three": "third",
    "five": "fifth",
    "eight": "eighth",
    "nine": "ninth",
    "twelve": "twelfth",
}


def _int_to_words(n: int) -> str:
    if n < 0:
        return "minus " + _int_to_words(-n)
    if n < 20:
        return _ONES[n]
    if n < 100:
        ten, rem = divmod(n, 10)
        return _TENS[ten] if rem == 0 else f"{_TENS[ten]} {_ONES[rem]}"
    if n < 1000:
        hundred, rem = divmod(n, 100)
        return f"{_ONES[hundred]} hundred" if rem == 0 else f"{_ONES[hundred]} hundred {_int_to_words(rem)}"
    for scale_val, scale_name in _SCALES:
        if n >= scale_val:
            head, rem = divmod(n, scale_val)
            part = f"{_int_to_words(head)} {scale_name}"
            return part if rem == 0 else f"{part} {_int_to_words(rem)}"
    return str(n)


def _to_ordinal(n: int) -> str:
    words = _int_to_words(n)
    parts = words.split(" ")
    last = parts[-1]
    if last in _ORDINAL_IRREG:
        parts[-1] = _ORDINAL_IRREG[last]
    elif last.endswith("y"):
        parts[-1] = last[:-1] + "ieth"
    else:
        parts[-1] = last + "th"
    return " ".join(parts)


def expand_say_as(text: str, interpret_as: str) -> str:
    """Expand SSML <say-as> text into natural spoken words."""
    raw = text.strip()
    if not raw:
        return ""
    mode = (interpret_as or "").strip().lower()

    if mode in ("characters", "spell-out"):
        return " ".join(ch for ch in raw if not ch.isspace())

    if mode in ("digits", "telephone"):
        out = []
        for ch in raw:
            if ch.isdigit():
                out.append(_ONES[int(ch)])
            elif ch in ("-", ".", " ", "(", ")"):
                out.append(",")
            else:
                out.append(ch)
        return " ".join(out)

    if mode == "cardinal":
        cleaned = raw.replace(",", "")
        try:
            if "." in cleaned:
                left, right = cleaned.split(".", 1)
                digits = " ".join(_ONES[int(c)] for c in right if c.isdigit())
                return f"{_int_to_words(int(left))} point {digits}"
            return _int_to_words(int(cleaned))
        except ValueError:
            return raw

    if mode == "ordinal":
        cleaned = re.sub(r"(st|nd|rd|th)$", "", raw.replace(",", ""), flags=re.IGNORECASE)
        try:
            return _to_ordinal(int(cleaned))
        except ValueError:
            return raw

    if mode == "time":
        m = re.match(r"^(\d{1,2}):(\d{2})\s*(am|pm)?$", raw, flags=re.IGNORECASE)
        if m:
            hh, mm, mer = int(m.group(1)), int(m.group(2)), m.group(3)
            if mm == 0:
                t_str = f"{_int_to_words(hh)} o'clock"
            elif mm < 10:
                t_str = f"{_int_to_words(hh)} oh {_int_to_words(mm)}"
            else:
                t_str = f"{_int_to_words(hh)} {_int_to_words(mm)}"
            if mer:
                t_str += " " + " ".join(mer.upper())
            return t_str
        return raw

    if mode == "date":
        # Expand ISO YYYY-MM-DD or MM/DD/YYYY gracefully
        months = [
            "", "January", "February", "March", "April", "May", "June",
            "July", "August", "September", "October", "November", "December",
        ]
        m_iso = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})$", raw)
        if m_iso:
            y, mo, d = int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))
            if 1 <= mo <= 12 and 1 <= d <= 31:
                return f"{months[mo]} {_to_ordinal(d)}, {y}"
        return raw

    return raw


def _parse_break_ms(elem: ET.Element) -> int:
    time_attr = elem.attrib.get("time")
    if time_attr:
        m = _BREAK_TIME_RE.match(time_attr)
        if m:
            val = float(m.group(1))
            unit = (m.group(2) or "ms").lower()
            ms = int(round(val * 1000.0 if unit == "s" else val))
            return max(0, min(5000, ms))
    strength = (elem.attrib.get("strength") or "medium").strip().lower()
    return _BREAK_STRENGTH_MS.get(strength, 420)


def _parse_rate(raw: Optional[str], base: float) -> float:
    if not raw:
        return base
    s = raw.strip().lower()
    if s in _RATE_KEYWORDS:
        return max(0.45, min(2.2, base * _RATE_KEYWORDS[s]))
    if s.endswith("%"):
        num_str = s[:-1].strip()
        try:
            if num_str.startswith(("+", "-")):
                mult = 1.0 + float(num_str) / 100.0
            else:
                mult = float(num_str) / 100.0
            return max(0.45, min(2.2, base * mult))
        except ValueError:
            return base
    if _NUMBER_RE.match(s):
        return max(0.45, min(2.2, base * float(s)))
    return base


def _parse_pitch_st(raw: Optional[str], base: float) -> float:
    if not raw:
        return base
    s = raw.strip().lower()
    if s in _PITCH_KEYWORDS_ST:
        return max(-10.0, min(10.0, base + _PITCH_KEYWORDS_ST[s]))
    if s.endswith("st"):
        try:
            return max(-10.0, min(10.0, base + float(s[:-2].strip())))
        except ValueError:
            return base
    if s.endswith("%"):
        try:
            pct = float(s[:-1].strip())
            # Approximate semitone shift from percentage change
            import math
            ratio = max(0.5, min(2.0, 1.0 + pct / 100.0))
            st = 12.0 * math.log2(ratio)
            return max(-10.0, min(10.0, base + st))
        except ValueError:
            return base
    return base


def _parse_volume_db(raw: Optional[str], base: float) -> float:
    if not raw:
        return base
    s = raw.strip().lower()
    if s in _VOLUME_KEYWORDS_DB:
        return max(-24.0, min(12.0, base + _VOLUME_KEYWORDS_DB[s]))
    if s.endswith("db"):
        try:
            return max(-24.0, min(12.0, base + float(s[:-2].strip())))
        except ValueError:
            return base
    if s.endswith("%"):
        try:
            val = float(s[:-1].strip())
            return max(-24.0, min(12.0, base + (val / 10.0)))
        except ValueError:
            return base
    return base


def _local_tag(tag: str) -> str:
    if "}" in tag:
        return tag.split("}", 1)[1].lower()
    return tag.lower()


@dataclass
class _ProsodyState:
    voice_id: str
    character_name: Optional[str] = None
    rate: float = 1.0
    pitch_semitones: float = 0.0
    volume_db: float = 0.0
    emphasis: str = "none"


def _build_lookup_maps(
    characters: list[CharacterProfile],
    voices: list[VoiceInfo],
) -> tuple[Dict[str, CharacterProfile], Dict[str, VoiceInfo]]:
    char_map: Dict[str, CharacterProfile] = {}
    for ch in characters:
        char_map[ch.id.strip().lower()] = ch
        char_map[ch.name.strip().lower()] = ch

    voice_map: Dict[str, VoiceInfo] = {}
    for v in voices:
        voice_map[v.id.strip().lower()] = v
        voice_map[v.name.strip().lower()] = v
    return char_map, voice_map


def _resolve_voice_or_character(
    name: str,
    fallback_state: _ProsodyState,
    base_rate: float,
    base_pitch_st: float,
    char_map: Dict[str, CharacterProfile],
    voice_map: Dict[str, VoiceInfo],
    warnings: list[str],
) -> _ProsodyState:
    key = (name or "").strip().lower()
    if not key:
        return fallback_state

    if key in char_map:
        ch = char_map[key]
        return _ProsodyState(
            voice_id=ch.voice_id,
            character_name=ch.name,
            rate=max(0.5, min(2.0, base_rate * ch.rate_multiplier)),
            pitch_semitones=max(-10.0, min(10.0, base_pitch_st + ch.pitch_offset_st)),
            volume_db=fallback_state.volume_db,
            emphasis=fallback_state.emphasis,
        )

    if key in voice_map:
        v = voice_map[key]
        return _ProsodyState(
            voice_id=v.id,
            character_name=None,
            rate=base_rate,
            pitch_semitones=base_pitch_st,
            volume_db=fallback_state.volume_db,
            emphasis=fallback_state.emphasis,
        )

    warnings.append(f"Unknown voice or character '{name}'; using '{fallback_state.voice_id}'.")
    return fallback_state


def _apply_auto_dialogue(
    text: str,
    char_map: Dict[str, CharacterProfile],
    voice_map: Dict[str, VoiceInfo],
) -> str:
    """Wrap script lines like 'Elara: Hello there.' in <voice> tags when plain text."""
    lines = text.splitlines()
    out_lines: list[str] = []
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("<"):
            out_lines.append(line)
            continue
        m = _DIALOGUE_LINE_RE.match(stripped)
        if m:
            speaker, dialogue = m.group(1).strip(), m.group(2).strip()
            s_key = speaker.lower()
            if s_key in char_map or s_key in voice_map:
                # Escape XML chars only inside auto-wrapped plain dialogue
                safe_speaker = speaker.replace('"', "&quot;").replace("&", "&amp;")
                out_lines.append(f'<voice name="{safe_speaker}">{dialogue}</voice><break time="260ms"/>')
                continue
        out_lines.append(line)
    return "\n".join(out_lines)


def _normalize_whitespace(text: str) -> str:
    return _WHITESPACE_RE.sub(" ", text).strip()


def _emit_text(segments: list[SSMLSegment], text: str, state: _ProsodyState) -> None:
    # Preserve paragraph breaks as subtle markers if present in plain text
    if "\n\n" in text:
        parts = re.split(r"\n{2,}", text)
        for idx, part in enumerate(parts):
            cleaned = _normalize_whitespace(part)
            if cleaned:
                segments.append(
                    SSMLSegment(
                        kind="text",
                        text=cleaned,
                        voice_name=state.voice_id,
                        character_name=state.character_name,
                        rate=state.rate,
                        pitch_semitones=state.pitch_semitones,
                        volume_db=state.volume_db,
                        emphasis=state.emphasis,  # type: ignore[arg-type]
                    )
                )
            if idx < len(parts) - 1:
                segments.append(
                    SSMLSegment(
                        kind="break",
                        break_ms=420,
                        voice_name=state.voice_id,
                        character_name=state.character_name,
                    )
                )
        return

    cleaned = _normalize_whitespace(text)
    if not cleaned:
        return
    segments.append(
        SSMLSegment(
            kind="text",
            text=cleaned,
            voice_name=state.voice_id,
            character_name=state.character_name,
            rate=state.rate,
            pitch_semitones=state.pitch_semitones,
            volume_db=state.volume_db,
            emphasis=state.emphasis,  # type: ignore[arg-type]
        )
    )


def parse_ssml(
    text: str,
    default_voice: str,
    characters: list[CharacterProfile],
    voices: list[VoiceInfo],
    base_rate: float = 1.0,
    base_pitch_st: float = 0.0,
    base_volume_db: float = 0.0,
    auto_dialogue: bool = False,
) -> tuple[list[SSMLSegment], list[str], bool]:
    """Parse SSML or plain text into flat ordered SSMLSegments.

    Returns (segments, warnings, xml_valid).
    """
    warnings: list[str] = []
    if not text or not text.strip():
        return [], [], True

    char_map, voice_map = _build_lookup_maps(characters, voices)

    resolved_default_voice = default_voice
    default_character: Optional[str] = None
    if default_voice.strip().lower() in char_map:
        ch = char_map[default_voice.strip().lower()]
        resolved_default_voice = ch.voice_id
        default_character = ch.name
        base_rate = max(0.5, min(2.0, base_rate * ch.rate_multiplier))
        base_pitch_st = max(-10.0, min(10.0, base_pitch_st + ch.pitch_offset_st))
    elif default_voice.strip().lower() in voice_map:
        resolved_default_voice = voice_map[default_voice.strip().lower()].id

    prepared = text.strip()
    if auto_dialogue:
        prepared = _apply_auto_dialogue(prepared, char_map, voice_map)

    # Escape stray unescaped ampersands so novel prose like "rock & roll" works inside SSML
    prepared = _STRAY_AMP_RE.sub("&amp;", prepared)

    has_speak = bool(_SPEAK_TAG_RE.match(prepared))
    xml_source = prepared if has_speak else f"<speak>{prepared}</speak>"

    initial_state = _ProsodyState(
        voice_id=resolved_default_voice,
        character_name=default_character,
        rate=base_rate,
        pitch_semitones=base_pitch_st,
        volume_db=base_volume_db,
        emphasis="none",
    )

    try:
        root = ET.fromstring(xml_source)
    except ET.ParseError as exc:
        line, col = exc.position
        adj_line = max(1, line)
        warnings.append(
            f"Malformed SSML at line {adj_line}, column {col} ({exc.msg}). Falling back to plain text."
        )
        plain = _TAG_STRIP_RE.sub(" ", text)
        fallback_segments: list[SSMLSegment] = []
        _emit_text(fallback_segments, plain, initial_state)
        return fallback_segments, warnings, False

    segments: list[SSMLSegment] = []

    def _walk(node: ET.Element, state: _ProsodyState) -> None:
        tag = _local_tag(node.tag)
        next_state = state
        trailing_break_ms = 0

        if tag == "break":
            ms = _parse_break_ms(node)
            if ms > 0:
                segments.append(
                    SSMLSegment(
                        kind="break",
                        break_ms=ms,
                        voice_name=state.voice_id,
                        character_name=state.character_name,
                    )
                )
            if node.tail:
                _emit_text(segments, node.tail, state)
            return

        if tag == "sub":
            alias = node.attrib.get("alias")
            spoken = alias if alias is not None else "".join(node.itertext())
            _emit_text(segments, spoken, state)
            if node.tail:
                _emit_text(segments, node.tail, state)
            return

        if tag == "say-as":
            interpret_as = node.attrib.get("interpret-as", "")
            raw_inner = "".join(node.itertext())
            _emit_text(segments, expand_say_as(raw_inner, interpret_as), state)
            if node.tail:
                _emit_text(segments, node.tail, state)
            return

        if tag == "voice":
            v_name = node.attrib.get("name", "")
            next_state = _resolve_voice_or_character(
                v_name, state, base_rate, base_pitch_st, char_map, voice_map, warnings
            )
            trailing_break_ms = 120
        elif tag == "prosody":
            next_state = _ProsodyState(
                voice_id=state.voice_id,
                character_name=state.character_name,
                rate=_parse_rate(node.attrib.get("rate"), state.rate),
                pitch_semitones=_parse_pitch_st(node.attrib.get("pitch"), state.pitch_semitones),
                volume_db=_parse_volume_db(node.attrib.get("volume"), state.volume_db),
                emphasis=state.emphasis,
            )
        elif tag == "emphasis":
            level = (node.attrib.get("level") or "moderate").strip().lower()
            if level == "strong":
                next_state = _ProsodyState(
                    voice_id=state.voice_id,
                    character_name=state.character_name,
                    rate=max(0.5, state.rate * 0.90),
                    pitch_semitones=min(10.0, state.pitch_semitones + 1.5),
                    volume_db=min(12.0, state.volume_db + 3.0),
                    emphasis="strong",
                )
            elif level == "moderate":
                next_state = _ProsodyState(
                    voice_id=state.voice_id,
                    character_name=state.character_name,
                    rate=max(0.5, state.rate * 0.95),
                    pitch_semitones=min(10.0, state.pitch_semitones + 0.8),
                    volume_db=min(12.0, state.volume_db + 1.5),
                    emphasis="moderate",
                )
            elif level == "reduced":
                next_state = _ProsodyState(
                    voice_id=state.voice_id,
                    character_name=state.character_name,
                    rate=min(2.0, state.rate * 1.05),
                    pitch_semitones=max(-10.0, state.pitch_semitones - 0.8),
                    volume_db=max(-24.0, state.volume_db - 2.5),
                    emphasis="reduced",
                )
        elif tag == "p":
            trailing_break_ms = 420
        elif tag == "s":
            trailing_break_ms = 200
        elif tag not in ("speak", "phoneme", "lang", "audio", "mark", "desc", "meta", "metadata"):
            warnings.append(f"Unsupported tag <{tag}> ignored; speaking inner text.")

        if node.text:
            _emit_text(segments, node.text, next_state)

        for child in node:
            _walk(child, next_state)
            if child.tail:
                pass  # child.tail is already emitted by _walk(child)

        if trailing_break_ms > 0:
            segments.append(
                SSMLSegment(
                    kind="break",
                    break_ms=trailing_break_ms,
                    voice_name=next_state.voice_id,
                    character_name=next_state.character_name,
                )
            )

        if node.tail:
            _emit_text(segments, node.tail, state)

    # Walk root manually so root.tail isn't duplicated
    _walk(root, initial_state)

    # Coalesce consecutive break segments and trim leading/trailing excessive silence
    compact: list[SSMLSegment] = []
    for seg in segments:
        if seg.kind == "break":
            if not compact:
                continue
            if compact[-1].kind == "break":
                compact[-1].break_ms = min(5000, compact[-1].break_ms + seg.break_ms)
                continue
        compact.append(seg)

    while compact and compact[-1].kind == "break":
        compact.pop()

    return compact, warnings, True
