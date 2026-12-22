from __future__ import annotations

import json
import hashlib
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from local_asr_server.catalog import CatalogStore
from local_asr_server import transcript_turn_index as index
from local_asr_server.analysis_source_provenance import speaker_attribution_digest
from local_asr_server.speaker_labels import apply_speaker_labels
from local_asr_server.transcription_diarization_review import fingerprint
from local_asr_server.routers import transcript_turns, transcriptions


class TranscriptTurnIndexTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "catalog.db"
        self.catalog = CatalogStore(self.path)
        self.data = {
            "id": "t", "recording_id": "r", "timestamp": "2026-01-01",
            "text": "canonical original text", "stats": {"speaker_review": {
                "names": {"system:S1": "Ada"}, "segment_assignments": {"26": "system:S1"}}},
            "source_tracks": [{"id": "system", "label": "Computer"}],
            "segments": [
                {"id": i, "start": i*2, "end": i*2+1, "text": f"Caffè test test {i}.",
                 "provider_speaker": f"system:S{1+i%2}", "speaker_label": "Computer",
                 "words": [{"word": "Caffè", "start": i*2, "end": i*2+.2}]}
                for i in range(77)
            ],
        }
        # A long overlapping segment crosses the second page's start.
        self.data["segments"][23]["end"] = 58
        self.catalog.upsert_transcription(self.data)
        self.app = FastAPI()
        self.app.include_router(transcript_turns.router)
        self.app.include_router(transcriptions.router)
        self.services = SimpleNamespace(catalog=self.catalog)
        self.client = TestClient(self.app)

    def tearDown(self):
        self.temp.cleanup()

    def projection(self):
        return index.transcription_projection(self.catalog, "t")

    def test_exact_pages_and_global_speaker_resolution_without_hydrating_legacy_after_index(self):
        original = self.catalog.get_transcription("t")
        full = apply_speaker_labels(self.catalog.get_transcription("t"))
        info = self.projection()["turn_index"]
        self.assertEqual(info["segment_count"], 77)
        self.assertEqual(info["fingerprint"], fingerprint(full))
        self.assertEqual(info["speaker_attribution_sha256"], speaker_attribution_digest(original))
        self.assertEqual(info["source_track_labels"], ["Computer"])
        # Steady-state pages and search must not invoke the full-row decoder.
        with patch.object(index, "_build", side_effect=AssertionError("unexpected rebuild")), patch.object(
            self.catalog, "get_transcription", side_effect=AssertionError("full transcript read"),
        ):
            actual = []
            for n in range(4):
                result = index.page(self.catalog, "t", info["revision"], n)
                self.assertLessEqual(len(result["items"]), 25)
                actual.extend(result["items"])
            self.assertEqual(actual, full["segments"])
            self.assertEqual(index.search(self.catalog, "t", info["revision"], "TEST")["ends"], [50, 100, 150, 154])
            self.assertEqual(index.search(self.catalog, "t", info["revision"], "CAFFÈ")["total"], 77)
            self.assertEqual(index.search(self.catalog, "t", info["revision"], "test.")["total"], 0)
        self.assertEqual(self.catalog.get_transcription("t"), original)

    def test_timeline_marker_overlap_gap_and_context(self):
        info = self.projection()["turn_index"]
        rev = info["revision"]
        locations = index.locate(self.catalog, "t", rev, [50.5, 59.5, 200, 1.5], True)["items"]
        self.assertEqual(locations[0], {"page": 1, "segment_id": 25, "anchored": True})
        self.assertEqual(locations[1], {"page": 1, "segment_id": 29, "anchored": False})
        self.assertEqual(locations[2], {"page": 3, "segment_id": 76, "anchored": False})
        self.assertEqual(locations[3], {"page": 0, "segment_id": 0, "anchored": False})
        self.assertEqual(index.locate(self.catalog, "t", rev, [1.5], False)["items"][0]["segment_id"], 1)
        contexts = index.contexts(self.catalog, "t", rev, [120.5, 200, 999])["items"]
        self.assertIn("Caffè test test 60.", contexts[0]["excerpt"])
        self.assertIn("Caffè test test 76.", contexts[1]["excerpt"])
        self.assertEqual(contexts[2]["excerpt"], "")

    def test_exact_unicode_search_embeds_only_bounded_first_and_last_snapshot_pages(self):
        examples = ["İstanbul straße Σς Caffè \u0000caffè", "aaaaa", "Caffè"]
        self.data["segments"][26]["text"] = examples[0]
        self.data["segments"][40]["text"] = examples[1]
        self.data["segments"][66]["text"] = examples[2]
        self.catalog.upsert_transcription(self.data)
        info = self.projection()["turn_index"]
        rev = info["revision"]
        terms = ["İ", "STRAßE", "Σ", "CAFFÈ", "\u0000caffè", "aa", "absent", " "]
        full = apply_speaker_labels(self.catalog.get_transcription("t"))["segments"]
        for term in terms:
            with self.subTest(term=term):
                counts = [0] * 4
                first = last = None
                if term.strip():
                    for ordinal, segment in enumerate(full):
                        hits = segment["text"].lower().count(term.lower())
                        counts[ordinal // 25] += hits
                        if hits:
                            if first is None:
                                first = ordinal // 25
                            last = ordinal // 25
                expected_pages = [] if first is None else list(dict.fromkeys([first, last]))
                with patch.object(index.json, "loads", wraps=json.loads) as decode:
                    result = index.search(self.catalog, "t", rev, term, include_pages=True)
                    # The revision descriptor plus at most two 25-turn pages
                    # are decoded. Search never hydrates the other segments.
                    self.assertLessEqual(decode.call_count, 1 + 2 * index.PAGE_SIZE)
                self.assertEqual(result["ends"], [sum(counts[:i+1]) for i in range(len(counts))])
                self.assertEqual(result["total"], sum(counts))
                self.assertEqual([p["page"] for p in result["pages"]], expected_pages)
                for page in result["pages"]:
                    self.assertEqual(page, index.page(self.catalog, "t", rev, page["page"]))
                self.assertNotIn("pages", index.search(self.catalog, "t", rev, term))

    def test_optional_search_pages_do_not_decode_oversized_turns(self):
        self.data["segments"][0]["text"] += " " + "X" * index.MAX_EMBED_PAGE_BYTES
        self.catalog.upsert_transcription(self.data)
        rev = self.projection()["turn_index"]["revision"]
        result = index.search(self.catalog, "t", rev, "test", include_pages=True)
        self.assertEqual(result["total"], 154)
        self.assertEqual([p["page"] for p in result["pages"]], [3])
        # A visible page can still be fetched explicitly; only the additional
        # warming payload is optional.
        self.assertIn("XXXX", index.page(self.catalog, "t", rev, 0)["items"][0]["text"])

    def test_compact_source_track_descriptors_on_new_and_previous_revisions(self):
        self.data["source_tracks"] = [
            {"id": "system", "source": "system", "label": "Computer",
             "raw_text": "TRACK_SECRET" * 1000, "raw_segments": [{"text": "PRIVATE"}]},
            {"id": "mic", "source": "mic", "label": "Tu"},
        ]
        self.catalog.upsert_transcription(self.data)
        projection = self.projection()
        expected = [{"id": "system", "source": "system", "label": "Computer"},
                    {"id": "mic", "source": "mic", "label": "Tu"}]
        self.assertEqual(projection["source_tracks"], expected)
        self.assertNotIn("TRACK_SECRET", json.dumps(projection))
        old = projection["turn_index"]["revision"]
        # Simulate the last shipped read-index shape on reopening. Its pages
        # and revision remain usable; no full canonical rewrite is required.
        with self.catalog.connection() as conn:
            conn.execute("DROP INDEX idx_turns_search")
            conn.execute("UPDATE transcript_turn_sets SET info_json=json_remove(info_json,'$.source_track_descriptors')")
        reopened = CatalogStore(self.path)
        with patch.object(index, "_build", side_effect=AssertionError("unexpected rebuild")):
            projection = index.transcription_projection(reopened, "t")
            self.assertEqual(projection["source_tracks"], expected)
            self.assertEqual(projection["turn_index"]["revision"], old)
            self.assertEqual(index.page(reopened, "t", old, 0)["items"][0]["id"], 0)
        with reopened.connection() as conn:
            self.assertIn("idx_turns_search", {r["name"] for r in conn.execute("PRAGMA index_list(transcript_turns)")})

    def test_streamed_fingerprint_matches_legacy_json_and_failed_build_rolls_back(self):
        material = apply_speaker_labels(self.catalog.get_transcription("t"))
        material["analysis"] = {"b": [None, "Straße", 2.0], "a": True}
        expected = hashlib.sha256(json.dumps(material, sort_keys=True, ensure_ascii=False,
                                            separators=(",", ":")).encode("utf-8")).hexdigest()
        received = []
        self.assertEqual(fingerprint(material, consume_segment_json=lambda ordinal, raw:
                                     received.append((ordinal, json.loads(raw)))), expected)
        self.assertEqual(received, list(enumerate(material["segments"])))
        self.assertEqual(fingerprint(material), expected)

        def partial_fingerprint(snapshot, consume_segment_json):
            for i, segment in enumerate(snapshot["segments"][:2]):
                consume_segment_json(i, json.dumps(segment))
            raise RuntimeError("interrupted during index rebuild")

        with patch.object(index, "_BUILD_BATCH_SIZE", 2), patch.object(index, "fingerprint", partial_fingerprint):
            with self.assertRaises(RuntimeError):
                self.projection()
        with self.catalog.connection() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM transcript_turn_sets").fetchone()[0], 0)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM transcript_turns").fetchone()[0], 0)
        self.assertEqual(self.projection()["turn_index"]["segment_count"], 77)

    def test_transactional_invalidation_rollback_direct_delete_and_legacy_database(self):
        old = self.projection()["turn_index"]["revision"]
        # A raw write (including a previous app version) cannot leave a valid stale read index.
        with self.assertRaises(RuntimeError):
            with self.catalog.connection() as conn:
                conn.execute("UPDATE transcriptions SET text='temporary' WHERE id='t'")
                raise RuntimeError("roll back")
        self.assertEqual(self.projection()["turn_index"]["revision"], old)
        with self.catalog.connection() as conn:
            conn.execute("UPDATE transcriptions SET segments=? WHERE id='t'",
                         (json.dumps(self.data["segments"][:2]),))
        with patch.object(index, "_build", side_effect=AssertionError("stale read must not rebuild")):
            with self.assertRaises(index.TurnRevisionConflict):
                index.page(self.catalog, "t", old, 0)
        new = self.projection()["turn_index"]
        self.assertNotEqual(old, new["revision"])
        self.assertEqual(new["segment_count"], 2)
        reopened = CatalogStore(self.path)
        self.assertEqual(index.transcription_projection(reopened, "t")["turn_index"]["revision"], new["revision"])
        with sqlite3.connect(self.path) as conn:  # even a connection not enabling FKs
            conn.execute("DELETE FROM transcriptions WHERE id='t'")
        with self.catalog.connection() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM transcript_turn_sets").fetchone()[0], 0)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM transcript_turns").fetchone()[0], 0)

    def test_upgrade_legacy_catalog_and_reopen(self):
        with self.catalog.connection() as conn:
            conn.execute("DROP TRIGGER transcript_turn_index_update")
            conn.execute("DROP TRIGGER transcript_turn_index_delete")
            conn.execute("DROP TABLE transcript_turns")
            conn.execute("DROP TABLE transcript_turn_sets")
        expected = self.catalog.get_transcription("t")
        reopened = CatalogStore(self.path)
        self.assertEqual(reopened.get_transcription("t"), expected)
        info = index.transcription_projection(reopened, "t")["turn_index"]
        self.assertEqual(info["segment_count"], 77)
        self.assertEqual(index.page(reopened, "t", info["revision"], 0)["items"],
                         apply_speaker_labels(reopened.get_transcription("t"))["segments"][:25])

    def test_api_limits_and_text_only_merge_projection(self):
        self.catalog.upsert_transcription({"id":"plain","recording_id":"rp","timestamp":"2026","text":"Full plain text "*100,"segments":[]})
        self.catalog.update_transcription_flags("t", hidden=True, merged_into="plain")
        plain = index.transcription_projection(self.catalog, recording_id="r")
        self.assertEqual(plain["id"], "plain")
        self.assertEqual(plain["turn_index"]["segment_count"], 0)
        self.assertEqual(plain["text"], "Full plain text "*100)
        info = self.projection()["turn_index"]
        rev = info["revision"]
        with patch.object(transcript_turns, "get_services", return_value=self.services), patch.object(
            transcriptions, "get_services", return_value=self.services,
        ):
            response = self.client.get(f"/v1/transcriptions/t/turns?revision={rev}&page=0")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(len(response.json()["items"]), 25)
            self.assertEqual(self.client.get(f"/v1/transcriptions/t/turns?revision={rev}&page=100").status_code, 422)
            self.assertEqual(self.client.post("/v1/transcriptions/t/turns/search", json={"revision": rev, "query": "test"}).json()["total"], 154)
            search = self.client.post("/v1/transcriptions/t/turns/search",
                                      json={"revision": rev, "query": "test", "include_pages": True}).json()
            self.assertEqual([page["page"] for page in search["pages"]], [0, 3])
            self.assertEqual(self.client.post("/v1/transcriptions/t/turns/locate", json={"revision":rev,"timestamps":[0]*257}).status_code, 422)
            self.assertEqual(self.client.get("/v1/transcriptions/t/turns?revision=old&page=0").status_code, 409)
            result = self.client.get("/v1/transcriptions?compact=true&limit=1").json()
            self.assertEqual(result["items"][0]["id"], "plain")
            self.assertNotIn("segments", result["items"][0])
            self.assertNotIn("text", result["items"][0])


if __name__ == "__main__":
    unittest.main()
