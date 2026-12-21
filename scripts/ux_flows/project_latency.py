"""Chromium-clock Project readiness, excluding Playwright polling and transport."""
import argparse
import json
import os
from pathlib import Path
from statistics import median

from playwright.sync_api import sync_playwright
from project_benchmark import metrics
from uxrun import BUILD, fixture_page

# Observe two painted states independently: a real selectable project button,
# and a row in the selected project's timeline, not a skeleton or blank heading.
CLICK_AND_READY = """(button, project) => new Promise((resolve, reject) => {
  const started = performance.now();
  let sidebarAt = null;
  let rowAt = null;
  const visible = node => !!node?.getClientRects().length;
  const id = `Meeting ${project}-00`;
  const row = `[data-tour=project-timeline] [aria-label="Open meeting: ${id}"]`;
  button.click();
  const check = () => {
    if (performance.now() - started > 15000) { reject(new Error('Project readiness timed out')); return; }
    const sidebar = document.querySelector('[data-tour=project-sidebar]');
    const target = Array.from(sidebar?.querySelectorAll('button') || [])
      .find(node => visible(node) && node.innerText.includes(`Project ${project}`));
    if (sidebarAt === null && target) sidebarAt = performance.now() - started;
    if (rowAt === null && visible(document.querySelector(row))) rowAt = performance.now() - started;
    if (sidebarAt !== null && rowAt !== null) {
      requestAnimationFrame(() => resolve({sidebar_ms: sidebarAt, rows_ms: rowAt}));
    } else requestAnimationFrame(check);
  };
  requestAnimationFrame(check);
})"""


def sample(browser, build, warm):
    with fixture_page(browser, "project_loading", build=build) as (page, origin):
        page.goto(origin + "/#home", wait_until="domcontentloaded")
        nav = page.locator('[data-tour="nav-projects"]')
        nav.wait_for(timeout=15000)
        if warm:
            # Same natural dwell in both builds: intent + idle prefetch may complete.
            nav.hover()
            page.wait_for_timeout(1100)
        before = metrics(page)["calls"]
        result = nav.evaluate(CLICK_AND_READY, "00")
        sidebar = page.locator('[data-tour="project-sidebar"]')
        first = sidebar.get_by_role("button").filter(has_text="Project 01")
        result["first_switch_ms"] = first.evaluate(CLICK_AND_READY, "01")["rows_ms"]
        previous = sidebar.get_by_role("button").filter(has_text="Project 00")
        result["warm_switch_ms"] = previous.evaluate(CLICK_AND_READY, "00")["rows_ms"]
        result["prefetched_before_click"] = bool(before["project-summaries"])
        result["before_click"] = dict(before)
        return {key: round(value, 2) if isinstance(value, float) else value for key, value in result.items()}


def compare(baseline, repeats, output):
    builds = {"dev": baseline, "candidate": BUILD}
    result = {}
    with sync_playwright() as runtime:
        browser = runtime.chromium.launch(executable_path=os.getenv("CHROME_BINARY"))
        for mode in ("cold", "hover_idle"):
            samples = {key: [] for key in builds}
            for i in range(repeats + 1):
                order = list(builds) if i % 2 == 0 else list(reversed(builds))
                for key in order:
                    row = sample(browser, builds[key], mode == "hover_idle")
                    if mode == "cold" and row["prefetched_before_click"]:
                        # A cold measurement requires there was no project prefetch.
                        raise AssertionError(f"Not a cold sample: {row}")
                    print(mode, key, "warmup" if not i else i, row, flush=True)
                    if i:
                        samples[key].append(row)
            result[mode] = {key: {"samples": rows, "summary": {
                field: {"median": round(median(row[field] for row in rows), 2),
                        "min": min(row[field] for row in rows), "max": max(row[field] for row in rows)}
                for field in ("sidebar_ms", "rows_ms", "first_switch_ms", "warm_switch_ms")},
                "prefetched": sum(row["prefetched_before_click"] for row in rows)} for key, rows in samples.items()}
            print(mode, {key: data["summary"] for key, data in result[mode].items()}, flush=True)
            output.write_text(json.dumps({"chromium": browser.version, "repeats": repeats, "result": result}, indent=2))
        browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--repeats", type=int, default=6)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.repeats < 1 or args.baseline.resolve() == BUILD:
        parser.error("Use distinct builds and at least one pair")
    compare(args.baseline.resolve(), args.repeats, args.output)
