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

## Crash, storage and contention checks

Run `PYTHONPATH=src:test python3 -m unittest test_recording_audio_recovery test_recording_disk_pressure test_recording_ai_stress test_benchmark_reliability` with repository dependencies. Tests terminate isolated child processes during capture and recovery, simulate a full volume, and submit 12 concurrent tasks in each of 40 capture cycles. They use synthetic audio and scheduler callbacks. No microphone, model or large disk allocation is needed.

Current admission headroom is a fixed 128 MiB, not a duration guarantee. Native warnings sample at most every five seconds per connected event stream and rearm at 160 MiB. Verify on a constrained test volume on macOS, including continued capture, finalization and recovery with the UI minimized.

## Automated comparison across revisions

Use an opaque scenario ID for a fixed combination of machine, model, input, workload and duration. Supply the actual full SHA of each measured build. The tool cannot infer whether the fixture or machine changed. Do not use personal names or meeting titles. Example for two previously generated transcripts on one reference:

```sh
python3 scripts/benchmark_reliability.py --scenario it_fixture_01 --revision "$BASE_SHA" quality reference.txt before.txt > before.json
python3 scripts/benchmark_reliability.py --scenario it_fixture_01 --revision "$HEAD_SHA" quality reference.txt after.txt > after.json
python3 scripts/benchmark_reliability.py compare before.json after.json
```

Use the same global options before resources or pcm. Compare exits 0 within tolerance, 1 for regression and 2 for invalid or incompatible reports. Untagged reports require remeasurement. PCM requires an exact baseline and flags any changed block or frame count. Quality requires equal reference word counts. Resources require durations within 5%. Exploratory defaults permit +0.5 CPU percentage points, +10% sampled peak RSS and zero WER increase. Override with `--cpu-pp`, `--rss-pct`, `--wer-pp`. Repeat noisy measurements before drawing conclusions. This command is local and is not a mandatory release gate.

## Idle and startup costs

The server defers audio processing imports to transcription and diarization comparison. The first audio operation pays this initialization cost. A meeting analysis owns one Silero instance across sequential tracks, resets recurrent state for each track and drops failed instances before the next track. The offline benchmark retains dedicated sessions. Managed LLM residency remains under RuntimeServiceManager with its existing idle deadline.

The shell suspends health and activity timers when hidden. Returning to a visible window refreshes both, coalescing closely spaced focus events. Visible cadence remains 60 s for health and 5 s for activity discovery. Capture, active job subscriptions and recorder timers remain independent.

Recheck with `node frontend/visible-polling.test.mjs` and `PYTHONPATH=src:test python3 -m unittest test_idle_efficiency test_model_residency test_runtime_idle_shutdown`. For startup, alternate fresh Python processes importing local_asr_server.server from the two revisions. Record median elapsed import time and peak RSS under the same dependency versions. Measure packaged launch to usable UI, first transcription and post-job idle memory separately on Mac.

Rust decision deferred. Profile conversion, normalization and chunk processing around inference on the Mac before considering a native extension. Compare against batching and existing NumPy, Swift and Accelerate paths. Include data copies, packaging and end-to-end meeting time. Browser scheduling and import work do not justify a runtime migration.
