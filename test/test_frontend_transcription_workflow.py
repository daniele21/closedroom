import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class FrontendTranscriptionWorkflowTests(unittest.TestCase):
    def test_meeting_uses_one_action_default_transcription(self) -> None:
        page = (ROOT / "frontend/src/pages/MeetingDetailPage.tsx").read_text(encoding="utf-8")

        self.assertIn("const startDefaultTranscription = async () =>", page)
        self.assertIn("ApiClient.createTranscriptionJob(meeting.id, {", page)
        self.assertIn("visual_intelligence_enabled: false", page)
        self.assertIn("onClick={startDefaultTranscription}", page)

        default_action = page.split("const startDefaultTranscription = async () =>", 1)[1].split(
            "const openAnalysisSetup", 1
        )[0]
        # Do not silently re-resolve the provider after the user has reviewed it.
        self.assertIn("const providers = await privacy.check('transcribe');", default_action)
        self.assertIn("if (!providers) return;", default_action)
        self.assertIn("asr_provider: providers.asr,", default_action)
        self.assertEqual(default_action.count("asr_provider:"), 1)
        privacy = (ROOT / "frontend/src/components/meeting/useMeetingPrivacy.tsx").read_text(encoding="utf-8")
        self.assertIn("asr: saved.asr_provider", privacy)
        self.assertIn("const saved = await ApiClient.getSettings()", privacy)
        for technical_override in (
            "model:",
            "language:",
            "diarization_provider:",
            "speechmatics_model:",
        ):
            self.assertNotIn(technical_override, default_action)

    def test_meeting_keeps_technical_transcription_as_advanced_path(self) -> None:
        page = (ROOT / "frontend/src/pages/MeetingDetailPage.tsx").read_text(encoding="utf-8")

        self.assertIn("const openAdvancedTranscription = () =>", page)
        self.assertIn("recordingTranscriptionRoute(meeting.id", page)
        self.assertIn("openAdvancedTranscription();", page)
        self.assertNotIn("TranscriptionModelModal", page)

    def test_default_notes_preparation_is_one_action_and_deep_options_remain_advanced(self) -> None:
        page = (ROOT / "frontend/src/pages/MeetingDetailPage.tsx").read_text(encoding="utf-8")

        self.assertIn("const startPreparation = async () =>", page)
        self.assertIn("await prepareMeetingNotes(meeting.id, requestedIncludeScreenshots)", page)
        self.assertIn("latestPreparation?.result?.include_screenshots", page)
        choices = (ROOT / "frontend/src/components/meeting/MeetingAnalysisChoices.tsx").read_text(encoding="utf-8")
        self.assertIn("onPrepare={() => void startPreparation()}", page)
        self.assertIn('data-meeting-outcome="summary"', choices)
        self.assertIn("onClick={onPrepare}", choices)
        self.assertIn("disabled={disabled}", choices)
        self.assertIn("'Trascrivi e riassumi' : 'Transcribe and summarize'", page)
        self.assertIn("'Crea sintesi e azioni' : 'Create summary and actions'", page)

        default_action = page.split("const startPreparation = async () =>", 1)[1].split(
            "const startVisualContextAnalysis", 1
        )[0]
        for technical_override in (
            "pipeline_id:",
            "model:",
            "temperature:",
            "reasoning:",
            "max_output_tokens:",
        ):
            self.assertNotIn(technical_override, default_action)

        self.assertIn("startPipeline('meeting_default');", page)
        self.assertIn("'Rigenera solo analisi' : 'Regenerate analysis only'", page)
        self.assertIn("openAnalysisSetup('meeting_deep')", page)
        self.assertIn("<AnalysisSetupModal", page)

    def test_recording_linked_transcript_returns_to_canonical_meeting(self) -> None:
        results = (ROOT / "frontend/src/pages/transcription/components/ResultsStep.tsx").read_text(encoding="utf-8")
        self.assertIn("onClick={() => navigateTo('meeting', recordingId)}", results)
        self.assertIn("if (recordingId) navigateTo('meeting', recordingId);", results)
        self.assertIn("else navigateTo('analysis', transcriptionResult.id || transcriptionResult.saved_id);", results)
        self.assertIn("variant={recordingId ? 'secondary' : 'primary'}", results)
        self.assertIn("Prepare notes in Meeting", results)

    def test_source_links_preselect_before_transcription_lookup(self) -> None:
        helper = (ROOT / "frontend/src/utils/transcriptionRoute.ts").read_text(encoding="utf-8")
        page = (ROOT / "frontend/src/pages/TranscriptionPage.tsx").read_text(encoding="utf-8")
        self.assertIn("if (detailPath === 'import-audio') return 'file'", helper)
        self.assertIn("if (detailPath === 'merge-audio') return 'merge'", helper)
        self.assertIn("setSourceMode(source);", page)
        self.assertIn("navigateTo(recordingRoute ? 'meeting' : origin, recordingRoute?.recordingId)", page)
        self.assertIn("const origin = readOrigin(window.history.state)", page)
        self.assertIn("onClick={leaveSource}", page)
        self.assertIn("onCancel={leaveSource}", page)

    def test_canonical_redirect_preserves_merged_and_orphaned_results(self) -> None:
        page = (ROOT / "frontend/src/pages/TranscriptionPage.tsx").read_text(encoding="utf-8")
        branch = page.split("ApiClient.getTranscription(detailPath, controller.signal, true)", 1)[1].split("setTranscriptionResult(tr)", 1)[0]
        self.assertIn("tr.recording_id && !tr.merged_sources?.length", branch)
        self.assertIn("if (recording?.id === tr.recording_id)", branch)
        self.assertIn("navigateTo('meeting', recording.id)", branch)
        self.assertIn("if (stale()) return;", branch.split("await ApiClient.getRecording", 1)[1])
        self.assertIn("controller.abort();", page)

    def test_recording_route_contract_is_centralized(self) -> None:
        route_helper = (ROOT / "frontend/src/utils/transcriptionRoute.ts").read_text(encoding="utf-8")
        transcription_page = (ROOT / "frontend/src/pages/TranscriptionPage.tsx").read_text(encoding="utf-8")

        self.assertIn("recordingTranscriptionRoute", route_helper)
        self.assertIn("parseRecordingTranscriptionRoute", route_helper)
        self.assertIn("parseRecordingTranscriptionRoute(detailPath)", transcription_page)
        self.assertNotIn("detailPath.startsWith('file-')", transcription_page)


if __name__ == "__main__":
    unittest.main()
