import { useCallback, useEffect, useRef, useState } from 'react';
import { ApiClient, AudioIntelligence, MeetingDiagnostics, RecordingNote, RecordingScreenshot } from '../api/apiClient';
import { workspaceCache } from '../api/queryCache';

export type VisualFramesState = 'idle' | 'loading' | 'ready' | 'error';
export type ScreenshotsState = 'idle' | 'loading' | 'ready' | 'error';
export type NotesState = 'idle' | 'loading' | 'ready' | 'error';

interface MeetingAccessoriesOptions {
  recordingId: string | null;
  demoMode: boolean;
  lang: string;
}

// Notes and screenshots share the same list-loading contract. Each call owns
// independent data, status and generation so their refreshes cannot race.
function useMeetingItemList<T>(
  recordingId: string | null,
  demoMode: boolean,
  suffix: 'notes' | 'screenshots',
  fetchItems: (id: string, signal?: AbortSignal) => Promise<{ items: T[] }>,
) {
  const [items, setItems] = useState<T[]>([]);
  const [state, setState] = useState<'idle' | 'loading' | 'ready' | 'error'>('idle');
  const generationRef = useRef(0);
  const controllerRef = useRef<AbortController | null>(null);

  const load = useCallback(async (force = false) => {
    if (!recordingId || demoMode) return;
    const generation = ++generationRef.current;
    controllerRef.current?.abort();
    const controller = new AbortController();
    controllerRef.current = controller;
    const key = `meeting:${recordingId}:${suffix}`;
    const cached = workspaceCache.peek<{ items: T[] }>(key);
    if (cached) setItems(cached.items || []);
    setState(cached ? 'ready' : 'loading');
    try {
      const payload = await workspaceCache.read(key, (signal) => fetchItems(recordingId, signal),
        { force, signal: controller.signal });
      if (generation !== generationRef.current) return;
      setItems(payload.items || []);
      setState('ready');
    } catch {
      if (generation !== generationRef.current) return;
      setState('error');
    }
  }, [demoMode, fetchItems, recordingId, suffix]);

  const reset = useCallback(() => {
    generationRef.current += 1;
    controllerRef.current?.abort();
    setItems([]);
    setState('idle');
  }, []);

  const invalidate = useCallback(() => {
    generationRef.current += 1;
    controllerRef.current?.abort();
  }, []);

  return { items, state, load, reset, invalidate };
}

export function useMeetingAccessories({
  recordingId,
  demoMode,
  lang,
}: MeetingAccessoriesOptions) {
  const [audioIntelligence, setAudioIntelligence] = useState<AudioIntelligence | null>(null);
  const [audioIntelligenceState, setAudioIntelligenceState] = useState<'idle' | 'loading' | 'ready' | 'error'>('idle');
  const [audioIntelligenceError, setAudioIntelligenceError] = useState<string | null>(null);
  const audioIntelligenceGenerationRef = useRef(0);
  const audioControllerRef = useRef<AbortController | null>(null);
  const diagnosticsControllerRef = useRef<AbortController | null>(null);
  const visualFramesControllerRef = useRef<AbortController | null>(null);
  const [diagnosticReport, setDiagnosticReport] = useState<MeetingDiagnostics | null>(null);
  const [diagnosticsLoading, setDiagnosticsLoading] = useState(false);
  const [diagnosticsError, setDiagnosticsError] = useState<string | null>(null);
  const [visualFrameCount, setVisualFrameCount] = useState(0);
  const [visualFramesState, setVisualFramesState] = useState<VisualFramesState>('idle');
  const [visualFramesError, setVisualFramesError] = useState<string | null>(null);
  const {
    items: screenshots,
    state: screenshotsState,
    load: loadScreenshots,
    reset: resetScreenshots,
    invalidate: invalidateScreenshots,
  } = useMeetingItemList<RecordingScreenshot>(recordingId, demoMode, 'screenshots', ApiClient.recordingScreenshots);
  const {
    items: notes,
    state: notesState,
    load: loadNotes,
    reset: resetNotes,
    invalidate: invalidateNotes,
  } = useMeetingItemList<RecordingNote>(recordingId, demoMode, 'notes', ApiClient.recordingNotes);

  const diagnosticsGenerationRef = useRef(0);
  const visualFramesGenerationRef = useRef(0);

  // Read-only, explicitly opened Meeting detail; never fetched during the normal fast-open path.
  const loadAudioIntelligence = useCallback(async () => {
    if (!recordingId || demoMode) return;
    const generation = ++audioIntelligenceGenerationRef.current;
    audioControllerRef.current?.abort();
    const controller = new AbortController();
    audioControllerRef.current = controller;
    setAudioIntelligenceState('loading');
    setAudioIntelligenceError(null);
    try {
      const result = await ApiClient.recordingIntelligence(recordingId, controller.signal);
      if (generation !== audioIntelligenceGenerationRef.current) return;
      setAudioIntelligence(result);
      setAudioIntelligenceState('ready');
    } catch (err: unknown) {
      if (generation !== audioIntelligenceGenerationRef.current) return;
      setAudioIntelligenceError(
        err instanceof Error ? err.message
          : (lang === 'it' ? 'Metriche audio non disponibili' : 'Audio metrics unavailable'),
      );
      setAudioIntelligenceState('error');
    }
  }, [demoMode, lang, recordingId]);

  const loadDiagnostics = useCallback(async () => {
    if (!recordingId || demoMode) return;
    const generation = ++diagnosticsGenerationRef.current;
    diagnosticsControllerRef.current?.abort();
    const controller = new AbortController();
    diagnosticsControllerRef.current = controller;
    setDiagnosticsLoading(true);
    setDiagnosticsError(null);
    try {
      const report = await ApiClient.getMeetingDiagnostics(recordingId, controller.signal);
      if (generation !== diagnosticsGenerationRef.current) return;
      setDiagnosticReport(report);
    } catch (err: any) {
      if (generation !== diagnosticsGenerationRef.current) return;
      setDiagnosticsError(
        err?.message || (lang === 'it' ? 'Diagnostica dettagliata non disponibile' : 'Detailed diagnostics unavailable'),
      );
    } finally {
      if (generation === diagnosticsGenerationRef.current) {
        setDiagnosticsLoading(false);
      }
    }
  }, [demoMode, lang, recordingId]);

  const loadVisualFrames = useCallback(async () => {
    if (!recordingId || demoMode) return;
    const generation = ++visualFramesGenerationRef.current;
    visualFramesControllerRef.current?.abort();
    const controller = new AbortController();
    visualFramesControllerRef.current = controller;
    setVisualFramesState('loading');
    setVisualFramesError(null);
    try {
      const visualFrames = await ApiClient.recordingVisualFrames(recordingId, controller.signal, true);
      if (generation !== visualFramesGenerationRef.current) return;
      setVisualFrameCount(visualFrames.total || 0);
      setVisualFramesState('ready');
    } catch (err: any) {
      if (generation !== visualFramesGenerationRef.current) return;
      setVisualFramesError(
        err?.message || (lang === 'it' ? 'Contesto schermo non disponibile' : 'Screen context unavailable'),
      );
      setVisualFramesState('error');
    }
  }, [demoMode, lang, recordingId]);

  useEffect(() => {
    audioIntelligenceGenerationRef.current += 1;
    setAudioIntelligence(null);
    setAudioIntelligenceState('idle');
    setAudioIntelligenceError(null);
    diagnosticsGenerationRef.current += 1;
    visualFramesGenerationRef.current += 1;
    setDiagnosticReport(null);
    setDiagnosticsLoading(false);
    setDiagnosticsError(null);
    setVisualFrameCount(0);
    setVisualFramesState('idle');
    setVisualFramesError(null);
    resetScreenshots();
    resetNotes();

    return () => {
      audioControllerRef.current?.abort();
      diagnosticsControllerRef.current?.abort();
      visualFramesControllerRef.current?.abort();
      audioIntelligenceGenerationRef.current += 1;
      diagnosticsGenerationRef.current += 1;
      visualFramesGenerationRef.current += 1;
      invalidateScreenshots();
      invalidateNotes();
    };
  }, [demoMode, invalidateNotes, invalidateScreenshots, lang, recordingId, resetNotes, resetScreenshots]);

  return {
    audioIntelligence,
    audioIntelligenceState,
    audioIntelligenceError,
    loadAudioIntelligence,
    diagnosticReport,
    diagnosticsLoading,
    diagnosticsError,
    loadDiagnostics,
    visualFrameCount,
    visualFramesState,
    visualFramesError,
    loadVisualFrames,
    screenshots,
    screenshotsState,
    loadScreenshots,
    notes,
    notesState,
    loadNotes,
  };
}
