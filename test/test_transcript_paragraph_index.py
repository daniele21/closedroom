from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from local_asr_server.catalog import CatalogStore
from local_asr_server import transcript_paragraph_index as paragraphs, transcript_turn_index as turns
from local_asr_server.routers import transcript_paragraphs, transcriptions
from local_asr_server.speaker_labels import apply_speaker_labels


class TranscriptParagraphIndexTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "catalog.db"
        self.catalog = CatalogStore(self.path)
        self.data = {
            "id": "p", "recording_id": "", "timestamp": "2026-01-01",
            "model": "fixture",
            "text": "  Canonical  original\ntext with trailing spaces  ",
            "segments": [
                {"id": i, "start": i, "end": i+1, "provider_speaker": "A" if i < 3000 else "B",
                 "text": f"Turn {i}. Caffè aaa İ."}
                for i in range(3050)
            ],
            "merged_sources": [{"id": "other", "audio_filename": "other.wav"}],
        }
        self.catalog.upsert_transcription(self.data)
        self.legacy_text = apply_speaker_labels(self.catalog.get_transcription("p"))["text"]
        self.rev = turns.transcription_projection(self.catalog, "p")["turn_index"]["revision"]

    def tearDown(self):
        self.temp.cleanup()

    def all_fragments(self):
        initial = paragraphs.page(self.catalog, "p", self.rev, 0)
        items = initial["items"]
        for page in range(1, (initial["total"] + paragraphs.PAGE_SIZE - 1) // paragraphs.PAGE_SIZE):
            items.extend(paragraphs.page(self.catalog, "p", self.rev, page)["items"])
        return items

    def test_lazy_bounded_pages_preserve_exact_logical_paragraphs_and_search(self):
        with self.catalog.connection() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM transcript_paragraph_sets").fetchone()[0], 0)
        fragments = self.all_fragments()
        self.assertGreater(len(fragments), paragraphs.PAGE_SIZE)
        assembled = []
        for fragment in fragments:
            self.assertLessEqual(len(fragment["text"]), paragraphs.FRAGMENT_CHARS)
            self.assertLessEqual(len(fragment["before_text"]), paragraphs.CONTEXT_CHARS)
            self.assertLessEqual(len(fragment["after_text"]), paragraphs.CONTEXT_CHARS)
            if fragment["continuation"]:
                assembled[-1] += fragment["text"]
            else:
                assembled.append(fragment["text"])
        expected = [" ".join(s["text"] for s in self.data["segments"][start:end]) for start, end in ((0, 3000), (3000, 3050))]
        self.assertEqual(assembled, expected)
        boundary = fragments[11]["text"][-14:] + fragments[12]["text"][:14]
        self.assertTrue(fragments[12]["continuation"])
        self.assertTrue(fragments[11]["after_text"].startswith(fragments[12]["text"][:100]))
        for needle in ["aa", "caffÈ", "İ.", "2999. caffè aaa İ. turn 3000.", "20. caffè aaa İ. turn 21.", boundary]:
            term = needle.lower()
            lowered = [text.lower() for text in expected]
            expected_count = sum(sum(text.startswith(term, i) for i in range(len(text))) for text in lowered)
            found = paragraphs.search(self.catalog, "p", self.rev, needle)
            self.assertEqual(found["total"], expected_count, needle)
            self.assertEqual(found["ends"][-1], expected_count)
        self.assertEqual(paragraphs.search(self.catalog, "p", self.rev, boundary)["total"], 1)
        self.assertEqual(paragraphs.search(self.catalog, "p", self.rev, "2999. caffè aaa İ. turn 3000.")["total"], 0)
        self.assertEqual(paragraphs.search(self.catalog, "p", self.rev, "aa")["total"], 6100)
        self.assertEqual(paragraphs.full_text(self.catalog, "p", self.rev)["text"], self.legacy_text)
        with patch.object(paragraphs, "_build", side_effect=AssertionError("warm rebuild")), patch.object(turns, "_build", side_effect=AssertionError("turn rebuild")), patch.object(self.catalog, "get_transcription", side_effect=AssertionError("full read")):
            self.assertEqual(paragraphs.page(self.catalog, "p", self.rev, 1)["page"], 1)
            self.assertEqual(paragraphs.search(self.catalog, "p", self.rev, "TUrN")["total"], 3050)
            self.assertEqual(paragraphs.full_text(self.catalog, "p", self.rev)["text"], self.legacy_text)

    def test_concurrent_first_reads_and_old_writer_invalidation(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            pages = list(pool.map(lambda number: paragraphs.page(self.catalog, "p", self.rev, number), (0, 1)))
        self.assertEqual([p["page"] for p in pages], [0, 1])
        with self.assertRaises(RuntimeError):
            with self.catalog.connection() as conn:
                conn.execute("UPDATE transcriptions SET text='temporary' WHERE id='p'")
                raise RuntimeError("roll back")
        self.assertEqual(paragraphs.full_text(self.catalog, "p", self.rev)["text"], self.legacy_text)
        with sqlite3.connect(self.path) as conn:  # no foreign key pragma (old external writer)
            conn.execute("UPDATE transcriptions SET segments=? WHERE id='p'", (json.dumps(self.data["segments"][:2]),))
        with self.catalog.connection() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM transcript_paragraph_sets").fetchone()[0], 0)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM transcript_paragraphs").fetchone()[0], 0)
        with patch.object(paragraphs, "_build", side_effect=AssertionError("stale rebuild")):
            with self.assertRaises(turns.TurnRevisionConflict):
                paragraphs.page(self.catalog, "p", self.rev, 0)
        new = turns.transcription_projection(self.catalog, "p")["turn_index"]["revision"]
        self.assertNotEqual(new, self.rev)
        self.assertEqual(paragraphs.page(self.catalog, "p", new, 0)["total"], 1)
        with sqlite3.connect(self.path) as conn:
            conn.execute("DELETE FROM transcriptions WHERE id='p'")
        with self.catalog.connection() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM transcript_paragraphs").fetchone()[0], 0)

    def test_endpoints_limits_legacy_full_and_explicit_copy(self):
        app = FastAPI()
        app.include_router(transcript_paragraphs.router)
        app.include_router(transcriptions.router)
        services = SimpleNamespace(catalog=self.catalog, transcriptions=SimpleNamespace(
            get=lambda id: apply_speaker_labels(self.catalog.get_transcription(id)),
        ))
        with patch.object(transcript_paragraphs, "get_services", return_value=services), patch.object(
            transcriptions, "get_services", return_value=services,
        ), TestClient(app) as client:
            base = "/v1/transcriptions/p"
            legacy = client.get(base).json()
            self.assertEqual(len(legacy["segments"]), 3050)
            self.assertEqual(legacy["text"], self.legacy_text)
            compact = client.get(base, headers={"X-ClosedRoom-Turn-Index": "1"}).json()
            self.assertNotIn("segments", compact)
            self.assertEqual(compact["merged_sources"], self.data["merged_sources"])
            self.assertEqual(client.get(base + f"/paragraphs?revision={self.rev}&page=0").status_code, 200)
            self.assertEqual(client.get(base + f"/paragraphs?revision={self.rev}&page=10000").status_code, 422)
            self.assertEqual(client.get(base + "/paragraphs?revision=old&page=0").status_code, 409)
            self.assertEqual(client.post(base + "/paragraphs/search", json={"revision": self.rev, "query": "x"*513}).status_code, 422)
            self.assertEqual(client.get(base + f"/text?revision={self.rev}").json()["text"], self.legacy_text)
            self.catalog.upsert_transcription({"id":"raw", "timestamp":"2026", "text":"  raw\n" * 1000, "segments":[]})
            raw = client.get("/v1/transcriptions/raw", headers={"X-ClosedRoom-Turn-Index": "1"}).json()
            self.assertEqual(raw["text"], "  raw\n" * 1000)
            self.assertEqual(raw["turn_index"]["segment_count"], 0)
            self.assertEqual(client.get("/v1/transcriptions/raw/text", params={"revision": raw["turn_index"]["revision"]}).json()["text"], "  raw\n" * 1000)
            # Timed reviewed imports may intentionally preserve the original
            # text, and owned mic tracks may have a different resolved label.
            for ident, stats, tracks in (
                ("reviewed", {"review_preserve_canonical_text": True}, []),
                ("owned-mic", {}, [{"id":"mic", "source":"mic", "label":"Mic"}]),
            ):
                self.catalog.upsert_transcription({
                    "id": ident, "timestamp":"2026", "text":"  exact\n whitespace  ",
                    "segments":[{"id":0,"start":1,"end":2,"text":" one ","provider_speaker":"mic:S1","track_id":"mic"}],
                    "stats":stats, "source_tracks":tracks,
                })
                base = "/v1/transcriptions/" + ident
                legacy = client.get(base).json()["text"]
                compact = client.get(base, headers={"X-ClosedRoom-Turn-Index":"1"}).json()
                copied = client.get(base + "/text", params={"revision":compact["turn_index"]["revision"]})
                self.assertEqual(copied.json()["text"], legacy)
                if ident == "reviewed":
                    self.assertEqual(legacy, "  exact\n whitespace  ")


if __name__ == "__main__":
    unittest.main()
