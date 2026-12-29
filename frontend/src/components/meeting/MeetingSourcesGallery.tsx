import { useMemo, useState } from 'react';
import { Bookmark, ChevronDown, Images, Loader2 } from 'lucide-react';
import type { RecordingNote, RecordingScreenshot } from '../../api/apiClient';
import type { VisualManualScreenshotGroup } from '../../api/visualIntelligence';
import { Badge } from '../ui/Badge';
import { Button } from '../ui/Button';
import { cn } from '../../utils/cn';

type SourceContext = { excerpt: string; speakers: string[] };
type SourceVisual = { contentType: string | null; title: string | null };

interface MeetingSourcesGalleryProps {
  lang: string;
  notes: RecordingNote[];
  notesState: string;
  transcriptReady: boolean;
  screenshotsState: string;
  savedScreenshotCount: number;
  showAllScreenshots: boolean;
  canExpandScreenshots: boolean;
  hiddenScreenshotCount: number;
  visibleKeyMoments: Array<{shot: RecordingScreenshot; group: VisualManualScreenshotGroup | null}>;
  keyMomentContexts: ReadonlyMap<string, SourceContext>;
  getVisualContext: (shot: RecordingScreenshot) => SourceVisual | null;
  screenshotTimestampLabel: (time: number) => string;
  onOpenScreenshot: (shot: RecordingScreenshot) => void;
  onSeek: (time: number, noteId: string) => void;
  onReloadScreenshots: () => void;
  onToggleShowAll: () => void;
}

// Presentational projection of the canonical Meeting's existing local notes/screenshots.
// Never fetches media, changes persistence, infers visual evidence or owns playback.
export function MeetingSourcesGallery({
  lang, notes, notesState, transcriptReady, screenshotsState, savedScreenshotCount, showAllScreenshots,
  canExpandScreenshots, hiddenScreenshotCount, visibleKeyMoments,
  keyMomentContexts, getVisualContext, screenshotTimestampLabel,
  onOpenScreenshot, onSeek, onToggleShowAll, onReloadScreenshots,
}: MeetingSourcesGalleryProps) {
  const loadScreenshots = onReloadScreenshots;
  const [filter, setFilter] = useState<'all' | 'notes' | 'screenshots'>('all');
  const hasImages = screenshotsState === 'ready' && savedScreenshotCount > 0;
  const [expanded, setExpanded] = useState(false);
  const loaded = notesState === 'ready' && screenshotsState === 'ready';
  const compact = loaded && !expanded && !showAllScreenshots;
  const canFilter = hasImages && notes.length > 0;
  const notesPending = notesState === 'idle' || notesState === 'loading';
  const active = canFilter ? filter : 'all';
  const filters = [
    ['all', lang === 'it' ? 'Tutte' : 'All', notes.length + savedScreenshotCount],
    ['notes', lang === 'it' ? 'Note' : 'Notes', notes.length],
    ['screenshots', lang === 'it' ? 'Screenshot' : 'Screenshots', savedScreenshotCount],
  ] as const;
  const timeline = useMemo(() => {
    const noteItems = active === 'screenshots' ? [] : notes.map(note => ({ time: note.timestamp, note }));
    const images = !hasImages || active === 'notes' ? [] : visibleKeyMoments.map(moment => ({
      time: moment.group?.start ?? moment.shot.timestamp, moment,
    }));
    return [...noteItems, ...images].sort((a, b) => a.time - b.time);
  }, [active, hasImages, notes, visibleKeyMoments]);
  const renderNote = (note: RecordingNote) => (
    <button
      key={`note-${note.note_id}`}
      type="button"
      onClick={() => onSeek(note.timestamp, note.note_id)}
      className={cn(
        'flex gap-2 rounded-lg px-3 py-2 text-left text-xs hover:underline focus-visible:ring-2 focus-visible:ring-border-focus',
        compact ? 'max-w-60 shrink-0 bg-[var(--cr-source-bg)] text-[color:var(--cr-source)]' : 'w-full border border-border-subtle bg-bg-surface text-text-secondary',
      )}
      aria-label={`${lang === 'it' ? 'Vai alla nota' : 'Seek note'} ${screenshotTimestampLabel(note.timestamp)}`}
      data-meeting-user-note-id={note.note_id}
    >
      <span className="shrink-0 font-mono text-[color:var(--cr-source)]">{screenshotTimestampLabel(note.timestamp)}</span>
      <span className={compact ? 'truncate' : 'min-w-0 whitespace-pre-wrap break-words'}>{note.text}</span>
    </button>
  );
  if (loaded && !hasImages && !notes.length) return null;
  return (
    <section data-meeting-notes-sources="true" aria-labelledby="meeting-sources-heading" className={cn('flex gap-2', compact && !canFilter ? 'items-center' : 'flex-col')}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 id="meeting-sources-heading" className="text-sm font-semibold text-text-primary">
          {loaded && !showAllScreenshots ? (
            <button type="button" className="inline-flex items-center gap-1 rounded-md px-1 py-2 hover:bg-bg-hover focus-visible:ring-2 focus-visible:ring-border-focus"
              aria-expanded={expanded} onClick={() => setExpanded(value => !value)}>
              <ChevronDown className={cn('size-4 shrink-0', expanded && 'rotate-180')} aria-hidden="true" />
              {lang === 'it' ? 'Note e fonti' : 'Notes and sources'} ({notes.length + savedScreenshotCount})
            </button>
          ) : (lang === 'it' ? 'Note e fonti' : 'Notes and sources')}
        </h2>
        {canFilter && (
          <div role="group" aria-label={lang === 'it' ? 'Filtra fonti' : 'Filter sources'} className="flex flex-wrap gap-1">
            {filters.map(([id, label, count]) => (
              <button
                key={id}
                type="button"
                data-source-filter={id}
                aria-pressed={active === id}
                onClick={() => setFilter(id)}
                className={cn(
                  'rounded-lg px-3 py-2 text-xs font-medium focus-visible:ring-2 focus-visible:ring-border-focus',
                  active === id ? 'bg-accent/10 text-accent' : 'text-text-secondary hover:bg-bg-hover',
                )}
              >
                {label} · {count}
              </button>
            ))}
          </div>
        )}
      </div>
      {(!hasImages || active === 'notes') && (
        <section aria-label={lang === 'it' ? 'Note del meeting' : 'Meeting notes'} className={compact ? 'min-w-0' : 'min-w-0 rounded-xl border border-border-subtle bg-bg-elevated p-4'} data-meeting-user-notes="true">
          <h3 className={compact ? 'sr-only' : 'text-sm font-semibold text-text-primary'}>{lang === 'it' ? 'Note prese durante il meeting' : 'Notes captured during the meeting'} <span className="text-text-muted">({notes.length})</span></h3>
          {notes.length === 0 ? (
            <p className="mt-3 text-xs text-text-muted" role={notesPending ? 'status' : undefined}>
              {notesPending ? (lang === 'it' ? 'Caricamento note…' : 'Loading notes…')
                : notesState === 'error' ? (lang === 'it' ? 'Note non disponibili.' : 'Notes unavailable.')
                  : (lang === 'it' ? 'Nessuna nota manuale.' : 'No manual notes.')}
            </p>
          ) : (
            <div className={compact ? 'flex gap-1 overflow-x-auto p-1' : 'mt-3 space-y-2'}>
              {timeline.map(item => 'note' in item && renderNote(item.note))}
            </div>
          )}
        </section>
      )}
      <div className="min-w-0">
        {(screenshotsState === 'idle' || screenshotsState === 'loading') && (
          <section
            className="rounded-xl border border-border-subtle bg-bg-surface/40 px-4 py-4"
            aria-label={lang === 'it' ? 'Screenshot del meeting' : 'Meeting screenshots'}
            aria-busy="true"
          >
            <div className="flex items-center gap-2 text-xs text-text-muted">
              <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
              <span>{lang === 'it' ? 'Caricamento screenshot…' : 'Loading screenshots…'}</span>
            </div>
          </section>
        )}

        {screenshotsState === 'error' && (
          <section className="rounded-xl border border-warning/30 bg-warning/5 px-4 py-3">
            <div className="flex items-center justify-between gap-3">
              <div className="flex items-start gap-2">
                <Images className="mt-0.5 h-4 w-4 shrink-0 text-warning" aria-hidden="true" />
                <div>
                  <p className="text-xs font-semibold text-text-primary">
                    {lang === 'it' ? 'Screenshot non disponibili' : 'Screenshots unavailable'}
                  </p>
                  <p className="mt-0.5 text-[11px] text-text-muted">
                    {lang === 'it'
                      ? 'ClosedRoom non è riuscito a caricare le immagini salvate per questo meeting.'
                      : 'ClosedRoom could not load the images saved for this meeting.'}
                  </p>
                </div>
              </div>
              <Button size="sm" variant="ghost" onClick={loadScreenshots}>
                {lang === 'it' ? 'Riprova' : 'Retry'}
              </Button>
            </div>
          </section>
        )}

        {hasImages && active !== 'notes' && (
          <section
            data-meeting-screenshot-gallery="true"
            data-key-moments="true"
            className={compact ? 'flex min-w-0 items-center gap-2' : 'rounded-xl border border-border-subtle bg-bg-elevated p-4'}
            aria-labelledby="meeting-screenshots-title"
          >
            <div className={compact ? 'shrink-0' : 'mb-3 flex flex-wrap items-start justify-between gap-3'}>
              <div className={compact ? 'sr-only' : 'flex min-w-0 items-start gap-2.5'}>
                <Bookmark className="mt-0.5 h-4 w-4 shrink-0 text-accent" aria-hidden="true" />
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <h3 id="meeting-screenshots-title" className="text-xs font-semibold text-text-primary">
                      {lang === 'it' ? 'Momenti chiave' : 'Key moments'}
                    </h3>
                    <Badge variant="idle">{savedScreenshotCount}</Badge>
                  </div>
                  <p className="mt-0.5 max-w-2xl text-[11px] leading-relaxed text-text-muted">
                    {lang === 'it'
                      ? 'Apri uno screenshot per vedere il contesto. Gli scatti simili possono essere raggruppati.'
                      : 'Open a screenshot to see its context. Similar captures can be grouped.'}
                  </p>
                </div>
              </div>
              {canExpandScreenshots && (
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={onToggleShowAll}
                  aria-expanded={showAllScreenshots}
                  className="shrink-0"
                >
                  {showAllScreenshots
                    ? (lang === 'it' ? 'Raggruppa simili' : 'Group similar')
                    : (lang === 'it' ? `Mostra tutti gli scatti (${savedScreenshotCount})` : `Show all captures (${savedScreenshotCount})`)}
                  <ChevronDown
                    className={cn('h-3.5 w-3.5 transition-transform', showAllScreenshots && 'rotate-180')}
                    aria-hidden="true"
                  />
                </Button>
              )}
            </div>

            <div className={compact ? 'flex gap-1 overflow-x-auto p-1' : 'flex flex-col gap-2.5'}>
              {timeline.map(item => {
                if ('note' in item) return renderNote(item.note);
                const { shot, group } = item.moment;
                const context = keyMomentContexts.get(shot.screenshot_id);
                const visualContext = getVisualContext(shot);
                if (compact) {
                  return (
                    <button key={shot.screenshot_id} type="button" onClick={() => onOpenScreenshot(shot)}
                      className="inline-flex shrink-0 items-center gap-1.5 rounded-lg bg-[var(--cr-source-bg)] px-3 py-2 text-xs font-medium text-[color:var(--cr-source)] hover:underline focus-visible:ring-2 focus-visible:ring-border-focus"
                      data-key-moment-id={shot.screenshot_id} data-key-moment-group={group?.group_id || undefined}>
                      <Images className="size-4" aria-hidden="true" />
                      <span className="max-w-60 text-left">
                        <span className="block truncate">
                          {visualContext?.title || (lang === 'it' ? 'Schermata' : 'Capture')} · {screenshotTimestampLabel(shot.timestamp)}
                          {group && ` × ${group.screenshot_ids.length}`}
                        </span>
                        {!shot.available
                          ? (lang === 'it' ? 'Immagine non disponibile' : 'Image unavailable')
                          : context?.excerpt && <span className="block truncate font-normal">{context.excerpt}</span>}
                      </span>
                    </button>
                  );
                }
                return (
                  <button
                    key={`image-${group?.group_id || shot.screenshot_id}`}
                    type="button"
                    onClick={() => onOpenScreenshot(shot)}
                    className="group grid min-h-[124px] w-full grid-cols-[128px_minmax(0,1fr)] overflow-hidden rounded-xl border border-border-subtle bg-bg-surface text-left transition hover:border-border-focus hover:shadow-md focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-border-focus sm:grid-cols-[190px_minmax(0,1fr)]"
                    aria-label={
                      lang === 'it'
                        ? `Apri momento chiave a ${screenshotTimestampLabel(shot.timestamp)}`
                        : `Open key moment at ${screenshotTimestampLabel(shot.timestamp)}`
                    }
                    title={shot.display_title || undefined}
                    data-key-moment-id={shot.screenshot_id}
                    data-key-moment-group={group?.group_id || undefined}
                  >
                    <div className="flex h-full min-h-[124px] items-center justify-center overflow-hidden bg-black/5 p-1.5">
                      {shot.available && shot.thumbnail_available ? (
                        <img
                          src={shot.thumbnail_url}
                          alt=""
                          loading="lazy"
                          className="max-h-[120px] w-full object-contain transition-transform duration-200 group-hover:scale-[1.01]"
                        />
                      ) : (
                        <div className="flex h-full items-center justify-center px-3 text-center text-[10px] text-text-muted">
                          {lang === 'it' ? 'Immagine non disponibile' : 'Image unavailable'}
                        </div>
                      )}
                    </div>
                    <div className="flex min-w-0 flex-col justify-between gap-2 p-3">
                      <div>
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-mono text-[11px] font-semibold tabular-nums text-text-primary">
                            {group
                              ? `${screenshotTimestampLabel(group.start)}–${screenshotTimestampLabel(group.end)}`
                              : screenshotTimestampLabel(shot.timestamp)}
                          </span>
                          <span className="rounded-full bg-accent/10 px-2 py-0.5 text-[9px] font-semibold text-accent">
                            {lang === 'it' ? 'Segnato da te' : 'Marked by you'}
                          </span>
                          {group && (
                            <span className="rounded-full border border-border-subtle px-2 py-0.5 text-[9px] font-semibold text-text-muted">
                              {lang === 'it'
                                ? `${group.screenshot_ids.length} scatti simili`
                                : `${group.screenshot_ids.length} similar captures`}
                            </span>
                          )}
                          {visualContext?.contentType && (
                            <span className="rounded-full border border-border-subtle px-2 py-0.5 text-[9px] font-medium capitalize text-text-muted">
                              {visualContext.contentType}
                            </span>
                          )}
                        </div>
                        {visualContext?.title && (
                          <p className="mt-1.5 truncate text-xs font-semibold text-text-primary" title={visualContext.title}>
                            {visualContext.title}
                          </p>
                        )}
                        <p className="mt-2 max-h-14 overflow-hidden text-xs leading-relaxed text-text-secondary">
                          {context?.excerpt || (!transcriptReady
                            ? (lang === 'it' ? 'Contesto parlato non ancora disponibile.' : 'Spoken context not loaded yet.')
                            : lang === 'it'
                              ? 'Nessun parlato vicino a questo momento. L’immagine e il riferimento temporale restano disponibili.'
                              : 'No nearby speech for this moment. The image and timestamp remain available.'
                          )}
                        </p>
                      </div>
                      <div className="flex min-w-0 items-center justify-between gap-2 text-[10px] text-text-muted">
                        <span className="truncate">
                          {context?.speakers?.length
                            ? context.speakers.join(' · ')
                            : (shot.display_title || (lang === 'it' ? 'Contesto visuale' : 'Visual context'))}
                        </span>
                        <span className="shrink-0 font-medium text-accent">
                          {lang === 'it' ? 'Apri momento' : 'Open moment'}
                        </span>
                      </div>
                    </div>
                  </button>
                );
              })}
            </div>

            {!compact && !showAllScreenshots && hiddenScreenshotCount > 0 && (
              <p className="mt-2.5 text-right text-[10px] text-text-muted">
                {lang === 'it'
                  ? `+${hiddenScreenshotCount} scatti raccolti negli stack`
                  : `+${hiddenScreenshotCount} captures grouped into stacks`}
              </p>
            )}
          </section>
        )}


          {screenshotsState === 'ready' && savedScreenshotCount === 0 && !compact && (
            <div className="rounded-xl border border-border-subtle bg-bg-surface p-4 text-xs text-text-muted" data-meeting-screenshots-empty="true">
              {lang === 'it'
                ? 'Nessuno screenshot catturato durante il meeting. Gli scatti manuali compariranno qui, senza avviare l’AI.'
                : 'No screenshots were captured during the meeting. Manual captures will appear here without starting AI.'}
            </div>
          )}
      </div>
    </section>
  );
}
