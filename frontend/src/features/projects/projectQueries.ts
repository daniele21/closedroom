import { useCallback, useEffect, useRef, useState } from 'react';
import { ApiClient, type Project, type ProjectSummary } from '../../api/apiClient';
import { workspaceCache } from '../../api/queryCache';

export const PROJECT_SUMMARY_KEY = 'projects:summary';
export const projectOverviewKey = (name: string) => 'project:overview:' + encodeURIComponent(name);
export const loadProjectSummaries = async (signal: AbortSignal): Promise<ProjectSummary[]> =>
  (await ApiClient.listProjectSummaries(signal)).items || [];
export const loadProjectOverview = async (name: string, signal: AbortSignal): Promise<Project> =>
  (await ApiClient.getProjectOverview(name, signal)).project;

export const prefetchProjectSummaries = (signal?: AbortSignal) =>
  workspaceCache.prefetch(PROJECT_SUMMARY_KEY, loadProjectSummaries, { signal });
export const prefetchProjectOverview = (name: string, signal?: AbortSignal) =>
  workspaceCache.prefetch(projectOverviewKey(name), requestedSignal => loadProjectOverview(name, requestedSignal), { signal });

interface QueryState<T> {
  key: string | null;
  data?: T;
  loading: boolean;
  error: string | null;
}

function readSnapshot<T>(key: string | null): QueryState<T> {
  const data = key === null ? undefined : workspaceCache.peek<T>(key);
  return { key, data, loading: key !== null && (data === undefined || !workspaceCache.isFresh(key)), error: null };
}

/**
 * Project query observers pin only the currently visible cache entry.
 * Each effect owns its request; a late result cannot replace another project.
 */
function useProjectQuery<T>(key: string | null, fetcher: (signal: AbortSignal) => Promise<T>) {
  const [state, setState] = useState<QueryState<T>>(() => readSnapshot(key));
  const refreshRef = useRef<() => Promise<T | undefined>>(async () => undefined);
  const refresh = useCallback(() => refreshRef.current(), []);

  useEffect(() => {
    if (key === null) {
      setState(readSnapshot<T>(null));
      return;
    }
    let mounted = true;
    let generation = 0;
    let aborter: AbortController | null = null;
    const run = async (force = false): Promise<T | undefined> => {
      const current = ++generation;
      aborter?.abort();
      const controller = new AbortController();
      aborter = controller;
      const previous = workspaceCache.peek<T>(key);
      setState({ key, data: previous, loading: force || previous === undefined || !workspaceCache.isFresh(key), error: null });
      try {
        const data = await workspaceCache.read<T>(key, fetcher, { signal: controller.signal, force });
        if (mounted && generation === current) setState({ key, data, loading: false, error: null });
        return data;
      } catch (reason) {
        if (mounted && generation === current && !controller.signal.aborted) {
          const message = reason instanceof Error ? reason.message : String(reason);
          setState({ key, data: workspaceCache.peek<T>(key), loading: false, error: message });
        }
        return undefined;
      }
    };
    refreshRef.current = () => run(true);
    const unsubscribe = workspaceCache.subscribe(key, event => {
      if (event === 'invalidated') {
        void run();
      } else if (event === 'removed') {
        // Clearing the workspace is not an ordinary invalidation. Do not fetch
        // or retain data from the previous workspace after a reset.
        generation += 1;
        aborter?.abort();
        setState({ key, data: undefined, loading: false, error: null });
      } else {
        const current = workspaceCache.peek<T>(key);
        if (current !== undefined) setState({ key, data: current, loading: false, error: null });
      }
    });
    void run();
    return () => {
      mounted = false;
      aborter?.abort();
      unsubscribe();
      refreshRef.current = async () => undefined;
    };
  }, [key, fetcher]);

  // On the render changing the selected project, show the matching cache entry
  // immediately instead of even one frame of the previous project's details.
  const current = state.key === key ? state : readSnapshot<T>(key);
  return { ...current, refresh };
}

export function useProjectSummaries(enabled = true) {
  return useProjectQuery<ProjectSummary[]>(enabled ? PROJECT_SUMMARY_KEY : null, loadProjectSummaries);
}

export function useProjectOverview(name: string | null) {
  const read = useCallback((signal: AbortSignal) => loadProjectOverview(name!, signal), [name]);
  return useProjectQuery<Project>(name === null ? null : projectOverviewKey(name), read);
}
