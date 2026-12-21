import { useEffect, useRef, useState } from 'react';
import { ApiClient, type TranscriptTurnIndex, type TurnContext, type TurnLocation, type TurnPage, type TurnSearch } from '../../api/apiClient';
import { workspaceCache } from '../../api/queryCache';

export type PagedTranscript = { id: string; index: TranscriptTurnIndex };
const CHUNK = 256;
const readKey = (source: PagedTranscript, suffix: string) =>
  `turns:${encodeURIComponent(source.id)}:${source.index.revision}:${suffix}`;

type Snapshot<T> = { key: string | null; data?: T; error?: string; loading: boolean };

/** Observe only the selected, immutable revision/query. Never append old pages. */
function useTurnRead<T>(key: string | null, fetcher: (signal: AbortSignal) => Promise<T>, delay = 0) {
  const fetchRef = useRef(fetcher);
  fetchRef.current = fetcher;
  const [retry, setRetry] = useState(0);
  const [snapshot, setSnapshot] = useState<Snapshot<T>>({ key: null, loading: false });
  const fallback = (): Snapshot<T> => {
    const data = key ? workspaceCache.peek<T>(key) : undefined;
    return { key, data, loading: key !== null && data === undefined };
  };
  useEffect(() => {
    if (!key) { setSnapshot({ key: null, loading: false }); return; }
    const controller = new AbortController();
    const previous = workspaceCache.peek<T>(key);
    setSnapshot({ key, data: previous, loading: previous === undefined });
    const queryFetcher = fetchRef.current;
    const run = () => {
      void workspaceCache.read(key, queryFetcher, { signal: controller.signal, ttl: 120_000 })
        .then(data => { if (!controller.signal.aborted) setSnapshot({ key, data, loading: false }); })
        .catch(error => { if (!controller.signal.aborted) setSnapshot({ key, error: String(error), loading: false }); });
    };
    const timer = delay && previous === undefined ? window.setTimeout(run, delay) : undefined;
    if (timer === undefined) run();
    return () => { if (timer !== undefined) window.clearTimeout(timer); controller.abort(); };
  }, [key, retry, delay]);
  return { ...(snapshot.key === key ? snapshot : fallback()), retry: () => setRetry(value => value + 1) };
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
  return useTurnRead<TurnPage>(source ? readKey(source, 'page:' + page) : null,
    signal => ApiClient.transcriptPage(source!.id, source!.index.revision, page, signal));
}

export function useTurnSearch(source: PagedTranscript | undefined, query: string) {
  const term = query.trim() ? query : '';
  return useTurnRead<TurnSearch>(source && term ? readKey(source, 'search:' + JSON.stringify(term)) : null,
    signal => ApiClient.searchTranscriptTurns(source!.id, source!.index.revision, term, signal), 120);
}

export function useTurnLocations(source: PagedTranscript | undefined, times: number[], marker: boolean) {
  return useTurnRead<TurnLocation[]>(source && times.length ? readKey(source, `locate:${marker}:${JSON.stringify(times)}`) : null,
    signal => batches(times, signal, batch => ApiClient.locateTranscriptTurns(source!.id, source!.index.revision, batch, marker, signal)));
}

export function useTurnContexts(source: PagedTranscript | undefined, times: number[]) {
  return useTurnRead<TurnContext[]>(source && times.length ? readKey(source, 'contexts:' + JSON.stringify(times)) : null,
    signal => batches(times, signal, batch => ApiClient.transcriptContexts(source!.id, source!.index.revision, batch, signal)));
}
