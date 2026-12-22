from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from local_asr_server.app_services import get_services
from local_asr_server.catalog_search import CatalogMeetingSearch
from local_asr_server.server import create_app
from support import deterministic_settings


class MeetingArchiveSearchApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        root = Path(self.temp_dir.name)
        self.settings_patcher = patch("local_asr_server.transcriptions.load_settings")
        self.mock_load_settings = self.settings_patcher.start()
        self.mock_load_settings.return_value = deterministic_settings(
            root,
            recordings_dir=self.temp_dir.name,
        )
        self.app = create_app(
            default_model="test-model",
            recordings_dir=root,
            enable_auth=False,
        )
        self.client = TestClient(self.app)

    def tearDown(self) -> None:
        self.client.close()
        self.settings_patcher.stop()
        self.temp_dir.cleanup()

    def _create(self, title: str, project: str = "") -> str:
        response = self.client.post(
            "/v1/recordings",
            json={
                "title": title,
                "project_name": project,
                "mime_type": "audio/webm",
                "capture_mode": "mic_only",
            },
        )
        self.assertEqual(response.status_code, 201)
        return str(response.json()["id"])

    def test_search_finds_meeting_outside_recent_preview_and_returns_page_contract(self) -> None:
        target_id = self._create("Archive needle zephyr", "Atlas")
        for index in range(105):
            self._create(f"Recent meeting {index:03d}", "Orion")

        response = self.client.get(
            "/v1/meetings",
            params={"q": "zephyr", "page": 1, "limit": 10},
        )

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual([item["id"] for item in data["items"]], [target_id])
        self.assertEqual(data["total"], 1)
        self.assertEqual(data["page"], 1)
        self.assertEqual(data["limit"], 10)
        self.assertFalse(data["has_more"])

    def test_blank_query_pages_complete_archive_and_composes_project_filter(self) -> None:
        for index in range(63):
            self._create(
                f"Paged meeting {index:03d}",
                "Atlas" if index % 2 else "Orion",
            )

        first = self.client.get(
            "/v1/meetings",
            params={"q": "", "page": 1, "limit": 20, "project_name": "Atlas"},
        )
        second = self.client.get(
            "/v1/meetings",
            params={"q": "", "page": 2, "limit": 20, "project_name": "Atlas"},
        )

        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        first_data = first.json()
        second_data = second.json()
        self.assertEqual(first_data["total"], 31)
        self.assertEqual(len(first_data["items"]), 20)
        self.assertEqual(len(second_data["items"]), 11)
        self.assertTrue(first_data["has_more"])
        self.assertFalse(second_data["has_more"])
        self.assertTrue(
            set(item["id"] for item in first_data["items"]).isdisjoint(
                item["id"] for item in second_data["items"]
            )
        )

    def test_existing_recent_meetings_call_remains_backward_compatible(self) -> None:
        self._create("Compatibility meeting")

        response = self.client.get("/v1/meetings", params={"limit": 50})

        self.assertEqual(response.status_code, 200)
        self.assertIn("items", response.json())
        self.assertNotIn("page", response.json())

    def test_summary_reads_catalog_without_loading_transcript_or_recording_files(self) -> None:
        recording_id = self._create("Large meeting", "Atlas")
        services = get_services(self.app)
        services.catalog.upsert_transcription({
            "id": "transcript-large",
            "recording_id": recording_id,
            "timestamp": "2026-01-01T12:00:00+00:00",
            "text": "a" * 2500 + " searchable-needle",
            "segments": [{"id": 0, "text": "private full transcript"}] * 1000,
            "source_tracks": [{"raw_text": "private raw tracks"}],
            "stats": {"segment_count": 1000, "speaker_review": {"notes": "private details"}},
        })
        services.jobs.create(
            job_id="parent", job_type="meeting_preparation", scope_type="recording",
            scope_id=recording_id,
        )
        services.jobs.create(
            job_id="child", job_type="analysis", scope_type="transcription",
            scope_id="transcript-large", payload={"recording_id": recording_id, "large": "x" * 10000},
        )
        services.jobs.link_child("parent", "child", stage="notes")
        services.jobs.update("parent", status="cancelled", result={"pipeline_run_id": "partial"})
        services.jobs.update("child", status="completed", result={"output": "x" * 10000})
        services.catalog.create_analysis_run({
            "id": "partial-run", "recording_id": recording_id, "transcription_id": "transcript-large",
            "scope_type": "transcription", "scope_id": "transcript-large",
            "provider": "local", "input_hash": "digest", "status": "completed",
            "analysis_type": "meeting_brief", "pipeline_run_id": "partial", "created_at": 1.0,
            "result_markdown": "Partial notes",
        })
        legacy = self.client.get("/v1/meetings").json()["items"][0]
        with (
            patch.object(services.recordings, "list", side_effect=AssertionError("filesystem scan")),
            patch.object(services.recordings, "get", side_effect=AssertionError("filesystem read")),
            patch.object(services.transcriptions, "find_for_recording", side_effect=AssertionError("full transcript")),
            patch.object(services.catalog, "row_to_transcription", side_effect=AssertionError("full transcript")),
        ):
            response = self.client.get("/v1/meeting-summaries")
            with patch.object(services.catalog, "list_analysis_runs_grouped", side_effect=AssertionError("analysis history")):
                search = self.client.get("/v1/meeting-summaries", params={"q": "searchable needle"})
        self.assertEqual(response.status_code, 200)
        card = response.json()["items"][0]
        self.assertEqual(card["id"], recording_id)
        self.assertEqual(card["status"], legacy["status"])
        self.assertEqual(card["latest_analysis"], legacy["latest_analysis"])
        self.assertEqual(card["jobs"], legacy["jobs"])
        self.assertEqual(card["analysis_runs"], legacy["analysis_runs"])
        self.assertEqual(card["recording"]["title"], "Large meeting")
        self.assertEqual(len(card["transcription"]["text"]), 1000)
        self.assertEqual(len(card["transcription"]["text_preview"]), 240)
        self.assertTrue(card["transcription"]["text_truncated"])
        self.assertNotIn("segments", card["transcription"])
        self.assertNotIn("source_tracks", card["transcription"])
        self.assertNotIn("speaker_review", card["transcription"]["stats"])
        self.assertEqual(search.status_code, 200)
        self.assertEqual(search.json()["total"], 1)
        item = search.json()["items"][0]
        self.assertEqual(item["id"], recording_id)
        self.assertEqual(item["recording"]["title"], "Large meeting")
        self.assertNotIn("transcription", item)
        self.assertNotIn("analysis_runs", item)
        self.assertNotIn("jobs", item)

    def test_summary_search_preserves_archive_filter_and_pagination(self) -> None:
        first_id = self._create("Summary archive first", "Atlas")
        second_id = self._create("Summary archive second", "Atlas")
        self.assertEqual(self.client.post(f"/v1/recordings/{first_id}/stop").status_code, 202)
        self.assertEqual(self.client.post(f"/v1/meetings/{first_id}/archive").status_code, 200)
        with patch.object(CatalogMeetingSearch, "_refresh_dirty", side_effect=AssertionError("eager FTS refresh")):
            blank = self.client.get("/v1/meeting-summaries", params={"q": ""})
        self.assertEqual(blank.status_code, 200)
        self.assertEqual([item["id"] for item in blank.json()["items"]], [second_id])
        for archived, expected_id in ((True, first_id), (False, second_id)):
            params = {"q": "Summary archive", "archived": archived, "limit": 1, "project_name": "Atlas"}
            current = self.client.get("/v1/meeting-summaries", params=params)
            legacy = self.client.get("/v1/meetings", params=params)
            self.assertEqual(current.status_code, 200)
            result = current.json()
            self.assertEqual([item["id"] for item in result["items"]], [expected_id])
            for key in ("total", "page", "limit", "has_more"):
                self.assertEqual(result[key], legacy.json()[key])
        self.assertEqual(
            [item["id"] for item in self.client.get("/v1/meeting-summaries").json()["items"]],
            [second_id],
        )


if __name__ == "__main__":
    unittest.main()
