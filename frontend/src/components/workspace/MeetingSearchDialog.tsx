import { useMeetingListReturn } from '../../hooks/useMeetingListReturn';
import { useEffect, useRef, useState } from 'react';
import { ChevronRight, LoaderCircle, Search, X } from 'lucide-react';

import type { Meeting } from '../../api/apiClient';
import { peekMeetingArchive, searchMeetingArchive, type MeetingArchiveSummary } from '../../api/meetingSearchApi';
import { meetingTitle } from '../../utils/meetingInsights';
import { Button } from '../ui/Button';
import { Dialog, DialogBody, DialogContent, DialogHeader } from '../ui/Dialog';

const PAGE_SIZE = 25;
const QUERY_STORAGE_KEY = 'closedroom.meeting-search.query';
const VIEW_STORAGE_KEY = 'closedroom.meeting-search.view';

interface MeetingSearchDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onOpenMeeting: (id: string) => void;
  lang: string;
  initialView?: 'active' | 'archived';
  demoMeetings?: Meeting[];
}


type MeetingArchiveExplorerProps = Pick<
  MeetingSearchDialogProps,
  'open' | 'onOpenMeeting' | 'lang' | 'initialView' | 'demoMeetings'
> & { onOpenChange?: (open: boolean) => void; fullPage?: boolean };

/** Cmd+K remains a quick-search modal; the library page reuses the exact same local query owner. */
export function MeetingSearchDialog(props: MeetingSearchDialogProps) {
  const { open, onOpenChange, lang } = props;
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent size="lg" dataTour="dashboard-search-dialog-content" className="max-h-[78vh]">
        <DialogHeader
          title={lang === 'it' ? 'Cerca in tutti i meeting' : 'Search all meetings'}
          description={lang === 'it'
            ? 'Un’unica libreria per tutti i periodi. La ricerca resta locale sul Mac.'
            : 'One library across all dates. Search stays local on your Mac.'}
        />
        <MeetingArchiveExplorer {...props} />
      </DialogContent>
    </Dialog>
  );
}

/** One bounded, abortable paged search surface shared by modal and full-page library. */
export function MeetingArchiveExplorer({
  open,
  onOpenChange,
  onOpenMeeting,
  lang,
  initialView,
  demoMeetings,
  fullPage = false,
}: MeetingArchiveExplorerProps) {
  const [query, setQuery] = useState(() => sessionStorage.getItem(QUERY_STORAGE_KEY) || '');
  const [showArchived, setShowArchived] = useState(() => initialView ? initialView === 'archived' : sessionStorage.getItem(VIEW_STORAGE_KEY) === 'archived');
  const cached = !demoMeetings && open ? peekMeetingArchive(query, 1, PAGE_SIZE, showArchived) : undefined;
  const [items, setItems] = useState<MeetingArchiveSummary[]>(() => cached?.items || []);
  const [total, setTotal] = useState(() => cached?.total || 0);
  const [page, setPage] = useState(1);
  const [hasMore, setHasMore] = useState(() => Boolean(cached?.has_more));
  const [loading, setLoading] = useState(false);
  const [returnReady, setReturnReady] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [loadMoreError, setLoadMoreError] = useState<string | null>(null);
  const [retryKey, setRetryKey] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const surface = fullPage ? 'library' : 'quick';
  const { remember, cancelReturn, returnPage } = useMeetingListReturn(surface, items.map(item => item.id), open && !loading && returnReady, Boolean(demoMeetings));
  const restoreThrough = useRef(returnPage);
  const changeFilter = () => {
    // Typing or changing scope while pages reload must not steal focus back.
    restoreThrough.current = 1;
    cancelReturn();
  };
  const generationRef = useRef(0);
  const previousQueryRef = useRef(query);
  const previousRetryRef = useRef(retryKey);
  const loadMoreController = useRef<AbortController | null>(null);

  useEffect(() => {
    if (open && initialView) setShowArchived(initialView === 'archived');
  }, [open, initialView]);

  useEffect(() => {
    sessionStorage.setItem(QUERY_STORAGE_KEY, query);
  }, [query]);

  useEffect(() => {
    if (open) sessionStorage.setItem(VIEW_STORAGE_KEY, showArchived ? 'archived' : 'active');
  }, [open, showArchived]);

  useEffect(() => {
    setReturnReady(false);
    if (!open) return;
    const generation = ++generationRef.current;
    const controller = new AbortController();
    const force = previousRetryRef.current !== retryKey;
    previousRetryRef.current = retryKey;
    const cachedFirstPage = !demoMeetings && !force && restoreThrough.current === 1
      ? peekMeetingArchive(query, 1, PAGE_SIZE, showArchived)
      : undefined;
    if (cachedFirstPage) {
      setItems(cachedFirstPage.items);
      setTotal(cachedFirstPage.total);
      setPage(cachedFirstPage.page);
      setHasMore(cachedFirstPage.has_more);
    }
    setLoading(!cachedFirstPage);
    setLoadingMore(false);
    setError(null);
    setLoadMoreError(null);
    // Debounce only typing, never the first archive load or a view/filter switch.
    // Generation and AbortController still discard superseded local queries.
    const queryChanged = previousQueryRef.current !== query;
    previousQueryRef.current = query;
    const timer = window.setTimeout(async () => {
      try {
        if (demoMeetings) {
          const needle = query.trim().toLocaleLowerCase(lang);
          const source = demoMeetings.filter((meeting) => Boolean(meeting.recording.archived_at) === showArchived);
          const filtered = needle
            ? source.filter((meeting) =>
                [meetingTitle(meeting), meeting.project_name, meeting.transcription?.text || '']
                  .join(' ')
                  .toLocaleLowerCase(lang)
                  .includes(needle),
              )
            : source;
          if (generation !== generationRef.current) return;
          const restoredPage = Math.max(1, Math.min(restoreThrough.current, Math.ceil(filtered.length / PAGE_SIZE)));
          restoreThrough.current = 1;
          setItems(filtered.slice(0, restoredPage * PAGE_SIZE));
          setTotal(filtered.length);
          setPage(restoredPage);
          setHasMore(filtered.length > restoredPage * PAGE_SIZE);
          setReturnReady(true);
          return;
        }

        let response = await searchMeetingArchive(query, 1, PAGE_SIZE, controller.signal, showArchived, force);
        if (generation !== generationRef.current) return;
        // Replay only the previously opened pages, respecting cancellation and a shrinking archive.
        const restored = new Map(response.items.map(item => [item.id, item]));
        for (let next = 2; next <= restoreThrough.current && response.has_more; next++) {
          try {
            response = await searchMeetingArchive(query, next, PAGE_SIZE, controller.signal, showArchived);
          } catch (err) {
            if (controller.signal.aborted || generation !== generationRef.current) return;
            setLoadMoreError(err instanceof Error ? err.message : String(err));
            break;
          }
          if (generation !== generationRef.current) return;
          for (const item of response.items) restored.set(item.id, item);
        }
        restoreThrough.current = 1;
        setItems([...restored.values()]);
        setTotal(response.total);
        setPage(response.page);
        setHasMore(response.has_more);
        // A cached first page can render before restored pages are replayed.
        // Only consume the focus anchor after this exact archive query completes.
        setReturnReady(true);
      } catch (err) {
        if (controller.signal.aborted || generation !== generationRef.current) return;
        setItems([]);
        setTotal(0);
        setHasMore(false);
        setError(err instanceof Error ? err.message : String(err));
      } finally {
        if (generation === generationRef.current) setLoading(false);
      }
    }, queryChanged ? 180 : 0);

    return () => {
      ++generationRef.current;
      window.clearTimeout(timer);
      controller.abort();
      loadMoreController.current?.abort();
      loadMoreController.current = null;
    };
  }, [open, query, demoMeetings, lang, showArchived, retryKey]);

  const loadMore = async () => {
    if (loadingMore || !hasMore) return;
    if (demoMeetings) {
      const needle = query.trim().toLocaleLowerCase(lang);
      const source = demoMeetings.filter((meeting) => Boolean(meeting.recording.archived_at) === showArchived);
      const filtered = needle
        ? source.filter((meeting) =>
            [meetingTitle(meeting), meeting.project_name, meeting.transcription?.text || '']
              .join(' ')
              .toLocaleLowerCase(lang)
              .includes(needle),
          )
        : source;
      const nextPage = page + 1;
      setItems(filtered.slice(0, nextPage * PAGE_SIZE));
      setPage(nextPage);
      setHasMore(filtered.length > nextPage * PAGE_SIZE);
      return;
    }

    const generation = generationRef.current;
    const controller = new AbortController();
    loadMoreController.current?.abort();
    loadMoreController.current = controller;
    setLoadingMore(true);
    setLoadMoreError(null);
    try {
      const response = await searchMeetingArchive(query, page + 1, PAGE_SIZE, controller.signal, showArchived);
      if (generation !== generationRef.current) return;
      setItems((current) => {
        const known = new Set(current.map((meeting) => meeting.id));
        return [...current, ...response.items.filter((meeting) => !known.has(meeting.id))];
      });
      setTotal(response.total);
      setPage(response.page);
      setHasMore(response.has_more);
    } catch (err) {
      if (!controller.signal.aborted && generation === generationRef.current) {
        setLoadMoreError(err instanceof Error ? err.message : String(err));
      }
    } finally {
      if (loadMoreController.current === controller) loadMoreController.current = null;
      if (generation === generationRef.current) setLoadingMore(false);
    }
  };

  return (
    <section className="flex min-h-0 flex-col" data-meeting-library-explorer="true">
        <div className="flex gap-2 border-b border-border-subtle px-4 py-2" role="group" aria-label={lang === 'it' ? 'Libreria meeting' : 'Meeting library'}>
          <button
            type="button"
            onClick={() => { if (showArchived) changeFilter(); setShowArchived(false); }}
            aria-pressed={!showArchived}
            className={`rounded-lg px-3 py-1.5 text-xs font-semibold ${!showArchived ? 'bg-bg-hover text-text-primary' : 'text-text-muted hover:text-text-primary'}`}
          >
            {lang === 'it' ? 'Attivi' : 'Active'}
          </button>
          <button
            type="button"
            onClick={() => { if (!showArchived) changeFilter(); setShowArchived(true); }}
            aria-pressed={showArchived}
            data-archived-meetings="true"
            className={`rounded-lg px-3 py-1.5 text-xs font-semibold ${showArchived ? 'bg-bg-hover text-text-primary' : 'text-text-muted hover:text-text-primary'}`}
          >
            {lang === 'it' ? 'Archiviati' : 'Archived'}
          </button>
        </div>
        <div className="flex items-center gap-3 border-b border-border-subtle bg-bg-elevated px-4 py-3 pr-12">
          <Search className="h-5 w-5 shrink-0 text-text-muted" aria-hidden="true" />
          <label htmlFor="dashboard-meeting-search" className="sr-only">
            {lang === 'it' ? 'Cerca meeting' : 'Search meetings'}
          </label>
          <input
            id="dashboard-meeting-search"
            autoFocus={!fullPage}
            type="search"
            value={query}
            onChange={(event) => { changeFilter(); setQuery(event.target.value); }}
            placeholder={lang === 'it' ? 'Cerca meeting…' : 'Search meetings…'}
            className="w-full bg-transparent text-base text-text-primary outline-none placeholder:text-text-muted"
          />
          {query && (
            <button
              type="button"
              onClick={() => { changeFilter(); setQuery(''); }}
              aria-label={lang === 'it' ? 'Azzera ricerca' : 'Clear search'}
              className="rounded-lg p-1.5 text-text-muted transition-colors hover:bg-bg-hover hover:text-text-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-border-focus"
            >
              <X className="h-4 w-4" aria-hidden="true" />
            </button>
          )}
        </div>
        <DialogBody noScroll className={fullPage ? 'max-h-[min(70vh,760px)] min-h-[240px] overflow-y-auto p-2' : 'max-h-[58vh] overflow-y-auto p-2'}>
          <div aria-live="polite" className="sr-only">
            {loading
              ? (lang === 'it' ? 'Ricerca in corso' : 'Searching')
              : `${total} ${lang === 'it' ? 'risultati' : 'results'}`}
          </div>

          {loading ? (
            <div className="flex items-center justify-center gap-2 py-10 text-sm text-text-muted">
              <LoaderCircle className="h-4 w-4 animate-spin" aria-hidden="true" />
              {lang === 'it' ? 'Ricerca nell’archivio locale…' : 'Searching the local archive…'}
            </div>
          ) : error ? (
            <div className="mx-2 my-4 rounded-xl border border-danger/30 bg-danger/5 p-4 text-sm text-text-secondary">
              <p className="font-semibold text-text-primary">
                {lang === 'it' ? 'Ricerca non disponibile' : 'Search unavailable'}
              </p>
              <p className="mt-1 text-xs text-text-muted">{error}</p>
              <Button variant="secondary" size="sm" onClick={() => setRetryKey((previous) => previous + 1)} className="mt-3">
                {lang === 'it' ? 'Riprova ricerca' : 'Retry search'}
              </Button>
            </div>
          ) : items.length === 0 ? (
            <div className="py-8 text-center text-sm text-text-muted">
              {lang === 'it' ? 'Nessun meeting trovato' : 'No meetings found'}
            </div>
          ) : (
            <div className="flex flex-col gap-1.5">
              <div className="px-3 py-1.5 text-xs font-semibold uppercase text-text-muted">
                {lang === 'it' ? 'Risultati' : 'Results'} ({total})
              </div>
              {items.map((meeting) => (
                <button
                  key={meeting.id}
                  data-return-row={surface}
                  type="button"
                  onClick={() => {
                    remember(meeting.id, page);
                    onOpenMeeting(meeting.id);
                    onOpenChange?.(false);
                  }}
                  className="group flex w-full items-center justify-between rounded-xl border border-transparent p-3 text-left transition-colors hover:border-border-focus hover:bg-bg-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-border-focus"
                >
                  <div className="min-w-0 flex-1">
                    <div className="truncate text-sm font-semibold text-text-primary transition-colors group-hover:text-accent">
                      {meetingTitle(meeting)}
                    </div>
                    <div className="mt-0.5 truncate text-xs text-text-muted">
                      {meeting.project_name || (lang === 'it' ? 'Nessun progetto' : 'No project')}
                    </div>
                  </div>
                  <div className="ml-4 flex shrink-0 items-center gap-2 text-xs text-text-muted">
                    <span>{new Date(meeting.created_at).toLocaleDateString(lang)}</span>
                    <ChevronRight className="h-4 w-4" aria-hidden="true" />
                  </div>
                </button>
              ))}
              {loadMoreError && (
                <p role="alert" className="mx-3 rounded-lg border border-danger/30 p-3 text-xs text-danger">
                  {lang === 'it' ? 'Impossibile caricare altri meeting' : 'Could not load more meetings'}: {loadMoreError}
                </p>
              )}
              {hasMore && (
                <div className="flex justify-center p-3">
                  <Button variant="secondary" onClick={loadMore} disabled={loadingMore}>
                    {loadingMore && <LoaderCircle className="h-4 w-4 animate-spin" aria-hidden="true" />}
                    {lang === 'it' ? 'Mostra altri' : 'Load more'}
                  </Button>
                </div>
              )}
            </div>
          )}
        </DialogBody>
    </section>
  );
}
