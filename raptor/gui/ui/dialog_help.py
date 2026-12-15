"""The Help button on a dialog, and where it opens.

Every dialog that asks for model data carries the same Help button. It opens
the bundled documentation at the section that covers the dialog. The target
comes from `context_help`, the same registry F1 uses, so a dialog cannot
open a different section from the one F1 opens.

A dialog with no entry falls back to F1's resolution by title and class, then
to the Help overview. New dialogs should get an entry in `context_help`
rather than a private mapping here.
"""
from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import (
    QDialogButtonBox,
    QLayout,
    QPushButton,
    QWidget,
)

from raptor.gui.ui import context_help


def _host(dlg: QWidget) -> Any:
    """The main window that owns the help viewer: the first ancestor of
    *dlg* that can open a doc."""
    widget: Any = dlg.parentWidget()
    while widget is not None:
        if hasattr(widget, "_open_doc"):
            return widget
        widget = widget.parentWidget()
    return None


def open_dialog_help(dlg: QWidget) -> None:
    """Open the documentation section for *dlg* (see `context_help`)."""
    host = _host(dlg)
    if host is None:
        return
    target = context_help.resolve_dialog(dlg)
    if target is not None:
        host._open_doc(*target)
        return
    dlg.setFocus()
    host._open_context_help()


def help_button(dlg: QWidget) -> QPushButton:
    """A "Help" button that opens *dlg*'s documentation section."""
    from raptor.gui.ui.context_help_qt import ensure_context_help_shortcut
    ensure_context_help_shortcut(dlg)
    button = QPushButton("Help")
    button.setObjectName("DialogHelpButton")
    button.setToolTip("Open the help for this dialog (F1 does the same)")
    # Never the dialog's default: Enter must not open the help viewer.
    button.setAutoDefault(False)
    button.clicked.connect(lambda: open_dialog_help(dlg))
    return button


def add_help_button(dlg: QWidget, layout: QLayout) -> QPushButton:
    """Add the standard Help button to a horizontal button row or form."""
    button = help_button(dlg)
    layout.addWidget(button)
    return button


def add_help_to_box(
        dlg: QWidget, box: QDialogButtonBox) -> QPushButton:
    """Add the standard Help button to a QDialogButtonBox."""
    button = help_button(dlg)
    box.addButton(button, QDialogButtonBox.ButtonRole.HelpRole)
    return button
