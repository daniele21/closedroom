"""Synthetic workspace flows for imports, transcripts and document runs."""
from playwright.sync_api import expect

from uxrun import run


def create(page, item):
    page.locator('.workspace-new-meeting').click()
    page.locator(f'[data-create="{item}"]').click()


def empty_home(page):
    first_action = page.get_by_role('button', name='Import audio', exact=True)
    first_action.click()
    expect(page.locator('input[accept="audio/*"]')).to_be_attached()
    page.locator('[data-source-back]').click()
    expect(first_action).to_be_visible()
    assert page.url.endswith('#home')


def empty_range(page):
    period = page.get_by_role('button', name='Period:')
    period.click()
    expect(period).to_have_attribute('aria-controls', 'dashboard-period-menu')
    page.locator('#dashboard-period-menu button').nth(3).click()
    start, end = page.get_by_label('Start date'), page.get_by_label('End date')
    start.fill('2001-02-01')
    end.fill('2001-02-03')
    page.get_by_role('button', name='Import audio', exact=True).wait_for()
    create(page, 'import-audio')
    page.locator('[data-source-back]').click()
    expect(start).to_have_value('2001-02-01')
    expect(end).to_have_value('2001-02-03')


def transcripts(page):
    items = [dict(id=i, audio_filename=i + '.wav', timestamp='2026-01-01T10:00:00Z',
                  text='Transcript ' + i, segments=[]) for i in ('alpha', 'beta')]
    def list_compact(route):
        assert 'compact=true' in route.request.url
        route.fulfill(json={'items': [{k: v for k, v in row.items() if k not in ('text', 'segments')} for row in items], 'total': 2})
    page.route('**/v1/transcriptions?*', list_compact)
    create(page, 'merge-audio')
    return items


def merge(page):
    items = transcripts(page)
    page.get_by_text('audio files stay separate', exact=False).first.wait_for()
    submit = page.get_by_role('button', name='Merge Selected')
    page.get_by_role('checkbox', name='beta.wav').check()
    expect(submit).to_be_disabled()
    page.get_by_role('checkbox', name='alpha.wav').check()
    expect(submit).to_be_enabled()
    merged = dict(items[0], id='combined', text='Combined synthetic transcript')
    page.route('**/v1/transcriptions/merge', lambda r: r.fulfill(json=merged))
    page.route('**/v1/transcriptions/combined', lambda r: r.fulfill(json=merged))
    with page.expect_request('**/v1/transcriptions/merge') as request:
        submit.click()
    assert request.value.post_data_json['transcription_ids'] == ['beta', 'alpha']
    page.wait_for_url('**/#transcription/combined')
    expect(page.get_by_text(merged['text'], exact=True)).to_be_visible()
    page.locator('[data-source-back]').click()
    page.wait_for_url('**/#home')


def standalone(page):
    row = transcripts(page)[0]
    page.route('**/v1/transcriptions/alpha', lambda r: r.fulfill(json=row))
    page.get_by_role('button', name='Open', exact=False).first.click()
    page.wait_for_url('**/#transcription/alpha')
    expect(page.get_by_text(row['text'], exact=True)).to_be_visible()
    page.locator('[data-source-back]').click()
    page.wait_for_url('**/#home')


def analysis(page):
    item = dict(id='sample', status='completed', scope_type='inline_text', created_at=1791970000,
                result={'title': 'First brief', 'markdown': 'Sample output'})
    other = dict(item, id='other', result={'title': 'Other file'})
    page.route('**/v1/analysis-jobs', lambda r: r.fulfill(json={'job_id': 'job'}))
    page.route('**/v1/jobs/job', lambda r: r.fulfill(json=item))
    page.route('**/v1/analysis-runs?*', lambda r: r.fulfill(json={'items': [item, other]}))
    page.route('**/v1/analysis-runs/sample', lambda r: r.fulfill(json=item))
    create(page, 'import-file')
    page.locator('input[type=file]').set_input_files(
        dict(name='note.txt', mimeType='text/plain', buffer=b'Synthetic notes'))
    with page.expect_request('**/v1/analysis-jobs') as request:
        page.get_by_role('button', name='Start Analysis').click()
    assert request.value.post_data_json['text'] == 'Synthetic notes'
    expect(page.get_by_text('Sample output', exact=True)).to_be_visible()
    page.get_by_role('button', name='Documents').click()
    area = page.locator('[data-document-results]')
    query = area.get_by_role('searchbox')
    query.fill('First')
    expect(area.get_by_text('Other file')).to_have_count(0)
    area.get_by_text('First brief').click()
    expect(area.get_by_text('Sample output', exact=True)).to_be_visible()
    area.get_by_role('button', name='Documents').click()
    expect(query).to_have_value('First')
    page.route('**/v1/analysis-runs/sample', lambda r: r.fulfill(status=404, json={'detail': 'not found'}))
    area.get_by_text('First brief').click()
    expect(area.get_by_role('alert')).to_contain_text('Analysis not found')
    area.get_by_role('button', name='Documents').click()
    expect(query).to_have_value('First')


def document_activity(page):
    job = dict(id='doc', status='completed', scope_type='inline_text', scope_id='doc-run',
               type='analysis', source_label='Test', created_at=1791970000, updated_at=1791970000)
    page.route('**/v1/activities*', lambda r: r.fulfill(json={'items': [job], 'active_count': 0, 'queue_depth': 0}))
    page.route('**/v1/analysis-runs/doc-run', lambda r: r.fulfill(status=404, json={'detail': 'not found'}))
    page.reload()
    action = page.locator('[data-activity-id="doc"] button').first
    action.click()
    area = page.locator('[data-document-results]')
    expect(area.get_by_role('alert')).to_contain_text('Analysis not found')
    page.route('**/v1/analysis-runs/doc-run', lambda r: r.fulfill(status=503, json={'detail': 'offline'}))
    area.get_by_role('button', name='Retry').click()
    expect(area.get_by_role('alert')).to_contain_text('Unable to load results')
    page.unroute('**/v1/analysis-runs/doc-run')
    area.get_by_role('button', name='Retry').click()
    expect(area.get_by_text('Standalone result evidence')).to_be_visible()
    area.get_by_role('button', name='Activities').click()
    expect(action).to_be_focused()
    page.evaluate("location.hash = '#analysis/run/doc-run/unexpected'")
    expect(area.get_by_role('alert')).to_contain_text('valid document analysis')
    expect(area.get_by_role('button', name='Retry')).to_have_count(0)
    area.get_by_role('button', name='Activities').click()
    expect(action).to_be_visible()


if __name__ == '__main__':
    run(2, 'empty', '#home', empty_home, 'Import audio and cancel from empty Home')
    run(3, 'archive_search', '#home', empty_range, 'Preserve custom range after import cancellation')
    run(20, 'empty', '#home', merge, 'Validate merge order and return to Home')
    run(22, 'empty', '#home', standalone, 'Read unsegmented transcript and return to Home')
    run(23, 'empty', '#home', analysis, 'Analyze TXT, filter, reopen and recover from missing document')
    run(25, 'activities', '#activities', document_activity, 'Missing activity result, retry and restore focus')
