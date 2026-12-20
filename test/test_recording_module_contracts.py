"""Public behavior shared by the old and modular RecordingStore implementations."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from local_asr_server.recordings import RecordingConflict, RecordingStore


class RecordingModuleContracts(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.store = RecordingStore(self.root, use_settings_dir=False)

    def create(self):
        return self.store.create(title="Fixture", mime_type="audio/webm", model="test", language="it")["id"]

    def test_existing_audio_survives_empty_part_on_stop_and_recovery(self):
        for operation in ("finalize", "recover"):
            with self.subTest(operation=operation):
                rid = self.create()
                folder = self.store.session_dir(rid)
                audio = folder / "recording.webm"
                audio.write_bytes(b"already committed")
                self.assertEqual((folder / "recording.webm.part").stat().st_size, 0)
                getattr(self.store, operation)(rid)
                result = self.store.get(rid)
                self.assertEqual(result["status"], "recorded")
                self.assertEqual(bool(result.get("partial")), operation == "recover")
                self.assertEqual(result["chunk_count"], 1)
                self.assertEqual(result["bytes_written"], len(b"already committed"))
                self.assertFalse((folder / "recording.webm.part").exists())
                self.assertEqual(audio.read_bytes(), b"already committed")
                self.assertEqual(self.store.finalize(rid)[0]["stopped_at"], result["stopped_at"])

    def test_restart_and_live_interruption_keep_distinct_errors(self):
        for committed in (False, True):
            with self.subTest(committed=committed):
                live, restarted = self.create(), self.create()
                if committed:
                    for rid in (live, restarted):
                        self.store.append_chunk(rid, 0, b"fixture")
                current = self.store.interrupt_capture(live)
                self.store = RecordingStore(self.root, use_settings_dir=False)
                recovered = self.store.get(restarted)
                for item in (current, recovered):
                    self.assertEqual(item["status"], "recoverable" if committed else "interrupted")
                    self.assertTrue(item["stopped_at"])
                    self.assertEqual(bool(item.get("completed_at")), not committed)
                self.assertEqual(current["capture_status"], "stopped")
                self.assertIn("Native capture interrupted", current["error"])
                self.assertIn("Server restarted", recovered["error"])

    def test_track_changes_during_digest_do_not_poison_cache(self):
        rid = self.create()
        self.store.append_chunk(rid, 0, b"initial")
        self.store.finalize(rid)

        def mutate(path):
            path.write_bytes(b"changed while reading")
            return "invalid"

        with patch("local_asr_server.recordings._sha256_path", side_effect=mutate):
            with self.assertRaisesRegex(RecordingConflict, "changed while computing"):
                self.store.track_content_sha256(rid, "mixed")
        self.assertNotEqual(self.store.track_content_sha256(rid, "mixed"), "invalid")
