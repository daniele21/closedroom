"""Catalog-backed meeting list projections; details remain independently loaded."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request

from local_asr_server.app_services import AppServices, get_services
from local_asr_server.catalog_search import CatalogMeetingSearch, MeetingSearchUnavailable
from local_asr_server.read_projections import compact_recordings, compact_transcriptions_for_recordings
from local_asr_server.read_job_projections import grouped_jobs, linked_job_parents
from local_asr_server.routers.helpers import (
    _compact_analysis_run,
    _compact_job,
    _current_analysis_runs,
    _exclude_incomplete_preparation_runs,
    _meeting_status,
)
from local_asr_server.structured_notes_projection import expand_analysis_runs


router = APIRouter()


def build_meeting_summaries(services: AppServices, recording_ids: list[str]) -> list[dict[str, Any]]:
    """Build cards from bounded batched catalog projections, not full transcript documents.

    The legacy/detail routes own the full read model, including speaker-source
    provenance checks which require all segments. No card consumes that expensive
    decoration; it is loaded when the user opens a meeting.
    """
    recordings = compact_recordings(services.catalog, recording_ids)
    ids = [recording_id for recording_id in recording_ids if recording_id in recordings]
    transcriptions = compact_transcriptions_for_recordings(services.catalog, ids)
    transcript_ids = list(dict.fromkeys(transcription["id"] for transcription in transcriptions.values()))
    recording_runs = services.catalog.list_analysis_runs_grouped("recording_id", ids, limit=200)
    transcript_runs = services.catalog.list_analysis_runs_grouped("transcription_id", transcript_ids, limit=200)
    recording_jobs = grouped_jobs(services.jobs, "recording", ids)
    transcript_jobs = grouped_jobs(services.jobs, "transcription", transcript_ids)
    preparation_ids = [
        job["id"]
        for group in (recording_jobs, transcript_jobs)
        for jobs in group.values()
        for job in jobs
        if job.get("type") == "meeting_preparation"
    ]
    linked_children = linked_job_parents(services.jobs, preparation_ids)
    items = []
    for recording_id in ids:
        recording = recordings[recording_id]
        transcription = transcriptions.get(recording_id)
        transcription_id = transcription["id"] if transcription else None
        runs = list(recording_runs.get(recording_id, []))
        existing = {run["id"] for run in runs}
        runs.extend(run for run in transcript_runs.get(transcription_id, []) if run["id"] not in existing)
        raw_jobs = [*recording_jobs.get(recording_id, []), *transcript_jobs.get(transcription_id, [])]
        parent_ids = {
            child_id: parent["id"]
            for parent in raw_jobs
            if parent.get("type") == "meeting_preparation"
            for child_id in linked_children.get(parent["id"], [])
        }
        # The persisted job list is also the source of TranscriptionJobManager.list().
        related_jobs = [
            {**services.transcription_jobs._stored_public(job), "parent_job_id": parent_ids.get(job["id"])}
            for job in raw_jobs
        ]
        canonical_runs = _exclude_incomplete_preparation_runs(
            _current_analysis_runs(runs, transcription), related_jobs
        )
        jobs = [
            _compact_job(job)
            for job in sorted(
                {job["id"]: job for job in related_jobs}.values(),
                key=lambda item: item.get("created_at") or 0,
                reverse=True,
            )
        ]
        latest_by_type: dict[str, dict[str, Any]] = {}
        for run in sorted(expand_analysis_runs(canonical_runs), key=lambda item: item.get("created_at") or 0, reverse=True):
            analysis_type = run.get("analysis_type") or "meeting_brief"
            if analysis_type not in latest_by_type and run.get("status") == "completed":
                latest_by_type[analysis_type] = _compact_analysis_run(run)
        public_runs = sorted(expand_analysis_runs(runs), key=lambda item: item.get("created_at") or 0, reverse=True)
        items.append({
            "id": recording_id,
            "recording": recording,
            "transcription": transcription,
            "analysis_runs": [_compact_analysis_run(run) for run in public_runs],
            "latest_analysis": latest_by_type,
            "jobs": jobs,
            "status": _meeting_status(recording, transcription, canonical_runs),
            "project_name": recording.get("project_name") or "",
            "created_at": recording.get("created_at"),
            "updated_at": recording.get("completed_at") or recording.get("stopped_at") or recording.get("created_at"),
        })
    return items


@router.get("/v1/meeting-summaries")
def list_meeting_summaries(
    request: Request,
    limit: int = Query(default=50, ge=1, le=200),
    page: int = Query(default=1, ge=1),
    q: str | None = Query(default=None, max_length=512),
    project_name: str | None = Query(default=None, max_length=200),
    archived: bool = False,
):
    services = get_services(request.app)
    if q is None and page == 1 and project_name is None and not archived:
        with services.catalog.connection() as conn:
            rows = conn.execute(
                "SELECT id FROM recordings WHERE archived_at IS NULL OR archived_at = '' "
                "ORDER BY created_at DESC, id DESC LIMIT ?",
                [limit],
            ).fetchall()
        return {"items": build_meeting_summaries(services, [row["id"] for row in rows])}
    try:
        result = CatalogMeetingSearch(services.catalog).search(
            query=q or "", page=page, limit=min(limit, 50),
            project_name=project_name, archived=archived, refresh_on_blank=False,
        )
    except MeetingSearchUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    # Search results need only row metadata. The FTS index owns matching full
    # transcript content; a search response must not hydrate those documents,
    # analysis history, or jobs to render the archive list.
    recordings = compact_recordings(services.catalog, result.recording_ids)
    items = [
        {
            "id": recording_id,
            "recording": {
                "title": recordings[recording_id]["title"],
                "archived_at": recordings[recording_id]["archived_at"],
            },
            "project_name": recordings[recording_id]["project_name"] or "",
            "created_at": recordings[recording_id]["created_at"],
        }
        for recording_id in result.recording_ids
        if recording_id in recordings
    ]
    return {
        "items": items,
        "total": result.total,
        "page": result.page,
        "limit": result.limit,
        "has_more": result.has_more,
    }
