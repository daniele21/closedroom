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
  return searchFromEnds(ends, total, term);
}

export function searchFromEnds(ends: readonly number[], total: number, term: string) {
  const query = term.trim() ? term.toLowerCase() : '';
  return {
    total,
    pageFor: (match: number) => {
      let low = 0, high = ends.length;
      while (low < high) {
        const mid = low + Math.floor((high - low) / 2);
        if (ends[mid] > match) high = mid;
        else low = mid + 1;
      }
      return low < ends.length && match >= 0 ? low : -1;
    },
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


// Match source text using exactly the lowercased literal search used by counts.
// Map the rare expanding case conversion (e.g. İ) to original UTF-16 offsets.
export function splitSearchText(text: string, term: string): Array<{ text: string; hit: boolean }> {
  if (!term.trim()) return [{ text, hit: false }];
  const lower = text.toLowerCase(), needle = term.toLowerCase();
  const starts: number[] = [], ends: number[] = [];
  if (lower.length !== text.length) {
    let source = 0;
    for (const char of text) {
      for (let i = 0; i < char.toLowerCase().length; i++) {
        starts.push(source);
        ends.push(source + char.length);
      }
      source += char.length;
    }
  }
  const parts: Array<{ text: string; hit: boolean }> = [];
  let cursor = 0;
  for (let i = lower.indexOf(needle); i >= 0; i = lower.indexOf(needle, i + needle.length)) {
    const start = starts.length ? starts[i] : i;
    const end = ends.length ? ends[i + needle.length - 1] : i + needle.length;
    if (start > cursor) parts.push({ text: text.slice(cursor, start), hit: false });
    // Preserve visible source exactly, even when two lowercased positions map to a single source char.
    parts.push({ text: text.slice(Math.max(start, cursor), end), hit: true });
    cursor = Math.max(cursor, end);
  }
  if (cursor < text.length) parts.push({ text: text.slice(cursor), hit: false });
  return parts;
}
