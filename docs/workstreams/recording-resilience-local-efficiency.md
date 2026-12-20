# Recording reliability and local efficiency

PRODUCT_FEATURE · ITERATION · STRONG minimum · AGENT_LOCAL + REMOTE_AUTOMATED + REAL_ENVIRONMENT

Goal: preserve speech and avoid repeating work after interruption without adding a resident service or network path.

1. ACTIVE — Native capture: detect sustained silence per source, one advisory per episode, no auto-stop. Test reset and independent tracks. Verify Bluetooth, USB, mute, disk pressure and sleep on installed Mac.
2. ACTIVE — ASR: reuse only completed compatible windows after interruption through bounded local cache. Check invalidation, timestamp alignment, progress, cancellation and restart.
3. ACTIVE — Apple Silicon: compare native metering and offline FluidAudio against existing baseline. Keep defaults until quality, wall time, RSS and energy agree on representative Italian audio.

Risks: false alarms, stale text, new dependencies and resource contention. Preserve source files, recording priority, model choice and explicit downloads. No cloud fallback. Require selector gates and affected UI journeys before integration.

## Repeatable local diagnostics

Run from the checkout. Compare baseline and candidate on the same host, model, input and workload, saving aggregate JSON separately. Keep media and text outside Git and CI artifacts.

- `python3 scripts/benchmark_reliability.py resources PID --seconds 60` samples an existing process family about once per second. Repeat at idle, during capture and during concurrent ASR. CPU is the mean of platform-specific ps readings. Summed RSS can double-count shared pages and miss short peaks. Neither estimates energy.
- `python3 scripts/benchmark_reliability.py pcm reference.wav output.wav` checks lossless PCM paths only, including long synthetic files. Exit 1 means different samples or length, 2 means invalid measurement. A difference cannot identify dropped frames after mixing, gain or resampling.
- `python3 scripts/benchmark_reliability.py quality reference.txt result.txt` computes literal WER on aligned UTF-8 excerpts up to 3000 words each. Keep punctuation and casing conventions consistent. For a corpus divide total edits by total reference words.

These checks do not replace packaged capture, device-switch, energy or release evidence.
