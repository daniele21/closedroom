"""Compare Projects navigation and retained heap with identical large synthetic catalogs."""
import argparse
from collections import Counter
import json
from math import ceil
import os
from pathlib import Path
from statistics import median
from time import perf_counter

from playwright.sync_api import sync_playwright
from uxrun import BUILD, fixture_page

PROJECTS = 10
MEETINGS_PER_PROJECT = 10
SEGMENTS = 1000


def metrics(page):
    result = page.evaluate("async () => (await fetch('/__e2e/metrics')).json()")
    result["calls"] = Counter(result["calls"])
    return result


def heap_mib(session):
    session.send("HeapProfiler.collectGarbage")
    return round(session.send("Runtime.getHeapUsage")["usedSize"] / 2**20, 2)


def ready(page, p):
    # Waiting for the row, not just for the project heading, catches false fast paints.
    page.get_by_role("button", name=f"Open meeting: Meeting {p:02d}-00", exact=True).first.wait_for(timeout=15000)
    page.evaluate("() => new Promise(resolve => requestAnimationFrame(resolve))")


def switch(page, p):
    name = f"Project {p:02d}"
    button = page.locator('[data-tour="project-sidebar"]').get_by_role("button").filter(has_text=name)
    started = perf_counter()
    button.evaluate("element => element.click()")
    ready(page, p)
    return (perf_counter() - started) * 1000


def archive_sample(page, session):
    before = metrics(page)
    started = perf_counter()
    page.locator('[data-tour="nav-home"]').evaluate("element => element.click()")
    library = page.locator('[data-meetings-page="true"]')
    library.get_by_text("Meeting 00-00", exact=True).wait_for(timeout=15000)
    page.evaluate("() => new Promise(resolve => requestAnimationFrame(resolve))")
    result = {"archive_ready_ms": round((perf_counter() - started) * 1000, 1)}
    library.get_by_role("button", name="Load more").click()
    library.get_by_text("Meeting 04-09", exact=True).wait_for()
    search = library.get_by_role("searchbox")
    started = perf_counter()
    search.fill("Meeting 09-09")
    library.get_by_text("Meeting 09-09", exact=True).wait_for()
    page.evaluate("() => new Promise(resolve => requestAnimationFrame(resolve))")
    result["archive_search_ms"] = round((perf_counter() - started) * 1000, 1)
    after = metrics(page)
    result["archive_bytes"] = sum(after["bytes"].values()) - sum(before["bytes"].values())
    result["archive_requests"] = dict(after["calls"] - before["calls"])
    page.wait_for_timeout(250)
    result["archive_heap_mib"] = heap_mib(session)
    return result


def sample(browser, build, cycles=0):
    with fixture_page(browser, "project_loading", build=build) as (page, origin):
        session = page.context.new_cdp_session(page)
        page.goto(origin + "/#home", wait_until="domcontentloaded")
        page.locator('[data-tour="today-meetings"]').wait_for(timeout=15000)
        # A user can navigate before background prefetch finishes. No hover-generated prefetch.
        started = perf_counter()
        page.locator('[data-tour="nav-projects"]').evaluate("element => element.click()")
        ready(page, 0)
        result = {"cold_ready_ms": round((perf_counter() - started) * 1000, 1)}
        page.wait_for_timeout(250)
        result["cold_heap_mib"] = heap_mib(session)
        cold = metrics(page)
        result["cold_bytes"] = sum(cold["bytes"].values())
        result["cold_requests"] = dict(cold["calls"])
        result["first_switch_ms"] = round(switch(page, 1), 1)
        before_warm = metrics(page)["calls"]
        result["warm_switch_ms"] = round(switch(page, 0), 1)
        result["warm_requests"] = dict(metrics(page)["calls"] - before_warm)
        page.wait_for_timeout(250)
        result["warm_heap_mib"] = heap_mib(session)
        if cycles:
            heap_samples = []
            block = []
            checkpoints = {10, 25, 50, 75, 100, 200, 300, 400, 500, 600, 700, 750, 800, 900, 1000, cycles}
            for i in range(1, cycles + 1):
                # Cover every project and regularly leave the entire screen.
                if i % 10 == 0:
                    page.locator('.workspace-brand').evaluate("element => element.click()")
                    page.locator('[data-tour="today-meetings"]').wait_for()
                    page.locator('[data-tour="nav-projects"]').evaluate("element => element.click()")
                    page.locator('[data-tour="project-sidebar"]').wait_for()
                block.append(switch(page, i % PROJECTS))
                if i in checkpoints:
                    page.wait_for_timeout(250)
                    measured = heap_mib(session)
                    counted = metrics(page)
                    heap_samples.append({"cycle": i, "heap_mib": measured,
                                         "p50_ms": round(median(block), 2),
                                         "p95_ms": round(sorted(block)[ceil(len(block) * .95)-1], 2),
                                         "bytes": sum(counted["bytes"].values()),
                                         "requests": sum(counted["calls"].values())})
                    block.clear()
            result["heap_samples"] = heap_samples
        total = metrics(page)
        result["total_requests"] = dict(total["calls"])
        result["total_bytes"] = sum(total["bytes"].values())
        if not cycles:
            result.update(archive_sample(page, session))
        return result


def compare(builds, repeats, cycles, output):
    results = {name: {"samples": []} for name in builds}
    with sync_playwright() as runtime:
        browser = runtime.chromium.launch(executable_path=os.getenv("CHROME_BINARY"))
        keys = list(builds)
        for iteration in range(repeats + 1):
            order = keys[iteration % len(keys):] + keys[:iteration % len(keys)]
            for key in order:
                row = sample(browser, builds[key])
                print(key, "warmup" if not iteration else iteration, row, flush=True)
                if iteration:
                    results[key]["samples"].append(row)
        for key in keys:
            result = results[key]
            result["medians"] = {field: median(row[field] for row in result["samples"])
                                 for field in result["samples"][0] if isinstance(result["samples"][0][field], (float, int))}
            if cycles:
                result["retention"] = sample(browser, builds[key], cycles=cycles)
                print(key, "retention", result["retention"], flush=True)
            output.write_text(json.dumps({"chromium": browser.version, "projects": PROJECTS,
                                          "meetings_per_project": MEETINGS_PER_PROJECT,
                                          "segments_per_meeting": SEGMENTS, "results": results}, indent=2))
        browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--previous", type=Path)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--cycles", type=int, default=100)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    builds = {"dev": args.baseline.resolve(), "candidate": BUILD}
    if args.previous:
        builds["previous"] = args.previous.resolve()
    if len(set(builds.values())) != len(builds) or args.repeats < 1 or args.cycles < 0:
        parser.error("Use distinct builds, at least one pair and nonnegative cycles")
    compare(builds, args.repeats, args.cycles, args.output)
