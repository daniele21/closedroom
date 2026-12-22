"""Simulated native snapshots. Real IOKit signal coverage requires a Mac."""
import ctypes as C
import unittest
from unittest.mock import Mock, patch

from local_asr_server.meeting_power import (
    PowerAssertionObserver, _NativeAssertions, classify_assertion,
)


class PowerSignalTests(unittest.TestCase):
    def test_recognizes_specific_teams_signal_without_browser_opt_in(self):
        for process in ("MSTeams", "Microsoft Teams", "Microsoft Teams WebView", "Microsoft Teams (work or school)"):
            for name in ("MICROSOFT TEAMS CALL IN PROGRESS", "Call in progress"):
                self.assertEqual(classify_assertion(process, name, browser_enabled=False), "com.microsoft.teams2")

    def test_browser_opt_in_is_required_for_allowed_browsers_and_helpers(self):
        for process in ("Google Chrome", "Microsoft Edge", "Chromium", "Google Chrome Helper (Renderer)", "Arc"):
            name = "WebRTC has active PeerConnections"
            self.assertIsNone(classify_assertion(process, name, browser_enabled=False))
            self.assertEqual(classify_assertion(process, name, browser_enabled=True), "browser.webrtc")

    def test_idle_video_and_unrelated_owners_are_not_meetings(self):
        for process, name in (
            ("Microsoft Teams WebView", "Video Wake Lock"),
            ("MSTeams", "WebRTC has active PeerConnections"),
            ("Google Chrome", "WebRTC has no active PeerConnections"),
            ("Google Chrome", "Video Wake Lock"),
            ("Google Chrome", "Call in progress"),
            ("Google Chrome unrelated", "WebRTC has active PeerConnections"),
            ("Slack", "WebRTC has active PeerConnections"),
            ("MSTeams", "No call in progress"),
            ("Other", "Microsoft Teams Call in progress"),
        ):
            self.assertIsNone(classify_assertion(process, name, browser_enabled=True))

    def test_unavailable_platform_never_loads_frameworks(self):
        with patch("local_asr_server.meeting_power.sys.platform", "linux"), patch(
            "local_asr_server.meeting_power._NativeAssertions"
        ) as native:
            self.assertIsNone(PowerAssertionObserver().scan(browser_enabled=True))
            native.assert_not_called()

    def test_temporary_failure_is_unknown_and_next_scan_reuses_reader(self):
        with patch("local_asr_server.meeting_power.sys.platform", "darwin"), patch(
            "local_asr_server.meeting_power._NativeAssertions"
        ) as native:
            observer = PowerAssertionObserver()
            native.return_value.scan.side_effect = [OSError("private"), frozenset()]
            self.assertIsNone(observer.scan(browser_enabled=True))
            self.assertEqual(observer.scan(browser_enabled=False), frozenset())
            native.assert_called_once()
            native.return_value.scan.assert_called_with(browser_enabled=False)


class NativeSnapshotTests(unittest.TestCase):
    def setUp(self):
        # Mirror references borrowed from CoreFoundation without loading macOS frameworks.
        reader = self.reader = _NativeAssertions.__new__(_NativeAssertions)
        reader.dictionary, reader.array, reader.number, reader.string = 1, 2, 3, 4

        def copy(target):
            C.cast(target, C.POINTER(C.c_void_p))[0] = 100
            return 0

        reader.copy = copy
        reader.count = lambda _: 1
        reader.type_of = lambda value: {110: 2, 130: 3}.get(getattr(value, "value", value), 4 if isinstance(value, bytes) else 1)
        reader.values = lambda _, keys, values: values.__setitem__(0, 110)
        reader.make_key = lambda _, key, encoding: key
        reader.release = Mock()
        reader.length = lambda _: 2
        reader.at = lambda _, i: i + 120
        reader.read_string = lambda value, buf, *_: setattr(buf, "value", value) or True
        reader.read_number = lambda value, kind, target: True  # inactive, destination stays zero
        self.entries = {
            120: {b"Process Name": b"MSTeams", b"AssertName": b"Call in progress", b"AssertLevel": 130},
            121: {b"Process Name": b"Google Chrome", b"AssertName": b"WebRTC has active PeerConnections"},
        }
        reader.get = Mock(side_effect=lambda entry, field: self.entries[entry].get(field))

    def test_inactive_level_and_opt_out_skip_name_reads(self):
        self.assertEqual(self.reader.scan(browser_enabled=False), frozenset())
        self.assertFalse(any(call.args[1] == b"AssertName" for call in self.reader.get.call_args_list))
        self.assertEqual(self.reader.release.call_count, 4)  # snapshot and three keys

    def test_two_signals_are_normalized_without_process_metadata(self):
        def read_number(value, kind, target):
            C.cast(target, C.POINTER(C.c_int32))[0] = 255
            return True

        self.reader.read_number = read_number
        self.assertEqual(self.reader.scan(browser_enabled=True), {"com.microsoft.teams2", "browser.webrtc"})

    def test_snapshot_bounds_and_cleanup_on_native_error(self):
        self.reader.length = lambda _: 999999
        self.assertIsNone(self.reader.scan(browser_enabled=True))
        self.assertEqual(self.reader.release.call_count, 4)
        self.reader.length = Mock(side_effect=OSError("native"))
        with self.assertRaises(OSError):
            self.reader.scan(browser_enabled=True)
        self.assertEqual(self.reader.release.call_count, 8)
