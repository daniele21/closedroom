"""One isolated Chromium context and synthetic service per UX scenario."""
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
        while selector.select(timeout=15):
            line = process.stdout.readline()
            if not line:
                break
            if line.startswith("UX_PORT="):
                return int(line.split("=")[1])
    raise RuntimeError("Synthetic service did not start")


def run(number, fixture, route, case, description):
    if not (BUILD / "index.html").is_file():
        raise FileNotFoundError(f"Build frontend first or set UXBUILD ({BUILD})")
    name = "record_while_ai_busy" if fixture == "detection" else fixture
    if name == "empty":
        name = "workspace_coherence"
    cmd = ["node", f"scripts/browser_{name}_e2e.mjs", "--fixture-only"]
    if number == 15:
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
                asset = (BUILD / (url.path.lstrip("/") or "index.html")).resolve()
                if asset.is_relative_to(BUILD) and asset.is_file():
                    return request.fulfill(path=asset)
                if fixture == "empty":
                    return request.fulfill(json={"items": [], "active_count": 0, "queue_depth": 0,
                                                 "capture_blocked": False, "default_model": "synthetic"})
                return request.continue_()

            with sync_playwright() as runtime:
                browser = runtime.chromium.launch(executable_path=os.getenv("CHROME_BINARY"))
                page = browser.new_page(locale="en-US", viewport={"width": 1360, "height": 840})
                page.set_default_timeout(7000)
                page.add_init_script("localStorage.setItem('ui_lang','en')")
                page.route("**/*", respond)
                errors = []
                page.on("pageerror", lambda exc: errors.append(str(exc)))
                page.goto(f"{origin}/{route}")
                case(page)
                if errors:
                    raise RuntimeError(errors)
                browser.close()
            print(f"PASS {number:02} {description}", flush=True)
        finally:
            process.terminate()
