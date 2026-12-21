import { useLayoutEffect, useRef, useState } from 'react';

// Only an explicit user action can request playback. A new request supersedes
// an outstanding metadata load; late events belong to the old audio element.
export function useMeetingPlayback(recordingId: string | null) {
  const audioRef = useRef<HTMLAudioElement>(null);
  const pending = useRef<number | null>(null);
  const [open, setOpen] = useState(false);
  const [currentTime, setCurrentTime] = useState(0);
  const [playbackRate, setPlaybackRate] = useState(1);
  const [unavailable, setUnavailable] = useState(false);

  function pause() {
    pending.current = null;
    audioRef.current?.pause();
  }

  function close() {
    pause();
    setOpen(false);
    setCurrentTime(0);
    setUnavailable(false);
  }

  useLayoutEffect(close, [recordingId]);

  function applySeek(audio: HTMLAudioElement) {
    if (audio !== audioRef.current || audio.readyState < 1 || pending.current === null) return;
    const time = pending.current;
    pending.current = null;
    if (Number.isFinite(audio.duration) && time >= audio.duration) {
      audio.pause();
      setUnavailable(true);
      return;
    }
    audio.currentTime = time;
    setCurrentTime(time);
    // Keep native controls usable if WebKit requires a fresh playback gesture.
    void audio.play().catch((error) => {
      if (audioRef.current === audio && audio.paused && error.name !== 'AbortError') setUnavailable(true);
    });
  }

  function seek(time: number) {
    if (!Number.isFinite(time) || time < 0) return;
    pending.current = time;
    setUnavailable(false);
    setOpen(true);
    const audio = audioRef.current;
    if (audio?.error) audio.load();
    else if (audio) applySeek(audio);
  }

  return {
    audioRef, open, currentTime, playbackRate, setPlaybackRate, seek, pause, close, unavailable,
    toggle: () => open ? close() : seek(0),
    onMetadata(audio: HTMLAudioElement) {
      audio.playbackRate = playbackRate;
      applySeek(audio);
    },
    onError() {
      pending.current = null;
      setUnavailable(true);
    },
    onPlaying: () => setUnavailable(false),
    onTimeUpdate: setCurrentTime,
  };
}
