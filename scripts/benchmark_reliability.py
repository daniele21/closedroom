"""Offline diagnostic metrics. Never emit meeting content, filenames or PIDs."""
import argparse
import json
import math
import re
import statistics
import subprocess
import sys
import time
import wave
from pathlib import Path

if __package__:
    from .measured_release_target_mac import process_family_sample
else:
    from measured_release_target_mac import process_family_sample


def resources(pid, seconds):
    if pid <= 0 or not 1 <= seconds <= 14400:
        raise ValueError
    start = time.monotonic()
    cpu, rss = [], []
    while True:
        sample = process_family_sample(pid)
        if not sample["process_count"]:
            raise ValueError
        cpu.append(sample["cpu_percent_sum"])
        rss.append(sample["rss_bytes_sum"])
        elapsed = time.monotonic() - start
        if elapsed >= seconds:
            break
        time.sleep(min(1, seconds - elapsed))
    return dict(samples=len(cpu), elapsed_seconds=round(elapsed, 3),
                ps_cpu_percent_mean=statistics.mean(cpu), sampled_peak_rss_sum_bytes=max(rss))


def pcm(reference, candidate):
    with wave.open(str(reference)) as a, wave.open(str(candidate)) as b:
        if a.getparams()[:3] != b.getparams()[:3] or not min(a.getnframes(), b.getnframes()):
            raise ValueError
        counts = [0, 0]
        different = 0
        width = a.getnchannels() * a.getsampwidth()
        while True:
            left, right = a.readframes(65536), b.readframes(65536)
            if not left and not right:
                break
            for index, chunk in enumerate((left, right)):
                if len(chunk) % width:
                    raise ValueError
                counts[index] += len(chunk) // width
            different += left != right
        if counts != [a.getnframes(), b.getnframes()]:
            raise ValueError
        return dict(reference_frames=counts[0], candidate_frames=counts[1],
                    frame_delta=counts[1]-counts[0], mismatched_blocks=different,
                    identical_pcm=different == 0)


def quality(reference, candidate):
    # Literal, whitespace-tokenized word error rate for short aligned excerpts.
    left, right = reference.split(), candidate.split()
    if not left or max(len(left), len(right)) > 3000:
        raise ValueError
    row = list(range(len(right)+1))
    for i, word in enumerate(left, 1):
        previous, row = row, [i]
        for j, other in enumerate(right, 1):
            row.append(min(previous[j]+1, row[-1]+1, previous[j-1]+(word != other)))
    return dict(reference_words=len(left), word_edits=row[-1], wer=row[-1]/len(left))


def compare(baseline, candidate, cpu_pp, rss_pct, wer_pp):
    """Compare like-for-like measurements. Never reflect untrusted report fields."""
    if not all(math.isfinite(x) and x >= 0 for x in (cpu_pp, rss_pct, wer_pp)):
        raise ValueError
    mode = baseline["mode"]
    if mode != candidate["mode"] or mode not in ("quality", "pcm", "resources"):
        raise ValueError
    if not baseline.get("scenario") or baseline["scenario"] != candidate["scenario"]:
        raise ValueError
    if baseline["revision"] == candidate["revision"]:
        raise ValueError
    for report in (baseline, candidate):
        if report["schema"] != 1 or not re.fullmatch("[0-9a-f]{40}", report["revision"]):
            raise ValueError
    old, new = baseline["metrics"], candidate["metrics"]

    def number(row, field, minimum=0, integer=False):
        value = row[field]
        if (type(value) not in (int, float) or not math.isfinite(value)
                or value < minimum or (integer and type(value) is not int)):
            raise ValueError
        return value

    def same_count(field):
        count = number(old, field, 1, True)
        if count != number(new, field, 1, True):
            raise ValueError
        return count

    checks = {}

    def check(name, before, after, allowance):
        limit = before + allowance
        if not math.isfinite(limit):
            raise ValueError
        checks[name] = dict(before=before, after=after, limit=limit, regression=after > limit)

    if mode == "quality":
        words = same_count("reference_words")
        for row in (old, new):
            if number(row, "wer") != number(row, "word_edits", integer=True) / words:
                raise ValueError
        check("wer", old["wer"], new["wer"], wer_pp / 100)
    elif mode == "pcm":
        frames = same_count("reference_frames")
        for row in (old, new):
            delta = number(row, "candidate_frames", 1, True) - frames
            if row["frame_delta"] != delta or row["identical_pcm"] is not (
                    number(row, "mismatched_blocks", integer=True) == 0 and delta == 0):
                raise ValueError
        if not old["identical_pcm"]:
            raise ValueError
        check("mismatched_blocks", 0, new["mismatched_blocks"], 0)
        check("absolute_frame_delta", 0, abs(new["frame_delta"]), 0)
    else:
        for row in (old, new):
            number(row, "samples", 2, True)
            number(row, "elapsed_seconds", 1)
        if not math.isclose(old["elapsed_seconds"], new["elapsed_seconds"], rel_tol=0.05):
            raise ValueError
        cpu = "ps_cpu_percent_mean"
        rss = "sampled_peak_rss_sum_bytes"
        check(cpu, number(old, cpu), number(new, cpu), cpu_pp)
        peak = number(old, rss, 1, True)
        check(rss, peak, number(new, rss, 1, True), peak * rss_pct / 100)
    return dict(mode=mode, baseline=baseline["revision"], candidate=candidate["revision"],
                checks=checks, regression=any(c["regression"] for c in checks.values()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--revision", help="Full commit SHA of measured build")
    parser.add_argument("--scenario", help="Non-sensitive fixture and environment ID")
    modes = parser.add_subparsers(dest="mode", required=True)
    monitor = modes.add_parser("resources")
    monitor.add_argument("pid", type=int)
    monitor.add_argument("--seconds", default=60, type=int)
    for name in ("pcm", "quality"):
        mode = modes.add_parser(name)
        mode.add_argument("reference", type=Path)
        mode.add_argument("candidate", type=Path)
    diff = modes.add_parser("compare")
    diff.add_argument("baseline", type=Path)
    diff.add_argument("candidate", type=Path)
    diff.add_argument("--cpu-pp", type=float, default=0.5)
    diff.add_argument("--rss-pct", type=float, default=10)
    diff.add_argument("--wer-pp", type=float, default=0)
    args = parser.parse_args()
    identity = {}
    if args.revision is not None or args.scenario is not None:
        if (args.mode == "compare" or not re.fullmatch("[0-9a-f]{40}", args.revision or "")
                or not re.fullmatch("[a-zA-Z0-9_-]{1,64}", args.scenario or "")):
            parser.error("Provide a full revision and a non-sensitive scenario ID when measuring")
        identity = dict(revision=args.revision, scenario=args.scenario)
    try:
        if args.mode == "compare":
            result = compare(json.loads(args.baseline.read_text(encoding="utf-8")),
                             json.loads(args.candidate.read_text(encoding="utf-8")),
                             args.cpu_pp, args.rss_pct, args.wer_pp)
            print(json.dumps(result, allow_nan=False))
            return int(result["regression"])
        if args.mode == "resources":
            metrics = resources(args.pid, args.seconds)
        elif args.mode == "pcm":
            metrics = pcm(args.reference, args.candidate)
        else:
            metrics = quality(args.reference.read_text(encoding="utf-8"),
                              args.candidate.read_text(encoding="utf-8"))
    except (KeyError, TypeError, AttributeError, OverflowError, OSError, EOFError, ValueError, wave.Error, subprocess.SubprocessError):
        print("Measurement unavailable. Check inputs, comparability and process lifetime.", file=sys.stderr)
        return 2
    print(json.dumps(dict(schema=1, mode=args.mode, metrics=metrics, **identity), allow_nan=False))
    return 1 if metrics.get("identical_pcm") is False else 0


if __name__ == "__main__":
    sys.exit(main())
