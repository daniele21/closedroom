import type { TranscriptionSegment } from '../../api/apiClient';

// Cumulative match counts need one number per page, even for frequent letters.
// Detailed offsets are only needed for the page currently being rendered.
function countHits(text: string, query: string) {
  const lower = text.toLowerCase();
  let count = 0;
  for (let i = lower.indexOf(query); i >= 0; i = lower.indexOf(query, i + query.length)) count++;
  return count;
}

export function searchPages(segments: readonly TranscriptionSegment[], term: string, pageSize: number) {
  const query = term.trim() ? term.toLowerCase() : '';
  const ends: number[] = [];
  let total = 0;
  if (query) {
    for (let start = 0; start < segments.length; start += pageSize) {
      const end = Math.min(start + pageSize, segments.length);
      for (let i = start; i < end; i++) total += countHits(segments[i].text, query);
      ends.push(total);
    }
  }
  return {
    total,
    pageFor: (match: number) => ends.findIndex(end => end > match),
    offsetsFor(page: number, visible: readonly TranscriptionSegment[]) {
      const offsets = new Map<number, number>();
      let offset = ends[page - 1] ?? 0;
      if (query && ends[page] > offset) {
        for (const segment of visible) {
          offsets.set(segment.id, offset);
          offset += countHits(segment.text, query);
        }
      }
      return offsets;
    },
  };
}
