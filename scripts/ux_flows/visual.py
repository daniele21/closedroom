"""Responsive hierarchy and controls with both workspace color schemes."""
from uxrun import run

# Check the narrowest two-sidebar layout as well as a large and compact window.
SIZES = [(1280, 800, 1), (1024, 700, 1), (900, 600, 1), (640, 480, 1), (640, 480, 2)]
TITLES = {
    "meetings": "[data-meetings-page] header h1",
    "activities": "[data-activities-page] header h1",
    "settings": "[data-workspace-page=settings] header h1",
    "analysis": "[data-document-results] header h1",
    "projects": "[data-tour=project-situation] h1",
}


def check_pages(page):
    base = page.url.split("#")[0]
    for route, selector in TITLES.items():
        # Demo supplies a populated timeline. Documents need the ordinary local service.
        url = base + ("?demo=true" if route == "projects" else "") + "#" + route
        page.goto(url)
        title = page.locator(selector).first
        title.wait_for()
        page.add_style_tag(content="*,*::before,*::after{transition:none!important;animation:none!important}")
        if route == "settings":
            page.locator("#settings-recordings-dir").wait_for()
        if route == "projects":
            page.locator("[data-return-row=project]").first.wait_for()
        for theme in ("light", "dark"):
            page.evaluate("theme => document.documentElement.dataset.theme = theme", theme)
            for width, height, scale in SIZES:
                page.set_viewport_size({"width": width, "height": height})
                page.evaluate("v => document.documentElement.style.fontSize = v", f"{scale * 100}%")
                check = title.evaluate("""heading => {
                    const content = heading.closest('.workspace-content').getBoundingClientRect();
                    const controls = [heading, ...document.querySelectorAll(
                        '[data-return-row=project], div:has(> #settings-recordings-dir) + button, '
                            + 'div:has(> #settings-transcriptions-dir) + button'
                    )];
                    return {
                        size: parseFloat(getComputedStyle(heading).fontSize),
                        clipped: controls.filter(el => {
                            const bounds = el.getBoundingClientRect();
                            const clip = el.closest('.overflow-hidden')?.getBoundingClientRect() ?? content;
                            return bounds.width === 0 || bounds.left < Math.max(content.left, clip.left) - 1
                                || bounds.right > Math.min(content.right, clip.right) + 1
                                || el.scrollWidth > el.clientWidth + 1;
                        }).map(el => el.tagName),
                    };
                }""")
                assert not check["clipped"], (route, theme, width, scale, check)
                assert 20 * scale <= check["size"] <= 24 * scale, (route, theme, width, scale, check)


    # A queue badge used to cover Settings at compact widths.
    jobs = [{"id": str(i), "type": "transcription", "status": "queued",
             "created_at": 1791970000, "source_label": f"Job {i}"} for i in range(12)]
    page.route("**/v1/activities*", lambda route: route.fulfill(json={
        "items": jobs, "active_count": 0, "queue_depth": len(jobs), "capture_blocked": False,
    }))
    page.goto(base + "#activities")
    badge = page.locator(".workspace-activity-count")
    badge.wait_for()
    for width in (320, 640, 768):
        page.set_viewport_size({"width": width, "height": 480})
        rect = badge.bounding_box()
        settings = page.locator(".workspace-settings-trigger").bounding_box()
        assert rect["x"] + rect["width"] <= settings["x"], (width, rect, settings)
        assert settings["x"] + settings["width"] <= width, (width, settings)


if __name__ == "__main__":
    run(30, "workspace_coherence", "#meetings", check_pages, "Page hierarchy and project controls")
