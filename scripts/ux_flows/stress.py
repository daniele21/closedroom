"""Large synthetic catalogs and transcripts. No live meeting data required."""
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import expect

from lists import template
from uxrun import run

SEGMENTS = 6000
SCREENSHOTS = 200
MEETINGS = 2500


def large_meeting(page):
    def transcript(route):
        meeting = route.fetch().json()
        source = meeting["transcription"]
        segments = [dict(source["segments"][0], id=i, start=i, end=i + 1,
                         text=f"Synthetic turn {i}.") for i in range(SEGMENTS)]
        source.update(segments=segments, text=" ".join(s["text"] for s in segments))
        meeting["recording"]["duration_seconds"] = SEGMENTS
        route.fulfill(json=meeting)

    def screenshots(route):
        shot = route.fetch().json()["items"][0]
        shots = [dict(shot, screenshot_id=f"stress-{i}", sequence=i,
                      timestamp=30 * i + 0.5) for i in range(SCREENSHOTS)]
        route.fulfill(json={"items": shots, "total": len(shots)})

    page.route("**/v1/meetings/e2e-meeting", transcript)
    page.route("**/v1/recordings/e2e-meeting/screenshots", screenshots)


def review(page):
    large_meeting(page)
    page.reload()
    page.locator("#meeting-tab-transcript").click()
    turns = page.locator("[data-transcript-segment-id]")
    expect(turns).to_have_count(25)
    expect(page.locator('[data-screenshot-id="stress-0"]')).to_have_count(1)
    gallery = page.locator("[data-key-moment-id]")
    expect(gallery).to_have_count(6)
    search = page.locator("[data-transcript-search]").first
    # Three hits per segment. Wrap backward and forward across all 240 pages.
    search.fill("T")
    expect(page.get_by_text(f"1/{3 * SEGMENTS}", exact=True)).to_be_visible()
    search.press("Shift+Enter")
    expect(page.get_by_text(f"{3 * SEGMENTS}/{3 * SEGMENTS}", exact=True)).to_be_visible()
    last = page.locator(f'[data-transcript-segment-id="{SEGMENTS - 1}"] mark')
    expect(last.last).to_have_attribute("aria-current", "true")
    search.press("Enter")
    first = page.locator('[data-transcript-segment-id="0"] mark')
    expect(first.first).to_have_attribute("aria-current", "true")
    search.press("Enter")
    expect(first.nth(1)).to_have_attribute("aria-current", "true")
    search.fill("Synthetic turn 5970.")
    target = page.locator('[data-transcript-segment-id="5970"]')
    expect(target).to_be_visible()
    marker = page.locator('[data-screenshot-id="stress-199"]')
    expect(marker).to_have_count(1)
    expect(turns).to_have_count(25)
    # This capture is absent from the collapsed gallery. Opening its marker
    # must still resolve the right excerpt without expanding the other cards.
    marker.click()
    expect(page.locator("[data-key-moment-context]")).to_contain_text("Synthetic turn 5970.")
    page.get_by_role("button", name="Close screenshot").click()
    expect(gallery).to_have_count(6)
    page.get_by_role("button", name="Show all captures (200)").click()
    expect(gallery).to_have_count(SCREENSHOTS)
    page.locator('[data-key-moment-id="stress-199"]').click()
    expect(page.locator("[data-key-moment-context]")).to_contain_text("Synthetic turn 5970.")
    page.get_by_role("button", name="Close screenshot").click()
    expect(target).to_be_visible()


def catalog(page):
    data = template(page)
    items = [dict(data, id=str(i), recording=dict(data["recording"], id=str(i),
                  title=f"Synthetic meeting {i:04d}")) for i in range(MEETINGS)]
    calls = []

    def serve(route):
        params = parse_qs(urlsplit(route.request.url).query)
        query = params.get("q", [""])[0]
        number, limit = int(params["page"][0]), int(params["limit"][0])
        calls.append((query, number, limit))
        matches = [item for item in items if query in item["recording"]["title"]]
        end = number * limit
        route.fulfill(json={"items": matches[end-limit:end], "page": number, "limit": limit,
                            "total": len(matches), "has_more": end < len(matches)})

    page.route("**/v1/meetings?*", serve)
    page.route("**/v1/meeting-summaries?*", serve)
    search = page.get_by_role("searchbox")
    search.fill("Synthetic meeting")
    rows = page.locator("[data-return-row=library]")
    expect(rows).to_have_count(25)
    page.get_by_role("button", name="Load more").click()
    expect(rows).to_have_count(50)
    search.fill("Synthetic meeting 2499")
    expect(rows).to_have_count(1)
    expect(rows).to_contain_text("Synthetic meeting 2499")
    assert [call for call in calls if call[0]] == [
        ("Synthetic meeting", 1, 25), ("Synthetic meeting", 2, 25),
        ("Synthetic meeting 2499", 1, 25),
    ], calls


if __name__ == "__main__":
    run(31, "archive_search", "#meetings", catalog, "2,500 meetings, bounded requests and exact search")
    run(32, "saved_meeting", "#meeting/e2e-meeting", review, "6,000 turns and 200 screenshots")
