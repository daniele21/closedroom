import os
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import Mock, patch

from local_asr_server import tinyasr
from local_asr_server.asr_models import TINYASR_MODEL, TINYASR_BACKEND, get_asr_backend
from local_asr_server.asr_provider import asr_backend_for
from local_asr_server.transcriber import is_model_cached, transcribe_file_sync


def decode(language="it", task="transcribe", audio="test.wav", progress=None):
    return transcribe_file_sync(audio, TINYASR_MODEL, language, task, True, None, None, False,
                                vad_guided=True, vad_post_filter=True, progress_callback=progress)


class TinyASRTests(unittest.TestCase):
    def test_backend_and_missing_installation(self):
        self.assertEqual(get_asr_backend(TINYASR_MODEL), TINYASR_BACKEND)
        self.assertNotEqual(asr_backend_for("speechmatics", TINYASR_MODEL), TINYASR_BACKEND)
        with patch.object(tinyasr, "installed", return_value=False):
            self.assertFalse(is_model_cached(TINYASR_MODEL))
            with self.assertRaisesRegex(RuntimeError, "not installed"):
                decode()

    def test_unsupported_options_never_dispatch(self):
        for language, task in [(None, "transcribe"), ("", "transcribe"), ("fr", "transcribe"), ("it", "translate")]:
            with self.subTest(language=language, task=task), self.assertRaises(ValueError):
                decode(language, task)

    def test_timing_join_and_gaps(self):
        segments = []
        tinyasr._append(segments, [
            dict(text="Ciao", start=0, end=0.4), dict(text="!", start=0.4, end=0.4, join=True),
            dict(text="Come", start=0.5, end=0.8), dict(text="stai", start=0.9, end=1.2),
            dict(text="Bene", start=3.0, end=3.5),
        ], False)
        self.assertEqual([s["text"] for s in segments], ["Ciao!", "Come stai", "Bene"])
        self.assertNotIn("words", segments[0])
        self.assertEqual(segments[-1]["start"], 3.0)
        with self.assertRaises(ValueError):
            tinyasr._append([], [dict(text="bad", start=1, end=0)], True)

    def test_incremental_drain_final_flush_and_cleanup(self):
        import numpy as np
        lib = Mock()
        lib.tinyasr_load_file.return_value = 1
        lib.tinyasr_file_new.return_value = 2
        lib.tinyasr_file_position.return_value = 1.0
        first = b'[{"text":"Hello","start":0.0,"end":0.3}]'
        last = b'[{"text":"world","start":0.5,"end":1.0}]'
        lib.tinyasr_file_next.side_effect = [first, None, None, last, None]
        with patch.object(tinyasr, "installed", return_value=True), patch.object(tinyasr, "_library", return_value=lib), \
                patch("local_asr_server.audio_intelligence.audio_io.iter_normalized_audio_chunks",
                      return_value=[np.zeros(8000, dtype=np.float32)] * 2):
            events = []
            result = decode("en", progress=events.append)
            self.assertEqual(result["text"], "Hello world")
            self.assertEqual(result["segments"][1]["words"][0]["end"], 1.0)
            self.assertEqual(result["metadata"]["backend"], TINYASR_BACKEND)
            self.assertEqual(lib.tinyasr_file_push.call_count, 2)
            self.assertTrue(any(event["phase"] == "transcribing" for event in events))
            lib.tinyasr_file_finish.assert_called_once_with(2)
            lib.tinyasr_file_next.side_effect = ValueError("decode failure")
            with self.assertRaisesRegex(ValueError, "decode failure"):
                decode()
            self.assertEqual(lib.tinyasr_file_free.call_count, 2)
            self.assertEqual(lib.tinyasr_free.call_count, 2)

    @unittest.skipUnless(tinyasr.installed(), "optional TinyASR build not installed")
    def test_native_silence(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "silent.wav"
            with wave.open(str(path), "wb") as file:
                file.setparams((1, 2, 16000, 0, "NONE", "NONE"))
                file.writeframes(bytes(64000))
            self.assertEqual(decode(audio=str(path))["text"], "")

    @unittest.skipUnless(os.getenv("TINYASR_TEST_AUDIO"), "set TINYASR_TEST_AUDIO to an Italian speech file")
    def test_worker_with_speech(self):
        from local_asr_server.runtime.asr_worker import ASRProcessRunner
        result = ASRProcessRunner().transcribe(audio_path=os.environ["TINYASR_TEST_AUDIO"], model=TINYASR_MODEL,
            language="it", task="transcribe", word_timestamps=True, initial_prompt=None, temperature=None,
            condition_on_previous_text=False)
        self.assertTrue(result["text"].strip())
        self.assertTrue(result["segments"][0]["words"])
        self.assertEqual(result["metadata"]["backend"], TINYASR_BACKEND)

    def test_settings_validate_capabilities_before_saving(self):
        from local_asr_server.schemas import SettingsRequest
        from local_asr_server.services.settings_service import InvalidSettings, SettingsService
        from local_asr_server.settings import DEFAULT_SETTINGS

        with patch("local_asr_server.services.settings_service.load_settings",
                   side_effect=lambda: dict(DEFAULT_SETTINGS)), \
                patch("local_asr_server.services.settings_service.save_settings") as save, \
                patch.object(tinyasr, "installed", return_value=False) as ready:
            for language in ("it", "fr"):
                with self.assertRaises(InvalidSettings):
                    SettingsService().update(SettingsRequest(default_model=TINYASR_MODEL, default_language=language))
            save.assert_not_called()
            ready.return_value = True
            SettingsService().update(SettingsRequest(default_model=TINYASR_MODEL, default_language="it"))
            self.assertEqual(save.call_args.args[0]["default_model"], TINYASR_MODEL)

    def test_meeting_preparation_uses_saved_engine_identity(self):
        from local_asr_server.meeting_preparation import MeetingPreparationManager
        from local_asr_server.schemas import TranscriptionJobRequest
        from local_asr_server.services.transcription_service import TranscriptionService

        manager = MeetingPreparationManager(Mock(transcription=TranscriptionService), default_model="whisper")
        settings = dict(default_language="es", default_model=TINYASR_MODEL, default_word_timestamps=True)
        with patch("local_asr_server.meeting_preparation.load_settings", return_value=settings):
            selected, info = manager._asr_identity(TranscriptionJobRequest())
            other, _ = manager._asr_identity(TranscriptionJobRequest(model="whisper"))
        self.assertNotEqual(selected, other)
        self.assertEqual((info["model"], info["language"], info["word_timestamps"]), (TINYASR_MODEL, "es", True))
