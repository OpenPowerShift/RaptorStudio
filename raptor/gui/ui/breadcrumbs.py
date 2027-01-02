"""Where the canvas is in the model: ``Home ▸ Fault_Isolation ▸ Isolation``.

A small bar at the top left of the canvas, shown inside a hierarchy only.
Each level but the last is a button that goes there. It is a child of the
view, like the state legend: a child of the viewport would scroll with the
scene, and a scene item would be in every export and printed page.

A diagram fitted to the canvas leaves room for the bar
(`DiagramView._crumb_strip`), so it covers no element until the user pans
one under it.
"""
from __future__ import annotations

from functools import partial
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QMenu, QToolButton, QWidget,
)

from raptor.gui import i18n
from raptor.gui.ui.qtcompat import req

SETTING = "appearance/breadcrumbs"

_MARGIN = 10
#: The narrowest a name is cut to, in characters.
_SHORTEST = 6


class Breadcrumbs(QWidget):
    """The path to the level on show, outermost first."""

    def __init__(self, view: Any) -> None:
        super().__init__(view)
        self._view = view
        self.setObjectName("Breadcrumbs")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self._row = QHBoxLayout(self)
        self._row.setContentsMargins(4, 1, 8, 1)
        self._row.setSpacing(2)
        #: (hierarchy id, name), Home first.
        self.path: list[tuple[int, str]] = []
        #: The levels behind "…".
        self.hidden_levels: list[tuple[int, str]] = []
        self.hide()

    # ---- what it shows ----------------------------------------------------

    def refresh(self) -> None:
        """Read the path from the model again."""
        path = self._path_now()
        if path != self.path:
            self.path = path
            self._fill()
        self.setVisible(len(path) > 1)
        self.place()

    def _path_now(self) -> list[tuple[int, str]]:
        hiers = self._view.hiers
        found: list[tuple[int, str]] = []
        level = self._view._current_parent
        seen: set[int] = set()
        while level in hiers and level not in seen:
            seen.add(level)             # a damaged file can hold a loop
            found.insert(0, (level, hiers[level].name or f"Hierarchy {level}"))
            level = hiers[level].parent_id
        return [(0, i18n.tr("Home")), *found]

    def _room(self) -> int:
        """The width it may take: beside the zoom button where that is on
        the canvas, and never most of a wide canvas."""
        width = self._view.viewport().width() - 2 * _MARGIN
        chip = self._view.findChild(
            QWidget, "CanvasZoomChip", Qt.FindChildOption.FindDirectChildrenOnly)
        if chip is not None and not chip.isHidden():
            width -= chip.width() + _MARGIN
        return max(80, min(width, max(360, int(width * 0.6))))

    def _fill(self) -> None:
        """All the levels if there is room; else Home and the last two; else
        those with their names cut."""
        room = self._room()
        longest = max((len(name) for _id, name in self.path), default=0)
        self._build(self.path, [], longest)
        if self.sizeHint().width() <= room:
            return
        shown, hidden = self.path, self.path[1:-2]
        if hidden:
            shown = [self.path[0], *self.path[-2:]]
            self._build(shown, hidden, longest)
        while self.sizeHint().width() > room and longest > _SHORTEST:
            longest -= 1
            self._build(shown, hidden, longest)

    def _build(self, shown: list[tuple[int, str]],
               hidden: list[tuple[int, str]], longest: int) -> None:
        while self._row.count():
            old = req(self._row.takeAt(0)).widget()
            if old is not None:
                old.hide()
                old.deleteLater()       # it may be the button just clicked
        self.hidden_levels = hidden
        for place, (level, name) in enumerate(shown):
            if place:
                self._separate()
            if place == 1 and hidden:
                self._add(self._more(hidden))
                self._separate()
            text = name if len(name) <= longest \
                else name[:longest - 1].rstrip() + "…"
            if level == shown[-1][0]:
                here = QLabel(text)
                here.setObjectName("CrumbHere")
                here.setProperty("raptor_i18n_data", True)
                here.setTextFormat(Qt.TextFormat.PlainText)
                here.setAccessibleName(name)
                here.setToolTip(name if text != name else "")
                self._add(here)
            else:
                self._add(self._link(level, name, text))
        self.setAccessibleName(i18n.translate_source(
            f"Hierarchy path: {' ▸ '.join(name for _id, name in self.path)}"))
        self._row.activate()

    def _add(self, part: QWidget) -> None:
        self._row.addWidget(part)
        part.show()                     # a hidden part has no width yet

    def _separate(self) -> None:
        mark = QLabel("▸")
        mark.setObjectName("CrumbMark")
        self._add(mark)

    def _button(self, text: str) -> QToolButton:
        button = QToolButton()
        button.setObjectName("Crumb")
        button.setProperty("raptor_i18n_data", True)
        button.setText(text.replace("&", "&&"))
        button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        return button

    def _link(self, level: int, name: str, text: str) -> QToolButton:
        button = self._button(text)
        says = i18n.translate_source(f"Go to {name}")
        button.setAccessibleName(says)
        button.setToolTip(says)
        button.clicked.connect(partial(self._go, level))
        return button

    def _more(self, hidden: list[tuple[int, str]]) -> QToolButton:
        button = self._button("…")
        says = i18n.tr("The levels between")
        button.setAccessibleName(says)
        button.setToolTip(says)
        button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(button)
        for level, name in hidden:
            menu.addAction(name.replace("&", "&&"), partial(self._go, level))
        button.setMenu(menu)
        return button

    def _go(self, level: int, _checked: bool = False) -> None:
        self._view.setFocus()           # the button goes with its level
        self._view._set_level(level)

    # ---- where it is ------------------------------------------------------

    def place(self) -> None:
        """Top left of the canvas, and the pattern button under it."""
        if not self.isHidden():
            corner = self._view.viewport().geometry().topLeft()
            self.adjustSize()
            self.move(corner.x() + _MARGIN, corner.y() + _MARGIN)
            self.raise_()
        bar = self._view.findChild(
            QWidget, "PatternBar", Qt.FindChildOption.FindDirectChildrenOnly)
        if bar is not None:
            bar._place()

    def resized(self) -> None:
        """The canvas has another width: cut the path to it again."""
        if not self.isHidden():
            self._fill()
            self.place()

    def strip(self) -> int:
        """The height that it takes along the top of the canvas."""
        return 0 if self.isHidden() else _MARGIN + self.height()


__all__ = ["SETTING", "Breadcrumbs"]
