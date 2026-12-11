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

    It keeps the small data API the old flat combo exposed
    (``currentData``, ``findData``, ``setCurrentIndex``,
    ``currentIndexChanged``), so forms can swap widgets without moving the
    model-setting code. The tree shows each hierarchy at its real level and
    can carry a detail column (element count, out-of-service state or a
    run's downtime share).
    """

    currentIndexChanged = Signal(int)

    def __init__(self, parent: Any = None, *,
                 home_text: str = "Whole model", home_data: Any = None):
        super().__init__(parent)
        self._home_text = home_text
        self._home_data = home_data
        self._rows: list[dict[str, Any]] = []
        self._current = home_data
        self._popup: Any = None
        self._button = QPushButton(self)
        self._button.setStyleSheet(
            "QPushButton { text-align: left; padding: 3px 6px; }")
        self._button.setSizePolicy(QSizePolicy.Policy.Expanding,
                                   QSizePolicy.Policy.Fixed)
        self._button.clicked.connect(self._open)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self._button)
        self._sync_text()

    # -- QComboBox-shaped data API --------------------------------------
    def clear(self) -> None:
        self._rows = []
        self._current = self._home_data
        self._sync_text()

    def set_hierarchies(self, rows: list[Any]) -> None:
        keep = self._current
        self._rows = [self._normalise(row) for row in rows]
        self._current = keep if self.findData(keep) >= 0 else self._home_data
        self._sync_text()

    def _normalise(self, row: Any) -> dict[str, Any]:
        if isinstance(row, dict):
            name = str(row.get("name") or row.get("id") or "")
            path = row.get("path") or [name]
            return {
                "id": row.get("id"), "name": name,
                "path": [str(part) for part in path],
                "parent": row.get("parent") or 0,
                "detail": str(row.get("detail") or ""),
            }
        data, label = row
        text = str(label)
        parts = [part.strip() for part in text.split(" / ") if part.strip()]
        return {"id": data, "name": parts[-1] if parts else text,
                "path": parts or [text], "parent": 0, "detail": ""}

    def findData(self, data: Any) -> int:  # noqa: N802 - Qt spelling
        for index, row in enumerate(self._rows, start=1):
            if row["id"] == data:
                return index
        return 0 if data == self._home_data else -1

    def currentData(self) -> Any:  # noqa: N802 - Qt spelling
        return self._current

    def currentIndex(self) -> int:  # noqa: N802 - Qt spelling
        return self.findData(self._current)

    def setCurrentIndex(self, index: int) -> None:  # noqa: N802 - Qt spelling
        if index <= 0:
            self._current = self._home_data
        elif index <= len(self._rows):
            self._current = self._rows[index - 1]["id"]
        else:
            return
        self._sync_text()
        self.currentIndexChanged.emit(self.currentIndex())

    def count(self) -> int:
        return len(self._rows) + 1

    def itemText(self, index: int) -> str:  # noqa: N802 - Qt spelling
        if index <= 0:
            return i18n.tr(self._home_text)
        if index <= len(self._rows):
            return " / ".join(self._rows[index - 1]["path"])
        return ""

    def currentText(self) -> str:  # noqa: N802 - Qt spelling
        return self.itemText(self.currentIndex())

    def is_home(self) -> bool:
        return self._current == self._home_data

    def go_home(self) -> None:
        self.setCurrentIndex(0)

    # -- popup -----------------------------------------------------------
    def _sync_text(self) -> None:
        # Keep a visible affordance in the label itself, whatever the
        # platform button style does.
        text = self.currentText()
        self._button.setText(text + "  ▾")
        # The Run panel is narrow enough to elide a deep path; the full path
        # is still available on hover and to a screen reader.
        self._button.setToolTip(text)
        self._button.setAccessibleName(f"Hierarchy: {text}")

    def _open(self) -> None:
        from raptor.gui.ui.hierarchy_tree_popup import HierarchyTreePopup, SCOPE
        if self._popup is None:
            self._popup = HierarchyTreePopup(
                SCOPE, self, home_text=self._home_text,
                home_data=int(self._home_data or 0),
                expand_first_level=True)
            self._popup.scope_chosen.connect(self._chosen)
        # Open on the CURRENT hierarchy, at its real depth. Without this a
        # nested choice reopened on "Whole model", contradicting the button.
        current = [] if self.is_home() else [int(self._current)]
        self._popup.set_rows(self._rows, current=current)
        self._popup.popup_below(self._button)

    def _chosen(self, data: int) -> None:
        if data == int(self._home_data or 0):
            self.setCurrentIndex(0)
            return
        index = self.findData(data)
        if index > 0:
            self.setCurrentIndex(index)


def home_button(picker: HierarchyPicker | HierarchyTreePicker,
                tooltip: str = "Back to the whole model") -> HomeButton:
    return HomeButton(picker, tooltip)
