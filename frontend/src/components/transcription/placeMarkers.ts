import type { TranscriptionSegment } from '../../api/apiClient';

// Latest start wins, then shortest end and lowest ID. Put the winner on top
// of the sweep stack, without changing source order in the transcript.
export function compareAnchors(a: TranscriptionSegment, b: TranscriptionSegment) {
  return a.start - b.start || b.end - a.end || b.id - a.id;
}

export function placeMarkers<T extends { timestamp: number; sequence: number }>(
  orderedSegments: readonly TranscriptionSegment[],
  markers: readonly T[],
  markerId: (marker: T) => string,
) {
  const anchored = new Map<number, T[]>();
  const standalone: T[] = [];
  const stack: TranscriptionSegment[] = [];
  let cursor = 0;
  const ordered = [...markers].sort((a, b) => (
    a.timestamp - b.timestamp || a.sequence - b.sequence || markerId(a).localeCompare(markerId(b))
  ));
  for (const marker of ordered) {
    // Both endpoints are inclusive. Each segment enters and leaves at most once.
    while (cursor < orderedSegments.length && orderedSegments[cursor].start <= marker.timestamp) {
      stack.push(orderedSegments[cursor++]);
    }
    while (stack.length && stack[stack.length - 1].end < marker.timestamp) stack.pop();
    const anchor = stack[stack.length - 1];
    if (!anchor) {
      standalone.push(marker);
    } else {
      const current = anchored.get(anchor.id);
      if (current) current.push(marker);
      else anchored.set(anchor.id, [marker]);
    }
  }
  return { anchored, standalone };
}
