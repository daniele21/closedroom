"""Demand-driven project loads, late responses, warm reuse and busy prefetch guard."""
from collections import Counter

from playwright.sync_api import expect

from project_benchmark import metrics, ready, switch
from uxrun import run


def project_requests(page):
    return Counter({name: count for name, count in metrics(page)["calls"].items()
                    if name.startswith("project")})


def loading(page):
    page.locator('[data-tour="today-meetings"]').wait_for()
    if not project_requests(page):
        page.wait_for_event("response", predicate=lambda r: r.url.endswith("/v1/project-summaries"))
    assert project_requests(page) == {"project-summaries": 1}, project_requests(page)
    # Slow the first overview, while the sidebar remains usable.
    page.evaluate("fetch('/__e2e/delay-project?name=Project%2000&ms=1600',{method:'POST'})")
    with page.expect_request(lambda r: '/v1/project-overview?name=Project' in r.url):
        page.locator('[data-tour="nav-projects"]').click()
    sidebar = page.locator('[data-tour="project-sidebar"]')
    expect(sidebar.get_by_role("button").filter(has_text="Project 01")).to_be_enabled()
    expect(page.get_by_role("button", name="Open meeting: Meeting 00-00", exact=True)).to_have_count(0)
    switch(page, 1)
    page.wait_for_timeout(1700)
    expect(page.locator('[data-tour="project-situation"] h1')).to_have_text("Project 01")
    expect(page.get_by_role("button", name="Open meeting: Meeting 00-00", exact=True)).to_have_count(0)
    after_late = project_requests(page)
    assert after_late["project-summaries"] == after_late["project-overview:Project 01"] == 1
    assert after_late["projects"] == 0
    # Foreground retry of the cancelled request and previously loaded overview reuse.
    page.evaluate("fetch('/__e2e/delay-project?name=Project%2000&ms=0',{method:'POST'})")
    switch(page, 0)
    switch(page, 1)
    after_warm = project_requests(page)
    assert after_warm["project-summaries"] == after_warm["project-overview:Project 01"] == 1
    assert after_warm["project-overview:Project 00"] in {1, 2}
    assert set(after_warm) == {"project-summaries", "project-overview:Project 00", "project-overview:Project 01"}


def busy(page):
    # Reopen with a known busy snapshot, before any intent or idle prefetch.
    page.route("**/v1/activities", lambda route: route.fulfill(json={"items": [], "active_count": 1,
                                                                    "queue_depth": 0, "capture_blocked": True}))
    page.reload()
    page.locator(".workspace-brand").click()
    page.locator('[data-tour="today-meetings"]').wait_for()
    nav = page.locator('[data-tour="nav-projects"]')
    nav.hover()
    page.wait_for_timeout(1250)
    # Explicit navigation cannot be starved by the speculative guard.
    assert not project_requests(page), project_requests(page)
    nav.click()
    ready(page, 0)
    assert project_requests(page) == {"project-summaries": 1, "project-overview:Project 00": 1}


if __name__ == "__main__":
    run(33, "project_loading", "#home", loading, "Sidebar before details, stale response, cache warm reuse")
    run(34, "project_loading", "#settings", busy, "No speculative reads during active capture/AI; explicit visit works")
