"""Offline diagnostic metrics. Never emit meeting content, filenames or PIDs."""
import argparse
import json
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    monitor = modes.add_parser("resources")
    monitor.add_argument("pid", type=int)
    monitor.add_argument("--seconds", default=60, type=int)
    for name in ("pcm", "quality"):
        mode = modes.add_parser(name)
        mode.add_argument("reference", type=Path)
        mode.add_argument("candidate", type=Path)
    args = parser.parse_args()
    try:
        if args.mode == "resources":
            metrics = resources(args.pid, args.seconds)
        elif args.mode == "pcm":
            metrics = pcm(args.reference, args.candidate)
        else:
            metrics = quality(args.reference.read_text(encoding="utf-8"),
                              args.candidate.read_text(encoding="utf-8"))
    except (OSError, EOFError, ValueError, wave.Error, subprocess.SubprocessError):
        print("Measurement unavailable. Check inputs and process lifetime.", file=sys.stderr)
        return 2
    print(json.dumps(dict(schema=1, mode=args.mode, metrics=metrics), allow_nan=False))
    return 1 if metrics.get("identical_pcm") is False else 0


if __name__ == "__main__":
    sys.exit(main())
