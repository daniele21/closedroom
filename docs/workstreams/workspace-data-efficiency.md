# Demand-driven workspace reads (PR #228 integrated in dev)

Status: active — implemented/integrated; representative native and latency follow-up remain
Owner: workspace read projections, frontend query cache and performance evidence
Read when: modifying how workspace data is loaded or retained

Product outcome: opening Projects, Library and Meeting should make the next
action accessible without retaining the archive in browser memory. Keep the
existing routes and local SQLite/recording/job owners; no persistent frontend
cache or new remote processing.

| Area | Candidate outcome |
| --- | --- |
| Benchmark | Synthetic 100 meetings × 1,000 segments, cold/warm navigation, transfer/heap and 100 repeated navigations; reproducible with `scripts/ux_flows/project_benchmark.py`. |
| Compact read models | New project summary/selected overview/meeting summary endpoints; existing public endpoints remain compatible. Archive uses only card metadata and paginated full-text search. |
| Cache | One TanStack Query Core payload owner with estimated weighted LRU (24 MiB, 160 entries, max 1 MiB per entry), 30s freshness, 5m idle expiry; abort superseded reads and reject outdated results. |
| Speculation | One idle/intent prefetch slot; abort speculative reads while capture/AI/hidden/offline; active foreground reads remain available. |
| Detail | Fetch transcript pages on demand; viewport-gated references and sources, advanced tools on disclosure; saved audio previews stream instead of allocating complete blobs. |
| Heavy transcript pagination | Meeting detail uses 25-turn SQLite pages plus exact global search, marker locations and bounded contextual excerpts. Existing canonical writes and legacy full reads remain compatible. |
| Resource pressure | Busy mode trims inactive retained payloads toward 12 MiB; oversized values may be used by a visible view but are not retained by LRU. Actual process/model memory is not bounded by the frontend estimate. |
| Validation | Existing journeys plus focused delayed-response/prefetch/compact-meeting/cache mutation tests. Native Mac memory and capture/MLX pressure need representative measurement. |

Historical Chromium fixture: initial JSON 24.62 → 0.26 MB; paging/search
121,199 → 6,347 B. The corrected direct-static stress evidence below supersedes
earlier per-locator heap measurements.

Precise Chromium paint cross-check (`scripts/ux_flows/project_latency.py`, six
interleaved measured pairs, medians):

| Click to visible | dev | Candidate |
| --- | ---: | ---: |
| Cold project sidebar | 526.55 ms | 323.90 ms |
| Cold selected timeline row | 526.60 ms | 349.10 ms |
| Hover/idle sidebar | 645.90 ms | 323.30 ms |
| Hover/idle selected timeline row | 645.90 ms | 352.20 ms |
| Cold first switch (uncached project) | 30.35 ms | 74.15 ms |
| Cold warm-cache return | 78.15 ms | 69.25 ms |

First visits to other projects introduce a deliberate small read instead of
a retained global payload. Measure the backend and installed Mac before
treating the synthetic latency as an app-wide SLO. At the same build settings,
startup index JS/CSS gzip is 181.29 KiB vs dev 182.09 KiB; all JS/CSS gzip is
316.77 KiB vs dev 300.09 KiB (+5.6%). The pinned query dependency adds a
bundle trade-off in exchange for request lifecycle and memory policy.

Iteration evidence: existing 29 Playwright journeys and responsive matrix
passed; additional cases 33, 34, 35 and five deterministic cache/mutation test
groups passed. Source lint, TypeScript and production web build passed.
Linux discovery ran 1,000 tests with the same 2 failures and 24 errors as the
previous iteration (33 skipped); no full-suite pass claimed. The subsequent
archive empty-string compatibility check passed 16 affected backend tests.
Native browser/media/package gates remain distinct from these Chromium fixtures.

## Revisioned transcript read index

The additive `transcript_turn_sets` / `transcript_turns` projection indexes the
canonical catalog document once, lazily on the first opted-in read. No bulk
startup migration, full JSON rewrite or external transfer. The legacy document
and exports remain authoritative. SQL triggers invalidate the projection on
source changes, merge/split, speaker review or deletion, including old-version
writers; rollback preserves the old revision. A stale page request fails with
409 and the UI offers a refresh. Indexed readers see a consistent transaction
and never decode the full canonical segment JSON in steady state.

The Meeting route opts in using `X-ClosedRoom-Turn-Index: 1`. Its descriptor
provides total turns, words, speaker labels/counts, and optimistic-lock
fingerprints; ordinary timed pages contain 25 original resolved segments.
Search returns cumulative hit counts per page (literal case-insensitive,
non-overlapping substring, not a token approximation). Marker location and
context endpoints accept at most 256 timestamps per call; excerpts are fetched
only for the visible gallery or selected hidden screenshot. The workspace LRU
retains revision-scoped responses with consumer cancellation. A speaker edit
reuses the existing canonical review/undo logic and returns a compact revision;
explicit edits that require complete raw material still use the full backend
document. Legacy clients retain their full-document contract; the merge picker reads only
compact rows. Standalone timed results opt into the same revisioned turn index,
with a separate lazy paragraph view. Untimed imported text retains its existing
contract. Explicit copy and export still produce the complete text.

### Transcript benchmark

Synthetic 6,000 time-coded turns with word timestamps, 200 screenshots,
production builds, Chromium, real SQLite and FastAPI transcript page endpoints;
three interleaved pairs after warmup. Same input through legacy and new read
contracts. JSON bytes count meeting/transcription/turn API responses, not
unrelated fixture routes or HTTP framing. GC heap is browser JS only.

| Measure | dev de0d180 | Candidate |
| --- | ---: | ---: |
| Initial JSON | 2,759,644 B | 22,424 B |
| JSON after global search and wrap | 2,759,644 B | 33,243 B |
| First page JS heap (cold index) | 7.40 MiB | 5.13 MiB |
| After search JS heap (cold index) | 8.03 MiB | 5.42 MiB |
| Cold index navigation to first marker | 735 ms | 768 ms |
| Cold global search + last hit | 130 ms | 368 ms |
| Pre-indexed navigation (separate pairs) | 1,027 ms | 421 ms |
| Pre-indexed search + last hit | 165 ms | 308 ms |

Cold/warm times include driver, fixture serialization and paint overhead and
vary between runs. Search has a deliberate network round trip and debounce
trade-off compared with already-retained data. On the same catalog, an
isolated seven-sample Python benchmark measures full normalized transcript
read at 37.06 ms / 9.90 MiB Python peak versus a page at 0.70 ms /
0.037 MiB; exact search is 4.95 ms. One-time index build costs 261 ms and
3.35 MiB of additional allocated SQLite pages. These are synthetic metrics,
not an installed Mac RSS or recording/inference performance guarantee.
See `scripts/ux_flows/transcript_benchmark.py` and `transcript_paging.py`.

Iteration validation: 33 synthetic workspace journeys + responsive matrix,
including a real SQLite-backed 6,000-turn scenario covering all pages via
search/wrap, hidden/expanded markers and conflict/retry. Targeted backend tests
cover legacy schema upgrade, rollback, direct writes, exact page parity,
speaker review/undo and automatic link. Linux discovery of 1,006 tests had
the same two failures and 24 errors as the earlier iteration (33 skips).
No full source-suite or native/package pass claimed.

## Transcript efficiency follow-up

The same projection now supports standalone and merged results: 12 bounded
speaker-paragraph fragments (4,096 characters each), built lazily from the
resolved turn rows. Same-speaker cross-turn and cross-fragment literal search
retains overlapping-match semantics and revision-consistent counts. Segment
view continues to request 25 turns. Explicit copy reads the legacy formatted
text from the same revision (including speaker labels, timestamps and any
preserve-text rule), performs a full backend decode only at that user's action,
and retains no complete transcript in the UI cache. Unsegmented text remains
compatible. Route changes abort obsolete reads and copy; no native clipboard
claim is made without WKWebView evidence.

Search coalesces typing for 35 ms (previously 120 ms) and can return at most
the first/last hit pages, bounded to 512 KiB, alongside counts. Oversized pages
use ordinary reads. Binary page lookup avoids a linear scan; one directionally
adjacent page may be prefetched after 350 ms idle, sharing the existing global
slot and yielding to foreground/recording/AI/offline/hidden constraints. The
global 24 MiB estimated weighted/160-entry LRU additionally retains at most 32
transcript pages across all revisions and transcripts; active pins and flights
are protected; search summaries and workspace projections are not page slots.

The covering index for exact substring scans increases derived disk usage
slightly; lazy index build reuses canonical segment serialization for the
existing fingerprint and writes bounded 128-turn batches in one transaction.
In an isolated 6,000-turn corpus with realistic word timings, prior → new:
build 459 → 282 ms, Python allocation peak 49.36 → 36.71 MiB, search common
term 5.96 → 3.71 ms, absent term 4.51 → 1.43 ms, derived disk 17.36 →
17.99 MiB. See `transcript_index_benchmark.py`.

Chromium 151.0.7922.34 on the same host, before the final 32-page retention
refinement, medians of three interleaved runs: project initial 918 → 830 ms,
27.59 → 4.61 MiB and 24,620,112 → 258,557 bytes; after 100 navigation cycles
53.42 → 8.09 MiB and 270,821,232 → 455,522 bytes. Meeting 6,000 turns,
pre-indexed: dev / prior frontend / updated 772 / 451 / 491 ms to first
marker, first hit 44 / 212 / 100 ms, search plus wrap 123 / 312 / 197 ms.
The previous frontend uses the same updated backend for that three-way
comparison. Post-search JSON 2,759,644 / 33,243 / 42,367 B: warming an edge
page trades a small extra response for one fewer round trip. Cold timings
varied (637 / 711 / 786 ms), so warm speedup does not establish a cold SLO.

Final standalone benchmark (three cold pairs, 6,000 turns): dev → candidate
opening 519 → 501 ms, initial JSON 2,705,491 → 77,472 B, first heap 6.19 →
4.16 MiB, cross-turn phrase 59 → 152 ms, heap after search 6.21 → 4.43 MiB,
switch to segments 99 → 93 ms. Measure search latency separately from the
large reduction in initial hydration; exact copies are not part of this probe.

Final 32-slot retest: pre-indexed dev → candidate first marker 694 → 416 ms,
search/wrap 113 → 187 ms, initial heap 7.37 → 5.06 MiB; after 180 pages
9.65 → 8.13 MiB, 2.76 → 1.74 MB JSON; next page 75 → 101 ms. Native
latency/footprint unknown; profile cold index/search before optimizing.

## Integration evidence (2026-12-22)

[Mac direct-static stress](https://github.com/daniele21/local-runner-infra/actions/runs/51110542522), two reversed pairs of 1,000 navigations, exact base de0d180 and V4 2835ca0: heap 50.95 → 5.31 MiB, aggregate Chromium RSS 848.24 → 736.84 MiB, fixture JSON 2.49 GB → 6.33 MB, catalog calls 202 → 47. DOM and listener counts stable. Earlier per-locator growth was a measurement artifact; RSS is summed browser RSS, not native WKWebView.
[Mac audit](https://github.com/daniele21/local-runner-infra/actions/runs/51120037922): 36 Playwright IDs + matrix, six supplementary cases and cache tests, exact immutable ad-hoc bundle smoke PASS. [Exact Mac gate](https://github.com/daniele21/local-runner-infra/actions/runs/51120771126): 1,013 Python tests + nine FULL_MEDIA journeys PASS. Actual target-Mac capture and AI-contention suite blocked on permissions, not PASS; defer TCC/physical audio, native performance and MLX to RELEASE. No dev → main or app install.
