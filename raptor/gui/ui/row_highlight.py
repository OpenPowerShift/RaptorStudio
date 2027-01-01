"""One gesture for the tables whose rows name an element of the diagram.

A click on a row, or moving to it with the keyboard, shows the element on the
canvas (`DiagramView.show_highlight`) and changes nothing else: the selection
stays, and the table keeps the focus. Right-click ▸ Go to element selects it.
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QEvent, QObject, Qt, QTimer
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QAbstractItemDelegate, QAbstractItemView, QMenu, QTableWidget, QWidget,
)

from raptor.gui import i18n
from raptor.gui.ui.context_menu import GO_ICON, ContextMenu, explain, icon

#: The keys that move through a table's rows.
_MOVE_KEYS = frozenset({
    Qt.Key.Key_Up, Qt.Key.Key_Down, Qt.Key.Key_PageUp, Qt.Key.Key_PageDown,
    Qt.Key.Key_Home, Qt.Key.Key_End, Qt.Key.Key_Left, Qt.Key.Key_Right,
    Qt.Key.Key_Tab, Qt.Key.Key_Backtab,
})

GO_TEXT = "Go to element"
GO_TIP = ("Select this element on the canvas, entering its hierarchy level "
          "if necessary")


class RowShows(QObject):
    """Makes the rows of `table` show their element.

    `target(row)` is what the row names, or None for a row that names no
    element. `show(target)` highlights it and `go(target)` selects it. Without
    `go` the table keeps the right-click menu it has."""

    def __init__(self, table: QTableWidget,
                 target: Callable[[int], Any],
                 show: Callable[[Any], Any],
                 go: Callable[[Any], Any] | None = None, *,
                 clicks: bool = True) -> None:
        super().__init__(table)
        self._table = table
        self._target = target
        self._show = show
        self._go = go
        self._key_pressed = False
        #: The current row, when it changed without being shown.
        self._unshown_row = -1
        table.installEventFilter(self)
        # Tab in an open editor goes to the next cell. The key goes to the
        # editor, not to the table, so its delegate says so. Number columns
        # have their own.
        delegates = {id(d): d for d in (
            table.itemDelegate(),
            *(table.itemDelegateForColumn(c)
              for c in range(table.columnCount()))) if d is not None}
        for delegate in delegates.values():
            delegate.closeEditor.connect(self._on_editor_closed)
        table.currentCellChanged.connect(self._on_current_changed)
        if clicks:
            table.cellClicked.connect(self._on_clicked)
        if go is not None:
            table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            table.customContextMenuRequested.connect(self._on_menu)

    def eventFilter(self, _obj: QObject, event: QEvent) -> bool:  # noqa: N802 - Qt name
        # The current row also changes when a table is filled or put back
        # after an edit. Only a key that moves means that the user moved.
        if (event.type() == QEvent.Type.KeyPress
                and isinstance(event, QKeyEvent)
                and event.key() in _MOVE_KEYS):
            self._key_pressed = True
            QTimer.singleShot(0, self, self._key_done)
        return False

    def _key_done(self) -> None:
        self._key_pressed = False

    def _on_current_changed(self, row: int, _col: int, old_row: int,
                            _old_col: int) -> None:
        if row == old_row:
            return
        self._unshown_row = row
        if self._key_pressed:
            self.show_row(row)

    def _on_editor_closed(
            self, _editor: QWidget,
            hint: QAbstractItemDelegate.EndEditHint =
            QAbstractItemDelegate.EndEditHint.NoHint) -> None:
        # The table connected first, so it has moved to the next cell.
        if hint in (QAbstractItemDelegate.EndEditHint.EditNextItem,
                    QAbstractItemDelegate.EndEditHint.EditPreviousItem) \
                and self._table.currentRow() == self._unshown_row:
            self.show_row(self._unshown_row)

    def _on_clicked(self, row: int, _col: int) -> None:
        self.show_row(row)

    def show_row(self, row: int) -> None:
        self._unshown_row = -1
        target = self._target(row) if row >= 0 else None
        if target is not None:
            self._show(target)

    def menu(self, pos: Any) -> QMenu | None:
        """The right-click menu at `pos`, or None off the rows."""
        row = self._table.rowAt(pos.y())
        target = self._target(row) if row >= 0 else None
        if target is None or self._go is None:
            return None
        menu = ContextMenu(self._table)
        add_go_action(menu, self._go, target)
        return menu

    def _on_menu(self, pos: Any) -> None:
        menu = self.menu(pos)
        if menu is not None:
            menu.exec(self._table.viewport().mapToGlobal(pos))
            menu.deleteLater()


def edited_table(focus: QWidget | None) -> QAbstractItemView | None:
    """The table in which the widget with the focus is the open editor of a
    cell, or None."""
    view = focus.parentWidget() if focus is not None else None
    while view is not None and not isinstance(view, QAbstractItemView):
        view = view.parentWidget()
    if (view is None
            or view.state() != QAbstractItemView.State.EditingState):
        return None
    return view


def add_go_action(menu: QMenu, go: Callable[[Any], Any], target: Any) -> Any:
    """Add *Go to element* to a table's own right-click menu."""
    action = menu.addAction(icon(GO_ICON), i18n.tr(GO_TEXT))
    explain(action, target is not None, "this row names no element", GO_TIP)
    action.triggered.connect(lambda _checked=False: go(target))
    return action


class LinkTable(QTableWidget):
    """An Inspector table with one link in each row.

    It has an active row, the one highlighted on the canvas, and it can be
    locked against edits without being disabled: during a run the rows still
    show their elements."""

    def __init__(self, rows: int, columns: int) -> None:
        super().__init__(rows, columns)
        self.link_ids: list[int] = []
        self._unlocked = self.editTriggers()
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)

    def set_locked(self, locked: bool) -> None:
        if locked and self.state() == QAbstractItemView.State.EditingState:
            self.setFocus()              # commits and closes the editor
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers
                             if locked else self._unlocked)

    def set_unused(self) -> None:
        """The values have no effect now: show them greyed and never open
        one for editing. The rows still show their elements."""
        self._unlocked = QAbstractItemView.EditTrigger.NoEditTriggers
        self.setEditTriggers(self._unlocked)
        # By the style sheet, so that it follows a change of theme. Not by
        # the cells' own colour: setting that counts as an edit of the cell.
        self.setProperty("unused", True)

    def mark_link(self, link: int | None) -> None:
        """Show `link`'s row as the active one, or no row."""
        if link in self.link_ids:
            row = self.link_ids.index(link)
            if not self.selectionModel().isRowSelected(row):
                self.selectRow(row)
        else:
            self.clearSelection()
