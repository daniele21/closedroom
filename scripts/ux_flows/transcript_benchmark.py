"""Interleaved production builds; identical corpus, real SQLite reads and HTTP JSON."""
import argparse
import json
import os
import re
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


def _heap(page_session):
    page_session.send("HeapProfiler.collectGarbage")
    return page_session.send("Runtime.getHeapUsage")["usedSize"] / 2**20


def _next_page(page, target):
    button = page.get_by_role("button", name=re.compile(r"^(Successivo|Next(?: page)?)$", re.I)).first
    started = perf_counter()
    button.evaluate("element => element.click()")
    page.locator(f'[data-transcript-segment-id="{target}"]').first.wait_for()
    page.evaluate("() => new Promise(resolve => requestAnimationFrame(resolve))")
    return (perf_counter() - started) * 1000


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
        result["search_first_ms"] = (perf_counter() - start) * 1000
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


def retention(browser, build, cycles):
    """Repeated distinct pages, then return to the first: include cache costs."""
    with paged_fixture(browser, build) as (page, origin, catalog, stats):
        session = page.context.new_cdp_session(page)
        page.goto(origin + "/#meeting/e2e-meeting", wait_until="domcontentloaded")
        page.locator("#meeting-tab-transcript").click()
        page.locator('[data-transcript-segment-id="0"]').first.wait_for()
        page.wait_for_timeout(400)  # allow the single permitted speculative slot
        initial = _heap(session)
        initial_bytes = stats["bytes"]
        durations, samples = [], []
        for number in range(1, cycles + 1):
            durations.append(_next_page(page, number * 25))
            if number in {1, 10, 25, 50, 100, cycles}:
                samples.append({"page": number, "heap_mib": _heap(session),
                                "json_bytes": stats["bytes"]})
        # Long navigation reaches the first page via exactly the same control.
        first = page.get_by_role("button", name=re.compile(r"^(?:1|Page 1|Pagina 1)$")).first
        start = perf_counter()
        first.evaluate("element => element.click()")
        page.locator('[data-transcript-segment-id="0"]').first.wait_for()
        page.evaluate("() => new Promise(resolve => requestAnimationFrame(resolve))")
        return {"initial_heap_mib": initial, "initial_json_bytes": initial_bytes,
                "median_next_ms": median(durations),
                "p95_next_ms": sorted(durations)[int(.95 * (len(durations) - 1))],
                "return_first_ms": (perf_counter() - start) * 1000,
                "samples": samples, "full_reads": stats["full"], "total_json_bytes": stats["bytes"],
                "turn_requests": len(stats["requests"])}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--previous", type=Path, help="Optional previous frontend production build")
    parser.add_argument("--page-cycles", type=int, default=0, help="Additional distinct-page retention test (1–239)")
    parser.add_argument("--preindexed", action="store_true", help="Build derived index before candidate navigation")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if not 0 <= args.page_cycles <= 239 or args.repeats < 1:
        parser.error("page-cycles must be 0–239 and repeats positive")
    builds = {"dev": args.baseline.resolve(), "candidate": BUILD}
    if args.previous:
        builds["previous"] = args.previous.resolve()
    samples = {key: [] for key in builds}
    retained = {}
    with sync_playwright() as runtime:
        browser = runtime.chromium.launch(executable_path=os.getenv("CHROME_BINARY"))
        for key, build in builds.items():
            sample(browser, build, preindexed=args.preindexed and key != "dev")
        for i in range(args.repeats):
            keys = list(builds)
            for key in keys[i % len(keys):] + keys[:i % len(keys)]:
                result = sample(browser, builds[key], backend=key == "candidate" and i == 0 and not args.preindexed,
                                preindexed=args.preindexed and key != "dev")
                samples[key].append(result)
                print(key, result, flush=True)
        if args.page_cycles:
            for key, build in builds.items():
                retained[key] = retention(browser, build, args.page_cycles)
                print(key, "retention", retained[key], flush=True)
        browser.close()
    medians = {k: {m: median(item[m] for item in runs)
                    for m in runs[0] if m != "backend"} for k, runs in samples.items()}
    args.output.write_text(json.dumps({"samples": samples, "medians": medians, "retention": retained}, indent=2))
    print(json.dumps(medians, indent=2))
