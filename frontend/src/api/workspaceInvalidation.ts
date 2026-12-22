import { workspaceCache } from './queryCache';
import type { TranscriptionJob } from './apiClient';

// Cache keys are view projections, never the canonical recording/job store.
const LISTS = ['projects:summary', 'project:overview:', 'meetings:', 'transcription:sources:'];
const terminal = new Set(['completed', 'failed', 'cancelled', 'interrupted']);
const seen = new Map<string, string>();
let discovered = false;

export function invalidateWorkspaceLists(drop = false) {
  workspaceCache.invalidate(key => LISTS.some(prefix => key.startsWith(prefix)), { drop });
}

function invalidateMeeting(id?: string | null, drop = false) {
  workspaceCache.invalidate(id ? key => key === 'meeting:' + id : 'meeting:', { drop });
}

function invalidateTurnRevisions(id?: string | null) {
  // Immutable snapshots for older revisions are not a useful stale-while-
  // revalidate result. Drop them (pages, search counts, contexts) immediately.
  workspaceCache.invalidate(id ? 'turns:' + encodeURIComponent(id) + ':' : 'turns:', { drop: true });
}

function invalidateTranscriptDescriptors(id?: string | null, drop = false) {
  workspaceCache.invalidate(key => id ? key === 'transcript:' + id : key.startsWith('transcript:'), { drop });
}

export function invalidateTranscript(id?: string | null, drop = false) {
  invalidateTurnRevisions(id);
  invalidateTranscriptDescriptors(id, drop);
  // An edit can change the latest applicable analysis. Recording identity is
  // not supplied by every transcript mutation, so conservatively revalidate
  // compact meeting/project projections without duplicating payloads.
  invalidateMeeting(undefined, drop);
  invalidateWorkspaceLists(drop);
}

export function resetWorkspaceScope() {
  seen.clear();
  discovered = false;
  workspaceCache.clear();
}

function remember(job: TranscriptionJob): boolean {
  const phase = terminal.has(job.status) ? job.status :
    job.current_step === 'preparing_notes' ? 'transcript_ready' : 'active';
  const previous = seen.get(job.id);
  if (previous === phase) return false;
  seen.delete(job.id);
  seen.set(job.id, phase);
  while (seen.size > 256) {
    const oldest = seen.keys().next().value;
    if (oldest === undefined) break;
    seen.delete(oldest);
  }
  return true;
}

/** Durable milestones only; never invalidate on every progress heartbeat. */
export function observeWorkspaceJob(job: TranscriptionJob, initial = false) {
  if (!remember(job) || initial) return;
  if (!terminal.has(job.status) && job.current_step !== 'preparing_notes') return;
  const recordingId = job.recording_id || (job.scope_type === 'recording' ? job.scope_id : null);
  const transcriptId = job.scope_type === 'transcription' ? job.scope_id : null;
  if (transcriptId) invalidateTranscript(transcriptId);
  else {
    invalidateMeeting(recordingId);
    if (job.type === 'transcription' || job.type === 'meeting_preparation' || job.type === 'diarization') {
      invalidateTurnRevisions();
      invalidateTranscriptDescriptors();
    }
    invalidateWorkspaceLists();
  }
}

export function observeWorkspaceJobs(jobs: TranscriptionJob[]) {
  const initial = !discovered;
  for (const job of jobs) observeWorkspaceJob(job, initial);
  discovered = true;
}

/**
 * Invalidate only explicit durable domain mutations. Raw chunks, reservations,
 * permission probes, preview reads and model controls never churn view caches.
 */
export function onWorkspaceMutation(url: string, method: string) {
  if (method === 'GET' || method === 'HEAD') return;
  const path = url.split('?')[0];
  if (path === '/v1/recordings' && method === 'POST') {
    invalidateWorkspaceLists();
    return;
  }
  const recording = /^\/v1\/recordings\/([^/]+)(.*)$/.exec(path);
  if (recording) {
    const id = decodeURIComponent(recording[1]);
    const action = recording[2];
    if (/^\/(notes|screenshots)(?:\/|$)/.test(action) && action !== '/notes/anchor') {
      // Note/screenshot edits are reconciled locally by their owning view.
      workspaceCache.invalidate(key => key === 'meeting:' + id);
      return;
    }
    if (!action || /^\/(?:capture\/(?:stop|cancel)|control\/stop|stop|finalize|recover|discard|transcriptions|transcription-jobs|analysis|visual-intelligence)(?:\/|$)/.test(action)) {
      const dropped = method === 'DELETE' || action === '/discard';
      invalidateMeeting(id, dropped);
      if (dropped) { invalidateTurnRevisions(); invalidateTranscriptDescriptors(undefined, true); }
      invalidateWorkspaceLists(dropped);
    }
    return;
  }
  const meeting = /^\/v1\/meetings\/([^/]+)(.*)$/.exec(path);
  if (meeting) {
    const id = decodeURIComponent(meeting[1]);
    const dropped = method === 'DELETE';
    invalidateMeeting(id, dropped);
    if (dropped) { invalidateTurnRevisions(); invalidateTranscriptDescriptors(undefined, true); }
    invalidateWorkspaceLists(dropped);
    return;
  }
  if (/^\/v1\/transcriptions\/[^/]+\/(?:turns\/(?:search|locate|contexts)|paragraphs\/search)$/.test(path)) return;
  const transcript = /^\/v1\/transcriptions\/([^/]+)(.*)$/.exec(path);
  if (transcript && !transcript[2].endsWith('/auto-link')) {
    if (method === 'DELETE' || transcript[1] === 'merge' || transcript[2] === '/split') {
      invalidateTranscript(undefined, method === 'DELETE');
    } else invalidateTranscript(decodeURIComponent(transcript[1]));
  } else if (path === '/v1/audio/transcriptions' || path === '/v1/analysis-jobs' || path === '/v1/analysis-pipelines') {
    invalidateWorkspaceLists();
  }
  if (path === '/v1/settings') workspaceCache.invalidate('transcription:sources:');
}
