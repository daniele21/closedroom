"""Optional Telegram TinyASR file recognizer. All assets are installed ahead of use."""
from __future__ import annotations

import ctypes as c
import json
import math
import os
import sys
from pathlib import Path

from .asr_models import TINYASR_BACKEND, TINYASR_LANGUAGES
from .paths import get_bundle_dir, is_bundled


def assets() -> tuple[Path, Path, Path]:
    root = get_bundle_dir() if is_bundled() else Path(__file__).resolve().parents[2] / ".cache"
    folder = root / "tinyasr"
    name = "libtinyasr.dylib" if sys.platform == "darwin" else "libtinyasr.so"
    return folder / name, folder / "en-es-it-pt.tzf", folder / "silero_vad.onnx"


def installed() -> bool:
    return all(path.is_file() and path.stat().st_size for path in assets())


def _library(path: Path):
    lib = c.CDLL(str(path))
    ptr, string, size, uint = c.c_void_p, c.c_char_p, c.c_size_t, c.c_uint32

    def bind(name, result, *args):
        fn = getattr(lib, "tinyasr_" + name)
        fn.restype = result
        fn.argtypes = args

    bind("version", uint)
    if lib.tinyasr_version() != 10:
        raise RuntimeError("Incompatible TinyASR library. Reinstall TinyASR.")
    bind("load_file", ptr, string, string, ptr, size)
    bind("free", None, ptr)
    bind("set_threads", None, ptr, uint)
    bind("file_new", ptr, ptr, string, uint, ptr, size)
    bind("file_free", None, ptr)
    bind("file_push", None, ptr, ptr, size)
    bind("file_finish", None, ptr)
    bind("file_next", string, ptr)
    bind("file_position", c.c_float, ptr)
    bind("file_set_context", None, ptr, string, string, string, c.c_float)
    return lib


def _append(segments, piece, word_timestamps):
    # Native pieces are not speaker turns. Split at sentence boundaries and
    # long pauses so playback and speaker attribution retain temporal detail.
    words = []

    def flush():
        if not words:
            return
        text = "".join(w["word"] for w in words).strip()
        if text:
            segment = dict(id=len(segments), start=words[0]["start"], end=words[-1]["end"], text=text)
            if word_timestamps:
                segment["words"] = list(words)
            segments.append(segment)
        words.clear()

    for item in piece:
        start, end = float(item["start"]), float(item["end"])
        if not (math.isfinite(start) and math.isfinite(end) and 0 <= start <= end):
            raise ValueError("Invalid TinyASR timestamps")
        if words and not item.get("join") and (
            start - words[-1]["end"] >= 0.8 or start - words[0]["start"] >= 12
            or words[-1]["word"].endswith((".", "!", "?"))
        ):
            flush()
        prefix = " " if words and not item.get("join") else ""
        words.append(dict(word=prefix + item["text"], start=start, end=end))
    flush()


def transcribe(audio_path, language, task, word_timestamps, initial_prompt, progress_callback):
    from .audio_intelligence.audio_io import iter_normalized_audio_chunks

    if task != "transcribe" or language not in TINYASR_LANGUAGES:
        raise ValueError("TinyASR requires transcription and an explicit language: it, en, es or pt.")
    if not installed():
        raise RuntimeError("TinyASR is not installed. Run scripts/install_tinyasr.py before building ClosedRoom.")
    if progress_callback:
        progress_callback({"phase": "loading_model"})
    library, model, vad = assets()
    lib = _library(library)
    error = c.create_string_buffer(512)
    models = lib.tinyasr_load_file(os.fsencode(model), os.fsencode(vad), error, len(error))
    if not models:
        raise RuntimeError("Unable to load TinyASR model or Silero VAD. Reinstall TinyASR.")
    segments = []
    try:
        lib.tinyasr_set_threads(models, 4)
        stream = lib.tinyasr_file_new(models, language.encode(), 4, error, len(error))
        if not stream:
            raise RuntimeError("Unable to start TinyASR for the selected language.")
        try:
            if initial_prompt:
                lib.tinyasr_file_set_context(stream, None, None, initial_prompt.encode(), 0.0)

            def drain():
                while (data := lib.tinyasr_file_next(stream)) is not None:
                    _append(segments, json.loads(data), word_timestamps)
                if progress_callback:
                    progress_callback({"phase": "transcribing",
                                       "processed_audio_seconds": lib.tinyasr_file_position(stream)})

            for chunk in iter_normalized_audio_chunks(Path(audio_path), chunk_samples=16000):
                lib.tinyasr_file_push(stream, chunk.ctypes.data, chunk.size)
                drain()
            lib.tinyasr_file_finish(stream)
            drain()
        finally:
            lib.tinyasr_file_free(stream)
    finally:
        lib.tinyasr_free(models)
    return dict(text=" ".join(s["text"] for s in segments), language=language, segments=segments,
                metadata=dict(backend=TINYASR_BACKEND, timestamps_available=True, vad="silero"))
