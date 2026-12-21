# ClosedRoom workspace journeys

Run from the repository root with the frontend dependencies installed, Node and Python Playwright with Chromium available. Use a disposable output directory. Set `CHROME_BINARY` to an existing Chromium executable to use it instead of the Playwright download.

```sh
export UXBUILD="$(mktemp -d)"
(cd frontend && pnpm exec vite build --outDir "$UXBUILD")
python3 scripts/ux_flows/run_all.py
```

Each module also runs independently, for example `python3 scripts/ux_flows/meeting.py`. The runner checks unique coverage of IDs 1–29 plus the responsive matrix (30). A failed assertion stops its module and fails the aggregate run.

The tests reuse the existing browser fixtures in loopback-only mode with synthetic content. They do not start a production service or use a real meeting catalog. The settings test simulates a storage preference, without cloud access. The detection scenario begins at the notification handoff. The media tests use generated WAV data. These probes complement the repository's full-media browser journeys. Native notifications, VoiceOver, WKWebView, microphone access and inference still require Mac evidence.

## Supplemental probes

Use the same production build and Chromium binary as the main suite. Run the Python commands with assertions enabled. Pillow is required for screenshots. Install axe-core into an isolated test directory, outside the app bundle.

```sh
python3 scripts/ux_flows/stress.py
python3 scripts/ux_flows/recovery.py
node scripts/ux_flows/markers.mjs --benchmark

TOOLS="$(mktemp -d)"
npm install --prefix "$TOOLS" --ignore-scripts axe-core@4.10.3
AXE_CORE_PATH="$TOOLS/node_modules/axe-core/axe.min.js" python3 scripts/ux_flows/accessibility.py
python3 scripts/ux_flows/screenshots.py "$TOOLS/reference"
python3 scripts/ux_flows/screenshots.py "$TOOLS/repeat" --against "$TOOLS/reference"
```

Axe lists incomplete checks for manual review and fails on serious or critical findings. A screenshot replay detects instability. To check regressions, keep a reviewed reference set on the same host and point `--against` to it. Inspect the reported changes before accepting an intentional redesign. The default comparison is exact. The optional `--channel-tolerance 1` still reports raw differences and only permits one RGB level per channel.

## Comparing two builds

Build the baseline from the chosen base revision in a separate worktree with its locked dependencies. Keep the same Node, Chromium and host. Set `BASEBUILD` to its absolute Vite output path and `UXBUILD` to the candidate output. Run without other tests competing for resources.

```sh
python3 scripts/ux_flows/benchmark.py --baseline "$BASEBUILD" --repeats 8 --output "$TOOLS/samples.json"
```

One discarded warm-up per build and scenario precedes alternating paired runs. Each sample has an isolated browser context and synthetic service. Ready time starts at navigation and ends one animation frame after the target is visible. The transcript sample includes switching to the tab and rendering the first screenshot marker. The recording sample measures setup, then waits for the busy model fixture to yield before sampling 60 frame intervals during synthetic recording. API counts include polling and exclude test control requests. Heap is Chromium JavaScript heap after forced garbage collection. It excludes process RSS, audio buffers and local model memory. The marker benchmark times just placement, including ordering, after checking tie breaks and overlaps against exhaustive search.

## Startup and retained memory

```sh
node scripts/ux_flows/locales.mjs
python3 scripts/ux_flows/startup.py
```

These checks compare locale keys, replacement parameters and source references, switch languages and verify that initial workspace actions do not fetch tour, demo or insight detail chunks. The stress journey exercises all 18,000 hits in the search index and wraps across 240 pages.

To compare a candidate with both the base and a previous iteration, add `--previous "$PREVIOUS_BUILD"` to the benchmark command. The order rotates across isolated contexts. The transcript sample records a second post-GC reading after searching for the letter T. The incremental value is the difference within each page, in KiB. Compare medians of those differences separately from idle heap. Search allocations include the rendered results. Record each source revision alongside the JSON and use identical production build settings. Gzip sizes are computed per asset before summing, separately for index JS/CSS and all emitted JS/CSS.

## ASR progress

`python3 scripts/ux_flows/progress.py` checks measured/indeterminate phases,
source-track changes, explicit retry, reload and cancellation on the built UI.
The browser activities E2E also records the same phase transitions over live SSE.
Provider/worker tests verify Whisper frame counters, Nemotron segment timestamps,
VAD offsets, fallback reset, bounded events and phase-only Speechmatics batch
status. Synthetic fixtures do not establish native MLX performance or provider
service availability.
