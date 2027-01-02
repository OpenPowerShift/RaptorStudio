"""View ▸ Panels ▸ Left, Right, Bottom: which panels a dock shows.

One checklist per dock. It lists every panel that is in the dock now, or
goes back to it: a panel moved from left to right moves to the other list.
A tick means the panel is in the dock. A click on a panel does what its
shortcut does: it shows the panel, brings it to the front if another tab
covers it, and hides it if it is the one in front. The list stays open, so a
dock can be arranged in one visit.

On the Left and Right lists each docked panel has a ⇄ at the end of its line,
which moves it to the other side (#883). From the keyboard, the arrow key that
points to that side does the same.
"""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QAction, QColor, QKeySequence, QPainter, QPen
from PySide6.QtWidgets import QMenu

from raptor.gui.i18n import tr, translate_source
from raptor.gui.resources.design_tokens import active_colour
from raptor.gui.widgets.wrapped_tip import wrap_tooltips


class DockMenu(QMenu):
    """The checklist of one dock (`edge`: left, right or bottom)."""

    def __init__(self, window: Any, edge: str, parent: Any = None) -> None:
        super().__init__(parent if parent is not None else window)
        self._window = window
        self.edge = edge
        self.setObjectName("DockMenu")
        self.setToolTipsVisible(True)
        wrap_tooltips(self)
        self._rows: dict[Any, QAction] = {}
        #: The other side, for a side dock.
        self._target = {"left": "right", "right": "left"}.get(edge, "")
        #: The rows with a ⇄, and the panel that each moves.
        self._moves: dict[QAction, Any] = {}
        self._toggle = QAction(self)
        # The ribbon is built before the docks, so the rows wait until the
        # list is opened.
        self.aboutToShow.connect(self.rebuild)

    def rebuild(self) -> None:
        """List the panels this dock holds now."""
        win = self._window
        self.clear()
        self._rows = {}
        self._toggle = self.addAction("")
        self._toggle.triggered.connect(
            lambda _checked=False: win._toggle_dock(self.edge))
        self.addSeparator()
        for dock in win._panels():
            if win._panel_edge(dock) != self.edge:
                continue
            row = self.addAction("")
            row.setCheckable(True)
            row.triggered.connect(
                lambda _checked=False, d=dock: self._toggle_panel(d))
            self._rows[dock] = row
        self._moves = {row: dock for dock, row in self._rows.items()
                       if self._target and not dock.isFloating()}
        if not self._rows:
            none = self.addAction(
                tr("No panels here: drag one in by its title bar", "Panels"))
            none.setEnabled(False)
        self.addSeparator()
        if self._target:
            swap = self.addAction(tr("Swap left and right", "Panels"))
            swap.triggered.connect(lambda _checked=False: win._swap_sides())
        reset = self.addAction(translate_source("Reset Panels"))
        reset.triggered.connect(lambda _checked=False: win.reset_layout())
        self.refresh()

    def _toggle_panel(self, dock: Any) -> None:
        if self._window._panel_is_on_view(dock):
            self._window._hide_panel(dock)
        else:
            self._window._show_panel(dock)

    def refresh(self) -> None:
        """Bring the ticks and the texts up to date."""
        win = self._window
        collapsed = win._dock_is_collapsed(self.edge)
        self._toggle.setText(translate_source({
            ("left", False): "Collapse the left dock",
            ("right", False): "Collapse the right dock",
            ("bottom", False): "Collapse the bottom dock",
            ("left", True): "Expand the left dock",
            ("right", True): "Expand the right dock",
            ("bottom", True): "Expand the bottom dock",
        }[self.edge, collapsed]))
        self._toggle.setEnabled(
            bool(win._dock_panels(self.edge, shown=True)))
        commands = win._panel_commands()
        several = len(win._dock_panels(self.edge, shown=True)) > 1
        for dock, row in self._rows.items():
            command = commands[dock]
            shown = not dock.isHidden()
            row.setChecked(shown)
            # A panel that is open can always be closed.
            row.setEnabled(command.isEnabled() or shown)
            text = command.text().replace("&", "&&")
            if not row.isEnabled():
                text += " — " + self._reason(dock)
            elif dock.isFloating():
                text += " — " + tr("in its own window", "Panels")
            elif several and win._panel_is_on_view(dock):
                text += " — " + tr("in front", "Panels")
            keys = command.shortcut().toString(
                QKeySequence.SequenceFormat.NativeText)
            row.setText(f"{text}\t{keys}" if keys else text)
            tip = command.toolTip()
            if row in self._moves:
                tip += "\n" + self._move_tip()
            row.setToolTip(tip)

    def _reason(self, dock: Any) -> str:
        """Why a panel cannot be opened now, short enough for its row. The
        command's own reason, a full sentence, is the row's tooltip."""
        win = self._window
        if dock is win._live_log_dock:
            return tr("needs a stepped run", "Panels")
        if dock is win._fev_inspector_dock:
            return tr("needs Failure Effects View", "Panels")
        return tr("needs an open model", "Panels")

    # -- ⇄: to the other side

    def _move_tip(self) -> str:
        if self._target == "right":
            return translate_source(
                "⇄ or the Right arrow key: move it to the right dock")
        return translate_source(
            "⇄ or the Left arrow key: move it to the left dock")

    def move_rect(self, row: QAction) -> QRect:
        """Where a row's ⇄ is: its last square."""
        line = self.actionGeometry(row)
        side = line.height()
        return QRect(line.right() - side - 2, line.top(), side, side)

    def _move(self, row: QAction | None) -> bool:
        if row not in self._moves:
            return False
        self._window._move_panel_across(self._moves[row])
        self.rebuild()
        return True

    def paintEvent(self, event) -> None:                   # noqa: N802
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        colours = active_colour()
        pointer = self.mapFromGlobal(self.cursor().pos())
        for row in self._moves:
            box = self.move_rect(row)
            active = row is self.activeAction()
            ink = QColor(colours["selection_text" if active else "muted"])
            if box.contains(pointer):
                painter.setPen(Qt.PenStyle.NoPen)
                wash = QColor(ink)
                wash.setAlphaF(0.25)
                painter.setBrush(wash)
                painter.drawRoundedRect(box.adjusted(1, 1, -1, -1), 3, 3)
            painter.setPen(QPen(ink, 1.5))
            # Drawn, not typed: a font without the arrow shows a box.
            left, right = box.left() + 5, box.right() - 5
            for y, tip, back in ((box.center().y() - 3, right, -3),
                                 (box.center().y() + 3, left, 3)):
                painter.drawLine(left, y, right, y)
                painter.drawLine(tip, y, tip + back, y - 3)
                painter.drawLine(tip, y, tip + back, y + 3)

    def mouseMoveEvent(self, event) -> None:               # noqa: N802
        super().mouseMoveEvent(event)
        self.update()                  # the ⇄ under the pointer lights up

    # -- stay open while ticking

    def _tick(self, action: QAction | None) -> bool:
        if action not in self._rows.values():
            return False
        if action is not None and action.isEnabled():
            action.trigger()
            self.refresh()
        return True

    def mouseReleaseEvent(self, event) -> None:            # noqa: N802
        at = event.position().toPoint()
        row = self.actionAt(at)
        if row in self._moves and self.move_rect(row).contains(at):
            self._move(row)
        elif not self._tick(row):
            super().mouseReleaseEvent(event)

    def keyPressEvent(self, event) -> None:                # noqa: N802
        if event.key() in (Qt.Key.Key_Space, Qt.Key.Key_Return,
                           Qt.Key.Key_Enter) \
                and self._tick(self.activeAction()):
            return
        if event.key() == {"right": Qt.Key.Key_Right,
                           "left": Qt.Key.Key_Left}.get(self._target) \
                and self._move(self.activeAction()):
            return
        super().keyPressEvent(event)
