"""Synthetic browser journeys. Native notifications, devices and TCC require macOS."""

from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import Page, expect

from uxrun import run


def _open_setup(page: Page, project: str = "") -> None:
    page.locator(".workspace-new-meeting").click()
    choice = page.locator('[data-create="recording"]')
    if project:
        expect(choice).to_contain_text(project)
    choice.click()
    field = page.locator("#new-meeting-project")
    expect(field).to_have_value(project)
    expect(field).to_be_hidden()
    summary = page.locator("summary").filter(has_text="Title and project")
    expect(summary).to_contain_text(project or "Optional")
    summary.press("Enter")
    expect(field).to_be_visible()
    summary.press("Space")
    expect(field).to_be_hidden()


def _state(page: Page) -> dict:
    return page.evaluate("async () => (await fetch('/__e2e/state')).json()")


def _finish(page: Page, *, notification: bool = False) -> None:
    if not notification:
        page.get_by_role("button", name="Start Recording", exact=True).click()
    expect(page.get_by_text("Preparing recording", exact=True)).to_be_visible()
    signals = page.locator("[data-recording-signals]")
    expect(signals).to_be_hidden()
    expect(page.get_by_role("button", name="Cancel", exact=True)).to_be_enabled()
    waiting = _state(page)
    assert waiting["reservationActive"] and waiting["counts"]["reservationCreate"] == 1
    assert waiting["counts"]["startCapture"] == 0
    released = page.evaluate("async () => (await fetch('/__e2e/finish-ai', {method: 'POST'})).ok")
    assert released
    stop = page.get_by_role("button", name="Stop and Save", exact=True)
    expect(stop).to_be_enabled(timeout=10_000)
    expect(signals).to_be_visible()
    expect(signals).to_contain_text("Microphone")
    expect(signals).to_contain_text("Computer")
    if notification:
        page.wait_for_function(
            """async () => (await (await fetch('/__e2e/state')).json())
               .counts.notificationFeedback.includes('recording_ready')""",
            polling=150,
        )
    stop.click()
    page.wait_for_url("**/#meeting/record-while-ai-busy-e2e")
    expect(page.get_by_text("Busy AI capture proof", exact=True).first).to_be_visible()
    state = _state(page)
    assert state["captureStopped"] and state["aiResumed"] and not state["reservationActive"]
    counts = state["counts"]
    for key in ("createRecording", "startCapture", "stopCapture", "reservationRelease"):
        assert counts[key] == 1, (key, counts)
    assert counts["notificationClaims"] == int(notification)
    if notification:
        feedback = counts["notificationFeedback"]
        assert feedback.index("preparing") < feedback.index("recording_ready")


def _back(page: Page, origin: str) -> None:
    label = {"projects": "Projects", "home": "Today", "meetings": "Meetings"}[origin]
    meeting = page.locator('[data-workspace-page="meeting"]')
    meeting.get_by_role("button", name=label, exact=True).click()
    page.wait_for_url(f"**/#{origin}")


def project(page: Page) -> None:
    projects = [{"name": name, "items": [], "is_unassigned": False} for name in ("Mars", "Venus")]
    page.route("**/v1/projects*", lambda route: route.fulfill(json={"items": projects}))
    page.route("**/v1/project-summaries", lambda route: route.fulfill(json={"items": [
        {"name": p["name"], "is_unassigned": False, "meeting_count": 0, "latest_meeting_at": None}
        for p in projects]}))
    page.route("**/v1/project-overview?*", lambda route: route.fulfill(json={"project": next(
        p for p in projects if p["name"] == parse_qs(urlsplit(route.request.url).query)["name"][0])}))

    page.locator('[data-tour="nav-projects"]').click()
    page.locator("aside").get_by_text("Venus", exact=True).click()
    _open_setup(page, "Venus")
    assert "Venus" not in page.url
    assert not page.evaluate("JSON.stringify(history.state).includes('Venus')")
    page.get_by_role("button", name="Cancel", exact=True).click()
    page.wait_for_url("**/#projects")
    _open_setup(page, "Venus")
    with page.expect_request(lambda r: r.method == "POST" and r.url.endswith("/v1/recordings")) as create:
        _finish(page)
    assert create.value.post_data_json["project_name"] == "Venus"
    _back(page, "projects")
    expect(page.get_by_role("heading", name="Venus", exact=True)).to_be_visible()
    page.locator('[data-tour="nav-home"]').click()
    _open_setup(page)


def manual(page: Page) -> None:
    _open_setup(page)
    page.get_by_role("button", name="Cancel", exact=True).click()
    page.wait_for_url("**/#home")
    counts = _state(page)["counts"]
    assert counts["createRecording"] == counts["reservationCreate"] == 0
    _open_setup(page)
    _finish(page)
    _back(page, "home")


def detected(page: Page) -> None:
    _finish(page, notification=True)
    _back(page, "meetings")


def _drag_affordance(page: Page, title: str) -> None:
    grip = page.locator('[data-overlay-drag-region="true"]')
    expect(grip).to_be_visible()
    expect(grip).to_have_attribute("title", title)
    expect(grip.locator("svg")).to_be_visible()


def overlay(page: Page) -> None:
    _drag_affordance(page, "Drag to move")
    # Recovery is independent of sound level. A quiet source must not trigger an outage.
    def send_health(state: str) -> None:
        page.evaluate("""state => {
            const channel = new BroadcastChannel('closedroom-recording');
            channel.postMessage({type:'status', isRecording:true, recordingId:'e2e-call-screenshot',
                timer:'00:05', visualCaptureLabel: state === 'healthy' ? '' : 'Private window',
                audioSourceHealth:{mic:state, system:'healthy'}});
            channel.close();
        }""", state)

    send_health("interrupted")
    context = page.locator("[data-overlay-screen-context]")
    expect(context).to_be_visible()
    expect(context).to_have_accessible_name("Periodic screen capture selected")
    expect(page.get_by_text("Private window")).to_be_hidden()
    expect(page.get_by_text("Mic · Interrupted", exact=True)).to_be_visible()
    expect(page.get_by_role("button", name="Stop recording")).to_be_visible()
    send_health("recovering")
    expect(page.get_by_text("Mic · Reconnecting", exact=True)).to_be_visible()
    send_health("healthy")
    expect(context).to_be_hidden()
    expect(page.get_by_text("Mic · Reconnecting", exact=True)).to_be_hidden()
    page.get_by_role("button", name="Show details").click()
    page.locator('[data-display-selector="true"]').click()
    page.get_by_role("option").filter(has_text="Synthetic Display 1").click()
    shot = page.locator('button[data-screenshot-action="true"]')
    shot.click()
    expect(shot).to_have_attribute("data-persisted", "true")

    action = page.locator('button[data-note-action="true"]')
    editor = page.locator('[data-note-composer="true"] textarea')
    note = "Ask Marco for updated launch numbers before Friday."
    action.click()
    editor.fill(note)
    page.locator('[data-note-close="true"]').click()
    expect(editor).to_be_hidden()
    action.click()
    expect(editor).to_have_value(note)
    editor.press("Enter")
    expect(action).to_have_attribute("data-persisted", "true")
    page.get_by_role("button", name="Stop recording").click()
    page.wait_for_url("**/#meeting/e2e-call-screenshot")
    expect(page.locator('[data-meeting-user-note-id="note-001"]')).to_contain_text(note)
    expect(page.locator('[data-meeting-screenshot-gallery="true"]')).to_be_visible()


if __name__ == "__main__":
    run(9, "record_while_ai_busy", "#home", project, "Project selection, cancellation, payload and return")
    run(11, "record_while_ai_busy", "#home", manual, "Cancel setup, wait for AI, stop and return")
    run(12, "detection", "#recording/auto/meeting-e2e-nonce-1234567890", detected, "Single notification claim and capture")
    run(13, "call_overlay_screenshot", "#overlay", overlay, "Screenshot, draft recovery and saved meeting")
    run(38, "call_overlay_screenshot", "#overlay", lambda page: _drag_affordance(page, "Trascina per spostare"),
        "Visible overlay drag handle and localized tooltip", lang="it")
