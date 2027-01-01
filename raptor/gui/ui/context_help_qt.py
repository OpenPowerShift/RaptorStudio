"""F1 for every model window, dialog and floating dock.

Qt's ``WindowShortcut`` context means a shortcut on the main window does not
fire while a modeless dialog is active, and an application-wide shortcut
would be ambiguous with two model windows. An application-wide *event
filter* is not an option: it receives QtWebEngine's internal objects and
segfaults (see ``tests/unit/test_no_app_event_filters.py`` and #142).

Instead, a focus hook installs a ``WindowShortcut`` on the surface that owns
focus: the dialog, the floating/docked panel, or the main window itself. A
focus signal carries an already-wrapped ``QWidget`` and is safe.
"""
from __future__ import annotations

from typing import Any, cast

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QDockWidget,
    QMainWindow,
    QWidget,
)

_SHORTCUT_NAME = "ContextHelpF1"


def install_context_help() -> None:
    """Install the focus hook once per process; safe from every window."""
    app = cast(QApplication | None, QApplication.instance())
    if app is None:
        return
    if getattr(app, "_raptor_context_help_hook", False):
        return
    app._raptor_context_help_hook = True      # type: ignore[attr-defined]
    app.focusChanged.connect(_on_focus_changed)
    for widget in app.topLevelWidgets():
        if isinstance(widget, QMainWindow):
            ensure_context_help_shortcut(widget)


def _on_focus_changed(_old: QWidget | None, new: QWidget | None) -> None:
    ensure_context_help_shortcut(new)


def _surface(widget: QWidget | None) -> QWidget | None:
    """The dialog or dock whose window should own the F1 shortcut."""
    seen: set[int] = set()
    current: QWidget | None = widget
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, (QDialog, QDockWidget)):
            return current
        current = current.parentWidget()
    return None


def ensure_context_help_shortcut(widget: QWidget | None) -> QShortcut | None:
    """Give *widget*'s dialog/dock (or its main window) an F1 shortcut.

    Idempotent: a surface keeps the first shortcut it is given. Called from
    the focus hook and from ``dialog_help.add_help_button`` so a dialog has F1
    even before its first focus change.
    """
    if widget is None:
        return None
    surface: QWidget | None = _surface(widget)
    if surface is None:
        # Focus on the main window itself, or a child that does not belong
        # to a dialog/dock: the window's own shortcut handles F1.
        surface = widget.window()
        if not isinstance(surface, QMainWindow):
            return None
    # Direct children only: a recursive search finds the shortcut of a
    # hidden child dialog (a dialog parented to the main window) and the
    # main window then never gets its own, so F1 on the canvas did nothing.
    existing = surface.findChild(
        QShortcut, _SHORTCUT_NAME, Qt.FindChildOption.FindDirectChildrenOnly)
    if existing is not None:
        return existing
    shortcut = QShortcut(QKeySequence("F1"), surface)
    shortcut.setObjectName(_SHORTCUT_NAME)
    shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
    shortcut.activated.connect(lambda: _open_for(surface))
    return shortcut


def _open_for(surface: QWidget) -> None:
    host = _host_window(surface)
    if host is not None:
        host._open_context_help()
        return
    # Help itself, a splash screen or another non-model window has focus:
    # use a live model window if there is one.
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
