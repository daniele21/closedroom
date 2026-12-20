"""Staged filesystem and catalog deletion for a single archived recording."""
from __future__ import annotations

import json
import logging
import shutil
import uuid
from pathlib import Path
from typing import Any, Callable

from local_asr_server.catalog import CatalogStore

logger = logging.getLogger("uvicorn.error")


def recover_deletions(root: Path, catalog: CatalogStore) -> None:
    """Reconcile staged artifacts against SQLite before metadata is scanned."""
    for staged in root.glob(".meeting-deleting-*"):
        if not staged.is_dir():
            continue
        metadata_path = staged / "metadata.json"
        manifest_path = staged / ".meeting-deletion.json"
        try:
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            recording_id = str(uuid.UUID(str(metadata["id"])))
            if staged.name != f".meeting-deleting-{recording_id}":
                raise ValueError("Staged deletion identity mismatch")
            original = (root / metadata["relative_dir"]).resolve()
            if root not in original.parents:
                raise ValueError("Staged recording path escapes storage root")
            exports_root = Path(manifest["transcriptions_root"]).expanduser().resolve()
            export_stage = exports_root / f".meeting-exports-deleting-{recording_id}"
            with catalog.connection() as conn:
                row = conn.execute(
                    "SELECT 1 FROM recordings WHERE id = ?", (recording_id,),
                ).fetchone()
            if row:
                # SQLite did not commit deletion: restore every staged artifact.
                if original.exists():
                    raise RuntimeError("Original and staged recording both exist")
                original.parent.mkdir(parents=True, exist_ok=True)
                staged.rename(original)
                if export_stage.exists():
                    for file in export_stage.iterdir():
                        destination = exports_root / file.name
                        if destination.exists():
                            raise RuntimeError("Cannot overwrite existing transcription export")
                        file.rename(destination)
                    export_stage.rmdir()
                (original / ".meeting-deletion.json").unlink(missing_ok=True)
            else:
                # SQLite committed: a crash only interrupted filesystem cleanup.
                if export_stage.exists():
                    shutil.rmtree(export_stage)
                shutil.rmtree(staged)
        except Exception:
            logger.exception("Staged meeting deletion needs manual recovery: %s", staged)

    # A crash may occur after staging the export files but before the
    # recording directory is renamed. An earlier restore may also have
    # moved the recording back before completing export recovery.
    for manifest_path in root.glob("*/*/.meeting-deletion.json"):
        session_dir = manifest_path.parent
        try:
            metadata = json.loads((session_dir / "metadata.json").read_text(encoding="utf-8"))
            recording_id = str(uuid.UUID(str(metadata["id"])))
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            export_root = Path(manifest["transcriptions_root"]).expanduser().resolve()
            export_stage = export_root / f".meeting-exports-deleting-{recording_id}"
            with catalog.connection() as conn:
                existing = conn.execute(
                    "SELECT 1 FROM recordings WHERE id = ?", (recording_id,),
                ).fetchone()
            if not existing:
                # A deletion that committed before recovering this metadata.
                if export_stage.exists():
                    shutil.rmtree(export_stage)
                shutil.rmtree(session_dir)
                continue
            if export_stage.exists():
                for staged_file in export_stage.iterdir():
                    destination = export_root / staged_file.name
                    if destination.exists():
                        raise RuntimeError("Cannot overwrite transcription during recovery")
                    staged_file.rename(destination)
                export_stage.rmdir()
            manifest_path.unlink(missing_ok=True)
        except Exception:
            logger.exception("Meeting deletion precommit recovery failed: %s", session_dir)


def purge_session(
    session_dir: Path,
    recording_id: str,
    *,
    transcriptions_root: Path,
    catalog: CatalogStore,
    write_json: Callable[[Path, dict[str, Any]], None],
    conflict: type[Exception],
) -> None:
    """Caller owns the recording lock and has checked archive and capture state."""
    root = session_dir.parent.parent.resolve()
    export_root = transcriptions_root.expanduser().resolve()
    staged = root / f".meeting-deleting-{recording_id}"
    export_stage = export_root / f".meeting-exports-deleting-{recording_id}"
    if staged.exists() or export_stage.exists():
        raise conflict("Pending deletion recovery must finish first")

    moved_exports: list[Path] = []
    moved_session = False
    committed = False
    try:
        with catalog.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            existing = conn.execute(
                "SELECT 1 FROM recordings WHERE id = ?", (recording_id,),
            ).fetchone()
            if existing is None:
                raise conflict("Meeting catalog out of sync")
            transcripts = conn.execute(
                "SELECT id, file_name, merged_into, merged_sources FROM transcriptions "
                "WHERE recording_id = ?",
                (recording_id,),
            ).fetchall()
            transcript_ids = {row["id"] for row in transcripts}
            if any(row["merged_into"] or row["merged_sources"] for row in transcripts):
                raise conflict("Separate merged transcriptions before deleting this meeting")
            for row in conn.execute(
                "SELECT id, merged_sources FROM transcriptions "
                "WHERE recording_id != ? AND merged_sources IS NOT NULL",
                (recording_id,),
            ):
                sources = json.loads(row["merged_sources"] or "[]")
                if any(
                    source.get("id") in transcript_ids
                    or source.get("recording_id") == recording_id
                    for source in sources if isinstance(source, dict)
                ):
                    raise conflict("Meeting is used by a merged transcription")

            owned_analysis = conn.execute(
                "SELECT id, transcription_id, scope_type, scope_id, recording_id, source_ids_json "
                "FROM analysis_runs",
            ).fetchall()
            def owns_analysis(row) -> bool:
                return (
                    row["recording_id"] == recording_id
                    or (row["scope_type"] == "recording" and row["scope_id"] == recording_id)
                    or row["transcription_id"] in transcript_ids
                )
            for row in owned_analysis:
                sources = json.loads(row["source_ids_json"] or "[]")
                if (
                    not owns_analysis(row)
                    and isinstance(sources, list)
                    and (recording_id in sources or any(tid in sources for tid in transcript_ids))
                ):
                    raise conflict("Meeting is referenced by shared analysis")

            jobs = conn.execute(
                "SELECT id, scope_type, scope_id, status, payload_json, result_json FROM jobs",
            ).fetchall()
            owned_job_ids = {
                row["id"] for row in jobs
                if (row["scope_type"] == "recording" and row["scope_id"] == recording_id)
                or (row["scope_type"] == "transcription" and row["scope_id"] in transcript_ids)
            }
            from local_asr_server.jobs.models import ACTIVE_JOB_STATUSES
            active_statuses = set(ACTIVE_JOB_STATUSES)
            if any(row["id"] in owned_job_ids and row["status"] in active_statuses for row in jobs):
                raise conflict("Wait for active meeting processing to finish")
            for row in jobs:
                if row["id"] in owned_job_ids:
                    continue
                content = (row["payload_json"] or "") + (row["result_json"] or "")
                if recording_id in content or any(tid in content for tid in transcript_ids):
                    raise conflict("Meeting is referenced by shared processing")
            for link in conn.execute("SELECT parent_job_id, child_job_id FROM job_links"):
                if (link["parent_job_id"] in owned_job_ids) != (link["child_job_id"] in owned_job_ids):
                    raise conflict("Meeting is part of shared job processing")

            exports = []
            for row in transcripts:
                name = row["file_name"]
                if not name:
                    continue
                file_path = export_root / name
                if (
                    Path(name).name != name or not name.startswith("transcript_")
                    or not name.endswith(".json") or file_path.is_symlink()
                ):
                    raise conflict("Unsafe transcription export path")
                exports.extend([file_path, file_path.with_suffix(".txt")])
            write_json(
                session_dir / ".meeting-deletion.json",
                {"transcriptions_root": str(export_root)},
            )
            existing_exports = [path for path in exports if path.exists()]
            if existing_exports:
                export_stage.mkdir(parents=True)
                for path in existing_exports:
                    if path.is_symlink():
                        raise conflict("Unsafe transcription export link")
                    path.rename(export_stage / path.name)
                    moved_exports.append(path)
            session_dir.rename(staged)
            moved_session = True

            for row in owned_analysis:
                if owns_analysis(row):
                    conn.execute("DELETE FROM analysis_runs WHERE id = ?", (row["id"],))
            for job_id in owned_job_ids:
                conn.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
            conn.execute("DELETE FROM transcriptions WHERE recording_id = ?", (recording_id,))
            conn.execute("DELETE FROM recordings WHERE id = ?", (recording_id,))
            # Cache values may contain data from this meeting without provenance.
            conn.execute("DELETE FROM analysis_cache")
        committed = True
    except Exception:
        if not committed:
            # Best effort immediate rollback. Startup recovery is the
            # durable fallback for a crash or an incomplete filesystem rollback.
            if moved_session and staged.exists() and not session_dir.exists():
                try:
                    staged.rename(session_dir)
                except OSError:
                    logger.exception("Could not restore staged meeting %s", recording_id)
            if export_stage.exists():
                for path in moved_exports:
                    candidate = export_stage / path.name
                    if candidate.exists() and not path.exists():
                        try:
                            candidate.rename(path)
                        except OSError:
                            logger.exception("Could not restore transcript export %s", path)
                try:
                    export_stage.rmdir()
                except OSError:
                    pass
            if session_dir.exists():
                (session_dir / ".meeting-deletion.json").unlink(missing_ok=True)
        raise
    # Keep the staged manifest until export cleanup has succeeded.
    for path in (export_stage, staged):
        if path.exists():
            try:
                shutil.rmtree(path)
            except OSError:
                # Never re-expose staged data. The next startup will finish it.
                logger.exception("Deferred staged deletion cleanup: %s", path)
