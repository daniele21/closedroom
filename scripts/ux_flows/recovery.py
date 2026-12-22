"""Simulate activity-service interruptions with no native capture or real jobs."""
from playwright.sync_api import expect

from uxrun import run


def service_restart(page):
    first = page.locator('[data-activity-id="first"]')
    expect(first.get_by_role('progressbar')).to_be_visible()
    view = page.locator('[data-activities-page]')
    alert = view.get_by_role('alert')
    refresh = view.get_by_role('button', name='Refresh')
    writes = []
    offline = True

    def track_write(request):
        if request.method not in ('GET', 'HEAD', 'OPTIONS') and '/v1/session' not in request.url:
            writes.append(request.url)

    page.on('request', track_write)

    def snapshot(route):
        if offline:
            return route.abort('connectionrefused')
        payload = route.fetch().json()
        for job in payload['items']:
            job.update(status='interrupted', current_step='interrupted')
        route.fulfill(json={**payload, 'active_count': 0, 'queue_depth': 0})

    page.route('**/v1/activities', snapshot)
    refresh.click()
    expect(alert).to_contain_text('Cannot connect')
    expect(first).to_be_visible()
    expect(view.locator('[data-meeting-job-progress] button')).to_have_count(0)

    # A cold start during an outage cannot establish that the queue is empty.
    page.reload()
    expect(alert).to_contain_text('Cannot connect')
    expect(view.get_by_text('No work in progress.')).to_have_count(0)
    expect(view.locator('#active-activities')).to_have_text('Running and waiting')
    offline = False
    page.evaluate("window.dispatchEvent(new Event('focus'))")
    expect(view.get_by_text('Interrupted by restart')).to_have_count(2)
    expect(alert).to_have_count(0)
    expect(view.get_by_text('No work in progress.')).to_be_visible()
    expect(view.locator('[data-meeting-job-progress]')).to_have_count(0)
    assert not writes, writes


def lost_cancel_reply(page):
    # The server accepts cancellation but the response is lost. Only reconcile
    # state after a reload; never automatically repeat a destructive request.
    attempts = []
    # Keep the pre-reload read side stable even if a background poll runs.
    initial = page.evaluate("async () => (await fetch('/v1/activities')).json()")
    page.route('**/v1/activities', lambda route: route.fulfill(json=initial))

    def cancel(route):
        attempts.append(route.request.method)
        receipt = route.fetch()
        assert receipt.ok
        route.abort('connectionreset')

    page.route('**/v1/jobs/second/cancel', cancel)
    queued = page.locator('[data-activity-id="second"]')
    queued.locator('[data-meeting-job-progress] button').click()
    expect(queued.get_by_role('alert')).to_contain_text('Cancellation not confirmed')
    page.unroute('**/v1/activities')
    page.reload()
    expect(queued.get_by_text('Cancelled', exact=True)).to_be_visible()
    expect(queued.locator('[data-meeting-job-progress]')).to_have_count(0)
    expect(page.locator('[data-activity-id="first"] [role=progressbar]')).to_be_visible()
    assert attempts == ['POST'], attempts


if __name__ == '__main__':
    run(41, 'activities', '#activities', service_restart, 'Offline restart and interrupted jobs')
    run(42, 'activities', '#activities', lost_cancel_reply, 'Lost cancellation reply and reconciliation')
