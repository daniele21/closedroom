from __future__ import annotations

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROJECTS = ROOT / "frontend/src/pages/ProjectsPage.tsx"


class ProjectContextTests(unittest.TestCase):
    def test_local_ui_context_survives_project_view_remount(self) -> None:
        page = PROJECTS.read_text(encoding="utf-8")
        for expected in (
            "PROJECT_VIEW_STORAGE_KEY = 'closedroom.projects.view'",
            "function restoreProjectView()",
            "useMemo(restoreProjectView, [])",
            "useState(savedProjectView.name)",
            "useState<TimeRangeState>(savedProjectView.range)",
            "sessionStorage.setItem(PROJECT_VIEW_STORAGE_KEY, JSON.stringify({",
        ):
            self.assertIn(expected, page)
        # A single project date range now drives Meetings and all derived insights.
        # Old persisted actionScope is intentionally ignored on rehydrate.
        self.assertIn("const actionItems = actionItemsAll;", page)
        self.assertNotIn("useState<ActionScope>", page)
        self.assertNotIn("actionScope:", page)
        self.assertIn("projectRange,\n", page)
        self.assertIn("useState(savedProjectView.query)", page)
        self.assertIn("useState(savedProjectView.showAll)", page)
        self.assertIn("query: sidebarQuery", page)
        self.assertIn("showAll: showAllTimeline", page)
        self.assertIn("data.query.slice(0, 200)", page)
        self.assertIn("data.showAll === true", page)

    def test_recording_uses_only_visible_project_without_persisting_a_pending_choice(self) -> None:
        app = (ROOT / "frontend/src/App.tsx").read_text(encoding="utf-8")
        page = PROJECTS.read_text(encoding="utf-8")
        recording = (PROJECTS.parent / "NewRecordingPage.tsx").read_text(encoding="utf-8")
        self.assertIn("!selectedSummary.is_unassigned", page)
        self.assertIn("return () => onProjectChange('')", page)
        self.assertIn("<NewItemDialog project={projectContext}", app)
        self.assertIn("initialProject={routeDetail ? '' : projectContext}", app)
        self.assertIn("useState(initialProject)", recording)
        self.assertNotIn("NEW_RECORDING_PROJECT_STORAGE_KEY", recording + page)
        self.assertIn("!recordingFlowLocked && !autoStartToken", recording)

    def test_project_list_is_compact_and_timeline_follows_only_selected_overview(self) -> None:
        page = PROJECTS.read_text(encoding="utf-8")
        queries = (PROJECTS.parent.parent / "features/projects/projectQueries.ts").read_text(encoding="utf-8")
        sidebar = (PROJECTS.parent.parent / "components/workspace/MeetingWorkspace.tsx").read_text(encoding="utf-8")
        self.assertIn("useProjectSummaries(!demoMode)", page)
        self.assertIn("useProjectOverview(!demoMode && selectedSummary ? selectedSummary.name : null)", page)
        self.assertIn("ApiClient.listProjectSummaries(signal)", queries)
        self.assertIn("ApiClient.getProjectOverview(name, signal)", queries)
        self.assertIn("workspaceCache.subscribe(key", queries)
        self.assertIn("projects: ProjectSummary[]", sidebar)
        self.assertIn("project.meeting_count", sidebar)
        self.assertNotIn("projectViewSnapshot", page)
        self.assertNotIn("ApiClient.listProjects()", page)

    def test_bad_storage_and_stale_selected_project_recover_safely(self) -> None:
        page = PROJECTS.read_text(encoding="utf-8")
        self.assertIn("catch {\n    return fallback;", page)
        self.assertIn("if (loading || (!demoMode && (summaryQuery.loading || summaryQuery.data === undefined))) return;", page)
        self.assertIn("projects.find(project => project.name === selectedProjectName)", page)
        self.assertIn("projects.find(project => project.name === moveDestinationRef.current)", page)
        self.assertIn("setSelectedProjectName(selectedSummary?.name ?? '')", page)
        self.assertIn("if (loading || demoMode) return;", page)


if __name__ == "__main__":
    unittest.main()
