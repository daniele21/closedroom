"""Saved meeting journeys. All audio and meeting content are synthetic."""
from io import BytesIO
import re
import wave

from playwright.sync_api import expect

from uxrun import run


def button(page, name):
    return page.get_by_role("button", name=name, exact=True).first


def tab(page, name):
    item = page.locator("#meeting-tab-" + name)
    item.click()
    expect(item).to_have_attribute("aria-selected", "true")


def back(page):
    page.locator('[data-workspace-page="meeting"] section button:has(.lucide-arrow-left)').first.click()


def transcribe(page):
    title = "Prepare notes reconnect review"
    page.get_by_text(title).first.wait_for()
    row = page.evaluate("""async () => {
        const m = await (await fetch('/v1/meetings/e2e-prepare-meeting')).json();
        m.created_at = m.recording.created_at = new Date().toISOString();
        return m;
    }""")
    page.route(re.compile(r"/v1/(?:meetings|meeting-summaries)(?:\?|$)"),
               lambda route: route.fulfill(json={"items": [row], "total": 1}))
    page.goto(page.url.split("#")[0] + "#home")
    page.get_by_text(title).first.click()
    tab(page, "transcript")
    button(page, "Transcribe call").click()
    page.get_by_text("Transcript ready before notes.", exact=False).first.wait_for()
    back(page)
    page.get_by_text(title).first.wait_for()
    expect(page.locator(".workspace-new-meeting")).to_be_enabled()


def direct(page):
    tab(page, "analysis")
    button(page, "Open full transcript").click()
    expect(page.locator("#meeting-tab-transcript")).to_have_attribute("aria-selected", "true")
    back(page)
    page.wait_for_url("**/#meetings")


def prepare(page):
    button(page, "Transcribe and summarize").click()
    page.get_by_text("Transcript ready before notes.", exact=False).first.wait_for()
    page.reload()
    page.get_by_text("Synthetic notes model failure", exact=False).first.wait_for()
    button(page, "Resume processing").click()
    page.get_by_text("Release validation is the key decision.", exact=False).first.wait_for()
    expect(page.locator("#meeting-tab-analysis")).to_have_attribute("aria-selected", "true")


def audio(route):
    stream = BytesIO()
    with wave.open(stream, "wb") as file:
        file.setparams((1, 1, 8000, 0, "NONE", "NONE"))
        file.writeframes(b"\x80" * (65 * 8000))
    data = stream.getvalue()
    offset = int(route.request.headers.get("range", "bytes=0-").split("=")[1].split("-")[0])
    route.fulfill(status=206, content_type="audio/wav", body=data[offset:],
                  headers={"Accept-Ranges": "bytes", "Content-Range": f"bytes {offset}-{len(data)-1}/{len(data)}"})


def speaker(page):
    def mapped(route):
        meeting = route.fetch().json()
        transcript = meeting["transcription"]
        transcript["segments"][0].update(track_id="system", provider_speaker="system:S1")
        transcript["source_tracks"] = [{"id": "system", "label": "Computer"}]
        transcript["stats"]["speaker_attribution"] = {"mappings": [
            dict(speaker_cluster="system:S1", speaker_group="system:S1",
                 display_name="Speaker 1", status="unassigned", transcript_segment_count=1)]}
        route.fulfill(json=meeting)

    page.route("**/v1/meetings/e2e-meeting", mapped)
    page.reload()
    page.route("**/v1/recordings/e2e-meeting/**/audio", audio)
    page.route("**/v1/recordings/e2e-meeting/audio", audio)
    tab(page, "transcript")
    button(page, "Verify voice").click()
    page.get_by_role("button", name=re.compile(r"^Play sample · \d+s$")).click()
    page.wait_for_function("Array.from(document.querySelectorAll('audio')).some(a => a.currentTime > 0)")
    tab(page, "transcript")
    expect(page.locator("[data-transcript-turn]").first).to_contain_text("Decision: ship")


def summary(page):
    def supply(route):
        meeting = route.fetch().json()
        brief = dict(id="brief", recording_id=meeting["id"], status="completed", analysis_type="meeting_brief",
                     result_markdown="Review the launch plan.", created_at=1788627601)
        route.fulfill(json={**meeting, "analysis_runs": [brief], "latest_analysis": {"meeting_brief": brief}})

    page.route("**/v1/meetings/e2e-meeting", supply)
    page.reload()
    tab(page, "analysis")
    page.get_by_text("Review the launch plan.", exact=False).first.wait_for()
    page.locator('[data-key-moment-id="synthetic-shared-key"]').click()
    button(page, "Close screenshot").click()
    expect(page.locator("#meeting-tab-analysis")).to_have_attribute("aria-selected", "true")
    page.get_by_text("Review the launch plan.", exact=False).first.wait_for()

    expect(page.get_by_role("group", name="Available results")).to_have_count(0)

    def structured(route):
        meeting = route.fetch().json()
        action = dict(item_id="a1", text="Draft the brief", generated_hash="test", source_refs=[])
        generated = dict(summary=dict(text="Review the launch plan."), actions=[action], decisions=[], risks=[])
        result = dict(schema=dict(id="closedroom.meeting_notes", version=2), generated=generated,
                      effective={**generated, "actions": [{**action, "text": "Updated task"}]})
        brief = dict(id="brief", recording_id=meeting["id"], status="completed", analysis_type="meeting_brief",
                     result=result, created_at=1788627601)
        minutes = {**brief, "id": "minutes", "analysis_type": "meeting_minutes",
                   "result": None, "result_markdown": "Review minutes."}
        route.fulfill(json={**meeting, "analysis_runs": [brief, minutes],
                            "latest_analysis": {"meeting_brief": brief, "meeting_minutes": minutes}})

    page.route("**/v1/meetings/e2e-meeting", structured)
    page.set_viewport_size({"width": 640, "height": 480})
    page.reload()
    tab(page, "analysis")
    button(page, "Actions · 1").press("Enter")
    expect(page.get_by_role("heading", name="Actions · 1")).to_be_focused()
    notes = page.locator("[data-structured-notes]")
    expect(notes).to_contain_text("Updated task")
    expect(notes).to_contain_text("Owner: Not specified")
    expect(notes.get_by_role("heading", name="Decisions · 0")).to_have_count(0)
    button(page, "Minutes").click()
    expect(button(page, "Minutes")).to_have_attribute("aria-pressed", "true")
    expect(page.get_by_text("Review minutes.", exact=True)).to_be_visible()
    button(page, "Brief").click()
    expect(notes).to_be_visible()


def timeline(page):
    def timed_text(route):
        meeting = route.fetch().json()
        transcript = meeting["transcription"]
        segments = [{**transcript["segments"][0], "id": i, "start": i, "end": i + 1,
                     "text": f"Timed turn {i}."} for i in range(60)]
        transcript["segments"] = segments
        route.fulfill(json=meeting)

    note = dict(note_id="sample", timestamp=9.25, sequence=0, recording_id="e2e-meeting", text="Sample note")
    page.route("**/v1/meetings/e2e-meeting", timed_text)
    page.route("**/v1/recordings/e2e-meeting/notes",
               lambda route: route.fulfill(json={"items": [note], "total": 1}))
    page.route("**/v1/recordings/e2e-meeting/audio", audio)
    page.reload()
    tab(page, "analysis")
    page.locator('[data-key-moment-id="synthetic-shared-key"]').click()
    button(page, "Play in transcript").click()
    expect(page.locator('[data-screenshot-id="synthetic-shared-key"]')).to_be_focused()
    expect(page.locator('[data-transcript-segment-id="50"]')).to_be_visible()
    page.wait_for_function("""() => {
        const a = document.querySelector('#meeting-audio-player audio');
        return a && !a.paused && a.currentTime >= 50 && a.currentTime < 52;
    }""")
    page.locator('[data-meeting-user-note-id="sample"]').click()
    expect(page.locator('[data-user-note-id="sample"] button').first).to_be_focused()
    expect(page.locator('[data-transcript-segment-id="9"]')).to_be_visible()
    page.wait_for_function("""() => {
        const a = document.querySelector('#meeting-audio-player audio');
        return a && !a.paused && a.currentTime >= 9.25 && a.currentTime < 11;
    }""")


def details(page):
    tab(page, "transcript")
    disclosure = page.locator("#meeting-sources-heading button")
    expect(disclosure).to_have_attribute("aria-expanded", "false")
    moment = page.locator('[data-key-moment-id="synthetic-shared-key"]')
    expect(moment).to_be_visible()
    disclosure.press("Enter")
    expect(disclosure).to_have_attribute("aria-expanded", "true")
    expect(moment).to_contain_text("Open moment")
    disclosure.press("Space")
    expect(disclosure).to_have_attribute("aria-expanded", "false")
    expect(moment).to_be_visible()
    expect(disclosure).to_be_focused()
    button(page, "Details").click()
    page.locator('button[aria-label="Chiudi"]').first.click()
    button(page, "Rename meeting").click()
    field = page.get_by_label("Meeting title", exact=True)
    field.fill("Updated title")
    field.press("Enter")
    page.get_by_text("Updated title", exact=True).first.wait_for()
    expect(page.locator("#meeting-tab-transcript")).to_have_attribute("aria-selected", "true")
    page.route("**/v1/meetings/e2e-meeting/archive",
               lambda route: route.fulfill(json={"id": "e2e-meeting", "archived_at": "2026-09-05T13:00:00Z"}))
    button(page, "Archive").click()
    page.wait_for_url("**/#meetings")


def advanced(page):
    page.route("**/v1/recordings/e2e-meeting/audio", audio)
    tab(page, "transcript")
    button(page, "Details").click()
    button(page, "Advanced transcription").click()
    page.wait_for_url("**/#transcription/**")
    page.get_by_text("Quarterly launch review", exact=False).first.wait_for()
    page.click("[data-source-back]")
    expect(page.locator("#meeting-tab-transcript")).to_have_attribute("aria-selected", "true")
    expect(page.locator("[data-transcript-turn]").first).to_contain_text("Decision: ship")


def compact_demand(page):
    page.set_viewport_size({"width": 900, "height": 680})
    reads = []
    reconciliations = []
    def compact(route):
        meeting = route.fetch().json()
        meeting['transcription'].pop('segments', None)
        meeting['transcription'].pop('source_tracks', None)
        brief = dict(id='compact-brief', recording_id=meeting['id'], status='completed',
                     analysis_type='meeting_brief', result_markdown='Compact primary note\n\n' + '\n\n'.join('Evidence paragraph ' + str(i) for i in range(60)),
                     created_at=1788627601)
        route.fulfill(json={**meeting, 'analysis_runs': [brief], 'latest_analysis': {'meeting_brief': brief}})
    def read_turns(route):
        reads.append(1)
        route.continue_()
    def reconcile(route):
        reconciliations.append(1)
        route.fulfill(json={'status': 'no_verified_diarization', 'linked_segments': 0})
    page.route('**/v1/meetings/e2e-meeting', compact)
    page.route('**/v1/recordings/e2e-meeting/screenshots', lambda route: route.fulfill(json={'items': [], 'total': 0}))
    page.route('**/v1/transcriptions/e2e-transcription', read_turns)
    page.route('**/v1/transcriptions/e2e-transcription/speaker-review/auto-link', reconcile)
    page.reload()
    expect(page.get_by_text('Compact primary note', exact=True)).to_be_visible()
    expect(page.locator('#meeting-tab-analysis')).to_have_attribute('aria-selected', 'true')
    companion = page.locator('[data-meeting-transcript-companion]')
    expect(companion).to_be_attached()
    assert companion.bounding_box()['y'] > 780, 'Reference transcript must be below the near-viewport threshold'
    assert not reads and not reconciliations, 'Hidden reference transcript started rich reads or reconciliation'
    companion.scroll_into_view_if_needed()
    expect(companion.locator('[data-transcript-turn]').first).to_contain_text('Decision: ship')
    assert len(reads) == 1 and len(reconciliations) == 1, (reads, reconciliations)
    page.locator('#meeting-tab-transcript').click()
    expect(page.locator('[data-transcript-turn]').first).to_contain_text('Decision: ship')
    assert len(reads) == 1
    page.goto(page.url.split('#')[0] + '#home')
    page.goto(page.url.split('#')[0] + '#meeting/e2e-meeting')
    expect(page.locator('#meeting-tab-analysis')).to_have_attribute('aria-selected', 'true')
    page.locator('#meeting-tab-transcript').click()
    expect(page.locator('[data-transcript-turn]').first).to_contain_text('Decision: ship')
    assert len(reads) == 1 and len(reconciliations) == 2, (reads, reconciliations)


if __name__ == "__main__":
    run(4, "meeting_preparation", "#meeting/e2e-prepare-meeting", transcribe, "Transcribe today's meeting")
    run(14, "saved_meeting", "#meeting/e2e-meeting", direct, "Direct link fallback")
    run(15, "meeting_preparation", "#meeting/e2e-prepare-meeting", prepare, "Resume after reconnect")
    run(16, "saved_meeting", "#meeting/e2e-meeting", speaker, "Speaker audio and transcript")
    run(17, "saved_meeting", "#meeting/e2e-meeting", summary, "Preserve summary when opening evidence")
    run(18, "saved_meeting", "#meeting/e2e-meeting", timeline, "Timed markers across transcript pages")
    run(19, "saved_meeting", "#meeting/e2e-meeting", details, "Rename and archive")
    run(21, "saved_meeting", "#meeting/e2e-meeting", advanced, "Leave advanced configuration")
    run(35, "saved_meeting", "#meeting/e2e-meeting", compact_demand, "Compact meeting demand and cache reuse")
