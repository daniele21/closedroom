import { use } from 'react';

// Keep a stable promise across Suspense retries. Cache only the fixture module,
// never generated meetings, locale-specific values or real workspace data.
let fixtures: Promise<typeof import('./demoData')> | undefined;

export function useDemoData(enabled: boolean) {
  if (!enabled) return null;
  fixtures ??= import('./demoData');
  return use(fixtures);
}
