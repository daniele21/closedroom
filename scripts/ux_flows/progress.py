"""Measured and indeterminate ASR progress on built frontend, with synthetic API."""
from playwright.sync_api import expect
from io import BytesIO
import re
import wave
from uxrun import run


def progression(page):
    initial = page.evaluate("async () => (await fetch('/v1/activities')).json()")
    detail = dict(schema_version=1, kind='asr_track_progress', track_id='mic',
                  track_label='Microphone', track_index=1, track_count=2,
                  phase='detecting_speech', track_percent=0, processed_audio_seconds=0,
                  audio_duration_seconds=300, elapsed_seconds=5, eta_seconds=None)
    job = initial['items'][0]
    job['progress_detail'] = detail
    page.route('**/v1/activities', lambda route: route.fulfill(json=initial))
    row = page.locator('[data-activity-id="first"]')
    bar = row.get_by_role('progressbar')
    refresh = page.get_by_role('button', name='Refresh')
    for phase, label in [
        ('detecting_speech', 'Detecting speech'), ('loading_model', 'Loading model'),
        ('remote_processing', 'Processing with configured provider'),
        ('finalizing_track', 'Finalizing audio track'), ('retrying_full_track', 'Retrying full audio track'),
    ]:
        detail.update(phase=phase, track_percent=0, processed_audio_seconds=0, eta_seconds=None)
        refresh.click()
        expect(row).to_contain_text(label)
        expect(bar).not_to_have_attribute('aria-valuenow', '0')
        assert bar.get_attribute('aria-valuenow') is None
    detail.update(phase='transcribing', track_percent=40, processed_audio_seconds=120, eta_seconds=30, attempt=2)
    refresh.click()
    expect(bar).to_have_attribute('aria-valuenow', '40')
    expect(row).to_contain_text('2:00/5:00')
    detail.update(track_id='system', track_label='Computer', track_index=2,
                  track_percent=15, processed_audio_seconds=45, eta_seconds=None, attempt=1)
    job.update(current_step='transcribing_system', status='transcribing_system')
    refresh.click()
    expect(bar).to_have_attribute('aria-valuenow', '15')
    expect(row).to_contain_text('2/2')
    page.reload()
    expect(bar).to_have_attribute('aria-valuenow', '15')
    job.update(current_step='cancelled', status='cancelled')
    refresh.click()
    expect(row.get_by_role('progressbar')).to_have_count(0)


def upload_progress(page):
    stream = BytesIO()
    with wave.open(stream, 'wb') as audio:
        audio.setparams((1, 2, 16000, 0, 'NONE', 'NONE'))
        audio.writeframes(b'\x00' * 320000)
    page.locator('input[type=file]').set_input_files({
        'name': 'sample.wav', 'mimeType': 'audio/wav', 'buffer': stream.getvalue(),
    })
    page.get_by_role('button', name='Transcribe audio').click()
    expect(page.get_by_text('Detecting speech', exact=False).first).to_be_visible()
    expect(page.get_by_text('40%', exact=True).first).to_be_visible()
    expect(page.get_by_text('Synthetic preview', exact=True)).to_be_visible()
    expect(page.get_by_text('Synthetic imported transcript', exact=False).first).to_be_visible(timeout=12000)


def activity_failures(page):
    expect(page.locator('[data-activity-id="first"]')).to_be_visible()
    initial = page.evaluate("async () => (await fetch('/v1/activities')).json()")
    first, second = initial['items']
    raw_error = 'Traceback: Failed to load audio: /private/PRIVATE_AUDIO.wav'
    first.update(status='failed', current_step='failed', failure_code='ffmpeg_incompatible',
                 error=raw_error)
    second.update(status='failed', current_step='failed', failure_code='audio_unreadable')
    unexpected = dict(first, id='unexpected', failure_code='PRIVATE_NEW_CODE')
    legacy = dict(first, id='legacy')
    legacy.pop('failure_code')
    active = dict(first, id='active', status='transcribing_mic')
    initial['items'] = [first, second, unexpected, legacy, active]
    sent = []
    page.on('request', lambda request: sent.append(request.method) if request.method == 'POST' else None)
    page.route('**/v1/activities', lambda route: route.fulfill(json=initial))
    lang = page.evaluate("localStorage.getItem('ui_lang')")
    strings = {
        'en': ('Refresh', 'The FFmpeg audio engine is incompatible', 'Update ClosedRoom',
               'The audio could not be decoded.', 'The cause could not be identified.',
               'Technical details', 'Diagnostic code: ffmpeg_incompatible', 'Open'),
        'it': ('Aggiorna', 'Il motore audio FFmpeg non è compatibile', 'Aggiorna ClosedRoom',
               'Non è stato possibile decodificare l’audio.', 'La causa non è stata identificata.',
               'Dettagli tecnici', 'Codice diagnostico: ffmpeg_incompatible', 'Apri'),
    }[lang]
    refresh, cause, recovery, audio_cause, unknown_cause, details_label, code, open_label = strings
    page.get_by_role('button', name=refresh, exact=True).click()
    row = page.locator('[data-activity-id="first"]')
    expect(row.get_by_text(cause, exact=False)).to_be_visible()
    expect(row.get_by_text(recovery, exact=False)).to_be_visible()
    expect(page.locator('[data-activity-id="second"]')).to_contain_text(audio_cause)
    for job_id in ('legacy', 'unexpected'):
        unknown = page.locator(f'[data-activity-id="{job_id}"]')
        expect(unknown).to_contain_text(unknown_cause)
        expect(unknown.locator('[data-activity-failure-code="unknown"]')).to_be_visible()
    expect(page.locator('[data-activity-id="active"] [data-activity-failure-code]')).to_have_count(0)
    expect(row.get_by_text(code, exact=True)).not_to_be_visible()
    summary = row.locator('summary')
    expect(summary).to_have_text(details_label)
    summary.focus()
    summary.press('Enter')
    expect(row.get_by_text(code, exact=True)).to_be_visible()
    summary.press('Space')
    expect(row.get_by_text(code, exact=True)).not_to_be_visible()
    expect(page.locator('body')).not_to_contain_text('PRIVATE_AUDIO')
    expect(page.locator('body')).not_to_contain_text('PRIVATE_NEW_CODE')
    page.set_viewport_size({'width': 640, 'height': 850})
    expect(row.get_by_role('button', name=open_label, exact=True)).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    row.get_by_role('button', name=open_label, exact=True).click()
    expect(page).to_have_url(re.compile(r"#meeting/first$"))
    assert not sent, sent  # Inspecting a failure never retries a job.


if __name__ == '__main__':
    run(52, 'activities', '#activities', progression, 'ASR phases, measured progress, second track, reload and cancellation')
    run(53, 'activities', '#transcription/import-audio', upload_progress, 'Streaming audio upload progress and live preview')
    run(54, 'activities', '#activities', activity_failures, 'Failed activities show cause, recovery and private-safe details')
    run(55, 'activities', '#activities', activity_failures, 'Localized Italian failure recovery and keyboard details', lang='it')
