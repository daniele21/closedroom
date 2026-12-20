// One instance per source per native session. No timers, audio storage or device decisions.
export function createSilenceAdvisory() {
  let since: number | undefined;
  let previous: number | undefined;
  let notified = false;
  function reset() {
    since = previous = undefined;
    notified = false;
  }
  function observe(db: number, now: number): boolean {
    if (!Number.isFinite(db) || !Number.isFinite(now) || db > -100 || db < -120) {
      reset();
      return false;
    }
    // A disconnected stream or a sleeping UI is not evidence of silence.
    if (previous !== undefined && (now < previous || now - previous > 3000)) reset();
    previous = now;
    since ??= now;
    if (notified || now - since < 120000) return false;
    notified = true;
    return true;
  }
  return { observe, reset };
}
