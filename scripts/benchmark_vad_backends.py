#!/usr/bin/env python3
"""Benchmark Silero VAD against ClosedRoom's RMS fallback without retaining meeting content."""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from local_asr_server.audio_intelligence.audio_io import (
    canonical_wav_info,
    iter_energy_windows,
    iter_normalized_audio_chunks,
    load_audio_samples,
)
from local_asr_server.audio_intelligence.features import _speech_threshold, _speech_windows
from local_asr_server.audio_intelligence.vad import (
    detect_speech_windows_vad,
    detect_speech_windows_vad_chunks,
)
from local_asr_server.audio_intelligence.vad_benchmark import (
    build_benchmark_report,
    build_case_report,
    summarize_backend_runs,
    timeline_jaccard,
)


def _silero(path: Path, *, offline: bool = False) -> tuple[list[dict[str, float]], float]:
    canonical = canonical_wav_info(path)
    started = time.perf_counter()
    if canonical is not None:
        windows = detect_speech_windows_vad_chunks(
            iter_normalized_audio_chunks(path, chunk_samples=512),
            total_samples=canonical.sample_count,
            sr=canonical.sample_rate, offline=offline,
        )
    else:
        if offline:
            raise ValueError("Offline comparison requires canonical PCM WAV")
        samples = load_audio_samples(path)
        windows = detect_speech_windows_vad(samples, sr=16_000)
    return windows, time.perf_counter() - started


def _rms(path: Path) -> tuple[list[dict[str, float]], float, float]:
    started = time.perf_counter()
    energy = list(iter_energy_windows(path))
    threshold = _speech_threshold(energy)
    raw = _speech_windows(energy, threshold=threshold, channel="audio")
    windows = [
        {"start": float(item["source_start"]), "end": float(item["source_end"])}
        for item in raw
    ]
    duration = energy[-1].end if energy else 0.0
    return windows, time.perf_counter() - started, duration


def _coreml(path: Path, models: Path, helper: Path) -> tuple[list[dict[str, float]], float]:
    info = canonical_wav_info(path)
    if not info or not info.sample_count or info.duration_seconds > 600:
        raise ValueError("Use a nonempty mono PCM16 16 kHz WAV of at most 10 minutes")
    started = time.perf_counter()
    try:
        # Keep intervals in memory. Report only aggregate metrics.
        proc = subprocess.run(
            [str(helper), "benchmark-vad", str(models), str(path), str(info.sample_count)],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=300, check=True,
        )
        windows = json.loads(proc.stdout)
        if not isinstance(windows, list) or not all(
            0 <= item["start"] <= item["end"] <= info.duration_seconds + .001 for item in windows
        ):
            raise ValueError
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError):
        raise RuntimeError("Offline Core ML VAD failed. Check helper and local model assets.") from None
    return windows, time.perf_counter() - started


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Compare Silero VAD and RMS fallback using privacy-safe aggregate evidence."
    )
    parser.add_argument("--audio", action="append", required=True, help="Local audio path; repeat for multiple tracks.")
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--coreml-models", type=Path, help="Local FluidAudio base containing Models/")
    parser.add_argument("--coreml-helper", type=Path, help="Prebuilt ClosedRoom diarization helper")
    args = parser.parse_args()
    if bool(args.coreml_models) != bool(args.coreml_helper):
        parser.error("Provide both Core ML options for offline comparison")
    if args.repeat < 1:
        parser.error("--repeat must be >= 1")

    cases = []
    for index, raw_path in enumerate(args.audio):
        path = Path(raw_path).expanduser().resolve()
        if not path.is_file():
            raise FileNotFoundError(path)

        coreml_runs = []
        silero_runs = []
        rms_runs = []
        representative_silero: list[dict[str, float]] = []
        representative_rms: list[dict[str, float]] = []
        duration_seconds = 0.0

        # Alternate order across repeats to reduce systematic warm-cache bias.
        for repeat_index in range(args.repeat):
            if args.coreml_models:
                regions, elapsed = _coreml(path, args.coreml_models.resolve(), args.coreml_helper.resolve())
                coreml_runs.append(dict(wall_seconds=elapsed, window_count=len(regions),
                                        speech_seconds=sum(w["end"] - w["start"] for w in regions)))
            if repeat_index % 2 == 0:
                silero_windows, silero_wall = _silero(path, offline=bool(args.coreml_models))
                rms_windows, rms_wall, duration = _rms(path)
            else:
                rms_windows, rms_wall, duration = _rms(path)
                silero_windows, silero_wall = _silero(path, offline=bool(args.coreml_models))
            representative_silero = silero_windows
            representative_rms = rms_windows
            duration_seconds = max(duration_seconds, duration)
            silero_runs.append({
                "wall_seconds": silero_wall,
                "speech_seconds": sum(max(0.0, item["end"] - item["start"]) for item in silero_windows),
                "window_count": len(silero_windows),
            })
            rms_runs.append({
                "wall_seconds": rms_wall,
                "speech_seconds": sum(max(0.0, item["end"] - item["start"]) for item in rms_windows),
                "window_count": len(rms_windows),
            })

        canonical = canonical_wav_info(path)
        if canonical is not None:
            duration_seconds = canonical.duration_seconds
        cases.append(build_case_report(
            index=index,
            bytes_total=path.stat().st_size,
            duration_seconds=duration_seconds,
            canonical_wav=canonical is not None,
            silero_runs=silero_runs,
            rms_runs=rms_runs,
            silero_windows=representative_silero,
            rms_windows=representative_rms,
        ))

        if coreml_runs:
            cases[-1]["coreml_including_process_start"] = summarize_backend_runs(
                coreml_runs, duration_seconds=duration_seconds,
            )
            cases[-1]["coreml_onnx_jaccard"] = timeline_jaccard(regions, representative_silero)

    report = build_benchmark_report(cases)
    rendered = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
