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


if __name__ == "__main__":
    run(39, "workspace_coherence", "#settings", privacy, "Provider disclosure and semantic contrast")
    run(40, "saved_meeting", "#meeting/e2e-meeting", notes, "Review structured evidence from keyboard")
