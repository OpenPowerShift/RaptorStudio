"""The Help button on the model's table dialogs, and where each one opens.

Every table dialog (Spare Pools, Resources, Triggers, Phases, Rates,
Project Health, New block (Block Defaults), Preferences, ...) carries the same Help
button. It opens the bundled documentation in the in-app help viewer at the
section that covers the dialog; a dialog with no entry here falls back to
F1 context help (the reference manual).
"""
from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import QPushButton, QWidget

from raptor.gui.ui import help_targets

#: Dialog window title -> (bundled doc, anchor). Titles, because a dialog
#: is already found by its title for F1 (`HelpMixin._open_context_help`).
#: The manual's `_reliability_data` / `_bulk_edit` ids are its generated
#: ribbon reference (one line per Data-tab command): Resources, Rates and
#: Project Health have no section of their own yet.
DIALOG_HELP: dict[str, tuple[str, str]] = {
    "Preferences": (help_targets.MANUAL, "preferences"),
    "Project Settings": (help_targets.MANUAL, "system-settings"),
    "New block: failure, repair and sparing": (help_targets.MANUAL, "block-defaults"),
    "Mass Edit": (help_targets.MANUAL, "mass-edit"),
    "Spare Pools": (help_targets.SPARING, ""),
    "Resource Pools": (help_targets.MANUAL, "_reliability_data"),
    "Triggers": (help_targets.PREVENTIVE, ""),
    "Phases": (help_targets.PHASING, ""),
    "Rates": (help_targets.MANUAL, "_reliability_data"),
    "Project Health": (help_targets.MANUAL, "_bulk_edit"),
}


def help_target(title: str) -> tuple[str, str] | None:
    """(doc, anchor) for a dialog titled *title*, or None. A title with a
    detail after a dash ("Mass Edit — 3 blocks", "Rates — Use a Saved
    Rate") is looked up by the part before it."""
    title = (title or "").strip()
    return DIALOG_HELP.get(title) or DIALOG_HELP.get(
        title.split(" — ", 1)[0].strip())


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
    """Open the documentation section for *dlg* (see `DIALOG_HELP`)."""
    host = _host(dlg)
    if host is None:
        return
    target = help_target(dlg.windowTitle())
    if target is not None:
        host._open_doc(*target)
        return
    dlg.setFocus()
    host._open_context_help()


def help_button(dlg: QWidget) -> QPushButton:
    """A "Help" button that opens *dlg*'s documentation section."""
    button = QPushButton("Help")
    button.setObjectName("DialogHelpButton")
    button.setToolTip("Open the help for this dialog")
    # Never the dialog's default: Enter must not open the help viewer.
    button.setAutoDefault(False)
    button.clicked.connect(lambda: open_dialog_help(dlg))
    return button
