"""Offline, aggregate-only checks for one quiescent recording root and catalog."""
import argparse
from collections import Counter
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from local_asr_server.recording_screenshot_artifacts import ScreenshotArtifactStore

SHOTS = ScreenshotArtifactStore(conflict_error=ValueError, not_found_error=ValueError)


def regular(path):
    return not path.is_symlink() and path.is_file()


def check_session(db, root, session, issues):
    path = session / "metadata.json"
    if not regular(path):
        issues["metadata_missing"] += 1
        return
    metadata = json.loads(path.read_text(encoding="utf-8"))
    rid = metadata["id"]
    relative = session.relative_to(root).as_posix()
    if rid != session.name or metadata["relative_dir"] != relative:
        issues["identity_mismatch"] += 1
        return
    row = db.execute("SELECT status,relative_dir,audio_file,audio_tracks FROM recordings WHERE id=?",
                     (rid,)).fetchone()
    if row is None:
        issues["catalog_missing"] += 1
    else:
        status, directory, audio, tracks = row
        if (status != metadata["status"] or directory != relative
                or json.loads(tracks or "[]") != metadata.get("audio_tracks", [])):
            issues["catalog_mismatch"] += 1
        if audio:
            target = root / audio
            if target.parent != session or not regular(target) or not target.stat().st_size:
                issues["primary_audio_unavailable"] += 1

    for track in metadata.get("audio_tracks", []):
        if not isinstance(track, dict):
            raise ValueError
        if not track.get("audio_file"):
            continue
        target = root / track["audio_file"]
        if target.parent != session or not regular(target):
            issues["track_missing"] += 1
        elif track.get("bytes_written") != target.stat().st_size:
            issues["track_size_mismatch"] += 1

    transcript = session / "transcript.json"
    text = session / "transcript.txt"
    if metadata["status"] == "completed" or transcript.exists() or text.exists():
        try:
            if not regular(transcript) or not regular(text):
                raise ValueError
            result = json.loads(transcript.read_text(encoding="utf-8"))
            if not isinstance(result, dict) or not isinstance(result.get("text"), str):
                raise ValueError
            if result["text"].replace("\r\n", "\n").replace("\r", "\n") != text.read_text(encoding="utf-8"):
                issues["transcript_mismatch"] += 1
        except (ValueError, OSError):
            issues["transcript_unreadable"] += 1

    if SHOTS.directory(session).is_symlink() or SHOTS.manifest_path(session).is_symlink():
        raise ValueError
    items = SHOTS.read_manifest(session, rid)["items"]
    if len(items) != metadata.get("screenshot_count", 0):
        issues["screenshot_count_mismatch"] += 1
    for item in items:
        public = SHOTS.public(session, item)
        if not public["available"] or not public["thumbnail_available"]:
            issues["screenshot_unavailable"] += 1


def audit(root, catalog):
    root = root.resolve(strict=True)
    if not root.is_dir():
        raise ValueError
    issues = Counter()
    checked = 0
    # Only inspect a closed, checkpointed catalog. Plain mode=ro can still
    # create SQLite -shm files, and immutable mode would ignore pending WAL.
    catalog = catalog.resolve(strict=True)
    for suffix in ("-wal", "-journal"):
        sidecar = catalog.with_name(catalog.name + suffix)
        if sidecar.exists() and sidecar.stat().st_size:
            raise ValueError
    with closing(sqlite3.connect(catalog.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        db.execute("BEGIN")
        if db.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise ValueError
        for rid, relative in db.execute("SELECT id,relative_dir FROM recordings"):
            parts = Path(relative or "").parts
            if (len(parts) != 2 or ".." in parts or parts[-1] != rid or Path(relative).is_absolute()
                    or (root / parts[0]).is_symlink() or (root / relative).is_symlink()
                    or not regular(root / relative / "metadata.json")):
                issues["catalog_without_metadata"] += 1
        for day in root.iterdir():
            if day.is_symlink() or not day.is_dir() or day.name.startswith("."):
                continue
            for session in day.iterdir():
                if session.is_symlink() or not session.is_dir() or session.name.startswith("."):
                    continue
                if not (session / "metadata.json").exists():
                    continue
                checked += 1
                try:
                    check_session(db, root, session, issues)
                except (KeyError, ValueError, TypeError, OSError, RuntimeError):
                    issues["invalid_session"] += 1
    return dict(schema=1, sessions=checked, issues=dict(issues))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("catalog", type=Path)
    args = parser.parse_args()
    try:
        report = audit(args.root, args.catalog)
    except (OSError, sqlite3.Error, ValueError, TypeError, RuntimeError):
        print("Audit unavailable. Close the app and check root, catalog and pending journals.", file=sys.stderr)
        return 2
    print(json.dumps(report, sort_keys=True))
    return int(bool(report["issues"]))


if __name__ == "__main__":
    sys.exit(main())
