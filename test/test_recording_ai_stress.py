"""Offline concurrency checks against the real capture/AI scheduler."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Condition, Event, current_thread
import time
import unittest

from local_asr_server.runtime.workload_arbiter import (
    HeavyWorkloadArbiter,
    WorkloadQueueFull,
)


class RecordingAIStressTests(unittest.TestCase):
    def test_reservation_at_first_unlock_after_worker_admission(self):
        # Force the exact interleaving without depending on OS scheduling.
        submitter = current_thread()
        armed, unlocked, resume, ran = Event(), Event(), Event(), Event()
        observations = []

        def guard(_):
            if current_thread() is not submitter:
                armed.set()

        class YieldAfterGuard(Condition):
            def __exit__(self, *args):
                result = super().__exit__(*args)
                if current_thread() is not submitter and armed.is_set():
                    armed.clear()
                    unlocked.set()
                    resume.wait(timeout=5)
                return result

        arbiter = HeavyWorkloadArbiter(admission_guard=guard)
        arbiter._state_changed = YieldAfterGuard(arbiter._lock)

        def run():
            observations.append(arbiter.capture_reservation("lease")["status"])
            ran.set()

        try:
            arbiter.submit(task_id="ai", workload_type="transcription", run=run)
            self.assertTrue(unlocked.wait(timeout=2))
            reservation = arbiter.reserve_capture("lease")
            resume.set()
            self.assertTrue(ran.wait(timeout=2))
            self.assertEqual(observations, ["waiting"])
            self.assertEqual(reservation["active_workloads"], 1)
        finally:
            resume.set()
            arbiter.shutdown()

    def test_repeated_capture_under_parallel_queue_pressure(self):
        arbiter = HeavyWorkloadArbiter(queue_capacity=8)
        self.addCleanup(arbiter.shutdown)
        rounds = 40
        with ThreadPoolExecutor(max_workers=12) as pool:
            for cycle in range(rounds):
                lease, recording = f"lease-{cycle}", f"recording-{cycle}"
                self.assertEqual(arbiter.reserve_capture(lease)["status"], "granted")
                arbiter.bind_capture(lease, recording)
                barrier = Barrier(12, timeout=5)
                completed, cancelled = [], []

                def submit(task):
                    barrier.wait()
                    try:
                        arbiter.submit(
                            task_id=task,
                            workload_type=("analysis", "transcription")[int(task) % 2],
                            run=lambda: completed.append(task),
                            on_cancel=lambda _: cancelled.append(task),
                        )
                    except WorkloadQueueFull:
                        return None
                    return task

                admitted = [task for task in pool.map(submit, map(str, range(12))) if task]
                self.assertEqual(len(admitted), 8)
                self.assertFalse(arbiter.release_recording_capture("stale"))
                self.assertEqual(arbiter.snapshot()["queue_depth"], 8)
                self.assertFalse(completed)
                self.assertTrue(arbiter.cancel_pending(admitted[0]))
                self.assertTrue(arbiter.release_recording_capture(recording))
                deadline = time.monotonic() + 3
                while True:
                    state = arbiter.snapshot()
                    if not state["active_count"] and not state["queue_depth"]:
                        break
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(0.001)
                self.assertCountEqual(completed, admitted[1:])
                self.assertEqual(cancelled, admitted[:1])
        self.assertEqual(state["submitted"], 8 * rounds)
        self.assertEqual(state["completed"], 7 * rounds)
        self.assertEqual(state["rejected"], 4 * rounds)
        self.assertEqual(state["cancelled_pending"], rounds)
        self.assertEqual(state["failed"], 0)
