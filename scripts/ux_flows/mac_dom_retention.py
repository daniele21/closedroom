"""Audit whether growing Chromium DOM counters reproduce without locator/route instrumentation."""
import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import subprocess

import psutil

from playwright.sync_api import sync_playwright
from uxrun import ROOT, BUILD, _port, fixture_page
from project_benchmark import heap_mib

# One browser evaluation per block; no per-navigation locator/element handle.
BLOCK = """async ({start, end}) => {
  const frame = () => new Promise(resolve => requestAnimationFrame(resolve));
  async function wait(find) {
    const until = performance.now() + 15000;
    while (performance.now() < until) {
      const node = find();
      if (node?.getClientRects().length) return node;
      await frame();
    }
    throw new Error('Direct navigation timed out at ' + location.hash);
  }
  async function click(selector) { (await wait(() => document.querySelector(selector))).click(); }
  for (let i = start; i <= end; i++) {
    if (i % 10 === 0 || i === 0) {
      if (i !== 0) await click('.workspace-brand');
      await wait(() => document.querySelector('[data-tour="today-meetings"]'));
      await click('[data-tour="nav-projects"]');
    }
    const p = String(i % 10).padStart(2, '0');
    const button = () => [...document.querySelectorAll('[data-tour="project-sidebar"] button')]
      .find(node => node.innerText.includes('Project ' + p));
    (await wait(button)).click();
    await wait(() => document.querySelector('[aria-label="Open meeting: Meeting ' + p + '-00"]'));
    await frame();
  }
  return document.querySelectorAll('*').length;
}"""


@contextmanager
def served_page(browser, build):
    env = dict(os.environ, UX_FIXTURE_STATIC_ROOT=str(build))
    with subprocess.Popen(["node", "scripts/browser_project_loading_e2e.mjs", "--fixture-only"],
                          cwd=ROOT, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          text=True, bufsize=1) as proc:
        try:
            origin = f"http://127.0.0.1:{_port(proc)}"
            page = browser.new_page(locale="en-US", viewport={"width": 1360, "height": 840})
            errors = []
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            page.add_init_script("localStorage.setItem('ui_lang','en')")
            try:
                yield page, origin
                if errors:
                    raise RuntimeError(errors)
            finally:
                page.close()
        finally:
            proc.terminate()


def measure(page, session, browser_cdp, cycle):
    page.wait_for_timeout(250)
    heap = heap_mib(session)
    pids = {item["id"] for item in browser_cdp.send("SystemInfo.getProcessInfo")["processInfo"] if item["id"] > 0}
    resident = []
    for pid in pids:
        try:
            resident.append(psutil.Process(pid).memory_info().rss)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    if not resident:
        raise RuntimeError("Browser RSS unavailable")
    traffic = page.evaluate("async () => await (await fetch('/__e2e/metrics')).json()")
    return {"cycle": cycle, "heap_mib": heap,
            "chrome_rss_mib": round(sum(resident) / 2**20, 2),
            "chrome_sampled": len(resident), "chrome_expected": len(pids),
            "requests": sum(traffic["calls"].values()), "bytes": sum(traffic["bytes"].values()),
            "attached_elements": page.evaluate("document.querySelectorAll('*').length"),
            **session.send("Memory.getDOMCounters")}


def sample(runtime, build, mode, cycles):
    with runtime.chromium.launch(executable_path=os.environ["CHROME_BINARY"]) as browser:
        browser_cdp = browser.new_browser_cdp_session()
        fixture = served_page(browser, build) if mode == "direct_static" else fixture_page(browser, "project_loading", build=build)
        with fixture as (page, origin):
            page.goto(origin + "/#home", wait_until="domcontentloaded")
            # Establish the same warm project state as the original stress test.
            page.evaluate(BLOCK, {"start": 0, "end": 0})
            session = page.context.new_cdp_session(page)
            samples = [measure(page, session, browser_cdp, 0)]
            for start in range(1, cycles + 1, 50):
                page.evaluate(BLOCK, {"start": start, "end": start + 49})
                samples.append(measure(page, session, browser_cdp, start + 49))
            page.wait_for_timeout(5000)
            samples.append(measure(page, session, browser_cdp, "settled"))
            return samples


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--cycles", type=int, default=200)
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--mode", choices=("both", "direct_static", "direct_route"), default="both")
    args = parser.parse_args()
    if args.cycles <= 0 or args.cycles % 50 or args.repeats < 1:
        parser.error("Use positive cycles in multiples of 50 and at least one pair")
    builds = {"dev": args.baseline.resolve(), "candidate": BUILD}
    rows = []
    modes = ("direct_route", "direct_static") if args.mode == "both" else (args.mode,)
    for mode in modes:
        for iteration in range(args.repeats):
            order = list(builds) if iteration % 2 == 0 else list(reversed(builds))
            for key in order:
                with sync_playwright() as runtime:
                    row = {"variant": key, "mode": mode, "pair": iteration + 1,
                           "samples": sample(runtime, builds[key], mode, args.cycles)}
                rows.append(row)
                print("MAC_DOM_RETENTION", json.dumps(row), flush=True)
                args.output.write_text(json.dumps(rows, indent=2))
    print("MAC_DOM_RETENTION_COMPLETE", flush=True)
