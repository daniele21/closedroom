"""Model-free bundled FFmpeg decode and optional offline frozen Whisper worker proof.

Never use a host FFmpeg executable as a substitute for the packaged binary.
The probes produce only synthetic audio in their caller-owned temporary directory.
"""
from __future__ import annotations

import json
import math
import os
import signal
import struct
import subprocess
import time
import wave
from pathlib import Path
from typing import Any

EXPECTED_PCM_SAMPLES = 16_000
SYSTEM_PATH = "/usr/bin:/bin:/usr/sbin:/sbin"
SYNTHETIC_PHRASE = "This is a local audio transcription test. One, two, three."


def isolated_probe_env(home: Path, temp_root: Path) -> dict[str, str]:
    """Use no inherited catalog, cache, API credentials or host dyld overrides."""
    # Do not inherit provider credentials, proxies, loader paths, or arbitrary
    # environment overrides. Only locale survives the private process boundary.
    env = {
        key: os.environ[key]
        for key in ("LANG", "LC_ALL", "LC_CTYPE")
        if key in os.environ
    }
    env.update({
        "HOME": str(home),
        "TMPDIR": str(temp_root),
        "PATH": SYSTEM_PATH,
        "XDG_CACHE_HOME": str(home / ".cache"),
        "HF_HOME": str(home / ".cache" / "huggingface"),
        "HF_HUB_OFFLINE": "1",
        "TRANSFORMERS_OFFLINE": "1",
        "HF_HUB_DISABLE_TELEMETRY": "1",
        "CLOSEDROOM_BUILD_CHANNEL": "local-smoke",
    })
    return env


def bundled_ffmpeg(app: Path) -> Path:
    app_root = app.resolve(strict=True)
    contents = (app_root / "Contents").resolve(strict=True)
    if app_root not in contents.parents:
        raise RuntimeError("app Contents resolves outside the app")
    for folder in ("Frameworks", "Resources", "MacOS"):
        candidate = contents / folder / "ffmpeg"
        if not candidate.is_file():
            continue
        executable = candidate.resolve(strict=True)
        if contents not in executable.parents:
            raise RuntimeError("bundled ffmpeg resolves outside the app")
        if not os.access(executable, os.X_OK):
            raise RuntimeError("bundled ffmpeg is not executable")
        return executable
    raise FileNotFoundError("bundled ffmpeg is missing; a host executable is not accepted")


def write_tone_wav(path: Path) -> None:
    # Non-silent 32-kHz stereo PCM16 fixture forces both downmix and resampling.
    rate = 32_000
    frames = bytearray()
    for sample_index in range(rate):
        sample = round(8_000 * math.sin(2 * math.pi * 440 * sample_index / rate))
        frames.extend(struct.pack("<hh", sample, sample))
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(2)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(frames)


def probe_bundled_ffmpeg(
    app: Path, workdir: Path, env: dict[str, str], *, timeout: float = 20.0
) -> dict[str, Any]:
    """Execute the same decoder command used by mlx_whisper.audio.load_audio."""
    report: dict[str, Any] = {"status": "fail"}
    try:
        binary = bundled_ffmpeg(app)
        report["binary"] = str(binary.relative_to(app.resolve()))
        fixture = workdir / "ffmpeg-tone.wav"
        write_tone_wav(fixture)
        result = subprocess.run(
            [
                str(binary), "-nostdin", "-i", str(fixture), "-threads", "0",
                "-f", "s16le", "-ac", "1", "-acodec", "pcm_s16le", "-ar", "16000", "-",
            ],
            cwd=workdir,
            env=env,
            capture_output=True,
            check=False,
            timeout=timeout,
        )
        report["returncode"] = result.returncode
        if result.returncode:
            diagnostic = result.stderr.decode("utf-8", errors="replace")[-2000:]
            raise RuntimeError(f"bundled ffmpeg exited {result.returncode}: {diagnostic}")
        if len(result.stdout) != EXPECTED_PCM_SAMPLES * 2:
            raise RuntimeError(
                f"expected {EXPECTED_PCM_SAMPLES * 2} PCM bytes, got {len(result.stdout)}"
            )
        peak = max(abs(value[0]) for value in struct.iter_unpack("<h", result.stdout))
        if not 1_000 <= peak <= 20_000:
            raise RuntimeError(f"decoded synthetic tone has implausible peak {peak}")
        report.update(status="pass", sample_count=EXPECTED_PCM_SAMPLES, pcm_peak=peak)
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        report["error"] = str(exc)[:2400]
    return report


def local_whisper_model(model: str | Path) -> Path:
    """Reject model IDs, URLs, and incomplete local folders before a model can load."""
    requested = Path(model).expanduser()
    if not requested.is_dir():
        raise FileNotFoundError("provide an existing local MLX Whisper model directory")
    path = requested.resolve(strict=True)
    if not (path / "config.json").is_file() or not any(
        item.is_file() for item in (path / "weights.npz", path / "weights.safetensors")
    ):
        raise FileNotFoundError("local MLX Whisper folder is missing config.json or weights")
    return path


def synthetic_speech_wav(
    app: Path, directory: Path, env: dict[str, str], *, timeout: float
) -> Path:
    """Synthesize the fixed English phrase using an installed macOS voice only."""
    # Listing installed voices avoids asking macOS to fetch an unavailable voice.
    listed = subprocess.run(
        ["/usr/bin/say", "-v", "?"], capture_output=True, check=True,
        text=True, timeout=timeout, env=env, cwd=directory,
    )
    english_voices = [
        line.split(" en_US", 1)[0].strip()
        for line in listed.stdout.splitlines()
        if " en_US" in line
    ]
    if not english_voices:
        raise FileNotFoundError("no installed en_US voice for the synthetic speech fixture")
    voice = "Samantha" if "Samantha" in english_voices else english_voices[0]
    aiff = directory / "synthetic-speech.aiff"
    subprocess.run(
        ["/usr/bin/say", "-v", voice, "-o", str(aiff), SYNTHETIC_PHRASE],
        capture_output=True, check=True, timeout=timeout, env=env, cwd=directory,
    )
    if not aiff.is_file() or not aiff.stat().st_size:
        raise RuntimeError("local speech fixture was not generated")
    wav_path = directory / "synthetic-speech.wav"
    conversion = subprocess.run(
        [
            str(bundled_ffmpeg(app)), "-nostdin", "-v", "error", "-i", str(aiff),
            "-ac", "1", "-ar", "16000", "-acodec", "pcm_s16le", str(wav_path),
        ],
        capture_output=True, check=False, timeout=timeout, env=env, cwd=directory,
    )
    if conversion.returncode:
        raise RuntimeError("bundled ffmpeg failed to convert synthetic speech: "
                           + conversion.stderr.decode("utf-8", errors="replace")[-1200:])
    return wav_path


def run_frozen_worker(
    executable: Path, payload: dict[str, Any], workdir: Path, env: dict[str, str], timeout: float
) -> tuple[int, str]:
    """Bound the process tree as well as the real worker's IPC wait."""
    proc = subprocess.Popen(
        [str(executable), "transcribe"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        cwd=workdir, env=env, text=True, start_new_session=True,
    )
    try:
        stdout, _ = proc.communicate(json.dumps(payload), timeout=timeout)
    except BaseException:
        # The worker may own an FFmpeg child while a timeout or interrupt fires.
        # Kill only its private process group, never the running main app.
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.communicate(timeout=10)
        raise
    return proc.returncode, stdout


def probe_frozen_whisper(
    app: Path, executable: Path, model: str, workdir: Path,
    env: dict[str, str], *, timeout: float, vad_model: str | None = None,
) -> dict[str, Any]:
    """Run the exact packaged ASR worker on synthetic audio, using only local model files."""
    import shutil

    report: dict[str, Any] = {
        "status": "fail",
        "fixture": "synthetic local speech",
        "vad_guided": bool(vad_model),
    }
    try:
        model_path = local_whisper_model(model)
        if vad_model:
            vad_file = Path(vad_model).expanduser().resolve()
            if not vad_file.is_file():
                raise FileNotFoundError("local Silero VAD model was requested but is missing")
            # VAD's ordinary owner fetches on first use; pre-seed ONLY the explicit
            # local model in the isolated HOME to prevent any network fallback.
            target = Path(env["HOME"]) / "Library/Application Support/ClosedRoom/models/silero_vad.onnx"
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(vad_file, target)
    except OSError as exc:
        report.update(status="blocked_local_model", error=str(exc)[:300])
        return report
    try:
        wav_path = synthetic_speech_wav(app, workdir, env, timeout=min(timeout, 30))
    except RuntimeError as exc:
        report["error"] = str(exc)[:1000]
        return report
    except (OSError, subprocess.SubprocessError) as exc:
        report.update(status="blocked_synthetic_fixture", error=str(exc)[:1000])
        return report

    try:
        with wave.open(str(wav_path), "rb") as wav:
            duration = wav.getnframes() / wav.getframerate()
        if not 0.1 <= duration <= 30.0:
            raise RuntimeError("synthetic speech fixture duration is out of bounds")
        payload = {
            "audio_path": str(wav_path), "model": str(model_path), "language": "en",
            "task": "transcribe", "word_timestamps": False, "initial_prompt": None,
            "temperature": 0.0, "condition_on_previous_text": False,
            "verbose": False, "vad_guided": bool(vad_model), "vad_post_filter": False,
            "audio_duration_seconds": duration,
        }
        started = time.monotonic()
        worker_env = {**env, "PATH": f"{bundled_ffmpeg(app).parent}:{env['PATH']}"}
        returncode, output = run_frozen_worker(executable, payload, workdir, worker_env, timeout)
        report["returncode"] = returncode
        result = None
        worker_error = None
        for line in output.splitlines():
            try:
                message = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(message, dict):
                continue
            if message.get("type") == "result":
                result = message.get("data")
            elif message.get("type") == "error":
                worker_error = message.get("message")
        if returncode or worker_error:
            raise RuntimeError(f"packaged ASR worker error: {str(worker_error or returncode)[:2000]}")
        if not isinstance(result, dict):
            raise RuntimeError("packaged ASR worker emitted no result")
        transcript = str(result.get("text") or "").lower()
        segments = result.get("segments")
        if "test" not in transcript or "audio" not in transcript:
            raise RuntimeError("packaged ASR did not recognize the expected synthetic speech")
        if not isinstance(segments, list) or not segments:
            raise RuntimeError("packaged ASR emitted no timestamped segments")
        report.update(
            status="pass", expected_words_detected=True, segments_count=len(segments),
            audio_seconds=round(duration, 3), elapsed_seconds=round(time.monotonic() - started, 3),
        )
    except (OSError, RuntimeError, subprocess.SubprocessError, wave.Error) as exc:
        report["error"] = str(exc)[:2400]
    return report
