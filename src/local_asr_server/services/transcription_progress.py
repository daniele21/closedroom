"""Translate recording, ASR and visual progress into existing job events."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Callable

if TYPE_CHECKING:
    from local_asr_server.transcription_jobs import TranscriptionJob, TranscriptionJobManager


@dataclass(frozen=True, slots=True)
class RecordingProgress:
    job: TranscriptionJob | None
    manager: TranscriptionJobManager | None

    def emit(
        self,
        status: str,
        step: str,
        progress: int,
        *,
        component_outcome: dict[str, Any] | None = None,
    ) -> None:
        if self.job is None:
            return
        if self.manager is not None:
            self.manager.update_progress(
                self.job.id,
                status,
                progress,
                step,
                message=component_outcome.get("status") if component_outcome else None,
                event_payload=component_outcome,
            )
            return
        self.job.status = status
        self.job.current_step = step
        self.job.progress = progress
        self.job.updated_at = time.time()
        self.job.events.put(self.job.public())

    def track_callback(
        self,
        index: int,
        total_tracks: int,
        track: dict[str, Any],
        step: str,
        stats: dict[str, float],
    ) -> Callable[[dict[str, Any]], None]:
        track_started_at = time.perf_counter()

        def asr_progress(detail: dict[str, Any]) -> None:
            elapsed = max(0.0, time.perf_counter() - track_started_at)
            duration = float(stats.get("duration_seconds") or 0.0)
            processed = min(duration, max(0.0, float(detail.get("processed_audio_seconds") or 0.0)))
            track_percent = min(99, int((processed / duration) * 100)) if duration > 0 and processed > 0 else 0
            eta = None
            if processed > 0 and duration > processed:
                eta = max(0.0, elapsed * ((duration - processed) / processed))
            overall = 20 + int(((index + track_percent / 100) / total_tracks) * 60)
            payload = {
                "schema_version": 1,
                "kind": "asr_track_progress",
                "phase": detail.get("phase") or "transcribing",
                "track_id": track.get("id"),
                "track_label": track.get("label") or track.get("id"),
                "track_index": index + 1,
                "track_count": total_tracks,
                "processed_audio_seconds": round(processed, 2),
                "audio_duration_seconds": round(duration, 2) if duration > 0 else None,
                "track_percent": track_percent,
                "elapsed_seconds": round(elapsed, 2),
                "eta_seconds": round(eta, 2) if eta is not None else None,
            }
            self.emit(step, step, overall, component_outcome=payload)

        return asr_progress

    def visual_progress(self, detail: dict[str, Any]) -> None:
        if self.job and self.job.cancel_requested:
            raise RuntimeError("Transcription job cancelled")
        val = 88
        current = int(detail.get("processed") or 0)
        total = int(detail.get("total") or 0)
        if total > 0:
            val = 88 + int((current / total) * 2)
        self.emit(
            "visual_processing", "visual_processing", val,
            component_outcome=detail,
        )
