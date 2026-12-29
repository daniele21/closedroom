# ClosedRoom workspace journeys

Run from the repository root with the frontend dependencies installed, Node and Python Playwright with Chromium available. Use a disposable output directory. Set `CHROME_BINARY` to an existing Chromium executable to use it instead of the Playwright download.

```sh
export UXBUILD="$(mktemp -d)"
(cd frontend && pnpm exec vite build --outDir "$UXBUILD")
python3 scripts/ux_flows/run_all.py
```

Each module also runs independently, for example `python3 scripts/ux_flows/meeting.py`. The runner checks unique coverage of IDs 1–29, the responsive matrix (30), project loading and capture-busy isolation (33–34), and lazy meeting hydration/cache reuse (35), SQLite-backed transcript pagination (36), and standalone text pagination (37), overlay movement (38), provider visibility and theme contrast (39), keyboard evidence review (40), privacy center errors and storage status (47), and cloud confirmation with cancellation and provider changes (48). A failed assertion stops its module and fails the aggregate run.

The tests reuse the existing browser fixtures in loopback-only mode with synthetic content. They do not start a production service or use real meeting data. Journeys 36–37 use disposable real SQLite catalogs and the actual transcript page routers in-process. The settings test simulates a storage preference, without cloud access. The detection scenario begins at the notification handoff. The media tests use generated WAV data. These probes complement the repository's full-media browser journeys. Native notifications, VoiceOver, WKWebView, microphone access and inference still require Mac evidence.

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

Build the baseline from the chosen base revision in a verified separate build directory from its locked dependencies. Keep the same Node, Chromium and host. Set `BASEBUILD` to its absolute Vite output path and `UXBUILD` to the candidate output. Run without other tests competing for resources.

```sh
python3 scripts/ux_flows/benchmark.py --baseline "$BASEBUILD" --repeats 8 --output "$TOOLS/samples.json"
```

One discarded warm-up per build and scenario precedes alternating paired runs. Each sample has an isolated browser context and synthetic service. Ready time starts at navigation and ends one animation frame after the target is visible. The transcript sample includes switching to the tab and rendering the first screenshot marker. The recording sample measures setup, then waits for the busy model fixture to yield before sampling 60 frame intervals during synthetic recording. API counts include polling and exclude test control requests. Heap is Chromium JavaScript heap after forced garbage collection. It excludes process RSS, audio buffers and local model memory. The marker benchmark times just placement, including ordering, after checking tie breaks and overlaps against exhaustive search.

## Project loading, transfer size and retained heap

```sh
python3 scripts/ux_flows/project_loading.py
python3 scripts/ux_flows/project_benchmark.py --baseline "$BASEBUILD" --repeats 5 --cycles 100 --output "$TOOLS/project-samples.json"
python3 scripts/ux_flows/project_latency.py --baseline "$BASEBUILD" --repeats 6 --output "$TOOLS/project-latency.json"
```

The synthetic loopback HTTP service publishes the same 10 projects, 100 recordings, and 100,000 distinct transcript segments through the legacy and compact read contracts. The fixture serializes responses in advance. The benchmark measures cold click-to-first-project-row, first switch to another project, and the immediate return to a previously visited project without artificial hover prefetch. JSON body bytes count only catalog reads (including the initial dashboard); HTTP overhead, server SQLite time and network compression are excluded. The archive probe opens the first page, loads the next page, and searches for the final meeting, recording separate latency and bytes. Post-GC JS heap is captured at ready state and during 100 navigation cycles: visit each project and return to Today every tenth cycle. Samples use one Chromium context per build and rotate build order. This isolates frontend behavior, not native Mac memory or backend query latency. An optional `--previous` establishes a third point of comparison. The `project_latency.py` cross-check uses Chromium’s animation-frame clock, excluding driver polling overhead, to measure when the actual sidebar button and timeline row appear. It separates early cold navigation from a 1.1-second hover/idle dwell and records whether project summaries were fetched before the click.

## Startup and retained memory

```sh
node scripts/ux_flows/locales.mjs
python3 scripts/ux_flows/startup.py
```

These checks compare locale keys, replacement parameters and source references, switch languages and verify that initial workspace actions do not fetch tour, demo or insight detail chunks. The legacy FULL_MEDIA Chromium journeys share `browser_locale.mjs`, which initializes the selected fixture UI language on the disposable loopback origin before React mounts (English by default). The Activities runner also accepts `CLOSEDROOM_E2E_LANG=it` for explicitly localized assertions. The aggregate FULL_MEDIA runner reports every journey outcome and fails if any journey fails; host language and the user's installed app profile are never changed. The stress journey exercises all 18,000 hits in the search index and wraps across 240 pages.

To compare a candidate with both the base and a previous iteration, add `--previous "$PREVIOUS_BUILD"` to the benchmark command. The order rotates across isolated contexts. The transcript sample records a second post-GC reading after searching for the letter T. The incremental value is the difference within each page, in KiB. Compare medians of those differences separately from idle heap. Search allocations include the rendered results. Record each source revision alongside the JSON and use identical production build settings. Gzip sizes are computed per asset before summing, separately for index JS/CSS and all emitted JS/CSS.

## ASR progress

`python3 scripts/ux_flows/progress.py` checks measured/indeterminate phases,
source-track changes, explicit retry, reload and cancellation on the built UI.
The browser activities E2E also records the same phase transitions over live SSE.
Provider/worker tests verify Whisper frame counters, Nemotron segment timestamps,
VAD offsets, fallback reset, bounded events and phase-only Speechmatics batch
status. Synthetic fixtures do not establish native MLX performance or provider
service availability.

## Server-side meeting transcript pagination

The browser journey runs against the real revisioned SQLite index through the
FastAPI page/search/location/context handlers, with 6,000 synthetic turns,
word timings and 200 screenshot markers. It checks global search wrap,
bounded DOM/page requests, hidden and expanded screenshot context, and
recovery after a concurrent catalog edit. Install the project Python package
in the test environment (or set `PYTHONPATH=src`) for these two scripts.

```sh
python3 scripts/ux_flows/transcript_paging.py
python3 scripts/ux_flows/transcript_benchmark.py --baseline "$BASEBUILD" --repeats 5 --output "$TOOLS/transcript-cold.json"
python3 scripts/ux_flows/transcript_benchmark.py --baseline "$BASEBUILD" --repeats 5 --preindexed --output "$TOOLS/transcript-warm.json"
```

Cold measures include lazy index build; pre-indexed runs build the SQLite
projection before navigation. The benchmark includes exact JSON response
bytes and post-GC JS heap, not native RSS or remote-network overhead. Separate
backend samples include Python allocation peaks, read timings, lazy build
latency, and SQLite allocated-page growth. Global search plus wrap measures
end-to-end latency including debounce and subsequent page fetch.

The optional `--previous` passes an earlier production frontend build for a
three-way comparison against the same candidate backend. `--page-cycles 180`
adds distinct-page navigation, cache eviction/return, and post-GC heap samples.
Use the independent backend benchmark to compare the previous index itself:

```sh
PYTHONPATH=src python3 scripts/ux_flows/transcript_index_benchmark.py --previous-ref "$PREVIOUS_REF"
```

The seeded first/last hit pages are included in measured response bytes.
Standalone text has its own synthetic SQLite journey and benchmark:

```sh
PYTHONPATH=src python3 scripts/ux_flows/standalone_paging.py
PYTHONPATH=src python3 scripts/ux_flows/standalone_benchmark.py --baseline "$BASEBUILD" --repeats 3 --output "$TOOLS/standalone.json"
```
