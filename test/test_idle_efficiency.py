"""Offline regression checks for server startup and per-job VAD ownership."""
import logging
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import wave

import numpy as np

from local_asr_server.audio_intelligence import build_audio_intelligence, vad


class IdleEfficiencyTests(unittest.TestCase):
    def test_server_defers_audio_pipeline(self):
        root = Path(__file__).resolve().parents[1]
        env = dict(os.environ)
        env["PYTHONPATH"] = os.pathsep.join([str(root / "src"), env.get("PYTHONPATH", "")])
        subprocess.run([sys.executable, "-c", """
import sys
import local_asr_server.server
for module in ("audio_io", "pipeline", "vad"):
    assert "local_asr_server.audio_intelligence." + module not in sys.modules
"""], env=env, cwd=root, check=True, timeout=60)

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tracks = []
        for source in ("mic", "system"):
            path = Path(folder.name) / f"{source}.wav"
            with wave.open(str(path), "wb") as stream:
                stream.setparams((1, 2, 16000, 0, "NONE", "NONE"))
                stream.writeframes(b"\x00\x10" * 16000)
            self.tracks.append(({"id": source, "source": source}, path))

    def test_session_reused_with_clean_state_only_within_one_job(self):
        # Use the real reset_states and bypass only model loading and inference.
        starts = []

        def infer(model, chunk, sr):
            if not model._state.any() and not model._context.any():
                starts.append(model)
            model._state.fill(1)
            model._context.fill(1)
            return 0.9

        with patch.object(vad.SileroVAD, "__init__", return_value=None) as load, \
                patch.object(vad.SileroVAD, "process_chunk", infer):
            for _ in range(2):
                result = build_audio_intelligence(self.tracks, [])
                self.assertEqual(result["backend"], "silero-vad-v4")
            self.assertEqual(load.call_count, 2)
        self.assertEqual(len(starts), 4)
        self.assertIs(starts[0], starts[1])
        self.assertIsNot(starts[1], starts[2])
        self.assertIs(starts[2], starts[3])

    def test_failed_session_does_not_poison_next_track(self):
        with patch.object(vad, "SileroVAD") as load:
            first, second = unittest.mock.Mock(), unittest.mock.Mock()
            first.process_chunk.side_effect = RuntimeError("fixture")
            second.process_chunk.return_value = 0.9
            load.side_effect = [first, second]
            result = build_audio_intelligence(self.tracks, [])
        self.assertTrue(result["channels"]["mic"]["fallback_used"])
        self.assertFalse(result["channels"]["system"]["fallback_used"])
        self.assertEqual(load.call_count, 2)

    def test_logging_is_optional_and_does_not_change_windows(self):
        def detect():
            return vad.detect_speech_windows_vad_chunks(
                iter([np.zeros(16000, dtype=np.float32)]), total_samples=16000,
                session_factory=lambda: model,
            )

        model = unittest.mock.Mock()
        model.process_chunk.return_value = 0.9
        with self.assertLogs(vad.logger, level=logging.INFO):
            expected = detect()
        with patch.object(vad.logger, "isEnabledFor", return_value=False), \
                patch.object(np, "percentile", side_effect=AssertionError):
            self.assertEqual(detect(), expected)
        self.assertTrue(expected)
