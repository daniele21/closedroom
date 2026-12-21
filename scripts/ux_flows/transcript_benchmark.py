"""Interleaved production builds; identical corpus, real SQLite reads and HTTP JSON."""
import argparse
import json
import os
from pathlib import Path
from statistics import median
from time import perf_counter
import tracemalloc

from playwright.sync_api import sync_playwright

from local_asr_server import transcript_turn_index as index
from local_asr_server.speaker_labels import apply_speaker_labels
from transcript_paging import paged_fixture, ID
from uxrun import BUILD


def backend_sample(catalog):
    # Benchmark separately from the browser, including build cost and DB space.
    with catalog.connection() as conn:
        conn.execute("DELETE FROM transcript_turn_sets WHERE transcription_id=?", (ID,))
        def used():
            return (conn.execute("PRAGMA page_count").fetchone()[0] -
                    conn.execute("PRAGMA freelist_count").fetchone()[0]) * conn.execute("PRAGMA page_size").fetchone()[0]
        before = used()
    start = perf_counter()
    revision = index.transcription_projection(catalog, ID)["turn_index"]["revision"]
    build_ms = (perf_counter() - start) * 1000
    with catalog.connection() as conn:
        after = used()
    def measure(fn):
        durations, peaks = [], []
        for _ in range(7):
            tracemalloc.start()
            candidate = fn()
            peaks.append(tracemalloc.get_traced_memory()[1])
            tracemalloc.stop()
            del candidate
            start = perf_counter()
            candidate = fn()
            durations.append((perf_counter() - start) * 1000)
            del candidate
        return {"ms": median(durations), "python_peak_mib": median(peaks) / 2**20}
    return {
        "build_ms": build_ms, "extra_db_mib": (after - before) / 2**20,
        "full": measure(lambda: apply_speaker_labels(catalog.get_transcription(ID))),
        "page": measure(lambda: index.page(catalog, ID, revision, 0)),
        "search": measure(lambda: index.search(catalog, ID, revision, "T")),
    }


def sample(browser, build, backend=False, preindexed=False):
    with paged_fixture(browser, build) as (page, origin, catalog, stats):
        if preindexed:
            index.transcription_projection(catalog, ID)
        session = page.context.new_cdp_session(page)
        start = perf_counter()
        page.goto(origin + "/#meeting/e2e-meeting", wait_until="domcontentloaded")
        page.locator("#meeting-tab-transcript").click()
        page.locator('[data-transcript-segment-id="0"]').first.wait_for()
        page.locator('[data-screenshot-id="stress-0"]').first.wait_for()
        ready = (perf_counter() - start) * 1000
        page.wait_for_timeout(250)
        def heap():
            session.send("HeapProfiler.collectGarbage")
            return session.send("Runtime.getHeapUsage")["usedSize"] / 2**20
        result = {"ready_ms": ready, "first_heap_mib": heap(), "first_json_bytes": stats["bytes"], "full_reads": stats["full"]}
        search = page.locator('[data-transcript-search], input[placeholder="Cerca nel testo..."]').first
        start = perf_counter()
        search.fill("T")
        page.get_by_text("1/18000", exact=True).first.wait_for()
        page.get_by_text("1/18000", exact=True).first.locator("..").get_by_role("button").first.click()
        page.locator('[data-transcript-segment-id="5999"] mark').last.wait_for()
        result["search_wrap_ms"] = (perf_counter() - start) * 1000
        page.wait_for_timeout(250)
        result["search_heap_mib"] = heap()
        result["total_json_bytes"] = stats["bytes"]
        result["full_reads"] = stats["full"]
        result["turn_requests"] = len(stats["requests"])
        if backend:
            result["backend"] = backend_sample(catalog)
        return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--preindexed", action="store_true", help="Build derived index before candidate navigation")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    samples = {"dev": [], "candidate": []}
    builds = {"dev": args.baseline.resolve(), "candidate": BUILD}
    with sync_playwright() as runtime:
        browser = runtime.chromium.launch(executable_path=os.getenv("CHROME_BINARY"))
        for key, build in builds.items():
            sample(browser, build, preindexed=args.preindexed and key == "candidate")
        for i in range(args.repeats):
            for key in list(builds)[::(-1 if i % 2 else 1)]:
                result = sample(browser, builds[key], backend=key == "candidate" and i == 0 and not args.preindexed,
                                preindexed=args.preindexed and key == "candidate")
                samples[key].append(result)
                print(key, result, flush=True)
        browser.close()
    medians = {k: {m: median(item[m] for item in runs)
                    for m in runs[0] if m != "backend"} for k, runs in samples.items()}
    args.output.write_text(json.dumps({"samples": samples, "medians": medians}, indent=2))
    print(json.dumps(medians, indent=2))
