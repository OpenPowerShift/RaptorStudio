"""A page with a list of its contents down the left, like the Charts page.

`SideNav` holds the list and the content. In a narrow dock the list would take
a third of the width, so a drop-down above the content stands in for it.
Choosing an entry only says so (`chosen`): the owner shows the page or scrolls
to the section, and calls `set_current` when the place on screen changes.
"""
from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox, QSplitter, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

_KEY = Qt.ItemDataRole.UserRole


@dataclass(frozen=True)
class NavItem:
    key: str
    title: str                  # already translated
    #: a section inside the entry above it that has no parent
    child: bool = False


class SideNav(QWidget):
    #: The user picked an entry (its key).
    chosen = Signal(str)

    #: Below this the drop-down replaces the list.
    NARROW_WIDTH = 640
    LIST_WIDTH = 190

    def __init__(self, content: QWidget, name: str,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._items: list[NavItem] = []
        self._narrow = False
        self.list = QTreeWidget()
        self.list.setObjectName("SideNavList")
        self.list.setProperty("raptor_i18n_data", True)
        self.list.setAccessibleName(name)
        self.list.setHeaderHidden(True)
        self.list.setRootIsDecorated(False)
        self.list.setItemsExpandable(False)
        self.list.setIndentation(14)
        self.list.setUniformRowHeights(True)
        self.list.setMinimumWidth(130)
        self.list.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.currentItemChanged.connect(self._on_current)
        self.list.itemClicked.connect(self._on_clicked)
        self.combo = QComboBox()
        self.combo.setProperty("raptor_i18n_data_items", True)
        self.combo.setAccessibleName(name)
        self.combo.setMaxVisibleItems(24)
        self.combo.activated.connect(self._on_combo)
        self.combo.hide()

        right = QWidget()
        lay = QVBoxLayout(right)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        lay.addWidget(self.combo)
        lay.addWidget(content, 1)
        self.split = QSplitter(Qt.Orientation.Horizontal)
        self.split.addWidget(self.list)
        self.split.addWidget(right)
        self.split.setCollapsible(1, False)
        self.split.setStretchFactor(1, 1)
        self.split.setSizes([self.LIST_WIDTH, 900])
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self.split)

    def set_items(self, items: list[NavItem], current: str = "") -> None:
        """Show `items`; rebuilt only when they differ from the ones shown."""
        if items != self._items:
            keep = current or self.current()
            self._items = list(items)
            self.list.blockSignals(True)
            self.list.clear()
            self.combo.clear()
            top: QTreeWidgetItem | None = None
            for entry in items:
                row = QTreeWidgetItem([entry.title])
                row.setData(0, _KEY, entry.key)
                row.setToolTip(0, entry.title)
                if entry.child and top is not None:
                    top.addChild(row)
                else:
                    self.list.addTopLevelItem(row)
                    top = row
                self.combo.addItem(("    " if entry.child else "") + entry.title,
                                   entry.key)
            self.list.expandAll()
            self.list.blockSignals(False)
            current = keep
        self.set_current(current or self.current())
        self._sync_shown()

    def items(self) -> list[NavItem]:
        return list(self._items)

    def current(self) -> str:
        row = self.list.currentItem()
        return str(row.data(0, _KEY)) if row is not None else ""

    def set_current(self, key: str) -> None:
        """Mark the entry whose content is on screen, without `chosen`."""
        for row in self._rows():
            if row.data(0, _KEY) == key:
                if row is not self.list.currentItem():
                    self.list.blockSignals(True)
                    self.list.setCurrentItem(row)
                    self.list.blockSignals(False)
                    self.list.viewport().update()
                self.combo.setCurrentIndex(self.combo.findData(key))
                return

    def _rows(self) -> list[QTreeWidgetItem]:
        out: list[QTreeWidgetItem] = []
        for i in range(self.list.topLevelItemCount()):
            top = self.list.topLevelItem(i)
            if top is not None:
                out.append(top)
                out += [top.child(j) for j in range(top.childCount())]
        return out

    def _on_current(self, row: QTreeWidgetItem | None, _before: object) -> None:
        if row is not None:
            key = str(row.data(0, _KEY))
            self.combo.setCurrentIndex(self.combo.findData(key))
            self.chosen.emit(key)

    def _on_clicked(self, row: QTreeWidgetItem, _col: int = 0) -> None:
        """A click on the current entry goes back to its start."""
        self.chosen.emit(str(row.data(0, _KEY)))

    def _on_combo(self, index: int) -> None:
        key = str(self.combo.itemData(index) or "")
        self.set_current(key)
        self.chosen.emit(key)

    def _sync_shown(self) -> None:
        some = len(self._items) > 1
        self.list.setVisible(some and not self._narrow)
        self.combo.setVisible(some and self._narrow)

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt name
        super().resizeEvent(event)
        narrow = self.width() < self.NARROW_WIDTH
        if narrow != self._narrow:
            self._narrow = narrow
            self._sync_shown()
