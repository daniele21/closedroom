"""Replay synthetic five-second samples without native APIs, capture or notifications."""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from local_asr_server.meeting_detection import (
    ActivityObservation, BROWSER_CALL, MeetingSuggestionPolicy, TEAMS, ZOOM,
)
from local_asr_server.meeting_power import classify_assertion
from local_asr_server.meeting_signals import MeetingSignalObserver


class Replay:
    def __init__(self):
        self.frame = ""

    def scan(self, *, browser_enabled=None):
        if browser_enabled is None:
            apps = {"t": TEAMS, "z": ZOOM, "c": "com.google.Chrome"}
            return ActivityObservation("supported", frozenset(apps[k] for k in self.frame if k in apps))
        hints = {
            "m": ("MSTeams", "Call in progress"),
            "w": ("Google Chrome", "WebRTC has active PeerConnections"),
            "v": ("Google Chrome", "Video Wake Lock"),
        }
        return {hint for k in self.frame if k in hints
                if (hint := classify_assertion(*hints[k], browser_enabled=browser_enabled))}


def benchmark(rounds=100):
    cases = [
        ("idle", "- - -", True, []),
        ("browser_mic_playback", "cv cv cv", True, []),
        ("opt_out", "w w w", False, []),
        ("transient", "t - t", True, []),
        ("busy", "t t t", True, []),
        ("mute", "m m - m m", False, [TEAMS]),
        ("overlap", "tw tw w w", True, [TEAMS]),
        ("browser", "w w w", True, [BROWSER_CALL]),
        ("zoom", "z z z", False, [ZOOM]),
    ]
    feed = Replay()
    observer = MeetingSignalObserver(audio=feed, power=feed)
    samples = 0
    start = time.process_time()
    for _ in range(rounds):
        for name, frames, enabled, expected in cases:
            policy = MeetingSuggestionPolicy()
            offers = []
            for index, frame in enumerate(frames.split()):
                feed.frame = frame
                event = observer.scan(browser_enabled=enabled)
                offers.extend(c.bundle_id for c in policy.observe(
                    event, enabled=True, busy=name == "busy", now=index * 5))
                samples += 1
            if offers != expected:
                raise AssertionError(name)
    return {"synthetic": True, "scenarios": len(cases), "rounds": rounds, "samples": samples,
            "cpu_us_per_sample": round((time.process_time() - start) * 1e6 / samples, 2)}


if __name__ == "__main__":
    print(json.dumps(benchmark()))
