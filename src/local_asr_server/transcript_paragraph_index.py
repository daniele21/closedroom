"""Revision-bound, lazy full-text projection of contiguous speaker paragraphs.

A long logical paragraph is split into bounded presentation fragments; offsets
and cross-fragment context preserve literal search without hydrating a document.
Only the standalone text view requests this additional, disposable read index.
"""
from __future__ import annotations

import contextlib
import json
import sqlite3
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from local_asr_server.catalog import CatalogStore

PAGE_SIZE = 12
FRAGMENT_CHARS = 4096
MAX_QUERY = 512
# Unicode lowercase can expand a codepoint. Keep sufficient source context for
# all accepted queries, including such expansions, at both fragment boundaries.
CONTEXT_CHARS = 2 * MAX_QUERY


def install_paragraph_index(conn: sqlite3.Connection) -> None:
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS transcript_paragraph_sets (
            transcription_id TEXT PRIMARY KEY REFERENCES transcript_turn_sets(transcription_id) ON DELETE CASCADE,
            revision TEXT NOT NULL,
            fragment_count INTEGER NOT NULL,
            word_count INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS transcript_paragraphs (
            transcription_id TEXT NOT NULL REFERENCES transcript_paragraph_sets(transcription_id) ON DELETE CASCADE,
            ordinal INTEGER NOT NULL,
            speaker_key TEXT NOT NULL,
            speaker_name TEXT NOT NULL,
            speaker_kind TEXT NOT NULL,
            color_index INTEGER NOT NULL,
            continuation INTEGER NOT NULL,
            text TEXT NOT NULL,
            before_text TEXT NOT NULL,
            after_text TEXT NOT NULL,
            PRIMARY KEY(transcription_id, ordinal)
        ) WITHOUT ROWID;
        CREATE TRIGGER IF NOT EXISTS transcript_paragraph_invalidate
        AFTER DELETE ON transcript_turn_sets
        BEGIN
            DELETE FROM transcript_paragraphs WHERE transcription_id=OLD.transcription_id;
            DELETE FROM transcript_paragraph_sets WHERE transcription_id=OLD.transcription_id;
        END;
    """)


def _speaker(segment: dict, mappings: dict[str, dict]) -> tuple[str, str, str]:
    """FullTextView grouping identity; matches speakerDisplay without source labels."""
    raw = segment.get("provider_speaker") or segment.get("speaker_group") or segment.get("speaker_label") or ""
    mapping = mappings.get(segment.get("provider_speaker") or raw, {})
    group = segment.get("speaker_group") or mapping.get("speaker_group") or segment.get("provider_speaker")
    canonical = mappings.get(group, {})
    visible = str(canonical.get("display_name") or mapping.get("display_name") or
                  segment.get("speaker_name") or segment.get("speaker_label") or "").strip()
    accepted = mapping.get("status") == "accepted" or canonical.get("status") == "accepted"
    source_only = not accepted and visible.lower() == "computer"
    has_cluster = bool(segment.get("provider_speaker")) and str(segment["provider_speaker"]).lower() != "computer"
    unattributed = source_only and not has_cluster
    key = None if unattributed else group or raw or None
    kind = "unattributed" if unattributed else "unknown" if source_only or not visible else "literal"
    return str(key or f"unknown-{segment.get('id')}"), visible, kind


def _build(conn: sqlite3.Connection, ident: str, info: dict[str, Any]) -> sqlite3.Row:
    conn.execute(
        "INSERT INTO transcript_paragraph_sets VALUES (?,?,0,0)", (ident, info["revision"]),
    )
    mappings = {mapping["speaker_cluster"]: mapping for mapping in info.get("speaker_mappings") or []}
    colors: dict[str, int] = {}
    speaker: tuple[str, str, str] | None = None
    buffer = ""
    pending: tuple[str, str, str, int, bool, str, str] | None = None
    previous_tail = ""
    continuation = False
    ordinal = 0
    words = 0

    def flush_pending(after: str = "") -> None:
        nonlocal pending, ordinal
        if pending is None:
            return
        conn.execute(
            "INSERT INTO transcript_paragraphs VALUES (?,?,?,?,?,?,?,?,?,?)",
            (ident, ordinal, *pending, after[:CONTEXT_CHARS]),
        )
        ordinal += 1
        pending = None

    def emit(text: str) -> None:
        nonlocal pending, previous_tail, continuation
        assert speaker is not None
        flush_pending(text)
        key, name, kind = speaker
        pending = (key, name, kind, colors[key], continuation, text, previous_tail)
        previous_tail = text[-CONTEXT_CHARS:]
        continuation = True

    def append(text: str) -> None:
        nonlocal buffer
        # The canonical segment may itself be large; avoid making an unbounded
        # combined copy of an entire same-speaker paragraph.
        cursor = 0
        while cursor < len(text):
            available = FRAGMENT_CHARS - len(buffer)
            take = min(available, len(text) - cursor)
            buffer += text[cursor:cursor + take]
            cursor += take
            if len(buffer) == FRAGMENT_CHARS:
                # Prefer a nearby whitespace break, preserving every separator.
                # A continuous token still has a hard maximum fragment size.
                floor = FRAGMENT_CHARS - 128
                split = max((i + 1 for i in range(floor, FRAGMENT_CHARS) if buffer[i].isspace()), default=FRAGMENT_CHARS)
                emit(buffer[:split])
                buffer = buffer[split:]

    def finish_paragraph() -> None:
        nonlocal buffer, previous_tail, continuation
        if buffer or not continuation:
            emit(buffer)
        flush_pending()
        buffer = previous_tail = ""
        continuation = False

    # Iterate rows rather than fetching all word timestamps/payloads at once.
    for row in conn.execute(
        """
        SELECT json_extract(payload,'$.id') AS id,
               json_extract(payload,'$.speaker_group') AS speaker_group,
               json_extract(payload,'$.provider_speaker') AS provider_speaker,
               json_extract(payload,'$.speaker_name') AS speaker_name,
               json_extract(payload,'$.speaker_label') AS speaker_label,
               json_extract(payload,'$.text') AS text
        FROM transcript_turns WHERE transcription_id=? ORDER BY ordinal
        """, (ident,),
    ):
        segment = dict(row)
        current = _speaker(segment, mappings)
        text = str(segment.get("text") or "")
        words += len(text.split())
        if speaker is None or speaker[0] != current[0]:
            if speaker is not None:
                finish_paragraph()
            speaker = current
            colors.setdefault(speaker[0], len(colors))
        else:
            append(" ")
        append(text)
    if speaker is not None:
        finish_paragraph()
    conn.execute(
        "UPDATE transcript_paragraph_sets SET fragment_count=?, word_count=? WHERE transcription_id=?",
        (ordinal, words, ident),
    )
    return conn.execute(
        "SELECT * FROM transcript_paragraph_sets WHERE transcription_id=?", (ident,),
    ).fetchone()


@contextlib.contextmanager
def _read(catalog: CatalogStore, transcription_id: str, revision: str):
    from local_asr_server.transcript_turn_index import indexed_read, TurnRevisionConflict

    with indexed_read(catalog, transcription_id, revision=revision) as (conn, ident, info):
        row = conn.execute("SELECT * FROM transcript_paragraph_sets WHERE transcription_id=?", (ident,)).fetchone()
        if row is None:
            conn.rollback()
            # Revalidate once the lock is acquired; never build a stale snapshot.
            conn.execute("BEGIN IMMEDIATE")
            current = conn.execute(
                "SELECT info_json FROM transcript_turn_sets WHERE transcription_id=? AND revision=?",
                (ident, revision),
            ).fetchone()
            if current is None:
                raise TurnRevisionConflict("Transcript changed; reload before continuing")
            info = json.loads(current["info_json"])
            row = conn.execute("SELECT * FROM transcript_paragraph_sets WHERE transcription_id=?", (ident,)).fetchone()
            if row is None:
                row = _build(conn, ident, info)
        if row["revision"] != revision:
            raise TurnRevisionConflict("Transcript changed; reload before continuing")
        yield conn, ident, row


def page(catalog: CatalogStore, transcription_id: str, revision: str, number: int) -> dict[str, Any]:
    with _read(catalog, transcription_id, revision) as (conn, ident, info):
        total = info["fragment_count"]
        if number >= max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE):
            raise ValueError("Page outside transcript")
        start = number * PAGE_SIZE
        rows = conn.execute("""
            SELECT ordinal,speaker_key,speaker_name,speaker_kind,color_index,continuation,text,before_text,after_text
            FROM transcript_paragraphs WHERE transcription_id=? AND ordinal>=? AND ordinal<? ORDER BY ordinal
        """, (ident, start, start + PAGE_SIZE))
        items = [dict(row) for row in rows]
        return {"revision": revision, "page": number, "total": total, "word_count": info["word_count"], "items": items}


def _count_starts(before: str, text: str, after: str, term: str) -> int:
    """Preserve the previous paragraph search's overlapping literal starts."""
    combined = (before + text + after).lower()
    start = len(before.lower())
    end = start + len(text.lower())
    count = 0
    position = combined.find(term, start)
    while 0 <= position < end:
        count += 1
        position = combined.find(term, position + 1)
    return count


def search(catalog: CatalogStore, transcription_id: str, revision: str, query: str) -> dict[str, Any]:
    with _read(catalog, transcription_id, revision) as (conn, ident, info):
        pages = (info["fragment_count"] + PAGE_SIZE - 1) // PAGE_SIZE
        counts = [0] * pages
        term = query.lower() if query.strip() else ""
        if term:
            rows = conn.execute("""
                SELECT ordinal,text,before_text,after_text FROM transcript_paragraphs
                WHERE transcription_id=? ORDER BY ordinal
            """, (ident,))
            for row in rows:
                counts[row["ordinal"] // PAGE_SIZE] += _count_starts(
                    row["before_text"], row["text"], row["after_text"], term,
                )
        total = 0
        for i, count in enumerate(counts):
            total += count
            counts[i] = total
        return {"revision": revision, "ends": counts, "total": total}


def full_text(catalog: CatalogStore, transcription_id: str, revision: str) -> dict[str, str]:
    from local_asr_server.transcript_turn_index import indexed_read
    from local_asr_server.speaker_labels import apply_speaker_labels

    # Explicit copy, never normal page hydration: preserve exactly the text the
    # legacy detail endpoint exposed, including speaker labeling and preserved
    # raw whitespace. Resolve from the *same* revision snapshot; transmit only
    # text and never retain the document in the client cache.
    with indexed_read(catalog, transcription_id, revision=revision) as (conn, ident, info):
        row = conn.execute("SELECT * FROM transcriptions WHERE id=?", (ident,)).fetchone()
        text = apply_speaker_labels(catalog.row_to_transcription(row))["text"] if info["segment_count"] else row["text"]
        return {"revision": revision, "text": text or ""}
