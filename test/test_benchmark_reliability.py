import json
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from scripts import benchmark_reliability as bench


class ReliabilityTests(unittest.TestCase):
    def test_quality(self):
        for text, errors in [("a b", 0), ("a", 1), ("a c", 1), ("a b c", 1), ("", 2)]:
            self.assertEqual(bench.quality("a b", text)["wer"], errors / 2)
        with self.assertRaises(ValueError):
            bench.quality("", "a")

    def test_pcm(self):
        with tempfile.TemporaryDirectory() as folder:
            a, b = Path(folder)/"a.wav", Path(folder)/"b.wav"

            def write(path, data, rate=16000):
                with wave.open(str(path), "wb") as stream:
                    stream.setparams((1, 2, rate, 0, "NONE", "NONE"))
                    stream.writeframes(data)

            data = b"ab"*65537
            write(a, data)
            write(b, data)
            self.assertTrue(bench.pcm(a, b)["identical_pcm"])
            write(b, data[:-2]+b"cd")
            self.assertEqual(bench.pcm(a, b)["mismatched_blocks"], 1)
            write(b, data[:-2])
            self.assertEqual(bench.pcm(a, b)["frame_delta"], -1)
            write(b, data, 8000)
            with self.assertRaises(ValueError):
                bench.pcm(a, b)
            b.write_bytes(a.read_bytes()[:-2])
            with self.assertRaises(ValueError):
                bench.pcm(a, b)

    def test_resources(self):
        with patch.object(bench, "process_family_sample", return_value={"process_count": 0}):
            with self.assertRaises(ValueError):
                bench.resources(1, 1)
        samples = [dict(process_count=2, cpu_percent_sum=i, rss_bytes_sum=i*100) for i in (4, 2)]
        with patch.object(bench, "process_family_sample", side_effect=samples), \
                patch.object(bench.time, "monotonic", side_effect=[0, 0, 1]), \
                patch.object(bench.time, "sleep"):
            report = bench.resources(1, 1)
        self.assertEqual(report["ps_cpu_percent_mean"], 3)
        self.assertEqual(report["sampled_peak_rss_sum_bytes"], 400)


class ComparisonTests(unittest.TestCase):
    def compare(self, mode, old, new, **overrides):
        base = dict(schema=1, mode=mode, revision="a"*40, scenario="fixture", metrics=old)
        candidate = dict(base, revision="b"*40, metrics=new)
        candidate.update(overrides)
        return bench.compare(base, candidate, 0.5, 10, 0)

    def test_quality_and_uncomparable_reports(self):
        old = bench.quality("one two", "one two")
        new = bench.quality("one two", "one")
        self.assertTrue(self.compare("quality", old, new)["regression"])
        self.assertFalse(self.compare("quality", new, old)["regression"])
        for fields in (dict(scenario="other"), dict(schema=2), dict(revision="a"*40),
                       dict(metrics=dict(new, wer=float("nan"))),
                       dict(metrics=bench.quality("one", "one"))):
            with self.assertRaises(ValueError):
                self.compare("quality", old, new, **fields)

    def test_resources_limits_and_duration(self):
        old = dict(samples=61, elapsed_seconds=60, ps_cpu_percent_mean=0,
                   sampled_peak_rss_sum_bytes=100)
        new = dict(old, ps_cpu_percent_mean=0.5, sampled_peak_rss_sum_bytes=110)
        self.assertFalse(self.compare("resources", old, new)["regression"])
        for key in ("ps_cpu_percent_mean", "sampled_peak_rss_sum_bytes"):
            worse = dict(new)
            worse[key] += 1
            self.assertTrue(self.compare("resources", old, worse)["checks"][key]["regression"])
        with self.assertRaises(ValueError):
            self.compare("resources", old, dict(new, elapsed_seconds=10))

    def test_pcm_same_length_corruption_and_bad_baseline(self):
        old = dict(reference_frames=10, candidate_frames=10, frame_delta=0,
                   identical_pcm=True, mismatched_blocks=0)
        new = dict(old, identical_pcm=False, mismatched_blocks=1)
        self.assertTrue(self.compare("pcm", old, new)["regression"])
        with self.assertRaises(ValueError):
            self.compare("pcm", new, old)

    def test_cli_regression_and_incompatible_input(self):
        def run(*args):
            return subprocess.run([sys.executable, bench.__file__, *args],
                                  capture_output=True, text=True, timeout=10)

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            reference, transcript = root / "reference", root / "transcript"
            reference.write_text("private sample")
            reports = []
            for revision, text in (("a", "private sample"), ("b", "private")):
                transcript.write_text(text)
                measurement = run("--revision", revision*40, "--scenario", "fixed",
                                  "quality", reference, transcript)
                self.assertEqual(measurement.returncode, 0)
                self.assertNotIn("private", measurement.stdout)
                reports.append(root / revision)
                reports[-1].write_text(measurement.stdout)
            regression = run("compare", *reports)
            self.assertEqual(regression.returncode, 1)
            self.assertTrue(json.loads(regression.stdout)["regression"])
            self.assertEqual(run("compare", *reports, "--wer-pp", "50").returncode, 0)
            invalid = run("compare", reports[0], transcript)
            self.assertEqual(invalid.returncode, 2)
            self.assertNotIn(folder, invalid.stderr)
