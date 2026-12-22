import { searchPages, searchFromEnds, splitSearchText } from './transcriptSearch';
import { useTurnPage, useTurnPagePrefetch, useTurnSearch, useTurnLocations, TURN_PAGE_SIZE, type PagedTranscript } from './useTurnQueries';
import { orderedForMarkers, placeMarkers } from './placeMarkers';
import { useTranscriptJump, type TranscriptJump } from './useTranscriptJump';
import { useState, useMemo, useEffect, useRef } from 'react';
import { RecordingNote, RecordingScreenshot, TranscriptionSegment } from '../../api/apiClient';
import { formatTime } from '../../utils/formatters';
import { useTranslation } from '../../i18n/i18n';
import { canJoinConversationTurns, speakerDisplay, type SpeakerDisplayMapping } from '../../utils/speakerPresentation';
import { TurnSpeakerCorrection } from './TurnSpeakerCorrection';
import { Button } from '../ui/Button';
import {
  Search, ChevronUp, ChevronDown, ChevronLeft, ChevronRight,
  Activity, Timer, Gauge, Users, Image as ImageIcon, PencilLine, Save, Trash2, X,
} from 'lucide-react';

interface TranscriptTextViewProps {
  segments: TranscriptionSegment[];
  paged?: PagedTranscript;
  speakerMappings: SpeakerDisplayMapping[];
  sourceTrackLabels?: string[];
  initialDisplayMode?: 'conversation' | 'detailed';
  onIdentifySpeakers?: () => void;
  onReassignTurn?: (segment: TranscriptionSegment, target: string | null) => Promise<void>;
  onRefreshTranscript?: () => Promise<void>;
  turnOverrides?: Record<string, string>;
  jumpToTime?: TranscriptJump | null;
  onTimestampClick?: (time: number) => void;
  currentTime?: number;
  screenshots?: RecordingScreenshot[];
  onOpenScreenshot?: (screenshot: RecordingScreenshot) => void;
  notes?: RecordingNote[];
  onUpdateNote?: (note: RecordingNote, text: string) => Promise<void>;
  onDeleteNote?: (note: RecordingNote) => Promise<void>;
}

const SEGMENTS_PER_PAGE = TURN_PAGE_SIZE;
const EMPTY_SEARCH_TURNS: TranscriptionSegment[] = [];

// 8 colori armoniosi HSL per gli speaker
const SPEAKER_COLORS = [
  'border-l-4 border-indigo-500 bg-indigo-500/5 dark:bg-indigo-500/10 text-indigo-700 dark:text-indigo-300',
  'border-l-4 border-emerald-500 bg-emerald-500/5 dark:bg-emerald-500/10 text-emerald-700 dark:text-emerald-300',
  'border-l-4 border-amber-500 bg-amber-500/5 dark:bg-amber-500/10 text-amber-700 dark:text-amber-300',
  'border-l-4 border-rose-500 bg-rose-500/5 dark:bg-rose-500/10 text-rose-700 dark:text-rose-300',
  'border-l-4 border-sky-500 bg-sky-500/5 dark:bg-sky-500/10 text-sky-700 dark:text-sky-300',
  'border-l-4 border-violet-500 bg-violet-500/5 dark:bg-violet-500/10 text-violet-700 dark:text-violet-300',
  'border-l-4 border-teal-500 bg-teal-500/5 dark:bg-teal-500/10 text-teal-700 dark:text-teal-300',
  'border-l-4 border-fuchsia-500 bg-fuchsia-500/5 dark:bg-fuchsia-500/10 text-fuchsia-700 dark:text-fuchsia-300',
];

/** Mappa energy string in label + colore badge */
function energyBadge(energy: string | null | undefined) {
  if (!energy) return null;
  const map: Record<string, { label: string; className: string }> = {
    high: { label: 'Alta', className: 'bg-red-500/15 text-red-600 dark:text-red-400' },
    medium: { label: 'Media', className: 'bg-amber-500/15 text-amber-600 dark:text-amber-400' },
    medium_low: { label: 'Medio-Bassa', className: 'bg-sky-500/15 text-sky-600 dark:text-sky-400' },
    low: { label: 'Bassa', className: 'bg-slate-500/15 text-slate-600 dark:text-slate-400' },
  };
  return map[energy] || { label: energy, className: 'bg-slate-500/10 text-text-muted' };
}

/**
 * TranscriptTextView – Segment-based transcript viewer with:
 * - True page-based pagination (not "load more")
 * - Inline search with result navigation
 * - Per-segment audio analysis badges (energy, WPM, pause, overlap)
 * - Speaker coloring and click-to-seek timestamps
 */
export default function TranscriptTextView({
  segments,
  paged,
  speakerMappings,
  sourceTrackLabels = [],
  initialDisplayMode = 'detailed',
  onIdentifySpeakers,
  onReassignTurn,
  onRefreshTranscript,
  turnOverrides = {},
  jumpToTime = null,
  onTimestampClick,
  currentTime = 0,
  screenshots = [],
  onOpenScreenshot,
  notes = [],
  onUpdateNote,
  onDeleteNote,
}: TranscriptTextViewProps) {
  const { lang } = useTranslation();
  const [currentPage, setCurrentPage] = useState(0);
  const remotePage = useTurnPage(paged, currentPage);
  const remoteJump = useTurnLocations(paged, jumpToTime ? [jumpToTime.time] : [], Boolean(jumpToTime?.noteId || jumpToTime?.screenshotId));
  const remoteSegments = remotePage.data?.items;
  const timeline = useTranscriptJump(jumpToTime, paged ? remoteSegments || [] : segments, currentPage,
    SEGMENTS_PER_PAGE, setCurrentPage, { enabled: Boolean(paged), location: remoteJump.data?.[0] });
  const [searchTerm, setSearchTerm] = useState('');
  const [currentMatchIndex, setCurrentMatchIndex] = useState(0);
  const [showAudioDetails, setShowAudioDetails] = useState(false);
  const [displayMode, setDisplayMode] = useState<'conversation' | 'detailed'>(initialDisplayMode);
  const [editingNoteId, setEditingNoteId] = useState<string | null>(null);
  const [noteDraft, setNoteDraft] = useState('');
  const [noteBusyId, setNoteBusyId] = useState<string | null>(null);
  const [noteActionError, setNoteActionError] = useState<string | null>(null);
  const [editingTurnAnchor, setEditingTurnAnchor] = useState<number | null>(null);
  const correctionTriggers = useRef<Map<number, HTMLButtonElement>>(new Map());
  const closeTurnCorrection = (anchor: number) => {
    correctionTriggers.current.get(anchor)?.focus();
    setEditingTurnAnchor(null);
  };

  const segmentCount = paged?.index.segment_count ?? segments.length;
  const totalPages = Math.max(1, Math.ceil(segmentCount / SEGMENTS_PER_PAGE));
  useEffect(() => { setCurrentPage(page => Math.min(page, totalPages - 1)); }, [totalPages]);
  useTurnPagePrefetch(paged, currentPage, totalPages, Boolean(remotePage.data) && !remotePage.loading,
    !searchTerm.trim());

  // Color map for speakers
  const speakerColorMap = useMemo(() => {
    const map: Record<string, string> = {};
    let colorIndex = 0;
    const labels = paged?.index.speaker_labels || segments.map(seg => seg.speaker_label || 'unknown');
    labels.forEach((spk) => {
      if (!map[spk]) {
        map[spk] = SPEAKER_COLORS[colorIndex % SPEAKER_COLORS.length];
        colorIndex++;
      }
    });
    return map;
  }, [segments, paged?.index.speaker_labels]);

  // Check if any segment has audio analysis data
  const hasAudioData = useMemo(
    () => paged?.index.has_audio_data ?? segments.some((s) => s.energy || s.speech_rate_wpm || s.pause_before || s.overlap),
    [segments, paged?.index.has_audio_data],
  );

  const currentMark = useRef<HTMLElement>(null);
  const [searchRequest, setSearchRequest] = useState(0);
  const remoteSearch = useTurnSearch(paged, searchTerm);
  const searchSegments = paged ? EMPTY_SEARCH_TURNS : segments;
  const search = useMemo(
    () => paged
      ? searchFromEnds(remoteSearch.data?.ends || [], remoteSearch.data?.total || 0, searchTerm)
      : searchPages(searchSegments, searchTerm, SEGMENTS_PER_PAGE),
    [searchTerm, searchSegments, Boolean(paged), remoteSearch.data],
  );

  const jumpToMatch = (matchIdx: number) => {
    if (!search.total) return;
    const index = ((matchIdx % search.total) + search.total) % search.total;
    const page = search.pageFor(index);
    if (page < 0) return;
    setCurrentMatchIndex(index);
    setCurrentPage(page);
    setSearchRequest(value => value + 1);
  };

  useEffect(() => {
    if (searchRequest) currentMark.current?.scrollIntoView({ block: 'center' });
  }, [searchRequest, remotePage.data]);

  useEffect(() => {
    if (!searchTerm.trim()) return;
    setCurrentMatchIndex(0);
    if (search.total) {
      const page = search.pageFor(0);
      if (page >= 0) { setCurrentPage(page); setSearchRequest(value => value + 1); }
    }
  }, [searchTerm, search]);

  // Paginated segments
  const pageSegments = useMemo(() => {
    const start = currentPage * SEGMENTS_PER_PAGE;
    return paged ? remoteSegments || [] : segments.slice(start, start + SEGMENTS_PER_PAGE);
  }, [segments, currentPage, Boolean(paged), remoteSegments]);

  const offsets = useMemo(
    () => search.offsetsFor(currentPage, pageSegments),
    [search, currentPage, pageSegments],
  );

  const hasMarkers = screenshots.length > 0 || notes.length > 0;
  const markerTimes = useMemo(() => [...screenshots.map(s => s.timestamp), ...notes.map(n => n.timestamp)], [screenshots, notes]);
  const remoteMarkers = useTurnLocations(paged, markerTimes, true);
  const remotePlacement = <T,>(items: T[], offset: number) => {
    const anchored = new Map<number, T[]>();
    const standalone: T[] = [];
    items.forEach((item, index) => {
      const location = remoteMarkers.data?.[offset + index];
      if (!location || location.page !== currentPage) return;
      if (location.anchored && location.segment_id !== null) {
        const previous = anchored.get(location.segment_id) || [];
        anchored.set(location.segment_id, [...previous, item]);
      } else standalone.push(item);
    });
    return { anchored, standalone };
  };
  const orderedSegments = useMemo(
    () => hasMarkers && !paged ? orderedForMarkers(segments) : [],
    [segments, hasMarkers, Boolean(paged)],
  );
  const screenshotPlacement = useMemo(
    () => paged ? remotePlacement(screenshots, 0) : placeMarkers(orderedSegments, screenshots, shot => shot.screenshot_id),
    [orderedSegments, screenshots, Boolean(paged), remoteMarkers.data, currentPage],
  );
  const notePlacement = useMemo(
    () => paged ? remotePlacement(notes, screenshots.length) : placeMarkers(orderedSegments, notes, note => note.note_id),
    [orderedSegments, notes, screenshots.length, Boolean(paged), remoteMarkers.data, currentPage],
  );

  const timelineItems = useMemo(() => {
    const pageStartIndex = currentPage * SEGMENTS_PER_PAGE;
    const nextPageStart = segments[pageStartIndex + SEGMENTS_PER_PAGE]?.start;
    const lowerBound = currentPage === 0
      ? Number.NEGATIVE_INFINITY
      : (segments[pageStartIndex]?.start ?? Number.POSITIVE_INFINITY);
    const upperBound = nextPageStart ?? Number.POSITIVE_INFINITY;

    const screenshotItems = screenshotPlacement.standalone
      .filter((shot) => paged || (shot.timestamp >= lowerBound && shot.timestamp < upperBound))
      .map((shot) => ({
        kind: 'screenshot' as const,
        timestamp: shot.timestamp,
        sequence: shot.sequence,
        screenshot: shot,
      }));
    const noteItems = notePlacement.standalone
      .filter((note) => paged || (note.timestamp >= lowerBound && note.timestamp < upperBound))
      .map((note) => ({
        kind: 'note' as const,
        timestamp: note.timestamp,
        sequence: note.sequence,
        note,
      }));
    const segmentItems = pageSegments.map((segment) => ({
      kind: 'segment' as const,
      timestamp: segment.start,
      sequence: segment.id,
      segment,
    }));
    const kindOrder = { note: 0, screenshot: 1, segment: 2 } as const;
    return [...noteItems, ...screenshotItems, ...segmentItems].sort((a, b) => (
      a.timestamp - b.timestamp
      || kindOrder[a.kind] - kindOrder[b.kind]
      || a.sequence - b.sequence
    ));
  }, [currentPage, notePlacement.standalone, pageSegments, screenshotPlacement.standalone, segments, Boolean(paged)]);

  type TimelineEntry = (typeof timelineItems)[number] | { kind: 'utterance'; segments: TranscriptionSegment[] };
  const displayTimelineItems = useMemo<TimelineEntry[]>(() => {
    if (displayMode !== 'conversation') return timelineItems;
    const result: TimelineEntry[] = [];
    for (const item of timelineItems) {
      if (item.kind !== 'segment') {
        result.push(item);
        continue;
      }
      const previous = result[result.length - 1];
      const tail = previous?.kind === 'utterance' ? previous.segments[previous.segments.length - 1] : null;
      if (previous?.kind === 'utterance' && tail &&
          !notePlacement.anchored.has(tail.id) && !screenshotPlacement.anchored.has(tail.id) &&
          canJoinConversationTurns(tail, item.segment, speakerMappings, sourceTrackLabels)) {
        previous.segments.push(item.segment);
      } else {
        result.push({ kind: 'utterance', segments: [item.segment] });
      }
    }
    return result;
  }, [displayMode, timelineItems, notePlacement.anchored, screenshotPlacement.anchored, speakerMappings, sourceTrackLabels]);

  const renderScreenshotMarker = (shot: RecordingScreenshot, compact = false) => (
    <button
      key={`screenshot-${shot.screenshot_id}`}
      type="button"
      onClick={() => onOpenScreenshot?.(shot)}
      className={`group flex w-full items-center gap-3 rounded-xl border border-cyan-500/20 bg-cyan-500/5 text-left transition-colors hover:border-cyan-500/40 hover:bg-cyan-500/10 ${
        compact ? 'mt-2 px-2.5 py-1.5' : 'px-3 py-2'
      }`}
      aria-label={`Apri screenshot a ${formatTime(shot.timestamp)}`}
      data-screenshot-id={shot.screenshot_id}
      data-screenshot-timestamp={shot.timestamp}
    >
      <span className={`flex shrink-0 items-center justify-center rounded-lg bg-cyan-500/10 text-cyan-600 dark:text-cyan-300 ${
        compact ? 'h-7 w-7' : 'h-8 w-8'
      }`}>
        <ImageIcon className="h-4 w-4" />
      </span>
      <span className="min-w-0 flex-1">
        <span className="block text-[10px] font-bold uppercase tracking-wider text-cyan-700 dark:text-cyan-300">
          Screenshot {shot.sequence + 1} · {formatTime(shot.timestamp)}
        </span>
        <span className="block truncate text-xs text-text-secondary">
          {shot.available ? (shot.display_title || 'Schermo acquisito') : 'Immagine originale non disponibile'}
        </span>
      </span>
      {shot.thumbnail_available && (
        <img
          src={shot.thumbnail_url}
          alt=""
          loading="lazy"
          className={`shrink-0 rounded-md border border-border-subtle object-cover ${
            compact ? 'h-8 w-12' : 'h-10 w-16'
          }`}
        />
      )}
    </button>
  );

  const renderNoteMarker = (note: RecordingNote, compact = false) => {
    const editing = editingNoteId === note.note_id;
    const busy = noteBusyId === note.note_id;

    return (
      <div
        key={`note-${note.note_id}`}
        className={`rounded-xl border border-amber-500/20 bg-amber-500/5 ${compact ? 'mt-2 px-2.5 py-2' : 'px-3 py-2.5'}`}
        data-user-note-id={note.note_id}
        data-user-note-timestamp={note.timestamp}
      >
        <div className="flex items-start gap-3">
          <span className={`flex shrink-0 items-center justify-center rounded-lg bg-amber-500/10 text-amber-700 dark:text-amber-300 ${compact ? 'h-7 w-7' : 'h-8 w-8'}`}>
            <PencilLine className="h-4 w-4" />
          </span>
          <div className="min-w-0 flex-1">
            <div className="mb-1 flex flex-wrap items-center justify-between gap-2">
              <button
                type="button"
                onClick={() => onTimestampClick?.(note.timestamp)}
                className="text-[10px] font-bold uppercase tracking-wider text-amber-700 hover:underline dark:text-amber-300"
              >
                Your note · {formatTime(note.timestamp)}
              </button>
              {!editing && (onUpdateNote || onDeleteNote) && (
                <div className="flex items-center gap-1">
                  {onUpdateNote && (
                    <button
                      type="button"
                      onClick={() => {
                        setEditingNoteId(note.note_id);
                        setNoteDraft(note.text);
                        setNoteActionError(null);
                      }}
                      disabled={busy}
                      className="rounded p-1 text-text-muted transition hover:bg-bg-hover hover:text-text-primary disabled:opacity-40"
                      aria-label="Edit note"
                    >
                      <PencilLine className="h-3.5 w-3.5" />
                    </button>
                  )}
                  {onDeleteNote && (
                    <button
                      type="button"
                      onClick={async () => {
                        if (!window.confirm('Delete this note?')) return;
                        setNoteBusyId(note.note_id);
                        setNoteActionError(null);
                        try {
                          await onDeleteNote(note);
                        } catch (error: any) {
                          setNoteActionError(String(error?.message || 'Unable to delete note.'));
                        } finally {
                          setNoteBusyId(null);
                        }
                      }}
                      disabled={busy}
                      className="rounded p-1 text-text-muted transition hover:bg-danger/10 hover:text-danger disabled:opacity-40"
                      aria-label="Delete note"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  )}
                </div>
              )}
            </div>
            {editing ? (
              <div className="space-y-2">
                <textarea
                  value={noteDraft}
                  maxLength={4000}
                  rows={Math.max(2, Math.min(5, noteDraft.split('\n').length))}
                  onChange={(event) => setNoteDraft(event.target.value)}
                  className="w-full resize-y rounded-lg border border-border-subtle bg-bg-elevated px-2.5 py-2 text-xs leading-relaxed text-text-primary outline-none focus:border-border-focus"
                  autoFocus
                />
                <div className="flex justify-end gap-1.5">
                  <button
                    type="button"
                    onClick={() => {
                      setEditingNoteId(null);
                      setNoteDraft('');
                      setNoteActionError(null);
                    }}
                    className="inline-flex items-center gap-1 rounded-md px-2 py-1 text-[10px] font-semibold text-text-muted hover:bg-bg-hover"
                  >
                    <X className="h-3 w-3" /> Cancel
                  </button>
                  <button
                    type="button"
                    disabled={busy || !noteDraft.trim()}
                    onClick={async () => {
                      if (!onUpdateNote || !noteDraft.trim()) return;
                      setNoteBusyId(note.note_id);
                      setNoteActionError(null);
                      try {
                        await onUpdateNote(note, noteDraft.trim());
                        setEditingNoteId(null);
                        setNoteDraft('');
                      } catch (error: any) {
                        setNoteActionError(String(error?.message || 'Unable to save note.'));
                      } finally {
                        setNoteBusyId(null);
                      }
                    }}
                    className="inline-flex items-center gap-1 rounded-md bg-accent px-2 py-1 text-[10px] font-semibold text-white disabled:opacity-40"
                  >
                    <Save className="h-3 w-3" /> Save
                  </button>
                </div>
              </div>
            ) : (
              <p className="whitespace-pre-wrap text-xs leading-relaxed text-text-primary">{note.text}</p>
            )}
            {noteActionError && editingNoteId === note.note_id && (
              <p className="mt-1 text-[10px] text-danger" role="alert">{noteActionError}</p>
            )}
          </div>
        </div>
      </div>
    );
  };

  /** Render text with search highlights */
  const renderHighlightedText = (text: string, segmentId: number) => {
    if (!searchTerm.trim()) return text;
    const parts = splitSearchText(text, searchTerm);
    let matchCounter = 0;

    return (
      <>
        {parts.map((part, i) => {
          if (part.hit) {
            const globalIdx = (offsets.get(segmentId) ?? -1) + matchCounter;
            const isCurrent = globalIdx === currentMatchIndex;
            matchCounter++;
            return (
              <mark
                ref={isCurrent ? currentMark : undefined}
                aria-current={isCurrent ? 'true' : undefined}
                key={i}
                className={`px-0.5 rounded transition-colors ${
                  isCurrent
                    ? 'bg-amber-400 dark:bg-amber-500 text-black font-semibold ring-2 ring-amber-600'
                    : 'bg-yellow-200 dark:bg-yellow-800/60 text-text-primary'
                }`}
              >
                {part.text}
              </mark>
            );
          }
          return part.text;
        })}
      </>
    );
  };

  /** Render pagination controls */
  const renderPagination = () => {
    if (totalPages <= 1) return null;
    return (
      <div className="flex items-center justify-between border-t border-border-subtle pt-3 mt-1">
        <Button
          size="sm"
          variant="ghost"
          onClick={() => setCurrentPage((p) => Math.max(0, p - 1))}
          disabled={currentPage === 0}
          className="flex items-center gap-1 text-xs"
        >
          <ChevronLeft className="w-4 h-4" /> Precedente
        </Button>

        <div className="flex items-center gap-1">
          {(totalPages <= 7
            ? Array.from({ length: totalPages }, (_, i) => i)
            : [...new Set([0, Math.max(0, currentPage - 1), currentPage, Math.min(totalPages - 1, currentPage + 1), totalPages - 1])].sort((a,b) => a-b)
          ).map((i, position, pages) => {
            return (
              <span key={i} className="contents">
                {position > 0 && i - pages[position - 1] > 1 && <span className="text-xs text-text-muted px-1">…</span>}
              <button
                onClick={() => setCurrentPage(i)}
                className={`min-w-[28px] h-7 rounded-md text-xs font-medium transition-colors cursor-pointer border-none ${
                  i === currentPage
                    ? 'bg-accent text-white'
                    : 'bg-transparent text-text-secondary hover:bg-bg-elevated hover:text-text-primary'
                }`}
              >
                {i + 1}
              </button>
              </span>
            );
          })}
        </div>

        <Button
          size="sm"
          variant="ghost"
          onClick={() => setCurrentPage((p) => Math.min(totalPages - 1, p + 1))}
          disabled={currentPage === totalPages - 1}
          className="flex items-center gap-1 text-xs"
        >
          Successivo <ChevronRight className="w-4 h-4" />
        </Button>
      </div>
    );
  };

  return (
    <div className="flex flex-col gap-4">
      {/* Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-3 p-3 bg-bg-surface border border-border-subtle rounded-xl">
        <div className="relative w-full sm:w-80">
          <span className="absolute inset-y-0 left-3 flex items-center text-text-muted pointer-events-none">
            <Search className="w-4 h-4" />
          </span>
          <input
            type="text"
            value={searchTerm}
            maxLength={paged ? 512 : undefined}
            onChange={(e) => {
              setSearchTerm(e.target.value);
              setCurrentMatchIndex(0);
            }}
            data-transcript-search="true"
            aria-label={lang === 'it' ? 'Cerca nel testo' : 'Find in transcript'}
            placeholder={lang === 'it' ? 'Cerca nel testo…' : 'Find in transcript…'}
            onKeyDown={(event) => {
              if (event.nativeEvent.isComposing) return;
              if (event.key === 'Enter') {
                event.preventDefault();
                jumpToMatch(currentMatchIndex + (event.shiftKey ? -1 : 1));
              } else if (event.key === 'Escape' && searchTerm) {
                event.stopPropagation();
                setSearchTerm('');
              }
            }}
            className="w-full pl-9 pr-4 py-1.5 rounded-lg border border-border-subtle bg-bg-elevated text-sm text-text-primary outline-none transition-colors focus:border-border-focus"
          />
        </div>

        <div className="flex flex-wrap items-center gap-2 text-xs text-text-muted">
          <div role="group" data-transcript-mode-control="true" aria-label={lang === 'it' ? 'Vista trascrizione' : 'Transcript view'} className="flex rounded-lg border border-border-subtle p-0.5">
            <button type="button" aria-pressed={displayMode === 'conversation'}
              onClick={() => setDisplayMode('conversation')}
              className={`rounded-md px-2.5 py-1.5 text-xs focus-visible:outline-2 focus-visible:outline-border-focus ${displayMode === 'conversation' ? 'bg-bg-elevated text-text-primary font-semibold' : 'text-text-secondary hover:text-text-primary'}`}>
              {lang === 'it' ? 'Conversazione' : 'Conversation'}
            </button>
            <button type="button" aria-pressed={displayMode === 'detailed'}
              onClick={() => setDisplayMode('detailed')}
              className={`rounded-md px-2.5 py-1.5 text-xs focus-visible:outline-2 focus-visible:outline-border-focus ${displayMode === 'detailed' ? 'bg-bg-elevated text-text-primary font-semibold' : 'text-text-secondary hover:text-text-primary'}`}>
              {lang === 'it' ? 'Dettagli' : 'Details'}
            </button>
          </div>
          <span>{segmentCount} segmenti</span>

          {displayMode === 'detailed' && hasAudioData && (
            <button
              onClick={() => setShowAudioDetails((v) => !v)}
              className={`flex items-center gap-1 px-2 py-1 rounded-md border border-border-subtle text-[10px] font-medium transition-colors cursor-pointer ${
                showAudioDetails
                  ? 'bg-accent/10 text-accent border-accent/30'
                  : 'bg-transparent text-text-muted hover:bg-bg-elevated'
              }`}
              title="Mostra/nascondi dettagli analisi audio"
            >
              <Activity className="w-3 h-3" />
              Audio
            </button>
          )}

          {searchTerm.trim() && (
            <div className="flex items-center gap-1 text-text-secondary">
              <span aria-live="polite">
                {remoteSearch.loading ? (lang === 'it' ? 'Ricerca…' : 'Searching…') : search.total > 0
                  ? `${currentMatchIndex + 1}/${search.total}`
                  : (lang === 'it' ? 'Nessun risultato' : 'No matches')}
              </span>
              <Button size="sm" variant="ghost" aria-label={lang === 'it' ? 'Risultato precedente' : 'Previous match'} onClick={() => jumpToMatch(currentMatchIndex - 1)} disabled={search.total === 0} className="h-7 w-7 p-0 flex items-center justify-center">
                <ChevronUp className="w-4 h-4" />
              </Button>
              <Button size="sm" variant="ghost" aria-label={lang === 'it' ? 'Risultato successivo' : 'Next match'} onClick={() => jumpToMatch(currentMatchIndex + 1)} disabled={search.total === 0} className="h-7 w-7 p-0 flex items-center justify-center">
                <ChevronDown className="w-4 h-4" />
              </Button>
            </div>
          )}
        </div>
      </div>

      {/* Readable conversation by default; original segment cards remain an explicit detailed view. */}
      {paged && remotePage.loading && <div role="status" className="p-3 text-xs text-text-secondary" data-turn-page-loading="true">{lang === 'it' ? 'Caricamento interventi…' : 'Loading turns…'}</div>}
      {paged && (remotePage.error || remoteSearch.error || remoteMarkers.error || remoteJump.error) && (
        <div role="alert" className="flex items-center gap-2 p-3 text-xs text-danger">
          {lang === 'it' ? 'Dati della trascrizione non disponibili. Ricarica e riprova.' : 'Transcript data unavailable. Refresh and retry.'}
          <Button size="sm" onClick={() => { void onRefreshTranscript?.(); remotePage.retry(); remoteSearch.retry(); remoteMarkers.retry(); remoteJump.retry(); }}>{lang === 'it' ? 'Riprova' : 'Retry'}</Button>
        </div>
      )}
      <div ref={timeline} className={displayMode === 'conversation' ? 'flex flex-col gap-0.5' : 'flex flex-col gap-3'}>
        {displayTimelineItems.map((item) => {
          if (item.kind === 'note') {
            return renderNoteMarker(item.note);
          }
          if (item.kind === 'screenshot') {
            return renderScreenshotMarker(item.screenshot);
          }
          if (item.kind === 'utterance') {
            const first = item.segments[0];
            const speaker = speakerDisplay(first, speakerMappings, sourceTrackLabels, lang === 'it' ? 'it' : 'en');
            const active = item.segments.some((segment) => currentTime >= segment.start && currentTime <= segment.end);
            const firstColor = speakerColorMap[first.speaker_group || first.provider_speaker || first.speaker_label || 'unknown']
              || speakerColorMap[first.speaker_label || 'unknown'] || 'border-l-4 border-border-subtle';
            return (
              <div key={`utterance-${first.id}`} data-transcript-turn="conversation"
                data-speaker-key={speaker.key || 'unknown'}
                className={`flex min-w-0 items-start gap-3 rounded-md py-2 pl-2 pr-3 transition-colors hover:bg-bg-hover/40 ${active ? 'bg-accent/10 ring-1 ring-accent/30' : ''}`}>
                <button type="button" onClick={() => onTimestampClick?.(first.start)}
                  aria-label={`${lang === 'it' ? 'Ascolta da' : 'Play from'} ${formatTime(first.start)}`}
                  className="w-[74px] shrink-0 pt-0.5 text-left text-xs tabular-nums text-text-muted hover:text-accent focus-visible:outline-2 focus-visible:outline-border-focus">
                  {formatTime(first.start)}
                </button>
                <div className={`min-w-0 flex-1 border-l-4 pl-3 ${firstColor}`}>
                  <div className="mb-1 flex flex-wrap items-center gap-2">
                    <span className="text-sm font-semibold text-text-primary">{speaker.label}</span>
                    {speaker.needsIdentification && onIdentifySpeakers && (
                      <button type="button" onClick={onIdentifySpeakers}
                        className="text-xs text-accent hover:underline focus-visible:outline-2 focus-visible:outline-border-focus">
                        {lang === 'it' ? 'Verifica voce' : 'Verify voice'}
                      </button>
                    )}
                    {onReassignTurn && (
                      <button type="button" data-turn-correction-open="true"
                        ref={(node) => { if (node) correctionTriggers.current.set(first.id, node); else correctionTriggers.current.delete(first.id); }}
                        onClick={() => setEditingTurnAnchor((current) => current === first.id ? null : first.id)}
                        aria-expanded={editingTurnAnchor === first.id}
                        className="ml-auto flex items-center gap-1 rounded-md px-1.5 py-1 text-xs text-text-secondary hover:text-accent focus-visible:outline-2 focus-visible:outline-border-focus">
                        <PencilLine className="h-3 w-3" aria-hidden="true" />
                        {lang === 'it' ? 'Correggi speaker' : 'Correct speaker'}
                      </button>
                    )}
                  </div>
                  <p className="text-sm leading-6 text-text-primary select-text">
                    {item.segments.map((segment, index) => (
                      <span key={segment.id} data-transcript-segment-id={segment.id} tabIndex={-1}>
                        {index > 0 ? ' ' : ''}{renderHighlightedText(segment.text, segment.id)}
                      </span>
                    ))}
                  </p>
                  {editingTurnAnchor === first.id && onReassignTurn && (
                    <TurnSpeakerCorrection key={first.id} turns={item.segments} mappings={speakerMappings}
                      sourceTrackLabels={sourceTrackLabels} overrides={turnOverrides}
                      onSave={onReassignTurn} onRefresh={onRefreshTranscript}
                      onDismiss={() => closeTurnCorrection(first.id)} />
                  )}
                  {item.segments.flatMap((segment) => screenshotPlacement.anchored.get(segment.id) || [])
                    .map((shot) => renderScreenshotMarker(shot, true))}
                  {item.segments.flatMap((segment) => notePlacement.anchored.get(segment.id) || [])
                    .map((note) => renderNoteMarker(note, true))}
                </div>
              </div>
            );
          }

          const seg = item.segment;
          const speakerName = speakerDisplay(seg, speakerMappings, sourceTrackLabels, lang === 'it' ? 'it' : 'en').label;
          const colorClass = speakerColorMap[seg.speaker_label || 'unknown'] || 'border-l-4 border-border-subtle';
          const isPlaying = currentTime >= seg.start && currentTime <= seg.end;
          const eBadge = energyBadge(seg.energy);

          return (
            <div
              key={seg.id} data-transcript-segment-id={seg.id} tabIndex={-1}
              className={`p-3 rounded-xl border border-border-subtle/70 transition-all duration-200 flex flex-col gap-1.5 ${colorClass} ${
                isPlaying ? 'ring-2 ring-accent bg-accent/5' : 'bg-bg-surface/30'
              }`}
            >
              {/* Header: timestamp + speaker + audio analysis badges inline on the right */}
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border-subtle/30 pb-1.5 text-[10px] font-bold uppercase tracking-wider text-text-muted">
                <div className="flex items-center gap-3">
                  <button
                    onClick={() => onTimestampClick?.(seg.start)}
                    className="hover:text-accent hover:underline cursor-pointer flex items-center gap-1 transition-colors bg-transparent border-none p-0"
                    title="Fai clic per riprodurre da questo punto"
                  >
                    ⏱️ {formatTime(seg.start)} → {formatTime(seg.end)}
                  </button>
                  <span className="font-semibold text-text-secondary flex items-center gap-1">
                    <Users className="w-3 h-3" />
                    {speakerName}
                  </span>
                  {onReassignTurn && (
                    <button type="button" data-turn-correction-open="true"
                      ref={(node) => { if (node) correctionTriggers.current.set(seg.id, node); else correctionTriggers.current.delete(seg.id); }}
                      onClick={() => setEditingTurnAnchor((current) => current === seg.id ? null : seg.id)}
                      aria-expanded={editingTurnAnchor === seg.id}
                      className="rounded px-2 py-1 text-xs font-medium normal-case tracking-normal text-text-secondary hover:text-accent focus-visible:outline-2 focus-visible:outline-border-focus">
                      {lang === 'it' ? 'Correggi speaker' : 'Correct speaker'}
                    </button>
                  )}
                </div>

                {/* Audio analysis badges aligned right */}
                {showAudioDetails && hasAudioData && (
                  <div className="flex flex-wrap items-center gap-1.5">
                    {eBadge && (
                      <span className={`inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[9px] font-bold ${eBadge.className}`}>
                        <Activity className="w-2.5 h-2.5" />
                        {eBadge.label}
                      </span>
                    )}
                    {typeof seg.speech_rate_wpm === 'number' && (
                      <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[9px] font-bold bg-blue-500/10 text-blue-600 dark:text-blue-400">
                        <Gauge className="w-2.5 h-2.5" />
                        {seg.speech_rate_wpm} WPM
                      </span>
                    )}
                    {typeof seg.pause_before === 'number' && seg.pause_before > 0.5 && (
                      <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[9px] font-bold bg-violet-500/10 text-violet-600 dark:text-violet-400">
                        <Timer className="w-2.5 h-2.5" />
                        Pausa: {seg.pause_before.toFixed(1)}s
                      </span>
                    )}
                    {seg.overlap && (
                      <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[9px] font-bold bg-orange-500/15 text-orange-600 dark:text-orange-400">
                        <Users className="w-2.5 h-2.5" />
                        Overlap
                      </span>
                    )}
                  </div>
                )}
              </div>

              {/* Transcript text */}
              <p className="text-text-primary text-sm leading-relaxed font-medium">
                {renderHighlightedText(seg.text, seg.id)}
              </p>
              {editingTurnAnchor === seg.id && onReassignTurn && (
                <TurnSpeakerCorrection key={seg.id} turns={[seg]} mappings={speakerMappings}
                  sourceTrackLabels={sourceTrackLabels} overrides={turnOverrides}
                  onSave={onReassignTurn} onRefresh={onRefreshTranscript}
                  onDismiss={() => closeTurnCorrection(seg.id)} />
              )}

              {(screenshotPlacement.anchored.get(seg.id) || []).map((shot) => (
                renderScreenshotMarker(shot, true)
              ))}
              {(notePlacement.anchored.get(seg.id) || []).map((note) => (
                renderNoteMarker(note, true)
              ))}
            </div>
          );
        })}
      </div>

      {/* Pagination */}
      {renderPagination()}


    </div>
  );
}
