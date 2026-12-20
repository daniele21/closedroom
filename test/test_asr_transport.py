"""Contract checks at the runner boundary, using in-memory child pipes."""
import io
import json
import subprocess
import unittest
from unittest.mock import Mock, call

from local_asr_server.runtime.asr_worker import ASRProcessRunner


class ASRTransportTests(unittest.TestCase):
    def test_write_failure_reaps_unresponsive_process_and_closes_pipes(self):
        child = Mock(stdout=io.StringIO(), stderr=io.StringIO("diagnostic" * 10000))
        child.stdin.write.side_effect = BrokenPipeError("fixture")
        child.poll.return_value = None
        child.wait.side_effect = [subprocess.TimeoutExpired("fixture", 2), -9]
        runner = ASRProcessRunner(popen_factory=lambda *args, **kwargs: child)

        with self.assertRaisesRegex(BrokenPipeError, "fixture"):
            runner.transcribe(audio_path="sample.wav")

        child.terminate.assert_called_once_with()
        child.kill.assert_called_once_with()
        self.assertEqual(child.wait.call_args_list, [call(timeout=2.0), call(timeout=2.0)])
        child.stdin.close.assert_called_once_with()
        self.assertTrue(child.stdout.closed and child.stderr.closed)

    def test_noisy_stream_larger_than_queue_preserves_result_and_progress_order(self):
        messages = [{"type": "progress", "processed_audio_seconds": i} for i in range(1, 257)]
        messages.append({"type": "result", "data": {"text": "last"}})
        output = "diagnostic\n[]\n" + "".join(json.dumps(item) + "\n" for item in messages)
        child = Mock(stdin=io.StringIO(), stdout=io.StringIO(output), stderr=io.StringIO(), returncode=0)
        child.poll.return_value = 0
        runner = ASRProcessRunner(popen_factory=lambda *args, **kwargs: child)
        updates = []
        result = runner.transcribe(progress_callback=updates.append)
        self.assertEqual(result, {"text": "last"})
        self.assertEqual([u["processed_audio_seconds"] for u in updates if "message" in u],
                         list(range(1, 257)))
        child.terminate.assert_not_called()
        self.assertTrue(child.stdin.closed and child.stdout.closed and child.stderr.closed)
