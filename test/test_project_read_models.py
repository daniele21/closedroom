from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from local_asr_server.catalog import CatalogStore
from local_asr_server.jobs import JobStore
from local_asr_server.read_projections import compact_transcriptions_for_recordings
from local_asr_server.routers.helpers import _build_projects
from local_asr_server.routers.project_reads import project_overview, project_summaries, router


class ProjectReadModelTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        path = Path(self.tmp.name) / "closedroom.db"
        self.catalog = CatalogStore(path)
        self.jobs = JobStore(path)
        self.services = SimpleNamespace(catalog=self.catalog, jobs=self.jobs)
        self.recordings: list[dict] = []

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def recording(self, recording_id: str, project: str, created: str, *, archived: str | None = None) -> None:
        recording = {
            "id": recording_id, "project_name": project, "title": f"Meeting {recording_id}",
            "created_at": created, "status": "completed", "archived_at": archived,
            "quality_report": {"large": "Q" * 10000},
        }
        self.recordings.append(recording)
        self.catalog.upsert_recording(recording)

    def transcript(self, recording_id: str, transcript_id: str, timestamp: str, *, merged: str | None = None) -> None:
        self.catalog.upsert_transcription({
            "id": transcript_id, "recording_id": recording_id, "timestamp": timestamp,
            "text": "é" * 20000, "segments": [{"text": "SEGMENTS_SENTINEL" * 10000}],
            "stats": {"time_total_seconds": 75, "huge": "STATS_SENTINEL" * 10000},
            "source_tracks": [{"raw_text": "TRACKS_SENTINEL" * 10000}],
            "analysis": {"tasks": ["old task"]}, "merged_into": merged, "hidden": bool(merged),
        })

    def analysis(self, run_id: str, recording_id: str, transcript_id: str, created: float, *,
                 result: dict, analysis_type: str = "action_items", pipeline_id: str | None = None) -> None:
        self.catalog.create_analysis_run({
            "id": run_id, "recording_id": recording_id, "transcription_id": transcript_id,
            "scope_type": "transcription", "scope_id": transcript_id,
            "analysis_type": analysis_type, "status": "completed",
            "provider": "local", "input_hash": run_id, "prompt_version": "test",
            "created_at": created, "result": result, "pipeline_run_id": pipeline_id,
        })

    def test_source_data_does_not_hydrate_unrelated_projects(self) -> None:
        from local_asr_server.routers import transcriptions
        self.recording("r1", "Alpha", "2026-01-02")
        self.recording("r2", "Other", "2026-01-01")
        self.transcript("r1", "t1", "2026-01-02")
        self.transcript("r2", "t2", "2026-01-01")
        app = FastAPI()
        app.include_router(transcriptions.router)
        with patch.object(transcriptions, "get_services", return_value=self.services), patch.object(
            transcriptions, "_build_projects", side_effect=AssertionError("legacy project hydration"),
        ), patch.object(transcriptions, "load_settings", return_value={}):
            client = TestClient(app)
            response = client.get("/v1/transcription/source-data?compact=true&limit=1")
            self.assertEqual(response.status_code, 200)
            result = response.json()
            self.assertEqual([row["id"] for row in result["recordings"]], ["r1"])
            self.assertEqual(result["projects"][0]["items"][0]["transcription"]["id"], "t1")
            self.assertEqual(result["projects"][1]["items"], [])
            self.assertNotIn("SEGMENTS_SENTINEL", json.dumps(result))
            with patch.object(transcriptions, "project_summaries", side_effect=AssertionError("unexpected project read")):
                settings_only = client.get("/v1/transcription/source-data?compact=true&include_recordings=false")
                self.assertEqual(settings_only.status_code, 200)
                self.assertEqual(settings_only.json()["recordings"], [])
                self.assertEqual(settings_only.json()["projects"], [])
                self.assertIn("settings", settings_only.json())

    def test_summary_and_overview_include_all_unarchived_meetings_and_exact_name(self) -> None:
        for index in range(121):
            self.recording(f"alpha-{index:03d}", "Alpha" if index % 2 else " Alpha ", f"{index:04d}")
        self.recording("other", "Alpha Beta", "120", archived="")
        self.recording("archived", "Alpha", "9999", archived="2026-01-01")
        self.recording("empty", "", "0121")
        self.recording("whitespace", "  ", "0222")
        self.recording("unassigned-name", "Senza progetto", "0321")
        self.recording("special", "A & B + ?", "2026-01-01")

        result = project_summaries(self.catalog)
        by_name = {item["name"]: item for item in result["items"]}
        self.assertEqual(by_name["Alpha"]["meeting_count"], 121)
        self.assertEqual(by_name["Alpha Beta"]["meeting_count"], 1)
        self.assertEqual(by_name["Alpha"]["latest_meeting_at"], "0120")
        self.assertEqual(by_name["Senza progetto"]["meeting_count"], 3)
        self.assertTrue(by_name["Senza progetto"]["is_unassigned"])
        self.assertEqual(result["items"][-1]["name"], "Senza progetto")
        self.assertNotIn("quality_report", json.dumps(result))

        with patch.object(self.catalog, "connection", wraps=self.catalog.connection) as catalog_conn, patch.object(
            self.jobs, "connection", wraps=self.jobs.connection,
        ) as job_conn:
            items = project_overview(self.services, "Alpha")["project"]["items"]
        self.assertEqual(len(items), 121)
        self.assertEqual(items[0]["recording"]["id"], "alpha-120")
        self.assertEqual(items[-1]["recording"]["id"], "alpha-000")
        self.assertNotIn("quality_report", items[0]["recording"])
        self.assertLess(catalog_conn.call_count, 20)
        self.assertLess(job_conn.call_count, 10)
        self.assertEqual(len(project_overview(self.services, "Senza progetto")["project"]["items"]), 3)
        self.assertEqual(project_overview(self.services, "Missing")["project"]["items"], [])

        app = FastAPI()
        app.include_router(router)
        client = TestClient(app)
        with patch("local_asr_server.routers.project_reads.get_services", return_value=self.services):
            self.assertEqual(client.get("/v1/project-summaries").json(), result)
            special = client.get("/v1/project-overview", params={"name": "A & B + ?"})
            self.assertEqual(special.status_code, 200)
            self.assertEqual(special.json()["project"]["items"][0]["recording"]["id"], "special")

    def test_compact_transcription_preserves_latest_merged_and_missing_target(self) -> None:
        self.transcript("canonical", "target", "2026-01-01")
        self.transcript("alias", "old", "2025-01-01")
        self.transcript("alias", "merged", "2026-01-02", merged="target")
        self.transcript("missing-target", "missing", "2026-01-01", merged="deleted")
        ids = ["alias", "canonical", "missing-target", "not-present", "alias"]
        with patch.object(self.catalog, "connection", wraps=self.catalog.connection) as connection:
            projections = compact_transcriptions_for_recordings(self.catalog, ids)
        self.assertEqual(connection.call_count, 1)
        for recording_id, preview in projections.items():
            full = self.catalog.find_transcription_for_recording(recording_id)
            self.assertEqual(preview["id"], full["id"])
            self.assertEqual(preview["analysis"], full["analysis"])
            self.assertEqual(preview["text"], full["text"][:1000])
            self.assertEqual(preview["text_preview"], full["text"][:240])
            self.assertTrue(preview["text_truncated"])
        self.assertNotIn("not-present", projections)
        self.assertEqual(projections["alias"]["id"], "target")
        self.assertEqual(projections["missing-target"]["id"], "missing")
        payload = json.dumps(projections)
        for marker in ("SEGMENTS_SENTINEL", "STATS_SENTINEL", "TRACKS_SENTINEL"):
            self.assertNotIn(marker, payload)

    def test_overview_retains_legacy_insight_selection_and_history_but_not_payloads(self) -> None:
        self.recording("r1", "Alpha", "2026-01-01")
        self.recording("r2", "Other", "2026-01-01")
        self.transcript("r1", "t1", "2026-01-01")
        self.transcript("r2", "t2", "2026-01-01")
        self.analysis("older", "r1", "t1", 1, result={"actions": ["HISTORICAL_SENTINEL" * 10000]})
        expected = {"actions": [{"task": "current task", "owner": "Alex"}]}
        self.analysis("latest", "r1", "t1", 2, result=expected)
        self.analysis("incomplete", "r1", "t1", 3, result={"summary": "cancelled"},
                      analysis_type="meeting_brief", pipeline_id="incomplete-pipeline")
        self.analysis("unrelated", "r2", "t2", 4, result={"summary": "UNRELATED_SENTINEL"})
        self.jobs.create(job_id="prep", job_type="meeting_preparation", scope_type="recording", scope_id="r1")
        self.jobs.update("prep", status="cancelled", result={"pipeline_run_id": "incomplete-pipeline"})

        # Legacy endpoint is intentionally unchanged. The new overview keeps
        # its selected analysis and history identities, plus latest type results.
        legacy_services = SimpleNamespace(
            catalog=self.catalog,
            recordings=SimpleNamespace(list=lambda **_: self.recordings),
            transcriptions=SimpleNamespace(find_for_recordings=self.catalog.find_transcriptions_for_recordings),
            transcription_jobs=SimpleNamespace(list=self.jobs.list_jobs),
        )
        with patch("local_asr_server.routers.helpers.get_services", return_value=legacy_services):
            legacy = next(p for p in _build_projects(SimpleNamespace())["items"] if p["name"] == "Alpha")["items"][0]
        compact = project_overview(self.services, "Alpha")["project"]["items"][0]
        self.assertEqual(legacy["analysis"]["id"], "latest")
        self.assertEqual(compact["analysis"]["id"], legacy["analysis"]["id"])
        self.assertEqual(compact["analysis"]["result"], expected)
        self.assertEqual([run["id"] for run in compact["analysis_runs"]], [run["id"] for run in legacy["analysis_runs"]])
        self.assertEqual(compact["analysis_runs"][0]["result"], legacy["analysis_runs"][0]["result"])
        self.assertEqual(compact["analysis_runs"][1]["result"], expected)
        self.assertNotIn("result", compact["analysis_runs"][2])
        payload = json.dumps(compact)
        for marker in ("HISTORICAL_SENTINEL", "UNRELATED_SENTINEL", "SEGMENTS_SENTINEL", "TRACKS_SENTINEL"):
            self.assertNotIn(marker, payload)
        self.assertLess(len(payload), len(json.dumps(legacy)) / 20)


    def test_structured_note_projection_preserves_current_edit_and_virtual_history(self) -> None:
        from local_asr_server.structured_note_edits import edit_structured_note_item, ensure_editable_structured_notes

        self.recording("r1", "Alpha", "2026-01-01")
        self.transcript("r1", "t1", "2026-01-01")
        result = {
            "schema": {"id": "closedroom.meeting_notes", "version": 2},
            "generated": {
                "summary": {"text": "Release review", "source_refs": [{"segment_id": 0, "start": 0.0}]},
                "actions": [{
                    "text": "Validate release", "owner": "Alex", "status": None,
                    "source_refs": [{"segment_id": 1, "start": 5.0}],
                }],
                "decisions": [],
                "risks": [],
            },
            "markdown": "summary",
        }
        first = ensure_editable_structured_notes(result, run_id="run-1")
        action = first["generated"]["actions"][0]
        first = edit_structured_note_item(
            first, run_id="run-1", item_kind="action", item_id=action["item_id"],
            base_generated_hash=action["generated_hash"], fields={"text": "Validate release readiness"},
            now=10.0,
        )
        self.analysis("run-1", "r1", "t1", 1, result=first, analysis_type="meeting_brief")
        self.analysis("run-2", "r1", "t1", 2, result=result, analysis_type="meeting_brief")
        compact = project_overview(self.services, "Alpha")["project"]["items"][0]
        history = compact["analysis_runs"]
        self.assertEqual(len(history), 8)
        current_action = next(run for run in history if run["id"] == "run-2::action_items")
        previous_action = next(run for run in history if run["id"] == "run-1::action_items")
        self.assertNotIn("result", previous_action)
        self.assertEqual(current_action["result"]["effective"]["actions"][0]["text"], "Validate release readiness")
        self.assertIn("Validate release readiness", current_action["result_markdown"])


if __name__ == "__main__":
    unittest.main()
