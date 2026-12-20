import gc
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from local_asr_server.recordings import RecordingStore
from local_asr_server.runtime.asr_worker import ASRProcessRunner


class WorkerLifecycleTests(unittest.TestCase):
    def test_inactive_recording_locks_are_released(self):
        with tempfile.TemporaryDirectory() as root:
            store = RecordingStore(Path(root), use_settings_dir=False)
            with store._lock_for("live") as _:
                for i in range(10000):
                    with store._lock_for(str(i)):
                        pass
                gc.collect()
                self.assertEqual(len(store._locks), 1)
                self.assertTrue(store._lock_for("live").locked())
            gc.collect()
            self.assertFalse(store._locks)

    def test_invalid_payload_does_not_spawn(self):
        factory = Mock()
        with self.assertRaises(TypeError):
            ASRProcessRunner(popen_factory=factory).transcribe(audio_path=object())
        factory.assert_not_called()

    def worker(self, code):
        def launch(cmd, **kwargs):
            self.proc = subprocess.Popen([sys.executable, "-u", "-c", code], **kwargs)
            self.addCleanup(self.cleanup_child)
            return self.proc
        return ASRProcessRunner(popen_factory=launch)

    def cleanup_child(self):
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.wait(timeout=3)

    def test_callback_failure_reaps_worker_with_busy_pipe(self):
        runner = self.worker("""import sys,time
sys.stdin.read()
for i in range(50000):
    print('{"type":"progress","processed_audio_seconds":1}')
time.sleep(10)""")
        def broken(event):
            if event["processed_audio_seconds"]:
                raise ValueError("callback")
        with self.assertRaisesRegex(ValueError, "callback"):
            runner.transcribe(progress_callback=broken)
        self.assertIsNotNone(self.proc.poll())
        self.assertTrue(self.proc.stdout.closed and self.proc.stderr.closed)

    def test_crash_rejects_partial_result_and_next_job_runs(self):
        crashed = self.worker("""import sys,os
sys.stdin.read()
print('{"type":"result","data":{"text":"partial"}}')
os._exit(17)""")
        with self.assertRaisesRegex(RuntimeError, "exit code 17"):
            crashed.transcribe()
        self.assertTrue(self.proc.stdout.closed and self.proc.stderr.closed)
        next_job = self.worker("""import sys
sys.stdin.read()
print('{"type":"result","data":{"text":"ok"}}')""")
        self.assertEqual(next_job.transcribe(), {"text": "ok"})

    def test_cancel_only_stops_owned_process(self):
        job = Mock(cancel_requested=False)
        runner = self.worker("""import sys,time
sys.stdin.read()
print('{"type":"progress","processed_audio_seconds":1}')
time.sleep(10)""")
        def cancel(event):
            if event["processed_audio_seconds"]:
                job.cancel_requested = True

        with subprocess.Popen([sys.executable, "-c", "import time; time.sleep(10)"]) as unrelated:
            try:
                with self.assertRaisesRegex(RuntimeError, "cancelled"):
                    runner.transcribe(job=job, progress_callback=cancel)
                self.assertIsNotNone(self.proc.poll())
                self.assertIsNone(unrelated.poll())
            finally:
                unrelated.terminate()
