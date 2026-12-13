"""Breakpoints dock: list, active switch and simple CRUD for phase 1a."""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import QModelIndex, QSize, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QSizePolicy, QHBoxLayout, QHeaderView, QLabel,
    QPushButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from raptor.core.debug.breakpoints import BreakpointRuntime, BreakpointSpec, validate_spec
from raptor.gui.i18n import tr
from raptor.gui.resources.design_tokens import SPACING, active_colour, px
from raptor.gui.ui.breakpoint_labels import name_label, summary_label


class _BreakpointTree(QTreeWidget):
    """The list with the keyboard shortcuts a list is expected to have."""

    edit_key = Signal(str)
    delete_key = Signal(str)

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt override
        item = self.currentItem()
        bid = (str(item.data(0, Qt.ItemDataRole.UserRole))
               if item is not None else "")
        if bid and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.edit_key.emit(bid)
            return
        if bid and event.key() == Qt.Key.Key_Delete:
            self.delete_key.emit(bid)
            return
        super().keyPressEvent(event)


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

    def __init__(self, parent: QWidget | None = None):  # noqa: PLR0915
        super().__init__(parent)
        self._specs: list[BreakpointSpec] = []
        self._runtime: dict[str, BreakpointRuntime] = {}
        self._paused_ids: set[str] = set()
        self._building = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(SPACING["sm"], SPACING["xs"],
                               SPACING["sm"], SPACING["sm"])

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

        self._idle_note = tr(
            "Continue, Step, Next Time, Multi and Run to time stop at any "
            "enabled breakpoint. Add another breakpoint for another "
            "condition.")
        self.note = QLabel(self._idle_note)
        self.note.setObjectName("SectionNote")
        self.note.setWordWrap(True)
        self.note.setSizePolicy(QSizePolicy.Policy.Preferred,
                                QSizePolicy.Policy.Minimum)
        lay.addWidget(self.note)

        self.tree = _BreakpointTree()
        self.tree.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.tree.setHeaderLabels(["Enabled", "Breakpoint", "Paused/Matched"])
        self.tree.setRootIsDecorated(False)
        self.tree.setAlternatingRowColors(True)
        self.tree.setWordWrap(True)
        self.tree.setUniformRowHeights(False)
        self.tree.setColumnWidth(0, px(64))
        self.tree.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection)
        self.tree.setAccessibleName("Breakpoints")
        self.tree.itemChanged.connect(self._on_item_changed)
        self.tree.itemDoubleClicked.connect(
            lambda item, col: self.edit_requested.emit(
                str(item.data(0, Qt.ItemDataRole.UserRole)))
            if col == 1 else None)
        self.tree.edit_key.connect(self.edit_requested)
        self.tree.delete_key.connect(self.delete_requested)
        header = self.tree.headerItem()
        if header is not None:
            header.setToolTip(0, tr("Turn this breakpoint on or off"))
            header.setToolTip(2, tr(
                "Paused: how often this breakpoint stopped an advance. "
                "Matched: how often its condition became true, including "
                "ignored matches."))
        lay.addWidget(self.tree, 1)

        self._empty_text = tr(
            "No breakpoints. Select elements on the canvas and choose "
            "Breakpoint… from the right-click menu, or create one here.")
        self.empty = QLabel(self._empty_text)
        self.empty.setObjectName("SectionNote")
        self.empty.setWordWrap(True)
        self.empty.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.empty.setSizePolicy(QSizePolicy.Policy.Preferred,
                                 QSizePolicy.Policy.Expanding)
        lay.addWidget(self.empty, 1)

        lay.addLayout(self._build_buttons())
        self._sync_buttons()

    def _build_buttons(self) -> QHBoxLayout:
        buttons = QHBoxLayout()
        buttons.setContentsMargins(0, 0, 0, 0)
        self.add_button = QPushButton("New…")
        self.edit_button = QPushButton("Edit…")
        self.delete_button = QPushButton("Delete")
        self.add_button.setToolTip(
            "Create a breakpoint from the current canvas selection")
        self.edit_button.setToolTip("Change the selected breakpoint")
        self.delete_button.setToolTip(
            "Remove the selected breakpoint (asks first)")
        self.add_button.clicked.connect(self.add_requested)
        self.edit_button.clicked.connect(self._edit_selected)
        self.delete_button.clicked.connect(self._delete_selected)
        buttons.addWidget(self.add_button)
        buttons.addWidget(self.edit_button)
        buttons.addWidget(self.delete_button)
        buttons.addStretch(1)
        return buttons

    def show_stop(self, text: str, *, matched_ids: Any = ()) -> None:
        self.stop_note.setText(text)
        self.stop_note.setVisible(bool(text))
        self._paused_ids = set(matched_ids or ())
        if self._paused_ids:
            self.tree.clearSelection()
            self._sync_buttons()
        self._apply_paused_highlight()

    def clear_stop(self) -> None:
        for i in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(i)
            if item is not None and item.text(1).startswith("⏸ "):
                item.setText(1, item.text(1)[2:])
        self.show_stop("")

    def reveal_paused(self) -> None:
        """Bring the first matched condition into view without selecting it.

        Selecting it would paint the highlight in the selection colour and
        hide the amber pause tint.
        """
        if not self._paused_ids:
            return
        for i in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(i)
            if item is None:
                continue
            if str(item.data(0, Qt.ItemDataRole.UserRole)) in self._paused_ids:
                self.tree.clearSelection()
                try:
                    self.tree.setCurrentIndex(QModelIndex())
                except RuntimeError:
                    pass
                self.tree.scrollToItem(
                    item, QAbstractItemView.ScrollHint.PositionAtCenter)
                self._sync_buttons()
                return

    def _pause_icon(self) -> QIcon:
        icon = getattr(self, "_pause_icon_cache", None)
        if icon is not None:
            return icon
        pixmap = QPixmap(14, 14)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setBrush(QColor(active_colour()["warn"]))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(2, 2, 4, 10, 1, 1)
        painter.drawRoundedRect(8, 2, 4, 10, 1, 1)
        painter.end()
        icon = QIcon(pixmap)
        self._pause_icon_cache = icon
        return icon

    def _apply_paused_highlight(self) -> None:
        """Colour the rows the debugger just paused on."""
        colour = QColor(active_colour()["warn"])
        icon = self._pause_icon() if self._paused_ids else QIcon()
        self._building = True
        try:
            for i in range(self.tree.topLevelItemCount()):
                item = self.tree.topLevelItem(i)
                if item is None:
                    continue
                paused = (str(item.data(0, Qt.ItemDataRole.UserRole))
                          in self._paused_ids)
                item.setIcon(0, icon if paused else QIcon())
                spec = next((s for s in self._specs
                             if s.id == item.data(
                                 0, Qt.ItemDataRole.UserRole)), None)
                error = validate_spec(spec) if spec is not None else None
                for column in range(3):
                    if paused:
                        item.setForeground(column, QBrush(colour))
                        font = item.font(column)
                        font.setBold(True)
                        item.setFont(column, font)
                    else:
                        if column == 1 and error:
                            item.setForeground(
                                column, QBrush(active_colour()["stop"]))
                        else:
                            item.setData(
                                column,
                                Qt.ItemDataRole.ForegroundRole, None)
                        font = item.font(column)
                        font.setBold(False)
                        item.setFont(column, font)
        finally:
            self._building = False

    def focus_list(self) -> None:
        """Put the keyboard where the panel's actions are."""
        if self.tree.topLevelItemCount():
            self.tree.setFocus()
        else:
            self.add_button.setFocus()


    @staticmethod
    def _row_text(spec: BreakpointSpec) -> tuple[str, str]:
        name = name_label(spec)
        summary = summary_label(spec)
        if spec.ignore_first:
            summary += " · " + tr("skip first {count}").format(
                count=spec.ignore_first)
        return name, name if summary == name else f"{name} — {summary}"

    def select_breakpoint(self, bid: str) -> None:
        """Select and reveal one definition after an edit or a new row."""
        for i in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(i)
            if item is None:
                continue
            if str(item.data(0, Qt.ItemDataRole.UserRole)) == bid:
                self.tree.setCurrentItem(item)
                self.tree.scrollToItem(item)
                self._sync_buttons()
                return

    def selected_id(self) -> str | None:
        item = self.tree.currentItem()
        return None if item is None else str(
            item.data(0, Qt.ItemDataRole.UserRole))

    def set_state(self, specs: Any, runtime: Any, *, active: bool,  # noqa: PLR0915
                  read_only: bool) -> None:
        selected = self.selected_id()
        scroll = self.tree.verticalScrollBar().value()
        self._specs = list(specs)
        self._runtime = dict(runtime or {})
        self._building = True
        try:
            self.active_box.blockSignals(True)
            self.active_box.setChecked(bool(active))
            self.active_box.blockSignals(False)
            header = self.tree.header()
            if header is not None:
                header.setStretchLastSection(False)
                header.setSectionResizeMode(
                    1, QHeaderView.ResizeMode.Stretch)
                header.setSectionResizeMode(
                    2, QHeaderView.ResizeMode.Fixed)
                self.tree.setColumnWidth(
                    0, max(px(64), header.sectionSizeHint(0)))
                self.tree.setColumnWidth(
                    2, min(px(140),
                           max(px(116), header.sectionSizeHint(2))))
            width = max(
                px(100), self.tree.viewport().width()
                - self.tree.columnWidth(0) - self.tree.columnWidth(2) - 8)
            self.tree.clear()
            chosen = None
            for spec in self._specs:
                rt = self._runtime.get(spec.id, BreakpointRuntime())
                name, text = self._row_text(spec)
                item = QTreeWidgetItem([
                    "", text, f"{rt.paused} / {rt.matched}"])
                needed = self.tree.fontMetrics().boundingRect(
                    0, 0, width, 10_000,
                    Qt.TextFlag.TextWordWrap, text).height() + px(8)
                hint = QSize(0, max(px(36), needed))
                item.setSizeHint(0, hint)
                item.setSizeHint(1, hint)
                item.setData(0, Qt.ItemDataRole.UserRole, spec.id)
                state = (tr("enabled") if spec.enabled else tr("disabled"))
                item.setData(
                    0, Qt.ItemDataRole.AccessibleTextRole,
                    tr("{name}. {state}; {paused} paused, {matched} matched")
                    .format(name=text.replace(chr(10), " — "), state=state,
                            paused=rt.paused, matched=rt.matched))
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(
                    0, Qt.CheckState.Checked if spec.enabled
                    else Qt.CheckState.Unchecked)
                item.setToolTip(1, text)
                error = validate_spec(spec)
                if error:
                    item.setText(1, f"⚠ {name}\n{tr(error)}")
                    item.setToolTip(1, f"{text}\n{error}")
                    item.setForeground(
                        1, QColor(active_colour()["stop"]))
                self.tree.addTopLevelItem(item)
                if spec.id == selected:
                    chosen = item
        finally:
            self._building = False
        self.empty.setVisible(not self._specs)
        self.tree.setVisible(bool(self._specs))
        self.set_read_only(read_only)
        if chosen is None and self.tree.topLevelItemCount() \
                and not self._paused_ids:
            chosen = self.tree.topLevelItem(0)
        if chosen is not None:
            self.tree.setCurrentItem(chosen)
        self.tree.verticalScrollBar().setValue(scroll)
        self._apply_paused_highlight()
        self._sync_buttons()

    def set_read_only(self, read_only: bool) -> None:
        self._read_only = bool(read_only)
        self.active_box.setEnabled(not read_only)
        self.tree.setEnabled(True)        # remains scrollable while locked
        self._sync_buttons()
        self.note.setText(
            tr("Breakpoints are locked while a run is in progress.")
            if read_only else self._idle_note)
        self.empty.setText(
            tr("Breakpoints cannot be added while a run is in progress.")
            if read_only else self._empty_text)
        reason = tr("Unavailable while a run is in progress") if read_only else ""
        self.tree.setAccessibleDescription(reason)
        for button in (self.add_button, self.edit_button, self.delete_button):
            button.setAccessibleDescription(reason)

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
        if getattr(self, "_read_only", False):
            bid = str(item.data(0, Qt.ItemDataRole.UserRole))
            spec = next((s for s in self._specs if s.id == bid), None)
            self._building = True
            try:
                item.setCheckState(
                    0, Qt.CheckState.Checked
                    if spec is not None and spec.enabled
                    else Qt.CheckState.Unchecked)
            finally:
                self._building = False
            return
        bid = str(item.data(0, Qt.ItemDataRole.UserRole))
        spec = next((s for s in self._specs if s.id == bid), None)
        checked = item.checkState(0) == Qt.CheckState.Checked
        if spec is not None and checked == spec.enabled:
            return      # a font/colour refresh, not a user click
        self.toggle_requested.emit(bid, checked)

    def _on_active(self, checked: bool) -> None:
        if not self._building:
            self.active_changed.emit(bool(checked))
