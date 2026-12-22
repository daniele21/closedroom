from __future__ import annotations

import unittest
from pathlib import Path


ROOT = Path(__file__).parents[1]
MEETING_PAGE = ROOT / "frontend" / "src" / "pages" / "MeetingDetailPage.tsx"
MEETING_ACCESSORIES = ROOT / "frontend" / "src" / "hooks" / "useMeetingAccessories.ts"


class FrontendMeetingFastOpenContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self.source = MEETING_PAGE.read_text(encoding="utf-8")
        self.accessories = MEETING_ACCESSORIES.read_text(encoding="utf-8")

    def test_advanced_transcription_returns_to_same_meeting_tab_once(self) -> None:
        start = self.source.index("const openAdvancedTranscription =")
        handoff = self.source[start:self.source.index("const handleSaveTitle =", start)]
        self.assertIn("advancedReturn = { recordingId: meeting.id, tab: activeTab };", handoff)
        self.assertNotIn("Storage", handoff)
        self.assertNotIn("activeTab", handoff.split("navigateTo(", 1)[1])
        start = self.source.index("const owner = tabOwnerRef.current;")
        restore = self.source[start:self.source.index("void load(Boolean(cached", start)]
        self.assertIn("!owner || owner.recordingId !== recordingId || owner.demoMode !== demoMode", restore)
        self.assertIn("!demoMode && advancedReturn?.recordingId === recordingId", restore)
        self.assertIn("advancedReturn = null;", restore)
        self.assertIn("userSelectedTabRef.current = previousTab !== null;", restore)
        self.assertIn("setActiveTab(previousTab ?? (cached && Object.keys(cached.latest_analysis || {}).length", restore)

    def test_missing_and_failed_detail_buttons_use_the_actual_origin(self) -> None:
        self.assertEqual(self.source.count("{backLabel || t('meeting.backToToday')}"), 2)

    def test_core_load_is_independent_from_accessory_routes(self) -> None:
        start = self.source.index("const load = (force = true) => {")
        end = self.source.index("\n  useEffect(() => {", start)
        core_load = self.source[start:end]

        self.assertIn("ApiClient.getMeeting(recordingId, signal)", core_load)
        self.assertNotIn("ApiClient.getMeetingDiagnostics", core_load)
        self.assertNotIn("ApiClient.recordingVisualFrames", core_load)
        self.assertNotIn("Promise.all", core_load)

    def test_diagnostics_and_visual_routes_are_disclosure_driven(self) -> None:
        self.assertIn("if (!detailsOpen", self.source)
        self.assertIn("useMeetingAccessories", self.source)
        self.assertIn("ApiClient.getMeetingDiagnostics(recordingId, controller.signal)", self.accessories)
        self.assertIn("activeTab !== 'analysis'", self.source)
        self.assertIn("ApiClient.recordingVisualFrames(recordingId, controller.signal, true)", self.accessories)
        self.assertIn("visualResultAvailable && activeTab === 'analysis'", self.source)
        self.assertIn("visualResultAvailable && selectedScreenshot !== null", self.source)
        self.assertIn("selectedScreenshotKey?.meetingId === recordingId", self.source)
        self.assertIn("setSelectedScreenshotKey({ meetingId: recordingId, id: shot.screenshot_id })", self.source)
        self.assertNotIn("keyMomentVisualRequested", self.source)
        self.assertIn("visualData?.source_validity?.status === 'stale'", self.source)

    def test_stale_core_loads_are_ignored_and_terminal_reloads_are_coalesced(self) -> None:
        self.assertIn("loadInFlightRef", self.source)
        self.assertIn("if (activeLoad?.key === key)", self.source)
        self.assertIn("activeLoad.queued = true", self.source)
        self.assertIn("if (loadInFlightRef.current !== request) return;", self.source)
        self.assertIn("if (request.queued) void load();", self.source)
        self.assertIn("loadInFlightRef.current = null", self.source)

    def test_compact_meeting_hydrates_full_transcript_without_second_primary_voice_route(self) -> None:
        self.assertIn("ApiClient.getTranscription(transcriptionId, signal)", self.source)
        self.assertIn("Array.isArray(trans?.segments)", self.source)
        self.assertIn("speakerAutoLink?.meetingId === selectedMeeting.id", self.source)
        self.assertIn("currentRecordingIdRef.current !== selectedMeeting.id", self.source)
        self.assertIn("Array.isArray(current.transcription?.segments)", self.source)
        self.assertIn("data-transcript-detail-loading", self.source)
        self.assertIn("data-transcript-detail-error", self.source)
        self.assertIn("setTranscriptDetailRetry((n) => n + 1)", self.source)
        self.assertNotIn("t('meeting.openTranscriptTools')", self.source)
        self.assertIn("onIdentifySpeakers={() => selectTab('speakers')}", self.source)

    def test_turns_and_accessory_reads_are_demand_scoped_and_abortable(self) -> None:
        self.assertIn("transcriptNeeded", self.source)
        self.assertIn("activeTab === 'transcript' || activeTab === 'speakers'", self.source)
        self.assertIn("companionDemand.demanded", self.source)
        self.assertIn("sourcesDemand.demanded", self.source)
        self.assertIn("if (!transcriptNeeded || !selectedMeeting", self.source)
        self.assertIn("ref={companionDemand.ref}", self.source)
        self.assertIn("ref={sourcesDemand.ref}", self.source)
        self.assertIn("workspaceCache.read(`transcript:${transcriptionId}`", self.source)
        self.assertIn("ttl: 120_000", self.source)
        self.assertIn("controller.abort()", self.source)
        self.assertIn("workspaceCache.read(key, (signal) => fetchItems(recordingId, signal)", self.accessories)
        self.assertIn("controllerRef.current?.abort()", self.accessories)
        self.assertIn("speakerAdvancedOpen &&", self.source)

    def test_absent_timed_segments_do_not_claim_zero_utterances(self) -> None:
        # Rich transcript is a separate read model. Absence is not a zero.
        self.assertIn("turnIndex?.segment_count ?? meeting?.transcription?.segments?.length", self.source)
        self.assertIn("transcriptReady", self.source)
        self.assertNotIn("meeting.transcription.segments?.length || 0", self.source)

    def test_accessory_failures_have_local_retry_state(self) -> None:
        self.assertIn("diagnosticsError", self.source)
        self.assertIn("visualFramesError", self.source)
        self.assertIn("onClick={loadDiagnostics}", self.source)
        self.assertIn("onClick={loadVisualFrames}", self.source)


if __name__ == "__main__":
    unittest.main()
