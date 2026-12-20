#!/usr/bin/env python3
"""Content-free target-Mac probe for opt-in meeting detection feasibility.

Use with Teams/Zoom, or opt into generic WebRTC call checks. The script neither requests
microphone access nor captures media. JSON evidence contains counters, not
meeting titles, process IDs, application windows, audio or private paths.
"""
from __future__ import annotations

import argparse
import json
import platform
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from local_asr_server.meeting_detection import BROWSER_CALL, SUPPORTED_APPS
from local_asr_server.meeting_signals import MeetingSignalObserver


def probe(seconds: float, sample_seconds: float, observer=None, clock=time.monotonic,
          sleeper=time.sleep, *, browser_enabled: bool = False) -> dict:
    if seconds <= 0 or sample_seconds <= 0:
        raise ValueError("seconds and sample interval must be positive")
    scanner = observer or MeetingSignalObserver()
    sources = Counter()
    power_samples = 0
    scan_cpu = 0.0
    max_scan = 0.0
    deadline = clock() + seconds
    total = 0
    counts = Counter()
    reasons = Counter()
    observed = set()
    transitions = Counter()
    peak_active_inputs = 0
    peak_unattributed_inputs = 0
    previous: frozenset[str] = frozenset()
    while clock() < deadline:
        start, cpu = time.perf_counter(), time.process_time()
        sample = scanner.scan() if observer is not None else scanner.scan(browser_enabled=browser_enabled)
        scan_cpu += time.process_time() - cpu
        max_scan = max(max_scan, time.perf_counter() - start)
        sources[getattr(sample, "signal_source", "none")] += 1
        power_samples += int(getattr(sample, "power_available", False))
        total += 1
        counts[sample.capability] += 1
        if sample.reason:
            reasons[sample.reason] += 1
        peak_active_inputs = max(peak_active_inputs, sample.active_input_processes)
        peak_unattributed_inputs = max(peak_unattributed_inputs, sample.unattributed_input_processes)
        for app_id in sample.active_bundle_ids:
            if app_id in SUPPORTED_APPS:
                observed.add(app_id)
        for app_id in sample.active_bundle_ids - previous:
            if app_id in SUPPORTED_APPS:
                transitions[f"{app_id}:on"] += 1
        if sample.capability == "supported":
            for app_id in previous - sample.active_bundle_ids:
                if app_id != BROWSER_CALL or getattr(sample, "power_available", False):
                    transitions[f"{app_id}:off"] += 1
            retained = previous & {BROWSER_CALL} if not getattr(sample, "power_available", False) else set()
            previous = sample.active_bundle_ids.union(retained)
        sleeper(min(sample_seconds, max(0, deadline - clock())))
    return {
        "schema_version": 1,
        "platform": platform.system(),
        "macos_version": platform.mac_ver()[0],
        "sample_count": total,
        "signal_counts": dict(sources),
        "power_available_samples": power_samples,
        "scan_cpu_ms": round(scan_cpu * 1000, 3),
        "max_scan_ms": round(max_scan * 1000, 3),
        "peak_active_input_processes": peak_active_inputs,
        "peak_unattributed_input_processes": peak_unattributed_inputs,
        "capability_counts": dict(counts),
        "capability_reasons": dict(reasons),
        "observed_supported_apps": [SUPPORTED_APPS[app_id] for app_id in sorted(observed)],
        "transition_counts": {
            f"{SUPPORTED_APPS[app_id]}:{kind}": transitions[f"{app_id}:{kind}"]
            for app_id in sorted(SUPPORTED_APPS) for kind in ("on", "off")
            if transitions[f"{app_id}:{kind}"]
        },
        "captures_media": False,
        "uploads_data": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=float, default=60)
    parser.add_argument("--sample-seconds", type=float, default=1)
    parser.add_argument("--browser", action="store_true", help="Include generic Chromium WebRTC signals")
    parser.add_argument("--expect-app", choices=("Zoom", "Microsoft Teams", "WebRTC"))
    parser.add_argument("--require-on-off", action="store_true")
    parser.add_argument("--output", type=Path, help="Optional local content-free JSON evidence path")
    args = parser.parse_args()
    if args.expect_app == "WebRTC" and not args.browser:
        parser.error("--expect-app WebRTC requires --browser")
    result = probe(args.seconds, args.sample_seconds, browser_enabled=args.browser)
    result["result"] = "PASS"
    if not result["capability_counts"].get("supported"):
        result["result"] = "INCONCLUSIVE"
        result["diagnostic_reason"] = "coreaudio_not_observable"
    elif args.expect_app == "WebRTC" and not result["power_available_samples"]:
        result["result"] = "INCONCLUSIVE"
        result["diagnostic_reason"] = "power_not_observable"
    elif args.expect_app and args.expect_app not in result["observed_supported_apps"]:
        result["result"] = "FAIL"
        result["diagnostic_reason"] = (
            "input_process_unattributed" if result["peak_unattributed_input_processes"]
            else "no_supported_app_activity_observed"
        )
    if result["result"] == "PASS" and args.require_on_off and args.expect_app:
        transitions = result["transition_counts"]
        if not (transitions.get(f"{args.expect_app}:on") and transitions.get(f"{args.expect_app}:off")):
            result["result"] = "FAIL"
            result["diagnostic_reason"] = "missing_input_on_off_transition"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))
    return 0 if result["result"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
