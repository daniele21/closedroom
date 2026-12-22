from __future__ import annotations

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from pydantic import ValidationError

from local_asr_server.schemas import SettingsRequest
from local_asr_server.settings import DEFAULT_SETTINGS, load_settings
from local_asr_server.services.settings_service import SettingsService


class MeetingDetectionSettingsTests(unittest.TestCase):
    def test_default_enabled_but_saved_explicit_off_is_preserved(self):
        self.assertIs(DEFAULT_SETTINGS["meeting_detection_enabled"], True)
        with TemporaryDirectory() as folder:
            settings_path = Path(folder) / "settings.json"
            with patch("local_asr_server.settings.get_settings_file", return_value=settings_path):
                self.assertIs(load_settings()["meeting_detection_enabled"], True)
                settings_path.write_text('{"meeting_detection_enabled": false}', encoding="utf-8")
                self.assertIs(load_settings()["meeting_detection_enabled"], False)

    def test_browser_opt_in_requires_explicit_true_and_persists_independently(self):
        key = "meeting_browser_detection_enabled"
        self.assertIs(DEFAULT_SETTINGS[key], False)
        service = SettingsService()
        with TemporaryDirectory() as folder:
            path = Path(folder) / "settings.json"
            with patch("local_asr_server.settings.get_settings_file", return_value=path):
                self.assertIs(load_settings()[key], False)
                for value in (1, "true", "false", None):
                    path.write_text(json.dumps({key: value}), encoding="utf-8")
                    self.assertIs(load_settings()[key], False)
                path.write_text('{"meeting_detection_enabled": false}', encoding="utf-8")
                self.assertIs(load_settings()[key], False)
                service.update(SettingsRequest(meeting_browser_detection_enabled=True))
                self.assertIs(service.get_public()[key], True)
                self.assertIs(load_settings()["meeting_detection_enabled"], False)
                service.update(SettingsRequest(meeting_detection_enabled=True))
                self.assertIs(load_settings()[key], True)
                service.update(SettingsRequest(meeting_browser_detection_enabled=False))
                self.assertIs(service.get_public()[key], False)
                self.assertIs(load_settings()["meeting_detection_enabled"], True)

    def test_browser_setting_rejects_coerced_opt_in(self):
        for value in (1, "true", "yes"):
            with self.assertRaises(ValidationError):
                SettingsRequest(meeting_browser_detection_enabled=value)
        self.assertNotIn("meeting_browser_detection_enabled",
                         SettingsService._request_patch(SettingsRequest()))

    def test_partial_update_distinguishes_false_from_omitted(self):
        self.assertEqual(
            SettingsService._request_patch(SettingsRequest(meeting_detection_enabled=True)),
            {"meeting_detection_enabled": True},
        )
        self.assertEqual(
            SettingsService._request_patch(SettingsRequest(meeting_detection_enabled=False)),
            {"meeting_detection_enabled": False},
        )
        self.assertNotIn("meeting_detection_enabled", SettingsService._request_patch(SettingsRequest()))


if __name__ == "__main__":
    unittest.main()
