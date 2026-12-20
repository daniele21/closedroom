"""Filesystem primitives for recording artifacts. Locks and catalog writes stay in RecordingStore."""
from __future__ import annotations

import hashlib
import os
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any


@contextmanager
def atomic_output(path: Path, *, binary: bool = False):
    temp_path = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with temp_path.open("wb" if binary else "w", encoding=None if binary else "utf-8") as output:
            yield output
            output.flush()
            os.fsync(output.fileno())
        temp_path.replace(path)
    finally:
        temp_path.unlink(missing_ok=True)


def sha256_path(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def identity(stat: os.stat_result) -> tuple[int, int, int]:
    return stat.st_size, stat.st_mtime_ns, stat.st_ino


def cached_digest(track: dict[str, Any], stat: os.stat_result) -> str | None:
    digest = str(track.get("_content_sha256") or "")
    if (
        digest
        and int(track.get("_content_sha256_size") or -1) == stat.st_size
        and int(track.get("_content_sha256_mtime_ns") or -1) == stat.st_mtime_ns
        and int(track.get("_content_sha256_inode") or -1) == stat.st_ino
    ):
        return digest
    return None


def remember_digest(track: dict[str, Any], stat: os.stat_result, digest: str) -> None:
    track["_content_sha256"] = digest
    track["_content_sha256_size"] = stat.st_size
    track["_content_sha256_mtime_ns"] = stat.st_mtime_ns
    track["_content_sha256_inode"] = stat.st_ino
