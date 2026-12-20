import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from local_asr_server.catalog import CatalogStore
from local_asr_server.recordings import RecordingStore
from scripts.audit_recording_integrity import audit


class RecordingIntegrityTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / "media"
        self.db = Path(folder.name) / "catalog.db"
        self.store = RecordingStore(self.root, use_settings_dir=False, catalog=CatalogStore(self.db))
        self.rid = self.store.create(title="private", mime_type="audio/webm", model="test", language="it")["id"]
        self.store.append_chunk(self.rid, 0, b"recorded")
        self.store.finalize(self.rid)
        self.session = self.store.session_dir(self.rid)

    def test_detects_drift_without_repairing_or_emitting_identifiers(self):
        self.assertEqual(audit(self.root, self.db), dict(schema=1, sessions=1, issues={}))
        self.store.audio_path(self.rid).write_bytes(b"short")
        (self.session / "transcript.json").write_text('{"text":"private"}')
        (self.session / "transcript.txt").write_text("different")
        shots = self.session / "screenshots"
        shots.mkdir(exist_ok=True)
        (shots / "manifest.json").write_text('{"items":[{"screenshot_id":"private"}]}')
        with sqlite3.connect(self.db) as db:
            db.execute("UPDATE recordings SET status='completed'")
        db.close()
        def snapshot():
            return {p: p.read_bytes() for p in self.root.parent.rglob("*") if p.is_file()}
        before = snapshot()
        report = audit(self.root, self.db)
        self.assertEqual(snapshot(), before)
        self.assertEqual(report["issues"], dict(catalog_mismatch=1, track_size_mismatch=1,
            transcript_mismatch=1, screenshot_count_mismatch=1, screenshot_unavailable=1))
        self.assertNotIn(self.rid, json.dumps(report))
        self.assertNotIn("private", json.dumps(report))

    def test_missing_metadata_or_broken_json(self):
        path = self.session / "metadata.json"
        path.write_text("{")
        self.assertEqual(audit(self.root, self.db)["issues"], {"invalid_session": 1})
        path.unlink()
        self.assertEqual(audit(self.root, self.db)["issues"], {"catalog_without_metadata": 1})

    def test_all_atomic_writers_preserve_old_content_when_sync_fails(self):
        target = self.session / "fixture"
        target.write_bytes(b"original")
        for kind, value in [("text", "new"), ("json", {"new": 1}), ("bytes", b"new")]:
            with patch("local_asr_server.recordings.os.fsync", side_effect=OSError("disk")):
                with self.assertRaises(OSError):
                    getattr(self.store, f"_write_{kind}_atomic")(target, value)
            self.assertEqual(target.read_bytes(), b"original")
            self.assertFalse(list(self.session.glob(".fixture.*.tmp")))

    def test_pending_journal_is_never_ignored_or_modified(self):
        journal = self.db.with_name(self.db.name + "-wal")
        journal.write_bytes(b"pending")
        with self.assertRaises(ValueError):
            audit(self.root, self.db)
        self.assertEqual(journal.read_bytes(), b"pending")

    def test_missing_catalog_entry_and_orphan_text(self):
        with sqlite3.connect(self.db) as db:
            db.execute("DELETE FROM recordings")
        db.close()
        (self.session / "transcript.txt").write_text("private")
        self.assertEqual(audit(self.root, self.db)["issues"],
                         {"catalog_missing": 1, "transcript_unreadable": 1})
