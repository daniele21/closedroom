"""Standalone and merged transcript journeys on a real SQLite read index."""
from contextlib import contextmanager, ExitStack
import json
import os
from pathlib import Path
import re
import tempfile
from types import SimpleNamespace
from urllib.parse import urlsplit
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from playwright.sync_api import expect, sync_playwright

from local_asr_server.catalog import CatalogStore
from local_asr_server import transcript_turn_index as turns, transcript_paragraph_index as paragraphs
from local_asr_server.routers import transcript_turns, transcript_paragraphs
from local_asr_server.speaker_labels import apply_speaker_labels
from uxrun import BUILD, fixture_page

SEGMENTS = 6000
ID = "e2e-standalone"
MERGED_ID = "e2e-merged"
RAW_ID = "e2e-raw"
QUERY = "turn 3000. synthetic turn 3001."
RAW = "  Raw transcription\nSecond line with  whitespace.  \n"


@contextmanager
def standalone_fixture(browser, build=BUILD):
    with tempfile.TemporaryDirectory() as tmp, fixture_page(browser, "empty", build=build) as (page, origin):
        catalog = CatalogStore(Path(tmp) / "catalog.db")
        segments = [
            {"id": i, "start": i, "end": i + 1, "text": f"Synthetic turn {i}.",
             "provider_speaker": "system:S1" if i < 3500 or i % 2 == 0 else "system:S2",
             "source": "system", "track_id": "system",
             "words": [{"word": word, "start": i + part / 3, "end": i + (part + 1) / 3}
                       for part, word in enumerate(("Synthetic", "turn", str(i)))]}
            for i in range(SEGMENTS)
        ]
        source = {"id": ID, "timestamp": "2026-04-04T10:00:00Z", "audio_filename": "Standalone.wav",
                  "language": "en", "model": "fixture", "recording_id": None,
                  "text": "  " + " ".join(s["text"] for s in segments) + "  \n",
                  "segments": segments, "stats": {"duration_seconds": SEGMENTS}}
        catalog.upsert_transcription(source)
        catalog.upsert_transcription({**source, "id": MERGED_ID, "audio_filename": "Merged.wav",
                                      "merged_sources": [{"id": ID, "audio_filename": "Standalone.wav"},
                                                         {"id": "second", "audio_filename": "Second.wav"}]})
        catalog.upsert_transcription({**source, "id": RAW_ID, "audio_filename": "Raw.wav",
                                      "segments": [], "text": RAW})
        stats = {"requests": [], "full": 0, "bytes": 0, "copy": 0}
        app = FastAPI()
        app.include_router(transcript_turns.router)
        app.include_router(transcript_paragraphs.router)

        def send(route, obj):
            payload = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode()
            stats["bytes"] += len(payload)
            route.fulfill(content_type="application/json", body=payload)

        def get_transcription(route):
            ident = urlsplit(route.request.url).path.split("/")[-1]
            compact = route.request.headers.get("x-closedroom-turn-index") == "1"
            stats["requests"].append(("projection" if compact else "legacy", 200, ident))
            if compact:
                send(route, turns.transcription_projection(catalog, ident))
            else:
                stats["full"] += 1
                send(route, apply_speaker_labels(catalog.get_transcription(ident)))

        with ExitStack() as stack:
            for module in (transcript_turns, transcript_paragraphs):
                stack.enter_context(patch.object(module, "get_services", return_value=SimpleNamespace(catalog=catalog)))
            client = stack.enter_context(TestClient(app))

            def read(route):
                url = urlsplit(route.request.url)
                args = {"json": route.request.post_data_json} if route.request.method == "POST" else {}
                response = client.request(route.request.method, url.path + ("?" + url.query if url.query else ""), **args)
                endpoint = url.path.split("/transcriptions/")[-1].split("/", 1)[-1]
                stats["requests"].append((endpoint, response.status_code, url.query))
                if endpoint == "text":
                    stats["copy"] += 1
                stats["bytes"] += len(response.content)
                route.fulfill(status=response.status_code, content_type="application/json", body=response.content)

            ids = f"(?:{ID}|{MERGED_ID}|{RAW_ID})"
            page.route(re.compile(r"/v1/transcriptions/" + ids + r"(?:\?|$)"), get_transcription)
            page.route(re.compile(r"/v1/transcriptions/" + ids + r"/(?:turns|paragraphs|text)(?:/[^?]+)?(?:\?|$)"), read)
            yield page, origin, catalog, stats


def review(browser):
    with standalone_fixture(browser) as (page, origin, catalog, stats):
        page.context.grant_permissions(["clipboard-read", "clipboard-write"], origin=origin)
        page.goto(origin + "/#transcription/" + ID)
        fragments = page.locator("[data-paragraph-fragment]")
        expect(fragments).to_have_count(paragraphs.PAGE_SIZE)
        assert stats["full"] == 0
        search = page.locator("[data-paragraph-search]")
        result = page.locator("[data-paragraph-result]")
        search.fill("T")
        expect(result).to_have_text(f"1/{3 * SEGMENTS}")
        search.press("Shift+Enter")
        expect(result).to_have_text(f"{3 * SEGMENTS}/{3 * SEGMENTS}")
        expect(fragments.last).to_contain_text("Synthetic turn 5999.")
        expect(fragments.last.locator('mark[aria-current="true"]')).to_have_count(1)
        search.press("Enter")
        expect(result).to_have_text(f"1/{3 * SEGMENTS}")
        search.fill("nonexistent superseded")
        search.fill(QUERY)
        expect(result).to_have_text("1/1")
        expect(page.locator('mark[aria-current="true"]').first).to_contain_text(QUERY, ignore_case=True)

        revision = turns.transcription_projection(catalog, ID)["turn_index"]["revision"]
        end = paragraphs.page(catalog, ID, revision, 0)["items"][-1]
        start = paragraphs.page(catalog, ID, revision, 1)["items"][0]
        assert start["continuation"]
        boundary = end["text"][-14:] + start["text"][:14]
        search.fill(boundary)
        expect(result).to_have_text("1/1")
        expect(page.locator('mark[aria-current="true"]').first).to_contain_text(boundary[:14])
        page.get_by_role("button", name="Page 2", exact=True).click()
        expect(page.locator('mark[aria-current="true"]').first).to_contain_text(boundary[14:])

        page.get_by_role("button", name="Segments", exact=True).click()
        expect(page.locator("[data-transcript-segment-id]")).to_have_count(25)
        page.locator("[data-transcript-search]").fill("Synthetic turn 5970.")
        expect(page.locator('[data-transcript-segment-id="5970"]')).to_be_visible()
        page.get_by_role("button", name="Full text", exact=True).click()
        expect(fragments).to_have_count(paragraphs.PAGE_SIZE)
        expected = apply_speaker_labels(catalog.get_transcription(ID))["text"]
        page.get_by_role("button", name=re.compile("Copy full transcript")).click()
        page.wait_for_function("(expected) => navigator.clipboard.readText().then(text => text === expected)", arg=expected)
        assert stats["copy"] == 1 and stats["full"] == 0

        data = catalog.get_transcription(ID)
        data["segments"][3000]["text"] = "New unique words."
        catalog.upsert_transcription(data)
        search.fill("New unique words.")
        expect(page.get_by_text("Unable to load the transcript.")).to_be_visible()
        page.get_by_role("button", name="Retry", exact=True).click()
        expect(page.get_by_text("Unable to load the transcript.")).to_have_count(0)
        search.fill("New unique words.")
        expect(result).to_have_text("1/1")
        expect(page.locator('mark[aria-current="true"]').first).to_have_text("New unique words.")
        assert any(status == 409 for _, status, _ in stats["requests"])

        page.goto(origin + "/#transcription/" + MERGED_ID)
        expect(fragments).to_have_count(paragraphs.PAGE_SIZE)
        expect(page.get_by_role("button", name=re.compile("Split", re.I))).to_be_visible()
        page.goto(origin + "/#transcription/" + RAW_ID)
        expect(page.get_by_text("Raw transcription Second line with whitespace.")).to_be_visible()
        expect(page.locator("[data-paged-paragraphs]")).to_have_count(0)
        expect(page.get_by_role("button", name="Segments", exact=True)).to_have_count(0)
        page.get_by_role("button", name=re.compile("Copy full transcript")).click()
        page.wait_for_function("(expected) => navigator.clipboard.readText().then(text => text === expected)", arg=RAW)
        assert stats["copy"] == 1 and stats["full"] == 0


if __name__ == "__main__":
    with sync_playwright() as runtime:
        browser = runtime.chromium.launch(executable_path=os.getenv("CHROME_BINARY"))
        review(browser)
        browser.close()
    print("PASS 37 standalone and merged pagination, paragraph search, exact copy and stale-revision recovery", flush=True)
