// History stores navigation hints only. Search terms, native tokens and meeting data
// must never be copied into a new URL or into navigation state.
const origins = ['home', 'meetings', 'projects', 'activities', 'analysis'] as const;
export type WorkspaceOrigin = typeof origins[number];

function isOrigin(page: unknown): page is WorkspaceOrigin {
  return origins.some(value => value === page);
}

export function readOrigin(state: unknown): WorkspaceOrigin {
  const origin = (state as { origin?: unknown } | null)?.origin;
  return isOrigin(origin) ? origin : 'meetings';
}

export function nextOrigin(page: string, previous: WorkspaceOrigin): WorkspaceOrigin {
  if (isOrigin(page)) return page;
  if (['meeting', 'transcription', 'recording'].includes(page)) return previous;
  return 'meetings';
}
