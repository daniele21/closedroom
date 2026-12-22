"""Measure standalone transcript hydration and cross-turn search on real SQLite."""
import argparse
import json
import os
from pathlib import Path
from statistics import median
from time import perf_counter

from playwright.sync_api import sync_playwright

from standalone_paging import standalone_fixture, ID, QUERY
from uxrun import BUILD


def sample(browser, build):
    with standalone_fixture(browser, build) as (page, origin, _, stats):
        session = page.context.new_cdp_session(page)

        def heap():
            session.send("HeapProfiler.collectGarbage")
            return session.send("Runtime.getHeapUsage")["usedSize"] / 2**20

        start = perf_counter()
        page.goto(origin + "/#transcription/" + ID, wait_until="domcontentloaded")
        page.locator("p").filter(has_text="Synthetic turn 0.").first.wait_for()
        ready = (perf_counter() - start) * 1000
        page.wait_for_timeout(250)
        result = {"ready_ms": ready, "first_heap_mib": heap(), "first_json_bytes": stats["bytes"]}
        search = page.locator('input[placeholder="Find in text..."], input[placeholder="Cerca nel testo..."], [data-paragraph-search]').first
        start = perf_counter()
        search.fill(QUERY)
        page.get_by_text("1/1", exact=True).wait_for()
        page.locator("mark").filter(has_text=QUERY).first.wait_for()
        result["phrase_ms"] = (perf_counter() - start) * 1000
        page.wait_for_timeout(250)
        result["search_heap_mib"] = heap()
        result["search_json_bytes"] = stats["bytes"]
        start = perf_counter()
        page.get_by_role("button", name="Segments", exact=True).click()
        page.get_by_text('Synthetic turn 0.', exact=True).first.wait_for()
        result["segments_ms"] = (perf_counter() - start) * 1000
        result["total_json_bytes"] = stats["bytes"]
        result["full_reads"] = stats["full"]
        return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--previous", type=Path)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    builds = {"dev": args.baseline.resolve(), "candidate": BUILD}
    if args.previous:
        builds["previous"] = args.previous.resolve()
    if args.repeats < 1 or len(set(builds.values())) != len(builds):
        parser.error("Use positive repetitions and distinct builds")
    samples = {key: [] for key in builds}
    with sync_playwright() as runtime:
        browser = runtime.chromium.launch(executable_path=os.getenv("CHROME_BINARY"))
        version = browser.version
        for key, build in builds.items():
            sample(browser, build)
        for i in range(args.repeats):
            keys = list(builds)
            for key in keys[i % len(keys):] + keys[:i % len(keys)]:
                result = sample(browser, builds[key])
                samples[key].append(result)
                print(key, result, flush=True)
        browser.close()
    medians = {k: {m: median(item[m] for item in runs)
                    for m in runs[0]} for k, runs in samples.items()}
    args.output.write_text(json.dumps({"chromium": version, "samples": samples, "medians": medians}, indent=2))
    print(json.dumps(medians, indent=2))
