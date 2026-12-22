import { useLayoutEffect, useState } from 'react';

type Surface = 'activities' | 'today' | 'project' | 'library' | 'quick' | 'digest';
type Anchor = {
  surface: Surface;
  demo: boolean;
  key: number;
  id: string;
  index: number;
  page: number;
  scroll: number;
  innerScroll: number;
};

// Keep only the last opened row in memory. History receives an opaque navigation
// hint, never a meeting identifier, search term or copy of the results.
let pending: Anchor | undefined;
let serial = 0;

export function useMeetingListReturn(surface: Surface, ids: string[], ready: boolean, demo: boolean) {
  const [anchor, setAnchor] = useState(() => pending?.surface === surface && pending.demo === demo
    && pending.key === history.state?.listReturn ? pending : undefined);
  const rows = () => document.querySelectorAll<HTMLButtonElement>(`[data-return-row="${surface}"]`);

  useLayoutEffect(() => {
    if (!ready || !anchor || pending !== anchor) return;
    const buttons = rows();
    const found = ids.indexOf(anchor.id);
    // If archived, removed or reassigned, use the next row or the last survivor.
    const button = buttons[found < 0 ? Math.min(anchor.index, ids.length - 1) : found];
    if (!button) return;
    const frame = requestAnimationFrame(() => {
      if (pending !== anchor || !button.isConnected) return;
      pending = undefined;
      window.scrollTo({ top: anchor.scroll, behavior: 'instant' });
      const pane = button.closest('.overflow-y-auto');
      if (pane) pane.scrollTop = anchor.innerScroll;
      button.focus({ preventScroll: true });
      button.scrollIntoView({ block: 'nearest', behavior: 'instant' });
    });
    return () => cancelAnimationFrame(frame);
  });

  function remember(id: string, page = 1, inPlace = false) {
    const index = ids.indexOf(id);
    if (index < 0) return;
    const innerScroll = rows()[index]?.closest('.overflow-y-auto')?.scrollTop ?? 0;
    pending = { surface, demo, key: ++serial, id, index, page, scroll: window.scrollY, innerScroll };
    if (inPlace) {
      setAnchor(pending);
      return;
    }
    history.replaceState({ ...history.state, listReturn: serial }, '');
  }
  function cancelReturn() {
    if (pending === anchor) pending = undefined;
  }
  return { remember, rememberInPlace: (id: string) => remember(id, 1, true), cancelReturn, returnPage: anchor?.page ?? 1 };
}
