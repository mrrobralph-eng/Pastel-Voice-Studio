"""Pure-Python + PyAV audio DSP, decoding, stitching, WAV & MP3 encoding."""

from __future__ import annotations

import array
import io
import math
import struct
import wave
from typing import Iterable

import av

from app.config import ANALYSIS_SAMPLE_RATE, MP3_BITRATE, TARGET_SAMPLE_RATE
from app.models import VoiceAcousticProfile


def make_silence_pcm(duration_ms: int, sample_rate: int = TARGET_SAMPLE_RATE) -> bytes:
    """Create silent signed 16-bit mono PCM bytes of the requested duration."""
    if duration_ms <= 0:
        return b""
    num_samples = max(0, int(round(sample_rate * duration_ms / 1000.0)))
    return b"\x00\x00" * num_samples


def pcm_duration_sec(pcm_bytes: bytes, sample_rate: int = TARGET_SAMPLE_RATE) -> float:
    if not pcm_bytes or sample_rate <= 0:
        return 0.0
    return (len(pcm_bytes) // 2) / float(sample_rate)


def _apply_edge_fades(pcm_bytes: bytes, sample_rate: int, fade_ms: float = 8.0) -> bytes:
    """Apply short linear fade-in and fade-out to avoid clicks between segments."""
    n_samples = len(pcm_bytes) // 2
    if n_samples < 8:
        return pcm_bytes
    fade_samples = min(n_samples // 4, max(4, int(sample_rate * fade_ms / 1000.0)))
    samples = array.array("h")
    samples.frombytes(pcm_bytes[: n_samples * 2])
    for i in range(fade_samples):
        gain = i / float(fade_samples)
        samples[i] = int(samples[i] * gain)
        idx = n_samples - 1 - i
        samples[idx] = int(samples[idx] * gain)
    return samples.tobytes()


def _atempo_chain(factor: float) -> list[float]:
    """Decompose an arbitrary tempo factor into chained ffmpeg atempo values in [0.5, 2.0]."""
    clamped = max(0.25, min(4.0, factor))
    chain: list[float] = []
    remaining = clamped
    while remaining > 2.0:
        chain.append(2.0)
        remaining /= 2.0
    while remaining < 0.5:
        chain.append(0.5)
        remaining /= 0.5
    if abs(remaining - 1.0) > 0.005:
        chain.append(remaining)
    return chain


def _make_audio_frame(pcm_bytes: bytes, sample_rate: int, pts: int = 0) -> av.AudioFrame:
    n_samples = len(pcm_bytes) // 2
    frame = av.AudioFrame(format="s16", layout="mono", samples=n_samples)
    frame.sample_rate = sample_rate
    frame.pts = pts
    frame.planes[0].update(pcm_bytes[: n_samples * 2])
    return frame


def apply_voice_dsp(
    pcm_bytes: bytes,
    in_sr: int,
    profile: VoiceAcousticProfile,
    rate_mult: float = 1.0,
    pitch_st: float = 0.0,
    volume_db: float = 0.0,
    out_sr: int = TARGET_SAMPLE_RATE,
) -> bytes:
    """Transform raw mono s16le PCM using a voice acoustic profile and SSML prosody."""
    if not pcm_bytes:
        return b""

    total_pitch_ratio = profile.pitch_ratio * (2.0 ** (pitch_st / 12.0))
    total_pitch_ratio = max(0.55, min(1.85, total_pitch_ratio))

    total_rate = max(0.4, min(2.5, profile.rate_factor * rate_mult))
    # asetrate scales both pitch and tempo by total_pitch_ratio, so compensate in atempo
    compensated_tempo = total_rate / total_pitch_ratio

    total_vol_db = max(-24.0, min(12.0, profile.volume_db + volume_db))

    graph = av.filter.Graph()
    src = graph.add_abuffer(
        format="s16",
        sample_rate=in_sr,
        layout="mono",
        time_base=f"1/{in_sr}",
    )
    current = src

    if abs(total_pitch_ratio - 1.0) > 0.008:
        shifted_sr = max(4000, int(round(in_sr * total_pitch_ratio)))
        f_rate = graph.add("asetrate", str(shifted_sr))
        current.link_to(f_rate)
        current = f_rate

        f_resamp = graph.add("aresample", str(in_sr))
        current.link_to(f_resamp)
        current = f_resamp

    for tempo in _atempo_chain(compensated_tempo):
        f_tempo = graph.add("atempo", f"{tempo:.4f}")
        current.link_to(f_tempo)
        current = f_tempo

    for band in profile.eq_bands:
        if abs(band.gain_db) >= 0.25:
            eq_arg = f"f={band.freq:.1f}:t=q:w={band.q:.2f}:g={band.gain_db:.2f}"
            f_eq = graph.add("equalizer", eq_arg)
            current.link_to(f_eq)
            current = f_eq

    if profile.echo is not None:
        in_gain, out_gain, delays, decays = profile.echo
        echo_arg = f"{in_gain}:{out_gain}:{delays}:{decays}"
        f_echo = graph.add("aecho", echo_arg)
        current.link_to(f_echo)
        current = f_echo

    if abs(total_vol_db) >= 0.2:
        f_vol = graph.add("volume", f"{total_vol_db:.2f}dB")
        current.link_to(f_vol)
        current = f_vol

    f_out_sr = graph.add("aresample", str(out_sr))
    current.link_to(f_out_sr)
    current = f_out_sr

    sink = graph.add("abuffersink")
    current.link_to(sink)
    graph.configure()

    # Push in bounded frames to keep filter memory light even for long segments
    chunk_samples = 16384
    chunk_bytes = chunk_samples * 2
    pts = 0
    resampler = av.AudioResampler(format="s16", layout="mono", rate=out_sr)
    out_chunks: list[bytes] = []

    def _drain() -> None:
        while True:
            try:
                filt_frame = graph.pull()
            except (av.error.EOFError, av.BlockingIOError):
                break
            for rf in resampler.resample(filt_frame):
                plane_bytes = bytes(rf.planes[0])
                n_bytes = rf.samples * 2
                out_chunks.append(plane_bytes[:n_bytes])

    for offset in range(0, len(pcm_bytes) - (len(pcm_bytes) % 2), chunk_bytes):
        slice_pcm = pcm_bytes[offset : offset + chunk_bytes]
        if not slice_pcm:
            continue
        frame = _make_audio_frame(slice_pcm, in_sr, pts=pts)
        pts += frame.samples
        graph.push(frame)
        _drain()

    graph.push(None)
    _drain()

    for rf in resampler.resample(None):
        plane_bytes = bytes(rf.planes[0])
        n_bytes = rf.samples * 2
        out_chunks.append(plane_bytes[:n_bytes])

    result = b"".join(out_chunks)
    if not result:
        return b""
    return _soft_limit_and_fade(result, out_sr)


def apply_neural_prosody(
    pcm_bytes: bytes,
    in_sr: int,
    pitch_st: float = 0.0,
    volume_db: float = 0.0,
    out_sr: int = TARGET_SAMPLE_RATE,
) -> bytes:
    """Keep neural TTS audio clean when neutral; apply FFmpeg DSP only for explicit pitch/volume/resample."""
    if not pcm_bytes:
        return b""
    if in_sr == out_sr and abs(pitch_st) < 0.05 and abs(volume_db) < 0.2:
        return _soft_limit_and_fade(pcm_bytes, out_sr)

    neutral = VoiceAcousticProfile(
        pitch_ratio=1.0,
        rate_factor=1.0,
        eq_bands=[],
        volume_db=0.0,
        echo=None,
    )
    return apply_voice_dsp(
        pcm_bytes,
        in_sr=in_sr,
        profile=neutral,
        rate_mult=1.0,
        pitch_st=pitch_st,
        volume_db=volume_db,
        out_sr=out_sr,
    )


def _soft_limit_and_fade(pcm_bytes: bytes, sample_rate: int) -> bytes:
    """Prevent hard clipping on loud EQ/emphasis combinations and smooth edges."""
    n_samples = len(pcm_bytes) // 2
    if n_samples == 0:
        return b""
    samples = array.array("h")
    samples.frombytes(pcm_bytes[: n_samples * 2])

    peak = 0
    for s in samples:
        a = -s if s < 0 else s
        if a > peak:
            peak = a

    if peak > 29500:
        scale = 29500.0 / float(peak)
        for i in range(n_samples):
            samples[i] = int(samples[i] * scale)

    fade_samples = min(n_samples // 4, max(4, int(sample_rate * 0.008)))
    for i in range(fade_samples):
        gain = i / float(fade_samples)
        samples[i] = int(samples[i] * gain)
        idx = n_samples - 1 - i
        samples[idx] = int(samples[idx] * gain)

    return samples.tobytes()


def stitch_pcm(
    chunks: Iterable[bytes],
    gap_ms: int = 0,
    crossfade_ms: int = 10,
    sample_rate: int = TARGET_SAMPLE_RATE,
) -> bytes:
    """Join PCM chunk buffers cleanly with optional gap or short crossfade."""
    non_empty = [c[: len(c) - (len(c) % 2)] for c in chunks if c and len(c) >= 2]
    if not non_empty:
        return b""
    if len(non_empty) == 1:
        return non_empty[0]

    if gap_ms > 0:
        gap = make_silence_pcm(gap_ms, sample_rate)
        return gap.join(non_empty)

    xfade_samples = max(0, int(sample_rate * crossfade_ms / 1000.0))
    if xfade_samples == 0:
        return b"".join(non_empty)

    out = array.array("h")
    out.frombytes(non_empty[0])

    for chunk in non_empty[1:]:
        nxt = array.array("h")
        nxt.frombytes(chunk)
        overlap = min(xfade_samples, len(out), len(nxt))
        if overlap > 0:
            start = len(out) - overlap
            for i in range(overlap):
                t = i / float(overlap)
                out[start + i] = int(out[start + i] * (1.0 - t) + nxt[i] * t)
            out.extend(nxt[overlap:])
        else:
            out.extend(nxt)

    return out.tobytes()


def encode_wav(pcm_bytes: bytes, sample_rate: int = TARGET_SAMPLE_RATE) -> bytes:
    """Encode signed 16-bit mono little-endian PCM bytes as a standard WAV file."""
    aligned = pcm_bytes[: len(pcm_bytes) - (len(pcm_bytes) % 2)]
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(aligned)
    return buf.getvalue()


def encode_mp3(
    pcm_bytes: bytes,
    sample_rate: int = TARGET_SAMPLE_RATE,
    bitrate: int = MP3_BITRATE,
) -> bytes:
    """Encode signed 16-bit mono PCM bytes to MP3 using PyAV libmp3lame."""
    aligned = pcm_bytes[: len(pcm_bytes) - (len(pcm_bytes) % 2)]
    if not aligned:
        aligned = make_silence_pcm(150, sample_rate)

    buf = io.BytesIO()
    with av.open(buf, mode="w", format="mp3") as container:
        stream = container.add_stream("libmp3lame", rate=sample_rate)
        stream.layout = "mono"
        stream.bit_rate = bitrate

        resampler = av.AudioResampler(
            format=stream.format.name,
            layout="mono",
            rate=sample_rate,
        )

        slice_samples = 4096
        slice_bytes = slice_samples * 2
        pts_in = 0
        pts_out = 0

        for offset in range(0, len(aligned), slice_bytes):
            chunk = aligned[offset : offset + slice_bytes]
            if len(chunk) < 2:
                continue
            frame = _make_audio_frame(chunk, sample_rate, pts=pts_in)
            pts_in += frame.samples
            for rf in resampler.resample(frame):
                rf.pts = pts_out
                pts_out += rf.samples
                for pkt in stream.encode(rf):
                    container.mux(pkt)

        for rf in resampler.resample(None):
            rf.pts = pts_out
            pts_out += rf.samples
            for pkt in stream.encode(rf):
                container.mux(pkt)

        for pkt in stream.encode(None):
            container.mux(pkt)

    return buf.getvalue()


def decode_audio_to_pcm(
    raw_bytes: bytes,
    target_sr: int = ANALYSIS_SAMPLE_RATE,
) -> tuple[bytes, float]:
    """Decode WAV/MP3/WebM/OGG/M4A/FLAC bytes into mono s16le PCM and duration."""
    if not raw_bytes:
        raise ValueError("Uploaded audio file is empty.")

    buf = io.BytesIO(raw_bytes)
    chunks: list[bytes] = []
    try:
        with av.open(buf, mode="r") as container:
            audio_streams = [s for s in container.streams if s.type == "audio"]
            if not audio_streams:
                raise ValueError("No audio stream found in the uploaded file.")
            resampler = av.AudioResampler(format="s16", layout="mono", rate=target_sr)
            for frame in container.decode(audio_streams[0]):
                for rf in resampler.resample(frame):
                    chunks.append(bytes(rf.planes[0])[: rf.samples * 2])
            for rf in resampler.resample(None):
                chunks.append(bytes(rf.planes[0])[: rf.samples * 2])
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(f"Could not decode audio format: {exc}") from exc

    pcm = b"".join(chunks)
    if not pcm:
        raise ValueError("Decoded audio contains no samples.")
    return pcm, pcm_duration_sec(pcm, target_sr)


def compute_rms(pcm_bytes: bytes) -> float:
    """Compute normalized RMS amplitude in [0.0, 1.0] for mono s16le PCM."""
    n_samples = len(pcm_bytes) // 2
    if n_samples == 0:
        return 0.0
    samples = array.array("h")
    samples.frombytes(pcm_bytes[: n_samples * 2])
    acc = 0.0
    inv = 1.0 / 32768.0
    for s in samples:
        v = s * inv
        acc += v * v
    return math.sqrt(acc / n_samples)


def generate_test_tone_wav(
    freq_hz: float = 210.0,
    duration_sec: float = 2.5,
    sample_rate: int = 16000,
) -> bytes:
    """Generate a harmonic vocal-like test WAV (used only by automated tests)."""
    n_samples = int(duration_sec * sample_rate)
    out = bytearray(n_samples * 2)
    for i in range(n_samples):
        t = i / sample_rate
        # Modulate slight syllable envelope so cadence detection sees speech-like peaks
        env = 0.45 + 0.45 * math.sin(2.0 * math.pi * 3.2 * t)
        val = (
            0.55 * math.sin(2.0 * math.pi * freq_hz * t)
            + 0.28 * math.sin(2.0 * math.pi * 2 * freq_hz * t)
            + 0.14 * math.sin(2.0 * math.pi * 3 * freq_hz * t)
        ) * env
        sample = max(-32767, min(32767, int(val * 16000)))
        struct.pack_into("<h", out, i * 2, sample)
    return encode_wav(bytes(out), sample_rate)
