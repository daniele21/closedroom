from __future__ import annotations

import unittest
from pathlib import Path


ROOT = Path(__file__).parents[1]
DASHBOARD = ROOT / "frontend" / "src" / "pages" / "DashboardPage.tsx"
SEARCH_DIALOG = ROOT / "frontend" / "src" / "components" / "workspace" / "MeetingSearchDialog.tsx"
SEARCH_API = ROOT / "frontend" / "src" / "api" / "meetingSearchApi.ts"


class FrontendArchiveSearchContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self.dashboard = DASHBOARD.read_text(encoding="utf-8")
        self.dialog = SEARCH_DIALOG.read_text(encoding="utf-8")
        self.api = SEARCH_API.read_text(encoding="utf-8")

    def test_today_view_no_longer_searches_compact_transcript_preview(self) -> None:
        self.assertNotIn("searchedMeetings", self.dashboard)
        self.assertNotIn("transcription?.text?.slice(0, 800)", self.dashboard)
        self.assertIn("meetings.filter((meeting) => isWithinTimeRange", self.dashboard)

    def test_command_k_opens_complete_search_dialog(self) -> None:
        self.assertIn("e.key.toLowerCase() === 'k'", self.dashboard)
        self.assertIn("setIsSearchOpen(true)", self.dashboard)
        self.assertIn("<MeetingSearchDialog", self.dashboard)
        self.assertIn("onOpenMeeting={(id) => navigateTo('meeting', id, true)}", self.dashboard)

    def test_one_library_dialog_owns_full_search_and_archive(self) -> None:
        self.assertNotIn("<MeetingListDialog", self.dashboard)
        self.assertIn("const openLibrary = () =>", self.dashboard)
        self.assertIn("onClick={openLibrary}", self.dashboard)
        self.assertIn("initialView={libraryView}", self.dashboard)
        self.assertIn("data-archived-meetings=\"true\"", self.dialog)
        self.assertIn("setShowArchived(true)", self.dialog)
        self.assertIn("searchMeetingArchive(query, 1, PAGE_SIZE, controller.signal, showArchived, force)", self.dialog)
        self.assertIn("searchMeetingArchive(query, page + 1, PAGE_SIZE, controller.signal, showArchived)", self.dialog)
        self.assertIn("if (archived) params.set('archived', 'true')", self.api)

    def test_full_meeting_page_and_quick_search_share_one_query_owner(self) -> None:
        page = (ROOT / "frontend/src/pages/MeetingsPage.tsx").read_text(encoding="utf-8")
        self.assertIn("<MeetingArchiveExplorer", page)
        self.assertIn("getDemoMeetings(lang)", page)
        self.assertIn("export function MeetingArchiveExplorer", self.dialog)
        self.assertIn("<MeetingArchiveExplorer {...props} />", self.dialog)
        self.assertIn("onOpenMeeting={(id) => navigateTo('meeting', id)}", page)
        self.assertIn("onClick={() => navigateTo('meetings')}", self.dashboard)

    def test_obsolete_competing_meeting_list_component_is_gone(self) -> None:
        self.assertFalse((ROOT / "frontend/src/components/workspace/MeetingListDialog.tsx").exists())
        self.assertNotIn("MeetingListDialog", self.dashboard)

    def test_full_library_has_adaptive_height_without_dialog_autofocus(self) -> None:
        page = (ROOT / "frontend/src/pages/MeetingsPage.tsx").read_text(encoding="utf-8")
        self.assertIn("<MeetingArchiveExplorer", page)
        self.assertIn("fullPage", page)
        self.assertIn("autoFocus={!fullPage}", self.dialog)
        self.assertIn("min-h-[240px]", self.dialog)
        self.assertIn("setRetryKey((previous) => previous + 1)", self.dialog)
        self.assertIn("setLoadMoreError", self.dialog)

    def test_search_is_server_side_bounded_and_paged(self) -> None:
        self.assertIn("const PAGE_SIZE = 25", self.dialog)
        self.assertIn("searchMeetingArchive(query, 1, PAGE_SIZE", self.dialog)
        self.assertIn("searchMeetingArchive(query, page + 1, PAGE_SIZE, controller.signal, showArchived)", self.dialog)
        self.assertIn("response.has_more", self.dialog)
        self.assertIn("Math.min(limit, 50)", self.api)
        self.assertIn("/v1/meeting-summaries?", self.api)
        self.assertIn("workspaceCache.read<MeetingArchiveSearchResponse>", self.api)
        self.assertIn("peekMeetingArchive(query, 1, PAGE_SIZE, showArchived)", self.dialog)
        self.assertIn("loadMoreController.current?.abort()", self.dialog)
        self.assertIn("q: query", self.api)
        self.assertIn("page: String(Math.max(1, page))", self.api)

    def test_stale_search_responses_do_not_replace_new_query_results(self) -> None:
        self.assertIn("generationRef", self.dialog)
        self.assertIn("generation !== generationRef.current", self.dialog)
        self.assertIn("controller.abort()", self.dialog)

    def test_search_exposes_loading_error_empty_and_more_states(self) -> None:
        self.assertIn("loading ?", self.dialog)
        self.assertIn("Search unavailable", self.dialog)
        self.assertIn("No meetings found", self.dialog)
        self.assertIn("Load more", self.dialog)
        self.assertIn('aria-live="polite"', self.dialog)

    def test_empty_or_unchanged_query_opens_without_artificial_debounce(self) -> None:
        # Initial local archive metadata should not wait for the typing-only debounce.
        self.assertIn("const previousQueryRef = useRef(query);", self.dialog)
        self.assertIn("const queryChanged = previousQueryRef.current !== query;", self.dialog)
        self.assertIn("previousQueryRef.current = query;", self.dialog)
        self.assertIn("}, queryChanged ? 180 : 0);", self.dialog)
        self.assertIn("controller.abort()", self.dialog)

    def test_query_survives_navigation_without_loading_entire_archive(self) -> None:
        self.assertIn("sessionStorage.setItem(QUERY_STORAGE_KEY, query)", self.dialog)
        self.assertIn("sessionStorage.setItem(VIEW_STORAGE_KEY, showArchived ? 'archived' : 'active')", self.dialog)
        self.assertIn("sessionStorage.getItem(VIEW_STORAGE_KEY) === 'archived'", self.dialog)
        self.assertNotIn("ApiClient.listMeetings", self.dialog)
        self.assertNotIn("setMeetings", self.dialog)


if __name__ == "__main__":
    unittest.main()
