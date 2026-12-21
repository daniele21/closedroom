"""Cross-page checks against the production frontend and synthetic services."""
from playwright.sync_api import expect

from uxrun import run


def activity(page):
    job = page.locator('[data-activity-id="first"] button').first
    job.click()
    page.locator('[data-workspace-page="meeting"] section button:has(.lucide-arrow-left)').first.click()
    expect(job).to_be_focused()


def menu(page, index):
    page.locator('.workspace-settings-trigger').click()
    page.locator('#app-settings-menu [role=menuitem]').nth(index).click()


def settings(page):
    writes = []

    def respond(route):
        if route.request.method != 'POST':
            return route.fallback()
        writes.append(route.request.post_data_json)
        if len(writes) == 1:
            return route.fulfill(status=503, json={"detail": "Temporary save failure"})
        route.fallback()

    page.route('**/v1/settings', respond)
    menu(page, 0)
    page.locator('[data-settings-return]').click()
    page.wait_for_url('**/#projects')
    assert not writes
    menu(page, 0)
    gcs = page.locator('#settings-storage-gcs')
    gcs.check()
    save = page.get_by_role('button', name='Save and return')
    save.click()
    page.get_by_text('Temporary save failure', exact=False).first.wait_for()
    expect(gcs).to_be_checked()
    expect(save).to_be_enabled()
    save.click()
    page.wait_for_url('**/#projects')
    assert len(writes) == 2 and writes[0] == writes[1]
    assert writes[1]['storage_preference'] == 'gcs'
    menu(page, 0)
    expect(gcs).to_be_checked()


def tour(page):
    page.locator('[data-workspace-page=projects]').wait_for()
    menu(page, 1)
    popover = page.locator('[data-tour=guided-tour-popover]')
    page.locator('[data-tour=today-summary]').wait_for()
    for _ in range(3):
        popover.locator('button').last.click()
    page.locator('[data-tour=mock-recording]').wait_for()
    expect(page.locator('#new-meeting-project')).to_have_count(0)
    popover.locator('button').first.click()
    page.wait_for_url('**/#projects')
    expect(popover).to_have_count(0)


def demo(page):
    page.route('**/v1/system/*mock-data*', lambda route: route.fulfill(json={'ok': True}))
    with page.expect_event("load"):
        menu(page, 2)
    page.wait_for_function("localStorage.demoMode==='true' && location.hash==='#home'")
    page.get_by_role('button', name='View all actions →').click()
    dialog = page.locator('[role=dialog]')
    dialog.locator('input').wait_for()
    page.keyboard.press('Escape')
    expect(dialog).to_be_hidden()
    with page.expect_event("load"):
        menu(page, 2)
    page.wait_for_function("localStorage.demoMode==='false' && location.hash==='#projects'")
    page.locator('[data-workspace-page=projects]').wait_for()


def legacy(page):
    def check_detail():
        page.wait_for_url('**/#meeting/first')
        page.locator('[data-workspace-page="meeting"] section button:has(.lucide-arrow-left)').first.click()
        page.wait_for_url('**/#meetings')

    check_detail()
    page.goto(page.url.split('#')[0] + '#record/first')
    check_detail()


if __name__ == '__main__':
    run(24, 'activities', '#activities', activity, 'Active work returns to the selected job')
    run(26, 'workspace_coherence', '#projects', settings, 'Cancel, failed save, retry and return')
    run(27, 'workspace_coherence', '#projects', tour, 'Tour exit restores Projects')
    run(28, 'workspace_coherence', '#projects', demo, 'Demo exit restores the original list')
    run(29, 'activities', '#recording/first', legacy, 'Both legacy recording aliases resolve to meeting and library')
