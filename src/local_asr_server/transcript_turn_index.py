"""Transactional, rebuildable read index over the canonical transcript JSON.

The legacy document and exports remain the only write model. Triggers invalidate
the index in the same transaction, including writes from older application
versions. A legacy transcript is indexed once on first paged read, not at
startup; steady-state reads materialize at most one page of segment payloads.
"""
from __future__ import annotations

import contextlib
import json
import math
import sqlite3
import uuid
from typing import TYPE_CHECKING, Any

from local_asr_server.analysis_source_provenance import effective_speaker_digest, _reviewed_speaker_identity
from local_asr_server.speaker_labels import apply_speaker_labels
from local_asr_server.transcription_diarization_review import fingerprint

if TYPE_CHECKING:
    from local_asr_server.catalog import CatalogStore

PAGE_SIZE = 25
MAX_TIMES = 256
MAX_EMBED_PAGE_BYTES = 512 * 1024
_BUILD_BATCH_SIZE = 128
_SOURCE_TRACK_KEYS = ("id", "source", "label")


class TurnRevisionConflict(ValueError):
    pass


def install_turn_index(conn: sqlite3.Connection) -> None:
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS transcript_turn_sets (
            transcription_id TEXT PRIMARY KEY REFERENCES transcriptions(id) ON DELETE CASCADE,
            revision TEXT NOT NULL,
            info_json TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS transcript_turns (
            transcription_id TEXT NOT NULL REFERENCES transcript_turn_sets(transcription_id) ON DELETE CASCADE,
            ordinal INTEGER NOT NULL,
            segment_id INTEGER NOT NULL,
            start REAL NOT NULL,
            end REAL NOT NULL,
            search_text TEXT NOT NULL,
            has_text INTEGER NOT NULL,
            payload TEXT NOT NULL,
            PRIMARY KEY(transcription_id, ordinal)
        ) WITHOUT ROWID;
        CREATE INDEX IF NOT EXISTS idx_turns_start
            ON transcript_turns(transcription_id, start, end, segment_id, ordinal);
        CREATE INDEX IF NOT EXISTS idx_turns_end
            ON transcript_turns(transcription_id, end, start, ordinal);
        -- Exact search scans this narrow covering index instead of the
        -- potentially very large per-turn word-timing JSON pages.
        CREATE INDEX IF NOT EXISTS idx_turns_search
            ON transcript_turns(transcription_id, ordinal, search_text);

        CREATE TRIGGER IF NOT EXISTS transcript_turn_index_update
        AFTER UPDATE OF timestamp,audio_filename,recording_id,model,language,text,segments,
                        stats,analysis,merged_sources,source_tracks,asr_provider,backend,
                        provider_options,hidden,merged_into ON transcriptions
        WHEN OLD.timestamp IS NOT NEW.timestamp OR OLD.audio_filename IS NOT NEW.audio_filename
          OR OLD.recording_id IS NOT NEW.recording_id OR OLD.model IS NOT NEW.model
          OR OLD.language IS NOT NEW.language OR OLD.text IS NOT NEW.text
          OR OLD.segments IS NOT NEW.segments OR OLD.stats IS NOT NEW.stats
          OR OLD.analysis IS NOT NEW.analysis OR OLD.merged_sources IS NOT NEW.merged_sources
          OR OLD.source_tracks IS NOT NEW.source_tracks OR OLD.asr_provider IS NOT NEW.asr_provider
          OR OLD.backend IS NOT NEW.backend OR OLD.provider_options IS NOT NEW.provider_options
          OR OLD.hidden IS NOT NEW.hidden OR OLD.merged_into IS NOT NEW.merged_into
        BEGIN
            DELETE FROM transcript_turns WHERE transcription_id=OLD.id;
            DELETE FROM transcript_turn_sets WHERE transcription_id=OLD.id;
        END;
        CREATE TRIGGER IF NOT EXISTS transcript_turn_index_delete AFTER DELETE ON transcriptions
        BEGIN
            DELETE FROM transcript_turns WHERE transcription_id=OLD.id;
            DELETE FROM transcript_turn_sets WHERE transcription_id=OLD.id;
        END;
    """)
    from local_asr_server.transcript_paragraph_index import install_paragraph_index
    install_paragraph_index(conn)


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _number(value: Any) -> float:
    v = float(value or 0)
    if not math.isfinite(v):
        raise ValueError("Invalid transcript timestamp")
    return v


def _build(conn: sqlite3.Connection, catalog: CatalogStore, transcription_id: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM transcriptions WHERE id=?", (transcription_id,)).fetchone()
    if row is None:
        raise FileNotFoundError("Transcription not found")
    transcript = catalog.row_to_transcription(row)
    reviewed_identity = _reviewed_speaker_identity(transcript)
    transcript = apply_speaker_labels(transcript)
    segments = transcript.get("segments") or []
    labels: dict[str, None] = {}
    stats = transcript.get("stats") or {}
    diarization = stats.get("speaker_diarization") or {}
    mappings = (stats.get("speaker_attribution") or {}).get("mappings") or []
    group_by_cluster = {item["speaker_cluster"]: item.get("speaker_group") or item["speaker_cluster"] for item in mappings}
    group_counts: dict[str, int] = {}
    raw_clusters: set[str] = set()
    has_timed_text = has_generic_speaker = has_audio_data = False
    last_end = None
    for segment in segments:
        labels[str(segment.get("speaker_label") or "unknown")] = None
        raw = str(segment.get("provider_speaker") or segment.get("speaker_label") or "")
        if raw:
            raw_clusters.add(raw)
        if segment.get("speaker_label"):
            raw_clusters.add(str(segment["speaker_label"]))
        group = segment.get("speaker_group") or group_by_cluster.get(raw) or raw
        if str(segment.get("text") or "").strip():
            has_timed_text = True
            if group:
                group_counts[group] = group_counts.get(group, 0) + 1
            if str(segment.get("provider_speaker") or "").lower() in {"", "computer", "system", "mixed"}:
                has_generic_speaker = True
        if segment.get("energy") or segment.get("speech_rate_wpm") or segment.get("pause_before") or segment.get("overlap"):
            has_audio_data = True
        end = _number(segment.get("end"))
        last_end = end if last_end is None else max(last_end, end)
    tracks = transcript.get("source_tracks")
    info = {
        "revision": uuid.uuid4().hex,
        "segment_count": len(segments),
        "is_merged": bool(transcript.get("merged_sources")),
        "word_count": len((transcript.get("text") or "").split()),
        "speaker_labels": list(labels),
        "speaker_mappings": mappings,
        "group_counts": group_counts,
        "raw_clusters": sorted(raw_clusters),
        "last_end": last_end if last_end is not None else 0,
        "source_track_labels": [track.get("label") or "" for track in tracks or []],
        "source_track_descriptors": [{key: track[key] for key in _SOURCE_TRACK_KEYS if key in track}
                                     for track in tracks] if tracks is not None else None,
        "has_audio_data": has_audio_data,
        "has_timed_text": has_timed_text,
        "has_generic_speaker": has_generic_speaker,
        "has_verified_diarization": diarization.get("status") == "completed" and bool(diarization.get("clusters_by_track")),
        "speaker_attribution_sha256": effective_speaker_digest(transcript),
        "reviewed_identity": reviewed_identity,
    }
    # The parent row and its completed descriptor commit together with all
    # children in the caller's write transaction. No reader sees partial data.
    conn.execute("INSERT INTO transcript_turn_sets VALUES (?,?,?)",
                 (transcription_id, info["revision"], "{}"))
    pending = []

    def flush() -> None:
        if pending:
            conn.executemany("INSERT INTO transcript_turns VALUES (?,?,?,?,?,?,?,?)", pending)
            pending.clear()

    def consume_segment(ordinal: int, payload: str) -> None:
        segment = segments[ordinal]
        text = str(segment.get("text") or "")
        pending.append((transcription_id, ordinal, int(segment.get("id", ordinal)),
                        _number(segment.get("start")), _number(segment.get("end")),
                        text.lower(), bool(text.strip()), payload))
        if len(pending) >= _BUILD_BATCH_SIZE:
            flush()

    # Reuse the canonical fingerprint's segment serialization rather than
    # encoding a second full copy of the large ASR document.
    info["fingerprint"] = fingerprint(transcript, consume_segment_json=consume_segment)
    flush()
    conn.execute("UPDATE transcript_turn_sets SET info_json=? WHERE transcription_id=?",
                 (_json(info), transcription_id))
    return info


def _find_id(conn: sqlite3.Connection, recording_id: str) -> str | None:
    row = conn.execute(
        "SELECT id,merged_into FROM transcriptions WHERE recording_id=? ORDER BY timestamp DESC LIMIT 1",
        (recording_id,),
    ).fetchone()
    if not row:
        return None
    if row["merged_into"] and conn.execute("SELECT 1 FROM transcriptions WHERE id=?", (row["merged_into"],)).fetchone():
        return row["merged_into"]
    return row["id"]


@contextlib.contextmanager
def indexed_read(catalog: CatalogStore, transcription_id: str | None = None, *,
                 recording_id: str | None = None, revision: str | None = None):
    """Snapshot-consistent reads; acquire a writer lock only for one-time rebuild."""
    with catalog.connection() as conn:
        def resolve():
            ident = _find_id(conn, recording_id) if recording_id is not None else transcription_id
            row = conn.execute("SELECT info_json FROM transcript_turn_sets WHERE transcription_id=?", (ident,)).fetchone() if ident else None
            return ident, json.loads(row["info_json"]) if row else None

        conn.execute("BEGIN")
        ident, info = resolve()
        if info is None and revision is not None:
            if not ident or not conn.execute("SELECT 1 FROM transcriptions WHERE id=?", (ident,)).fetchone():
                raise FileNotFoundError("Transcription not found")
            # A stale reader cannot cause a costly rebuild just to reject its revision.
            raise TurnRevisionConflict("Transcript changed; reload before continuing")
        if info is None and ident:
            conn.rollback()
            conn.execute("BEGIN IMMEDIATE")
            ident, info = resolve()
            if ident and info is None:
                info = _build(conn, catalog, ident)
        if revision is not None and (info is None or info["revision"] != revision):
            raise TurnRevisionConflict("Transcript changed; reload before continuing")
        if transcription_id is not None and info is None:
            raise FileNotFoundError("Transcription not found")
        yield conn, ident, info


def transcription_projection(catalog: CatalogStore, transcription_id: str | None = None, *,
                             recording_id: str | None = None) -> dict[str, Any] | None:
    with indexed_read(catalog, transcription_id, recording_id=recording_id) as (conn, ident, info):
        if not info:
            return None
        # The previous public detail still exposes full text to legacy clients.
        # The paged consumer needs complete text only for text-only transcripts.
        row = conn.execute("""
            SELECT id,timestamp,audio_filename,recording_id,model,language,
                   CASE WHEN ?=0 THEN text ELSE substr(text,1,1000) END AS text,
                   NULL AS segments,stats,analysis,merged_sources,NULL AS source_tracks,
                   asr_provider,backend,provider_options,hidden,merged_into
            FROM transcriptions WHERE id=?
        """, (info["segment_count"], ident)).fetchone()
        result = catalog.row_to_transcription(row)
        result.pop("segments", None)
        result["stats"]["speaker_attribution"] = {
            **(result["stats"].get("speaker_attribution") or {}),
            "mappings": info["speaker_mappings"],
        }
        # Standalone audio controls need track descriptors, not raw source
        # segments/word timings. Old derived revisions lack this new metadata;
        # project it directly in SQLite without rebuilding or decoding raw JSON.
        if "source_track_descriptors" in info:
            result["source_tracks"] = info.pop("source_track_descriptors")
        elif transcription_id is not None:
            row = conn.execute("""
                SELECT json_group_array(json_object(
                    'id', json_extract(track.value, '$.id'),
                    'source', json_extract(track.value, '$.source'),
                    'label', json_extract(track.value, '$.label')
                )) AS tracks
                FROM transcriptions, json_each(
                    CASE WHEN json_valid(source_tracks) THEN source_tracks ELSE '[]' END
                ) AS track WHERE transcriptions.id=? AND track.type='object'
            """, (ident,)).fetchone()
            result["source_tracks"] = json.loads(row["tracks"]) or None
        result["turn_index"] = info
        return result


def _read_page(conn: sqlite3.Connection, ident: str, info: dict[str, Any], number: int) -> dict[str, Any]:
    total = info["segment_count"]
    if number < 0 or number >= max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE):
        raise ValueError("Page outside transcript")
    start = number * PAGE_SIZE
    rows = conn.execute("""
        SELECT payload FROM transcript_turns
        WHERE transcription_id=? AND ordinal>=? AND ordinal<? ORDER BY ordinal
    """, (ident, start, start + PAGE_SIZE))
    return {"revision": info["revision"], "page": number, "total": total,
            "items": [json.loads(row["payload"]) for row in rows]}


def page(catalog: CatalogStore, transcription_id: str, revision: str, number: int) -> dict[str, Any]:
    with indexed_read(catalog, transcription_id, revision=revision) as (conn, ident, info):
        return _read_page(conn, ident, info, number)


def search(catalog: CatalogStore, transcription_id: str, revision: str, query: str,
           include_pages: bool = False) -> dict[str, Any]:
    """Non-overlapping literal substring semantics (not token/FTS semantics).
    Return cumulative per-page counts; opted-in callers can also seed the
    first/last matching pages from the same revision without another request."""
    with indexed_read(catalog, transcription_id, revision=revision) as (conn, ident, info):
        term = query.lower() if query.strip() else ""
        counts = [0] * ((info["segment_count"] + PAGE_SIZE - 1) // PAGE_SIZE)
        if term:
            conn.create_function("turn_hit_count", 2, lambda text, needle: text.count(needle), deterministic=True)
            rows = conn.execute("""
                SELECT ordinal / ? AS page, SUM(turn_hit_count(search_text,?)) AS hits
                FROM transcript_turns WHERE transcription_id=? AND instr(search_text,?) > 0
                GROUP BY page
            """, (PAGE_SIZE, term, ident, term))
            for row in rows:
                counts[row["page"]] = row["hits"]
        total = 0
        first = last = None
        for i, count in enumerate(counts):
            if count:
                if first is None:
                    first = i
                last = i
            total += count
            counts[i] = total
        result = {"revision": revision, "total": total, "ends": counts}
        if include_pages:
            numbers = [] if first is None else [first] if first == last else [first, last]
            pages = []
            remaining = MAX_EMBED_PAGE_BYTES
            for number in numbers:
                # This is optional warming, not a second unbounded read path.
                # An unusually large turn still belongs to its normal page,
                # but must not be added to search's small metadata response.
                start = number * PAGE_SIZE
                size = conn.execute("""
                    SELECT COALESCE(SUM(length(CAST(payload AS BLOB))),0)
                    FROM transcript_turns WHERE transcription_id=?
                    AND ordinal>=? AND ordinal<?
                """, (ident, start, start + PAGE_SIZE)).fetchone()[0]
                if size <= remaining:
                    pages.append(_read_page(conn, ident, info, number))
                    remaining -= size
            result["pages"] = pages
        return result


def locate(catalog: CatalogStore, transcription_id: str, revision: str,
           timestamps: list[float], marker: bool) -> dict[str, Any]:
    with indexed_read(catalog, transcription_id, revision=revision) as (conn, ident, info):
        locations = []
        for raw in timestamps:
            t = _number(raw)
            row = conn.execute("""
                SELECT ordinal,segment_id FROM transcript_turns
                WHERE transcription_id=? AND start<=? AND end>=?
                ORDER BY start DESC,end ASC,segment_id ASC,ordinal ASC LIMIT 1
            """, (ident, t, t)).fetchone()
            if row:
                ordinal, segment_id = row["ordinal"], row["segment_id"]
                anchored = True
            else:
                next_row = conn.execute("""
                    SELECT ordinal FROM transcript_turns WHERE transcription_id=? AND start>?
                    ORDER BY ordinal LIMIT 1
                """, (ident, t)).fetchone()
                ordinal = max(0, next_row["ordinal"] - int(marker)) if next_row else max(0, info["segment_count"] - 1)
                target = conn.execute("SELECT segment_id FROM transcript_turns WHERE transcription_id=? AND ordinal=?",
                                      (ident, ordinal)).fetchone()
                segment_id = target["segment_id"] if target else None
                anchored = False
            locations.append({"page": ordinal // PAGE_SIZE, "segment_id": segment_id, "anchored": anchored})
        return {"revision": revision, "items": locations}


def contexts(catalog: CatalogStore, transcription_id: str, revision: str, timestamps: list[float]) -> dict[str, Any]:
    """At most four local spoken segments per requested screenshot time."""
    with indexed_read(catalog, transcription_id, revision=revision) as (conn, ident, _info):
        items = []
        for raw in timestamps:
            t = _number(raw)
            rows = conn.execute("""
                SELECT payload,start,ordinal FROM transcript_turns
                WHERE transcription_id=? AND has_text=1 AND end>=? AND start<=?
                ORDER BY abs((start+end)/2-?),ordinal LIMIT 4
            """, (ident, max(0, t-30), t+45, t)).fetchall()
            if not rows:
                rows = conn.execute("""
                    SELECT payload,start,ordinal FROM transcript_turns
                    WHERE transcription_id=? AND has_text=1 AND
                     (start BETWEEN ? AND ? OR end BETWEEN ? AND ?)
                    ORDER BY min(abs(start-?),abs(end-?)),ordinal LIMIT 1
                """, (ident,t-90,t+90,t-90,t+90,t,t)).fetchall()
            selected = [json.loads(row["payload"]) for row in sorted(rows, key=lambda row: row["start"])]
            speakers = list(dict.fromkeys(str(s.get("speaker_name") or s.get("speaker_label") or "").strip() for s in selected))
            items.append({
                "excerpt": " ".join(str(s.get("text") or "").strip() for s in selected)[:320],
                "speakers": [s for s in speakers if s][:3],
                "start": min((s["start"] for s in selected), default=None),
                "end": max((s["end"] for s in selected), default=None),
            })
        return {"revision": revision, "items": items}
