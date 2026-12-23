"""Run progress on the desktop's own taskbar, dock or launcher button.

Each system has its own way, and Qt offers none of them (its one badge is a
bare count, which reads as unread messages):

* Windows: `ITaskbarList3`, the bar a file copy draws on its button;
* KDE's task manager and Ubuntu's dock: the `com.canonical.Unity.LauncherEntry`
  D-Bus signal. The desktop matches it to an installed launcher, so nothing
  shows until there is one (the packages install it; from a source or pip
  install, `raptor register-file-types` does);
* macOS: a text badge on the Dock icon.

Anywhere else, plain GNOME included, nothing is shown and the window title
does the job. This is a decoration: whatever goes wrong here is logged once
and never reaches a run.
"""
from __future__ import annotations

import ctypes
import logging
import os
import shutil
import subprocess
import sys
from typing import Any

from PySide6.QtCore import QStandardPaths
from PySide6.QtGui import QGuiApplication

from raptor.api.file_types import DESKTOP_ID

log = logging.getLogger(__name__)

RUNNING, PAUSED, BUSY, FAILED = "running", "paused", "busy", "failed"

#: Qt platforms with no desktop behind them (tests, screenshots).
_NO_DESKTOP = {"offscreen", "minimal", "vnc", "linuxfb", "eglfs", ""}


def on_a_desktop() -> bool:
    return QGuiApplication.platformName() not in _NO_DESKTOP


class Taskbar:
    """Shows nothing: the base, and what an unknown desktop gets."""

    def show(self, percent: int, state: str = RUNNING) -> None:
        """`percent` done, 0 to 100, in one of the states above."""

    def clear(self) -> None:
        """No run: take everything away."""


class WindowsTaskbar(Taskbar):
    """`ITaskbarList3`, called through its table of functions."""

    _CLSID = "{56FDF344-FD6D-11d0-958A-006097C9A090}"
    _IID = "{ea1afb91-9e28-4b86-90e9-9e9f8a5eefaf}"
    #: place in the table: HrInit, SetProgressValue, SetProgressState
    _INIT, _VALUE, _STATE = 3, 9, 10
    _FLAGS = {None: 0, BUSY: 1, RUNNING: 2, FAILED: 4, PAUSED: 8}

    def __init__(self, hwnd: int) -> None:
        self._hwnd = ctypes.c_void_p(hwnd)
        ole32 = ctypes.windll.ole32             # type: ignore[attr-defined]
        ole32.CoInitialize(None)                # Qt has, on this thread: harmless
        guid = ctypes.c_byte * 16
        clsid, iid = guid(), guid()
        self._check(ole32.CLSIDFromString(ctypes.c_wchar_p(self._CLSID), clsid))
        self._check(ole32.CLSIDFromString(ctypes.c_wchar_p(self._IID), iid))
        self._list = ctypes.c_void_p()
        self._check(ole32.CoCreateInstance(clsid, None, 1, iid,
                                           ctypes.byref(self._list)))
        self._call(self._INIT)

    @staticmethod
    def _check(result: int) -> None:
        if result < 0:
            raise OSError(f"taskbar call failed: 0x{result & 0xFFFFFFFF:08X}")

    def _call(self, place: int, *args: tuple[Any, Any]) -> None:
        """Call one function of the interface; `args` are (type, value)."""
        table = ctypes.cast(self._list, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))
        kind = ctypes.WINFUNCTYPE(              # type: ignore[attr-defined]
            ctypes.c_long, ctypes.c_void_p, *(t for t, _v in args))
        self._check(kind(table[0][place])(self._list, *(v for _t, v in args)))

    def _set_state(self, state: str | None) -> None:
        self._call(self._STATE, (ctypes.c_void_p, self._hwnd),
                   (ctypes.c_int, self._FLAGS[state]))

    def show(self, percent: int, state: str = RUNNING) -> None:
        self._set_state(state)
        if state != BUSY:                       # a value ends the busy sweep
            self._call(self._VALUE, (ctypes.c_void_p, self._hwnd),
                       (ctypes.c_ulonglong, 100 if state == FAILED else percent),
                       (ctypes.c_ulonglong, 100))

    def clear(self) -> None:
        self._set_state(None)


class LauncherTaskbar(Taskbar):
    """The Unity launcher signal, which KDE and Ubuntu's dock listen for."""

    PATH = "/org/openpowershift/RaptorStudio"
    INTERFACE = "com.canonical.Unity.LauncherEntry"

    def __init__(self) -> None:
        from PySide6.QtDBus import QDBusConnection
        self._bus = QDBusConnection.sessionBus()
        if not self._bus.isConnected():
            raise OSError("no session bus")

    def _send(self, properties: dict[str, Any]) -> None:
        from PySide6.QtDBus import QDBusMessage
        message = QDBusMessage.createSignal(self.PATH, self.INTERFACE, "Update")
        message.setArguments([f"application://{DESKTOP_ID}", properties])
        self._bus.send(message)

    def show(self, percent: int, state: str = RUNNING) -> None:
        self._send({"progress": 1.0 if state in (BUSY, FAILED) else percent / 100,
                    "progress-visible": True, "urgent": state == FAILED})

    def clear(self) -> None:
        self._send({"progress": 0.0, "progress-visible": False, "urgent": False})


class DockTaskbar(Taskbar):
    """A text badge on the macOS Dock icon."""

    def __init__(self) -> None:
        from ctypes.util import find_library
        ctypes.cdll.LoadLibrary(find_library("AppKit") or "AppKit")
        self._objc = ctypes.cdll.LoadLibrary(find_library("objc") or "objc")
        self._objc.objc_getClass.restype = ctypes.c_void_p
        self._objc.sel_registerName.restype = ctypes.c_void_p
        app = self._send(self._objc.objc_getClass(b"NSApplication"),
                         b"sharedApplication")
        self._tile = self._send(app, b"dockTile")
        if not self._tile:
            raise OSError("no Dock tile")

    def _send(self, target: Any, message: bytes, *args: tuple[Any, Any]) -> Any:
        """One Objective-C message; `args` are (type, value)."""
        kind = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                                *(t for t, _v in args))
        return kind(("objc_msgSend", self._objc))(
            target, self._objc.sel_registerName(message), *(v for _t, v in args))

    def badge(self) -> str:
        """What the badge says now ("" for none)."""
        text = self._send(self._tile, b"badgeLabel")
        raw = self._send(text, b"UTF8String") if text else None
        return ctypes.string_at(raw).decode() if raw else ""

    def _set(self, text: str) -> None:
        label = self._send(self._objc.objc_getClass(b"NSString"),
                           b"stringWithUTF8String:",
                           (ctypes.c_char_p, text.encode())) if text else None
        self._send(self._tile, b"setBadgeLabel:", (ctypes.c_void_p, label))

    def show(self, percent: int, state: str = RUNNING) -> None:
        self._set({BUSY: "…", FAILED: "!"}.get(state, f"{percent}%"))

    def clear(self) -> None:
        self._set("")


class SafeTaskbar(Taskbar):
    """Another taskbar, whose first failure ends it quietly."""

    def __init__(self, inner: Taskbar) -> None:
        self._inner: Taskbar | None = inner

    def _do(self, call: str, *args: Any) -> None:
        if self._inner is None:
            return
        try:
            getattr(self._inner, call)(*args)
        except Exception:      # noqa: BLE001 - decoration, never a run's problem
            log.warning("taskbar progress is off", exc_info=True)
            self._inner = None

    def show(self, percent: int, state: str = RUNNING) -> None:
        self._do("show", percent, state)

    def clear(self) -> None:
        self._do("clear")


def taskbar_for(window: Any) -> Taskbar:
    """The one this desktop understands, for `window`'s button."""
    if not on_a_desktop():
        return Taskbar()
    try:
        if sys.platform == "win32":
            return SafeTaskbar(WindowsTaskbar(int(window.winId())))
        if sys.platform == "darwin":
            return SafeTaskbar(DockTaskbar())
        return SafeTaskbar(LauncherTaskbar())
    except Exception:          # noqa: BLE001 - see SafeTaskbar
        log.warning("no taskbar progress on this desktop", exc_info=True)
        return Taskbar()


def name_the_launcher() -> None:
    """Tell a Linux desktop which launcher this program is, so its button and
    the progress sent to that launcher are one. Only when it is installed:
    naming one that is not there costs the window its icon."""
    if sys.platform.startswith("linux") and QStandardPaths.locate(
            QStandardPaths.StandardLocation.ApplicationsLocation, DESKTOP_ID):
        QGuiApplication.setDesktopFileName(DESKTOP_ID.removesuffix(".desktop"))


class Notifier:
    """A desktop notification, by the system's own means."""

    #: how long the tray icon that carries a notification stays
    TRAY_MS = 20_000

    def __init__(self, window: Any) -> None:
        self._window = window
        self._tray: Any = None

    def send(self, title: str, body: str, *, problem: bool = False) -> None:
        if not on_a_desktop():
            return
        try:
            if not self._notify_send(title, body, problem):
                self._from_tray(title, body, problem)
        except Exception:      # noqa: BLE001 - see SafeTaskbar
            log.warning("could not show a notification", exc_info=True)

    @staticmethod
    def _notify_send(title: str, body: str, problem: bool) -> bool:
        """Linux: works without a tray, which plain GNOME does not have."""
        tool = shutil.which("notify-send") if sys.platform.startswith("linux") else None
        if tool is None:
            return False
        from raptor.gui.ui.splash import ICON_PATH
        # Bodies are read as markup, and a model may be called "A<B".
        for mark, safe in (("&", "&amp;"), ("<", "&lt;"), (">", "&gt;")):
            body = body.replace(mark, safe)
        subprocess.Popen(
            [tool, "--app-name=RAPTOR Studio", f"--icon={ICON_PATH}",
             f"--hint=string:desktop-entry:{DESKTOP_ID.removesuffix('.desktop')}",
             f"--urgency={'critical' if problem else 'normal'}", "--", title, body],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, start_new_session=True, env=_system_env())
        return True

    def _from_tray(self, title: str, body: str, problem: bool) -> None:
        """Qt only notifies from a tray icon: show one for the occasion."""
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QSystemTrayIcon

        from raptor.gui.ui.splash import app_icon
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        if self._tray is None:
            self._tray = QSystemTrayIcon(app_icon(), self._window)
            self._tray.messageClicked.connect(self._raise)
            self._tray.activated.connect(lambda _reason: self._raise())
        self._tray.show()
        icon = QSystemTrayIcon.MessageIcon
        self._tray.showMessage(title, body, icon.Critical if problem else icon.Information,
                               self.TRAY_MS)
        QTimer.singleShot(self.TRAY_MS, self._tray, self._tray.hide)

    def _raise(self) -> None:
        window = self._window
        window.setWindowState(window.windowState() & ~_minimized())
        window.raise_()
        window.activateWindow()


def _system_env() -> dict[str, str]:
    """The environment for a system program. The packaged app (PyInstaller)
    puts its own libraries first, which a system program must not load."""
    env = dict(os.environ)
    if getattr(sys, "frozen", False):
        env.pop("LD_LIBRARY_PATH", None)
        if "LD_LIBRARY_PATH_ORIG" in env:
            env["LD_LIBRARY_PATH"] = env["LD_LIBRARY_PATH_ORIG"]
    return env


def _minimized() -> Any:
    from PySide6.QtCore import Qt
    return Qt.WindowState.WindowMinimized
