from __future__ import annotations

import json
from contextlib import suppress
import queue
import re
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from typing import Any, Protocol

from local_asr_server.transcriber import transcribe_file_sync


class ASRWorkerRunner(Protocol):
    """Stable runtime boundary for ASR execution."""

    def transcribe(self, **kwargs: Any) -> dict[str, Any]:
        ...


@dataclass
class InProcessASRWorkerRunner:
    """Runs MLX Whisper in the API process while preserving a worker boundary."""

    transcribe_func: Any = transcribe_file_sync

    def transcribe(self, **kwargs: Any) -> dict[str, Any]:
        kwargs.pop("job", None)
        kwargs.pop("progress_callback", None)
        return self.transcribe_func(**kwargs)


@dataclass
class ASRProcessRunner:
    """Runs MLX Whisper in a separate process to reclaim unified memory upon exit."""

    popen_factory: Any = subprocess.Popen
    sleep_func: Any = time.sleep

    def transcribe(self, **kwargs: Any) -> dict[str, Any]:
        from local_asr_server.paths import is_bundled
        
        job = kwargs.pop("job", None)
        progress_callback = kwargs.pop("progress_callback", None)
        audio_duration_seconds = kwargs.get("audio_duration_seconds")
        
        if is_bundled():
            cmd = [sys.executable, "transcribe"]
        else:
            cmd = [sys.executable, "-m", "local_asr_server.cli", "transcribe"]
            
        input_data = json.dumps(kwargs, ensure_ascii=False)
        proc = self.popen_factory(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
            bufsize=1,
        )
        result = None
        error_msg = None
        started_at = time.monotonic()
        last_progress_at = 0.0
        processed_audio_seconds = 0.0
        
        q = queue.Queue(maxsize=64)
        stopping = threading.Event()

        def drain(stream, forward):
            try:
                if not forward and hasattr(stream, "read"):
                    # Drain diagnostics in bounded chunks even without newlines.
                    while stream.read(8192):
                        pass
                    return
                for line in stream:
                    if not forward or stopping.is_set():
                        continue
                    while not stopping.is_set():
                        try:
                            q.put(line, timeout=0.1)
                            break
                        except queue.Full:
                            continue
            finally:
                if hasattr(stream, "close"):
                    stream.close()

        t_out = threading.Thread(target=drain, args=(proc.stdout, True), daemon=True)
        t_err = threading.Thread(target=drain, args=(proc.stderr, False), daemon=True)
        try:
            t_out.start()
            t_err.start()
            proc.stdin.write(input_data)
            proc.stdin.close()
            # The process can exit before the stdout reader has enqueued its
            # final result line. Keep draining until the reader is finished,
            # otherwise a valid result is lost in a small exit-time race.
            while proc.poll() is None or t_out.is_alive() or not q.empty():
                if job and job.cancel_requested:
                    raise RuntimeError("Transcription job cancelled")
                    
                try:
                    line = q.get_nowait()
                    if line.strip():
                        try:
                            data = json.loads(line)
                            if not isinstance(data, dict):
                                continue
                            if data.get("type") == "progress":
                                message = str(data.get("message") or "")
                                structured_seconds = data.get("processed_audio_seconds")
                                if structured_seconds is not None:
                                    processed_audio_seconds = max(processed_audio_seconds, float(structured_seconds))
                                else:
                                    matches = re.findall(
                                        r"(?:\d{1,2}:)?(\d{1,2}):(\d{2}(?:\.\d+)?)",
                                        message,
                                    )
                                    if matches:
                                        minutes, seconds = matches[-1]
                                        processed_audio_seconds = max(
                                            processed_audio_seconds,
                                            float(minutes) * 60 + float(seconds),
                                        )
                                if progress_callback:
                                    progress_callback({
                                        "phase": data.get("phase") or "transcribing",
                                        "processed_audio_seconds": processed_audio_seconds,
                                        "message": message,
                                    })
                                    last_progress_at = time.monotonic()
                            elif data.get("type") == "result":
                                result = data.get("data")
                            elif data.get("type") == "error":
                                error_msg = data.get("message")
                        except json.JSONDecodeError:
                            # Unstructured worker output may contain meeting data.
                            continue
                except queue.Empty:
                    now = time.monotonic()
                    if progress_callback and now - last_progress_at >= 1.0:
                        progress_callback({
                            "phase": "transcribing",
                            "processed_audio_seconds": processed_audio_seconds,
                            "elapsed_seconds": now - started_at,
                            "audio_duration_seconds": audio_duration_seconds,
                        })
                        last_progress_at = now
                    self.sleep_func(0.1)
        finally:
            stopping.set()
            # Own only this worker, including failed writes and callback exceptions.
            if proc.poll() is None:
                with suppress(ProcessLookupError):
                    proc.terminate()
                try:
                    proc.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=2.0)
            with suppress(OSError):
                proc.stdin.close()

            for reader, stream in ((t_out, proc.stdout), (t_err, proc.stderr)):
                if reader.ident is not None:
                    reader.join(timeout=1.0)
                elif hasattr(stream, "close"):
                    stream.close()
            
        if proc.returncode != 0:
            raise RuntimeError(error_msg or f"ASR process failed with exit code {proc.returncode}")
            
        if result is None:
            raise RuntimeError("ASR process exited without returning result")
            
        return result
