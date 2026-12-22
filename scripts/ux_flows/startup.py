"""Verify language switching and the cold path before optional features load."""
from playwright.sync_api import expect

from uxrun import run


def startup(page):
    page.locator('.workspace-settings-trigger').wait_for()
    for lang, label in [('Italiano', 'Registra riunione'), ('English', 'Record meeting')]:
        page.locator('.workspace-settings-trigger').click()
        item = page.get_by_role('menuitemradio', name=lang)
        item.click()
        expect(item).to_have_attribute('aria-checked', 'true')
        page.keyboard.press('Escape')
        page.locator('.workspace-new-meeting').click()
        expect(page.locator('[data-create=recording]')).to_have_accessible_name(label)
        page.keyboard.press('Escape')
    resources = page.evaluate("performance.getEntriesByType('resource').map(e => e.name)")
    for name in ('TourOverlay', 'TourRecordingMock', 'InsightDetailContent', 'demoData'):
        assert not any('/' + name + '-' in url for url in resources), name


if __name__ == '__main__':
    run(51, 'workspace_coherence', '#home', startup, 'Cold start and IT/EN workspace actions')
