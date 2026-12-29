import { useMeetingListReturn } from '../hooks/useMeetingListReturn';
/**
 * DashboardPage.tsx
 * Main "Today" view — progressive disclosure layout.
 *
 * Information hierarchy:
 *   Level 1 (Task)      — Compact period/search controls and recent meetings
 *   Level 2 (Disclosure) — Optional digest and derived insights
 *   Level 3 (On-demand) — Full lists and technical diagnostics
 */

import { type KeyboardEvent as ReactKeyboardEvent, useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import {
  ChevronDown,
  ChevronRight,
  FileAudio,
  Info,
  ListChecks,
  Mic,
  Search,
  ShieldAlert,
  Sparkles,
  Target,
} from 'lucide-react';
import { ApiClient, Meeting } from '../api/apiClient';
import { workspaceCache } from '../api/queryCache';
import { useDemoData } from '../features/demo/useDemoData';
import { Button } from '../components/ui/Button';
import { Dialog, DialogContent, DialogHeader, DialogBody } from '../components/ui/Dialog';
import { TaskProcessingLoader } from '../components/workspace/TaskProcessingLoader';
import { InsightDetailDialog, InsightTab } from '../components/workspace/InsightDetailDialog';
import { MeetingSearchDialog } from '../components/workspace/MeetingSearchDialog';
import {
  DigestPanel,
  EmptyState,
  MeetingCard,
  SectionHeader,
} from '../components/workspace/MeetingWorkspace';
import { EmptyStateHero } from '../components/ui/EmptyStateHero';
import {
  type InsightItem,
  TimeRangeState,
  extractActionItems,
  extractDecisions,
  extractDigest,
  extractRisks,
  formatTimeRangeLabel,
  isWithinTimeRange,
  meetingTitle,
  resolveTimeRange,
  sortByNewest,
  sourceFromMeeting,
  uniqueInsightItems,
} from '../utils/meetingInsights';
import { useTranslation } from '../i18n/i18n';
import { cn } from '../utils/cn';
import { useToast } from '../context/ToastContext';
import { recordingTranscriptionRoute } from '../utils/transcriptionRoute';

const DASHBOARD_MEETINGS_KEY = 'meetings:summary:120';
const loadDashboardMeetings = (signal: AbortSignal) => ApiClient.listMeetingSummaries(120, signal);

// Keep only the selected dates in this window. A reload starts at Today.
let lastDashboardRange: TimeRangeState = { mode: 'today' };

interface DashboardPageProps {
  navigateTo: (page: string, detail?: string | null, fromSearch?: boolean) => void;
  restoreSearch?: boolean;
  demoMode?: boolean;
  onActivateDemo?: () => void;
}

function ViewAllLink({ onClick, label }: { onClick: () => void; label: string }) {
  return (
    <button type="button" onClick={onClick} className="view-all-link">
      {label}
      <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
    </button>
  );
}

function DashboardInsights({
  id, title, icon, items, empty, viewAll, onViewAll, onSource, tooltip,
}: {
  id: 'open-actions' | 'decision-log' | 'risk-panel';
  title: string;
  icon: typeof ListChecks;
  items: InsightItem[];
  empty: string;
  viewAll: string;
  onViewAll: () => void;
  onSource: (meetingId: string) => void;
  tooltip?: string;
}) {
  const { lang, t } = useTranslation();
  return (
    <section
      className={cn(
        'flex min-w-0 flex-col gap-2',
        id === 'open-actions' ? 'theme-tasks' : id === 'decision-log' ? 'theme-decisions' : 'theme-risks',
      )}
      data-tour={id}
      aria-label={title}
    >
      <SectionHeader icon={icon} title={title} tooltip={tooltip} />
      {items.length === 0 ? (
        <p className="text-xs text-text-muted">{empty}</p>
      ) : (
        <>
          <ul className="space-y-2">
            {items.slice(0, id === 'open-actions' ? 3 : 2).map((item) => {
              const metadata = [
                item.owner,
                item.dueDate && `${t('workspace.dueDateLabel')} ${item.dueDate}`,
                item.priority || item.severity,
              ].filter(Boolean).join(' · ');
              return (
                <li key={item.id}>
                  <button
                    type="button"
                    className="group w-full rounded-lg px-2 py-2 text-left hover:bg-bg-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-border-focus"
                    onClick={() => onSource(item.sourceId)}
                  >
                    <span className="line-clamp-2 break-words text-sm font-medium leading-snug text-text-primary">{item.text}</span>
                    {metadata && <span className="mt-1 block break-words text-xs text-text-secondary">{metadata}</span>}
                    <span className="mt-1 flex items-center text-xs text-[var(--cr-source)] group-hover:underline">
                      <span className="sr-only">{lang === 'it' ? 'Apri riunione' : 'Open meeting'} </span>
                      <span className="truncate">{item.sourceTitle}</span>
                      <ChevronRight className="h-3 w-3 shrink-0" aria-hidden="true" />
                    </span>
                  </button>
                </li>
              );
            })}
          </ul>
          <div className="px-2">
            <ViewAllLink onClick={onViewAll} label={viewAll} />
          </div>
        </>
      )}
    </section>
  );
}

export default function DashboardPage({
  navigateTo,
  restoreSearch = false,
  demoMode = false,
  onActivateDemo,
}: DashboardPageProps) {
  const demo = useDemoData(demoMode);
  const { t, lang } = useTranslation();
  const { showToast } = useToast();
  const [loading, setLoading] = useState(() => !demoMode && workspaceCache.peek(DASHBOARD_MEETINGS_KEY) === undefined);
  const [meetings, setMeetings] = useState<Meeting[]>(() => demo ? demo.getDemoMeetings(lang) : workspaceCache.peek<{ items: Meeting[] }>(DASHBOARD_MEETINGS_KEY)?.items || []);
  const refreshMeetings = useRef<() => Promise<void>>(async () => undefined);
  const [timeRange, setTimeRange] = useState<TimeRangeState>(() => demoMode ? { mode: 'today' } : lastDashboardRange);
  useEffect(() => {
    if (!demoMode) lastDashboardRange = timeRange;
  }, [demoMode, timeRange]);
  const [isDropdownOpen, setIsDropdownOpen] = useState(false);
  const [isSearchOpen, setIsSearchOpen] = useState(restoreSearch);
  const [dropdownCoords, setDropdownCoords] = useState<{ top: number; left: number } | null>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const periodMenuRef = useRef<HTMLDivElement>(null);

  const [editingRecordingId, setEditingRecordingId] = useState<string | null>(null);
  const [editTitleValue, setEditTitleValue] = useState('');

  const [insightDialogOpen, setInsightDialogOpen] = useState(false);
  const [insightDialogTab, setInsightDialogTab] = useState<InsightTab>('actions');
  const [libraryView, setLibraryView] = useState<'active' | 'archived' | undefined>(
    restoreSearch ? undefined : 'active',
  );
  const openLibrary = () => {
    setLibraryView('active');
    setIsSearchOpen(true);
  };
  const [techDetailsOpen, setTechDetailsOpen] = useState(false);

  useEffect(() => {
    if (isDropdownOpen && triggerRef.current) {
      const rect = triggerRef.current.getBoundingClientRect();
      setDropdownCoords({ top: rect.bottom + window.scrollY, left: rect.left + window.scrollX });
    }
  }, [isDropdownOpen]);

  useEffect(() => {
    if (!isDropdownOpen) return;
    const frame = window.requestAnimationFrame(() => {
      periodMenuRef.current
        ?.querySelector<HTMLButtonElement>('[role="menuitemradio"][aria-checked="true"]')
        ?.focus();
    });
    return () => window.cancelAnimationFrame(frame);
  }, [isDropdownOpen]);

  const rangeOptions = useMemo(() => [
    { mode: 'today' as const, label: lang === 'it' ? 'Oggi' : 'Today' },
    { mode: 'last3' as const, label: lang === 'it' ? 'Ultimi 3 giorni' : 'Last 3 days' },
    { mode: 'week' as const, label: lang === 'it' ? 'Settimana' : 'This week' },
    { mode: 'custom' as const, label: lang === 'it' ? 'Range custom' : 'Custom range' },
  ], [lang]);

  const handlePeriodMenuKeyDown = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    const items = Array.from(
      periodMenuRef.current?.querySelectorAll<HTMLButtonElement>('[role="menuitemradio"]') ?? [],
    );
    if (!items.length) return;

    const currentIndex = Math.max(0, items.indexOf(document.activeElement as HTMLButtonElement));
    let nextIndex = currentIndex;
    if (event.key === 'ArrowDown') nextIndex = (currentIndex + 1) % items.length;
    else if (event.key === 'ArrowUp') nextIndex = (currentIndex - 1 + items.length) % items.length;
    else if (event.key === 'Home') nextIndex = 0;
    else if (event.key === 'End') nextIndex = items.length - 1;
    else if (event.key === 'Escape') {
      event.preventDefault();
      setIsDropdownOpen(false);
      triggerRef.current?.focus();
      return;
    } else {
      return;
    }

    event.preventDefault();
    items[nextIndex]?.focus();
  };

  const selectRange = (mode: TimeRangeState['mode']) => {
    setTimeRange((current) => ({ ...current, mode }));
    setIsDropdownOpen(false);
    window.requestAnimationFrame(() => triggerRef.current?.focus());
  };

  useEffect(() => {
    if (demo) {
      setMeetings(demo.getDemoMeetings(lang));
      setLoading(false);
      return;
    }
    let mounted = true;
    let generation = 0;
    let controller: AbortController | null = null;
    const load = async (force = false) => {
      controller?.abort();
      const request = new AbortController();
      controller = request;
      const current = ++generation;
      const cached = workspaceCache.peek<{ items: Meeting[] }>(DASHBOARD_MEETINGS_KEY);
      setLoading(!cached && !force);
      if (cached) setMeetings(cached.items || []);
      else if (!force) setMeetings([]);
      try {
        const data = await workspaceCache.read(DASHBOARD_MEETINGS_KEY, loadDashboardMeetings, { signal: request.signal, force });
        if (mounted && generation === current) setMeetings(data.items || []);
      } catch (error) {
        if (!request.signal.aborted && mounted && generation === current) {
          console.error('Failed to load meetings:', error);
          const previous = workspaceCache.peek<{ items: Meeting[] }>(DASHBOARD_MEETINGS_KEY);
          setMeetings(previous?.items || []);
        }
      } finally {
        if (mounted && generation === current) setLoading(false);
      }
    };
    refreshMeetings.current = () => load(true);
    const unsubscribe = workspaceCache.subscribe(DASHBOARD_MEETINGS_KEY, event => {
      if (!mounted) return;
      if (event === 'invalidated') {
        void load();
        return;
      }
      if (event === 'removed') {
        ++generation;
        controller?.abort();
        setMeetings([]);
        setLoading(false);
        return;
      }
      const current = workspaceCache.peek<{ items: Meeting[] }>(DASHBOARD_MEETINGS_KEY);
      if (mounted && current) setMeetings(current.items || []);
    });
    void load();
    return () => {
      mounted = false;
      controller?.abort();
      unsubscribe();
      refreshMeetings.current = async () => undefined;
    };
  }, [demo, lang]);

  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        setIsSearchOpen(true);
      }
      if (e.key === 'Escape') setIsDropdownOpen(false);
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, []);

  const resolvedRange = useMemo(() => resolveTimeRange(timeRange), [timeRange]);
  const rangeLabel = useMemo(() => formatTimeRangeLabel(timeRange, lang), [timeRange, lang]);
  const periodMeetings = useMemo(
    () => meetings.filter((meeting) => isWithinTimeRange(meeting.created_at, resolvedRange)),
    [meetings, resolvedRange],
  );

  const sources = useMemo(() => periodMeetings.map(sourceFromMeeting), [periodMeetings]);
  const actionItems = useMemo(
    () => sortByNewest(uniqueInsightItems(sources.flatMap(extractActionItems))).filter((item) => !item.completed),
    [sources],
  );
  const decisions = useMemo(() => sortByNewest(uniqueInsightItems(sources.flatMap(extractDecisions))), [sources]);
  const risks = useMemo(() => sortByNewest(uniqueInsightItems(sources.flatMap(extractRisks))), [sources]);
  const digestItems = useMemo(
    () => sortByNewest(sources.map(extractDigest).filter((item): item is NonNullable<typeof item> => Boolean(item))),
    [sources],
  );

  const analyzingCount = periodMeetings.filter(
    (m) => m.status === 'analyzing' || m.jobs.some((j) => !['completed', 'failed', 'cancelled', 'interrupted'].includes(j.status)),
  ).length;
  const readyCount = periodMeetings.filter((m) => m.status === 'ready').length;
  const hasAnyData = meetings.length > 0;

  const handleRenameClick = (meeting: Meeting) => {
    if (demoMode) return;
    setEditingRecordingId(meeting.recording.id);
    setEditTitleValue(meeting.recording.title || meetingTitle(meeting));
  };

  const handleSaveRename = async (meeting: Meeting) => {
    if (demoMode) return;
    const title = editTitleValue.trim();
    if (!title) {
      showToast(t('transcription.titleEmptyError') || 'Title cannot be empty.', 'error');
      return;
    }
    try {
      setMeetings((prev) =>
        prev.map((m) =>
          m.id === meeting.id ? { ...m, recording: { ...m.recording, title } } : m
        )
      );
      setEditingRecordingId(null);

      await ApiClient.updateRecording(meeting.recording.id, { title });
      showToast(t('transcription.titleSaveSuccess') || 'Title updated successfully', 'success');

    } catch (err: any) {
      showToast(t('transcription.titleSaveError', { error: err.message }) || 'Error updating title', 'error');
      await refreshMeetings.current();
    }
  };

  const { remember } = useMeetingListReturn('today', periodMeetings.slice(0, 3).map(entry => entry.id), !loading, demoMode);

  if (loading) {
    return (
      <div className="py-16">
        <TaskProcessingLoader
          title={t('workspace.loaderDashboardTitle')}
          description={t('workspace.loaderDashboardDesc')}
          steps={[t('workspace.loaderDashboardStep1'), t('workspace.loaderDashboardStep2'), t('workspace.loaderDashboardStep3')]}
          activeStep={1}
          progress={66}
          variant="analysis"
          helperText={t('workspace.loaderLocalHelper')}
        />
      </div>
    );
  }

  const activeOption = rangeOptions.find((opt) => opt.mode === timeRange.mode);
  const activeLabel = activeOption ? activeOption.label : '';

  const searchDialog = (
    <MeetingSearchDialog
      open={isSearchOpen}
      onOpenChange={setIsSearchOpen}
      onOpenMeeting={(id) => navigateTo('meeting', id, true)}
      lang={lang}
      initialView={libraryView}
      demoMeetings={demoMode ? meetings : undefined}
    />
  );

  // The first-run and empty-period surfaces expose the same actions.
  const creationActions = (hero: boolean) => (
    <>
      <Button size={hero ? 'lg' : 'md'} disabled={demoMode} onClick={() => navigateTo('recording')}>
        {hero && <Mic className="h-5 w-5" aria-hidden="true" />}
        {t('dashboard.btnRecord')}
      </Button>
      <Button size={hero ? 'lg' : 'md'} variant="secondary" disabled={demoMode}
        onClick={() => navigateTo('transcription', 'import-audio')}>
        {hero && <FileAudio className="h-5 w-5" aria-hidden="true" />}
        {t('dashboard.btnImport')}
      </Button>
    </>
  );

  if (!hasAnyData && !demoMode) {
    return (
      <>
        <EmptyStateHero
          icon={Mic}
          title={t('demo.emptyTitle')}
          description={t('demo.emptyDesc')}
          primaryAction={creationActions(true)}
          secondaryAction={
            onActivateDemo ? (
              <Button size="lg" variant="secondary" onClick={onActivateDemo}>
                <Sparkles className="h-5 w-5" aria-hidden="true" />
                {t('demo.emptyCtaDemo')}
              </Button>
            ) : undefined
          }
        />
        {searchDialog}
      </>
    );
  }

  return (
    <div className="mx-auto flex w-full max-w-5xl flex-col gap-3">
      <nav className="flex flex-wrap items-center gap-2" aria-label={t('nav.meetings')} data-meetings-view-tabs="true">
        <span aria-current="page" className="rounded-lg border border-accent/40 bg-accent/10 px-3 py-2 text-xs font-semibold text-text-primary">
          {t('nav.home')}
        </span>
        <button
          type="button"
          className="rounded-lg border border-border-subtle px-3 py-2 text-xs font-semibold text-text-secondary hover:bg-bg-hover"
          onClick={() => navigateTo('meetings')}
        >
          {lang === 'it' ? 'Tutte le riunioni' : 'All meetings'}
        </button>
      </nav>
      <section
        data-tour="today-summary"
        className="rounded-xl border border-border-subtle bg-bg-surface px-3 py-2"
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex min-w-0 flex-wrap items-center gap-2">
              <h1 className="sr-only">{t('nav.meetings')} · {rangeLabel}</h1>
              <div className="relative">
                <button
                  ref={triggerRef}
                  type="button"
                  onClick={() => setIsDropdownOpen((open) => !open)}
                  className="flex items-center gap-2 rounded-lg bg-transparent px-0 py-1 text-lg font-semibold text-text-primary outline-none transition-colors hover:text-accent focus-visible:ring-2 focus-visible:ring-border-focus sm:text-xl"
                  aria-haspopup="menu"
                  aria-expanded={isDropdownOpen}
                  data-period-trigger
                  aria-controls={isDropdownOpen ? 'dashboard-period-menu' : undefined}
                  aria-label={lang === 'it' ? `Periodo: ${activeLabel}` : `Period: ${activeLabel}`}
                >
                  <span>{activeLabel}</span>
                  <ChevronDown className="h-4 w-4 shrink-0 text-text-muted" aria-hidden="true" />
                </button>
                {isDropdownOpen && dropdownCoords && createPortal(
                  <>
                    <div
                      className="fixed inset-0 z-40"
                      onMouseDown={() => setIsDropdownOpen(false)}
                      aria-hidden="true"
                    />
                    <div
                      id="dashboard-period-menu"
                      ref={periodMenuRef}
                      role="menu"
                      aria-label={lang === 'it' ? 'Seleziona periodo' : 'Select period'}
                      onKeyDown={handlePeriodMenuKeyDown}
                      style={{ position: 'absolute', top: `${dropdownCoords.top + 6}px`, left: `${dropdownCoords.left}px` }}
                      className="z-50 w-48 rounded-xl border border-border-subtle bg-bg-elevated p-1 shadow-premium"
                    >
                      {rangeOptions.map((option) => (
                        <button
                          key={option.mode}
                          type="button"
                          role="menuitemradio"
                          aria-checked={timeRange.mode === option.mode}
                          onClick={() => selectRange(option.mode)}
                          className={`w-full rounded-lg px-3 py-2 text-left text-xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-border-focus ${
                            timeRange.mode === option.mode
                              ? 'bg-accent/15 text-accent'
                              : 'text-text-secondary hover:bg-bg-hover hover:text-text-primary'
                          }`}
                        >
                          {option.label}
                        </button>
                      ))}
                    </div>
                  </>,
                  document.body,
                )}
              </div>

              {timeRange.mode === 'custom' && (
                <div className="flex items-center gap-1.5 text-xs">
                  <input
                    type="date"
                    value={timeRange.startDate || ''}
                    onChange={(e) => setTimeRange({ ...timeRange, startDate: e.target.value })}
                    aria-label={lang === 'it' ? 'Data iniziale' : 'Start date'}
                    className="h-8 rounded-lg border border-border-subtle bg-bg-elevated px-2 text-xs text-text-primary outline-none focus:border-border-focus focus:ring-1 focus:ring-border-focus"
                  />
                  <span className="text-text-muted" aria-hidden="true">–</span>
                  <input
                    type="date"
                    value={timeRange.endDate || ''}
                    onChange={(e) => setTimeRange({ ...timeRange, endDate: e.target.value })}
                    aria-label={lang === 'it' ? 'Data finale' : 'End date'}
                    className="h-8 rounded-lg border border-border-subtle bg-bg-elevated px-2 text-xs text-text-primary outline-none focus:border-border-focus focus:ring-1 focus:ring-border-focus"
                  />
                </div>
              )}

            </div>
            <div className="flex flex-wrap items-center gap-2">
              {periodMeetings.length > 0 && !demoMode && (
                <Button size="sm" onClick={() => navigateTo('recording')} data-record-shortcut>
                  <Mic className="h-4 w-4" aria-hidden="true" />
                  {t('dashboard.btnRecord')}
                </Button>
              )}
              <button
                type="button"
                onClick={() => setIsSearchOpen(true)}
                aria-label={t('dashboard.searchPlaceholder')}
                className="pressable inline-flex items-center gap-2 rounded-lg border border-border-subtle px-3 py-2 text-sm text-text-secondary transition-colors hover:border-border-focus hover:bg-bg-hover hover:text-text-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-border-focus"
              >
                <Search className="h-4 w-4" aria-hidden="true" />
                {t('dashboard.searchPlaceholder')}
              </button>
            </div>
        </div>
      </section>

      <div className="flex min-w-0 flex-col gap-4">
        <div className="flex min-w-0 flex-col gap-4">
          <section className="surface-primary flex flex-col gap-3 rounded-2xl p-4 theme-audio" data-tour="today-meetings">
            <div className="flex items-center justify-between gap-3">
              <SectionHeader
                icon={FileAudio}
                title={`${t('dashboard.meetingsTitle')} · ${periodMeetings.length}`}
                tooltip={t('dashboard.meetingsTooltip')}
              />
              {periodMeetings.length > 3 && (
                <ViewAllLink
                  onClick={openLibrary}
                  label={t('demo.viewAllMeetings')}
                />
              )}
            </div>

            {periodMeetings.length === 0 ? (
              <EmptyState
                icon={Mic}
                title={timeRange.mode === 'today' ? t('dashboard.emptyMeetingsTodayTitle') : t('dashboard.emptyMeetingsTitle')}
                description={t('dashboard.emptyMeetingsDesc')}
                className="mx-auto w-full max-w-md py-6"
                action={
                  <div className="flex flex-wrap justify-center gap-2">
                    {creationActions(false)}
                  </div>
                }
              />
            ) : (
              <div className="divide-y divide-border-subtle">
                {periodMeetings.slice(0, 3).map((meeting) => (
                  <MeetingCard
                    key={meeting.id}
                    meeting={meeting}
                    lang={lang}
                    onOpen={() => { remember(meeting.id); navigateTo('meeting', meeting.id); }}
                    onTranscribe={() => navigateTo('transcription', recordingTranscriptionRoute(meeting.recording.id))}
                    isEditing={editingRecordingId === meeting.recording.id}
                    editTitleValue={editTitleValue}
                    setEditTitleValue={setEditTitleValue}
                    onRename={() => handleRenameClick(meeting)}
                    onSaveRename={() => handleSaveRename(meeting)}
                    onCancelRename={() => setEditingRecordingId(null)}
                    demoMode={demoMode}
                  />
                ))}
              </div>
            )}
          </section>
          {digestItems.length > 0 && (
            <details data-today-digest="true" className="rounded-xl border border-border-subtle bg-bg-surface/40">
              <summary className="cursor-pointer select-none px-4 py-3 text-sm font-medium text-text-secondary hover:text-text-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-border-focus">
                {t('dashboard.digestTitle')} ({digestItems.length})
              </summary>
              <div className="px-3 pb-3">
                <DigestPanel items={digestItems.slice(0, 2)} title={t('dashboard.digestTitle')} />
              </div>
            </details>
          )}
        </div>
        {periodMeetings.length > 0 && (
          <div className="grid min-w-0 gap-4 rounded-2xl border border-border-subtle bg-bg-surface p-4 lg:grid-cols-3">
            <DashboardInsights
              id="open-actions"
              icon={ListChecks}
              title={t('dashboard.statOpenActions')}
              tooltip={t('dashboard.openActionsTooltip')}
              items={actionItems}
              empty={t('workspace.emptyActionsTitle')}
              viewAll={t('demo.viewAllActions')}
              onViewAll={() => { setInsightDialogTab('actions'); setInsightDialogOpen(true); }}
              onSource={(id) => navigateTo('meeting', id)}
            />
            <DashboardInsights
              id="decision-log"
              icon={Target}
              title={t('dashboard.decisionsTitle')}
              tooltip={t('dashboard.decisionsTooltip')}
              items={decisions}
              empty={t('workspace.emptyDecisionsTitle')}
              viewAll={t('demo.viewAllDecisions')}
              onViewAll={() => { setInsightDialogTab('decisions'); setInsightDialogOpen(true); }}
              onSource={(id) => navigateTo('meeting', id)}
            />
            <DashboardInsights
              id="risk-panel"
              icon={ShieldAlert}
              title={t('dashboard.risksTitle')}
              tooltip={t('dashboard.risksDesc')}
              items={risks}
              empty={t('workspace.emptyRisksTitle')}
              viewAll={t('demo.viewAllRisks')}
              onViewAll={() => { setInsightDialogTab('risks'); setInsightDialogOpen(true); }}
              onSource={(id) => navigateTo('meeting', id)}
            />
          </div>
        )}
      </div>

      <button
        type="button"
        onClick={() => setTechDetailsOpen(true)}
        className="flex items-center gap-1.5 self-start rounded-lg px-2 py-2 text-xs text-text-muted hover:text-text-primary focus-visible:ring-2 focus-visible:ring-border-focus"
      >
        <Info className="h-4 w-4" aria-hidden="true" />
        {lang === 'it' ? 'Dettagli tecnici' : 'Technical status'}
      </button>

      <InsightDetailDialog
        dataTour="insight-detail-dialog-content"
        open={insightDialogOpen}
        onOpenChange={setInsightDialogOpen}
        initialTab={insightDialogTab}
        actions={actionItems}
        decisions={decisions}
        risks={risks}
      />

      <Dialog open={techDetailsOpen} onOpenChange={setTechDetailsOpen}>
        <DialogContent size="sm" dataTour="tech-details-dialog-content">
          <DialogHeader
            title={t('workspace.advancedTitle')}
            description={t('workspace.advancedDesc')}
          />
          <DialogBody>
            <p className="mb-4 rounded-lg border border-border-subtle bg-bg-glass px-3 py-2 text-xs leading-relaxed text-text-muted">
              {t('workspace.advancedHelper')}
            </p>
            <dl className="grid grid-cols-[140px_minmax(0,1fr)] gap-3 text-xs">
              <dt className="text-text-muted">{t('dashboard.techLoaded')}</dt>
              <dd className="font-semibold text-text-secondary">{meetings.length}</dd>
              <dt className="text-text-muted">{t('dashboard.techFiltered')}</dt>
              <dd className="font-semibold text-text-secondary">{periodMeetings.length}</dd>
              <dt className="text-text-muted">{t('dashboard.techReady')}</dt>
              <dd className="font-semibold text-text-secondary">{readyCount}</dd>
              <dt className="text-text-muted">{t('dashboard.techActive')}</dt>
              <dd className="font-semibold text-text-secondary">{analyzingCount}</dd>
              <dt className="text-text-muted">{t('dashboard.techRange')}</dt>
              <dd className="truncate font-semibold text-text-secondary">{rangeLabel}</dd>
            </dl>
          </DialogBody>
        </DialogContent>
      </Dialog>

      {searchDialog}
    </div>
  );
}
