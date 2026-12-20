"""Own the bounded pipe readers and cleanup of one local ASR child."""
from __future__ import annotations

import queue
import subprocess
import threading
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from typing import TextIO


@dataclass(frozen=True)
class _WorkerOutput:
    process: subprocess.Popen[str]
    reader: threading.Thread
    lines: queue.Queue[str]

    def pending(self) -> bool:
        # The child may exit before its last result has reached the queue.
        return self.process.poll() is None or self.reader.is_alive() or not self.lines.empty()


def _drain(stream: TextIO, lines: queue.Queue[str] | None, stopping: threading.Event) -> None:
    try:
        if lines is None and hasattr(stream, "read"):
            # Never log diagnostic content or accumulate unbounded stderr lines.
            while stream.read(8192):
                pass
            return
        for line in stream:
            if lines is None:
                continue
            while not stopping.is_set():
                try:
                    lines.put(line, timeout=0.1)
                    break
                except queue.Full:
                    continue
    finally:
        if hasattr(stream, "close"):
            stream.close()


def _reap(process: subprocess.Popen[str]) -> None:
    if process.poll() is None:
        with suppress(ProcessLookupError):
            process.terminate()
        try:
            process.wait(timeout=2.0)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=2.0)


@contextmanager
def worker_output(process: subprocess.Popen[str], payload: str) -> Iterator[_WorkerOutput]:
    """Send one serialized request, drain both pipes and reap this child on exit."""
    lines: queue.Queue[str] = queue.Queue(maxsize=64)
    stopping = threading.Event()
    stdout = threading.Thread(target=_drain, args=(process.stdout, lines, stopping), daemon=True)
    stderr = threading.Thread(target=_drain, args=(process.stderr, None, stopping), daemon=True)
    try:
        stdout.start()
        stderr.start()
        process.stdin.write(payload)
        process.stdin.close()
        yield _WorkerOutput(process, stdout, lines)
    finally:
        stopping.set()
        _reap(process)
        with suppress(OSError):
            process.stdin.close()
        for reader, stream in ((stdout, process.stdout), (stderr, process.stderr)):
            if reader.ident is not None:
                reader.join(timeout=1.0)
            elif hasattr(stream, "close"):
                stream.close()
