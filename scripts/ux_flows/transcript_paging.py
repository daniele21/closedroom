"""Real SQLite-backed transcript reads in the synthetic workspace fixture."""
from contextlib import contextmanager
import json
from pathlib import Path
import re
import tempfile
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from playwright.sync_api import expect, sync_playwright
import os

from local_asr_server.catalog import CatalogStore
from local_asr_server import transcript_turn_index as index
from local_asr_server.routers import transcript_turns
from local_asr_server.speaker_labels import apply_speaker_labels
from uxrun import BUILD, fixture_page

SEGMENTS = 6000
SCREENSHOTS = 200
ID = "e2e-transcription"


@contextmanager
def paged_fixture(browser, build=BUILD):
    with tempfile.TemporaryDirectory() as tmp, fixture_page(browser, "saved_meeting", build=build) as (page, origin):
        catalog = CatalogStore(Path(tmp) / "catalog.db")
        meeting = page.request.get(origin + "/v1/meetings/e2e-meeting").json()
        source = page.request.get(origin + "/v1/transcriptions/" + ID).json()
        segments = [
            dict(source["segments"][0], id=i, start=i, end=i + 1, text=f"Synthetic turn {i}.",
                 words=[{"word": word, "start": i + part / 3, "end": i + (part + 1) / 3}
                        for part, word in enumerate(("Synthetic", "turn", str(i)))])
            for i in range(SEGMENTS)
        ]
        source.update(segments=segments, text=" ".join(s["text"] for s in segments))
        catalog.upsert_transcription(source)
        meeting["recording"]["duration_seconds"] = SEGMENTS
        app = FastAPI()
        app.include_router(transcript_turns.router)
        stats = {"requests": [], "full": 0, "bytes": 0}
        # Record real serialized data returned to the frontend, never count fixture setup.
        def send(route, obj):
            payload = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode()
            stats["bytes"] += len(payload)
            route.fulfill(content_type="application/json", body=payload)

        def get_meeting(route):
            obj = dict(meeting)
            if route.request.headers.get("x-closedroom-turn-index") == "1":
                obj["transcription"] = index.transcription_projection(catalog, ID)
            else:
                trans = apply_speaker_labels(catalog.get_transcription(ID))
                obj["transcription"] = {k: v for k, v in trans.items() if k not in ("segments", "source_tracks", "merged_sources")}
            send(route, obj)

        def get_transcription(route):
            if route.request.headers.get("x-closedroom-turn-index") == "1":
                send(route, index.transcription_projection(catalog, ID))
            else:
                stats["full"] += 1
                send(route, apply_speaker_labels(catalog.get_transcription(ID)))

        shot = page.request.get(origin + "/v1/recordings/e2e-meeting/screenshots").json()["items"][0]
        shots = [dict(shot, screenshot_id=f"stress-{i}", sequence=i, timestamp=30 * i + .5)
                 for i in range(SCREENSHOTS)]
        page.route("**/v1/meetings/e2e-meeting", get_meeting)
        page.route("**/v1/transcriptions/" + ID, get_transcription)
        page.route("**/v1/recordings/e2e-meeting/screenshots",
                   lambda route: route.fulfill(json={"items": shots, "total": len(shots)}))
        with patch.object(transcript_turns, "get_services", return_value=SimpleNamespace(catalog=catalog)), TestClient(app) as client:
            def read_turns(route):
                url = urlsplit(route.request.url)
                args = {"json": route.request.post_data_json} if route.request.method == "POST" else {}
                response = client.request(route.request.method, url.path + ("?" + url.query if url.query else ""), **args)
                stats["requests"].append((url.path.split("/")[-1], response.status_code, url.query))
                stats["bytes"] += len(response.content)
                route.fulfill(status=response.status_code, content_type="application/json", body=response.content)
            page.route(re.compile(r"/v1/transcriptions/e2e-transcription/turns(?:/[^?]+)?(?:\?|$)"), read_turns)
            yield page, origin, catalog, stats


def review(browser):
    with paged_fixture(browser) as (page, origin, catalog, stats):
        # A known-idle activity snapshot enables the normal shell prefetch policy.
        activity = {"items": [], "capture_blocked": False, "active_count": 0, "queue_depth": 0}
        page.route("**/v1/activities", lambda route: route.fulfill(json=activity))

        def reads(number):
            return sum(kind == "turns" and status == 200 and parse_qs(query).get("page") == [str(number)]
                       for kind, status, query in stats["requests"])

        page.goto(origin + "/#meeting/e2e-meeting")
        page.locator("#meeting-tab-transcript").click()
        turns = page.locator("[data-transcript-segment-id]")
        expect(turns).to_have_count(25)
        expect(page.locator('[data-screenshot-id="stress-0"]')).to_have_count(1)
        next_page = page.get_by_role("button", name="Successivo", exact=True).first
        previous_page = page.get_by_role("button", name="Precedente", exact=True).first
        next_page.click()
        expect(page.locator('[data-transcript-segment-id="25"]')).to_be_visible()
        page.wait_for_timeout(800)
        assert reads(2) == 1, stats  # only the next page, while idle
        assert reads(3) == 0, stats
        next_page.click()
        expect(page.locator('[data-transcript-segment-id="50"]')).to_be_visible()
        assert reads(2) == 1, stats  # cached neighbor, no extra visible GET
        previous_page.click()
        expect(page.locator('[data-transcript-segment-id="25"]')).to_be_visible()
        assert reads(1) == 1, stats

        # Terminal jobs for an unrelated recording conservatively invalidate
        # all turn projections. The selected unchanged revision must recover.
        job = {"id": "unrelated", "type": "transcription", "recording_id": "other-recording",
               "scope_type": "recording", "scope_id": "other-recording", "status": "running"}
        activity.update(items=[job], active_count=1)
        with page.expect_response("**/v1/activities"):
            page.evaluate("window.dispatchEvent(new Event('focus'))")
        page.wait_for_timeout(100)
        old_reads = reads(1)
        activity.update(items=[{**job, "status": "completed"}], active_count=0)
        with page.expect_response(lambda response: "/turns?" in response.url and
                                  parse_qs(urlsplit(response.url).query).get("page") == ["1"]):
            page.evaluate("window.dispatchEvent(new Event('focus'))")
        expect(page.locator('[data-transcript-segment-id="25"]')).to_be_visible()
        assert reads(1) == old_reads + 1, stats

        search = page.locator("[data-transcript-search]").first
        last_page = SEGMENTS // 25 - 1
        last_reads = reads(last_page)
        search.fill("T")
        expect(page.get_by_text(f"1/{3 * SEGMENTS}", exact=True)).to_be_visible()
        search.press("Shift+Enter")
        expect(page.get_by_text(f"{3 * SEGMENTS}/{3 * SEGMENTS}", exact=True)).to_be_visible()
        expect(page.locator(f'[data-transcript-segment-id="{SEGMENTS - 1}"] mark').last).to_have_attribute("aria-current", "true")
        assert reads(last_page) == last_reads, stats  # edge hit bundled in search result
        search.press("Enter")
        expect(page.locator('[data-transcript-segment-id="0"] mark').first).to_have_attribute("aria-current", "true")
        search.fill("unique query superseded before response")
        search.fill("Synthetic turn 5970.")
        target = page.locator('[data-transcript-segment-id="5970"]')
        expect(target).to_be_visible()
        page.locator('[data-screenshot-id="stress-199"]').click()
        expect(page.locator("[data-key-moment-context]")).to_contain_text("Synthetic turn 5970.")
        page.get_by_role("button", name="Close screenshot").click()
        expect(page.locator("[data-key-moment-id]")).to_have_count(6)
        page.get_by_role("button", name="Show all captures (200)").click()
        expect(page.locator("[data-key-moment-id]")).to_have_count(SCREENSHOTS)
        page.locator('[data-key-moment-id="stress-199"]').click()
        expect(page.locator("[data-key-moment-context]")).to_contain_text("Synthetic turn 5970.")
        page.get_by_role("button", name="Close screenshot").click()
        assert stats["full"] == 0, stats
        # A concurrent source edit invalidates every older page. UI must recover
        # onto the current revision rather than rendering stale newly fetched data.
        data = catalog.get_transcription(ID)
        data["segments"][3000]["text"] = "Updated unique words."
        catalog.upsert_transcription(data)
        search.fill("Updated unique words.")
        expect(page.get_by_role("alert").filter(has_text="Transcript data unavailable")).to_be_visible()
        page.get_by_role("button", name="Retry", exact=True).first.click()
        expect(page.locator('[data-transcript-segment-id="3000"]')).to_contain_text("Updated unique words.")
        expect(turns).to_have_count(25)
        assert any(status == 409 for _, status, _ in stats["requests"]), stats
        assert stats["full"] == 0, stats


if __name__ == "__main__":
    with sync_playwright() as runtime:
        browser = runtime.chromium.launch(executable_path=os.getenv("CHROME_BINARY"))
        review(browser)
        browser.close()
    print("PASS 36 SQLite-backed 6,000-turn pagination, global search, marker contexts and stale-revision recovery", flush=True)
