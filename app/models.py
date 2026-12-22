"""Pydantic data models for Pastel Voice Studio."""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field


class EqBand(BaseModel):
    freq: float = Field(..., ge=40.0, le=10000.0)
    q: float = Field(default=1.2, ge=0.2, le=10.0)
    gain_db: float = Field(default=0.0, ge=-12.0, le=12.0)


class VoiceAcousticProfile(BaseModel):
    base_engine: Literal["slt", "rms", "awb", "kal16"] = "slt"
    pitch_ratio: float = Field(default=1.0, ge=0.65, le=1.55)
    rate_factor: float = Field(default=1.0, ge=0.5, le=2.0)
    eq_bands: list[EqBand] = Field(default_factory=list)
    volume_db: float = Field(default=0.0, ge=-18.0, le=12.0)
    echo: Optional[tuple[float, float, str, str]] = None
    kokoro_voice: str = "af_heart"
    kokoro_lang: str = "en-us"
    kokoro_blend: list[tuple[str, float]] = Field(default_factory=list)


class AcousticSummary(BaseModel):
    detected_f0_hz: float
    pitch_spread_hz: float
    register_label: str
    brightness_zcr: float
    timbre_label: str
    cadence_peaks_per_sec: float
    cadence_label: str
    rms_db: float
    duration_sec: float
    active_speech_ratio: float


class VoiceInfo(BaseModel):
    id: str
    name: str
    description: str
    accent: str
    gender_register: str
    archetype: str
    tags: list[str] = Field(default_factory=list)
    pastel_color: str = "#E8E0F7"
    is_cloned: bool = False
    consent_id: Optional[str] = None
    created_at: Optional[str] = None
    acoustic_summary: Optional[AcousticSummary] = None
    profile: VoiceAcousticProfile


class CharacterProfile(BaseModel):
    id: str
    name: str
    voice_id: str
    role: str = "Character"
    pastel_color: str = "#FBE6DC"
    pitch_offset_st: float = Field(default=0.0, ge=-6.0, le=6.0)
    rate_multiplier: float = Field(default=1.0, ge=0.6, le=1.6)
    notes: str = ""


class CharacterCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=60)
    voice_id: str = Field(..., min_length=1, max_length=80)
    role: str = Field(default="Character", max_length=60)
    pastel_color: str = Field(default="#FBE6DC", max_length=20)
    pitch_offset_st: float = Field(default=0.0, ge=-6.0, le=6.0)
    rate_multiplier: float = Field(default=1.0, ge=0.6, le=1.6)
    notes: str = Field(default="", max_length=240)


class SSMLSegment(BaseModel):
    kind: Literal["text", "break"] = "text"
    text: str = ""
    break_ms: int = 0
    voice_name: str = "clara_warm"
    character_name: Optional[str] = None
    rate: float = 1.0
    pitch_semitones: float = 0.0
    volume_db: float = 0.0
    emphasis: Literal["none", "reduced", "moderate", "strong"] = "none"


class ChunkSpec(BaseModel):
    index: int
    segments: list[SSMLSegment]
    preview_text: str
    primary_voice: str
    primary_voice_name: str = ""
    character_name: Optional[str] = None
    pastel_color: str = "#E8E0F7"
    char_count: int
    estimated_duration_sec: float


class SSMLParseRequest(BaseModel):
    text: str = Field(..., max_length=500_000)
    default_voice: str = "clara_warm"
    auto_dialogue: bool = False
    max_chunk_chars: int = Field(default=450, ge=150, le=2000)


class SSMLParseResponse(BaseModel):
    xml_valid: bool
    warnings: list[str]
    char_count: int
    word_count: int
    segment_count: int
    chunk_count: int
    estimated_duration_sec: float
    detected_voices: list[str]
    detected_characters: list[str]
    chunks: list[ChunkSpec]


class SynthesizeRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=500_000)
    voice_id: str = "clara_warm"
    rate: float = Field(default=1.0, ge=0.5, le=2.0)
    pitch_semitones: float = Field(default=0.0, ge=-6.0, le=6.0)
    volume_db: float = Field(default=0.0, ge=-12.0, le=9.0)
    auto_dialogue: bool = False
    format: Literal["wav", "mp3"] = "wav"


class StreamStartRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=500_000)
    default_voice: str = "clara_warm"
    rate: float = Field(default=1.0, ge=0.5, le=2.0)
    pitch_semitones: float = Field(default=0.0, ge=-6.0, le=6.0)
    volume_db: float = Field(default=0.0, ge=-12.0, le=9.0)
    auto_dialogue: bool = False
    max_chunk_chars: int = Field(default=450, ge=150, le=2000)


class StreamStartResponse(BaseModel):
    job_id: str
    xml_valid: bool
    warnings: list[str]
    total_chunks: int
    total_chars: int
    estimated_duration_sec: float
    stream_url: str
    download_mp3_url: str
    download_wav_url: str
    chunks: list[dict]


class ConsentRecord(BaseModel):
    consent_id: str
    voice_id: str
    voice_name: str
    speaker_name: str
    consent_phrase: str
    consent_confirmed: bool
    created_at: str
    consent_audio_sha256: str
    consent_audio_duration_sec: float
    consent_audio_rms: float
    reference_audio_duration_sec: float
    reference_audio_rms: float
    consent_audio_file: str


class ConsentSummary(BaseModel):
    consent_id: str
    voice_id: str
    voice_name: str
    speaker_name: str
    created_at: str
    sha256_prefix: str
    consent_duration_sec: float


class CloneResponse(BaseModel):
    voice: VoiceInfo
    consent: ConsentSummary
    message: str
