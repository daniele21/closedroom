"""Synthetic low-space checks, without filling a real volume."""
import errno
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from local_asr_server.recordings import (
    RECORDING_HEADROOM_BYTES, RecordingSpaceAdvisory, RecordingStore,
)


class RecordingDiskPressureTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.store = RecordingStore(self.root, use_settings_dir=False)

    def create(self):
        return self.store.create(title="Synthetic", mime_type="audio/webm", model="test", language="it")

    @patch("local_asr_server.recordings.shutil.disk_usage")
    def test_refusal_precedes_session_creation(self, usage):
        usage.return_value = SimpleNamespace(free=RECORDING_HEADROOM_BYTES - 1)
        before = set(self.root.iterdir())
        with self.assertRaises(OSError) as exc:
            self.create()
        self.assertEqual(exc.exception.errno, errno.ENOSPC)
        self.assertEqual(set(self.root.iterdir()), before)
        usage.assert_called_once_with(self.root)
        usage.return_value = SimpleNamespace(free=RECORDING_HEADROOM_BYTES)
        self.assertEqual(self.create()["status"], "recording")

    def test_chunk_refusal_preserves_previous_data_and_retry(self):
        rid = self.create()["id"]
        self.store.append_chunk(rid, 0, b"first")
        with patch("local_asr_server.recordings.shutil.disk_usage", return_value=SimpleNamespace(free=0)):
            self.store.append_chunk(rid, 0, b"first")
            with self.assertRaises(OSError) as exc:
                self.store.append_chunk(rid, 1, b"second")
            self.assertEqual(exc.exception.errno, errno.ENOSPC)
        self.store.append_chunk(rid, 1, b"second")
        self.store.finalize(rid)
        self.assertEqual(self.store.audio_path(rid).read_bytes(), b"firstsecond")

    @patch("local_asr_server.recordings.shutil.disk_usage")
    def test_warning_is_throttled_and_rearms_after_recovery(self, usage):
        warning = RecordingSpaceAdvisory()
        usage.return_value = SimpleNamespace(free=0)
        self.assertTrue(warning.poll(self.root, 0))
        self.assertFalse(warning.poll(self.root, 4))
        self.assertEqual(usage.call_count, 1)
        self.assertFalse(warning.poll(self.root, 5))
        usage.side_effect = OSError()
        self.assertFalse(warning.poll(self.root, 10))
        usage.side_effect = None
        usage.return_value = SimpleNamespace(free=2 * RECORDING_HEADROOM_BYTES)
        self.assertFalse(warning.poll(self.root, 15))
        usage.return_value = SimpleNamespace(free=0)
        self.assertTrue(warning.poll(self.root, 20))

    def test_api_refuses_creation_and_native_stream_warns_without_terminating(self):
        from fastapi.testclient import TestClient
        from local_asr_server.server import create_app
        from support import deterministic_settings

        settings = deterministic_settings(self.root, recordings_dir=str(self.root))
        with patch("local_asr_server.transcriptions.load_settings", return_value=settings):
            app = create_app(default_model="test", recordings_dir=self.root, enable_auth=False)
        session = SimpleNamespace(stopped=False, output_dir=self.root)
        batches = iter([[{"type": "ready"}], [], [{"type": "stopped"}]])
        app.state.capture_manager = SimpleNamespace(
            drain_events=lambda _: next(batches), get_session=lambda _: session,
        )
        payload = dict(title="Synthetic", mime_type="audio/wav", capture_mode="both", capture_backend="native")
        with TestClient(app) as client:
            with patch("local_asr_server.recordings.shutil.disk_usage", return_value=SimpleNamespace(free=0)):
                denied = client.post("/v1/recordings", json=payload)
                self.assertEqual(denied.status_code, 507)
                self.assertNotIn(str(self.root), denied.text)
            created = client.post("/v1/recordings", json=payload)
            self.assertEqual(created.status_code, 201)
            rid = created.json()["id"]
            app.state.recording_store.mark_capture_started(rid, backend="native")
            with patch("local_asr_server.recordings.shutil.disk_usage", return_value=SimpleNamespace(free=0)):
                events = client.get(f"/v1/recordings/{rid}/capture/events")
            self.assertEqual(events.status_code, 200)
            self.assertEqual(events.text.count("storage_low"), 1)
            self.assertLess(events.text.index("ready"), events.text.index("storage_low"))
            self.assertLess(events.text.index("storage_low"), events.text.index("stopped"))
