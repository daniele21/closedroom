from __future__ import annotations

import json
import queue
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from typing import Any, Protocol

from local_asr_server.transcriber import transcribe_file_sync
from local_asr_server.runtime.asr_progress import PHASES, seconds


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
        return self.transcribe_func(**kwargs)


@dataclass
class ASRProcessRunner:
    """Runs local ASR in a separate process to reclaim unified memory upon exit."""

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
            
        proc = self.popen_factory(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        
        # Write config payload to stdin
        input_data = json.dumps(kwargs, ensure_ascii=False)
        proc.stdin.write(input_data)
        proc.stdin.close()
        
        result = None
        error_msg = None
        started_at = time.monotonic()
        last_progress_at = 0.0
        latest = {"phase": "preparing_audio", "processed_audio_seconds": 0.0, "attempt": 1}
        
        q = queue.Queue()
        
        def read_stdout(stream, q):
            for line in stream:
                q.put(line)
                
        def read_stderr(stream):
            import logging
            logger = logging.getLogger("uvicorn.error")
            for line in stream:
                if line.strip():
                    logger.info(f"[ASR Process stderr] {line.strip()}")

        t_out = threading.Thread(target=read_stdout, args=(proc.stdout, q), daemon=True)
        t_err = threading.Thread(target=read_stderr, args=(proc.stderr,), daemon=True)
        t_out.start()
        t_err.start()
        
        try:
            # The process can exit before the stdout reader has enqueued its
            # final result line. Keep draining until the reader is finished,
            # otherwise a valid result is lost in a small exit-time race.
            while proc.poll() is None or t_out.is_alive() or not q.empty():
                if job and job.cancel_requested:
                    proc.terminate()
                    try:
                        proc.wait(timeout=2.0)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                    raise RuntimeError("Transcription job cancelled")
                    
                try:
                    line = q.get_nowait()
                    if line.strip():
                        try:
                            data = json.loads(line)
                            if not isinstance(data, dict):
                                continue
                            if data.get("type") == "progress":
                                phase = data.get("phase")
                                value = seconds(data.get("processed_audio_seconds"))
                                attempt = data.get("attempt", 1)
                                if isinstance(phase, str) and phase in PHASES and type(attempt) is int and attempt >= latest["attempt"]:
                                    if attempt > latest["attempt"]:
                                        latest["processed_audio_seconds"] = 0.0
                                    latest.update(phase=phase, attempt=attempt)
                                    if value is not None:
                                        latest["processed_audio_seconds"] = max(latest["processed_audio_seconds"], value)
                                    if progress_callback:
                                        progress_callback(dict(latest))
                                        last_progress_at = time.monotonic()
                            elif data.get("type") == "result":
                                result = data.get("data")
                            elif data.get("type") == "error":
                                error_msg = data.get("message")
                        except json.JSONDecodeError:
                            import logging
                            logger = logging.getLogger("uvicorn.error")
                            logger.info(f"[ASR Process stdout] {line.strip()}")
                except queue.Empty:
                    now = time.monotonic()
                    if progress_callback and now - last_progress_at >= 1.0:
                        progress_callback({
                            **latest,
                            "elapsed_seconds": now - started_at,
                            "audio_duration_seconds": audio_duration_seconds,
                        })
                        last_progress_at = now
                    self.sleep_func(0.1)
        finally:
            t_out.join(timeout=1.0)
            t_err.join(timeout=1.0)
            for reader, pipe in ((t_out, proc.stdout), (t_err, proc.stderr)):
                if not reader.is_alive() and hasattr(pipe, "close"):
                    pipe.close()
            
        if proc.returncode != 0:
            raise RuntimeError(error_msg or f"ASR process failed with exit code {proc.returncode}")
            
        if result is None:
            raise RuntimeError("ASR process exited without returning result")
            
        return result
