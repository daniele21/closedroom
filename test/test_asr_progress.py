from __future__ import annotations

import io
import sys
import types
import unittest
from unittest.mock import Mock, patch

from local_asr_server.runtime.asr_progress import ProgressReporter, TrackProgress, WhisperFrameStream, WhisperSegmentStream
from local_asr_server.transcriber import _transcribe


class ProgressTests(unittest.TestCase):
    def test_strict_whisper_frame_counter_preserves_stderr(self):
        events = []
        output = io.StringIO()
        observer = WhisperFrameStream(output, events.append)
        lines = [
            "download 32/100 [00:01, 50MB/s]",
            "log 12:45 - 12:47",
            "\r  40%|####| 4000/10000 [00:01<00:03, 2000frames/s]",
            "\r  80%|########| 8000/10000 [00:08<00:02, 1.00s/frames]",
            "11001/10000 [00:01, 2000frames/s]",
        ]
        for line in lines:
            observer.write(line)
        self.assertEqual(output.getvalue(), "".join(lines))
        self.assertEqual([e["processed_audio_seconds"] for e in events], [40, 80])

    def test_verbose_preview_observes_segment_end_and_preserves_output(self):
        events = []
        output = io.StringIO()
        observer = WhisperSegmentStream(output, events.append)
        line = "[01:02:03.100 --> 01:02:04.500] Test preview"
        observer.write(line)
        observer.write("unrelated log 01:03:00")
        self.assertEqual(events, [{"phase": "transcribing", "processed_audio_seconds": 3724.5}])
        self.assertTrue(output.getvalue().startswith(line))

    def test_whisper_invocation_preserves_decoding_and_reports_frames(self):
        events = []
        result = {"text": "same text", "segments": []}
        module = types.ModuleType("mlx_whisper")

        def transcribe(audio_path, **kwargs):
            self.assertEqual(audio_path, "/tmp/test.wav")
            self.assertEqual(kwargs["language"], "it")
            self.assertFalse(kwargs["verbose"])
            sys.stderr.write("\r 1000/10000 [00:01, 1000frames/s]")
            return result

        module.transcribe = transcribe
        with patch.dict(sys.modules, {"mlx_whisper": module}), patch.object(sys, "stderr", io.StringIO()):
            actual = _transcribe(audio_path="/tmp/test.wav", model="test-model", language="it",
                                 task="transcribe", word_timestamps=False, initial_prompt=None,
                                 temperature=None, condition_on_previous_text=False, verbose=None,
                                 progress_callback=events.append)
        self.assertIs(actual, result)
        self.assertEqual(events[0]["phase"], "loading_model")
        self.assertEqual(events[-1], {"phase": "transcribing", "processed_audio_seconds": 10.0})

    def test_reporter_throttles_and_resets_only_for_explicit_fallback(self):
        clock = Mock(return_value=0.0)
        events = []
        reporter = ProgressReporter(events.append, clock=clock)
        reporter({"phase": "detecting_speech"})
        reporter({"phase": "transcribing", "processed_audio_seconds": 10})
        for i in range(11, 100):
            reporter({"phase": "transcribing", "processed_audio_seconds": i})
        self.assertEqual(len(events), 2)
        clock.return_value = 1.0
        reporter({"phase": "transcribing", "processed_audio_seconds": 1})
        self.assertEqual(events[-1]["processed_audio_seconds"], 99)
        reporter({"phase": "retrying_full_track"})
        self.assertEqual(events[-1], {"phase": "retrying_full_track", "processed_audio_seconds": 0.0, "attempt": 2})
        reporter({"phase": "transcribing", "processed_audio_seconds": 4})
        self.assertEqual(events[-1]["processed_audio_seconds"], 4)

    def test_track_progress_eta_bounds_stale_measurements_and_phase(self):
        clock = Mock(return_value=0.)
        tracker = TrackProgress({"id": "mic"}, 0, 2, 100, clock=clock)
        _, loading = tracker.update({"phase": "loading_model"})
        self.assertIsNone(loading["eta_seconds"])
        clock.return_value = 10.
        _, first = tracker.update({"phase": "transcribing", "processed_audio_seconds": 20})
        self.assertIsNone(first["eta_seconds"])
        clock.return_value = 14.
        progress, second = tracker.update({"phase": "transcribing", "processed_audio_seconds": 40})
        self.assertEqual(second["track_percent"], 40)
        self.assertEqual(second["eta_seconds"], 12)
        self.assertEqual(progress, 32)
        clock.return_value = 50.
        _, stale = tracker.update({"phase": "transcribing", "processed_audio_seconds": float("nan")})
        self.assertEqual(stale["track_percent"], 40)
        self.assertIsNone(stale["eta_seconds"])
        final_progress, final = tracker.update({"phase": "finalizing_track", "processed_audio_seconds": 120})
        self.assertGreaterEqual(final_progress, progress)
        self.assertEqual(final["processed_audio_seconds"], 100)
        self.assertIsNone(final["eta_seconds"])
        _, retry = tracker.update({"phase": "retrying_full_track", "attempt": 2})
        self.assertEqual(retry["processed_audio_seconds"], 0)
        self.assertIsNone(tracker.update({"phase": "transcribing", "attempt": 1, "processed_audio_seconds": 80}))

    def test_unknown_duration_no_percentage_or_eta_and_remote_wait(self):
        tracker = TrackProgress({"id": "system"}, 1, 2, None)
        _, remote = tracker.update({"phase": "remote_processing"})
        self.assertEqual(remote["track_percent"], 0)
        self.assertIsNone(remote["audio_duration_seconds"])
        self.assertIsNone(remote["eta_seconds"])
        _, measured = tracker.update({"phase": "transcribing", "processed_audio_seconds": 10})
        self.assertEqual(measured["track_percent"], 0)
        self.assertIsNone(measured["eta_seconds"])
