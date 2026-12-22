from __future__ import annotations

import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
try:
    import packaged_audio_probe as probe
finally:
    sys.path.pop(0)


class PackagedAudioProbeTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.app = self.root / "Test.app"
        self.frameworks = self.app / "Contents" / "Frameworks"
        self.frameworks.mkdir(parents=True)
        self.ffmpeg = self.frameworks / "ffmpeg"
        self.home = self.root / "isolated-home"
        self.home.mkdir()
        self.env = probe.isolated_probe_env(self.home, self.root)

    def fake_ffmpeg(self, body="#!/bin/sh\nexit 0\n"):
        self.ffmpeg.write_text(body)
        self.ffmpeg.chmod(0o755)
        return self.ffmpeg

    def test_isolated_environment_never_inherits_app_provider_or_dynamic_loader_state(self):
        secrets = {
            "CLOSEDROOM_CATALOG_DB": "/private/catalog.sqlite",
            "LOCAL_ASR_API_TOKEN": "secret",
            "SPEECHMATICS_API_KEY": "secret",
            "GEMINI_API_KEY": "secret",
            "HTTPS_PROXY": "secret",
            "DYLD_LIBRARY_PATH": "/private/lib",
            "HF_HUB_CACHE": "/private/cache",
            "PATH": "/host/homebrew",
            "HOME": "/private/home",
        }
        with patch.dict(os.environ, secrets):
            env = probe.isolated_probe_env(self.home, self.root)
        for key in secrets.keys() - {"HOME", "PATH"}:
            self.assertNotIn(key, env)
        self.assertEqual(env["HOME"], str(self.home))
        self.assertEqual(env["PATH"], probe.SYSTEM_PATH)
        self.assertEqual(env["HF_HUB_OFFLINE"], "1")
        self.assertEqual(env["TRANSFORMERS_OFFLINE"], "1")

    def test_absence_or_external_symlink_never_falls_back_to_system_ffmpeg(self):
        with patch.object(probe.subprocess, "run") as run:
            report = probe.probe_bundled_ffmpeg(self.app, self.root, self.env)
            self.assertEqual(report["status"], "fail")
            run.assert_not_called()
            self.ffmpeg.symlink_to(sys.executable)
            report = probe.probe_bundled_ffmpeg(self.app, self.root, self.env)
            self.assertEqual(report["status"], "fail")
            self.assertIn("outside", report["error"])
            run.assert_not_called()

    def test_exact_mlx_command_and_output_are_required(self):
        self.fake_ffmpeg()
        pcm = struct.pack("<h", 4096) * probe.EXPECTED_PCM_SAMPLES
        outcome = subprocess.CompletedProcess([], 0, stdout=pcm, stderr=b"")
        with patch.object(probe.subprocess, "run", return_value=outcome) as run:
            report = probe.probe_bundled_ffmpeg(self.app, self.root, self.env)
        args = run.call_args.args[0]
        self.assertEqual(args[0], str(self.ffmpeg))
        self.assertEqual(args[1:3], ["-nostdin", "-i"])
        self.assertEqual(args[4:], [
            "-threads", "0", "-f", "s16le", "-ac", "1",
            "-acodec", "pcm_s16le", "-ar", "16000", "-",
        ])
        self.assertEqual(run.call_args.kwargs["env"], self.env)
        self.assertEqual(report["status"], "pass")
        self.assertEqual(report["sample_count"], 16000)

        for bad_pcm in (b"", b"\x00\x00" * 16000):
            with patch.object(probe.subprocess, "run", return_value=subprocess.CompletedProcess(
                [], 0, stdout=bad_pcm, stderr=b"",
            )):
                self.assertEqual(probe.probe_bundled_ffmpeg(self.app, self.root, self.env)["status"], "fail")

    def test_old_dyld_failure_is_an_explicit_media_only_gate_failure(self):
        self.fake_ffmpeg(
            "#!/bin/sh\n"
            "echo 'dyld: Symbol not found: _av_strstart; Expected in libavdevice.63.dylib' >&2\n"
            "exit 134\n"
        )
        evidence = self.root / "evidence.json"
        result = subprocess.run(
            [sys.executable, str(ROOT / "scripts/smoke_packaged_app.py"), "--app", str(self.app),
             "--media-only", "--evidence", str(evidence)],
            capture_output=True, text=True, timeout=40,
        )
        self.assertEqual(result.returncode, 1)
        payload = json.loads(evidence.read_text())
        self.assertEqual(payload["status"], "fail")
        self.assertFalse(payload["bundled_audio_decode_ok"])
        self.assertIn("_av_strstart", payload["bundled_audio_decode_probe"]["error"])

    @unittest.skipUnless(sys.platform.startswith("linux") and shutil.which("ffmpeg"), "optional Linux decoder fixture")
    def test_actual_decoder_with_synthetic_bundle_fixture(self):
        # Exercises the real decoder and output validation on development hosts.
        # This is not qualification of the native Mac artifact.
        shutil.copy2(shutil.which("ffmpeg"), self.ffmpeg)
        report = probe.probe_bundled_ffmpeg(self.app, self.root, self.env)
        self.assertEqual(report["status"], "pass", report)

    def test_missing_local_model_is_blocked_without_worker_or_download(self):
        with patch.object(probe, "synthetic_speech_wav") as fixture, patch.object(probe, "run_frozen_worker") as worker:
            report = probe.probe_frozen_whisper(
                self.app, self.app / "ClosedRoom", "mlx-community/whisper-large-v3-turbo",
                self.root, self.env, timeout=30,
            )
        self.assertEqual(report["status"], "blocked_local_model")
        fixture.assert_not_called()
        worker.assert_not_called()

    def test_worker_protocol_requires_meaningful_synthetic_result_and_vad_is_opt_in(self):
        self.fake_ffmpeg()
        model = self.root / "model"
        model.mkdir()
        (model / "config.json").write_text("{}")
        (model / "weights.safetensors").write_bytes(b"fixture")
        wav_path = self.root / "speech.wav"
        with wave.open(str(wav_path), "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(16000)
            wav.writeframes(struct.pack("<h", 500) * 16000)
        result = json.dumps({
            "type": "result", "data": {
                "text": "This is a local audio transcription test.",
                "segments": [{"start": 0.0, "end": 1.0, "text": "audio transcription test"}],
            },
        })
        with patch.object(probe, "synthetic_speech_wav", return_value=wav_path), patch.object(
            probe, "run_frozen_worker", return_value=(0, result)
        ) as worker:
            report = probe.probe_frozen_whisper(
                self.app, self.app / "ClosedRoom", str(model), self.root, self.env, timeout=30,
            )
        self.assertEqual(report["status"], "pass", report)
        self.assertNotIn("text", report)
        payload = worker.call_args.args[1]
        self.assertEqual(payload["model"], str(model))
        self.assertFalse(payload["vad_guided"])
        self.assertFalse(payload["vad_post_filter"])

        for output in ("", json.dumps({"type": "error", "message": "_av_strstart"})):
            with patch.object(probe, "synthetic_speech_wav", return_value=wav_path), patch.object(
                probe, "run_frozen_worker", return_value=(0, output)
            ):
                report = probe.probe_frozen_whisper(
                    self.app, self.app / "ClosedRoom", str(model), self.root, self.env, timeout=30,
                )
            self.assertEqual(report["status"], "fail")


if __name__ == "__main__":
    unittest.main()
