"""Audit-only paired stress: independent Chromium profiles, identical synthetic API.

Heap is measured after explicit GC; RSS sums Chromium processes (not native
application footprint; shared pages may be counted multiple times).
"""
import argparse
import json
import os
from pathlib import Path
import platform
from statistics import median
from unittest.mock import patch

import psutil
from playwright.sync_api import sync_playwright

import project_benchmark as projects
import project_latency as latency
from uxrun import BUILD


def snapshot(cdp, session, heap):
    pids = {item["id"] for item in cdp.send("SystemInfo.getProcessInfo")["processInfo"]
            if item["id"] > 0}
    samples = []
    for pid in pids:
        try:
            samples.append(psutil.Process(pid).memory_info().rss)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    if not samples:
        raise RuntimeError("Browser RSS unavailable")
    return {"heap_mib": heap, "chrome_rss_mib": round(sum(samples) / 2**20, 2),
            "chrome_sampled": len(samples), "chrome_expected": len(pids),
            **session.send("Memory.getDOMCounters")}


def stress(runtime, build):
    with runtime.chromium.launch(executable_path=os.environ["CHROME_BINARY"]) as browser:
        cdp = browser.new_browser_cdp_session()
        original = projects.heap_mib
        samples = []

        def observe(session):
            heap = original(session)
            samples.append(snapshot(cdp, session, heap))
            return heap

        with patch.object(projects, "heap_mib", observe):
            row = projects.sample(browser, build, cycles=1000)
        if len(samples) != len(row["heap_samples"]) + 2:
            raise RuntimeError("Stress snapshot alignment failed")
        row["initial"] = dict(zip(("cold", "warm"), samples[:2]))
        for point, observed in zip(row["heap_samples"], samples[2:]):
            point.update(observed)
        return row


def main(baseline, output):
    builds = {"dev": baseline, "candidate": BUILD}
    assert baseline != BUILD
    results = {"machine": platform.machine(), "platform": platform.platform(),
               "host_ram_mib": round(psutil.virtual_memory().total / 2**20),
               "cycles_per_sample": 1000, "stress": [], "latency": []}
    with sync_playwright() as runtime:
        with runtime.chromium.launch(executable_path=os.environ["CHROME_BINARY"]) as browser:
            results["chromium"] = browser.version
        print("MAC_STRESS_ENV", json.dumps(results), flush=True)
        for i in range(2):
            for key in (list(builds) if i == 0 else list(reversed(builds))):
                print("MAC_STRESS_START", key, i + 1, flush=True)
                row = stress(runtime, builds[key])
                entry = {"variant": key, "pair": i + 1, **row}
                results["stress"].append(entry)
                print("MAC_STRESS_SAMPLE", json.dumps(entry), flush=True)
                output.write_text(json.dumps(results, indent=2))
        for mode in ("cold", "hover_idle"):
            for i in range(5):
                for key in (list(builds) if i % 2 == 0 else list(reversed(builds))):
                    with runtime.chromium.launch(executable_path=os.environ["CHROME_BINARY"]) as browser:
                        row = latency.sample(browser, builds[key], mode == "hover_idle")
                    entry = {"variant": key, "mode": mode, "pair": i + 1, **row}
                    results["latency"].append(entry)
                    print("MAC_STRESS_LATENCY", json.dumps(entry), flush=True)
            for key in builds:
                rows = [r for r in results["latency"] if r["variant"] == key and r["mode"] == mode]
                print("MAC_STRESS_LATENCY_MEDIANS", mode, key, json.dumps({
                    **{field: median(row[field] for row in rows) for field in
                       ("sidebar_ms", "rows_ms", "first_switch_ms", "warm_switch_ms")},
                    "prefetched": sum(row["prefetched_before_click"] for row in rows)
                }), flush=True)
            output.write_text(json.dumps(results, indent=2))
    print("MAC_STRESS_COMPLETE", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    main(args.baseline.resolve(), args.output)
