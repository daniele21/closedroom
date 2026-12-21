import { compareAnchors } from './placeMarkers';
import { useLayoutEffect, useRef } from 'react';
import type { TranscriptionSegment, TurnLocation } from '../../api/apiClient';

export type TranscriptJump = { time: number; noteId?: string; screenshotId?: string };

// Match marker placement, including overlapping speakers and markers in silence.
// Only an explicit jump moves the reader. Playback ticks must not interrupt edits.
export function useTranscriptJump(
  jump: TranscriptJump | null, segments: TranscriptionSegment[], page: number,
  pageSize: number, setPage: (page: number) => void,
  remote?: { location?: TurnLocation; enabled: boolean },
) {
  const timeline = useRef<HTMLDivElement>(null);
  const completed = useRef<TranscriptJump | null>(null);
  useLayoutEffect(() => {
    if (!jump || completed.current === jump || !timeline.current) return;
    if (remote?.enabled && !remote.location) return;
    if (!remote?.enabled && !segments.length) return;
    const { time, noteId, screenshotId } = jump;
    const marker = noteId || screenshotId;
    const containing = segments.filter(segment => segment.start <= time && time <= segment.end)
      .sort((a, b) => compareAnchors(b, a))[0];
    const next = segments.findIndex(segment => segment.start > time);
    const index = containing ? segments.indexOf(containing) : next < 0
      ? segments.length - 1 : Math.max(0, next - (marker ? 1 : 0));
    const targetPage = remote?.enabled ? remote.location!.page : Math.floor(index / pageSize);
    if (targetPage !== page) {
      setPage(targetPage);
      return;
    }
    const selector = noteId ? `[data-user-note-id="${CSS.escape(noteId)}"] button`
      : screenshotId ? `[data-screenshot-id="${CSS.escape(screenshotId)}"]`
      : `[data-transcript-segment-id="${remote?.enabled ? remote.location!.segment_id : segments[index].id}"]`;
    const target = timeline.current.querySelector<HTMLElement>(selector);
    if (!target) return;
    completed.current = jump;
    target.focus({ preventScroll: true });
    target.scrollIntoView({ block: 'center', behavior: 'instant' });
  }, [jump, segments, page, pageSize, setPage, remote?.enabled, remote?.location]);
  return timeline;
}
