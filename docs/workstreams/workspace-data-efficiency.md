# Demand-driven workspace reads (iteration, PR #228)

Status: active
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

Synthetic Chromium 159, median of three interleaved measured runs after warmup,
same 100-meeting corpus and fixture contract:

| Measure | dev de0d180 | Candidate |
| --- | ---: | ---: |
| Initial catalog JSON | 24,620,112 B | 258,557 B |
| Initial post-GC JS heap | 27.60 MiB | 4.61 MiB |
| Library paging/search JSON | 121,199 B | 6,347 B |
| Catalog requests across 100 navigation cycles | 22 | 12 |
| Catalog JSON across 100 cycles | 270,821,232 B | 455,522 B |
| Post-GC JS heap at cycle 100 | 53.64 MiB | 8.00 MiB |

Both builds retained a little more heap over cycles (candidate 6.11 → 8.00 MiB
from cycle 10 to 100), so this is not proof of a perfect plateau in full browser
memory. Loopback fixture excludes actual SQLite, macOS WKWebView and model
memory. Browser driver click-to-ready timings are noisy; report the dedicated
paint timing separately rather than extrapolating latency from payload bytes.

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
document. Legacy clients and the standalone full-document result/copy/export
path retain their existing contract; the merge picker itself reads only compact
rows. This avoids changing the standalone paragraph-level search semantics.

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
