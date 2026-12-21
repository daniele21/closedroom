import type { Meeting, Recording } from './apiClient';
import { workspaceCache } from './queryCache';

export type MeetingArchiveSummary = Pick<Meeting, 'id' | 'created_at' | 'project_name'> & {
  recording: Pick<Recording, 'title' | 'archived_at'>;
};

export interface MeetingArchiveSearchResponse {
  items: MeetingArchiveSummary[];
  total: number;
  page: number;
  limit: number;
  has_more: boolean;
}

let sessionPromise: Promise<void> | null = null;

async function ensureSession(): Promise<void> {
  if (!sessionPromise) {
    sessionPromise = fetch('/v1/session', { credentials: 'same-origin' }).then((response) => {
      if (!response.ok) throw new Error(`Session bootstrap failed: HTTP ${response.status}`);
    }).catch(error => {
      sessionPromise = null;
      throw error;
    });
  }
  return sessionPromise;
}

async function requestArchive(url: string, signal?: AbortSignal, retrying = false): Promise<Response> {
  await ensureSession();
  const response = await fetch(url, { credentials: 'same-origin', signal });
  if (response.ok) return response;
  if (response.status === 401 && !retrying) {
    sessionPromise = null;
    return requestArchive(url, signal, true);
  }

  let detail = `HTTP ${response.status}`;
  try {
    const payload = await response.json();
    detail = payload.detail || detail;
  } catch {
    // Preserve the HTTP status when the server did not return a JSON error payload.
  }
  throw new Error(detail);
}

const archiveKey = (query: string, page: number, limit: number, archived: boolean) =>
  'meetings:archive:' + JSON.stringify([query, Math.max(1, page), Math.max(1, Math.min(limit, 50)), archived]);

export function peekMeetingArchive(query: string, page: number, limit: number, archived: boolean) {
  return workspaceCache.peek<MeetingArchiveSearchResponse>(archiveKey(query, page, limit, archived));
}

export async function searchMeetingArchive(
  query: string,
  page = 1,
  limit = 25,
  signal?: AbortSignal,
  archived = false,
  force = false,
): Promise<MeetingArchiveSearchResponse> {
  const params = new URLSearchParams({
    q: query,
    page: String(Math.max(1, page)),
    limit: String(Math.max(1, Math.min(limit, 50))),
  });
  if (archived) params.set('archived', 'true');
  return workspaceCache.read<MeetingArchiveSearchResponse>(
    archiveKey(query, page, limit, archived),
    async requestSignal => (await requestArchive(`/v1/meeting-summaries?${params.toString()}`, requestSignal)).json(),
    { signal, force },
  );
}
