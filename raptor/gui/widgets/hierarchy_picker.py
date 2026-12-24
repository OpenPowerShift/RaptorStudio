"""A combo box for choosing "the whole model, or one hierarchy".

A model can have hundreds of hierarchies. A plain combo box listed them in
a popup as tall as the screen with no way to search, and "Whole model" was
just its first row. This one:

* puts the whole-model entry first, with a home icon and a divider under it;
* shows a short list that scrolls (`MAX_VISIBLE` rows), whatever the
  platform style would otherwise do;
* can be typed into: the list narrows to the hierarchies whose name
  contains the text.

The combo's data API is unchanged (`currentData`, `findData`,
`currentIndexChanged`), so it replaces a `QComboBox` in place.
"""
from __future__ import annotations

import re
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox, QCompleter, QHBoxLayout, QPushButton, QSizePolicy, QToolButton,
    QWidget,
)
from raptor.gui import i18n

#: Rows shown before the list scrolls.
MAX_VISIBLE = 12

#: Forces a list popup that honours `setMaxVisibleItems`. Some platform
#: styles show a combo's popup as a menu the height of the screen.
POPUP_STYLE = "combobox-popup: 0;"


#: What stands between the hierarchies of a path in a label.
_STEPS = re.compile(r" (?:/|▸) ")


def picker_style(extra: str = "") -> str:
    """The stylesheet a picker needs, plus `extra` QComboBox properties.
    Anything that restyles a picker must go through this, or the short
    list is lost."""
    return f"QComboBox {{ {POPUP_STYLE} {extra} }}"


class HierarchyPicker(QComboBox):
    """See the module docstring."""

    def __init__(self, parent: Any = None, *,
                 home_text: str = "Whole model", home_data: Any = 0) -> None:
        super().__init__(parent)
        self._home_text = home_text
        self._home_data = home_data
        self.setMaxVisibleItems(MAX_VISIBLE)
        self.setStyleSheet(picker_style())
        self.setEditable(True)
        self.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        completer = self.completer()
        if completer is not None:
            completer.setFilterMode(Qt.MatchFlag.MatchContains)
            completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
            completer.setCompletionMode(
                QCompleter.CompletionMode.PopupCompletion)
            completer.setMaxVisibleItems(MAX_VISIBLE)
        edit = self.lineEdit()
        if edit is not None:
            edit.setPlaceholderText("Type to search…")
            # Text that names no entry is not a choice: put the current
            # entry's name back when the user leaves the box.
            edit.editingFinished.connect(self._restore_text)
        self.set_hierarchies([])
        from raptor.gui.resources.design_tokens import ThemeManager
        ThemeManager.instance().on_changed(self._retheme)

    def _retheme(self, _dark: bool = False) -> None:
        """Redraw the home entry's icon in the new theme's text colour."""
        if self.count():
            self.setItemIcon(0, self._home_icon())

    def set_hierarchies(self, rows: list[tuple[Any, str]]) -> None:
        """Refill: the home entry, a divider, then `rows` as (data, label).
        The current choice is kept when it is still there; signals are the
        caller's to block."""
        keep = self.currentData()
        self.clear()
        self.addItem(self._home_icon(), self._home_text, self._home_data)
        if rows:
            self.insertSeparator(1)
            for data, label in rows:
                self.addItem(label, data)
        index = self.findData(keep) if keep is not None else 0
        self.setCurrentIndex(max(0, index))

    def go_home(self) -> None:
        self.setCurrentIndex(0)

    def is_home(self) -> bool:
        return self.currentIndex() <= 0

    def _restore_text(self) -> None:
        index = self.currentIndex()
        typed = self.currentText().strip().casefold()
        if index >= 0 and typed == self.itemText(index).strip().casefold():
            return
        for i in range(self.count()):
            name = self.itemText(i).strip()
            if name and name.casefold() == typed:      # a divider has no name
                self.setCurrentIndex(i)
                return
        if index >= 0:
            self.setEditText(self.itemText(index))

    @staticmethod
    def _home_icon():
        from raptor.gui.resources import icons
        from raptor.gui.resources.design_tokens import active_colour
        return icons.home_icon(active_colour()["text"])


class HomeButton(QToolButton):
    """A small button that returns a picker to its whole-model entry, to sit
    beside it. Enabled only while a hierarchy is chosen. Its icon is drawn
    in the theme's text colour, so it is redrawn when the theme changes:
    drawn once, it was dark on dark after switching to the dark theme."""

    def __init__(self, picker: HierarchyPicker | HierarchyTreePicker,
                 tooltip: str = "Back to the whole model") -> None:
        super().__init__()
        self._picker = picker
        self.setToolTip(tooltip)
        self.setAccessibleName(tooltip)
        self.setAutoRaise(True)
        self.clicked.connect(picker.go_home)
        picker.currentIndexChanged.connect(self._sync)
        self._retheme()
        self._sync()
        from raptor.gui.resources.design_tokens import ThemeManager
        ThemeManager.instance().on_changed(self._retheme)

    def _sync(self, _index: int = 0) -> None:
        self.setEnabled(self._picker.isEnabled()
                        and not self._picker.is_home())

    def _retheme(self, _dark: bool = False) -> None:
        self.setIcon(HierarchyPicker._home_icon())


class HierarchyTreePicker(QWidget):
    """A button that opens the same searchable hierarchy tree as Charts.

    It keeps the small data API the old flat combo exposed (``addItem``,
    ``currentData``, ``findData``, ``setCurrentIndex``,
    ``currentIndexChanged``), so forms can swap widgets without moving the
    model-setting code. The tree shows each hierarchy at its real level and
    can carry a detail column (element count, out-of-service state or a
    run's downtime share).

    `home_text=""`: there is no whole-model entry, only hierarchies. The
    first one added is then the choice, as in a combo box, unless
    `placeholder` says what an empty choice reads as.
    """

    currentIndexChanged = Signal(int)

    def __init__(self, parent: Any = None, *,
                 home_text: str = "Whole model", home_data: Any = None,
                 placeholder: str = ""):
        super().__init__(parent)
        self._home_text = home_text
        self._home_data = home_data
        self._first = 1 if home_text else 0      # the first hierarchy's index
        self._placeholder = placeholder
        self._rows: list[dict[str, Any]] = []
        self._index = self._empty = 0 if home_text else -1
        self._popup: Any = None
        self._button = QPushButton(self)
        self._button.setStyleSheet(
            "QPushButton { text-align: left; padding: 3px 6px; }")
        self._button.setSizePolicy(QSizePolicy.Policy.Expanding,
                                   QSizePolicy.Policy.Fixed)
        self._button.clicked.connect(self._open)
        self.setFocusProxy(self._button)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self._button)
        self._sync_text()

    # -- QComboBox-shaped data API --------------------------------------
    def clear(self) -> None:
        self._rows = []
        self._index = self._empty
        self._sync_text()

    def addItem(self, label: str, data: Any) -> None:  # noqa: N802 - Qt spelling
        self._rows.append(self._normalise((data, label)))
        if self._index < 0 and not self._placeholder:
            self.setCurrentIndex(0)

    def set_hierarchies(self, rows: list[Any]) -> None:
        keep = self.currentData()
        self._rows = [self._normalise(row) for row in rows]
        found = self.findData(keep)
        self._index = found if found >= 0 else self._empty
        self._sync_text()

    def _normalise(self, row: Any) -> dict[str, Any]:
        """One row for the tree: `id` is the tree's own number for it,
        `data` the caller's value."""
        if isinstance(row, dict):
            name = str(row.get("name") or row.get("id") or "")
            path = [str(part) for part in row.get("path") or [name]]
            return {
                "id": row.get("id"), "name": name, "path": path,
                "parent": row.get("parent") or 0,
                "detail": str(row.get("detail") or ""),
                "data": row.get("data", row.get("id")),
                "label": str(row.get("label") or " / ".join(path)),
            }
        data, label = row
        text = str(label)
        parts = [part.strip() for part in _STEPS.split(text) if part.strip()]
        return {"id": getattr(data, "id", data),
                "name": parts[-1] if parts else text,
                "path": parts or [text], "parent": 0, "detail": "",
                "data": data, "label": text}

    def findData(self, data: Any) -> int:  # noqa: N802 - Qt spelling
        for index, row in enumerate(self._rows, start=self._first):
            if row["data"] == data:
                return index
        return 0 if self._first and data == self._home_data else -1

    def findText(self, text: str) -> int:  # noqa: N802 - Qt spelling
        return next((i for i in range(self.count())
                     if self.itemText(i) == text), -1)

    def itemData(self, index: int) -> Any:  # noqa: N802 - Qt spelling
        if self._first and index == 0:
            return self._home_data
        row = index - self._first
        return self._rows[row]["data"] if 0 <= row < len(self._rows) else None

    def currentData(self) -> Any:  # noqa: N802 - Qt spelling
        return self.itemData(self._index)

    def currentIndex(self) -> int:  # noqa: N802 - Qt spelling
        return self._index

    def setCurrentIndex(self, index: int) -> None:  # noqa: N802 - Qt spelling
        if index >= self.count():
            return
        self._index = max(index, self._empty)
        self._sync_text()
        self.currentIndexChanged.emit(self._index)

    def count(self) -> int:
        return len(self._rows) + self._first

    def itemText(self, index: int) -> str:  # noqa: N802 - Qt spelling
        if self._first and index <= 0:
            return i18n.tr(self._home_text)
        row = index - self._first
        return self._rows[row]["label"] if 0 <= row < len(self._rows) else ""

    def currentText(self) -> str:  # noqa: N802 - Qt spelling
        return self.itemText(self._index)

    def is_home(self) -> bool:
        return self._index == self._empty

    def go_home(self) -> None:
        self.setCurrentIndex(self._empty)

    # -- popup -----------------------------------------------------------
    def setAccessibleName(self, name: str) -> None:  # noqa: N802 - Qt spelling
        super().setAccessibleName(name)
        self._sync_text()

    def resizeEvent(self, event: Any) -> None:  # noqa: N802 - Qt spelling
        super().resizeEvent(event)
        if self.minimumWidth() == self.maximumWidth():
            self._sync_text()           # a fixed slot: shorten to fit it

    def _sync_text(self) -> None:
        # Keep a visible affordance in the label itself, whatever the
        # platform button style does.
        text = self.currentText()
        shown = text or i18n.tr(self._placeholder)
        if self.minimumWidth() == self.maximumWidth():
            metrics = self._button.fontMetrics()
            room = self.width() - 16 - metrics.horizontalAdvance("  ▾")
            shown = metrics.elidedText(
                shown, Qt.TextElideMode.ElideLeft if text
                else Qt.TextElideMode.ElideRight, room)
        self._button.setText(shown + "  ▾")
        # The Run panel is narrow enough to elide a deep path; the full path
        # is still available on hover and to a screen reader.
        self._button.setToolTip(text or self.toolTip())
        name = self.accessibleName() or i18n.tr("Hierarchy")
        self._button.setAccessibleName(f"{name}: {text}" if text else name)

    def _tree_rows(self) -> list[dict[str, Any]]:
        """The rows with each one's parent: by its path where the caller
        gave names only."""
        ids = {tuple(row["path"]): row["id"] for row in self._rows}
        return [row if row["parent"] else
                {**row, "parent": ids.get(tuple(row["path"][:-1]), 0)}
                for row in self._rows]

    def _open(self) -> None:
        from raptor.gui.ui.hierarchy_tree_popup import HierarchyTreePopup, SCOPE
        if self._popup is None:
            self._popup = HierarchyTreePopup(
                SCOPE, self, home_text=self._home_text, home_data=0,
                expand_first_level=True)
            self._popup.scope_chosen.connect(self._chosen)
        # Open on the CURRENT hierarchy, at its real depth. Without this a
        # nested choice reopened on "Whole model", contradicting the button.
        row = self._index - self._first
        current = [int(self._rows[row]["id"])] if row >= 0 else []
        self._popup.set_rows(self._tree_rows(), current=current)
        self._popup.popup_below(self._button)

    def _chosen(self, tree_id: int) -> None:
        for index, row in enumerate(self._rows, start=self._first):
            if row["id"] == tree_id:
                self.setCurrentIndex(index)
                return
        self.go_home()


def home_button(picker: HierarchyPicker | HierarchyTreePicker,
                tooltip: str = "Back to the whole model") -> HomeButton:
    return HomeButton(picker, tooltip)
