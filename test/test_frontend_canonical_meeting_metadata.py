"""Canonical saved Meeting owns editable title/project, reusing recording persistence."""

from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
MEETING = (ROOT / "frontend/src/pages/MeetingDetailPage.tsx").read_text(encoding="utf-8")
LEGACY = (ROOT / "frontend/src/App.tsx").read_text(encoding="utf-8")
PROJECTS = (ROOT / "frontend/src/pages/ProjectsPage.tsx").read_text(encoding="utf-8")
BROWSER = (ROOT / "scripts/browser_saved_meeting_e2e.mjs").read_text(encoding="utf-8")


class CanonicalMeetingMetadataTests(unittest.TestCase):
    def test_title_edit_uses_existing_recording_owner(self) -> None:
        self.assertIn('data-meeting-rename="true"', MEETING)
        self.assertIn('data-meeting-title-input="true"', MEETING)
        self.assertIn("ApiClient.updateRecording(id, { title })", MEETING)
        self.assertIn("editedTitle.trim()", MEETING)
        self.assertIn("t('transcription.titleEmptyError')", MEETING)

    def test_project_edit_uses_same_owner_as_projects(self) -> None:
        self.assertIn('data-meeting-project-edit="true"', MEETING)
        self.assertIn("<ProjectPromptModal", MEETING)
        self.assertIn("workspaceCache.read(PROJECT_SUMMARY_KEY, loadProjectSummaries)", MEETING)
        self.assertNotIn("ApiClient.listProjects()", MEETING)
        self.assertIn("ApiClient.updateRecording(id, { project_name: projectName })", MEETING)
        self.assertIn("const recordingId = activeRecordingForProject.id", PROJECTS)
        self.assertIn("ApiClient.updateRecording(recordingId, { project_name: projectName })", PROJECTS)

    def test_results_bound_to_original_meeting_and_demo_read_only(self) -> None:
        self.assertIn("currentRecordingIdRef.current !== id", MEETING)
        self.assertIn("current?.id === id", MEETING)
        self.assertIn("if (!meeting || !recordingId || demoMode || isBusy) return", MEETING)
        self.assertIn("if (currentRecordingIdRef.current === id)", MEETING)

    def test_full_media_checks_real_recording_updates_and_retry(self) -> None:
        self.assertIn("19-metadata-edit", BROWSER)
        self.assertIn("metadata_title", BROWSER)
        self.assertIn("metadata_project", BROWSER)
        self.assertIn("synthetic metadata outage", BROWSER)
        self.assertIn("saved Meeting project update failed to render persistent metadata", BROWSER)

    def test_legacy_bookmarks_remain_canonical(self) -> None:
        self.assertIn("const legacySavedRecording", LEGACY)
        self.assertIn("window.history.replaceState(null, '', `#meeting/${detail}`)", LEGACY)
        self.assertIn("detail.startsWith('auto/')", LEGACY)


if __name__ == "__main__":
    unittest.main()
