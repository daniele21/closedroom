"""Contract checks for the recording workflow's progress adapters."""
import unittest
from unittest.mock import Mock, patch

from local_asr_server.services.transcription_progress import RecordingProgress
from local_asr_server.transcription_jobs import TranscriptionJob


class TranscriptionProgressTests(unittest.TestCase):
    def setUp(self):
        self.job = TranscriptionJob(id="job", recording_id="recording")
        self.manager = Mock()
        self.progress = RecordingProgress(job=self.job, manager=self.manager)

    def test_track_events_preserve_units_percentages_and_eta(self):
        with patch("time.perf_counter", side_effect=[10, 15, 20]):
            callback = self.progress.track_callback(
                1, 2, {"id": "system"}, "transcribing_system", {"duration_seconds": 100}
            )
            callback({"processed_audio_seconds": 25})
            self.manager.update_progress.assert_called_once_with(
                "job", "transcribing_system", 57, "transcribing_system", message=None,
                event_payload={
                    "schema_version": 1, "kind": "asr_track_progress", "phase": "transcribing",
                    "track_id": "system", "track_label": "system", "track_index": 2,
                    "track_count": 2, "processed_audio_seconds": 25, "audio_duration_seconds": 100,
                    "track_percent": 25, "elapsed_seconds": 5, "eta_seconds": 15,
                },
            )
            callback({"processed_audio_seconds": 120})
        last = self.manager.update_progress.call_args
        self.assertEqual(last.args[2], 79)
        self.assertEqual(last.kwargs["event_payload"]["track_percent"], 99)
        self.assertEqual(last.kwargs["event_payload"]["processed_audio_seconds"], 100)
        self.assertIsNone(last.kwargs["event_payload"]["eta_seconds"])

    def test_visual_event_and_cancellation(self):
        detail = {"processed": 3, "total": 6, "status": "running"}
        self.progress.visual_progress(detail)
        self.manager.update_progress.assert_called_once_with(
            "job", "visual_processing", 89, "visual_processing", message="running", event_payload=detail,
        )
        self.job.cancel_requested = True
        with self.assertRaisesRegex(RuntimeError, "Transcription job cancelled"):
            self.progress.visual_progress(detail)
        self.manager.update_progress.assert_called_once()

    def test_legacy_and_jobless_delivery(self):
        RecordingProgress(self.job, None).emit("merging", "merging", 85)
        self.assertEqual(self.job.events.get_nowait(), self.job.public())
        self.assertEqual(self.job.progress, 85)
        RecordingProgress(None, self.manager).emit("saving", "saving", 95)
        self.manager.update_progress.assert_not_called()
