"""Breakpoints dock: list, active switch and simple CRUD for phase 1a."""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QHBoxLayout, QHeaderView, QLabel,
    QPushButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from raptor.core.debug.breakpoints import BreakpointRuntime, BreakpointSpec, validate_spec
from raptor.gui.resources.design_tokens import active_colour


class BreakpointsPanel(QWidget):
    """A compact breakpoint list.

    The panel is intentionally a list, not an editor: the editor dialog owns
    the fields, so the dock fits the right-hand 340 px column.
    """

    add_requested = Signal()
    edit_requested = Signal(str)
    delete_requested = Signal(str)
    toggle_requested = Signal(str, bool)
    active_changed = Signal(bool)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._specs: list[BreakpointSpec] = []
        self._runtime: dict[str, BreakpointRuntime] = {}
        self._building = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)

        self.stop_note = QLabel("")
        self.stop_note.setObjectName("SectionNote")
        self.stop_note.setWordWrap(True)
        self.stop_note.setVisible(False)
        lay.addWidget(self.stop_note)

        self.active_box = QCheckBox("Breakpoints active")
        self.active_box.setChecked(True)
        self.active_box.setToolTip(
            "Turn every breakpoint on or off without losing individual "
            "choices. Disabled breakpoints stay saved in the model.")
        self.active_box.toggled.connect(self._on_active)
        lay.addWidget(self.active_box)

        self.note = QLabel(
            "Continue stops at any enabled breakpoint. To require two "
            "conditions together, put them in one breakpoint.")
        self.note.setObjectName("SectionNote")
        self.note.setWordWrap(True)
        lay.addWidget(self.note)

        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["On", "Breakpoint", "Paused/Matched"])
        self.tree.setRootIsDecorated(False)
        self.tree.setAlternatingRowColors(True)
        self.tree.setWordWrap(True)
        self.tree.setUniformRowHeights(False)
        self.tree.setColumnWidth(0, 34)
        self.tree.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection)
        self.tree.setAccessibleName("Breakpoints")
        self.tree.itemChanged.connect(self._on_item_changed)
        self.tree.itemDoubleClicked.connect(
            lambda item, _col: self.edit_requested.emit(
                str(item.data(0, Qt.ItemDataRole.UserRole))))
        lay.addWidget(self.tree, 1)

        self.empty = QLabel(
            "No breakpoints. Select elements on the canvas and choose "
            "Breakpoint… from the right-click menu, or create one here.")
        self.empty.setObjectName("SectionNote")
        self.empty.setWordWrap(True)
        lay.addWidget(self.empty)

        buttons = QHBoxLayout()
        buttons.setContentsMargins(0, 0, 0, 0)
        self.add_button = QPushButton("New…")
        self.edit_button = QPushButton("Edit…")
        self.delete_button = QPushButton("Delete")
        self.add_button.clicked.connect(self.add_requested)
        self.edit_button.clicked.connect(self._edit_selected)
        self.delete_button.clicked.connect(self._delete_selected)
        buttons.addWidget(self.add_button)
        buttons.addWidget(self.edit_button)
        buttons.addWidget(self.delete_button)
        buttons.addStretch(1)
        lay.addLayout(buttons)
        self._sync_buttons()

    def show_stop(self, text: str) -> None:
        self.stop_note.setText(text)
        self.stop_note.setVisible(bool(text))

    def clear_stop(self) -> None:
        self.show_stop("")

    def selected_id(self) -> str | None:
        item = self.tree.currentItem()
        return None if item is None else str(
            item.data(0, Qt.ItemDataRole.UserRole))

    def set_state(self, specs: Any, runtime: Any, *, active: bool,
                  read_only: bool) -> None:
        self._specs = list(specs)
        self._runtime = dict(runtime or {})
        self._building = True
        try:
            self.active_box.blockSignals(True)
            self.active_box.setChecked(bool(active))
            self.active_box.blockSignals(False)
            self.tree.clear()
            for spec in self._specs:
                rt = self._runtime.get(spec.id, BreakpointRuntime())
                item = QTreeWidgetItem([
                    "", f"{spec.default_name()}\n{spec.summary()}",
                    f"{rt.paused} / {rt.matched}"])
                item.setData(0, Qt.ItemDataRole.UserRole, spec.id)
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(
                    0, Qt.CheckState.Checked if spec.enabled
                    else Qt.CheckState.Unchecked)
                item.setToolTip(1, spec.summary())
                error = validate_spec(spec)
                if error:
                    item.setText(1, f"⚠ {spec.default_name()}\n{error}")
                    item.setToolTip(1, error)
                    item.setForeground(1, active_colour()["failed"])
                self.tree.addTopLevelItem(item)
        finally:
            self._building = False
        self.empty.setVisible(not self._specs)
        self.tree.setVisible(bool(self._specs))
        header = self.tree.header()
        if header is not None:
            header.setStretchLastSection(False)
            header.setSectionResizeMode(
                1, QHeaderView.ResizeMode.Stretch)
            header.setSectionResizeMode(
                2, QHeaderView.ResizeMode.Fixed)
            self.tree.setColumnWidth(2, 116)
        self.set_read_only(read_only)
        if self.tree.topLevelItemCount() and self.tree.currentItem() is None:
            first = self.tree.topLevelItem(0)
            if first is not None:
                self.tree.setCurrentItem(first)
        self._sync_buttons()

    def set_read_only(self, read_only: bool) -> None:
        self._read_only = bool(read_only)
        for widget in (self.active_box, self.add_button, self.edit_button,
                       self.delete_button):
            widget.setEnabled(not read_only)
        self.tree.setEnabled(not read_only)
        self.note.setText(
            "Continue is running — changes apply to the next Continue."
            if read_only else
            "Continue stops at any enabled breakpoint. To require two "
            "conditions together, put them in one breakpoint.")

    def _sync_buttons(self) -> None:
        has = self.selected_id() is not None and not getattr(
            self, "_read_only", False)
        self.edit_button.setEnabled(has)
        self.delete_button.setEnabled(has)
        self.add_button.setEnabled(not getattr(self, "_read_only", False))

    def _edit_selected(self) -> None:
        bid = self.selected_id()
        if bid:
            self.edit_requested.emit(bid)

    def _delete_selected(self) -> None:
        bid = self.selected_id()
        if bid:
            self.delete_requested.emit(bid)

    def _on_item_changed(self, item: QTreeWidgetItem, column: int) -> None:
        if self._building or column != 0:
            return
        bid = str(item.data(0, Qt.ItemDataRole.UserRole))
        self.toggle_requested.emit(
            bid, item.checkState(0) == Qt.CheckState.Checked)

    def _on_active(self, checked: bool) -> None:
        if not self._building:
            self.active_changed.emit(bool(checked))
