"""Unit tests for CallSiam core logic and bug-fix regressions."""

import json
import os
import queue
import struct
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np

# Provide a lightweight sounddevice stub when running on headless machines without PortAudio.
if "sounddevice" not in sys.modules:
    _sd_stub = types.ModuleType("sounddevice")
    _sd_stub.RawInputStream = MagicMock
    _sd_stub.OutputStream = MagicMock
    sys.modules["sounddevice"] = _sd_stub

from app.configuration import AudioConfig, Configuration, TextProcessing, VADConfig, load_config
from app.controllers.voice_bot import (
    THAI_COMBINING_MARKS,
    process_transcript,
    split_sentences,
)
from app.services.audio_io import AudioInput, AudioOutput
from app.services.llm import LLMService
from app.services.stt import STTService
from app.services.tts import TTSService
from app.services.vad import VADService


def _make_pcm_frame(sample_value: int, samples: int = 320) -> bytes:
    """Create a 16-bit mono PCM frame filled with a constant amplitude."""
    return struct.pack(f"<{samples}h", *([sample_value] * samples))


class TestConfiguration(unittest.TestCase):
    def tearDown(self) -> None:
        Configuration.get_config.cache_clear()

    def test_env_overrides_placeholders_without_mutating_input(self) -> None:
        raw = {
            "deepgram_api_key": "YOUR_DEEPGRAM_API_KEY",
            "openrouter_api_key": "YOUR_OPENROUTER_API_KEY",
            "tts": {"key": "", "voice": "th-TH-PremwadeeNeural"},
        }
        env = {
            "DEEPGRAM_API_KEY": "dg-real-key",
            "OPENROUTER_API_KEY": "or-real-key",
            "EDGE_TTS_KEY": "tts-real-key",
        }
        with patch.dict(os.environ, env, clear=False):
            cfg = Configuration.from_dict(raw)

        self.assertEqual(cfg.deepgram_api_key, "dg-real-key")
        self.assertEqual(cfg.openrouter_api_key, "or-real-key")
        self.assertEqual(cfg.tts.key, "tts-real-key")
        self.assertEqual(raw["tts"]["key"], "")

    def test_load_config_rejects_placeholder_keys(self) -> None:
        placeholder_cfg = Configuration(
            deepgram_api_key="YOUR_DEEPGRAM_API_KEY",
            openrouter_api_key="or-real-key",
            tts=Configuration().tts,
        )
        with patch.object(Configuration, "get_config", return_value=placeholder_cfg):
            with self.assertRaises(RuntimeError):
                load_config()

        env_example_cfg = Configuration(
            deepgram_api_key="dg-real-key",
            openrouter_api_key="your-openrouter-key",
        )
        env_example_cfg.tts.key = "tts-real-key"
        with patch.object(Configuration, "get_config", return_value=env_example_cfg):
            with self.assertRaises(RuntimeError):
                load_config()

    def test_malformed_config_json_raises_instead_of_silently_defaulting(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            bad_file = Path(tmpdir) / "config.broken.json"
            bad_file.write_text("{invalid json", encoding="utf-8")
            prev_cwd = os.getcwd()
            try:
                os.chdir(tmpdir)
                with patch.dict(os.environ, {"SITE": "broken"}, clear=False):
                    Configuration.get_config.cache_clear()
                    with self.assertRaises(json.JSONDecodeError):
                        Configuration.get_config()
            finally:
                os.chdir(prev_cwd)

    def test_defaults_and_frame_bytes(self) -> None:
        self.assertEqual(AudioConfig().frame_bytes(), 640)
        self.assertEqual(VADConfig().max_speech_frames, 750)


class TestVADService(unittest.TestCase):
    def test_speech_triggers_and_flushes_after_silence(self) -> None:
        cfg = Configuration(
            vad=VADConfig(padding_frames=2, max_silence_frames=2, rms_threshold=180, max_speech_frames=10)
        )
        vad = VADService(cfg)
        silent = _make_pcm_frame(0)
        loud = _make_pcm_frame(1000)

        self.assertIsNone(vad.process(silent))
        self.assertIsNone(vad.process(loud))   # triggers with 1 padding + 1 loud = 2 frames
        self.assertIsNone(vad.process(silent)) # silence 1
        segment = vad.process(silent)          # silence 2 -> flush
        self.assertIsNotNone(segment)
        self.assertEqual(len(segment), 4 * cfg.audio.frame_bytes())

    def test_continuous_noise_flushes_at_max_speech_frames(self) -> None:
        cfg = Configuration(
            vad=VADConfig(padding_frames=1, max_silence_frames=5, rms_threshold=180, max_speech_frames=4)
        )
        vad = VADService(cfg)
        loud = _make_pcm_frame(1000)

        results = [vad.process(loud) for _ in range(4)]
        self.assertEqual(results[:3], [None, None, None])
        self.assertIsNotNone(results[3])
        self.assertEqual(len(results[3]), 4 * cfg.audio.frame_bytes())
        # State resets cleanly so subsequent noise does not accumulate old frames.
        self.assertIsNone(vad.process(loud))

    def test_invalid_frame_size_ignored(self) -> None:
        vad = VADService(Configuration())
        self.assertIsNone(vad.process(b"\x00\x01"))


class TestSplitSentences(unittest.TestCase):
    def _stream_all(self, text: str, pattern: str, max_len: int) -> list:
        buf = ""
        emitted = []
        for ch in text:
            buf += ch
            sentences, buf = split_sentences(buf, pattern, max_len)
            emitted.extend(sentences)
        if buf.strip():
            emitted.append(buf.strip())
        return emitted

    def test_prompt_sentence_and_thai_particles_stay_intact(self) -> None:
        tp = TextProcessing()
        self.assertEqual(
            self._stream_all(
                "กรุณาตรวจสอบผ่าน SMS หรือแอปพลิเคชันครับ",
                tp.sentence_pattern,
                tp.max_buffer_length,
            ),
            ["กรุณาตรวจสอบผ่าน SMS หรือแอปพลิเคชันครับ"],
        )
        self.assertEqual(
            self._stream_all("สวัสดีนะคะ", tp.sentence_pattern, tp.max_buffer_length),
            ["สวัสดีนะคะ"],
        )
        self.assertEqual(
            self._stream_all(
                "ระบบแจ้งเตือนยอดที่เลยกำหนดชำระครับ",
                tp.sentence_pattern,
                tp.max_buffer_length,
            ),
            ["ระบบแจ้งเตือนยอดที่เลยกำหนดชำระครับ"],
        )
        self.assertEqual(
            self._stream_all("สะดวกไหมครับ", tp.sentence_pattern, tp.max_buffer_length),
            ["สะดวกไหมครับ"],
        )
        self.assertEqual(
            self._stream_all("มีอะไรให้ช่วยไหมคะ", tp.sentence_pattern, tp.max_buffer_length),
            ["มีอะไรให้ช่วยไหมคะ"],
        )
        self.assertEqual(
            self._stream_all("ตรวจสอบคะแนนได้ครับ", tp.sentence_pattern, tp.max_buffer_length),
            ["ตรวจสอบคะแนนได้ครับ"],
        )

    def test_long_spaceless_thai_never_orphans_combining_marks(self) -> None:
        tp = TextProcessing()
        text = "กรุณาตรวจสอบข้อมูลค่าบริการอินเทอร์เน็ตที่ค้างชำระผ่านแอปพลิเคชันของบริษัท"
        chunks = self._stream_all(text, tp.sentence_pattern, max_len=12)

        self.assertGreater(len(chunks), 1)
        self.assertEqual("".join(chunks), text)
        for chunk in chunks:
            self.assertNotIn(chunk[0], THAI_COMBINING_MARKS, f"Orphaned combining mark in: {chunk!r}")


class TestLLMService(unittest.TestCase):
    def test_stream_parses_sse_and_closes_response_context(self) -> None:
        lines = [
            b'data: {"choices": []}',
            b'data: {"choices": [{"delta": {"content": null}}]}',
            b'data: {"choices": [{"delta": {"content": "\xe0\xb8\xaa\xe0\xb8\xa7\xe0\xb8\xb1\xe0\xb8\xaa\xe0\xb8\x94\xe0\xb8\xb5"}}]}',
            b"data: [DONE]",
        ]
        response = MagicMock()
        response.status_code = 200
        response.iter_lines.return_value = iter(lines)
        response.__enter__.return_value = response

        session = MagicMock()
        session.post.return_value = response

        with patch("app.services.llm.get_http_session", return_value=session):
            llm = LLMService(Configuration())
            chunks = list(llm.stream([{"role": "user", "content": "hi"}]))

        self.assertEqual(chunks, ["สวัสดี"])
        response.__exit__.assert_called_once()

    def test_stream_closes_response_on_non_200(self) -> None:
        response = MagicMock()
        response.status_code = 500
        response.__enter__.return_value = response

        session = MagicMock()
        session.post.return_value = response

        with patch("app.services.llm.get_http_session", return_value=session):
            llm = LLMService(Configuration())
            chunks = list(llm.stream([{"role": "user", "content": "hi"}]))

        self.assertEqual(chunks, [])
        response.__exit__.assert_called_once()


class TestTTSService(unittest.TestCase):
    def test_no_preload_and_true_lru_eviction_without_caching_none(self) -> None:
        session = MagicMock()
        with patch("app.services.tts.get_http_session", return_value=session):
            tts = TTSService(Configuration(), cache_max_size=2)
            # Startup must not make blocking preload calls.
            session.post.assert_not_called()

            ok_a = MagicMock(status_code=200, content=b"mp3-a")
            ok_b = MagicMock(status_code=200, content=b"mp3-b")
            ok_c = MagicMock(status_code=200, content=b"mp3-c")
            fail = MagicMock(status_code=500, content=b"")
            ok_d = MagicMock(status_code=200, content=b"mp3-d")
            session.post.side_effect = [ok_a, ok_b, ok_c, fail, ok_d]

            self.assertEqual(tts.fetch_mp3("สวัสดี"), b"mp3-a")
            self.assertEqual(tts.fetch_mp3("ขอบคุณ"), b"mp3-b")
            # Refresh "สวัสดี" so "ขอบคุณ" becomes least recently used.
            self.assertEqual(tts.fetch_mp3("สวัสดี"), b"mp3-a")
            self.assertEqual(session.post.call_count, 2)

            # Adding 3rd entry evicts "ขอบคุณ", keeping hot "สวัสดี".
            self.assertEqual(tts.fetch_mp3("ยินดี"), b"mp3-c")
            self.assertIn("สวัสดี", tts._cache)
            self.assertNotIn("ขอบคุณ", tts._cache)

            # Failed synthesis must not be cached.
            self.assertIsNone(tts.fetch_mp3("ทดสอบ"))
            self.assertNotIn("ทดสอบ", tts._cache)
            self.assertEqual(tts.fetch_mp3("ทดสอบ"), b"mp3-d")


class TestSTTService(unittest.TestCase):
    def test_uses_params_and_cleans_thai_spaces(self) -> None:
        response = MagicMock(status_code=200)
        response.json.return_value = {
            "results": {"channels": [{"alternatives": [{"transcript": "สวัสดี ครับ"}]}]}
        }
        session = MagicMock()
        session.post.return_value = response

        with patch("app.services.stt.get_http_session", return_value=session):
            stt = STTService(Configuration(deepgram_api_key="dg-key"))
            text = stt.transcribe(b"\x01\x02")

        self.assertEqual(text, "สวัสดีครับ")
        _, kwargs = session.post.call_args
        self.assertEqual(kwargs["params"]["channels"], 1)


class TestAudioIO(unittest.TestCase):
    def test_audio_input_start_propagates_mic_failure_and_closes_stream(self) -> None:
        fake_stream = MagicMock()
        fake_stream.start.side_effect = OSError("No microphone")

        with patch("app.services.audio_io.sd.RawInputStream", return_value=fake_stream):
            audio_in = AudioInput(Configuration(), queue.Queue(maxsize=2))
            with self.assertRaises(OSError):
                audio_in.start()

        fake_stream.close.assert_called_once()

    def test_audio_input_mute_and_drop_oldest_when_full(self) -> None:
        captured_cb = {}

        def fake_raw_input_stream(**kwargs):
            captured_cb["fn"] = kwargs["callback"]
            return MagicMock()

        q: queue.Queue = queue.Queue(maxsize=2)
        with patch("app.services.audio_io.sd.RawInputStream", side_effect=fake_raw_input_stream):
            audio_in = AudioInput(Configuration(), q)
            audio_in.start()

            cb = captured_cb["fn"]
            audio_in.set_muted(True)
            cb(b"ignored", 1, None, None)
            self.assertTrue(q.empty())

            audio_in.set_muted(False)
            cb(b"f1", 1, None, None)
            cb(b"f2", 1, None, None)
            cb(b"f3", 1, None, None)  # drops oldest ("f1")

            self.assertEqual([q.get_nowait(), q.get_nowait()], [b"f2", b"f3"])
            audio_in.stop()

    def test_audio_output_ffmpeg_errors_and_safe_close(self) -> None:
        fake_stream = MagicMock()
        with patch("app.services.audio_io.sd.OutputStream", return_value=fake_stream):
            audio_out = AudioOutput(Configuration())
            try:
                # Non-UTF-8 stderr should not crash decoding.
                bad_proc = subprocess.CompletedProcess(
                    args=["ffmpeg"], returncode=1, stdout=b"", stderr=b"\xff\xfeerror"
                )
                with patch("app.services.audio_io.subprocess.run", return_value=bad_proc):
                    self.assertIsNone(audio_out._convert_mp3_to_pcm(b"bad"))

                # Timeout returns None cleanly.
                with patch(
                    "app.services.audio_io.subprocess.run",
                    side_effect=subprocess.TimeoutExpired(cmd="ffmpeg", timeout=1),
                ):
                    self.assertIsNone(audio_out._convert_mp3_to_pcm(b"slow"))

                # Playback completes and wait_until_done unblocks.
                pcm = np.zeros(16, dtype=np.int16).tobytes()
                ok_proc = subprocess.CompletedProcess(
                    args=["ffmpeg"], returncode=0, stdout=pcm, stderr=b""
                )
                with patch("app.services.audio_io.subprocess.run", return_value=ok_proc):
                    audio_out.enqueue(b"fake-mp3")
                    audio_out.wait_until_done()
                fake_stream.write.assert_called_once()
            finally:
                audio_out.close()

        fake_stream.abort.assert_called_once()
        fake_stream.close.assert_called_once()


class TestProcessTranscript(unittest.TestCase):
    def test_empty_reply_rolls_back_user_message(self) -> None:
        cfg = Configuration()
        messages = [{"role": "system", "content": "old"}]
        llm = MagicMock()
        llm.stream.return_value = iter([])
        tts = MagicMock()
        audio_out = MagicMock()

        reply = process_transcript("ฮัลโหล", messages, llm, tts, audio_out, cfg)
        self.assertEqual(reply, "")
        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0]["role"], "system")

    def test_history_is_bounded_and_system_prompt_refreshed(self) -> None:
        cfg = Configuration()
        messages = [{"role": "system", "content": "stale"}]
        llm = MagicMock()
        tts = MagicMock()
        tts.fetch_mp3.return_value = None
        audio_out = MagicMock()

        for i in range(5):
            llm.stream.return_value = iter([f"ตอบ {i} ครับ"])
            process_transcript(f"ถาม {i}", messages, llm, tts, audio_out, cfg, max_history=4)

        self.assertEqual(len(messages), 5)  # system + 4 latest messages
        self.assertNotEqual(messages[0]["content"], "stale")
        self.assertEqual(messages[-2]["content"], "ถาม 4")
        self.assertEqual(messages[-1]["content"], "ตอบ 4 ครับ")


if __name__ == "__main__":
    unittest.main()
