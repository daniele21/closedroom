"""Bounded summaries of persisted jobs, omitting heavyweight processing results."""

from __future__ import annotations

from typing import Any

from local_asr_server.jobs.job_store import JobStore


def grouped_jobs(
    store: JobStore,
    scope_type: str,
    scope_ids: list[str],
    *,
    job_type: str | None = None,
    limit: int = 50,
) -> dict[str, list[dict[str, Any]]]:
    """Newest jobs per scope, retaining only payload/result fields needed by list views."""
    ids = list(dict.fromkeys(scope_id for scope_id in scope_ids if scope_id))
    grouped: dict[str, list[dict[str, Any]]] = {}
    limit = max(1, min(limit, 500))
    with store.connection() as conn:
        for start in range(0, len(ids), 400):
            batch = ids[start:start + 400]
            placeholders = ", ".join("?" for _ in batch)
            type_clause = "AND type = ?" if job_type else ""
            params = [scope_type, *batch, *([job_type] if job_type else []), limit]
            rows = conn.execute(
                f"""
                SELECT job.id, type, scope_type, scope_id, status, current_step, progress,
                    progress_detail_json, error, created_at, updated_at, started_at,
                    completed_at, cancel_requested, dedupe_key,
                    CASE WHEN json_valid(payload_json) THEN
                        json_object('recording_id', json_extract(payload_json, '$.recording_id'))
                    END AS payload_json,
                    CASE WHEN json_valid(result_json) THEN
                        json_object('pipeline_run_id', json_extract(result_json, '$.pipeline_run_id'))
                    END AS result_json
                FROM jobs AS job JOIN (
                    SELECT id, ROW_NUMBER() OVER (
                        PARTITION BY scope_id ORDER BY created_at DESC
                    ) AS scope_rank
                    FROM jobs WHERE scope_type = ? AND scope_id IN ({placeholders}) {type_clause}
                ) AS ranked ON ranked.id = job.id WHERE scope_rank <= ?
                ORDER BY scope_id, created_at DESC
                """,
                params,
            )
            for row in rows:
                grouped.setdefault(row["scope_id"], []).append(store._row_to_job(row))
    return grouped


def linked_job_parents(store: JobStore, parent_ids: list[str]) -> dict[str, list[str]]:
    """Only orchestration links, never hydrate a child job merely for its ID."""
    ids = list(dict.fromkeys(parent_ids))
    children: dict[str, list[str]] = {}
    with store.connection() as conn:
        for start in range(0, len(ids), 400):
            batch = ids[start:start + 400]
            placeholders = ", ".join("?" for _ in batch)
            for row in conn.execute(
                f"SELECT parent_job_id, child_job_id FROM job_links "
                f"WHERE parent_job_id IN ({placeholders}) ORDER BY ordinal, created_at",
                batch,
            ):
                children.setdefault(row["parent_job_id"], []).append(row["child_job_id"])
    return children
