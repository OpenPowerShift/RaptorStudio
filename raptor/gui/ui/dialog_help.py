"""The "?" button on a dialog, and where it opens.

Every dialog with a page in the reference carries the same "?". It opens
the bundled documentation at the section that covers the dialog. The target
comes from `context_help`, the same registry F1 uses, so a dialog cannot
open a different section from the one F1 opens.

A dialog with no entry falls back to F1's resolution by title and class, then
to the Help overview. New dialogs should get an entry in `context_help`
rather than a private mapping here.
"""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QShowEvent
from PySide6.QtWidgets import (
    QBoxLayout,
    QDialogButtonBox,
    QStyle,
    QToolButton,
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


class HelpButton(QToolButton):
    """The small round "?" in the bottom left corner of a dialog."""

    def __init__(self, dlg: QWidget) -> None:
        super().__init__()
        self.setObjectName("DialogHelpButton")
        self.setText("?")
        self.setAccessibleName("Help")
        self.setToolTip("Help for this window (F1)")
        # A click leaves the focus in the field being asked about.
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.clicked.connect(lambda: open_dialog_help(dlg))

    def showEvent(self, event: QShowEvent) -> None:
        """Last in the tab order, although it is first in its row."""
        super().showEvent(event)
        window = self.window()
        last = window.previousInFocusChain()
        if last is not None and last is not self and last is not window:
            QWidget.setTabOrder(last, self)


def add_help_button(
        dlg: QWidget, row: QBoxLayout | QDialogButtonBox) -> HelpButton:
    """Put the "?" at the left end of *row*, the dialog's row of buttons.

    Every dialog with a page in the reference uses this, so that the button
    looks the same, is in the same corner and opens the page F1 opens.
    """
    from raptor.gui.ui.context_help_qt import ensure_context_help_shortcut
    from raptor.gui.widgets.wrapped_tip import keep_tooltips_wrapped
    ensure_context_help_shortcut(dlg)
    keep_tooltips_wrapped(dlg)
    button = HelpButton(dlg)
    if isinstance(row, QBoxLayout):
        row.insertWidget(0, button, 0, Qt.AlignmentFlag.AlignVCenter)
        return button
    # A button box orders by role, and Windows puts help at the right end:
    # there the left end is the place of the "reset" role.
    windows = row.style().styleHint(
        QStyle.StyleHint.SH_DialogButtonLayout, None, row
    ) == QDialogButtonBox.ButtonLayout.WinLayout.value
    row.addButton(button, QDialogButtonBox.ButtonRole.ResetRole if windows
                  else QDialogButtonBox.ButtonRole.HelpRole)
    return button
