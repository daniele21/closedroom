import { useCallback, useRef, useState } from 'react';

/** A section becomes demanded once it enters (or approaches) the viewport.
 * Sticky within its owner, but never carried to a different meeting. */
export function useSectionDemand(owner: string | null, rootMargin = '96px') {
  const [demandedOwner, setDemandedOwner] = useState<string | null>(null);
  const observer = useRef<IntersectionObserver | null>(null);
  const disconnect = useCallback(() => {
    observer.current?.disconnect();
    observer.current = null;
  }, []);
  const ref = useCallback((element: HTMLElement | null) => {
    disconnect();
    if (!element || !owner || demandedOwner === owner) return;
    if (typeof IntersectionObserver === 'undefined') {
      setDemandedOwner(owner);
      return;
    }
    const instance = new IntersectionObserver((entries) => {
      if (observer.current !== instance || !entries.some((entry) => entry.isIntersecting)) return;
      setDemandedOwner(owner);
      disconnect();
    }, { rootMargin });
    observer.current = instance;
    instance.observe(element);
  }, [disconnect, owner, demandedOwner, rootMargin]);
  return { ref, demanded: Boolean(owner && demandedOwner === owner) };
}
