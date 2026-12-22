"""Portable integration at the menu boundary. No native permissions or capture."""
import runpy
import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from local_asr_server.meeting_detection import (
    ActivityObservation, BROWSER_CALL, MeetingSuggestionPolicy, TEAMS, ZOOM,
)
from local_asr_server.meeting_signals import MeetingSignalObserver
from scripts.probe_meeting_detection import probe


class MeetingSignalTests(unittest.TestCase):
    def setUp(self):
        self.audio = Mock()
        self.power = Mock()
        self.audio.scan.return_value = ActivityObservation("supported")
        self.power.scan.return_value = frozenset()
        self.observer = MeetingSignalObserver(audio=self.audio, power=self.power)

    def test_power_only_and_audio_only_survive_independent_failure(self):
        self.audio.scan.return_value = ActivityObservation("unknown", reason="coreaudio_unavailable")
        self.power.scan.return_value = frozenset({TEAMS})
        event = self.observer.scan()
        self.assertEqual((event.signal_source, event.capability, event.active_bundle_ids),
                         ("power", "supported", {TEAMS}))
        self.power.scan.return_value = None
        self.assertEqual(self.observer.scan().capability, "unknown")
        self.audio.scan.return_value = ActivityObservation("supported", frozenset({ZOOM}))
        event = self.observer.scan()
        self.assertFalse(event.power_available)
        self.assertEqual((event.signal_source, event.active_bundle_ids), ("coreaudio", {ZOOM}))

    def test_browser_consent_and_source_allowlists(self):
        self.audio.scan.return_value = ActivityObservation(
            "supported", frozenset({"com.google.Chrome", BROWSER_CALL}), active_input_processes=1,
        )
        self.power.scan.return_value = frozenset({BROWSER_CALL, "unrelated"})
        self.assertFalse(self.observer.scan().active_bundle_ids)
        self.power.scan.assert_called_with(browser_enabled=False)
        event = self.observer.scan(browser_enabled=True)
        self.assertEqual(event.active_bundle_ids, {BROWSER_CALL})
        self.assertEqual(event.active_input_processes, 1)
        self.assertNotIn("Chrome", repr(event))

    def test_probe_does_not_count_signal_loss_as_browser_exit(self):
        self.power.scan.side_effect = [frozenset({BROWSER_CALL}), None]
        clock = iter([0, 0, 0, 1, 1, 2])
        scanner = Mock()
        scanner.scan.side_effect = lambda: self.observer.scan(browser_enabled=True)
        report = probe(2, 1, observer=scanner, clock=lambda: next(clock), sleeper=lambda _: None)
        self.assertEqual(report["transition_counts"], {"WebRTC:on": 1})
        self.assertEqual(report["power_available_samples"], 1)

    def shell(self):
        # Construct only the menu adapter, substituting the macOS UI bindings.
        modules = {
            "rumps": SimpleNamespace(App=object, timer=lambda _: lambda f: f),
            "local_asr_server.window": SimpleNamespace(ClosedRoomWindowManager=object),
        }
        with patch.dict(sys.modules, modules):
            namespace = runpy.run_path(str(Path(__file__).parents[1] / "src/local_asr_server/menubar.py"))
        app = object.__new__(namespace["ClosedRoomApp"])
        app._meeting_observer = self.observer
        app._meeting_policy = MeetingSuggestionPolicy()
        app._meeting_notifications = Mock(authorization="authorized")
        app._meeting_notifications.notify.return_value = True
        app._meeting_notification_permission_prompted = True
        app._meeting_intent_lock = threading.Lock()
        app._meeting_intents = {}
        app._meeting_suggested_id = None
        app._detected_meeting_item = Mock()
        app._issue_meeting_start_intent = Mock()
        return app

    def test_muted_teams_then_mic_handoff_issues_only_one_intent(self):
        app = self.shell()
        self.power.scan.return_value = frozenset({TEAMS})
        with patch("local_asr_server.settings.load_settings", return_value={"meeting_detection_enabled": True}), \
                patch("time.monotonic", return_value=0) as clock:
            app._refresh_meeting_detection("idle")
            clock.return_value = 5
            app._refresh_meeting_detection("idle")
            token = app._meeting_suggested_id
            self.assertIsNotNone(token)
            self.assertEqual(app.meeting_detection_status()["signal_source"], "power")
            self.audio.scan.return_value = ActivityObservation("supported", frozenset({"com.microsoft.teams"}))
            clock.return_value = 10
            app._refresh_meeting_detection("idle")
            self.assertEqual(app.meeting_detection_status()["signal_source"], "both")
            self.power.scan.return_value = None
            clock.return_value = 15
            app._refresh_meeting_detection("idle")
            app._meeting_notifications.notify.assert_called_once()
            app._issue_meeting_start_intent.assert_not_called()
            for _ in range(2):
                app._meeting_notification_action(token, "record")
            app._issue_meeting_start_intent.assert_called_once()

    def test_revoke_browser_before_click_and_disable_globally(self):
        app = self.shell()
        prefs = {"meeting_detection_enabled": True, "meeting_browser_detection_enabled": True}
        self.power.scan.return_value = frozenset({BROWSER_CALL})
        with patch("local_asr_server.settings.load_settings", return_value=prefs), \
                patch("time.monotonic", return_value=0) as clock:
            app._refresh_meeting_detection("idle")
            clock.return_value = 5
            app._refresh_meeting_detection("idle")
            token = app._meeting_suggested_id
            self.assertIsNotNone(token)
            self.assertEqual(app.meeting_detection_status()["active_apps"], ["WebRTC"])
            prefs["meeting_browser_detection_enabled"] = False
            app._meeting_notification_action(token, "record")
            app._issue_meeting_start_intent.assert_not_called()
            self.assertIsNone(app._meeting_suggested_id)
            prefs["meeting_detection_enabled"] = False
            self.power.reset_mock()
            self.audio.reset_mock()
            app._refresh_meeting_detection("idle")
            self.power.scan.assert_not_called()
            self.audio.scan.assert_not_called()
