"""Optional accessibility gate for synthetic pages in both themes.

Install axe-core@4.10.3 into a disposable prefix outside the application.
Point AXE_CORE_PATH at its node_modules/axe-core/axe.min.js and run this file.
"""
import os
from pathlib import Path

from uxrun import run
from visual import TITLES


def scan(page, name, findings):
    page.add_style_tag(content="*,*::before,*::after{transition:none!important;animation:none!important}")
    if not page.evaluate("Boolean(window.axe)"):
        page.add_script_tag(path=os.environ["AXE_CORE_PATH"])
    for theme in ("light", "dark"):
        page.evaluate("v => document.documentElement.dataset.theme = v", theme)
        report = page.evaluate("""async () => {
            await document.fonts.ready;
            const {violations, incomplete} = await axe.run(document);
            return {
                violations: violations.map(rule => ({
                    id: rule.id, impact: rule.impact,
                    nodes: rule.nodes.map(n => [n.target, n.failureSummary])
                })),
                review: incomplete.map(r => r.id)
            };
        }""")
        print(name, theme, "manual review", report["review"], flush=True)
        for violation in report["violations"]:
            print(name, theme, violation, flush=True)
            if violation["impact"] in ("critical", "serious"):
                findings.append((name, theme, violation["id"]))


def workspace(page, findings):
    base = page.url.split("#")[0]
    page.locator(".workspace-new-meeting").wait_for()
    page.get_by_role("button", name="Import audio", exact=True).wait_for()
    scan(page, "home", findings)
    page.locator(".workspace-new-meeting").click()
    page.locator("[data-create]").first.wait_for()
    scan(page, "new", findings)
    page.keyboard.press("Escape")
    page.locator("[data-create]").first.wait_for(state="hidden")
    for route, selector in {**TITLES, "home": "[data-tour=today-summary]"}.items():
        page.goto(base + ("?demo=true" if route in ("projects", "home") else "") + "#" + route)
        page.locator(selector).first.wait_for()
        if route == "projects":
            page.locator("[data-return-row=project]").first.wait_for()
        scan(page, "populated-home" if route == "home" else route, findings)
        if route == "settings":
            page.locator('[aria-controls="settings-advanced-processing"]').click()
            page.locator('[aria-controls="settings-developer-diagnostics"]').click()
            scan(page, "advanced-settings", findings)


def meeting(page, findings):
    page.locator("#meeting-tab-transcript").click()
    page.locator("[data-transcript-turn]").first.wait_for()
    scan(page, "transcript", findings)


if __name__ == "__main__":
    if not Path(os.getenv("AXE_CORE_PATH", "")).is_file():
        raise SystemExit(__doc__)
    failures = []
    run(31, "workspace_coherence", "#home", lambda p: workspace(p, failures), "Workspace axe scan")
    run(32, "saved_meeting", "#meeting/e2e-meeting", lambda p: meeting(p, failures), "Meeting axe scan")
    if failures:
        raise SystemExit(f"Serious or critical accessibility violations: {failures}")
