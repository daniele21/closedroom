import { PrivacyCenter } from './components/workspace/PrivacyCenter';
import { useActivities } from './hooks/useActivities';
import { lazy, Suspense, type KeyboardEvent as ReactKeyboardEvent, useEffect, useRef, useState } from 'react';
import {
  AudioWaveform,
  ListTodo,
  BarChart3,
  ChevronDown,
  FolderKanban,
  Languages,
  Plus,
  Moon,
  Palette,
  PlayCircle,
  Settings,
  Sparkles,
  Sun,
} from 'lucide-react';
import { I18nProvider, useTranslation } from './i18n/i18n';
import { ToastProvider, useToast } from './context/ToastContext';
import { ApiClient } from './api/apiClient';
import { workspaceCache } from './api/queryCache';
import { resetWorkspaceScope } from './api/workspaceInvalidation';
import { prefetchProjectSummaries } from './features/projects/projectQueries';
import { HEALTH_CHECK_INTERVAL_MS } from './api/config';
import DashboardPage from './pages/DashboardPage';
import MeetingsPage from './pages/MeetingsPage';
import NewRecordingPage from './pages/NewRecordingPage';
import { Badge } from './components/ui/Badge';
import { Button } from './components/ui/Button';
import { DemoBanner } from './components/ui/DemoBanner';
import { TOUR_STEPS, TourStepId, tourStepIndex } from './features/tour/tourSteps';
import { Dialog, DialogTrigger } from './components/ui/Dialog';
import { NewItemDialog } from './components/workspace/NewItemDialog';
import { nextOrigin, readOrigin, type WorkspaceOrigin } from './utils/workspaceOrigin';
import { parseRecordingTranscriptionRoute, transcriptionSourceForPath } from './utils/transcriptionRoute';
import './workspace.css';

const TourOverlay = lazy(() => import('./features/tour/TourOverlay'));
const TourRecordingMock = lazy(() => import('./features/tour/TourRecordingMock'));
const ActivitiesPage = lazy(() => import('./pages/ActivitiesPage'));
const TranscriptionPage = lazy(() => import('./pages/TranscriptionPage'));
const loadProjectsPage = () => import('./pages/ProjectsPage');
const ProjectsPage = lazy(loadProjectsPage);
const AnalysisPage = lazy(() => import('./pages/AnalysisPage'));
const SettingsPage = lazy(() => import('./pages/SettingsPage'));
const RecordingOverlayPage = lazy(() => import('./pages/RecordingOverlayPage'));
const MeetingDetailPage = lazy(() => import('./pages/MeetingDetailPage'));

// Links and in-app navigation must agree on which routes create a recording.
// A saved recording always opens its meeting. Only auto/<token> is a native handoff.
const workspacePages = new Set([
  'home', 'meetings', 'recording', 'transcription', 'projects', 'analysis',
  'settings', 'overlay', 'activities', 'meeting',
]);

function resolveWorkspaceRoute(name: string, detail: string | null) {
  const pageName = name === 'record' ? 'recording'
    : name === 'transcribe' ? 'transcription'
    : workspacePages.has(name) ? name : 'home';
  const legacySavedRecording = pageName === 'recording' && !!detail && !detail.startsWith('auto/');
  return { route: legacySavedRecording ? 'meeting' : pageName, legacySavedRecording };
}

function MainApp() {
  const { t, lang, setLang } = useTranslation();
  const { showToast } = useToast();

  const [activePage, setActivePage] = useState<string>('home');
  const [serverOnline, setServerOnline] = useState(false);
  const [defaultModel, setDefaultModel] = useState('');
  const [theme, setTheme] = useState<'dark' | 'light'>('dark');
  const [followSystem, setFollowSystem] = useState(() => localStorage.getItem('theme') === 'system');
  const [moreOpen, setMoreOpen] = useState(false);
  const [brandLogoFailed, setBrandLogoFailed] = useState(false);
  const [routeDetail, setRouteDetail] = useState<string | null>(null);
  const meetingOriginRef = useRef<WorkspaceOrigin>('meetings');
  const [projectContext, setProjectContext] = useState('');
  const [createOpen, setCreateOpen] = useState(false);
  const [restoreSearch, setRestoreSearch] = useState(false);
  const [tourStep, setTourStep] = useState<TourStepId | null>(null);
  const [tourReturnHash, setTourReturnHash] = useState('');
  const focusLastMenuItem = useRef(false);
  const moreTriggerRef = useRef<HTMLButtonElement | null>(null);
  const moreMenuRef = useRef<HTMLDivElement | null>(null);
  const [demoMode, setDemoMode] = useState(() => {
    const urlParams = new URLSearchParams(window.location.search);
    return urlParams.get('demo') === 'true' || localStorage.getItem('demoMode') === 'true';
  });
  const isDemoActive = demoMode || Boolean(tourStep);
  const activities = useActivities(!isDemoActive && activePage !== 'overlay');
  const hoverTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const hoverRequest = useRef<AbortController | null>(null);
  const prefetchBlocked = isDemoActive || !serverOnline || activities.loading || activities.stale
    || activities.activeCount > 0 || activities.active_count > 0 || activities.capture_blocked
    || activePage === 'recording' || activePage === 'overlay';

  const cancelProjectIntent = () => {
    if (hoverTimer.current !== null) clearTimeout(hoverTimer.current);
    hoverTimer.current = null;
    hoverRequest.current?.abort();
    hoverRequest.current = null;
  };

  const startProjectIntent = () => {
    if (prefetchBlocked || document.hidden || activePage === 'projects') return;
    cancelProjectIntent();
    const controller = new AbortController();
    hoverRequest.current = controller;
    hoverTimer.current = setTimeout(() => {
      hoverTimer.current = null;
      void loadProjectsPage().catch(() => undefined);
      void prefetchProjectSummaries(controller.signal);
    }, 180);
  };

  // Speculation yields to recording and AI work; explicit navigation still loads.
  useEffect(() => {
    const update = () => {
      const blocked = prefetchBlocked || document.hidden;
      workspaceCache.setPrefetchBlocked(blocked);
      if (blocked) cancelProjectIntent();
    };
    update();
    document.addEventListener('visibilitychange', update);
    return () => {
      document.removeEventListener('visibilitychange', update);
      cancelProjectIntent();
    };
  }, [prefetchBlocked]);

  useEffect(() => {
    if (prefetchBlocked || (activePage !== 'home' && activePage !== 'meetings')) return;
    const controller = new AbortController();
    // Wait until the first visible view has had time to paint.
    const timer = setTimeout(() => {
      if (!document.hidden) void prefetchProjectSummaries(controller.signal);
    }, 650);
    return () => { clearTimeout(timer); controller.abort(); };
  }, [prefetchBlocked, activePage]);

  const navigateTo = (page: string, detail: string | null = null, fromSearch = false) => {
    const { route } = resolveWorkspaceRoute(page, detail);
    const target = detail ? `#${route}/${detail}` : `#${route}`;
    if (window.location.hash === target) return;
    if (route === 'projects' && !prefetchBlocked && !document.hidden) void prefetchProjectSummaries();
    const history = window.history;
    if (fromSearch) history.replaceState({ ...history.state, reopenSearch: true }, '');
    const returning = (activePage === 'meeting' || activePage === 'recording' || (activePage === 'analysis' && routeDetail?.startsWith('run/'))) && route === meetingOriginRef.current && !detail;
    if (returning && history.state?.directOrigin === route) {
      history.back();
      return;
    }
    const origin = nextOrigin(activePage, meetingOriginRef.current);
    const fromOrigin = activePage === origin && !routeDetail;
    const activityResult = activePage === 'activities' && route === 'analysis' && detail?.startsWith('run/');
    const directOrigin = fromOrigin && (activityResult || route === 'meeting' || (route === 'recording' && !detail)) ? origin : undefined;
    const redirect = activePage === 'transcription' && route === 'meeting'
      && !parseRecordingTranscriptionRoute(routeDetail) && !transcriptionSourceForPath(routeDetail);
    // Replace completed setup so Back cannot reopen the form or replay a native intent.
    if (activePage === 'recording' && route === 'meeting') {
      history.replaceState({ origin, directOrigin: history.state?.directOrigin }, '', target);
    } else if (redirect) history.replaceState({ origin }, '', target);
    else if (route === 'settings' && activePage !== 'recording') history.pushState({ origin, settingsReturn: true }, '', target);
    else history.pushState({ origin, directOrigin }, '', target);
    window.dispatchEvent(new HashChangeEvent('hashchange'));
    if (tourStep === 'today-to-projects' && route === 'projects') {
      const nextStep = TOUR_STEPS[tourStepIndex(tourStep) + 1];
      if (nextStep?.id === 'project-sidebar') setTourStep(nextStep.id);
    }
  };

  const activateDemo = async () => {
    try {
      await ApiClient.populateMockData(lang);
      resetWorkspaceScope();
      // A demo reload may remember a list destination, never a private detail or capture token.
      sessionStorage.setItem('demoReturnPage', nextOrigin(activePage, meetingOriginRef.current));
      setDemoMode(true);
      localStorage.setItem('demoMode', 'true');
      showToast(t('help.mockDataSuccess'), 'success');
      navigateTo('home');
      window.location.reload();
    } catch (err: any) {
      showToast(err.message || 'Error populating mock data', 'error');
    }
  };

  const exitDemo = async () => {
    try {
      await ApiClient.clearMockData();
      resetWorkspaceScope();
      setDemoMode(false);
      localStorage.setItem('demoMode', 'false');
      showToast(t('common.exitDemoSuccess'), 'info');
      const origin = readOrigin({ origin: sessionStorage.getItem('demoReturnPage') || 'home' });
      sessionStorage.removeItem('demoReturnPage');
      const destination = new URL(window.location.href);
      destination.searchParams.delete('demo');
      destination.hash = origin;
      window.history.replaceState(null, '', destination);
      window.location.reload();
    } catch (err: any) {
      showToast(err.message || 'Error clearing mock data', 'error');
    }
  };

  useEffect(() => {
    const handleHashChange = () => {
      const hash = window.location.hash.replace('#', '');
      const parts = hash.split('/');
      const pageName = parts[0];
      const detail = parts.slice(1).join('/');
      const { route, legacySavedRecording } = resolveWorkspaceRoute(pageName, detail);
      if (legacySavedRecording) {
        // Replace, do not add a duplicate history entry for old bookmarked URLs.
        window.history.replaceState(null, '', `#meeting/${detail}`);
      }
      meetingOriginRef.current = readOrigin(window.history.state);
      const reopen = pageName === 'home' && window.history.state?.reopenSearch === true;
      setRestoreSearch(reopen);
      if (reopen) window.history.replaceState({ ...window.history.state, reopenSearch: false }, '');
      setCreateOpen(false);
      setActivePage(route);
      setRouteDetail(detail || null);
      setMoreOpen(false);
    };

    window.addEventListener('hashchange', handleHashChange);
    if (!window.location.hash) window.location.hash = '#home';
    else handleHashChange();
    return () => window.removeEventListener('hashchange', handleHashChange);
  }, []);

  const startTour = () => {
    resetWorkspaceScope();
    workspaceCache.setPrefetchBlocked(true);
    setTourReturnHash(window.location.hash || '#home');
    const firstStep = TOUR_STEPS[0];
    setTourStep(firstStep.id);
    navigateTo(firstStep.route);
  };

  const advanceTour = () => {
    if (!tourStep) return;
    const nextStep = TOUR_STEPS[tourStepIndex(tourStep) + 1];
    if (!nextStep) return;
    setTourStep(nextStep.id);
    navigateTo(nextStep.route);
  };

  const retreatTour = () => {
    if (!tourStep) return;
    const previousStep = TOUR_STEPS[tourStepIndex(tourStep) - 1];
    if (!previousStep) return;
    setTourStep(previousStep.id);
    navigateTo(previousStep.route);
  };

  const closeTour = () => {
    resetWorkspaceScope();
    const returnHash = tourReturnHash;
    setTourStep(null);
    setTourReturnHash('');
    if (returnHash) window.location.hash = returnHash;
  };

  useEffect(() => {
    const system = window.matchMedia('(prefers-color-scheme: dark)');
    const sync = () => {
      const dark = followSystem ? system.matches : localStorage.getItem('theme') !== 'light';
      const resolved = dark ? 'dark' : 'light';
      document.documentElement.setAttribute('data-theme', resolved);
      setTheme(resolved);
    };
    sync();
    if (followSystem) system.addEventListener('change', sync);
    return () => system.removeEventListener('change', sync);
  }, [followSystem]);

  const toggleTheme = () => {
    setFollowSystem(false);
    const next = theme === 'dark' ? 'light' : 'dark';
    document.documentElement.setAttribute('data-theme', next);
    localStorage.setItem('theme', next);
    setTheme(next);
  };

  useEffect(() => {
    const checkHealth = async () => {
      if (isDemoActive) return;
      try {
        const data = await ApiClient.health();
        setServerOnline(true);
        setDefaultModel(data.default_model.split('/').pop() || '');
      } catch {
        setServerOnline(false);
      }
    };

    const refreshWhenVisible = () => {
      if (!document.hidden) void checkHealth();
    };

    void checkHealth();
    const interval = setInterval(checkHealth, HEALTH_CHECK_INTERVAL_MS);
    window.addEventListener('focus', refreshWhenVisible);
    document.addEventListener('visibilitychange', refreshWhenVisible);
    return () => {
      clearInterval(interval);
      window.removeEventListener('focus', refreshWhenVisible);
      document.removeEventListener('visibilitychange', refreshWhenVisible);
    };
  }, [isDemoActive]);

  useEffect(() => {
    if (!moreOpen) return;
    const dismissOutside = (event: Event) => {
      if (event.target instanceof Node && !moreMenuRef.current?.contains(event.target)
        && !moreTriggerRef.current?.contains(event.target)) setMoreOpen(false);
    };
    document.addEventListener('click', dismissOutside);
    document.addEventListener('focusin', dismissOutside);
    focusMenuEdge(focusLastMenuItem.current);
    return () => {
      document.removeEventListener('click', dismissOutside);
      document.removeEventListener('focusin', dismissOutside);
    };
  }, [moreOpen]);

  function menuItems() {
    return Array.from(
      moreMenuRef.current?.querySelectorAll<HTMLButtonElement>('button[role^="menuitem"]:not(:disabled)') ?? [],
    );
  }

  function focusMenuEdge(last: boolean) {
    const items = menuItems();
    items[last ? items.length - 1 : 0]?.focus();
  }

  const closeMenu = () => {
    setMoreOpen(false);
    moreTriggerRef.current?.focus();
  };

  const handleMoreMenuKeyDown = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    if (event.key === 'Tab') {
      // Let the browser continue from the trigger in either direction.
      closeMenu();
      return;
    }
    const items = menuItems();
    if (!items.length) return;

    const currentIndex = Math.max(0, items.indexOf(document.activeElement as HTMLButtonElement));
    let nextIndex = currentIndex;
    if (event.key === 'ArrowDown') nextIndex = (currentIndex + 1) % items.length;
    else if (event.key === 'ArrowUp') nextIndex = (currentIndex - 1 + items.length) % items.length;
    else if (event.key === 'Home') nextIndex = 0;
    else if (event.key === 'End') nextIndex = items.length - 1;
    else if (event.key === 'Escape') {
      event.preventDefault();
      closeMenu();
      return;
    } else return;

    event.preventDefault();
    items[nextIndex]?.focus();
  };

  const renderPage = () => {
    switch (activePage) {
      case 'home':
        return (
          <DashboardPage
            restoreSearch={restoreSearch}
            navigateTo={navigateTo}
            demoMode={isDemoActive}
            onActivateDemo={!isDemoActive ? activateDemo : undefined}
          />
        );
      case 'meetings':
        return <MeetingsPage navigateTo={navigateTo} demoMode={isDemoActive} />;
      case 'activities':
        return <ActivitiesPage activities={activities} navigateTo={navigateTo} />;
      case 'meeting':
        return <MeetingDetailPage
          recordingId={routeDetail}
          navigateTo={navigateTo}
          onBack={() => navigateTo(meetingOriginRef.current)}
          backLabel={meetingOriginRef.current === 'activities' ? t('nav.activities') :
            meetingOriginRef.current === 'analysis' ? (lang === 'it' ? 'Documenti' : 'Documents') :
            meetingOriginRef.current === 'projects' ? t('nav.projects') : meetingOriginRef.current === 'meetings' ? t('nav.meetings') : t('nav.home')}
          demoMode={isDemoActive}
        />;
      case 'recording':
        if (isDemoActive) return <TourRecordingMock />;
        return <NewRecordingPage
          navigateTo={navigateTo}
          initialProject={routeDetail ? '' : projectContext}
          onCancel={() => navigateTo(meetingOriginRef.current)}
          autoStartToken={routeDetail?.startsWith('auto/') ? routeDetail.slice(5) : undefined}
        />;
      case 'transcription':
        return <TranscriptionPage detailPath={routeDetail} navigateTo={navigateTo} demoMode={isDemoActive} />;
      case 'projects':
        return <ProjectsPage onProjectChange={setProjectContext} navigateTo={navigateTo} demoMode={isDemoActive} />;
      case 'analysis':
        return <AnalysisPage detailId={routeDetail} navigateTo={navigateTo} demoMode={isDemoActive} />;
      case 'settings':
        return <SettingsPage onReturn={() => {
          if (window.history.state?.settingsReturn) window.history.back();
          else navigateTo('home');
        }} />;
      default:
        return (
          <DashboardPage
            restoreSearch={restoreSearch}
            navigateTo={navigateTo}
            demoMode={isDemoActive}
            onActivateDemo={!isDemoActive ? activateDemo : undefined}
          />
        );
    }
  };

  if (activePage === 'overlay') {
    return (
      <Suspense fallback={<div className="p-6 text-sm text-text-muted" role="status">{t('common.loading')}</div>}>
        <RecordingOverlayPage />
      </Suspense>
    );
  }

  const meetingFromProject = activePage === 'meeting' && meetingOriginRef.current === 'projects';
  const todayActive = activePage === 'home' || activePage === 'meetings' || (activePage === 'meeting' && !meetingFromProject);
  const navItems = [
    { id: 'home', label: t('nav.meetings'), icon: BarChart3, active: todayActive },
    { id: 'projects', label: t('nav.projects'), icon: FolderKanban, active: activePage === 'projects' || meetingFromProject },

  ];

  return (
    <div className="app-chrome min-h-screen">
      <div className="workspace-shell">
        <aside className="workspace-rail" aria-label={t('header.subtitle')}>
          <button
            type="button"
            onClick={() => navigateTo('home')}
            className="workspace-brand group"
            aria-label="ClosedRoom"
          >
            <span className="brand-mark brand-mark-compact" aria-hidden="true">
              <span className="brand-mark-halo" />
              {!brandLogoFailed ? (
                <>
                  <img
                    src="/logo-dark.png"
                    alt=""
                    className="brand-logo brand-logo-dark"
                    onError={() => setBrandLogoFailed(true)}
                  />
                  <img
                    src="/logo-light.png"
                    alt=""
                    className="brand-logo brand-logo-light"
                    onError={() => setBrandLogoFailed(true)}
                  />
                </>
              ) : (
                <span className="brand-logo-fallback" data-brand-logo-fallback="true">
                  <AudioWaveform aria-hidden="true" />
                </span>
              )}
            </span>
            <span className="workspace-brand-copy">
              <strong>ClosedRoom</strong>
              <span>{t('header.subtitle')}</span>
            </span>
          </button>

          <Dialog open={createOpen} onOpenChange={setCreateOpen}>
            <DialogTrigger asChild>
              <Button
                data-tour="new-meeting-btn"
                size="md"
                disabled={isDemoActive}
                aria-label={lang === 'it' ? 'Nuovo' : 'New'}
                title={isDemoActive ? t('dashboard.demoReadonlyHint') : t('header.newMeeting')}
                className="workspace-new-meeting"
              >
                <Plus className="h-4 w-4" aria-hidden="true" />
                <span>{lang === 'it' ? 'Nuovo' : 'New'}</span>
              </Button>
            </DialogTrigger>
            <NewItemDialog project={projectContext} navigate={(page, detail) => { setCreateOpen(false); navigateTo(page, detail); }} />
          </Dialog>

          <nav className="workspace-primary-nav" aria-label={t('header.subtitle')}>
            {navItems.map((item) => (
              <button
                key={item.id}
                aria-label={item.label}
                type="button"
                data-tour={`nav-${item.id}`}
                onClick={() => navigateTo(item.id === 'home' ? 'meetings' : item.id)}
                onPointerEnter={item.id === 'projects' ? startProjectIntent : undefined}
                onPointerLeave={item.id === 'projects' ? cancelProjectIntent : undefined}
                onFocus={item.id === 'projects' ? startProjectIntent : undefined}
                onBlur={item.id === 'projects' ? cancelProjectIntent : undefined}
                className={`workspace-nav-item ${item.active ? 'is-active' : ''}`}
                aria-current={item.active ? 'page' : undefined}
              >
                <item.icon className="h-[18px] w-[18px]" aria-hidden="true" />
                <span>{item.label}</span>
                {item.id === 'activities' && activities.activeCount > 0 && <Badge>{activities.activeCount}</Badge>}
              </button>
            ))}
          </nav>

          <div className="workspace-rail-spacer" />

          {!isDemoActive && (
            <div className="workspace-runtime-status" title={serverOnline ? `${t('header.statusOnline')} · ${defaultModel}` : t('header.statusOffline')}>
              <Badge variant={serverOnline ? 'online' : 'offline'}>
                {serverOnline ? t('header.statusOnline') : t('header.statusOffline')}
              </Badge>
              {serverOnline && defaultModel && <span className="workspace-runtime-model">{defaultModel}</span>}
            </div>
          )}

          <div className="more-menu-container workspace-utility-wrap">
            {!isDemoActive && <PrivacyCenter onSettings={activePage === 'settings' || activePage === 'recording' ? undefined : () => navigateTo('settings')} />}
            <button
              type="button"
              data-tour="utility-activities"
              onClick={() => navigateTo('activities')}
              className={`workspace-nav-item workspace-activity-trigger ${activePage === 'activities' ? 'is-active' : ''}`}
              aria-label={t('nav.activities')}
              aria-current={activePage === 'activities' ? 'page' : undefined}
              title={t('nav.activities')}
            >
              <ListTodo className="h-[18px] w-[18px]" aria-hidden="true" />
              <span className="workspace-activity-label">{t('nav.activities')}</span>
              {activities.activeCount > 0 && <Badge className="workspace-activity-count">{activities.activeCount}</Badge>}
            </button>
            <button
              ref={moreTriggerRef}
              type="button"
              onClick={() => {
                focusLastMenuItem.current = false;
                setMoreOpen((open) => !open);
              }}
              onKeyDown={(event) => {
                if (event.key !== 'ArrowUp' && event.key !== 'ArrowDown') return;
                event.preventDefault();
                focusLastMenuItem.current = event.key === 'ArrowUp';
                if (moreOpen) focusMenuEdge(focusLastMenuItem.current);
                else setMoreOpen(true);
              }}
              className={`workspace-nav-item workspace-settings-trigger ${activePage === 'settings' ? 'is-active' : ''}`}
              aria-expanded={moreOpen}
              aria-haspopup="menu"
              aria-controls={moreOpen ? 'app-settings-menu' : undefined}
            >
              <Settings className="h-[18px] w-[18px]" aria-hidden="true" />
              <span>{t('common.settings')}</span>
              <ChevronDown className="workspace-settings-chevron h-3.5 w-3.5" aria-hidden="true" />
            </button>

            {moreOpen && (
              <div
                id="app-settings-menu"
                ref={moreMenuRef}
                role="menu"
                aria-label={t('common.settings')}
                onKeyDown={handleMoreMenuKeyDown}
                className="ui-overlay-surface workspace-settings-menu"
              >
                <button
                  type="button"
                  role="menuitem"
                  tabIndex={-1}
                  onClick={() => {
                    closeMenu();
                    navigateTo('settings');
                  }}
                  className="workspace-menu-item"
                >
                  <Settings className="h-4 w-4 text-text-muted" aria-hidden="true" />
                  {t('common.settings')}
                </button>
                <button
                  type="button"
                  role="menuitem"
                  tabIndex={-1}
                  onClick={() => {
                    closeMenu();
                    startTour();
                    showToast(t('tour.started'), 'info');
                  }}
                  className="workspace-menu-item"
                >
                  <PlayCircle className="h-4 w-4 text-text-muted" aria-hidden="true" />
                  {t('help.tour')}
                </button>
                {demoMode ? (
                  <button
                    type="button"
                    role="menuitem"
                    tabIndex={-1}
                    onClick={() => {
                      closeMenu();
                      void exitDemo();
                    }}
                    className="workspace-menu-item text-danger"
                  >
                    <Sparkles className="h-4 w-4" aria-hidden="true" />
                    {t('demo.bannerExit')}
                  </button>
                ) : (
                  <button
                    type="button"
                    role="menuitem"
                    tabIndex={-1}
                    onClick={() => {
                      closeMenu();
                      void activateDemo();
                    }}
                    className="workspace-menu-item"
                  >
                    <Sparkles className="h-4 w-4 text-text-muted" aria-hidden="true" />
                    {t('help.populateMock')}
                  </button>
                )}

                <hr className="my-1 border-border-subtle" />
                <div className="workspace-menu-group" role="group" aria-label={t('common.language')}>
                  <div className="workspace-menu-label" aria-hidden="true">
                    <Languages className="h-3.5 w-3.5" />
                    {t('common.language')}
                  </div>
                  <div className="grid grid-cols-2 gap-1">
                    {[
                      { id: 'it', label: 'IT' },
                      { id: 'en', label: 'EN' },
                    ].map((item) => (
                      <button
                        key={item.id}
                        aria-label={item.id === 'it' ? 'Italiano' : 'English'}
                        lang={item.id}
                        tabIndex={-1}
                        type="button"
                        role="menuitemradio"
                        aria-checked={lang === item.id}
                        onClick={() => setLang(item.id as 'it' | 'en')}
                        className={`workspace-language-choice ${lang === item.id ? 'is-active' : ''}`}
                      >
                        {item.label}
                      </button>
                    ))}
                  </div>
                </div>
                <button type="button" role="menuitem" tabIndex={-1}
                  aria-label={`${t('common.theme')} · ${theme === 'dark' ? (lang === 'it' ? 'Scuro' : 'Dark') : (lang === 'it' ? 'Chiaro' : 'Light')}`}
                  onClick={toggleTheme} className="workspace-menu-item justify-between">
                  <span className="inline-flex items-center gap-2">
                    <Palette className="h-4 w-4 text-text-muted" aria-hidden="true" />
                    {t('common.theme')}
                  </span>
                  {theme === 'dark' ? <Sun className="h-4 w-4" aria-hidden="true" /> : <Moon className="h-4 w-4" aria-hidden="true" />}
                </button>
                <button type="button" role="menuitemcheckbox" tabIndex={-1} aria-checked={followSystem} className="workspace-menu-item justify-between"
                  onClick={() => {
                    localStorage.setItem('theme', followSystem ? theme : 'system');
                    setFollowSystem(!followSystem);
                  }}>
                  {lang === 'it' ? 'Segui aspetto del Mac' : 'Match Mac appearance'}
                  <span aria-hidden="true">{followSystem ? (lang === 'it' ? 'Sì' : 'Yes') : 'No'}</span>
                </button>
              </div>
            )}
          </div>
        </aside>

        <div className="workspace-stage">
          {isDemoActive && !tourStep && (
            <DemoBanner
              onExitDemo={exitDemo}
              onStartTour={() => {
                startTour();
                showToast(t('tour.started'), 'info');
              }}
            />
          )}

          <main className="workspace-content" data-workspace-page={activePage}>
            <Suspense fallback={<div className="p-6 text-sm text-text-muted" role="status">{t('common.loading')}</div>}>
              {renderPage()}
            </Suspense>
          </main>

          <footer className="workspace-footer select-none">
            <span dangerouslySetInnerHTML={{ __html: t('common.powerBy') }} />
          </footer>
        </div>
      </div>

      {tourStep && (
        <Suspense fallback={null}>
          <TourOverlay
            step={TOUR_STEPS[tourStepIndex(tourStep)]}
            onNext={advanceTour}
            onBack={retreatTour}
            onClose={closeTour}
          />
        </Suspense>
      )}
    </div>
  );
}

export default function App() {
  return (
    <I18nProvider>
      <ToastProvider>
        <MainApp />
      </ToastProvider>
    </I18nProvider>
  );
}
