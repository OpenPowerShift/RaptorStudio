"""Application-wide F1 handling.

Qt's ``WindowShortcut`` context means a shortcut on the main window does not
fire while a modeless dialog is active, and a second model window would make
an application-wide ``QShortcut`` ambiguous. One event filter on the
application has neither problem: it sees F1 wherever focus is, asks the
active window (or a live model window) to resolve the surface, and consumes
the key so nothing else acts on it.
"""
from __future__ import annotations

from typing import Any, cast

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication


class _ContextHelpFilter(QObject):
    """Route F1 to the model window that owns the focused surface."""

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        if event.type() == QEvent.Type.KeyPress:
            key_event = cast(QKeyEvent, event)
            if (key_event.key() == Qt.Key.Key_F1
                    and not key_event.isAutoRepeat()):
                self._open()
                return True
        return False

    def _open(self) -> None:
        app = cast(QApplication | None, QApplication.instance())
        if app is None:
            return
        for candidate in (app.activeModalWidget(), app.activeWindow(),
                          QApplication.focusWidget()):
            host = _host_window(candidate)
            if host is not None:
                host._open_context_help()
                return
        # Help itself, a splash screen or another non-model window has
        # focus: use a live model window if there is one.
        from raptor.gui import open_models
        windows = [w for w in open_models.windows() if w is not None]
        if windows:
            windows[0]._open_context_help()


def _host_window(widget: Any) -> Any | None:
    """The nearest ancestor (or the widget itself) that can open Help."""
    seen: set[int] = set()
    current = widget
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if hasattr(current, "_open_context_help"):
            return current
        try:
            current = current.parentWidget()
        except (AttributeError, RuntimeError):
            current = None
    return None


def install_context_help_filter() -> None:
    """Install the filter once per process; safe to call from every window."""
    app = cast(QApplication | None, QApplication.instance())
    if app is None:
        return
    if getattr(app, "_raptor_context_help_filter", None) is not None:
        return
    filt = _ContextHelpFilter(app)
    app.installEventFilter(filt)
    app._raptor_context_help_filter = filt      # type: ignore[attr-defined]
