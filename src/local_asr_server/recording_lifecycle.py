"""Track publication and interrupted-session transitions under the store's lock."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable


def publish_audio(part: Path, audio: Path) -> None:
    """An empty placeholder must never replace a previously finalized track."""
    if part.exists():
        if part.stat().st_size > 0 or not audio.exists():
            part.replace(audio)
        else:
            part.unlink()
    elif not audio.exists():
        audio.touch()


def refresh_track_size(track: dict[str, Any], audio: Path) -> None:
    try:
        track["bytes_written"] = audio.stat().st_size
        if track["bytes_written"] > 0 and track.get("chunk_count", 0) == 0:
            track["chunk_count"] = 1
    except OSError:
        # Keep existing counters if the final file cannot be inspected.
        pass


def mark_interrupted(
    metadata: dict[str, Any], has_audio: bool, *, now: Callable[[], str], restart: bool,
) -> None:
    """Restart reports why capture ended. Live interruption preserves native errors."""
    metadata["status"] = "recoverable" if has_audio else "interrupted"
    if not restart:
        metadata["capture_status"] = "stopped"
    metadata["stopped_at"] = metadata.get("stopped_at") or now()
    if not has_audio:
        metadata["completed_at"] = now()
    if restart:
        metadata["error"] = (
            "Server restarted before recording was stopped" if has_audio
            else "Server restarted before any audio chunk was committed"
        )
    else:
        metadata["error"] = metadata.get("error") or "Native capture interrupted; session data preserved"
