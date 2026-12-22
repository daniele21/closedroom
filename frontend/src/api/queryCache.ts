import { QueryClient } from '@tanstack/query-core';

export type CacheEvent = 'updated' | 'invalidated' | 'removed';
export type QueryFetcher<T> = (signal: AbortSignal) => Promise<T>;

export interface QueryReadOptions<T> {
  staleTime?: number;
  ttl?: number;
  force?: boolean;
  signal?: AbortSignal;
  /** Estimated retained bytes, for callers with a cheaper domain-specific estimator. */
  size?: number | ((data: T) => number);
}

export interface QueryCacheLimits {
  maxBytes?: number;
  maxEntries?: number;
  maxEntryBytes?: number;
  maxTranscriptPages?: number;
  now?: () => number;
}

const MiB = 1024 * 1024;
const DEFAULT_STALE_TIME = 30_000;
const DEFAULT_TTL = 5 * 60_000;

// Sequential transcript browsing must not crowd compact workspace projections
// out of the global LRU. Count only immutable turn/paragraph pages, never
// search counts, locations, contexts or descriptors.
const isTranscriptPage = (key: string) => /^turns:[^:]+:[^:]+:(?:paragraphs:)?page:\d+$/.test(key);

interface RetentionEntry {
  bytes: number;
  updatedAt: number;
  lastUsed: number;
  accessOrder: number;
  ttl: number;
  stale: boolean;
}

interface Flight {
  promise: Promise<unknown>;
  consumers: Set<symbol>;
}

interface Speculation {
  key: string;
  controller: AbortController;
  yieldToReads: boolean;
}

interface PrefetchOptions<T> extends QueryReadOptions<T> {
  /** Adjacent-page speculation does not start during another read and yields to foreground work. */
  idleOnly?: boolean;
}

/**
 * Conservative estimate of retained JSON data, not a measurement of JS heap.
 * Walk the data once without serialising it (which would allocate a second
 * large string). Stop as soon as the admission limit has been exceeded.
 * Binary/media data deliberately bypass this store.
 */
export function estimateQueryBytes(data: unknown, limit = Infinity): number {
  const seen = new WeakSet<object>();
  let total = 0;
  const visit = (value: unknown, depth: number): void => {
    if (total > limit) return;
    if (depth > 64) { total = Infinity; return; }
    if (value === null || value === undefined) { total += 8; return; }
    if (typeof value === 'string') { total += 24 + value.length * 2; return; }
    if (typeof value === 'number' || typeof value === 'boolean') { total += 8; return; }
    if (typeof value !== 'object') { total = Infinity; return; }
    if (seen.has(value)) return;
    seen.add(value);
    if (Array.isArray(value)) {
      total += 40 + value.length * 8;
      for (let i = 0; i < value.length && total <= limit; i += 1) visit(value[i], depth + 1);
      return;
    }
    const prototype = Object.getPrototypeOf(value);
    if (prototype !== Object.prototype && prototype !== null) { total = Infinity; return; }
    total += 48;
    for (const key in value) {
      if (!Object.prototype.hasOwnProperty.call(value, key)) continue;
      total += 24 + key.length * 2;
      if (total > limit) break;
      visit((value as Record<string, unknown>)[key], depth + 1);
      if (total > limit) break;
    }
  };
  visit(data, 0);
  return total;
}

function abortError(): DOMException {
  return new DOMException('Request cancelled', 'AbortError');
}

/**
 * QueryClient is the only payload owner. The small retention map holds just
 * byte estimates, access/freshness timestamps and inactive expiry metadata.
 * View subscriptions pin entries without creating per-page payload stores.
 *
 * Freshness and retention are separate: stale data may render immediately
 * while a read revalidates it; inactive eviction never removes a mounted
 * view's retained entry. A result that cannot fit is returned to its caller
 * but is not retained by the cache.
 */
export class WorkspaceQueryCache {
  private readonly client = new QueryClient({
    defaultOptions: { queries: {
      retry: false,
      gcTime: Infinity,
      staleTime: 0,
      networkMode: 'always',
      // Read models are immutable snapshots. Keep the existing reference
      // rather than recursively copying a potentially large JSON response.
      structuralSharing: false,
    } },
  });

  private readonly entries = new Map<string, RetentionEntry>();
  private readonly flights = new Map<string, Flight>();
  private readonly listeners = new Map<string, Set<(event: CacheEvent) => void>>();
  private readonly now: () => number;
  private readonly maxBytes: number;
  private readonly maxEntries: number;
  private readonly maxEntryBytes: number;
  private readonly maxTranscriptPages: number;
  private retainedBytes = 0;
  private accessOrder = 0;
  private scopeVersion = 0;
  private hits = 0;
  private misses = 0;
  private evictions = 0;
  private bypasses = 0;
  private blocked = false;
  private speculation?: Speculation;
  private expiryTimer?: ReturnType<typeof setTimeout>;

  constructor(limits: QueryCacheLimits = {}) {
    this.maxBytes = limits.maxBytes ?? 24 * MiB;
    this.maxEntries = limits.maxEntries ?? 160;
    this.maxEntryBytes = limits.maxEntryBytes ?? MiB;
    this.maxTranscriptPages = limits.maxTranscriptPages ?? 32;
    this.now = limits.now ?? Date.now;
  }

  private isPinned(key: string): boolean {
    return Boolean(this.listeners.get(key)?.size);
  }

  private publish(key: string, event: CacheEvent): void {
    // A listener can unsubscribe or trigger a new read during invalidation.
    for (const callback of [...(this.listeners.get(key) ?? [])]) {
      try { callback(event); } catch { /* A view cannot break the cache lifecycle. */ }
    }
  }

  private deleteEntry(key: string, event?: CacheEvent): void {
    const entry = this.entries.get(key);
    if (entry) {
      this.retainedBytes -= entry.bytes;
      this.entries.delete(key);
    }
    this.client.removeQueries({ queryKey: [key], exact: true });
    if (event) this.publish(key, event);
  }

  private touch(entry: RetentionEntry): void {
    entry.lastUsed = this.now();
    entry.accessOrder = ++this.accessOrder;
  }

  private pruneExpired(): void {
    const now = this.now();
    for (const [key, entry] of this.entries) {
      if (!this.isPinned(key) && !this.flights.has(key) && now - entry.lastUsed >= entry.ttl) {
        this.deleteEntry(key, 'removed');
        this.evictions += 1;
      }
    }
  }

  /** One expiry wakeup for inactive entries; never one timer per query. */
  private scheduleExpiry(): void {
    if (this.expiryTimer !== undefined) clearTimeout(this.expiryTimer);
    this.expiryTimer = undefined;
    let next = Infinity;
    const now = this.now();
    for (const [key, entry] of this.entries) {
      if (!this.isPinned(key) && !this.flights.has(key)) next = Math.min(next, entry.lastUsed + entry.ttl);
    }
    if (Number.isFinite(next)) {
      this.expiryTimer = setTimeout(() => {
        this.expiryTimer = undefined;
        this.pruneExpired();
        this.scheduleExpiry();
      }, Math.min(2_147_483_647, Math.max(1, next - now)));
      // Native browser timers return numbers; deterministic Node tests do not
      // need to keep their process alive only to evict a future cache entry.
      (this.expiryTimer as unknown as { unref?: () => void }).unref?.();
    }
  }

  private get budget(): number {
    return this.blocked ? Math.floor(this.maxBytes / 2) : this.maxBytes;
  }

  /** Retain active entries; evict inactive entries oldest-first by access. */
  private makeRoom(bytes: number, entryCount: number, except?: string): boolean {
    this.pruneExpired();
    const candidates = [...this.entries.entries()]
      .filter(([key]) => key !== except && !this.isPinned(key) && !this.flights.has(key))
      .sort((a, b) => a[1].accessOrder - b[1].accessOrder);
    // If protected entries already leave insufficient space, do not discard
    // unrelated useful results for an incoming entry that cannot be admitted.
    if (entryCount > 0) {
      const protectedBytes = this.retainedBytes - candidates.reduce((sum, [, entry]) => sum + entry.bytes, 0);
      if (protectedBytes + bytes > this.budget ||
          this.entries.size - candidates.length + entryCount > this.maxEntries) return false;
      if (except && isTranscriptPage(except)) {
        const pageCount = [...this.entries.keys()].filter(isTranscriptPage).length;
        const pageCandidates = candidates.filter(([key]) => isTranscriptPage(key));
        const required = Math.max(0, pageCount + entryCount - this.maxTranscriptPages);
        // If all page slots are protected, deliver the result without retention
        // rather than evicting other views or any active page/flight.
        if (required > pageCandidates.length) return false;
        // Satisfy the local page limit first; only then apply the global budget.
        for (const [key] of pageCandidates.slice(0, required)) {
          this.deleteEntry(key, 'removed');
          this.evictions += 1;
        }
      }
    }
    for (const [key] of candidates) {
      if (this.retainedBytes + bytes <= this.budget && this.entries.size + entryCount <= this.maxEntries) break;
      if (!this.entries.has(key)) continue; // already removed for the local limit
      this.deleteEntry(key, 'removed');
      this.evictions += 1;
    }
    return this.retainedBytes + bytes <= this.budget && this.entries.size + entryCount <= this.maxEntries;
  }

  peek<T>(key: string): T | undefined {
    this.pruneExpired();
    const entry = this.entries.get(key);
    if (!entry) return undefined;
    this.touch(entry);
    this.scheduleExpiry();
    return this.client.getQueryData<T>([key]);
  }

  isFresh(key: string, staleTime = DEFAULT_STALE_TIME): boolean {
    this.pruneExpired();
    const entry = this.entries.get(key);
    return Boolean(entry && !entry.stale && this.now() - entry.updatedAt < staleTime);
  }

  subscribe(key: string, callback: (event: CacheEvent) => void): () => void {
    // Expired inactive data must not be made eligible merely by mounting.
    this.pruneExpired();
    let callbacks = this.listeners.get(key);
    if (!callbacks) {
      callbacks = new Set();
      this.listeners.set(key, callbacks);
    }
    callbacks.add(callback);
    const entry = this.entries.get(key);
    if (entry) this.touch(entry);
    this.scheduleExpiry();
    return () => {
      const current = this.listeners.get(key);
      if (!current) return;
      current.delete(callback);
      if (!current.size) {
        this.listeners.delete(key);
        const retained = this.entries.get(key);
        if (retained) this.touch(retained);
        this.makeRoom(0, 0);
      }
      this.scheduleExpiry();
    };
  }

  private cancelFlight(key: string): void {
    const flight = this.flights.get(key);
    if (!flight) return;
    this.flights.delete(key);
    // TanStack owns the underlying AbortSignal and prevents a late response
    // from becoming canonical even if a transport ignores cancellation.
    void this.client.cancelQueries({ queryKey: [key], exact: true });
    if (!this.entries.has(key)) this.client.removeQueries({ queryKey: [key], exact: true });
  }

  private join<T>(key: string, flight: Flight, signal?: AbortSignal): Promise<T> {
    if (signal?.aborted) return Promise.reject(abortError());
    const token = Symbol();
    flight.consumers.add(token);
    return new Promise<T>((resolve, reject) => {
      let finished = false;
      const finish = (): void => {
        if (finished) return;
        finished = true;
        signal?.removeEventListener('abort', onAbort);
        flight.consumers.delete(token);
      };
      const onAbort = (): void => {
        finish();
        reject(abortError());
        // Cancellation is per consumer. A hover request and a visible page
        // may share the same in-flight query without cancelling each other.
        if (this.flights.get(key) === flight && !flight.consumers.size) {
          this.cancelFlight(key);
          this.scheduleExpiry();
        }
      };
      signal?.addEventListener('abort', onAbort, { once: true });
      // Guard the race between the first aborted check and listener setup.
      if (signal?.aborted) { onAbort(); return; }
      void flight.promise.then(
        data => { if (!finished) { finish(); resolve(data as T); } },
        error => { if (!finished) { finish(); reject(error); } },
      );
    });
  }

  /**
   * Admit an immutable sibling projection from an already successful response.
   * Never replace an active flight or fresh entry, and never write after the
   * originating request was cancelled. No separate cache or network call.
   */
  prime<T>(key: string, data: T, options: { signal: AbortSignal; staleTime?: number; ttl?: number }): boolean {
    if (options.signal.aborted || this.flights.has(key) || this.isFresh(key, options.staleTime)) return false;
    const bytes = estimateQueryBytes(data, this.maxEntryBytes);
    if (!Number.isFinite(bytes) || bytes > this.maxEntryBytes) return false;
    if (this.entries.has(key)) this.deleteEntry(key);
    if (!this.makeRoom(bytes, 1, key)) return false;
    this.client.setQueryData<T>([key], data);
    const now = this.now();
    this.entries.set(key, { bytes, updatedAt: now, lastUsed: now, accessOrder: ++this.accessOrder,
      ttl: Math.max(1, options.ttl ?? DEFAULT_TTL), stale: false });
    this.retainedBytes += bytes;
    this.publish(key, 'updated');
    this.scheduleExpiry();
    return true;
  }

  read<T>(key: string, fetcher: QueryFetcher<T>, options: QueryReadOptions<T> = {}): Promise<T> {
    if (options.signal?.aborted) return Promise.reject(abortError());
    if (!options.force && this.isFresh(key, options.staleTime)) {
      const cached = this.peek<T>(key);
      if (cached !== undefined) {
        this.hits += 1;
        const entry = this.entries.get(key);
        const scopeVersion = this.scopeVersion;
        return Promise.resolve().then(() => {
          if (options.signal?.aborted || entry?.stale || this.scopeVersion !== scopeVersion) throw abortError();
          return cached;
        });
      }
    }
    const running = this.flights.get(key);
    if (running) { this.hits += 1; return this.join<T>(key, running, options.signal); }
    // A visible request for this page joins its speculative flight above.
    // Unrelated visible work preempts adjacent-page speculation.
    if (this.speculation?.yieldToReads && this.speculation.key !== key) this.cancelPrefetch();
    this.misses += 1;
    const flight: Flight = { consumers: new Set(), promise: Promise.resolve(undefined) };
    this.flights.set(key, flight);
    flight.promise = this.client.fetchQuery<T>({
      queryKey: [key], queryFn: ({ signal }) => fetcher(signal), staleTime: 0,
    }).then(data => {
      if (this.flights.get(key) !== flight) throw abortError();
      const old = this.entries.get(key);
      if (old) { this.retainedBytes -= old.bytes; this.entries.delete(key); }
      let bytes: number;
      try {
        bytes = typeof options.size === 'function' ? options.size(data)
          : options.size ?? estimateQueryBytes(data, this.maxEntryBytes);
      } catch {
        // A faulty optional estimate must not break successful data loading.
        bytes = Infinity;
      }
      if (Number.isFinite(bytes) && bytes >= 0 && bytes <= this.maxEntryBytes && this.makeRoom(bytes, 1, key)) {
        const now = this.now();
        this.entries.set(key, { bytes, updatedAt: now, lastUsed: now, accessOrder: ++this.accessOrder,
          ttl: Math.max(1, options.ttl ?? DEFAULT_TTL), stale: false });
        this.retainedBytes += bytes;
        this.publish(key, 'updated');
      } else {
        this.bypasses += 1;
        this.deleteEntry(key);
      }
      // A subscriber may synchronously invalidate or clear from its update
      // callback. Do not let the now-obsolete flight publish to its consumers.
      if (this.flights.get(key) !== flight) throw abortError();
      this.flights.delete(key);
      this.scheduleExpiry();
      return data;
    }, (error: unknown) => {
      // Map TanStack cancellation to the same contract as AbortSignal.
      if (this.flights.get(key) !== flight) throw abortError();
      this.flights.delete(key);
      if (!this.entries.has(key)) this.client.removeQueries({ queryKey: [key], exact: true });
      this.scheduleExpiry();
      if (!flight.consumers.size) throw abortError();
      throw error;
    });
    // A caller can cancel before transport settles; avoid unhandled rejection.
    void flight.promise.catch(() => {});
    return this.join<T>(key, flight, options.signal);
  }

  prefetch<T>(key: string, fetcher: QueryFetcher<T>, options: PrefetchOptions<T> = {}): Promise<T | undefined> {
    if (this.blocked || options.signal?.aborted) return Promise.resolve(undefined);
    if (this.isFresh(key, options.staleTime)) return Promise.resolve(this.peek<T>(key));
    if (this.speculation || this.flights.has(key) || (options.idleOnly && this.flights.size > 0)) return Promise.resolve(undefined);
    const speculative = { key, controller: new AbortController(), yieldToReads: Boolean(options.idleOnly) };
    this.speculation = speculative;
    const cancel = (): void => speculative.controller.abort();
    options.signal?.addEventListener('abort', cancel, { once: true });
    if (options.signal?.aborted) cancel();
    return this.read(key, fetcher, { ...options, signal: speculative.controller.signal })
      .catch(() => undefined)
      .finally(() => {
        options.signal?.removeEventListener('abort', cancel);
        if (this.speculation === speculative) this.speculation = undefined;
      });
  }

  cancelPrefetch(): void {
    this.speculation?.controller.abort();
    this.speculation = undefined;
  }

  setPrefetchBlocked(blocked: boolean): void {
    if (this.blocked === blocked) return;
    this.blocked = blocked;
    if (blocked) {
      this.cancelPrefetch();
      this.makeRoom(0, 0);
      this.scheduleExpiry();
    }
  }

  invalidate(match: string | ((key: string) => boolean), options: { drop?: boolean } = {}): void {
    const predicate = typeof match === 'string' ? (key: string) => key.startsWith(match) : match;
    const keys = new Set([...this.entries.keys(), ...this.flights.keys(), ...this.listeners.keys()]);
    const affected = [...keys].filter(predicate);
    for (const key of affected) {
      this.cancelFlight(key);
      const entry = this.entries.get(key);
      if (entry) entry.stale = true;
      if (options.drop) this.deleteEntry(key);
    }
    // Complete invalidation before listeners can enqueue a replacement read.
    affected.forEach(key => this.publish(key, 'invalidated'));
    this.scheduleExpiry();
  }

  clear(): void {
    this.scopeVersion += 1;
    this.cancelPrefetch();
    if (this.expiryTimer !== undefined) clearTimeout(this.expiryTimer);
    this.expiryTimer = undefined;
    const keys = new Set([...this.entries.keys(), ...this.flights.keys(), ...this.listeners.keys()]);
    for (const key of this.flights.keys()) this.cancelFlight(key);
    this.entries.clear();
    this.retainedBytes = 0;
    this.client.clear();
    keys.forEach(key => this.publish(key, 'removed'));
  }

  stats() {
    this.pruneExpired();
    this.scheduleExpiry();
    return {
      entries: this.entries.size,
      transcriptPages: [...this.entries.keys()].filter(isTranscriptPage).length,
      maxTranscriptPages: this.maxTranscriptPages,
      bytes: this.retainedBytes,
      pinnedEntries: [...this.entries.keys()].filter(key => this.isPinned(key)).length,
      inFlight: this.flights.size,
      prefetchInFlight: Boolean(this.speculation),
      prefetchBlocked: this.blocked,
      maxBytes: this.maxBytes,
      effectiveBudget: this.budget,
      hits: this.hits, misses: this.misses, evictions: this.evictions, bypasses: this.bypasses,
    };
  }
}

export const workspaceCache = new WorkspaceQueryCache();
