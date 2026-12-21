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
| Detail | Fetch full turns only on demand; viewport-gated references and sources, advanced tools on disclosure; saved audio previews stream instead of allocating complete blobs. |
| Heavy transcript pagination | **Pending:** normalize/index segments transactionally before server-side pages, global search, speaker edits and marker seeks; no fake JSON slicing. Current transcript continues to use existing ordered segments, on demand. |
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
