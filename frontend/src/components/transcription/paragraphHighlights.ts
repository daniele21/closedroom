import type { ParagraphFragment } from '../../api/apiClient';

export type HighlightRun = { text: string; hit: boolean; active: boolean };

/** Same overlapping literal starts as the original FullTextView. Prefix/suffix
 * cover phrases spanning fragment boundaries; only owned starts count toward
 * the page's global offset. Show the selected hit even when others overlap it.
 */
export function paragraphHighlights(fragment: ParagraphFragment, query: string, offset: number, activeMatch: number) {
  const { text, before_text: before, after_text: after } = fragment;
  if (!query.trim()) return { count: 0, runs: [{ text, hit: false, active: false }] };
  const joined = before + text + after;
  const lower = joined.toLowerCase(), needle = query.toLowerCase();
  const first = before.length, last = first + text.length;
  const lowerFirst = before.toLowerCase().length, lowerLast = lowerFirst + text.toLowerCase().length;
  const starts: number[] = [], ends: number[] = [];
  if (lower.length !== joined.length) {
    let source = 0;
    for (const char of joined) {
      for (let i = 0; i < char.toLowerCase().length; i++) {
        starts.push(source);
        ends.push(source + char.length);
      }
      source += char.length;
    }
  }
  const matches: Array<{ start: number; end: number; owned: boolean }> = [];
  let previous = 0, count = 0;
  for (let position = lower.indexOf(needle); position >= 0 && position < lowerLast; position = lower.indexOf(needle, position + 1)) {
    if (position + needle.length <= lowerFirst) continue;
    const start = starts.length ? starts[position] : position;
    const end = ends.length ? ends[position + needle.length - 1] : position + needle.length;
    const owned = position >= lowerFirst;
    if (owned) count++; else previous++;
    matches.push({ start: Math.max(first, start) - first, end: Math.min(last, end) - first, owned });
  }

  // Difference-array scan combines overlapping marks in linear visible-text
  // space, keeping the active match independently addressable.
  const covered = new Int32Array(text.length + 1);
  const selected = new Int32Array(text.length + 1);
  for (const [i, match] of matches.entries()) {
    if (match.end <= match.start || match.start < 0 || match.end > text.length) continue;
    covered[match.start]++;
    covered[match.end]--;
    if (offset - previous + i === activeMatch) {
      selected[match.start]++;
      selected[match.end]--;
    }
  }
  const runs: HighlightRun[] = [];
  let cover = 0, selection = 0, cursor = 0;
  let hit = false, active = false;
  for (let i = 0; i < text.length; i++) {
    cover += covered[i];
    selection += selected[i];
    const nextHit = cover > 0, nextActive = selection > 0;
    if (nextHit !== hit || nextActive !== active) {
      if (i > cursor) runs.push({ text: text.slice(cursor, i), hit, active });
      cursor = i;
      hit = nextHit;
      active = nextActive;
    }
  }
  if (cursor < text.length) runs.push({ text: text.slice(cursor), hit, active });
  return { count, runs };
}
