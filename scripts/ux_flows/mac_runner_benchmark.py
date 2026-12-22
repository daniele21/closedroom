"""Private-fixture A/B benchmark; only current Chromium processes' RSS is sampled.

Uses the same candidate synthetic API handlers for both frontend revisions.
RSS is a sum of resident bytes (shared pages may be counted repeatedly), not
native ClosedRoom/WKWebView memory or physical footprint.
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
import standalone_benchmark as standalone
import transcript_benchmark as transcript
from uxrun import BUILD


def rss_snapshot(browser_cdp):
    processes = browser_cdp.send("SystemInfo.getProcessInfo")["processInfo"]
    pids = {item["id"] for item in processes if item["id"] > 0}
    total, sampled = 0, 0
    for pid in pids:
        try:
            total += psutil.Process(pid).memory_info().rss
            sampled += 1
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return {"chrome_rss_mib": round(total / 2**20, 2) if sampled else None,
            "chrome_sampled": sampled, "chrome_expected": len(pids)}


def run_sample(runtime, fn, build, hook_module=None, hook_name=None, **kwargs):
    browser = runtime.chromium.launch(executable_path=os.environ["CHROME_BINARY"])
    try:
        if not hook_module:
            return fn(browser, build, **kwargs)
        cdp = browser.new_browser_cdp_session()
        original = getattr(hook_module, hook_name)
        snapshots = []

        def observe(session):
            heap = original(session)
            snapshots.append({"heap_mib": heap, **rss_snapshot(cdp)})
            return heap

        with patch.object(hook_module, hook_name, observe):
            result = fn(browser, build, **kwargs)
        result["rss_snapshots"] = snapshots
        return result
    finally:
        browser.close()


def paired(runtime, name, fn, builds, repeats, **kwargs):
    rows = {key: [] for key in builds}
    for iteration in range(repeats + 1):
        order = list(builds) if iteration % 2 == 0 else list(reversed(builds))
        for key in order:
            value = run_sample(runtime, fn, builds[key], **kwargs.get(key, {}))
            if iteration:
                rows[key].append(value)
                print("MAC_BENCH_SAMPLE", name, key, iteration, json.dumps(value), flush=True)
    medians = {k: {field: median(row[field] for row in samples)
                   for field in samples[0] if isinstance(samples[0][field], (float, int))}
               for k, samples in rows.items()}
    print("MAC_BENCH_MEDIANS", name, json.dumps(medians), flush=True)
    return {"samples": rows, "medians": medians}


def retained(runtime, name, fn, builds, hook_module, hook_name, cycles):
    rows = {}
    for key in builds:
        result = run_sample(runtime, fn, builds[key], hook_module, hook_name, cycles=cycles)
        rows[key] = result
        print("MAC_BENCH_RETENTION", name, key, json.dumps(result), flush=True)
        if not result["rss_snapshots"] or any(
            x["chrome_sampled"] == 0 for x in result["rss_snapshots"]
        ):
            raise RuntimeError("Browser RSS unavailable")
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--project-cycles", type=int, default=100)
    parser.add_argument("--page-cycles", type=int, default=180)
    args = parser.parse_args()
    if args.repeats < 1 or args.project_cycles < 1 or not 1 <= args.page_cycles <= 239:
        parser.error("Invalid benchmark limits")
    builds = {"dev": args.baseline.resolve(), "candidate": BUILD}
    assert builds["dev"] != BUILD
    output = {"platform": platform.platform(), "machine": platform.machine(),
              "host_total_ram_mib": round(psutil.virtual_memory().total / 2**20),
              "host_cpu_count": os.cpu_count(), "repeats": args.repeats}
    with sync_playwright() as runtime:
        with runtime.chromium.launch(executable_path=os.environ["CHROME_BINARY"]) as browser:
            output["chromium"] = browser.version
        print("MAC_BENCH_ENVIRONMENT", json.dumps(output), flush=True)
        output["projects"] = paired(runtime, "projects", projects.sample, builds, args.repeats)
        output["projects_retention"] = retained(runtime, "projects", projects.sample, builds,
                                                 projects, "heap_mib", args.project_cycles)
        output["meeting_cold"] = paired(runtime, "meeting_cold", transcript.sample, builds, args.repeats,
                                          candidate={"backend": True})
        output["meeting_warm"] = paired(runtime, "meeting_warm", transcript.sample, builds, args.repeats,
                                          candidate={"preindexed": True})
        output["meeting_retention"] = retained(runtime, "meeting", transcript.retention, builds,
                                                transcript, "_heap", args.page_cycles)
        output["standalone"] = paired(runtime, "standalone", standalone.sample, builds, args.repeats)
    args.output.write_text(json.dumps(output, indent=2))
    print("MAC_BENCH_COMPLETE", flush=True)
