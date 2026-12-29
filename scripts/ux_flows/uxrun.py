"""One isolated Chromium context and synthetic service per UX scenario."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
from selectors import DefaultSelector, EVENT_READ
import subprocess
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
BUILD = Path(os.environ.get("UXBUILD", ROOT / "src/local_asr_server/static")).resolve()


def _port(process):
    with DefaultSelector() as selector:
        selector.register(process.stdout, EVENT_READ)
        # A buffered readline can consume both a diagnostic and UX_PORT, leaving
        # the file descriptor silent while the fixture waits for its client.
        pending = b""
        while selector.select(timeout=15):
            chunk = os.read(process.stdout.fileno(), 4096)
            if not chunk:
                break
            *lines, pending = (pending + chunk).split(b"\n")
            for line in lines:
                if line.startswith(b"UX_PORT="):
                    return int(line.split(b"=", 1)[1])
    raise RuntimeError("Synthetic service did not start")


@contextmanager
def fixture_page(browser, fixture, *, build=BUILD, release_failure=False, lang="en"):
    """Serve one build and synthetic API on a fresh isolated origin."""
    if not (build / "index.html").is_file():
        raise FileNotFoundError(f"Build frontend first or set UXBUILD ({build})")
    name = "record_while_ai_busy" if fixture == "detection" else fixture
    if name == "empty":
        name = "workspace_coherence"
    cmd = ["node", f"scripts/browser_{name}_e2e.mjs", "--fixture-only"]
    if release_failure:
        cmd.append("--release-failure")
    env = dict(os.environ, CLOSEDROOM_MEETING_DETECTION_E2E=str(int(fixture == "detection")))
    with subprocess.Popen(cmd, cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          text=True, bufsize=1, env=env) as process:
        try:
            origin = f"http://127.0.0.1:{_port(process)}"

            def respond(request):
                url = urlsplit(request.request.url)
                if f"{url.scheme}://{url.netloc}" != origin:
                    return request.abort()
                asset = (build / (url.path.lstrip("/") or "index.html")).resolve()
                if asset.is_relative_to(build) and asset.is_file():
                    return request.fulfill(path=asset)
                if fixture == "empty":
                    return request.fulfill(json={"items": [], "active_count": 0, "queue_depth": 0,
                                                 "capture_blocked": False, "default_model": "synthetic"})
                return request.continue_()

            page = browser.new_page(locale={"en": "en-US", "it": "it-IT"}[lang], viewport={"width": 1360, "height": 840})
            try:
                page.set_default_timeout(7000)
                page.add_init_script(f"localStorage.setItem('ui_lang',{json.dumps(lang)})")
                page.route("**/*", respond)
                errors = []
                page.on("pageerror", lambda exc: errors.append(str(exc)))
                yield page, origin
                if errors:
                    raise RuntimeError(errors)
            finally:
                page.close()
        finally:
            process.terminate()


def run(number, fixture, route, case, description, *, lang="en"):
    with sync_playwright() as runtime:
        browser = runtime.chromium.launch(executable_path=os.getenv("CHROME_BINARY"))
        with fixture_page(browser, fixture, release_failure=number == 15, lang=lang) as (page, origin):
            page.goto(f"{origin}/{route}")
            case(page)
        browser.close()
    print(f"PASS {number:02} {description}", flush=True)
