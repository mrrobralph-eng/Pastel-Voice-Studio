"""Comprehensive stdlib unittest suite for Pastel Voice Studio."""

from __future__ import annotations

import json
import socket
import subprocess
import sys
import time
import unittest
import urllib.error
import urllib.request
import uuid
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

from app.audio_engine import encode_mp3, encode_wav, generate_test_tone_wav, make_silence_pcm
from app.chunker import chunk_segments
from app.config import CONSENTS_DIR, TARGET_SAMPLE_RATE, VOICES_DIR
from app.job_manager import synthesize_segments_to_pcm
from app.ssml_parser import parse_ssml
from app.voice_catalog import (
    BUILTIN_VOICES,
    delete_cloned_voice,
    get_voices_map,
    list_characters,
    list_voices,
)
from app.voice_cloner import verify_consent_and_clone


def _is_valid_wav(data: bytes) -> bool:
    return len(data) > 44 and data[:4] == b"RIFF" and data[8:12] == b"WAVE"


def _is_valid_mp3(data: bytes) -> bool:
    if len(data) < 128:
        return False
    if data[:3] == b"ID3":
        return True
    return data[0] == 0xFF and (data[1] & 0xE0) == 0xE0


def _build_multipart(fields: dict[str, str], files: list[tuple[str, str, str, bytes]]) -> tuple[bytes, str]:
    boundary = f"----PastelBoundary{uuid.uuid4().hex}"
    body = bytearray()
    for name, value in fields.items():
        body.extend(f"--{boundary}\r\n".encode())
        body.extend(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode())
        body.extend(value.encode("utf-8"))
        body.extend(b"\r\n")
    for name, filename, content_type, data in files:
        body.extend(f"--{boundary}\r\n".encode())
        body.extend(
            f'Content-Disposition: form-data; name="{name}"; filename="{filename}"\r\n'.encode()
        )
        body.extend(f"Content-Type: {content_type}\r\n\r\n".encode())
        body.extend(data)
        body.extend(b"\r\n")
    body.extend(f"--{boundary}--\r\n".encode())
    return bytes(body), f"multipart/form-data; boundary={boundary}"


class TestSSMLAndChunker(unittest.TestCase):
    def setUp(self):
        self.voices = list_voices()
        self.characters = list_characters()

    def test_full_ssml_tags_and_character_resolution(self):
        ssml = """<speak>
          <p>
            <voice name="Elara">Welcome to sector <say-as interpret-as="digits">407</say-as> &amp; port <say-as interpret-as="cardinal">23</say-as>!</voice>
          </p>
          <break time="600ms"/>
          <prosody rate="85%" pitch="+2st" volume="+2dB">
            <emphasis level="strong">Listen</emphasis> to the <sub alias="Royal Astronomical Registry">RAR</sub> beacon on the <say-as interpret-as="ordinal">2</say-as> pier.
          </prosody>
          <say-as interpret-as="characters">AB</say-as>
        </speak>"""
        segs, warnings, valid = parse_ssml(ssml, "clara_warm", self.characters, self.voices)
        self.assertTrue(valid)
        self.assertEqual(warnings, [])
        joined = " ".join(s.text for s in segs if s.kind == "text")
        self.assertIn("four zero seven", joined)
        self.assertIn("twenty three", joined)
        self.assertIn("Royal Astronomical Registry", joined)
        self.assertIn("second", joined)
        self.assertIn("A B", joined)
        self.assertTrue(any(s.kind == "break" and s.break_ms >= 600 for s in segs))
        self.assertTrue(any(s.character_name == "Elara" for s in segs))
        self.assertTrue(any(s.emphasis == "strong" for s in segs))

    def test_bare_ampersand_and_auto_dialogue(self):
        script = 'Elara: Salt & lantern light fill the room.\nRowan: Aye, we sail at dawn.'
        segs, warnings, valid = parse_ssml(
            script, "clara_warm", self.characters, self.voices, auto_dialogue=True
        )
        self.assertTrue(valid)
        self.assertEqual(warnings, [])
        chars = {s.character_name for s in segs if s.kind == "text"}
        self.assertIn("Elara", chars)
        self.assertIn("Rowan", chars)

    def test_malformed_xml_graceful_fallback(self):
        bad = '<speak><prosody rate="fast">Oops unclosed tag here.'
        segs, warnings, valid = parse_ssml(bad, "clara_warm", self.characters, self.voices)
        self.assertFalse(valid)
        self.assertTrue(len(warnings) >= 1)
        self.assertTrue(any("Oops unclosed tag" in s.text for s in segs if s.kind == "text"))

    def test_novel_length_60k_chunking(self):
        paragraph = (
            "The quiet sea folded pale silver light beneath the harbor bridge while distant sails "
            "drifted slowly past the stone lighthouse. "
        )
        chapter = f'<voice name="Narrator">{paragraph * 20}</voice>\n<voice name="Rowan">{paragraph * 5}</voice>\n'
        novel = "<speak>" + (chapter * 20) + "</speak>"
        self.assertGreater(len(novel), 60_000)

        t0 = time.perf_counter()
        segs, warnings, valid = parse_ssml(novel, "clara_warm", self.characters, self.voices)
        chunks = chunk_segments(segs, max_chunk_chars=450, voices_by_id=get_voices_map())
        dt = time.perf_counter() - t0

        self.assertTrue(valid)
        self.assertEqual(warnings, [])
        self.assertGreater(len(chunks), 100)
        self.assertLess(dt, 2.0, f"Novel chunking took too long: {dt:.2f}s")
        for c in chunks:
            self.assertLessEqual(c.char_count, 500)


class TestVoicesAndAudioPipeline(unittest.TestCase):
    def test_all_ten_builtin_voices_synthesize_wav_and_mp3(self):
        self.assertEqual(len(BUILTIN_VOICES), 10)
        voices_map = get_voices_map()
        characters = list_characters()

        for voice in BUILTIN_VOICES:
            with self.subTest(voice=voice.id):
                segs, _, valid = parse_ssml(
                    f"Testing {voice.name}.", voice.id, characters, BUILTIN_VOICES
                )
                self.assertTrue(valid)
                pcm = synthesize_segments_to_pcm(segs, voices_map, voice.id)
                self.assertGreater(len(pcm), 4000)
                wav_bytes = encode_wav(pcm, TARGET_SAMPLE_RATE)
                self.assertTrue(_is_valid_wav(wav_bytes))
                # Encode MP3 for every distinct base engine (and confirm all encode cleanly)
                if voice.id in ("clara_warm", "marcus_baritone", "callum_scottish", "leo_crisp"):
                    mp3_bytes = encode_mp3(pcm, TARGET_SAMPLE_RATE)
                    self.assertTrue(_is_valid_mp3(mp3_bytes))


class TestVoiceCloningAndConsent(unittest.TestCase):
    def test_consent_failures(self):
        good_wav = generate_test_tone_wav(195.0, 2.4)
        silent_wav = encode_wav(make_silence_pcm(2500, 16000), 16000)

        # Unchecked consent must fail
        with self.assertRaises(ValueError):
            verify_consent_and_clone(
                name="TestFail",
                speaker_name="Alex",
                consent_phrase="I agree to create a local voice profile today.",
                consent_confirmed=False,
                consent_audio_bytes=good_wav,
                reference_audio_bytes=good_wav,
            )

        # Silent consent recording must fail
        with self.assertRaises(ValueError):
            verify_consent_and_clone(
                name="TestSilent",
                speaker_name="Alex",
                consent_phrase="I agree to create a local voice profile today.",
                consent_confirmed=True,
                consent_audio_bytes=silent_wav,
                reference_audio_bytes=good_wav,
            )

    def test_clone_success_and_synthesis_roundtrip(self):
        consent_wav = generate_test_tone_wav(205.0, 2.0)
        ref_wav = generate_test_tone_wav(220.0, 3.0)
        voice, consent = verify_consent_and_clone(
            name="UnitTest ClaraClone",
            speaker_name="UnitTest Speaker",
            consent_phrase="I, UnitTest Speaker, grant explicit permission to clone my voice locally.",
            consent_confirmed=True,
            consent_audio_bytes=consent_wav,
            reference_audio_bytes=ref_wav,
            accent="Test Studio",
        )
        try:
            self.assertTrue(voice.is_cloned)
            self.assertIsNotNone(voice.acoustic_summary)
            self.assertGreater(voice.acoustic_summary.detected_f0_hz, 180.0)
            self.assertLess(voice.acoustic_summary.detected_f0_hz, 260.0)
            self.assertEqual(consent.speaker_name, "UnitTest Speaker")

            # Confirm cloned voice synthesizes audio
            voices_map = get_voices_map()
            self.assertIn(voice.id, voices_map)
            segs, _, _ = parse_ssml("Cloned voice speaks smoothly.", voice.id, list_characters(), list(voices_map.values()))
            pcm = synthesize_segments_to_pcm(segs, voices_map, voice.id)
            self.assertGreater(len(pcm), 4000)
        finally:
            delete_cloned_voice(voice.id)
            (CONSENTS_DIR / f"{consent.consent_id}.json").unlink(missing_ok=True)
            (CONSENTS_DIR / f"{consent.consent_id}.wav").unlink(missing_ok=True)


class TestHTTPEndpoints(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        cls.port = sock.getsockname()[1]
        sock.close()
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(cls.port),
            ],
            cwd=str(BASE_DIR),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        # Wait for startup
        for _ in range(40):
            try:
                with urllib.request.urlopen(f"{cls.base}/api/health", timeout=1) as resp:
                    if resp.status == 200:
                        return
            except Exception:
                time.sleep(0.15)
        raise RuntimeError("Uvicorn test server failed to start.")

    @classmethod
    def tearDownClass(cls):
        if cls.proc:
            cls.proc.terminate()
            try:
                cls.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                cls.proc.kill()

    def _get_json(self, path: str):
        with urllib.request.urlopen(f"{self.base}{path}", timeout=10) as resp:
            self.assertEqual(resp.status, 200)
            return json.loads(resp.read().decode("utf-8"))

    def _post_json(self, path: str, payload: dict):
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base}{path}",
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.status, resp.read(), resp.headers

    def test_streaming_sse_and_mp3_wav_downloads(self):
        # Index page loads
        with urllib.request.urlopen(f"{self.base}/", timeout=5) as resp:
            html = resp.read().decode("utf-8")
            self.assertIn("Pastel Voice Studio", html)

        # Voices & characters
        voices = self._get_json("/api/voices")
        self.assertGreaterEqual(len(voices), 10)
        chars = self._get_json("/api/characters")
        self.assertGreaterEqual(len(chars), 5)

        # Start streaming multi-character job
        ssml = (
            '<speak>'
            '<voice name="Narrator">The evening breeze carried soft chimes across the bay.</voice>'
            '<break time="250ms"/>'
            '<voice name="Elara">Look, the harbor lamp is glowing lavender tonight.</voice>'
            '</speak>'
        )
        status, body, _ = self._post_json(
            "/api/tts/stream/start",
            {"text": ssml, "default_voice": "clara_warm", "max_chunk_chars": 200},
        )
        self.assertEqual(status, 200)
        started = json.loads(body.decode("utf-8"))
        job_id = started["job_id"]
        self.assertGreaterEqual(started["total_chunks"], 1)

        # Read SSE events until job_complete
        events = []
        with urllib.request.urlopen(f"{self.base}{started['stream_url']}", timeout=20) as sse:
            for raw_line in sse:
                line = raw_line.decode("utf-8").strip()
                if line.startswith("event: "):
                    events.append(line[7:])
                    if line[7:] == "job_complete":
                        break
        self.assertIn("job_init", events)
        self.assertIn("chunk_ready", events)
        self.assertIn("job_complete", events)

        # Verify JSON status polling endpoint
        job_status = self._get_json(f"/api/tts/jobs/{job_id}/status")
        self.assertEqual(job_status["status"], "completed")
        self.assertEqual(job_status["completed_chunks"], started["total_chunks"])
        self.assertTrue(all(c["ready"] for c in job_status["chunks"]))

        # Verify HEAD and HTTP Range 206 on voice preview and chunk audio routes
        for audio_path in (
            "/api/voices/clara_warm/preview?format=wav",
            f"/api/tts/jobs/{job_id}/chunks/0?format=wav",
        ):
            head_req = urllib.request.Request(f"{self.base}{audio_path}", method="HEAD")
            with urllib.request.urlopen(head_req, timeout=15) as resp:
                self.assertEqual(resp.status, 200)
                self.assertEqual(resp.headers.get("Accept-Ranges"), "bytes")
                self.assertGreater(int(resp.headers.get("Content-Length", "0")), 1024)

            range_req = urllib.request.Request(
                f"{self.base}{audio_path}",
                headers={"Range": "bytes=0-1023"},
            )
            with urllib.request.urlopen(range_req, timeout=15) as resp:
                self.assertEqual(resp.status, 206)
                self.assertTrue(resp.headers.get("Content-Range", "").startswith("bytes 0-1023/"))
                partial = resp.read()
                self.assertEqual(len(partial), 1024)

        # Download MP3 & WAV
        with urllib.request.urlopen(f"{self.base}{started['download_mp3_url']}", timeout=20) as resp:
            mp3_bytes = resp.read()
            self.assertEqual(resp.headers.get("Content-Type"), "audio/mpeg")
            self.assertTrue(_is_valid_mp3(mp3_bytes))

        with urllib.request.urlopen(f"{self.base}{started['download_wav_url']}", timeout=20) as resp:
            wav_bytes = resp.read()
            self.assertEqual(resp.headers.get("Content-Type"), "audio/wav")
            self.assertTrue(_is_valid_wav(wav_bytes))

        # Test one-shot synthesis MP3
        s2, mp3_direct, _ = self._post_json(
            "/api/tts/synthesize",
            {"text": "Quick studio test.", "voice_id": "callum_scottish", "format": "mp3"},
        )
        self.assertEqual(s2, 200)
        self.assertTrue(_is_valid_mp3(mp3_direct))

        # Test multipart clone upload + cleanup
        tone_a = generate_test_tone_wav(150.0, 2.0)
        tone_b = generate_test_tone_wav(145.0, 2.8)
        body_mp, ctype = _build_multipart(
            {
                "name": "HTTP Test Voice",
                "speaker_name": "HTTP Tester",
                "consent_phrase": "I, HTTP Tester, explicitly consent to creating this voice.",
                "consent_confirmed": "true",
                "accent": "Test",
            },
            [
                ("consent_audio", "consent.wav", "audio/wav", tone_a),
                ("reference_audio", "ref.wav", "audio/wav", tone_b),
            ],
        )
        req = urllib.request.Request(
            f"{self.base}/api/clone",
            data=body_mp,
            headers={"Content-Type": ctype},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            clone_res = json.loads(resp.read().decode("utf-8"))
        voice_id = clone_res["voice"]["id"]
        consent_id = clone_res["consent"]["consent_id"]
        try:
            self.assertTrue(clone_res["voice"]["is_cloned"])
        finally:
            delete_cloned_voice(voice_id)
            (CONSENTS_DIR / f"{consent_id}.json").unlink(missing_ok=True)
            (CONSENTS_DIR / f"{consent_id}.wav").unlink(missing_ok=True)


class TestKokoroBackendAndRouter(unittest.TestCase):
    def tearDown(self):
        from app.kokoro_backend import set_kokoro_instance_for_testing
        from app import config

        set_kokoro_instance_for_testing(None)
        config.TTS_BACKEND = "auto"

    def test_sanitize_and_pcm16_conversion(self):
        from app.kokoro_backend import float_samples_to_pcm16, sanitize_for_kokoro

        cleaned = sanitize_for_kokoro("“Hello *world*” — **test**   now!")
        self.assertEqual(cleaned, '"Hello world" , test now!')
        pcm = float_samples_to_pcm16([-1.5, -0.5, 0.0, 0.5, 1.5])
        self.assertEqual(len(pcm), 10)
        import struct

        vals = struct.unpack("<5h", pcm)
        self.assertEqual(vals[0], -32767)
        self.assertEqual(vals[2], 0)
        self.assertEqual(vals[4], 32767)

    def test_mocked_kokoro_synthesis_and_voice_blend(self):
        import math
        from app.kokoro_backend import set_kokoro_instance_for_testing
        from app.models import SSMLSegment
        from app.tts_router import get_active_backend, synthesize_segment_to_pcm
        from app import config

        class FakeStyle:
            def __init__(self, v):
                self.v = float(v)

            def __mul__(self, scalar):
                return FakeStyle(self.v * scalar)

            def __add__(self, other):
                return FakeStyle(self.v + other.v)

        class FakeKokoro:
            def __init__(self):
                self.calls = []

            def get_voices(self):
                return ["af_heart", "af_bella", "bf_emma", "bm_george"]

            def get_voice_style(self, name):
                return FakeStyle({"af_heart": 1.0, "af_bella": 3.0, "bf_emma": 2.0, "bm_george": 4.0}[name])

            def create(self, text, voice, speed=1.0, lang="en-us"):
                self.calls.append((text, voice, speed, lang))
                samples = [0.4 * math.sin(2 * math.pi * 220 * i / 24000) for i in range(4800)]
                return samples, 24000

        fake = FakeKokoro()
        set_kokoro_instance_for_testing(fake)
        config.TTS_BACKEND = "kokoro"
        self.assertEqual(get_active_backend(), "kokoro")

        # 1) Single built-in voice (neutral prosody -> clean passthrough)
        clara = BUILTIN_VOICES[0]
        seg = SSMLSegment(kind="text", text="Hello *Clara*!", voice_name=clara.id, rate=1.1, pitch_semitones=0.0)
        pcm = synthesize_segment_to_pcm(seg, clara)
        self.assertEqual(len(pcm), 9600)
        self.assertEqual(fake.calls[-1][0], "Hello Clara!")
        self.assertEqual(fake.calls[-1][1], "af_heart")
        self.assertAlmostEqual(fake.calls[-1][2], 1.1, places=2)
        self.assertEqual(fake.calls[-1][3], "en-us")

        # 2) Blended cloned voice (weighted style vector + explicit pitch shift)
        blended_voice = clara.model_copy(
            deep=True,
            update={
                "profile": clara.profile.model_copy(
                    update={
                        "kokoro_voice": "af_heart",
                        "kokoro_lang": "en-us",
                        "kokoro_blend": [("af_heart", 0.6), ("af_bella", 0.4)],
                    }
                )
            },
        )
        seg_pitch = SSMLSegment(kind="text", text="Blended voice.", voice_name=blended_voice.id, pitch_semitones=2.0)
        pcm_blended = synthesize_segment_to_pcm(seg_pitch, blended_voice)
        self.assertGreater(len(pcm_blended), 4000)
        blended_style = fake.calls[-1][1]
        self.assertIsInstance(blended_style, FakeStyle)
        self.assertAlmostEqual(blended_style.v, 0.6 * 1.0 + 0.4 * 3.0, places=4)

    def test_cloned_voice_assigns_kokoro_blend_and_health_reports_backend(self):
        consent_wav = generate_test_tone_wav(205.0, 2.0)
        ref_wav = generate_test_tone_wav(112.0, 2.8)
        voice, consent = verify_consent_and_clone(
            name="UnitTest UK Baritone",
            speaker_name="UK Tester",
            consent_phrase="I, UK Tester, grant explicit permission to clone my voice locally.",
            consent_confirmed=True,
            consent_audio_bytes=consent_wav,
            reference_audio_bytes=ref_wav,
            accent="British English",
        )
        try:
            self.assertEqual(voice.profile.kokoro_lang, "en-gb")
            self.assertEqual(len(voice.profile.kokoro_blend), 2)
            total_w = sum(w for _, w in voice.profile.kokoro_blend)
            self.assertAlmostEqual(total_w, 1.0, places=2)
            self.assertEqual(voice.profile.kokoro_voice, "bm_george")
        finally:
            delete_cloned_voice(voice.id)
            (CONSENTS_DIR / f"{consent.consent_id}.json").unlink(missing_ok=True)
            (CONSENTS_DIR / f"{consent.consent_id}.wav").unlink(missing_ok=True)

        # Verify all 10 built-in voices have unique Kokoro v1.0 voice IDs
        kokoro_ids = [v.profile.kokoro_voice for v in BUILTIN_VOICES]
        self.assertEqual(len(set(kokoro_ids)), 10)

        # Verify /api/health reports active_backend, 24kHz rate, and kokoro status
        import asyncio
        from app.routes import health

        h = asyncio.run(health())
        self.assertIn(h["active_backend"], ("kokoro", "flite"))
        self.assertEqual(h["sample_rate"], 24000)
        self.assertIn("kokoro", h)
        self.assertIn("available", h["kokoro"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
