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
