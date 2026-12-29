"""M3.1 semantic palette, real processing selections and keyboard evidence checks."""
from playwright.sync_api import expect

from uxrun import run


def privacy(page):
    summary = page.locator('[data-processing-summary]')
    summary.click()
    expect(page.locator('#pref-privacy')).to_be_focused()
    page.locator('button[aria-controls="pref-models"]').click()
    choice = page.locator('select:has(option[value="speechmatics"])').first
    choice.select_option("speechmatics")
    expect(summary).to_contain_text("Speechmatics")
    expect(page.locator("[data-external-processing]")).to_contain_text("audio")
    choice.select_option("local")
    expect(summary).not_to_contain_text("Speechmatics")
    expect(page.locator("[data-storage-effective-mode]")).to_have_attribute("data-storage-effective-mode", "local")
    for theme in ("light", "dark"):
        ratios = page.evaluate("""theme => {
            document.documentElement.dataset.theme = theme;
            const style = getComputedStyle(document.documentElement);
            function luminance(key) {
                const raw = style.getPropertyValue('--' + key).trim();
                const hex = raw.length === 4 ? '#' + raw.slice(1).split('').map(c => c+c).join('') : raw;
                if (!/^#[a-f0-9]{6}$/i.test(hex)) throw Error(key + ': ' + hex);
                return hex.slice(1).match(/../g).reduce((sum, pair, i) => {
                    const x = parseInt(pair,16)/255;
                    return sum + [0.2126,0.7152,0.0722][i] *
                        (x <= 0.04045 ? x/12.92 : ((x+0.055)/1.055)**2.4);
                }, 0.05);
            }
            return [['text-muted','bg-surface'],['accent','accent-soft'],['info','cr-source-bg'],
              ['success','cr-success-bg'],['warning','cr-warning-bg'],['danger','cr-danger-bg']]
              .map(pair => {const [x,y]=pair.map(luminance);return Math.max(x/y,y/x)});
        }""", theme)
        assert min(ratios) >= 4.5, (theme, ratios)


def notes(page):
    def supply(route):
        meeting = route.fetch().json()
        summary = dict(text="Check the launch plan", source_refs=[dict(segment_id=0, start=0, speaker="Sam")])
        generated = dict(summary=summary, actions=[], decisions=[], risks=[])
        result = dict(schema=dict(id="closedroom.meeting_notes", version=2), generated=generated,
                      effective=generated, revision=dict(number=1, run_id="brief"), conflicts=[], user_edits=[])
        brief = dict(id="brief", recording_id=meeting["id"], status="completed", analysis_type="meeting_brief",
                     result=result, created_at=1788627601)
        route.fulfill(json={**meeting, "analysis_runs": [brief], "latest_analysis": {"meeting_brief": brief}})

    page.route("**/v1/meetings/e2e-meeting", supply)
    page.reload()
    page.locator("#meeting-tab-analysis").click()
    source = page.get_by_role("button", name="00:00 · Sam")
    for width in (1280, 640):
        page.set_viewport_size(dict(width=width, height=800))
        source.press("Enter")
        expect(page.locator("[data-meeting-primary-notes] [role=status]").first).to_contain_text("Decision: ship")
        close = page.get_by_role("button", name="Close source")
        close.press("Escape")
        expect(source).to_be_focused()
        expect(close).to_have_count(0)
    source.click()
    page.get_by_role("button", name="Show in conversation").click()
    expect(page.locator("#meeting-tab-transcript")).to_have_attribute("aria-selected", "true")


def privacy_center(page):
    calls = []

    def respond(route):
        calls.append(route.request.method)
        if len(calls) == 1:
            return route.fulfill(status=503, json={"detail": "Temporary failure"})
        if len(calls) == 2:
            return route.fulfill(json=dict(storage_preference="gcs", storage_effective_mode="local",
                                           storage_capability="preparation_only", asr_provider="speechmatics",
                                           llm_provider="gemini", recordings_dir="/private/example",
                                           transcriptions_dir="/private/text"))
        return route.fulfill(json={})

    page.set_viewport_size(dict(width=640, height=480))
    page.route("**/v1/settings", respond)
    trigger = page.locator("[data-privacy-center]")
    expect(trigger).to_be_visible()
    assert not calls
    trigger.click()
    dialog = page.get_by_role("dialog", name="Privacy center")
    expect(dialog).to_contain_text("Could not verify")
    expect(dialog).not_to_contain_text("On this Mac")
    dialog.get_by_role("button", name="Retry").click()
    expect(dialog).to_contain_text("Automatic uploads are inactive")
    expect(dialog.locator("[data-external-processing]")).to_contain_text("Speechmatics")
    expect(dialog.locator("[data-external-processing]")).to_contain_text("Gemini")
    path = dialog.get_by_text("/private/example", exact=True)
    expect(path).to_be_hidden()
    dialog.locator("summary").click()
    expect(path).to_be_visible()
    page.keyboard.press("Escape")
    expect(trigger).to_be_focused()
    trigger.click()
    expect(dialog).to_contain_text("Unverified")
    expect(dialog).not_to_contain_text("On this Mac")
    expect(dialog.locator("[data-external-processing]")).to_have_count(0)
    assert calls == ["GET"] * 3


def meeting_consent(page):
    posts = []
    providers = dict(asr_provider="speechmatics", llm_provider="gemini")
    page.route("**/v1/settings", lambda route: route.fulfill(json=providers))
    page.on("request", lambda request: posts.append(request.url) if request.method == "POST"
            and request.url.endswith(("/prepare", "/transcription-jobs")) else None)
    prepare = page.get_by_role("button", name="Transcribe and summarize", exact=True)
    prepare.click()
    dialog = page.get_by_role("dialog", name="Use cloud processing for this meeting?")
    expect(dialog).to_contain_text("Speechmatics")
    expect(dialog).to_contain_text("Gemini")
    dialog.get_by_role("button", name="Cancel").click()
    expect(prepare).to_be_enabled()
    assert not posts
    prepare.click()
    expect(dialog).to_be_visible()
    providers["llm_provider"] = "mock"
    dialog.get_by_role("button", name="Continue with cloud").click()
    expect(page.get_by_text("Providers changed. Review and retry.").first).to_be_visible()
    assert not posts
    page.reload()
    page.get_by_role("button", name="Transcribe call", exact=True).first.click()
    expect(dialog).to_contain_text("Speechmatics")
    expect(dialog).not_to_contain_text("Gemini")
    with page.expect_request("**/transcription-jobs") as request:
        dialog.get_by_role("button", name="Continue with cloud").click()
    assert request.value.post_data_json["asr_provider"] == "speechmatics"
    assert len(posts) == 1


if __name__ == "__main__":
    run(39, "workspace_coherence", "#settings", privacy, "Provider disclosure and semantic contrast")
    run(40, "saved_meeting", "#meeting/e2e-meeting", notes, "Review structured evidence from keyboard")
    run(47, "workspace_coherence", "#home", privacy_center, "On-demand privacy, retry, missing settings and cloud defaults")
    run(48, "meeting_preparation", "#meeting/e2e-prepare-meeting", meeting_consent, "Cancel, provider change and explicit cloud transcription")
