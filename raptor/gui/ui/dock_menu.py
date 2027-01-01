"""View ▸ Panels ▸ Left, Right, Bottom: which panels a dock shows.

One checklist per dock. It lists every panel that is in the dock now, or
goes back to it: a panel moved from left to right moves to the other list.
A tick means the panel is in the dock. A click on a panel does what its
shortcut does: it shows the panel, brings it to the front if another tab
covers it, and hides it if it is the one in front. The list stays open, so a
dock can be arranged in one visit.
"""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import QMenu

from raptor.gui.i18n import tr, translate_source


class DockMenu(QMenu):
    """The checklist of one dock (`edge`: left, right or bottom)."""

    def __init__(self, window: Any, edge: str, parent: Any = None) -> None:
        super().__init__(parent if parent is not None else window)
        self._window = window
        self.edge = edge
        self.setObjectName("DockMenu")
        self.setToolTipsVisible(True)
        self._rows: dict[Any, QAction] = {}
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
        if not self._rows:
            none = self.addAction(
                tr("No panels here: drag one in by its title bar", "Panels"))
            none.setEnabled(False)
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
            row.setToolTip(command.toolTip())

    def _reason(self, dock: Any) -> str:
        """Why a panel cannot be opened now, short enough for its row. The
        command's own reason, a full sentence, is the row's tooltip."""
        win = self._window
        if dock is win._live_log_dock:
            return tr("needs a stepped run", "Panels")
        if dock is win._fev_inspector_dock:
            return tr("needs Failure Effects View", "Panels")
        return tr("needs an open model", "Panels")

    # -- stay open while ticking

    def _tick(self, action: QAction | None) -> bool:
        if action not in self._rows.values():
            return False
        if action is not None and action.isEnabled():
            action.trigger()
            self.refresh()
        return True

    def mouseReleaseEvent(self, event) -> None:            # noqa: N802
        if not self._tick(self.actionAt(event.position().toPoint())):
            super().mouseReleaseEvent(event)

    def keyPressEvent(self, event) -> None:                # noqa: N802
        if event.key() in (Qt.Key.Key_Space, Qt.Key.Key_Return,
                           Qt.Key.Key_Enter) \
                and self._tick(self.activeAction()):
            return
        super().keyPressEvent(event)
