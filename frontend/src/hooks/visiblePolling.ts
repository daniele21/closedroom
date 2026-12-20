/** A single timer per visible shell. Focus and visibility events often arrive together. */
export function visiblePolling(refresh: () => void, intervalMs: number) {
  let timer: number | undefined;
  let lastRefresh = -Infinity;
  function stop() {
    if (timer !== undefined) window.clearInterval(timer);
    timer = undefined;
  }
  function tick() {
    if (document.hidden) return stop();
    lastRefresh = performance.now();
    refresh();
  }
  function update() {
    if (document.hidden) return stop();
    if (timer === undefined || performance.now() - lastRefresh >= 250) {
      stop();
      timer = window.setInterval(tick, intervalMs);
      tick();
    }
  }
  return { update, stop };
}
