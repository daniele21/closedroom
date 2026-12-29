"""Interleaved frontend comparison of two or three production builds on Chromium."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
from statistics import median
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

from uxrun import BUILD, fixture_page
from stress import large_meeting

CASES = {
    "home": ("archive_search", "#home", "[data-tour=today-meetings]"),
    "settings": ("workspace_coherence", "#settings", "#settings-recordings-dir"),
    "transcript": ("saved_meeting", "#meeting/e2e-meeting", "#meeting-tab-transcript"),
    "recording": ("record_while_ai_busy", "#recording", "[data-recording-readiness], #new-meeting-project"),
}

# The second animation frame includes the first paint after the target appears.
READY = """selector => new Promise(resolve => {
  const deadline = performance.now() + 10000;
  const check = () => {
    if (performance.now() > deadline) {
      resolve(null);
      return;
    }
    if (!document.querySelector(selector)?.getClientRects().length) {
      requestAnimationFrame(check);
      return;
    }
    requestAnimationFrame(() => resolve(performance.now()));
  };
  check();
})"""


def sample(browser, build, name):
    fixture, hash_route, selector = CASES[name]
    with fixture_page(browser, fixture, build=build) as (page, origin):
        requests = Counter()
        page.on("request", lambda r: requests.update([urlsplit(r.url).path])
                if r.url.startswith(origin + "/v1/") else None)
        if name == "transcript":
            large_meeting(page)
        session = page.context.new_cdp_session(page)
        page.goto(origin + "/" + hash_route, wait_until="domcontentloaded")
        if name == "transcript":
            page.wait_for_function("s => !!document.querySelector(s)", arg=selector)
            page.evaluate("s => document.querySelector(s).click()", selector)
            selector = '[data-screenshot-id="stress-0"]'
        elapsed = page.evaluate(READY, selector)
        if elapsed is None:
            raise TimeoutError(f"{name} never displayed {selector}")
        result = {"ready_ms": round(elapsed, 1)}
        if name == "transcript":
            page.locator('[data-transcript-segment-id="0"]').first.wait_for()
        if name == "recording":
            page.get_by_role("button", name="Start Recording", exact=True).click()
            page.get_by_text("Preparing recording", exact=True).wait_for()
            # Exercise the actual admission policy, never bypass the busy AI queue.
            page.evaluate("fetch('/__e2e/finish-ai',{method:'POST'}).then(r=>r.ok)")
            stop = page.get_by_role("button", name="Stop and Save", exact=True)
            stop.wait_for()
            result["frame_p95_ms"] = page.evaluate("""() => new Promise(resolve => {
              const gaps = [];
              let last;
              function next(now) {
                if (last !== undefined) gaps.push(now-last);
                last = now;
                if (gaps.length < 60) requestAnimationFrame(next);
                else resolve(+gaps.sort((a,b)=>a-b)[56].toFixed(2));
              }
              requestAnimationFrame(next);
            })""")
        page.wait_for_timeout(250)
        result["api"] = sum(requests.values())
        result["requests"] = dict(requests)
        session.send("HeapProfiler.collectGarbage")
        heap = session.send("Runtime.getHeapUsage")
        result["heap_mib"] = round(heap["usedSize"] / 2**20, 2)
        result["nodes"] = page.locator("*").count()
        if name == "transcript":
            search = page.locator('[data-transcript-search], input[placeholder="Cerca nel testo..."]').first
            search.fill("t")
            page.get_by_text("1/18000", exact=True).first.wait_for()
            page.wait_for_timeout(250)
            session.send("HeapProfiler.collectGarbage")
            used = session.send("Runtime.getHeapUsage")["usedSize"]
            result["search_mib"] = round(used / 2**20, 3)
            result["search_extra_kib"] = round((used - heap["usedSize"]) / 1024, 1)
        if name == "recording":
            stop.click()
            page.wait_for_url("**/#meeting/record-while-ai-busy-e2e")
        return result


def compare(baseline, repeats, output, previous=None):
    builds = {"dev": baseline, "candidate": BUILD}
    if previous:
        builds["previous"] = previous
    results = {}
    with sync_playwright() as runtime:
        browser = runtime.chromium.launch(executable_path=os.getenv("CHROME_BINARY"))
        for name in CASES:
            rows = {key: [] for key in builds}
            for iteration in range(repeats + 1):
                order = list(builds)
                # Rotate and reverse so every build runs first and last.
                shift = iteration % len(order)
                order = order[shift:] + order[:shift]
                if previous and iteration % 2:
                    order.reverse()
                for key in order:
                    row = sample(browser, builds[key], name)
                    if iteration:  # discard one warm-up per build and scenario
                        rows[key].append(row)
            results[name] = rows
            for key, samples in rows.items():
                print(name, key, {k: round(median(s[k] for s in samples), 2)
                                  for k in samples[0] if k != "requests"}, flush=True)
            output.write_text(json.dumps({"chromium": browser.version, "samples": results}, indent=2))
        browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--previous", type=Path, help="Optional pre-optimization build")
    parser.add_argument("--repeats", type=int, default=8)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.repeats < 1 or args.baseline.resolve() == BUILD:
        parser.error("Use two distinct build directories and at least one measured pair")
    previous = args.previous.resolve() if args.previous else None
    if previous in {BUILD, args.baseline.resolve()}:
        parser.error("Use a distinct previous build")
    compare(args.baseline.resolve(), args.repeats, args.output, previous)
