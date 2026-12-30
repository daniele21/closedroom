import React, { useState, useEffect, useRef } from 'react';
import { ApiClient, ASRTrackProgress, Recording, Transcription, VisualProcessingProgress } from '../api/apiClient';
import { invalidateWorkspaceLists } from '../api/workspaceInvalidation';
import { DEFAULTS, TINYASR_MODEL } from '../api/config';
import { useTranslation } from '../i18n/i18n';
import { useTinyAsr } from '../features/config/useTinyAsr';
import { useToast } from '../context/ToastContext';
import { readOrigin } from '../utils/workspaceOrigin';
import SourceStep from './transcription/components/SourceStep';
import ConfigureStep from './transcription/components/ConfigureStep';
import ProcessingStep from './transcription/components/ProcessingStep';
import ResultsStep from './transcription/components/ResultsStep';
import { TourTranscriptionResult } from '../features/tour/TourTranscriptionResult';
import { asrConfigFromSettings } from '../features/config/asrConfig';
import {
  formatASRTrackProgressLog,
  formatASRTrackProgressStatus,
  formatVisualProgressLog,
  formatVisualProgressStatus,
  getTranscriptionActiveStep,
  isASRTrackProgress,
  isVisualProcessingProgress,
  localizeJobStep,
} from '../utils/jobs';
import { transcriptionHasWarnings } from '../utils/diagnostics';
import { parseRecordingTranscriptionRoute, transcriptionSourceForPath, type TranscriptionSource } from '../utils/transcriptionRoute';

interface TranscriptionPageProps {
  detailPath: string | null;
  navigateTo: (page: string, detail?: string | null) => void;
  demoMode?: boolean;
}

export default function TranscriptionPage({ detailPath, navigateTo, demoMode = false }: TranscriptionPageProps) {
  const { t, lang } = useTranslation();
  const { showToast } = useToast();
  const showTranscriptionOutcome = (result: Transcription) => {
    if (result.model === TINYASR_MODEL && !(result.turn_index?.word_count || result.text?.trim())) {
      showToast(lang === 'it' ? 'TinyASR non ha restituito parole.' : 'TinyASR returned no words.', 'warning');
      return;
    }
    if (transcriptionHasWarnings(result)) {
      showToast(t('transcription.completedWithWarningsToast'), 'warning');
      return;
    }
    showToast(t('transcription.successTitle'), 'success');
  };

  const openCompletedTranscription = (result: Transcription, recordingId?: string | null) => {
    const canonicalRecordingId = result.recording_id || recordingId;
    if (canonicalRecordingId) {
      navigateTo('meeting', canonicalRecordingId);
      return;
    }
    const transcriptionId = result.id || result.saved_id;
    if (transcriptionId) {
      navigateTo('transcription', transcriptionId);
    }
  };

  const [projectItemsMap, setProjectItemsMap] = useState<Map<string, { transcription: any; analysis: any }>>(new Map());
  const [playingAudioId, setPlayingAudioId] = useState<string | null>(null);
  const currentAudioRef = useRef<HTMLAudioElement | null>(null);

  useEffect(() => {
    return () => {
      if (currentAudioRef.current) {
        currentAudioRef.current.pause();
      }
    };
  }, []);

  const togglePlayAudio = (e: React.MouseEvent, recId: string) => {
    e.stopPropagation();
    if (playingAudioId === recId) {
      currentAudioRef.current?.pause();
      setPlayingAudioId(null);
    } else {
      if (currentAudioRef.current) {
        currentAudioRef.current.pause();
      }
      const audio = new Audio(`/v1/recordings/${recId}/audio`);
      currentAudioRef.current = audio;
      setPlayingAudioId(recId);
      audio.play().catch(() => {
        setPlayingAudioId(null);
      });
      audio.onended = () => {
        setPlayingAudioId(null);
      };
    }
  };

  const handleCardProjectChange = async (recordingId: string, newProjName: string) => {
    if (newProjName === '__NEW_PROJECT__') {
      const promptMsg = lang === 'it' ? 'Inserisci il nome del nuovo progetto:' : 'Enter the new project name:';
      const newName = prompt(promptMsg);
      if (newName && newName.trim()) {
        const trimmed = newName.trim();
        try {
          await ApiClient.updateRecording(recordingId, { project_name: trimmed });
          showToast(t('transcription.projectUpdateSuccess') || 'Progetto aggiornato!', 'success');
          loadRecordings();
        } catch (err: any) {
          showToast(t('transcription.projectUpdateError', { error: err.message }) || 'Errore', 'error');
        }
      }
    } else {
      try {
        await ApiClient.updateRecording(recordingId, { project_name: newProjName });
        showToast(t('transcription.projectUpdateSuccess') || 'Progetto aggiornato!', 'success');
        loadRecordings();
      } catch (err: any) {
        showToast(t('transcription.projectUpdateError', { error: err.message }) || 'Errore', 'error');
      }
    }
  };

  const handleCardTitleChange = async (recordingId: string, newTitle: string) => {
    try {
      await ApiClient.updateRecording(recordingId, { title: newTitle });
      showToast(t('transcription.titleSaveSuccess') || 'Titolo aggiornato!', 'success');
      loadRecordings();
    } catch (err: any) {
      showToast(t('transcription.titleSaveError', { error: err.message }) || 'Errore', 'error');
    }
  };

  const [step, setStep] = useState<'upload' | 'transcribe' | 'results'>('upload');
  const [sourceMode, setSourceMode] = useState<TranscriptionSource>(() => transcriptionSourceForPath(detailPath) ?? 'recordings');
  const recordingRoute = parseRecordingTranscriptionRoute(detailPath);
  const [loadingSource, setLoadingSource] = useState(!transcriptionSourceForPath(detailPath));
  const routeGeneration = useRef(0);
  const copyController = useRef<AbortController | null>(null);
  const refreshController = useRef<AbortController | null>(null);
  const [isMerging, setIsMerging] = useState(false);
  const [recordings, setRecordings] = useState<Recording[]>([]);
  const [recordingsCountText, setRecordingsCountText] = useState('0 elementi');
  const [recordingsFolder, setRecordingsFolder] = useState('');
  const [projectsList, setProjectsList] = useState<string[]>([]);
  
  // Selection
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [selectedRecordingId, setSelectedRecordingId] = useState<string | null>(null);
  const [selectedRecording, setSelectedRecording] = useState<Recording | null>(null);
  const [selectedObjectUrl, setSelectedObjectUrl] = useState<string | null>(null);

  // Settings Form
  const [targetLanguage, setTargetLanguage] = useState('');
  const [targetTask, setTargetTask] = useState('transcribe');
  const [targetModel, setTargetModel] = useState('');
  const [asrProvider, setAsrProvider] = useState(DEFAULTS.asrProvider);
  const [speechmaticsRegion, setSpeechmaticsRegion] = useState(DEFAULTS.speechmaticsRegion);
  const [speechmaticsModel, setSpeechmaticsModel] = useState(DEFAULTS.speechmaticsModel);
  const [diarizationProvider, setDiarizationProvider] = useState('none');
  const [visualIntelligenceEnabled, setVisualIntelligenceEnabled] = useState(false);
  const [speechmaticsConfigured, setSpeechmaticsConfigured] = useState(false);
  const [temperature, setTemperature] = useState('');
  const [wordTimestamps, setWordTimestamps] = useState(false);
  const [conditionOnPrevious, setConditionOnPrevious] = useState(DEFAULTS.conditionOnPreviousText);
  const [vadGuided, setVadGuided] = useState(DEFAULTS.vadGuided);
  const tiny = useTinyAsr(asrProvider, targetModel, targetLanguage, targetTask);
  const [modelCacheStatus, setModelCacheStatus] = useState('Verifica...');

  // Processing state
  const [isProcessing, setIsProcessing] = useState(false);
  const [progressStatus, setProgressStatus] = useState('');
  const [progressPercent, setProgressPercent] = useState(0);
  const [progressStep, setProgressStep] = useState('queued');
  const [audioDuration, setAudioDuration] = useState<number>(0);
  const [liveConsoleLines, setLiveConsoleLines] = useState<string[]>([]);
  const [livePreviewText, setLivePreviewText] = useState('');
  const [elapsedTime, setElapsedTime] = useState('0.0s');
  const [visualProgress, setVisualProgress] = useState<VisualProcessingProgress | null>(null);
  const [asrProgress, setASRProgress] = useState<ASRTrackProgress | null>(null);
  const [isCancelling, setIsCancelling] = useState(false);

  // Results State
  const [transcriptionResult, setTranscriptionResult] = useState<Transcription | null>(null);
  const [resultTab, setResultTab] = useState<'text' | 'segments' | 'raw' | 'analysis'>('text');
  const [copiedText, setCopiedText] = useState(t('transcription.copyFullTranscription'));
  const [copying, setCopying] = useState(false);

  const audioRef = useRef<HTMLAudioElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const abortControllerRef = useRef<AbortController | null>(null);
  const timerIntervalRef = useRef<any>(null);
  const lastVisualProgressRef = useRef('');
  const lastASRProgressRef = useRef('');
  const lastJobStepRef = useRef('');
  const activeJobIdRef = useRef<string | null>(null);

  const sourceRequest = useRef<AbortController | null>(null);
  const loadRecordings = async () => {
    sourceRequest.current?.abort();
    const controller = new AbortController();
    sourceRequest.current = controller;
    try {
      const sourceData = await ApiClient.transcriptionSourceData(100, sourceMode === "recordings", controller.signal);
      if (controller.signal.aborted) return;
      const list = sourceData.recordings || [];
      setRecordings(list);
      setRecordingsCountText(`${list.length} ${list.length === 1 ? 'elemento' : 'elementi'}`);

      const map = new Map<string, { transcription: any; analysis: any }>();
      const projs: string[] = [];
      (sourceData.projects || []).forEach((proj: any) => {
        if (!proj.is_unassigned && proj.name) {
          projs.push(proj.name);
        }
        (proj.items || []).forEach((item: any) => {
          if (item.recording?.id) {
            map.set(item.recording.id, {
              transcription: item.transcription,
              analysis: item.analysis,
            });
          }
        });
      });
      setProjectItemsMap(map);
      setProjectsList(projs);
      
      const settings = sourceData.settings || {};
      const asr = asrConfigFromSettings(settings);
      setRecordingsFolder(settings.recordings_dir || '-');
      if (!targetModel) setTargetModel(asr.model);
      if (!targetLanguage) setTargetLanguage(asr.language);
      if (!targetTask) setTargetTask(asr.task);
      setAsrProvider(asr.provider);
      setSpeechmaticsRegion(asr.speechmaticsRegion);
      setSpeechmaticsModel(asr.speechmaticsModel);
      setDiarizationProvider(settings.speaker_diarization_enabled ? 'local' : 'none');
      setVisualIntelligenceEnabled(Boolean(settings.visual_intelligence_enabled));
      setSpeechmaticsConfigured(Boolean(settings.speechmatics_api_key_configured));
      setWordTimestamps(asr.wordTimestamps);
      setConditionOnPrevious(asr.conditionOnPrevious);
    } catch {}
  };

  useEffect(() => {
    if (demoMode) return;
    void loadRecordings();
    return () => { sourceRequest.current?.abort(); };
  }, [demoMode, t, sourceMode]);

  // Check model cache on model select change
  useEffect(() => {
    if (demoMode) return;
    if (tiny.active) return;
    const checkCache = async () => {
      if (asrProvider !== 'local') {
        setModelCacheStatus('Cloud ASR');
        return;
      }
      if (!targetModel) return;
      setModelCacheStatus('Verifica...');
      try {
        const res = await ApiClient.checkModelCache(targetModel);
        if (res.cached) {
          setModelCacheStatus('Modello pronto ✅');
        } else {
          setModelCacheStatus('Richiede download 📥');
        }
      } catch {
        setModelCacheStatus('Errore verifica');
      }
    };
    checkCache();
  }, [asrProvider, demoMode, targetModel, tiny.active]);

  useEffect(() => {
    return () => {
      if (selectedObjectUrl) URL.revokeObjectURL(selectedObjectUrl);
    };
  }, [selectedObjectUrl]);

  // Handle URL Preselections (e.g. from Recording detail action)
  useEffect(() => {
    if (demoMode) return;
    const generation = ++routeGeneration.current;
    const controller = new AbortController();
    copyController.current?.abort();
    copyController.current = null;
    refreshController.current?.abort();
    refreshController.current = null;
    setCopying(false);
    setCopiedText(t('transcription.copyFullTranscription'));
    const stale = () => generation !== routeGeneration.current;
    currentAudioRef.current?.pause();
    setPlayingAudioId(null);
    const source = transcriptionSourceForPath(detailPath);
    setLoadingSource(!source);
    setSelectedFile(null);
    setSelectedRecordingId(null);
    setSelectedRecording(null);
    setSelectedObjectUrl(null);
    setAudioDuration(0);
    setTranscriptionResult(null);
    setStep('upload');

    if (source) {
      setSourceMode(source);
    } else if (detailPath) {
      if (recordingRoute) {
        const recordingId = recordingRoute.recordingId;
        // Load recording details and select it
        ApiClient.getRecording(recordingId, controller.signal).then((rec: Recording) => {
          if (stale()) return;
          selectSavedRecording(rec);
          setLoadingSource(false);
        }).catch((err: any) => {
          if (stale()) return;
          setLoadingSource(false);
          setSelectedRecordingId(null);
          setSelectedRecording(null);
          showToast(t('transcription.preselectSourceError', { error: err?.message || String(err) }), 'error');
        });
      } else {
        // It's a transcription ID, load and display results
        ApiClient.getTranscription(detailPath, controller.signal, true).then(async (tr) => {
          if (stale()) return;
          // A deleted recording must not make its saved transcript inaccessible.
          if (tr.recording_id && !tr.merged_sources?.length) {
            const recording = await ApiClient.getRecording(tr.recording_id, controller.signal).catch(() => null);
            if (stale()) return;
            if (recording?.id === tr.recording_id) {
              navigateTo('meeting', recording.id);
              return;
            }
          }
          setLoadingSource(false);
          setTranscriptionResult(tr);
          setStep('results');
          if (tr.analysis) {
            setResultTab('analysis');
          } else {
            setResultTab('text');
          }
        }).catch((err: any) => {
          if (stale()) return;
          setLoadingSource(false);
          showToast(t('transcription.preselectResultError', { error: err?.message || String(err) }), 'error');
        });
      }
    }

    return () => {
      routeGeneration.current++;
      controller.abort();
      copyController.current?.abort();
      refreshController.current?.abort();
    };
  }, [demoMode, detailPath]);

  const handleSelectAudioFile = (file: File) => {
    setSelectedFile(file);
    setSelectedRecordingId(null);
    setSelectedRecording(null);
    setSelectedObjectUrl(URL.createObjectURL(file));
    setAudioDuration(0);
    setStep('transcribe');
  };

  const selectSavedRecording = (recording: Recording) => {
    setSelectedFile(null);
    setSelectedRecordingId(recording.id);
    setSelectedRecording(recording);
    setSelectedObjectUrl(null);
    setAudioDuration(recording.duration_seconds || recording.duration || 0);
    setStep('transcribe');
  };

  const selectTranscription = (tr: Transcription) => {
    // The merge picker owns compact summaries only. The destination resolves
    // the canonical meeting or loads a standalone result; never render a
    // partial summary as if it were the full document.
    navigateTo('transcription', tr.id);
  };

  const selectRecording = (recording: Recording) => {
    const status = projectItemsMap.get(recording.id);
    if (status?.transcription?.id) {
      navigateTo('meeting', recording.id);
      return;
    }
    selectSavedRecording(recording);
  };

  const handleMergeTranscriptions = async (ids: string[], title: string) => {
    const generation = routeGeneration.current;
    try {
      setIsMerging(true);
      const result = await ApiClient.mergeTranscriptions(ids, title);
      if (generation !== routeGeneration.current) return;
      showToast(t('transcription.successTitle'), 'success');
      if (result.id) {
        // The saved result is read through the paginated destination. Do not
        // retain the full merge mutation body in the view while navigating.
        navigateTo('transcription', result.id);
      } else {
        setTranscriptionResult(result);
        setStep('results');
        setResultTab('text');
      }
    } catch (err: any) {
      showToast(`Impossibile unire le trascrizioni: ${err.message}`, 'error');
    } finally {
      setIsMerging(false);
    }
  };

  const goToUploadStep = () => {
    setSelectedFile(null);
    setSelectedRecordingId(null);
    setSelectedRecording(null);
    setTranscriptionResult(null);
    setAudioDuration(0);
    setSelectedObjectUrl(null);
    setStep('upload');
    navigateTo('transcription', transcriptionSourceForPath(detailPath) ? detailPath : null);
  };

  // Live Audio Streaming Transcription parser
  const startTranscription = async () => {
    if ((!selectedFile && !selectedRecordingId) || isProcessing || tiny.issue) return;
    const generation = routeGeneration.current;
    if (diarizationProvider === 'speechmatics' && !speechmaticsConfigured) {
      showToast(t('transcription.rediarizationSpeechmaticsMissingKey'), 'error');
      return;
    }
    if (
      diarizationProvider === 'speechmatics'
      && !window.confirm(t('transcription.initialDiarizationCloudConfirm'))
    ) {
      return;
    }
    
    setIsProcessing(true);
    setIsCancelling(false);
    setLiveConsoleLines([]);
    setLivePreviewText('');
    setVisualProgress(null);
    setASRProgress(null);
    lastVisualProgressRef.current = '';
    lastASRProgressRef.current = '';
    lastJobStepRef.current = '';
    setProgressPercent(0);
    setProgressStep('queued');
    setProgressStatus(t('transcription.preparing'));

    const timerStart = performance.now();
    setElapsedTime('0.0s');
    timerIntervalRef.current = setInterval(() => {
      const elapsed = ((performance.now() - timerStart) / 1000).toFixed(1);
      setElapsedTime(`${elapsed}s`);
    }, 100);

    abortControllerRef.current = new AbortController();

    try {
      if (selectedRecordingId) {
        setProgressStatus(lang === 'it' ? 'Trascrizione tracce della registrazione...' : 'Transcribing recording tracks...');
        setProgressPercent(10);
        const job = await ApiClient.createTranscriptionJob(selectedRecordingId, {
          model: asrProvider === 'local' ? targetModel || undefined : undefined,
          language: targetLanguage || undefined,
          task: targetTask,
          response_format: 'verbose_json',
          word_timestamps: wordTimestamps,
          condition_on_previous_text: conditionOnPrevious,
          temperature: temperature ? Number(temperature) : null,
          vad_guided: vadGuided,
          asr_provider: asrProvider,
          speechmatics_region: speechmaticsRegion,
          speechmatics_model: speechmaticsModel,
          speechmatics_diarization: (
            asrProvider === 'speechmatics' && diarizationProvider === 'speechmatics'
              ? 'speaker'
              : 'none'
          ),
          diarization_provider: diarizationProvider,
          visual_intelligence_enabled: visualIntelligenceEnabled,
        });
        activeJobIdRef.current = job.id;
        let currentJob = job;
        while (!['completed', 'failed', 'cancelled'].includes(currentJob.status)) {
          setProgressPercent(currentJob.progress || 10);
          setProgressStep(currentJob.current_step || currentJob.status);
          const currentStepName = currentJob.current_step || currentJob.status;
          if (currentStepName !== lastJobStepRef.current) {
            lastJobStepRef.current = currentStepName;
            setLiveConsoleLines((previous) => [
              ...previous,
              t('transcription.jobStepLog', {
                step: localizeJobStep(currentStepName, t),
                progress: currentJob.progress || 0,
              }),
            ].slice(-500));
          }
          if (isASRTrackProgress(currentJob.progress_detail)) {
            const detail = currentJob.progress_detail;
            setVisualProgress(null);
            setASRProgress(detail);
            setProgressStatus(formatASRTrackProgressStatus(detail, t));
            const fingerprint = [
              detail.track_id,
              detail.track_index,
              detail.phase,
              detail.attempt,
              detail.processed_audio_seconds,
              detail.track_percent,
            ].join(':');
            if (fingerprint !== lastASRProgressRef.current) {
              lastASRProgressRef.current = fingerprint;
              setLiveConsoleLines((previous) => [
                ...previous,
                formatASRTrackProgressLog(detail, t),
              ].slice(-500));
            }
          } else if (isVisualProcessingProgress(currentJob.progress_detail)) {
            const detail = currentJob.progress_detail;
            setASRProgress(null);
            setVisualProgress(detail);
            setProgressStatus(formatVisualProgressStatus(detail, t));
            const fingerprint = [
              detail.processed,
              detail.total,
              detail.decision,
              detail.sequence,
              detail.task,
            ].join(':');
            if (fingerprint !== lastVisualProgressRef.current) {
              lastVisualProgressRef.current = fingerprint;
              setLiveConsoleLines((previous) => [
                ...previous,
                formatVisualProgressLog(detail, t),
              ].slice(-500));
            }
          } else {
            setVisualProgress(null);
            setASRProgress(null);
            setProgressStatus(localizeJobStep(currentJob.current_step || currentJob.status, t));
          }
          await new Promise((resolve) => setTimeout(resolve, 800));
          currentJob = await ApiClient.getJob(job.id);
        }
        if (generation !== routeGeneration.current) return;
        if (currentJob.status === 'cancelled') {
          showToast(t('transcription.processCancelled'), 'success');
          return;
        }
        if (currentJob.status !== 'completed' || !currentJob.result) {
          throw new Error(currentJob.error || currentJob.status);
        }
        const result = currentJob.result;
        setProgressPercent(100);
        setTranscriptionResult(result);
        setStep('results');
        setResultTab('text');
        showTranscriptionOutcome(result);
        openCompletedTranscription(result, selectedRecordingId);
        return;
      }

      if (!selectedFile) throw new Error('Audio source unavailable');
      const formData = new FormData();
      formData.append('file', selectedFile);
      formData.append('stream', 'true');
      if (asrProvider === 'local' && targetModel) formData.append('model', targetModel);
      // Send an empty value explicitly so the server can preserve the
      // automatic language-detection choice (including for Nemotron).
      formData.append('language', targetLanguage);
      formData.append('task', targetTask);
      formData.append('response_format', 'verbose_json');
      formData.append('word_timestamps', String(wordTimestamps));
      formData.append('condition_on_previous_text', String(conditionOnPrevious));
      formData.append('vad_guided', String(vadGuided));
      formData.append('asr_provider', asrProvider);
      formData.append('speechmatics_region', speechmaticsRegion);
      formData.append('speechmatics_model', speechmaticsModel);
      formData.append(
        'speechmatics_diarization',
        asrProvider === 'speechmatics' && diarizationProvider === 'speechmatics'
          ? 'speaker'
          : 'none',
      );
      formData.append('diarization_provider', diarizationProvider);
      if (temperature) formData.append('temperature', temperature);

      const duration = audioDuration || audioRef.current?.duration || 0;
      const response = await ApiClient.transcribe(formData, abortControllerRef.current.signal);
      const reader = response.body?.getReader();
      const decoder = new TextDecoder('utf-8');
      let buffer = '';

      if (!reader) throw new Error('Streaming response is empty.');

      while (true) {
        const { value, done } = await reader.read();
        if (done) break;

        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split('\n');
        buffer = lines.pop() || ''; // keep incomplete last line

        for (const line of lines) {
          if (!line.trim()) continue;
          try {
            const sanitized = line.replace(/:\s*NaN\b/g, ': null');
            const event = JSON.parse(sanitized);

            if (event.type === 'progress') {
              if (isASRTrackProgress(event.progress_detail)) {
                const incoming = event.progress_detail;
                // The browser may know media duration even for non-WAV imports.
                const knownDuration = incoming.audio_duration_seconds || duration;
                const sourceDuration = Number.isFinite(knownDuration) && knownDuration > 0 ? knownDuration : 0;
                const processed = sourceDuration > 0
                  ? Math.min(sourceDuration, incoming.processed_audio_seconds) : incoming.processed_audio_seconds;
                const detail: ASRTrackProgress = {
                  ...incoming, processed_audio_seconds: processed,
                  audio_duration_seconds: sourceDuration > 0 ? sourceDuration : null,
                  track_percent: sourceDuration > 0 && incoming.phase === 'transcribing'
                    ? Math.min(99, Math.floor(processed / sourceDuration * 100)) : 0,
                };
                setASRProgress(detail);
                setProgressStatus(formatASRTrackProgressStatus(detail, t));
                setProgressStep('transcribing');
              } else if (event.step === 'downloading' && event.percent !== undefined) {
                setProgressStatus(event.message);
                setProgressStep('downloading');
                setProgressPercent(Math.round(event.percent));
              } else if (event.step === 'transcribing' && typeof event.message === 'string') {
                // Preserve the live text preview, but never derive a track
                // percentage from a slice-relative timestamp or log line.
                setLiveConsoleLines((prev) => [...prev, event.message].slice(-500));
                const textMatch = event.message.match(/\]\s*(.*)$/);
                if (textMatch && textMatch[1].trim()) {
                  setLivePreviewText((prev) => prev + (prev ? ' ' : '') + textMatch[1].trim());
                }
              } else if (typeof event.message === 'string') {
                setProgressStatus(event.message);
                setProgressStep(event.step || 'transcribing');
              }
            } else if (event.type === 'error') {
              throw new Error(event.message || event.error);
            } else if (event.type === 'completed') {
              invalidateWorkspaceLists();
              if (generation !== routeGeneration.current) return;
              setProgressPercent(100);
              setTranscriptionResult(event.data);
              setStep('results');
              setResultTab('text');
              showTranscriptionOutcome(event.data);
              openCompletedTranscription(event.data, selectedRecordingId);
            }
          } catch (err) {
            console.error('Line parse error:', err, line);
          }
        }
      }
    } catch (err: any) {
      if (err.name !== 'AbortError') {
        showToast(`${t('transcription.toastTranscriptionError')}: ${err.message}`, 'error');
      }
    } finally {
      if (timerIntervalRef.current) clearInterval(timerIntervalRef.current);
      activeJobIdRef.current = null;
      abortControllerRef.current = null;
      setIsCancelling(false);
      setIsProcessing(false);
      loadRecordings();
    }
  };

  const cancelTranscription = async () => {
    if (isCancelling) return;
    setIsCancelling(true);
    setProgressStatus(t('transcription.cancellingProcess'));
    try {
      if (activeJobIdRef.current) {
        await ApiClient.cancelJob(activeJobIdRef.current);
      } else {
        abortControllerRef.current?.abort();
      }
    } catch (err: any) {
      setIsCancelling(false);
      showToast(`${t('transcription.cancelProcessError')}: ${err.message}`, 'error');
    }
  };

  // Bound to the current rendered result, not a later route that an old
  // asynchronous review callback might target after navigation.
  const renderedGeneration = routeGeneration.current;
  const refreshCurrentTranscript = async () => {
    const id = transcriptionResult?.id || transcriptionResult?.saved_id;
    if (!id || renderedGeneration !== routeGeneration.current) return;
    refreshController.current?.abort();
    const controller = new AbortController();
    refreshController.current = controller;
    const active = () => !controller.signal.aborted && renderedGeneration === routeGeneration.current;
    try {
      const current = await ApiClient.getTranscription(id, controller.signal, true);
      if (active()) setTranscriptionResult(current);
    } catch (error) {
      if (active()) showToast(t('transcription.preselectResultError', { error: String(error) }), 'error');
    } finally {
      if (refreshController.current === controller) refreshController.current = null;
    }
  };

  const copyToClipboard = () => {
    if (!transcriptionResult || copyController.current || renderedGeneration !== routeGeneration.current) return;
    const generation = renderedGeneration;
    const id = transcriptionResult.id || transcriptionResult.saved_id;
    const index = transcriptionResult.turn_index;
    const timed = Boolean(id && index?.segment_count);
    const controller = new AbortController();
    copyController.current = controller;
    setCopying(true);
    const readText = timed
      ? ApiClient.transcriptPlainText(id!, index!.revision, controller.signal).then(result => {
        if (controller.signal.aborted || generation !== routeGeneration.current) throw new DOMException('Aborted', 'AbortError');
        return result.text;
      })
      : Promise.resolve(transcriptionResult.text || '');
    // Preserve user activation in WebKit when the full canonical text has to
    // be fetched. The browser resolves the ClipboardItem's promised Blob.
    let write: Promise<void>;
    try {
      if (timed && typeof ClipboardItem !== 'undefined' && navigator.clipboard?.write) {
        const blob = readText.then(text => new Blob([text], { type: 'text/plain' }));
        // Some browser engines reject a promised ClipboardItem synchronously.
        // Observe the Blob promise even in that case, and let the normal
        // error path release the controller and show the existing feedback.
        void blob.catch(() => {});
        write = navigator.clipboard.write([new ClipboardItem({ 'text/plain': blob })]);
      } else {
        write = timed ? readText.then(text => navigator.clipboard.writeText(text))
          : navigator.clipboard.writeText(transcriptionResult.text || '');
      }
    } catch (error) {
      void readText.catch(() => {});
      write = Promise.reject(error);
    }
    void write.then(() => {
      if (generation !== routeGeneration.current) return;
      showToast(t('transcription.fullTranscriptionCopied'), 'success');
      setCopiedText(t('transcription.copied') || 'Copiato!');
      setTimeout(() => {
        if (generation === routeGeneration.current) setCopiedText(t('transcription.copyFullTranscription'));
      }, 2000);
    }).catch(() => {
      if (generation === routeGeneration.current && !controller.signal.aborted) showToast(t('transcription.copyFailed'), 'error');
    }).finally(() => {
      controller.abort();
      if (copyController.current === controller) copyController.current = null;
      if (generation === routeGeneration.current) setCopying(false);
    });
  };

  if (demoMode) return <TourTranscriptionResult />;

  const origin = readOrigin(window.history.state);
  const originLabel = origin === 'analysis' ? (lang === 'it' ? 'Documenti' : 'Documents') : t(`nav.${origin}`);
  const leaveSource = () => navigateTo(recordingRoute ? 'meeting' : origin, recordingRoute?.recordingId);

  return (
    <div className="flex flex-col gap-6">
      {!isProcessing && !isMerging && (
        <button
          type="button"
          className="self-start rounded-lg px-3 py-2 text-sm font-medium text-text-secondary hover:bg-bg-hover"
          onClick={leaveSource}
          data-source-back
        >
          ‹ {recordingRoute ? (lang === 'it' ? 'Torna al meeting' : 'Back to meeting') : originLabel}
        </button>
      )}
      {loadingSource && <p role="status">{lang === 'it' ? 'Caricamento…' : 'Loading…'}</p>}
      {/* Stepper progress indicator */}
      <nav className="flex flex-wrap items-center justify-center p-2 select-none border border-border-subtle bg-bg-elevated/20 rounded-full max-w-xl mx-auto w-full">
        <button
          disabled={isProcessing || loadingSource}
          onClick={() => step !== 'upload' && goToUploadStep()}
          className={`flex items-center gap-2 px-4 py-2 rounded-full text-xs font-semibold ${
            step === 'upload' ? 'bg-accent text-white' : 'text-text-muted hover:text-text-secondary cursor-pointer'
          }`}
        >
          <span className="w-5 h-5 rounded-full border border-current flex items-center justify-center text-[10px]">1</span>
          <span>{lang === 'it' ? 'Sorgente' : 'Source'}</span>
        </button>
        <div className="hidden sm:block w-8 h-[2px] bg-border-subtle mx-2"></div>
        <button
          onClick={() => step === 'results' && setStep('transcribe')}
          disabled={(!selectedFile && !selectedRecordingId) || isProcessing}
          className={`flex items-center gap-2 px-4 py-2 rounded-full text-xs font-semibold ${
            step === 'transcribe' ? 'bg-accent text-white' : 'text-text-muted hover:text-text-secondary disabled:pointer-events-none'
          }`}
        >
          <span className="w-5 h-5 rounded-full border border-current flex items-center justify-center text-[10px]">2</span>
          <span>{lang === 'it' ? 'Configura' : 'Configure'}</span>
        </button>
        <div className="hidden sm:block w-8 h-[2px] bg-border-subtle mx-2"></div>
        <button
          disabled={!transcriptionResult || isProcessing}
          onClick={() => setStep('results')}
          className={`flex items-center gap-2 px-4 py-2 rounded-full text-xs font-semibold ${
            step === 'results' ? 'bg-accent text-white' : 'text-text-muted disabled:pointer-events-none'
          }`}
        >
          <span className="w-5 h-5 rounded-full border border-current flex items-center justify-center text-[10px]">3</span>
          <span>{lang === 'it' ? 'Risultato' : 'Result'}</span>
        </button>
      </nav>

      {/* Steps contents rendering */}
      {step === 'upload' && !loadingSource && (
        <SourceStep
          sourceMode={sourceMode}
          setSourceMode={setSourceMode}
          recordings={recordings}
          recordingsCountText={recordingsCountText}
          recordingsFolder={recordingsFolder}
          projectItemsMap={projectItemsMap}
          projectsList={projectsList}
          playingAudioId={playingAudioId}
          togglePlayAudio={togglePlayAudio}
          handleCardProjectChange={handleCardProjectChange}
          handleCardTitleChange={handleCardTitleChange}
          selectRecording={selectRecording}
          handleSelectAudioFile={handleSelectAudioFile}
          fileInputRef={fileInputRef}
          onCancel={leaveSource}
          onMerge={handleMergeTranscriptions}
          isMerging={isMerging}
          onSelectTranscription={selectTranscription}
        />
      )}

      {step === 'transcribe' && !isProcessing && (
        <ConfigureStep
          selectedFile={selectedFile}
          selectedRecordingId={selectedRecordingId}
          selectedRecording={selectedRecording}
          previewUrl={selectedRecordingId ? `/v1/recordings/${encodeURIComponent(selectedRecordingId)}/audio` : selectedObjectUrl}
          onAudioDuration={setAudioDuration}
          isProcessing={isProcessing}
          goToUploadStep={goToUploadStep}
          targetLanguage={targetLanguage}
          setTargetLanguage={setTargetLanguage}
          targetTask={targetTask}
          setTargetTask={setTargetTask}
          targetModel={targetModel}
          setTargetModel={setTargetModel}
          asrProvider={asrProvider}
          setAsrProvider={setAsrProvider}
          speechmaticsRegion={speechmaticsRegion}
          setSpeechmaticsRegion={setSpeechmaticsRegion}
          speechmaticsModel={speechmaticsModel}
          setSpeechmaticsModel={setSpeechmaticsModel}
          diarizationProvider={diarizationProvider}
          setDiarizationProvider={setDiarizationProvider}
          visualIntelligenceEnabled={visualIntelligenceEnabled}
          setVisualIntelligenceEnabled={setVisualIntelligenceEnabled}
          tiny={tiny}
          modelCacheStatus={tiny.active ? '' : modelCacheStatus}
          temperature={temperature}
          setTemperature={setTemperature}
          wordTimestamps={wordTimestamps}
          setWordTimestamps={setWordTimestamps}
          conditionOnPrevious={conditionOnPrevious}
          setConditionOnPrevious={setConditionOnPrevious}
          vadGuided={vadGuided}
          setVadGuided={setVadGuided}
          audioRef={audioRef}
          startTranscription={startTranscription}
        />
      )}

      {step === 'transcribe' && isProcessing && (
        <ProcessingStep
          progressStatus={progressStatus}
          progressPercent={progressPercent}
          activeStep={getTranscriptionActiveStep(progressStep, progressPercent)}
          currentStep={progressStep}
          livePreviewText={livePreviewText}
          liveConsoleLines={liveConsoleLines}
          elapsedTime={elapsedTime}
          visualProgress={visualProgress}
          asrProgress={asrProgress}
          isCancelling={isCancelling}
          onCancel={cancelTranscription}
        />
      )}

      {step === 'results' && transcriptionResult && (
        <ResultsStep
          transcriptionResult={transcriptionResult}
          copiedText={copiedText}
          copying={copying}
          goToUploadStep={goToUploadStep}
          copyToClipboard={copyToClipboard}
          resultTab={resultTab}
          setResultTab={setResultTab}
          navigateTo={navigateTo}
          onTranscriptionUpdated={updated => {
            if (renderedGeneration === routeGeneration.current) setTranscriptionResult(updated);
          }}
          onRefreshTranscript={refreshCurrentTranscript}
        />
      )}
    </div>
  );
}
