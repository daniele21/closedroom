"""Isolated SQLite transcript-index benchmark on synthetic word-timed turns.

Run from the repository root with PYTHONPATH=src. An optional --previous-ref
loads only the prior repository's turn-index module into a temporary directory
to compare the same catalog/runtime/corpus without a worktree or checkout.
The prior ref must contain the revisioned-turn-index API.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
from pathlib import Path
import statistics
import subprocess
import tempfile
from time import perf_counter
import tracemalloc
from unittest.mock import patch

from local_asr_server import transcript_turn_index as current
from local_asr_server.catalog import CatalogStore

TEXTS = (
    "Il controllo qualità per il gruppo di lavoro richiede conferma e una revisione delle note.",
    "The weekly team meeting explores project planning for product delivery and team success.",
    "Caffè e tè aiutano la concentrazione; prüfen, Straße, Voilà.",
    "No! An empty issue cannot match these tokens.",
    "Le richieste di assistenza e i problemi sono risolti con precisione.",
)


def corpus(size):
    segments = []
    for i in range(size):
        words = (TEXTS[i % len(TEXTS)] + f" Attività {i}.").split()
        segments.append({
            "id": i, "start": i * 2, "end": i * 2 + 1.9, "text": " ".join(words),
            "provider_speaker": f"system:S{1 + i % 3}", "speaker_label": "Computer",
            "words": [{"word": word, "start": i * 2 + j * .12, "end": i * 2 + j * .12 + .1}
                      for j, word in enumerate(words)],
        })
    return {
        "id": "benchmark", "recording_id": "benchmark-recording",
        "text": " ".join(s["text"] for s in segments), "segments": segments,
        "stats": {"speaker_review": {"names": {"system:S1": "Ada"}}},
    }


def elapsed_ms(fn, repeats):
    times = []
    for _ in range(repeats):
        start = perf_counter()
        fn()
        times.append((perf_counter() - start) * 1000)
    return statistics.median(times)


def sample(module, data):
    with tempfile.TemporaryDirectory() as directory:
        # Initialize with that implementation's schema, not the current
        # covering index when evaluating an older code revision.
        with patch.object(current, "install_turn_index", module.install_turn_index):
            catalog = CatalogStore(Path(directory) / "catalog.db")
        catalog.upsert_transcription(data)
        ident = data["id"]

        def used_mib():
            with catalog.connection() as conn:
                return ((conn.execute("PRAGMA page_count").fetchone()[0] -
                         conn.execute("PRAGMA freelist_count").fetchone()[0]) *
                        conn.execute("PRAGMA page_size").fetchone()[0] / 2**20)

        def build():
            with catalog.connection() as conn:
                conn.execute("DELETE FROM transcript_turn_sets WHERE transcription_id=?", (ident,))
            return module.transcription_projection(catalog, ident)["turn_index"]["revision"]

        before = used_mib()
        rebuild = elapsed_ms(build, 3)
        tracemalloc.start()
        rev = build()
        peak = tracemalloc.get_traced_memory()[1] / 2**20
        tracemalloc.stop()
        result = {
            "rebuild_ms_including_removal": rebuild,
            "python_peak_mib": peak,
            "derived_db_mib": used_mib() - before,
            "search_ms": {},
        }
        counts = {}
        for term in ("t", "team", "caffè", "nonexistent", f"attività {len(data['segments']) - 1}"):
            counts[term] = module.search(catalog, ident, rev, term)["ends"]
            result["search_ms"][term] = elapsed_ms(
                lambda: module.search(catalog, ident, rev, term), 7)
        if module is current:
            result["search_and_first_last_pages_ms"] = elapsed_ms(
                lambda: module.search(catalog, ident, rev, "t", include_pages=True), 7)
        return result, counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--segments", type=int, default=6000)
    parser.add_argument("--previous-ref", help="Repository revision containing the previous turn index")
    args = parser.parse_args()
    if args.segments < 1:
        parser.error("--segments must be positive")
    data = corpus(args.segments)
    result = {"segments": args.segments}
    if args.previous_ref:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "prior_index.py"
            path.write_bytes(subprocess.check_output([
                "git", "show", f"{args.previous_ref}:src/local_asr_server/transcript_turn_index.py",
            ]))
            spec = importlib.util.spec_from_file_location("prior_transcript_index", path)
            previous = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(previous)
            result["previous"], previous_counts = sample(previous, data)
    result["candidate"], candidate_counts = sample(current, data)
    if args.previous_ref:
        assert previous_counts == candidate_counts, "Search counts differ across implementations"
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
