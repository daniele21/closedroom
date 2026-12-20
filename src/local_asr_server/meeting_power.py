"""Local macOS call hints. Return only normalized identifiers, never assertion data."""
from __future__ import annotations

import ctypes as C
import sys
from contextlib import ExitStack

_TEAMS = frozenset({"MSTeams", "Microsoft Teams", "Microsoft Teams WebView", "Microsoft Teams (work or school)"})
_BROWSERS = frozenset({"Google Chrome", "Chromium", "Microsoft Edge", "Brave Browser", "Arc", "Vivaldi", "Opera"})
_HELPER_SUFFIXES = (" Helper", " Helper (Renderer)", " Helper (Plugin)", " Helper (GPU)")
_CHROMIUM = _BROWSERS | {browser + suffix for browser in _BROWSERS for suffix in _HELPER_SUFFIXES}
_UTF8 = 0x08000100
_MAX_ASSERTIONS = 4096


def classify_assertion(process: str, name: str, *, browser_enabled: bool) -> str | None:
    """Match call-specific signals. A generic video wake lock also occurs during playback."""
    signal = name.strip().casefold()
    if process in _TEAMS and signal in {"call in progress", "microsoft teams call in progress"}:
        return "com.microsoft.teams2"
    if browser_enabled and process in _CHROMIUM and signal == "webrtc has active peerconnections":
        return "browser.webrtc"
    return None


class _NativeAssertions:
    """Access the copied PID-to-array dictionary without serializing unrelated fields."""

    def __init__(self) -> None:
        cf = C.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        io = C.CDLL("/System/Library/Frameworks/IOKit.framework/IOKit")
        ptr, index = C.c_void_p, C.c_long

        def bind(library, name, result, *args):
            fn = getattr(library, name)
            fn.argtypes = args
            fn.restype = result
            return fn

        self.copy = bind(io, "IOPMCopyAssertionsByProcess", C.c_int, C.POINTER(ptr))
        self.release = bind(cf, "CFRelease", None, ptr)
        self.type_of = bind(cf, "CFGetTypeID", C.c_ulong, ptr)
        self.dictionary = bind(cf, "CFDictionaryGetTypeID", C.c_ulong)()
        self.array = bind(cf, "CFArrayGetTypeID", C.c_ulong)()
        self.string = bind(cf, "CFStringGetTypeID", C.c_ulong)()
        self.number = bind(cf, "CFNumberGetTypeID", C.c_ulong)()
        self.count = bind(cf, "CFDictionaryGetCount", index, ptr)
        self.values = bind(cf, "CFDictionaryGetKeysAndValues", None, ptr, ptr, C.POINTER(ptr))
        self.get = bind(cf, "CFDictionaryGetValue", ptr, ptr, ptr)
        self.length = bind(cf, "CFArrayGetCount", index, ptr)
        self.at = bind(cf, "CFArrayGetValueAtIndex", ptr, ptr, index)
        self.make_key = bind(cf, "CFStringCreateWithCString", ptr, ptr, C.c_char_p, C.c_uint32)
        self.read_string = bind(cf, "CFStringGetCString", C.c_bool, ptr, ptr, index, C.c_uint32)
        self.read_number = bind(cf, "CFNumberGetValue", C.c_bool, ptr, index, ptr)

    def _text(self, value) -> str:
        if not value or self.type_of(value) != self.string:
            return ""
        buf = C.create_string_buffer(256)
        if not self.read_string(value, buf, len(buf), _UTF8):
            return ""
        return buf.value.decode("utf-8")

    def scan(self, *, browser_enabled: bool) -> frozenset[str] | None:
        snapshot = C.c_void_p()
        if self.copy(C.byref(snapshot)) != 0 or not snapshot.value:
            return None
        with ExitStack() as stack:
            stack.callback(self.release, snapshot)
            if self.type_of(snapshot) != self.dictionary:
                return None
            count = self.count(snapshot)
            if not 0 <= count <= _MAX_ASSERTIONS:
                return None
            if count == 0:
                return frozenset()

            def key(field):
                value = self.make_key(None, field, _UTF8)
                if not value:
                    raise MemoryError
                stack.callback(self.release, value)
                return value

            process_key, name_key, level_key = map(key, (b"Process Name", b"AssertName", b"AssertLevel"))
            groups = (C.c_void_p * count)()
            self.values(snapshot, None, groups)
            found = set()
            budget = _MAX_ASSERTIONS
            for group in groups:
                if not group or self.type_of(group) != self.array:
                    return None
                length = self.length(group)
                if not 0 <= length <= budget:
                    return None
                budget -= length
                for i in range(length):
                    entry = self.at(group, i)
                    if not entry or self.type_of(entry) != self.dictionary:
                        continue
                    process = self._text(self.get(entry, process_key))
                    if process not in _TEAMS and not (browser_enabled and process in _CHROMIUM):
                        continue
                    level = self.get(entry, level_key)
                    if level:
                        value = C.c_int32()
                        # kCFNumberSInt32Type = 3. Ignore inactive and malformed levels.
                        if (self.type_of(level) != self.number
                                or not self.read_number(level, 3, C.byref(value)) or value.value <= 0):
                            continue
                    name = self._text(self.get(entry, name_key))
                    signal = classify_assertion(process, name, browser_enabled=browser_enabled)
                    if signal:
                        found.add(signal)
            return frozenset(found)


class PowerAssertionObserver:
    """Load system frameworks only when enabled. None denotes an unavailable sample."""

    def __init__(self) -> None:
        self._native: _NativeAssertions | None = None

    def scan(self, *, browser_enabled: bool) -> frozenset[str] | None:
        if sys.platform != "darwin":
            return None
        try:
            if self._native is None:
                self._native = _NativeAssertions()
            return self._native.scan(browser_enabled=browser_enabled)
        except Exception:
            # Never include native exceptions or process metadata in diagnostic logs.
            return None
