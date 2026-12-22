"""Content-free failure categories for the lightweight activity feed.

The durable job error remains the diagnostic owner. Match a small set of
recognizable exceptions here, without projecting arbitrary text or paths.
"""
from __future__ import annotations

from typing import Literal


ActivityFailureCode = Literal[
    "ffmpeg_incompatible",
    "audio_unreadable",
    "audio_not_finalized",
    "resources_unavailable",
    "unknown",
]

# JobStore projects only this many characters of failed recent jobs' errors.
# Existing transcription and preparation owners bound their errors to 2000.
ACTIVITY_ERROR_SCAN_LIMIT = 2048
_AUDIO_JOB_TYPES = {"transcription", "diarization", "meeting_preparation"}


def activity_failure_code(
    job_type: str, current_step: str | None, error: str | None,
) -> ActivityFailureCode:
    """Classify known failures; ambiguous diagnostics remain unknown."""
    message = (error or "")[:ACTIVITY_ERROR_SCAN_LIMIT].strip().lower()
    if job_type in _AUDIO_JOB_TYPES:
        # Native loader incompatibility (as opposed to corrupted source audio).
        if "dyld" in message and "ffmpeg" in message and any(
            signature in message
            for signature in (
                "symbol not found:",
                "library not loaded:",
                "incompatible library version",
            )
        ):
            return "ffmpeg_incompatible"
        # The preparation owner can also forward errors from source validation.
        if message.startswith("unable to start transcription: "):
            message = message.removeprefix("unable to start transcription: ")
        if message.startswith("track ") and message.endswith(" does not have finalized audio"):
            return "audio_not_finalized"
        if message.startswith("failed to load audio:"):
            return "audio_unreadable"
    if (
        current_step == "resource_admission"
        or message == "capture_active"
        or message.startswith("heavy-workload queue is full (")
        or message == "heavy-workload arbiter is shutting down"
    ):
        return "resources_unavailable"
    return "unknown"
