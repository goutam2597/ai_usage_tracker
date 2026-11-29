"""Filesystem watcher: triggers an instant rescan the moment a tracked tool's
local store changes, instead of waiting for the periodic auto-rescan.

Windows (this app's target platform): uses ReadDirectoryChangesW via ctypes —
a real OS-level notification, no polling, no third-party packages. Any other
platform falls back to a fast mtime poll, still far below the periodic
interval.

The watch list is derived from tracker.registry.TOOLS so it can never drift
from what the collectors actually read: only entries with a source key (i.e.
a collector that feeds the dashboard) are watched.
"""
from __future__ import annotations

import ctypes
import os
import sys
import threading
import time
from pathlib import Path
from typing import Callable

from .core import HOME
from .registry import TOOLS


def tracked_roots() -> list[Path]:
    """Directories collectors actually read, one list entry per existing
    registry path belonging to a tracked (collector-backed) source."""
    roots: list[Path] = []
    seen: set[str] = set()
    for entry in TOOLS:
        if len(entry) <= 6 or not entry[6]:
            continue  # not a tracked collector source
        for rel in entry[4]:
            p = HOME / rel
            key = str(p)
            if key not in seen and p.exists():
                seen.add(key)
                roots.append(p)
    return roots


class _Debouncer:
    """Coalesces a burst of change events into one rescan call, never more
    often than `min_gap` seconds, and never drops a trailing change that
    arrives while a rescan is already pending."""

    def __init__(self, fn: Callable[[], None], delay: float = 0.3, min_gap: float = 1.5):
        self._fn = fn
        self._delay = delay
        self._min_gap = min_gap
        self._lock = threading.Lock()
        self._timer: threading.Timer | None = None
        self._last_run = 0.0
        self._pending = False

    def trigger(self) -> None:
        with self._lock:
            self._pending = True
            if self._timer is not None:
                return
            wait = max(self._delay, self._min_gap - (time.time() - self._last_run))
            self._timer = threading.Timer(wait, self._fire)
            self._timer.daemon = True
            self._timer.start()

    def _fire(self) -> None:
        with self._lock:
            self._timer = None
            self._pending = False
            self._last_run = time.time()
        try:
            self._fn()
        finally:
            with self._lock:
                if self._pending:
                    self.trigger()


# ------------------------------------------------------------------- Windows

if sys.platform == "win32":
    from ctypes import wintypes

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    _kernel32.CreateFileW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    _kernel32.CreateFileW.restype = wintypes.HANDLE

    _kernel32.ReadDirectoryChangesW.argtypes = [
        wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD, wintypes.BOOL,
        wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID, wintypes.LPVOID]
    _kernel32.ReadDirectoryChangesW.restype = wintypes.BOOL

    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.CloseHandle.restype = wintypes.BOOL

    FILE_LIST_DIRECTORY = 0x0001
    FILE_SHARE_READ = 0x00000001
    FILE_SHARE_WRITE = 0x00000002
    FILE_SHARE_DELETE = 0x00000004
    OPEN_EXISTING = 3
    FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
    INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

    _WATCH_MASK = (
        0x00000001  # FILE_NOTIFY_CHANGE_FILE_NAME
        | 0x00000002  # FILE_NOTIFY_CHANGE_DIR_NAME
        | 0x00000008  # FILE_NOTIFY_CHANGE_SIZE
        | 0x00000010  # FILE_NOTIFY_CHANGE_LAST_WRITE
    )

    def _watch_dir_blocking(path: Path, on_change: Callable[[], None], stop: threading.Event) -> None:
        handle = _kernel32.CreateFileW(
            str(path), FILE_LIST_DIRECTORY,
            FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
            None, OPEN_EXISTING, FILE_FLAG_BACKUP_SEMANTICS, None)
        if not handle or handle == INVALID_HANDLE_VALUE:
            return
        buf = ctypes.create_string_buffer(4096)
        bytes_returned = wintypes.DWORD(0)
        try:
            while not stop.is_set():
                ok = _kernel32.ReadDirectoryChangesW(
                    handle, buf, len(buf), True, _WATCH_MASK,
                    ctypes.byref(bytes_returned), None, None)
                if not ok or stop.is_set():
                    break
                on_change()
        except Exception:
            pass
        finally:
            _kernel32.CloseHandle(handle)

    def start_watch(path: Path, on_change: Callable[[], None]) -> Callable[[], None]:
        stop = threading.Event()
        t = threading.Thread(target=_watch_dir_blocking, args=(path, on_change, stop), daemon=True)
        t.start()
        return stop.set

else:
    # Non-Windows fallback: short-interval mtime poll. Far from event-driven,
    # but still a large improvement over the multi-minute auto-rescan.
    def start_watch(path: Path, on_change: Callable[[], None], poll: float = 2.0) -> Callable[[], None]:
        stop = threading.Event()

        def _signature() -> float:
            sig = 0.0
            try:
                for root, _dirs, files in os.walk(path):
                    for f in files:
                        try:
                            sig = max(sig, os.path.getmtime(os.path.join(root, f)))
                        except OSError:
                            pass
            except OSError:
                pass
            return sig

        def _loop():
            last = _signature()
            while not stop.is_set():
                stop.wait(poll)
                if stop.is_set():
                    return
                sig = _signature()
                if sig and sig != last:
                    last = sig
                    on_change()

        threading.Thread(target=_loop, daemon=True).start()
        return stop.set


class WatchManager:
    """Starts one watcher per tracked root directory and funnels every
    change, debounced, into a single rescan callback."""

    def __init__(self, on_rescan: Callable[[], None]):
        self._debounced = _Debouncer(on_rescan)
        self._stops: list[Callable[[], None]] = []

    def start(self) -> int:
        for root in tracked_roots():
            try:
                self._stops.append(start_watch(root, self._debounced.trigger))
            except Exception:
                pass
        return len(self._stops)

    def stop(self) -> None:
        for fn in self._stops:
            try:
                fn()
            except Exception:
                pass
        self._stops.clear()
