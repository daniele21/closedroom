"""Measured ASR progress. No transcript content or wall-clock-derived percentages."""
from __future__ import annotations

import math
import re
import threading
import time
from typing import Any, Callable

ProgressCallback = Callable[[dict[str, Any]], None]
PHASES = frozenset({
    "preparing_audio", "detecting_speech", "loading_model", "downloading",
    "transcribing", "retrying_full_track", "remote_processing", "finalizing_track",
})


def seconds(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
        return number if math.isfinite(number) and number >= 0 else None
    except (TypeError, ValueError, OverflowError):
        return None


class ProgressReporter:
    """Bound update frequency and retain monotonic source-timeline coverage.

    A full-track fallback is a new attempt: reset the measurement explicitly,
    rather than carrying progress from an abandoned VAD attempt.
    """

    def __init__(self, callback: ProgressCallback, *, clock=time.monotonic):
        self.callback = callback
        self.clock = clock
        self.phase = ""
        self.processed = 0.0
        self.attempt = 1
        self.last_sent = float("-inf")

    def __call__(self, detail: dict[str, Any]) -> None:
        phase = detail.get("phase")
        if not isinstance(phase, str) or phase not in PHASES:
            return
        if phase == "retrying_full_track" and self.phase != phase:
            self.attempt += 1
            self.processed = 0.0
        value = seconds(detail.get("processed_audio_seconds"))
        if value is not None:
            self.processed = max(self.processed, value)
        now = self.clock()
        changed = phase != self.phase
        self.phase = phase
        if changed or now - self.last_sent >= 1.0 or detail.get("force"):
            self.last_sent = now
            self.callback({
                "phase": phase,
                "processed_audio_seconds": self.processed,
                "attempt": self.attempt,
            })


class WhisperFrameStream:
    """Observe MLX Whisper's frame counter, preserving its stderr stream.

    MLX Whisper 0.4.x uses tqdm with units of mel frames (100 frames/sec).
    Only that explicitly typed counter is accepted. Download bars, log times,
    transcript timestamps and unknown future formats are never measurements.
    """

    _frames = re.compile(r"(?m)\b(\d+)/(\d+)\s*\[[^\]\r\n]*(?:frames/s|s/frames)[^\]\r\n]*\]")

    def __init__(self, stream, callback: ProgressCallback):
        self.stream = stream
        self.callback = callback
        self.owner = threading.get_ident()

    def write(self, data: str):
        result = self.stream.write(data)
        if threading.get_ident() == self.owner:
            for match in self._frames.finditer(data):
                done, total = map(int, match.groups())
                if total > 0 and 0 <= done <= total:
                    self.callback({"phase": "transcribing", "processed_audio_seconds": done / 100.0})
        return result

    def flush(self):
        return self.stream.flush()

    def __getattr__(self, name):
        return getattr(self.stream, name)


class WhisperSegmentStream(WhisperFrameStream):
    """Preserve the opt-in upload live preview; observe only typed segment ends."""

    _segment = re.compile(r"^\[(?:\d+:)?\d{2}:\d{2}\.\d+ --> ((?:\d+:)?\d{2}:\d{2}\.\d+)\]")

    def write(self, data: str):
        result = self.stream.write(data)
        if threading.get_ident() == self.owner:
            for line in data.splitlines():
                match = self._segment.match(line)
                if match:
                    end = 0.0
                    for part in match.group(1).split(":"):
                        end = end * 60 + float(part)
                    self.callback({"phase": "transcribing", "processed_audio_seconds": end})
        return result


class TrackProgress:
    """Convert provider detail to the shared, track-relative job representation."""

    def __init__(self, track: dict[str, Any], index: int, count: int, duration: float | None,
                 *, clock=time.perf_counter):
        self.track = track
        self.index = index
        self.count = max(1, count)
        self.duration = seconds(duration) or None
        self.clock = clock
        self.started = clock()
        self.attempt = 1
        self.processed = 0.0
        self.phase = "preparing_audio"
        self.first_sample = None
        self.last_sample = None

    def update(self, detail: dict[str, Any]) -> tuple[int, dict[str, Any]] | None:
        phase = detail.get("phase")
        attempt = detail.get("attempt", self.attempt)
        if not isinstance(phase, str) or phase not in PHASES or type(attempt) is not int or attempt < self.attempt:
            return None
        now = self.clock()
        if attempt > self.attempt:
            self.attempt = attempt
            self.processed = 0.0
            self.first_sample = self.last_sample = None
        value = seconds(detail.get("processed_audio_seconds"))
        if value is not None:
            value = min(self.duration, value) if self.duration is not None else value
            if value > self.processed and phase == "transcribing":
                self.last_sample = (now, value)
                if self.first_sample is None:
                    self.first_sample = self.last_sample
            self.processed = max(self.processed, value)
        self.phase = phase
        measured = phase == "transcribing" and self.duration is not None and self.processed > 0
        coverage = min(99, int(self.processed / self.duration * 100)) if self.duration else 0
        percent = coverage if measured else 0
        eta = None
        if measured and self.first_sample and self.last_sample:
            first_time, first_audio = self.first_sample
            last_time, last_audio = self.last_sample
            if last_time - first_time >= 2.0 and last_audio > first_audio and now - last_time < 30:
                eta = (self.duration - self.processed) * (last_time - first_time) / (last_audio - first_audio)
        overall = 20 + int(((self.index + coverage / 100) / self.count) * 60)
        return overall, {
            "schema_version": 1,
            "kind": "asr_track_progress",
            "phase": phase,
            "attempt": self.attempt,
            "track_id": self.track.get("id"),
            "track_label": self.track.get("label") or self.track.get("id"),
            "track_index": self.index + 1,
            "track_count": self.count,
            "processed_audio_seconds": round(self.processed, 2),
            "audio_duration_seconds": round(self.duration, 2) if self.duration else None,
            "track_percent": percent,
            "elapsed_seconds": round(max(0.0, now - self.started), 2),
            "eta_seconds": round(eta, 2) if eta is not None else None,
        }
