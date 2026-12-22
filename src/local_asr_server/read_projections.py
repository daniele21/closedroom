"""Small catalog read models: keep archive/transcript payloads in SQLite until needed."""
from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from local_asr_server.catalog import CatalogStore, _json_load

# Stay comfortably below the historic SQLite variable limit.
_BATCH_SIZE = 400
RECORDING_COLUMNS = """
    id, title, project_name, status, created_at, stopped_at, completed_at,
    mime_type, audio_file, bytes_written, archived_at, model, language, error,
    capture_backend, capture_mode, capture_status, primary_track_id, chunk_count
"""
# SQL selects text previews only from the latest rows, not their segments,
# provider tracks, or the large histories of older transcriptions.
_TRANSCRIPTION_COLUMNS = """
    t.id, t.timestamp, t.audio_filename, t.recording_id, t.model, t.language,
    substr(t.text, 1, 1000) AS text, length(t.text) AS text_length,
    t.analysis, t.asr_provider, t.backend, t.hidden, t.merged_into, t.merged_sources,
    CASE WHEN json_valid(t.stats) THEN json_extract(t.stats, '$.outcome_status') END AS outcome_status,
    CASE WHEN json_valid(t.stats) THEN json_extract(t.stats, '$.duration') END AS duration,
    CASE WHEN json_valid(t.stats) THEN json_extract(t.stats, '$.time_total_seconds') END AS time_total_seconds,
    CASE WHEN json_valid(t.stats) THEN json_extract(t.stats, '$.segment_count') END AS segment_count,
    CASE WHEN json_valid(t.stats) THEN json_extract(t.stats, '$.track_count') END AS track_count
"""


def id_batches(ids: list[str]) -> Iterator[list[str]]:
    unique = list(dict.fromkeys(item for item in ids if item))
    for start in range(0, len(unique), _BATCH_SIZE):
        yield unique[start:start + _BATCH_SIZE]


def placeholders(batch: list[str]) -> str:
    return ", ".join("?" for _ in batch)


def compact_recordings(
    catalog: CatalogStore, recording_ids: list[str],
) -> dict[str, dict[str, Any]]:
    """Read only fields useful to workspace list cards by ID; order is caller-owned."""
    items: dict[str, dict[str, Any]] = {}
    if not recording_ids:
        return items
    with catalog.connection() as conn:
        for batch in id_batches(recording_ids):
            rows = conn.execute(
                f"SELECT {RECORDING_COLUMNS} FROM recordings WHERE id IN ({placeholders(batch)})",
                batch,
            )
            items.update((row["id"], dict(row)) for row in rows)
    return items


def _transcription_preview(row: Any) -> dict[str, Any]:
    item = dict(row)
    item.pop("requested_recording_id", None)
    item["text"] = item["text"] or ""
    item["text_preview"] = item["text"][:240]
    item["text_truncated"] = (item.pop("text_length") or 0) > 1000
    item["analysis"] = _json_load(item["analysis"], None)
    item["merged_sources"] = _json_load(item["merged_sources"], None)
    item["hidden"] = bool(item["hidden"])
    item["stats"] = {
        key: value
        for key in ("outcome_status", "duration", "time_total_seconds", "segment_count", "track_count")
        if (value := item.pop(key)) is not None
    }
    return item


def compact_transcriptions_for_recordings(
    catalog: CatalogStore, recording_ids: list[str],
) -> dict[str, dict[str, Any]]:
    """Match catalog's latest + merged-target resolution without loading full ASR data."""
    items: dict[str, dict[str, Any]] = {}
    if not recording_ids:
        return items
    with catalog.connection() as conn:
        for batch in id_batches(recording_ids):
            rows = conn.execute(
                f"""
                WITH ranked AS (
                    SELECT id, recording_id, ROW_NUMBER() OVER (
                        PARTITION BY recording_id ORDER BY timestamp DESC
                    ) AS row_rank
                    FROM transcriptions WHERE recording_id IN ({placeholders(batch)})
                )
                SELECT {_TRANSCRIPTION_COLUMNS}, ranked.recording_id AS requested_recording_id
                FROM ranked JOIN transcriptions AS t ON t.id = ranked.id
                WHERE ranked.row_rank = 1
                """,
                batch,
            )
            items.update((row["requested_recording_id"], _transcription_preview(row)) for row in rows)
        # Match the canonical store: one merged target hop, with original fallback
        # on a missing target. Multiple aliases share a single target read.
        targets: dict[str, dict[str, Any]] = {}
        for batch in id_batches([item["merged_into"] for item in items.values() if item["merged_into"]]):
            rows = conn.execute(
                f"SELECT {_TRANSCRIPTION_COLUMNS} FROM transcriptions AS t WHERE id IN ({placeholders(batch)})",
                batch,
            )
            targets.update((row["id"], _transcription_preview(row)) for row in rows)
        return {
            recording_id: targets.get(item["merged_into"], item)
            for recording_id, item in items.items()
        }
