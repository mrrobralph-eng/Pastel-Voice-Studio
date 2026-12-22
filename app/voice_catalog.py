"""Diverse built-in voice catalog, cloned voice persistence, and character cast store."""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path
from typing import Dict, Optional

from app.config import CHARACTERS_FILE, CONSENTS_DIR, VOICES_DIR, ensure_directories
from app.models import (
    CharacterCreateRequest,
    CharacterProfile,
    ConsentSummary,
    EqBand,
    VoiceAcousticProfile,
    VoiceInfo,
)

_STORE_LOCK = threading.RLock()

BUILTIN_VOICES: list[VoiceInfo] = [
    VoiceInfo(
        id="clara_warm",
        name="Clara",
        description="Balanced, inviting alto crafted for long-form literary narration.",
        accent="US English",
        gender_register="Female · Warm Alto",
        archetype="Audiobook Narrator",
        tags=["Warm", "Literary", "Balanced"],
        pastel_color="#E8E0F7",
        profile=VoiceAcousticProfile(
            base_engine="slt",
            pitch_ratio=1.0,
            rate_factor=0.98,
            eq_bands=[
                EqBand(freq=220, q=1.1, gain_db=2.0),
                EqBand(freq=1200, q=1.2, gain_db=-0.5),
                EqBand(freq=3400, q=1.0, gain_db=1.2),
            ],
            volume_db=0.5,
            kokoro_voice="af_heart",
            kokoro_lang="en-us",
        ),
    ),
    VoiceInfo(
        id="aria_bright",
        name="Aria",
        description="Clear, buoyant soprano full of energy for young protagonists and dialogue.",
        accent="US English",
        gender_register="Female · Bright Soprano",
        archetype="Youthful Protagonist",
        tags=["Bright", "Expressive", "Lively"],
        pastel_color="#FAE1EB",
        profile=VoiceAcousticProfile(
            base_engine="slt",
            pitch_ratio=1.09,
            rate_factor=1.05,
            eq_bands=[
                EqBand(freq=260, q=1.2, gain_db=-1.5),
                EqBand(freq=2800, q=1.1, gain_db=2.4),
                EqBand(freq=5200, q=1.0, gain_db=1.6),
            ],
            volume_db=0.0,
            kokoro_voice="af_bella",
            kokoro_lang="en-us",
        ),
    ),
    VoiceInfo(
        id="evelyn_velvet",
        name="Evelyn",
        description="Low, smoky contralto suited for mysteries, noir monologues, and drama.",
        accent="US English",
        gender_register="Female · Deep Contralto",
        archetype="Noir & Drama",
        tags=["Velvet", "Dramatic", "Poised"],
        pastel_color="#E6DDF0",
        profile=VoiceAcousticProfile(
            base_engine="slt",
            pitch_ratio=0.91,
            rate_factor=0.92,
            eq_bands=[
                EqBand(freq=180, q=1.0, gain_db=3.2),
                EqBand(freq=950, q=1.2, gain_db=0.8),
                EqBand(freq=4200, q=1.0, gain_db=-2.2),
            ],
            volume_db=1.0,
            kokoro_voice="af_nicole",
            kokoro_lang="en-us",
        ),
    ),
    VoiceInfo(
        id="marcus_baritone",
        name="Marcus",
        description="Grounded, resonant baritone ideal for sweeping fiction and documentaries.",
        accent="US English",
        gender_register="Male · Rich Baritone",
        archetype="Classic Narrator",
        tags=["Grounded", "Resonant", "Clear"],
        pastel_color="#E0EEFA",
        profile=VoiceAcousticProfile(
            base_engine="rms",
            pitch_ratio=1.0,
            rate_factor=0.97,
            eq_bands=[
                EqBand(freq=160, q=1.1, gain_db=2.2),
                EqBand(freq=2500, q=1.2, gain_db=1.4),
            ],
            volume_db=0.8,
            kokoro_voice="am_michael",
            kokoro_lang="en-us",
        ),
    ),
    VoiceInfo(
        id="callum_scottish",
        name="Callum",
        description="Warm British tenor with storytelling cadence, ideal for fantasy worlds and lore.",
        accent="British English",
        gender_register="Male · Warm Tenor",
        archetype="Fantasy & Lore",
        tags=["British", "Storyteller", "Warm"],
        pastel_color="#DCF2EA",
        profile=VoiceAcousticProfile(
            base_engine="awb",
            pitch_ratio=1.0,
            rate_factor=0.98,
            eq_bands=[
                EqBand(freq=200, q=1.2, gain_db=1.8),
                EqBand(freq=1800, q=1.1, gain_db=1.2),
            ],
            volume_db=0.5,
            kokoro_voice="bm_lewis",
            kokoro_lang="en-gb",
        ),
    ),
    VoiceInfo(
        id="fiona_highland",
        name="Fiona",
        description="Clear, lyrical British voice crafted for fables, letters, and period prose.",
        accent="British English",
        gender_register="Female · Lyrical Mezzo",
        archetype="Lyrical Storyteller",
        tags=["British", "Lyrical", "Gentle"],
        pastel_color="#D9F0EE",
        profile=VoiceAcousticProfile(
            base_engine="awb",
            pitch_ratio=1.18,
            rate_factor=0.96,
            eq_bands=[
                EqBand(freq=220, q=1.2, gain_db=-1.0),
                EqBand(freq=1400, q=1.0, gain_db=1.5),
                EqBand(freq=3800, q=1.0, gain_db=2.0),
            ],
            volume_db=0.5,
            kokoro_voice="bf_emma",
            kokoro_lang="en-gb",
        ),
    ),
    VoiceInfo(
        id="leo_crisp",
        name="Leo",
        description="Quick, articulate tenor with crisp diction for sci-fi logs and thrillers.",
        accent="US English",
        gender_register="Male · Crisp Tenor",
        archetype="Sci-Fi & Technical",
        tags=["Crisp", "Brisk", "Modern"],
        pastel_color="#D9ECF8",
        profile=VoiceAcousticProfile(
            base_engine="awb",
            pitch_ratio=1.04,
            rate_factor=1.05,
            eq_bands=[
                EqBand(freq=300, q=1.2, gain_db=-1.0),
                EqBand(freq=2400, q=1.2, gain_db=2.0),
                EqBand(freq=4800, q=1.0, gain_db=1.2),
            ],
            volume_db=0.0,
            kokoro_voice="am_adam",
            kokoro_lang="en-us",
        ),
    ),
    VoiceInfo(
        id="arthur_elder",
        name="Arthur",
        description="Deep, unhurried British baritone for wise mentors, historians, and prologues.",
        accent="British English",
        gender_register="Male · Deep Bass",
        archetype="Sage & Mentor",
        tags=["Elder", "Unhurried", "Deep"],
        pastel_color="#FBE6DC",
        profile=VoiceAcousticProfile(
            base_engine="rms",
            pitch_ratio=0.88,
            rate_factor=0.90,
            eq_bands=[
                EqBand(freq=120, q=1.0, gain_db=3.2),
                EqBand(freq=420, q=1.2, gain_db=1.4),
                EqBand(freq=3600, q=1.0, gain_db=-2.4),
            ],
            volume_db=1.2,
            kokoro_voice="bm_george",
            kokoro_lang="en-gb",
        ),
    ),
    VoiceInfo(
        id="maya_whisper",
        name="Maya",
        description="Soft, intimate British voice with gentle poise for poetry and journals.",
        accent="British English",
        gender_register="Female · Soft Intimate",
        archetype="Poetic & Reflective",
        tags=["Intimate", "Soft", "Dreamy"],
        pastel_color="#F7E3EF",
        profile=VoiceAcousticProfile(
            base_engine="slt",
            pitch_ratio=1.03,
            rate_factor=0.91,
            eq_bands=[
                EqBand(freq=260, q=1.0, gain_db=1.2),
                EqBand(freq=1500, q=1.1, gain_db=-2.0),
                EqBand(freq=4600, q=0.9, gain_db=2.6),
            ],
            volume_db=-1.5,
            echo=(0.82, 0.88, "42", "0.18"),
            kokoro_voice="bf_isabella",
            kokoro_lang="en-gb",
        ),
    ),
    VoiceInfo(
        id="jules_playful",
        name="Jules",
        description="Bright, nimble voice with lively pacing for whimsical casts and companions.",
        accent="US English",
        gender_register="Neutral · Nimble Mid",
        archetype="Whimsical Companion",
        tags=["Neutral", "Playful", "Sprightly"],
        pastel_color="#FCF2D2",
        profile=VoiceAcousticProfile(
            base_engine="awb",
            pitch_ratio=1.12,
            rate_factor=1.07,
            eq_bands=[
                EqBand(freq=320, q=1.1, gain_db=-1.2),
                EqBand(freq=1900, q=1.2, gain_db=2.0),
                EqBand(freq=4200, q=1.0, gain_db=1.6),
            ],
            volume_db=0.4,
            kokoro_voice="af_sky",
            kokoro_lang="en-us",
        ),
    ),
]

DEFAULT_CHARACTERS: list[CharacterProfile] = [
    CharacterProfile(
        id="narrator",
        name="Narrator",
        voice_id="clara_warm",
        role="Main Storyteller",
        pastel_color="#E8E0F7",
        pitch_offset_st=0.0,
        rate_multiplier=0.98,
        notes="Warm, steady pacing for scene setting and description.",
    ),
    CharacterProfile(
        id="elara",
        name="Elara",
        voice_id="aria_bright",
        role="Cartographer",
        pastel_color="#FAE1EB",
        pitch_offset_st=0.5,
        rate_multiplier=1.03,
        notes="Curious and expressive protagonist.",
    ),
    CharacterProfile(
        id="rowan",
        name="Rowan",
        voice_id="callum_scottish",
        role="Archivist",
        pastel_color="#DCF2EA",
        pitch_offset_st=-0.4,
        rate_multiplier=0.97,
        notes="Thoughtful keeper of forgotten star charts.",
    ),
    CharacterProfile(
        id="vesper",
        name="Vesper",
        voice_id="arthur_elder",
        role="Lighthouse Sage",
        pastel_color="#FBE6DC",
        pitch_offset_st=-0.8,
        rate_multiplier=0.93,
        notes="Measured, ancient tone with deliberate pauses.",
    ),
    CharacterProfile(
        id="pip",
        name="Pip",
        voice_id="jules_playful",
        role="Clockwork Sprite",
        pastel_color="#FCF2D2",
        pitch_offset_st=1.2,
        rate_multiplier=1.08,
        notes="Quick-witted whimsical companion.",
    ),
]


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")
    return slug or "item"


def _load_cloned_voices_unlocked() -> list[VoiceInfo]:
    ensure_directories()
    cloned: list[VoiceInfo] = []
    for path in sorted(VOICES_DIR.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            cloned.append(VoiceInfo.model_validate(data))
        except Exception:
            continue
    return cloned


def list_voices() -> list[VoiceInfo]:
    """Return all built-in and persisted cloned voices."""
    with _STORE_LOCK:
        return list(BUILTIN_VOICES) + _load_cloned_voices_unlocked()


def get_voices_map() -> Dict[str, VoiceInfo]:
    return {v.id: v for v in list_voices()}


def get_voice(voice_id: str) -> Optional[VoiceInfo]:
    key = (voice_id or "").strip().lower()
    for v in list_voices():
        if v.id.lower() == key or v.name.lower() == key:
            return v
    return None


def save_cloned_voice(voice: VoiceInfo) -> None:
    ensure_directories()
    with _STORE_LOCK:
        target = VOICES_DIR / f"{voice.id}.json"
        target.write_text(voice.model_dump_json(indent=2), encoding="utf-8")


def delete_cloned_voice(voice_id: str) -> bool:
    """Delete a custom cloned voice and its reference audio file. Refuses built-in voices."""
    ensure_directories()
    if any(v.id == voice_id for v in BUILTIN_VOICES):
        raise ValueError("Built-in voices cannot be deleted.")
    with _STORE_LOCK:
        json_path = VOICES_DIR / f"{voice_id}.json"
        if not json_path.exists():
            return False
        json_path.unlink(missing_ok=True)
        ref_path = VOICES_DIR / f"{voice_id}_ref.wav"
        ref_path.unlink(missing_ok=True)
        return True


def list_consent_summaries() -> list[ConsentSummary]:
    ensure_directories()
    summaries: list[ConsentSummary] = []
    with _STORE_LOCK:
        for path in sorted(CONSENTS_DIR.glob("*.json"), reverse=True):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                summaries.append(
                    ConsentSummary(
                        consent_id=data["consent_id"],
                        voice_id=data["voice_id"],
                        voice_name=data["voice_name"],
                        speaker_name=data["speaker_name"],
                        created_at=data["created_at"],
                        sha256_prefix=data["consent_audio_sha256"][:12],
                        consent_duration_sec=data["consent_audio_duration_sec"],
                    )
                )
            except Exception:
                continue
    return summaries


def _load_characters_unlocked() -> list[CharacterProfile]:
    ensure_directories()
    if not CHARACTERS_FILE.exists():
        CHARACTERS_FILE.write_text(
            json.dumps([c.model_dump() for c in DEFAULT_CHARACTERS], indent=2),
            encoding="utf-8",
        )
        return list(DEFAULT_CHARACTERS)
    try:
        raw = json.loads(CHARACTERS_FILE.read_text(encoding="utf-8"))
        return [CharacterProfile.model_validate(item) for item in raw]
    except Exception:
        return list(DEFAULT_CHARACTERS)


def _save_characters_unlocked(characters: list[CharacterProfile]) -> None:
    ensure_directories()
    CHARACTERS_FILE.write_text(
        json.dumps([c.model_dump() for c in characters], indent=2),
        encoding="utf-8",
    )


def list_characters() -> list[CharacterProfile]:
    with _STORE_LOCK:
        return _load_characters_unlocked()


def create_character(req: CharacterCreateRequest) -> CharacterProfile:
    with _STORE_LOCK:
        characters = _load_characters_unlocked()
        base_id = _slugify(req.name)
        existing_ids = {c.id for c in characters}
        char_id = base_id
        counter = 2
        while char_id in existing_ids:
            char_id = f"{base_id}_{counter}"
            counter += 1

        char = CharacterProfile(
            id=char_id,
            name=req.name.strip(),
            voice_id=req.voice_id,
            role=req.role.strip() or "Character",
            pastel_color=req.pastel_color,
            pitch_offset_st=req.pitch_offset_st,
            rate_multiplier=req.rate_multiplier,
            notes=req.notes.strip(),
        )
        characters.append(char)
        _save_characters_unlocked(characters)
        return char


def update_character(char_id: str, req: CharacterCreateRequest) -> Optional[CharacterProfile]:
    with _STORE_LOCK:
        characters = _load_characters_unlocked()
        for idx, existing in enumerate(characters):
            if existing.id == char_id:
                updated = CharacterProfile(
                    id=char_id,
                    name=req.name.strip(),
                    voice_id=req.voice_id,
                    role=req.role.strip() or "Character",
                    pastel_color=req.pastel_color,
                    pitch_offset_st=req.pitch_offset_st,
                    rate_multiplier=req.rate_multiplier,
                    notes=req.notes.strip(),
                )
                characters[idx] = updated
                _save_characters_unlocked(characters)
                return updated
        return None


def delete_character(char_id: str) -> bool:
    with _STORE_LOCK:
        characters = _load_characters_unlocked()
        filtered = [c for c in characters if c.id != char_id]
        if len(filtered) == len(characters):
            return False
        _save_characters_unlocked(filtered)
        return True
