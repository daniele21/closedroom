from __future__ import annotations

import unittest
from pathlib import Path

ROOT = Path(__file__).parents[1]


class MeetingDetectionFrontendContractTests(unittest.TestCase):
    def test_notification_start_must_claim_one_time_intent_before_capture(self):
        page = (ROOT / "frontend/src/pages/NewRecordingPage.tsx").read_text()
        self.assertIn("claimMeetingStartIntent(autoStartToken)", page)
        self.assertIn("if (!claimed.accepted) return", page)
        self.assertIn("!nativeCaptureReady || !storageReady", page)
        self.assertIn("recorder.startRecording('', '', '', 'both', undefined, '', true)", page)
        self.assertIn("meetingStartFeedback(autoStartToken, 'recording_ready')", page)
        harness = (ROOT / "scripts/browser_record_while_ai_busy_e2e.mjs").read_text()
        self.assertIn("NOTIFICATION_START", harness)
        self.assertIn("notificationClaims !== 1", harness)
        self.assertIn("meeting-detection-start", harness)
        suite = (ROOT / "scripts/browser_meeting_ui_e2e.mjs").read_text()
        self.assertIn("CLOSEDROOM_MEETING_DETECTION_E2E: '1'", suite)

    def test_live_diagnostics_and_recovery_are_visible_in_settings(self):
        page = (ROOT / "frontend/src/pages/SettingsPage.tsx").read_text()
        self.assertIn("data-meeting-detection-diagnostics", page)
        self.assertIn("active_apps", page)
        self.assertIn("active_input_processes", page)
        self.assertIn("handleMeetingNotificationPermission", page)
        self.assertIn("handleOpenMenuBarSettings", page)

    def test_auto_route_is_distinct_from_opening_saved_recording(self):
        app = (ROOT / "frontend/src/App.tsx").read_text()
        self.assertIn("routeDetail?.startsWith('auto/')", app)
        self.assertIn("!detail.startsWith('auto/')", app)
        self.assertIn("legacySavedRecording ? 'meeting' : pageName", app)
        self.assertIn("autoStartToken={routeDetail?.startsWith('auto/') ? routeDetail.slice(5) : undefined}", app)

    def test_native_only_request_fails_closed_without_fallback(self):
        hook = (ROOT / "frontend/src/hooks/useRecorder.ts").read_text()
        self.assertIn("const nativeAvailable = capabilities?.default_backend === 'native'", hook)
        self.assertIn("if (!nativeAvailable && (requireNative || mode !== 'mic_only'))", hook)
        self.assertIn("nativeCaptureRequiredForComputerAudio", hook)
        self.assertIn("createCaptureReservation()", hook)
        self.assertIn("data.type === 'ready'", hook)

    def test_browser_detection_is_separate_and_generic(self):
        page = (ROOT / "frontend/src/pages/SettingsPage.tsx").read_text()
        self.assertIn("setBrowserDetectionEnabled] = useState(false)", page)
        self.assertIn("settings.meeting_browser_detection_enabled === true", page)
        self.assertIn("meeting_browser_detection_enabled: browserDetectionEnabled", page)
        self.assertIn('aria-describedby="browser-detection-help"', page)
        self.assertIn("meeting_detection.power_available === false", page)
        self.assertIn("meetingSignalLabel(menuBarStatus.meeting_detection.signal_source", page)
        self.assertIn("WebRTC", page)

    def test_detection_default_is_visible_and_setting_stays_reversible(self):
        page = (ROOT / "frontend/src/pages/SettingsPage.tsx").read_text()
        self.assertIn("data-settings-meeting-detection", page)
        self.assertIn("checked={meetingDetectionEnabled}", page)
        self.assertIn("setMeetingDetectionEnabled] = useState(true)", page)
        self.assertIn("notification_delivery?.state", page)
        self.assertIn("meeting_detection_enabled: meetingDetectionEnabled", page)
        self.assertIn("meetingDetectionEnabled && !meetingDetectionWasEnabled", page)
        self.assertIn("handleMeetingNotificationPermission", page)


if __name__ == "__main__":
    unittest.main()
