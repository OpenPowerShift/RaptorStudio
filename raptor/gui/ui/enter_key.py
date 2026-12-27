"""Enter in a list-editing dialog finishes the field, and does nothing else.

Qt makes the first *auto-default* push button of a dialog its default
button, so pressing Enter in a field clicks it. In a dialog whose first
button is *Add*, every Enter added a new entry (the Spare Pools window made
Pool, Pool_2, Pool_3 …), and the next edit went into the new entry.

`not_on_enter` takes a button out of that: Enter never clicks it, though a
click or Space still does. `enter_finishes_fields` does it for every button
of a dialog that edits a list (pools, rates, phases), where Enter must only
finish the edit in the field it was pressed in: the field takes its value
(a spin box interprets its text, a table cell commits) and no button is
clicked, so Enter never adds, deletes, applies or closes. Escape still
closes the dialog as before.
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QDialog, QPushButton

_ENTER_KEYS = (Qt.Key.Key_Return, Qt.Key.Key_Enter)


def not_on_enter(*buttons: QPushButton) -> None:
    """Enter never clicks these buttons (nor makes them the default)."""
    for button in buttons:
        button.setAutoDefault(False)
        button.setDefault(False)


class _SwallowEnter(QObject):
    """Takes the Enter that a dialog's fields leave unhandled, so the
    dialog never passes it to a default button. Also undoes the default
    that a QDialogButtonBox gives its OK button when it is shown."""

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        kind = event.type()
        if (kind == QEvent.Type.KeyPress and isinstance(event, QKeyEvent)
                and event.key() in _ENTER_KEYS):
            event.accept()
            return True
        if kind == QEvent.Type.Show and isinstance(obj, QDialog):
            not_on_enter(*obj.findChildren(QPushButton))
        return False


def enter_finishes_fields(dialog: QDialog) -> None:
    """Make Enter in *dialog* only finish the field it was pressed in.

    Call it at the end of the dialog's ``__init__``, after its buttons
    exist. Buttons made later are covered too, when the dialog is shown.
    """
    not_on_enter(*dialog.findChildren(QPushButton))
    guard = _SwallowEnter(dialog)
    dialog.installEventFilter(guard)
    dialog._enter_guard = guard  # type: ignore[attr-defined]
