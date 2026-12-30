"""Synthetic local TinyASR selection and upload contract, without model downloads."""
import io
import wave
from playwright.sync_api import expect
from uxrun import run

MODEL = "TelegramMessenger/TinyASR/en-es-it-pt"


def select_model(page):
    ready = False

    def cache(route):
        route.fulfill(json={"model": MODEL, "cached": ready})

    page.route("**/v1/models/check-cache?*", cache)
    page.get_by_role("button", name="Import audio", exact=True).click()
    audio = io.BytesIO()
    with wave.open(audio, "wb") as file:
        file.setparams((1, 2, 16000, 0, "NONE", "NONE"))
        file.writeframes(bytes(32000))
    page.locator('input[accept="audio/*"]').set_input_files(
        dict(name="demo.wav", mimeType="audio/wav", buffer=audio.getvalue()))
    model = page.locator("#model-select")
    language = page.locator('select:has(option[value="it"])').first
    task = page.locator('select:has(option[value="transcribe"])')
    start = page.locator("button:has-text('🚀')")
    model.select_option(MODEL)
    expect(page.get_by_text("TinyASR unavailable", exact=False)).to_be_visible()
    expect(start).to_be_disabled()
    model.select_option("mlx-community/whisper-large-v3-turbo")
    ready = True
    model.select_option(MODEL)
    language.select_option("fr")
    expect(page.get_by_text("Choose transcription", exact=False)).to_be_visible()
    expect(start).to_be_disabled()
    language.select_option("it")
    task.select_option("translate")
    expect(start).to_be_disabled()
    task.select_option("transcribe")
    expect(start).to_be_enabled()
    page.route("**/v1/audio/transcriptions", lambda route: route.fulfill(
        body='{"type":"error","error":"Synthetic stop after dispatch"}\n'))
    with page.expect_request("**/v1/audio/transcriptions") as posted:
        start.click()
    body = posted.value.post_data_buffer
    for key, value in [("model", MODEL), ("language", "it"), ("task", "transcribe"), ("asr_provider", "local")]:
        assert f'name="{key}"\r\n\r\n{value}\r\n'.encode() in body, key


if __name__ == "__main__":
    run(49, "empty", "#home", select_model, "TinyASR availability, languages and local upload")
