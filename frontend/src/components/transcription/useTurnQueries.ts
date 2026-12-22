import { useCallback, useEffect, useRef, useState } from 'react';
import { ApiClient, type TranscriptTurnIndex, type TurnContext, type TurnLocation, type TurnPage, type TurnSearch } from '../../api/apiClient';
import { workspaceCache } from '../../api/queryCache';

export type PagedTranscript = { id: string; index: TranscriptTurnIndex };
const CHUNK = 256;
export const TURN_PAGE_SIZE = 25;
const TURN_TTL = 120_000;
// Small coalescing window for a burst of keystrokes, not a long intentional UI stall.
const SEARCH_DELAY = 35;
const IDLE_PREFETCH_DELAY = 350;
export const turnReadKey = (source: PagedTranscript, suffix: string) =>
  `turns:${encodeURIComponent(source.id)}:${source.index.revision}:${suffix}`;

type Snapshot<T> = { key: string | null; data?: T; error?: string; loading: boolean };

/** Observe/pin only the selected immutable revision/query. Never append old pages. */
export function useTurnRead<T>(key: string | null, fetcher: (signal: AbortSignal) => Promise<T>, delay = 0) {
  const fetchRef = useRef(fetcher);
  fetchRef.current = fetcher;
  const retryRef = useRef<() => void>(() => {});
  const retry = useCallback(() => retryRef.current(), []);
  const [snapshot, setSnapshot] = useState<Snapshot<T>>({ key: null, loading: false });
  const fallback = (): Snapshot<T> => {
    const data = key ? workspaceCache.peek<T>(key) : undefined;
    return { key, data, loading: key !== null && data === undefined };
  };
  useEffect(() => {
    if (!key) { setSnapshot({ key: null, loading: false }); return; }
    let mounted = true;
    let generation = 0;
    let controller: AbortController | undefined;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const queryFetcher = fetchRef.current;
    const cancel = () => {
      generation += 1;
      if (timer !== undefined) clearTimeout(timer);
      timer = undefined;
      controller?.abort();
      controller = undefined;
    };
    const run = (force = false, postpone = false) => {
      cancel();
      const current = generation;
      const aborter = new AbortController();
      controller = aborter;
      const previous = workspaceCache.peek<T>(key);
      setSnapshot({ key, data: previous, loading: previous === undefined });
      const load = () => {
        timer = undefined;
        void workspaceCache.read(key, queryFetcher, {
          signal: aborter.signal, ttl: TURN_TTL, staleTime: TURN_TTL, force,
        }).then(data => {
          if (mounted && generation === current && !aborter.signal.aborted) setSnapshot({ key, data, loading: false });
        }).catch(error => {
          if (mounted && generation === current && !aborter.signal.aborted) setSnapshot({ key, error: String(error), loading: false });
        });
      };
      if (postpone && delay && previous === undefined) timer = setTimeout(load, delay);
      else load();
    };
    retryRef.current = () => run(true);
    const unsubscribe = workspaceCache.subscribe(key, event => {
      if (event === 'removed') {
        // A scope reset cannot leave even the currently visible old snapshot.
        cancel();
        setSnapshot({ key, loading: false });
      } else if (event === 'invalidated') {
        // Do not show the old revision while the owner's descriptor refreshes.
        // If the descriptor really is stale, the backend will reject with 409.
        run(false, true);
      } else {
        // A sibling search response can prime this page without a new round trip.
        const data = workspaceCache.peek<T>(key);
        if (data !== undefined) {
          setSnapshot({ key, data, loading: false });
        }
      }
    });
    run(false, true);
    return () => { mounted = false; cancel(); unsubscribe(); retryRef.current = () => {}; };
  }, [key, delay]);
  return { ...(snapshot.key === key ? snapshot : fallback()), retry };
}

/** One opportunistic neighboring view, yielded to foreground and global busy/hidden policy. */
export function useAdjacentTurnPrefetch<T>(source: PagedTranscript | undefined, page: number, pageCount: number,
                                             ready: boolean, enabled: boolean, fetcher: (page: number, signal: AbortSignal) => Promise<T>,
                                             keyForPage: (page: number) => string) {
  const prior = useRef<{ identity: string; page: number } | null>(null);
  const identity = source ? turnReadKey(source, '') : '';
  const fetchRef = useRef(fetcher);
  fetchRef.current = fetcher;
  const keyRef = useRef(keyForPage);
  keyRef.current = keyForPage;
  useEffect(() => {
    if (!identity || !enabled || !ready || pageCount < 2) return;
    const direction = prior.current?.identity === identity && page < prior.current.page ? -1 : 1;
    prior.current = { identity, page };
    let neighbor = page + direction;
    if (neighbor < 0 || neighbor >= pageCount) neighbor = page - direction;
    if (neighbor < 0 || neighbor >= pageCount) return;
    const key = keyRef.current(neighbor);
    const loadPage = fetchRef.current;
    const controller = new AbortController();
    const timer = setTimeout(() => {
      if (!document.hidden && navigator.onLine) {
        void workspaceCache.prefetch(key, signal => loadPage(neighbor, signal), {
          signal: controller.signal, ttl: TURN_TTL, staleTime: TURN_TTL, idleOnly: true,
        });
      }
    }, IDLE_PREFETCH_DELAY);
    return () => {
      clearTimeout(timer);
      // Let the next visible read join this same-key flight before releasing
      // the speculative consumer. Unrelated new reads preempt it immediately.
      queueMicrotask(() => controller.abort());
    };
  }, [identity, page, pageCount, ready, enabled]);
}

async function batches<T>(timestamps: number[], signal: AbortSignal,
                          run: (batch: number[]) => Promise<{ items: T[] }>): Promise<T[]> {
  const items: T[] = [];
  for (let start = 0; start < timestamps.length; start += CHUNK) {
    if (signal.aborted) throw new DOMException('Aborted', 'AbortError');
    const result = await run(timestamps.slice(start, start + CHUNK));
    items.push(...result.items);
  }
  return items;
}

export function useTurnPage(source: PagedTranscript | undefined, page: number) {
  return useTurnRead<TurnPage>(source ? turnReadKey(source, 'page:' + page) : null,
    signal => ApiClient.transcriptPage(source!.id, source!.index.revision, page, signal));
}

export function useTurnPagePrefetch(source: PagedTranscript | undefined, page: number, pageCount: number,
                                    ready: boolean, enabled: boolean) {
  useAdjacentTurnPrefetch(source, page, pageCount, ready, enabled,
    (neighbor, signal) => ApiClient.transcriptPage(source!.id, source!.index.revision, neighbor, signal),
    neighbor => turnReadKey(source!, 'page:' + neighbor));
}

export function useTurnSearch(source: PagedTranscript | undefined, query: string) {
  const term = query.trim() ? query : '';
  return useTurnRead<TurnSearch>(source && term ? turnReadKey(source, 'search:' + JSON.stringify(term.toLowerCase())) : null,
    async signal => {
      const result = await ApiClient.searchTranscriptTurns(source!.id, source!.index.revision, term, signal);
      if (result.revision !== source!.index.revision || signal.aborted) throw new DOMException('Stale transcript response', 'AbortError');
      const { pages, ...counts } = result;
      // Cache the at-most-two matching edge pages separately, not inside each
      // retained search response; explicit next/previous will share that key.
      for (const page of (pages || []).slice(0, 2)) {
        if (page.revision === result.revision && Number.isInteger(page.page) && page.page >= 0
            && page.total === source!.index.segment_count
            && page.page < Math.ceil(page.total / TURN_PAGE_SIZE)
            && page.items.length === Math.min(TURN_PAGE_SIZE, page.total - page.page * TURN_PAGE_SIZE)) {
          workspaceCache.prime(turnReadKey(source!, 'page:' + page.page), page,
            { signal, ttl: TURN_TTL, staleTime: TURN_TTL });
        }
      }
      return counts;
    }, SEARCH_DELAY);
}

export function useTurnLocations(source: PagedTranscript | undefined, times: number[], marker: boolean) {
  return useTurnRead<TurnLocation[]>(source && times.length ? turnReadKey(source, `locate:${marker}:${JSON.stringify(times)}`) : null,
    signal => batches(times, signal, batch => ApiClient.locateTranscriptTurns(source!.id, source!.index.revision, batch, marker, signal)));
}

export function useTurnContexts(source: PagedTranscript | undefined, times: number[]) {
  return useTurnRead<TurnContext[]>(source && times.length ? turnReadKey(source, 'contexts:' + JSON.stringify(times)) : null,
    signal => batches(times, signal, batch => ApiClient.transcriptContexts(source!.id, source!.index.revision, batch, signal)));
}
