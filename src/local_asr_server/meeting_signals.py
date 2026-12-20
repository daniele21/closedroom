"""Combine independent local hints without retaining raw process or call data."""
from __future__ import annotations

from dataclasses import dataclass

from local_asr_server.meeting_detection import (
    ActivityObservation, BROWSER_CALL, CoreAudioInputObserver, TEAMS, canonical_native_bundle,
)
from local_asr_server.meeting_power import PowerAssertionObserver


@dataclass(frozen=True)
class MeetingObservation(ActivityObservation):
    power_available: bool = False
    signal_source: str = "none"


class MeetingSignalObserver:
    def __init__(self, *, audio=None, power=None):
        self.audio = audio or CoreAudioInputObserver()
        self.power = power or PowerAssertionObserver()

    def scan(self, *, browser_enabled: bool = False) -> MeetingObservation:
        audio = self.audio.scan()
        native = set()
        if audio.capability == "supported":
            native = {app for bundle in audio.active_bundle_ids if (app := canonical_native_bundle(bundle))}
        assertions = self.power.scan(browser_enabled=browser_enabled is True)
        allowed = {TEAMS, BROWSER_CALL} if browser_enabled is True else {TEAMS}
        powered = allowed.intersection(assertions or ())
        # Positive evidence can survive loss of the other observer. An empty
        # power snapshot cannot establish that an unavailable mic is idle.
        source = "both" if native and powered else "coreaudio" if native else "power" if powered else "none"
        return MeetingObservation(
            capability="supported" if powered else audio.capability,
            active_bundle_ids=frozenset(native | powered),
            reason=audio.reason,
            active_input_processes=audio.active_input_processes,
            unattributed_input_processes=audio.unattributed_input_processes,
            power_available=assertions is not None,
            signal_source=source,
        )
