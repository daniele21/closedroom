"""List navigation and project assignment against synthetic meetings."""
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import expect

from uxrun import run


def back(page):
    page.locator('[data-workspace-page="meeting"] button:has(.lucide-arrow-left)').first.click()


def template(page):
    return page.evaluate("async () => (await fetch('/v1/meetings/archive-source-meeting')).json()")


def today(page):
    recent = page.evaluate("async () => (await (await fetch('/v1/meetings')).json()).items[0]")
    page.route(f"**/v1/meetings/{recent['id']}", lambda route: route.fulfill(json=recent))
    row = page.locator('[data-return-row=today]').first
    row.wait_for()
    expect(page.locator("[data-record-shortcut]")).to_be_visible()
    period = page.get_by_role('button', name='Period:')
    period.click()
    expect(period).to_have_attribute('aria-controls', 'dashboard-period-menu')
    page.get_by_role("menuitemradio", name="This week").click()
    label = period.inner_text()
    row.scroll_into_view_if_needed()
    position = page.evaluate("scrollY")
    row.click()
    back(page)
    expect(row).to_be_focused()
    assert period.inner_text() == label
    assert abs(page.evaluate("scrollY") - position) < 8


def quick(page):
    page.locator('[data-return-row=today]').first.wait_for()
    page.keyboard.press("Control+k")
    search = page.locator("#dashboard-meeting-search")
    search.fill("sequoia")
    row = page.locator('[data-return-row=quick]').filter(has_text="Archive source meeting")
    row.click()
    back(page)
    expect(row).to_be_focused()
    expect(search).to_have_value("sequoia")
    page.keyboard.press("Escape")
    expect(search).to_be_hidden()


def library(page, archive=False):
    data = template(page)
    restored = set()

    def detail(key):
        recording = dict(data["recording"], id=key, title=f"Entry {key}")
        if archive and key not in restored:
            recording["archived_at"] = "2026-03-01T10:00:00Z"
        return dict(data, id=key, recording=recording)

    def serve(route):
        url = urlsplit(route.request.url)
        query = parse_qs(url.query)
        if url.path.endswith("/restore"):
            key = url.path.split("/")[-2]
            restored.add(key)
            return route.fulfill(json=detail(key)["recording"])
        if url.path not in {"/v1/meetings", "/v1/meeting-summaries"}:
            return route.fulfill(json=detail(url.path.split("/")[-1]))
        number = int(query.get("page", ["1"])[0])
        limit = int(query.get("limit", ["25"])[0])
        items = [detail(str(i)) for i in range(1, 41) if str(i) not in restored]
        route.fulfill(json=dict(items=items[(number-1)*limit:number*limit], total=len(items),
                                page=number, limit=limit, has_more=number*limit < len(items)))

    page.route("**/v1/meetings*", serve)
    page.route("**/v1/meeting-summaries*", serve)
    page.route("**/v1/meetings/**", serve)
    if archive:
        page.locator('[data-archived-meetings=true]').click()
    search = page.get_by_role("searchbox")
    search.fill("Entry")
    page.get_by_role("button", name="Load more").click()
    rows = page.locator('[data-return-row=library]')
    row = rows.filter(has_text="Entry 35")
    row.click()
    if archive:
        page.locator('[data-meeting-archive-action]').click()
        expect(page.locator('[data-meeting-archive-action]')).to_have_text("Archive")
        assert restored == {"35"}
    back(page)
    expect(search).to_have_value("Entry")
    expect(rows.filter(has_text="Entry 36" if archive else "Entry 35")).to_be_focused()
    expect(rows).to_have_count(39 if archive else 40)


def projects(page):
    row = page.locator('[data-return-row=project]').first
    row.wait_for()
    title = page.locator('[data-tour=project-situation] h1')
    name = title.inner_text()
    row.click()
    back(page)
    expect(title).to_have_text(name)
    expect(row).to_be_focused()


def reassign(page):
    data = template(page)
    source = "North"
    destination = "South"
    moved = []

    def group(name, keys):
        def item(key):
            return dict(recording=dict(data["recording"], id=key, title=key, project_name=name),
                        transcription=data["transcription"], analysis_runs=[
                            dict(id=key, status="completed", analysis_type="meeting_brief",
                                 result_markdown=f"Digest for {key}")])
        return dict(name=name, items=[item(key) for key in keys], is_unassigned=False)

    def serve(route):
        items = [group(destination, ["Other", *moved]), group(source, [
            key for key in (data["id"], "Next") if key not in moved])]
        items = [project for project in items if project["items"]]
        path = urlsplit(route.request.url)
        if path.path.endswith("/project-summaries"):
            return route.fulfill(json={"items": [
                {"name": project["name"], "is_unassigned": project["is_unassigned"],
                 "meeting_count": len(project["items"]),
                 "latest_meeting_at": project["items"][0]["recording"]["created_at"]}
                for project in items]})
        if path.path.endswith("/project-overview"):
            name = parse_qs(path.query)["name"][0]
            project = next((project for project in items if project["name"] == name), None)
            return route.fulfill(json={"project": project}, status=200 if project else 404)
        return route.fulfill(json=dict(items=items))

    def save(route):
        assert route.request.method == "PATCH"
        assert route.request.post_data_json == {"project_name": destination}
        key = urlsplit(route.request.url).path.split("/")[-1]
        moved.append(key)
        route.fulfill(json=dict(data["recording"], id=key, project_name=destination))

    page.route("**/v1/projects", serve)
    page.route("**/v1/project-summaries", serve)
    page.route("**/v1/project-overview?*", serve)
    page.route("**/v1/recordings/*", save)
    page.locator('[data-tour=nav-projects]').click()
    sidebar = page.locator('[data-tour=project-sidebar]')
    sidebar.get_by_role("button").filter(has_text=source).click()
    digest = page.locator('[data-return-row=digest]').filter(has_text=data["id"])
    digest.click()
    back(page)
    expect(digest).to_be_focused()
    move = page.get_by_role("button", name="Project", exact=True).first
    move.click()
    form = page.locator("[data-project-assignment]")
    expect(form).to_be_visible()
    page.keyboard.press("Escape")
    expect(form).to_be_hidden()
    assert not moved
    move.click()
    form.get_by_role("button", name=destination).click()
    form.locator('[type=submit]').click()
    expect(page.locator('[data-return-row=project][aria-label="Open meeting: Next"]')).to_be_focused()
    expect(digest).to_have_count(0)
    expect(page.locator('[data-tour=project-situation] h1')).to_have_text(source)
    assert moved == [data["id"]]

    # Reassigning the final meeting can remove a project derived from recordings.
    move.click()
    form.get_by_role("button", name=destination).click()
    form.locator('[type=submit]').click()
    expect(page.locator('[data-tour=project-situation] h1')).to_have_text(destination)
    expect(page.locator('[data-return-row=project][aria-label="Open meeting: Next"]')).to_be_focused()
    assert moved == [data["id"], "Next"]


if __name__ == "__main__":
    run(1, "archive_search", "#home", today, "Today period, position and focus")
    run(5, "archive_search", "#home", quick, "Quick search round trip")
    run(6, "archive_search", "#meetings", library, "Two pages and selection")
    run(7, "archive_search", "#meetings", lambda p: library(p, True), "Restore and focus next row")
    run(8, "archive_search", "?demo=true#projects", projects, "Timeline return")
    run(10, "archive_search", "#home", reassign, "Project digest and reassignment")
