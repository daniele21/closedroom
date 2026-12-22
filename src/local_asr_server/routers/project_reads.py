"""Project list and selected-project read models, without legacy archive hydration."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query, Request

from local_asr_server.app_services import AppServices, get_services
from local_asr_server.catalog import CatalogStore
from local_asr_server.read_projections import (
    RECORDING_COLUMNS,
    compact_transcriptions_for_recordings,
    placeholders,
)
from local_asr_server.read_job_projections import grouped_jobs
from local_asr_server.routers.helpers import _current_analysis_runs, _exclude_incomplete_preparation_runs
from local_asr_server.structured_notes_projection import expand_analysis_runs

router = APIRouter()
UNASSIGNED = "Senza progetto"


def _project_name(value: str | None) -> str:
    # Preserve the legacy project bucket identity, including historical whitespace.
    return (value or "").strip() or UNASSIGNED


def project_summaries(catalog: CatalogStore) -> dict[str, Any]:
    """Aggregate across all unarchived canonical catalog recordings."""
    summaries: dict[str, dict[str, Any]] = {}
    with catalog.connection() as conn:
        rows = conn.execute(
            """
            SELECT project_name, COUNT(*) AS meeting_count, MAX(created_at) AS latest_meeting_at
            FROM recordings WHERE (archived_at IS NULL OR archived_at = '') GROUP BY project_name
            """
        )
        for row in rows:
            name = _project_name(row["project_name"])
            summary = summaries.setdefault(name, {
                "name": name, "is_unassigned": name == UNASSIGNED,
                "meeting_count": 0, "latest_meeting_at": None,
            })
            summary["meeting_count"] += row["meeting_count"]
            latest = row["latest_meeting_at"]
            if latest and (not summary["latest_meeting_at"] or latest > summary["latest_meeting_at"]):
                summary["latest_meeting_at"] = latest
    return {"items": sorted(summaries.values(), key=lambda item: (item["is_unassigned"], item["name"].lower()))}


def _project_recordings(catalog: CatalogStore, name: str) -> list[dict[str, Any]]:
    """Resolve exact project membership without reading the full recording archive."""
    items: list[dict[str, Any]] = []
    with catalog.connection() as conn:
        matching = [
            row["project_name"]
            for row in conn.execute("SELECT DISTINCT project_name FROM recordings WHERE (archived_at IS NULL OR archived_at = '')")
            if _project_name(row["project_name"]) == name
        ]
        for start in range(0, len(matching), 400):
            batch = matching[start:start + 400]
            rows = conn.execute(
                f"""
                SELECT {RECORDING_COLUMNS}
                FROM recordings
                WHERE (archived_at IS NULL OR archived_at = '') AND project_name IN ({placeholders(batch)})
                """,
                batch,
            )
            items.extend(dict(row) for row in rows)
    return sorted(items, key=lambda item: item["created_at"], reverse=True)


_INSIGHT_TYPES = frozenset({"meeting_brief", "project_update", "action_items", "decisions", "risks_blockers"})


def _compact_run(run: dict[str, Any], *, include_result: bool) -> dict[str, Any]:
    # History descriptors preserve counts, statuses and dates without keeping
    # every generated note and model option in the browser's project cache.
    fields = {"llm_options", "source_ids"}
    if not include_result:
        fields.update({"result", "result_markdown"})
    return {key: value for key, value in run.items() if key not in fields}


def _compact_project_history(runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen_types: set[str] = set()
    compact: list[dict[str, Any]] = []
    for run in sorted(runs, key=lambda item: item.get("created_at") or 0, reverse=True):
        analysis_type = run.get("analysis_type", "")
        selected = (
            run.get("status") == "completed"
            and analysis_type in _INSIGHT_TYPES
            and analysis_type not in seen_types
        )
        if selected:
            seen_types.add(analysis_type)
        compact.append(_compact_run(run, include_result=selected))
    return compact


def _project_overview_items(services: AppServices, recordings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    recording_ids = [recording["id"] for recording in recordings]
    transcriptions = compact_transcriptions_for_recordings(services.catalog, recording_ids)
    recording_runs = services.catalog.list_analysis_runs_grouped("recording_id", recording_ids, limit=50)
    transcription_runs = services.catalog.list_analysis_runs_grouped(
        "transcription_id", [transcription["id"] for transcription in transcriptions.values()], limit=50,
    )
    preparation_jobs = grouped_jobs(
        services.jobs, "recording", recording_ids, job_type="meeting_preparation", limit=50,
    )
    items: list[dict[str, Any]] = []
    for recording in recordings:
        recording_id = recording["id"]
        transcription = transcriptions.get(recording_id)
        runs = list(recording_runs.get(recording_id, []))
        if transcription:
            seen = {run["id"] for run in runs}
            runs.extend(run for run in transcription_runs.get(transcription["id"], []) if run["id"] not in seen)
        jobs = preparation_jobs.get(recording_id, [])
        # Preserve current transcript identity, cancelled preparation exclusion,
        # and structured-notes projection/edit history from legacy /v1/projects.
        current_runs = _exclude_incomplete_preparation_runs(_current_analysis_runs(runs, transcription), jobs)
        # Speaker attribution validity is intentionally a detail-view concern:
        # computing it requires full transcript segments, which this overview
        # never reads. Do not emit an incorrect validity status from previews.
        history = expand_analysis_runs(runs)
        canonical_runs = history if current_runs == runs else expand_analysis_runs(current_runs)
        latest = next((
            run for run in sorted(canonical_runs, key=lambda item: item.get("created_at") or 0, reverse=True)
            if run.get("status") == "completed"
        ), None)
        legacy = transcription.get("analysis") if transcription and not jobs else None
        items.append({
            "recording": recording,
            "transcription": transcription,
            "analysis": _compact_run(latest, include_result=True) if latest else legacy,
            "analysis_runs": _compact_project_history(history),
        })
    return items


def project_overview(services: AppServices, name: str) -> dict[str, Any]:
    name = _project_name(name)
    recordings = _project_recordings(services.catalog, name)
    # Run projection/edit reconciliation can require several historical note
    # documents. Bound transient memory by processing a small group of meetings
    # at a time; the final response retains compact metadata and current insights.
    items: list[dict[str, Any]] = []
    for start in range(0, len(recordings), 32):
        items.extend(_project_overview_items(services, recordings[start:start + 32]))
    return {"project": {"name": name, "is_unassigned": name == UNASSIGNED, "items": items}}


@router.get("/v1/project-summaries")
def list_project_summaries(request: Request) -> dict[str, Any]:
    return project_summaries(get_services(request.app).catalog)


@router.get("/v1/project-overview")
def get_project_overview(
    request: Request,
    name: str = Query(max_length=200),
) -> dict[str, Any]:
    return project_overview(get_services(request.app), name)
