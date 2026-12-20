"""Content-free, default-on microphone activity suggestions for supported macOS apps.

CoreAudio is queried for input-running processes. No audio stream is opened,
and browser processes are deliberately excluded: Chrome using a microphone
does not establish that its active tab is a meeting.
"""
from __future__ import annotations

import ctypes
import platform
import sys
import time
import uuid
from dataclasses import dataclass
from typing import Callable


TEAMS = "com.microsoft.teams2"
ZOOM = "us.zoom.xos"
BROWSER_CALL = "browser.webrtc"  # Synthetic signal, never a CoreAudio bundle.
SUPPORTED_APPS = {
    ZOOM: "Zoom",
    TEAMS: "Microsoft Teams",
    "com.microsoft.teams": "Microsoft Teams",
    BROWSER_CALL: "WebRTC",
}
_TEAMS_BUNDLES = frozenset(
    bundle + suffix
    for bundle in (TEAMS, "com.microsoft.teams")
    for suffix in ("", ".helper", ".helper.Renderer")
)


def canonical_native_bundle(bundle: str) -> str | None:
    """Collapse exact Teams aliases; unrelated helpers and browsers never qualify."""
    if bundle in _TEAMS_BUNDLES:
        return TEAMS
    return ZOOM if bundle == ZOOM else None


_GLOBAL_SCOPE = int.from_bytes(b"glob", "big")
_SYSTEM_OBJECT = 1
_PROCESS_LIST = int.from_bytes(b"prs#", "big")
_PROCESS_PID = int.from_bytes(b"ppid", "big")
_PROCESS_BUNDLE = int.from_bytes(b"pbid", "big")
_CF_UTF8 = 0x08000100
_PROCESS_INPUT = int.from_bytes(b"piri", "big")


class AudioPropertyAddress(ctypes.Structure):
    _fields_ = [
        ("selector", ctypes.c_uint32),
        ("scope", ctypes.c_uint32),
        ("element", ctypes.c_uint32),
    ]


@dataclass(frozen=True)
class ActivityObservation:
    capability: str  # supported | unsupported | unknown
    active_bundle_ids: frozenset[str] = frozenset()
    reason: str = ""
    active_input_processes: int = 0
    unattributed_input_processes: int = 0


class CoreAudioInputObserver:
    """Fail closed: never infer an inactive meeting from unsupported CoreAudio."""

    def __init__(self, *, audio=None, app_lookup: Callable[[int], str | None] | None = None):
        self._audio = audio
        self._app_lookup = app_lookup

    @staticmethod
    def _available() -> bool:
        if sys.platform != "darwin":
            return False
        version = platform.mac_ver()[0]
        try:
            return tuple(int(x) for x in version.split(".")[:2]) >= (14, 2)
        except (ValueError, TypeError):
            return False

    def scan(self) -> ActivityObservation:
        if self._audio is None and not self._available():
            return ActivityObservation("unsupported", reason="macos_14_2_required")
        try:
            audio = self._audio or ctypes.CDLL(
                "/System/Library/Frameworks/CoreAudio.framework/CoreAudio"
            )
            lookup = self._app_lookup or self._bundle_for_pid
            active, unattributed = self._active_process_bundles(audio, lookup)
            recognized = {app for bundle in active if (app := canonical_native_bundle(bundle))}
            return ActivityObservation(
                "supported", frozenset(recognized),
                active_input_processes=len(active) + unattributed,
                unattributed_input_processes=unattributed,
            )
        except Exception:
            # OSStatus, dynamic PyObjC failures and races must fail closed.
            return ActivityObservation("unknown", reason="coreaudio_unavailable")

    @staticmethod
    def _bundle_for_pid(pid: int) -> str | None:
        try:
            from AppKit import NSRunningApplication
            app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
            return str(app.bundleIdentifier()) if app and app.bundleIdentifier() else None
        except (ImportError, AttributeError):
            return None

    @staticmethod
    def _active_process_bundles(audio, lookup: Callable[[int], str | None] | None = None) -> tuple[list[str], int]:
        """Use CoreAudio's *own* bundle ID; PID/NSRunningApplication is fallback.

        Call media often runs in a helper process without a regular
        NSRunningApplication entry. Only an active CoreAudio INPUT property
        can nominate a supported app; no window, audio or process inventory
        is collected. CoreAudio transfers ownership of the CFString.
        """
        audio.AudioObjectGetPropertyDataSize.argtypes = [
            ctypes.c_uint32, ctypes.POINTER(AudioPropertyAddress),
            ctypes.c_uint32, ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32),
        ]
        audio.AudioObjectGetPropertyDataSize.restype = ctypes.c_int32
        audio.AudioObjectGetPropertyData.argtypes = [
            ctypes.c_uint32, ctypes.POINTER(AudioPropertyAddress),
            ctypes.c_uint32, ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32),
            ctypes.c_void_p,
        ]
        audio.AudioObjectGetPropertyData.restype = ctypes.c_int32

        def read(object_id: int, selector: int, ctype):
            address = AudioPropertyAddress(selector, _GLOBAL_SCOPE, 0)
            data = ctype()
            size = ctypes.c_uint32(ctypes.sizeof(data))
            status = audio.AudioObjectGetPropertyData(
                object_id, ctypes.byref(address), 0, None,
                ctypes.byref(size), ctypes.byref(data),
            )
            if status != 0 or size.value != ctypes.sizeof(data):
                raise RuntimeError("CoreAudio process property unavailable")
            return data.value

        address = AudioPropertyAddress(_PROCESS_LIST, _GLOBAL_SCOPE, 0)
        size = ctypes.c_uint32(0)
        if audio.AudioObjectGetPropertyDataSize(
            _SYSTEM_OBJECT, ctypes.byref(address), 0, None, ctypes.byref(size)
        ) != 0:
            raise RuntimeError("CoreAudio process list unavailable")
        if size.value % ctypes.sizeof(ctypes.c_uint32) or size.value > 262144:
            raise RuntimeError("Invalid CoreAudio process list size")
        if not size.value:
            return [], 0
        entries = (ctypes.c_uint32 * (size.value // 4))()
        if audio.AudioObjectGetPropertyData(
            _SYSTEM_OBJECT, ctypes.byref(address), 0, None,
            ctypes.byref(size), ctypes.byref(entries),
        ) != 0:
            raise RuntimeError("CoreAudio process list changed")

        # Load lazily: test doubles and unsupported environments need no
        # CoreFoundation. A CFStringRef returned by CoreAudio is owned by us.
        core_foundation = None
        def read_bundle(object_id: int) -> str | None:
            nonlocal core_foundation
            address = AudioPropertyAddress(_PROCESS_BUNDLE, _GLOBAL_SCOPE, 0)
            value = ctypes.c_void_p()
            size = ctypes.c_uint32(ctypes.sizeof(value))
            status = audio.AudioObjectGetPropertyData(
                object_id, ctypes.byref(address), 0, None,
                ctypes.byref(size), ctypes.byref(value),
            )
            if status != 0 or size.value != ctypes.sizeof(value) or not value.value:
                return None
            if core_foundation is None:
                core_foundation = ctypes.CDLL(
                    "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation"
                )
                core_foundation.CFStringGetCString.argtypes = [
                    ctypes.c_void_p, ctypes.c_void_p, ctypes.c_long, ctypes.c_uint32
                ]
                core_foundation.CFStringGetCString.restype = ctypes.c_bool
                core_foundation.CFRelease.argtypes = [ctypes.c_void_p]
                core_foundation.CFRelease.restype = None
            try:
                buf = ctypes.create_string_buffer(2048)
                if not core_foundation.CFStringGetCString(value, buf, len(buf), _CF_UTF8):
                    return None
                return buf.value.decode("utf-8")
            finally:
                core_foundation.CFRelease(value)

        bundles: list[str] = []
        unattributed = 0
        for object_id in entries[:size.value // 4]:
            try:
                if not read(object_id, _PROCESS_INPUT, ctypes.c_uint32):
                    continue
                bundle = read_bundle(object_id)
                if not bundle and lookup is not None:
                    pid = read(object_id, _PROCESS_PID, ctypes.c_int32)
                    bundle = lookup(pid) if pid > 0 else None
                if bundle:
                    bundles.append(bundle)
                else:
                    unattributed += 1
            except (RuntimeError, OSError):
                # A process can exit between enumerating it and reading
                # properties. Never promote such races to a meeting.
                unattributed += 1
        return bundles, unattributed


@dataclass
class MeetingCandidate:
    candidate_id: str
    bundle_id: str
    first_seen: float
    last_seen: float
    prompted: bool = False
    dismissed: bool = False
    # Delivery is separate from offering the menu-bar action. macOS acceptance
    # is asynchronous and may fail even after a candidate is recognized.
    notification_attempts: int = 0
    notification_pending_since: float | None = None
    notification_retry_at: float = 0.0
    notification_enqueued: bool = False
    notification_last_result: str = "not_requested"


class MeetingSuggestionPolicy:
    """Volatile per-call policy; no transcript, application inventory or storage."""

    def __init__(self, *, activation_seconds: float = 4,
                 end_grace_seconds: float = 25):
        self.activation_seconds = activation_seconds
        self.end_grace_seconds = end_grace_seconds
        self._sessions: dict[str, MeetingCandidate] = {}
        self._active: set[str] = set()

    # Two missed five-second menu polls cannot establish continuous evidence.
    CONFIRMATION_GAP_SECONDS = 10.0

    NOTIFICATION_MAX_ATTEMPTS = 3
    NOTIFICATION_TIMEOUT_SECONDS = 20.0
    NOTIFICATION_RETRY_SECONDS = 15.0

    def reset(self) -> None:
        self._sessions.clear()
        self._active.clear()

    def forget_browser(self) -> None:
        """Immediate opt-out invalidates pending browser actions and callbacks."""
        self._sessions.pop(BROWSER_CALL, None)
        self._active.discard(BROWSER_CALL)

    def begin_notification(self, candidate_id: str, *, now: float | None = None) -> int | None:
        """Reserve one bounded OS submission; never consume retries for denied permission."""
        now = time.monotonic() if now is None else now
        candidate = self.active_candidate(candidate_id, now=now)
        if (candidate is None or candidate.bundle_id not in self._active or not candidate.prompted
                or candidate.dismissed or candidate.notification_enqueued):
            return None
        if candidate.notification_pending_since is not None:
            if now - candidate.notification_pending_since < self.NOTIFICATION_TIMEOUT_SECONDS:
                return None
            # A missing callback is not a successful submission.
            candidate.notification_pending_since = None
            candidate.notification_last_result = "timeout"
            candidate.notification_retry_at = now + self.NOTIFICATION_RETRY_SECONDS
        if (candidate.notification_attempts >= self.NOTIFICATION_MAX_ATTEMPTS
                or now < candidate.notification_retry_at):
            return None
        candidate.notification_attempts += 1
        candidate.notification_pending_since = now
        candidate.notification_last_result = "pending"
        return candidate.notification_attempts

    def finish_notification(self, candidate_id: str, attempt: int, accepted: bool,
                            *, now: float | None = None) -> bool:
        """Reject stale/duplicate callbacks, including after a call was dismissed."""
        now = time.monotonic() if now is None else now
        candidate = self.active_candidate(candidate_id, now=now)
        if (candidate is None or candidate.dismissed or candidate.notification_enqueued
                or candidate.notification_pending_since is None
                or candidate.notification_attempts != attempt):
            return False
        candidate.notification_pending_since = None
        candidate.notification_enqueued = accepted
        candidate.notification_last_result = "enqueued" if accepted else "failed"
        if not accepted:
            candidate.notification_retry_at = now + self.NOTIFICATION_RETRY_SECONDS
        return True

    def notification_status(self, candidate_id: str | None) -> dict:
        candidate = self.active_candidate(candidate_id) if candidate_id else None
        if candidate is None:
            return {"state": "idle", "attempts": 0}
        if candidate.notification_enqueued:
            state = "enqueued"
        elif candidate.notification_pending_since is not None:
            state = "pending"
        elif candidate.notification_attempts >= self.NOTIFICATION_MAX_ATTEMPTS:
            state = "retry_exhausted"
        else:
            state = candidate.notification_last_result
        return {"state": state, "attempts": candidate.notification_attempts}

    def active_candidate(self, candidate_id: str, *, now: float | None = None) -> MeetingCandidate | None:
        now = time.monotonic() if now is None else now
        for candidate in self._sessions.values():
            if (candidate.candidate_id == candidate_id and not candidate.dismissed
                    and 0 <= now - candidate.last_seen < self.end_grace_seconds):
                return candidate
        return None

    def resolve_action(self, candidate_id: str, action: str, *, now: float | None = None) -> bool:
        candidate = self.active_candidate(candidate_id, now=now)
        if candidate is None or candidate.dismissed or action not in {"record", "ignore", "dismiss"}:
            return False
        if action == "record" and (not candidate.prompted or candidate.bundle_id not in self._active):
            return False
        candidate.dismissed = True
        return action == "record"

    def observe(self, observation: ActivityObservation, *, enabled: bool,
                busy: bool, now: float | None = None) -> list[MeetingCandidate]:
        now = time.monotonic() if now is None else now
        if not enabled:
            self.reset()
            return []
        signals = observation.active_bundle_ids if observation.capability == "supported" else ()
        self._active = {app for bundle in signals if (app := canonical_native_bundle(bundle))}
        if BROWSER_CALL in signals:
            self._active.add(BROWSER_CALL)

        # Only an already offered/suppressed session earns mute grace. Missing
        # evidence must never advance initial confirmation or revive an old ID.
        for bundle, session in list(self._sessions.items()):
            gap = now - session.last_seen
            interrupted = bundle not in self._active or gap >= self.CONFIRMATION_GAP_SECONDS
            pending = not (session.prompted or session.dismissed)
            if gap < 0 or gap >= self.end_grace_seconds or (pending and interrupted):
                del self._sessions[bundle]

        priority = (TEAMS, ZOOM, BROWSER_CALL)
        for bundle in self._active:
            if bundle not in self._sessions:
                self._sessions[bundle] = MeetingCandidate(str(uuid.uuid4()), bundle, now, now)
            self._sessions[bundle].last_seen = now
        if busy:
            for candidate in self._sessions.values():
                candidate.dismissed = True
            return []

        # The menu has one slot. Native attribution must complete its own
        # debounce even if a generic WebRTC hint was already present.
        preferred = next((app for app in priority if app in self._active), None)
        if preferred is None:
            return []
        candidate = self._sessions[preferred]
        if now - candidate.first_seen < self.activation_seconds:
            return []

        if preferred != BROWSER_CALL and BROWSER_CALL in self._active:
            browser = self._sessions[BROWSER_CALL]
            if browser.prompted and not (candidate.prompted or candidate.dismissed):
                # Both signals are live. Upgrade in place without a second
                # notification or losing an explicit "Not now" decision.
                browser.bundle_id = preferred
                self._sessions[preferred] = browser
                self._sessions[BROWSER_CALL] = candidate
                candidate.bundle_id = BROWSER_CALL
                candidate.dismissed = True
                return []
            # Do not fire a delayed WebRTC offer when the native mic goes quiet.
            browser.dismissed = True

        if candidate.prompted or candidate.dismissed:
            return []
        for other in self._sessions.values():
            if other.prompted and not other.dismissed:
                if other.bundle_id in self._active:
                    return []
                # A different provider is confirmed. Retire the now stale
                # token without transferring it to a new call.
                other.dismissed = True
        candidate.prompted = True
        return [candidate]
