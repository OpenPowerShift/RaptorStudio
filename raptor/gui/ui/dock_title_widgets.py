"""The two custom widgets the dock chrome swaps in for Qt's own title bar.

`_DockTitleBar` is the live title bar (it also carries the drag-to-float gesture);
`_DockStrip` is the narrow strip a side dock collapses to. Both are plain
widgets that call back into the main window, so they live apart from the class that
decides when to use them (`dock_chrome.PanelChrome`).
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QPoint, QRect, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QFontMetrics, QPainter
from PySide6.QtWidgets import QApplication, QDockWidget, QToolTip, QWidget

from raptor.gui.i18n import tr
from raptor.gui.resources.design_tokens import active_colour, px


class _DockTitleBar(QWidget):
    """The custom dock title bar, which also carries the drag gesture.

    `QDockWidget.setTitleBarWidget()` replaces Qt's own title bar
    outright, and with it the built-in drag-to-move/float handling:
    accepting mouse presses here without forwarding them left the
    panel impossible to detach by dragging. Reproduce that one gesture
    (drag = float, then move the floating window; double-click = toggle
    float) and leave the title-bar buttons to their own widgets.
    """

    def __init__(self, dock: QDockWidget, window):
        super().__init__()
        # A plain QWidget ignores a stylesheet background unless asked to
        # paint it; without this the bar showed the window behind it while
        # its children painted the bar colour in boxes of their own.
        self.setObjectName("DockTitleBar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._dock = dock
        self._window = window
        self._press_global: QPoint | None = None
        self._press_offset: QPoint | None = None
        self._dragging = False
        self._drag_offset: QPoint | None = None
        self._awaiting_system_move = False

    def minimumSizeHint(self) -> QSize:
        """Let a side dock compress below its title text and buttons.

        QDockWidget treats the title bar's minimum width as a hard floor.
        The useful floor is the dock/slot floor enforced by the window
        chrome; at very narrow widths the title bar clips its label and
        keeps its buttons reachable.
        """
        hint = super().minimumSizeHint()
        return QSize(24, hint.height())

    def contextMenuEvent(self, event) -> None:
        """Offer explicit dock moves without requiring a drag."""
        handler = getattr(self._window, "_show_dock_context_menu", None)
        if handler is not None and handler(self._dock, event.globalPos()):
            event.accept()
            return
        super().contextMenuEvent(event)

    def _clear_drag(self) -> None:
        self._press_global = None
        self._press_offset = None
        self._dragging = False
        self._drag_offset = None
        self._awaiting_system_move = False

    def _try_system_move(self, event) -> bool:
        """Hand the drag to the compositor if it will take it now; True when it did."""
        if not self._window._start_dock_system_move(self._dock):
            return False
        self._clear_drag()
        event.accept()
        return True

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            press_global: QPoint = event.globalPosition().toPoint()
            self._press_global = press_global
            # Preserve where inside the dock the title bar was grabbed:
            # the old code floated the window with the pointer fixed at
            # (40, 12), so pressing elsewhere made the panel jump sideways
            # as soon as the drag threshold was crossed.
            try:
                self._press_offset = (
                    press_global
                    - self._dock.mapToGlobal(QPoint(0, 0)))
            except RuntimeError:
                self._press_offset = None
            self._dragging = False
            self._drag_offset = None
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._press_global is None:
            super().mouseMoveEvent(event)
            return
        if not (event.buttons() & Qt.MouseButton.LeftButton):
            # A lost release (window switch, popup, remote desktop) used
            # to leave the title bar stuck in drag state: the next hover
            # without a button moved the window.
            self._clear_drag()
            super().mouseMoveEvent(event)
            return
        pos = event.globalPosition().toPoint()
        if not self._dragging:
            if (pos - self._press_global).manhattanLength() \
                    < QApplication.startDragDistance():
                return
            self._dragging = True
            try:
                self._window._begin_dock_titlebar_drag(
                    self._dock, self._press_global, self._press_offset)
            except TypeError:
                # Older/test windows expose the original two-argument seam.
                self._window._begin_dock_titlebar_drag(
                    self._dock, self._press_global)
            # Wayland does not let a client position a top-level window
            # with move(); ask the compositor for a system move instead,
            # so the dock can cross screens and be placed freely. A dock
            # floated by this very drag is not configured yet, so the
            # request is retried on the following mouse moves.
            self._awaiting_system_move = self._window._system_move_supported()
            if self._awaiting_system_move and self._try_system_move(event):
                return
            # The dock may have just been re-parented into its own
            # floating window. Anchor further movement to where that
            # window now sits so it does not jump on the next event.
            self._drag_offset = self._press_global - self._dock.pos()
        if self._awaiting_system_move and self._try_system_move(event):
            return
        if self._drag_offset is not None and self._dock.isFloating():
            self._dock.move(pos - self._drag_offset)
        event.accept()

    def mouseReleaseEvent(self, event) -> None:
        if self._dragging and event.button() == Qt.MouseButton.LeftButton:
            self._window._finish_dock_titlebar_drag(
                self._dock, event.globalPosition().toPoint())
        self._clear_drag()
        event.accept()

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._clear_drag()
            self._window._toggle_dock_floating(self._dock)
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def leaveEvent(self, event) -> None:
        # While the button is held the pointer must be allowed to leave
        # the title bar (that is the drag). Without the button it is a
        # stale press state.
        if not (QApplication.mouseButtons() & Qt.MouseButton.LeftButton):
            self._clear_drag()
        super().leaveEvent(event)

    def event(self, event) -> bool:
        if event.type() == QEvent.Type.WindowDeactivate:
            self._clear_drag()
        return super().event(event)


class _DockStrip(QWidget):
    """A collapsed side dock: one narrow strip naming the panels in it.

    Every panel in the dock carries a strip and Qt shows the front one, so
    each draws the same list. A click on a name opens the dock with that
    panel in front; a click anywhere else opens it as it was. From the
    keyboard: Tab to the strip, the arrow keys to a name, Enter to open."""

    #: Strip width and the space around each name, unscaled px.
    THICKNESS, PAD, ICON = 26, 12, 16

    def __init__(self, dock: QDockWidget, window):
        super().__init__()
        self._dock = dock
        self._window = window
        self._hover: QDockWidget | None = None
        #: The name the keyboard is on, while the strip has the focus.
        self._current: QDockWidget | None = None
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setFixedWidth(self.thickness())
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    @classmethod
    def thickness(cls) -> int:
        return int(px(cls.THICKNESS))

    def edge(self) -> str:
        return self._window._panel_edge(self._dock)

    def segments(self) -> list[tuple[QDockWidget, QRect]]:
        """Each shown panel and the part of the strip that opens it, top
        down. Too many for the height share what there is."""
        panels = self._window._dock_panels(self.edge(), shown=True)
        fm = self._bold_metrics()
        top = self.thickness()                  # the arrow's square
        pad, icon = int(px(self.PAD)), int(px(self.ICON))
        want = [fm.horizontalAdvance(d.windowTitle()) + icon + 2 * pad
                for d in panels]
        room = self.height() - top
        if want and sum(want) > room:
            want = [max(0, room // len(want))] * len(want)
        out = []
        for dock, length in zip(panels, want):
            out.append((dock, QRect(0, top, self.width(), length)))
            top += length
        return out

    def panel_at(self, pos: QPoint) -> QDockWidget | None:
        return next((d for d, r in self.segments() if r.contains(pos)), None)

    def _bold_metrics(self) -> QFontMetrics:
        # The application font's size: it carries the interface scale.
        font = self.font()
        font.setBold(True)
        return QFontMetrics(font)

    def mousePressEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        event.accept()
        self._open(self.panel_at(event.position().toPoint()))

    def _open(self, panel: QDockWidget | None) -> None:
        """Open the dock, with `panel` in front if one is named."""
        edge = self.edge()
        # Later: opening the dock takes this strip out of it.
        QTimer.singleShot(0, self._window, lambda: (
            self._window._show_panel(panel) if panel is not None
            else self._window._set_dock_collapsed(edge, False)))

    def describe(self) -> None:
        """Tell a screen reader what the strip is and what is on it."""
        names = [d.windowTitle() for d, _r in self.segments()]
        self.setAccessibleName(
            tr("Left dock, collapsed: {panels}").format(
                panels=", ".join(names)) if self.edge() == "left" else
            tr("Right dock, collapsed: {panels}").format(
                panels=", ".join(names)))
        if self._current is not None:
            self.setAccessibleDescription(
                tr("Show {panel}").format(panel=self._current.windowTitle()))

    def focusInEvent(self, event) -> None:
        self._current = self._dock          # the one that was in front
        self.describe()
        self.update()
        super().focusInEvent(event)

    def focusOutEvent(self, event) -> None:
        self._current = None
        self.update()
        super().focusOutEvent(event)

    def keyPressEvent(self, event) -> None:
        panels = [d for d, _r in self.segments()]
        step = {Qt.Key.Key_Down: 1, Qt.Key.Key_Up: -1}.get(event.key())
        if step is not None and panels:
            at = panels.index(self._current) if self._current in panels else 0
            self._current = panels[(at + step) % len(panels)]
            self.describe()
            self.update()
        elif event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter,
                             Qt.Key.Key_Space):
            self._open(self._current)
        else:
            super().keyPressEvent(event)
            return
        event.accept()

    def mouseMoveEvent(self, event) -> None:
        hover = self.panel_at(event.position().toPoint())
        if hover is not self._hover:
            self._hover = hover
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:
        self._hover = None
        self.update()
        super().leaveEvent(event)

    def event(self, event) -> bool:
        if event.type() == QEvent.Type.ToolTip:
            panel = self.panel_at(event.pos())
            QToolTip.showText(
                event.globalPos(),
                tr("Show {panel}").format(panel=panel.windowTitle())
                if panel is not None else
                tr("Expand the left dock") if self.edge() == "left" else
                tr("Expand the right dock"), self)
            return True
        return super().event(event)

    def paintEvent(self, event) -> None:
        c = active_colour()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor(c["group_header"]))
        left = self.edge() == "left"
        p.setPen(QColor(c["border"]))
        x = self.width() - 1 if left else 0
        p.drawLine(x, 0, x, self.height())
        p.setPen(QColor(c["text"]))
        side = self.thickness()
        p.drawText(QRectF(0, 0, side, side), Qt.AlignmentFlag.AlignCenter,
                   "▸" if left else "◂")
        font = self.font()
        font.setBold(True)
        p.setFont(font)
        pad, icon = int(px(self.PAD)), int(px(self.ICON))
        for dock, rect in self.segments():
            if dock is self._hover:
                p.fillRect(rect.adjusted(1, 0, -1, 0), QColor(c["border"]))
            p.setPen(QColor(c["border"]))
            p.drawLine(rect.left() + 4, rect.top(), rect.right() - 4, rect.top())
            if dock is self._dock:
                # The panel that was in front, marked as the front tab is.
                width = 3
                p.fillRect(rect.right() - width if left else rect.left() + 1,
                           rect.top() + 1, width, rect.height() - 1,
                           QColor(c["accent"]))
            if dock is self._current:
                p.setPen(QColor(c["accent"]))
                p.drawRect(rect.adjusted(2, 2, -3, -2))
            p.save()
            # Read upwards on the left, downwards on the right, so the tops
            # of the letters face the canvas's outside edge on both.
            if left:
                p.translate(rect.left(), rect.bottom() + 1)
                p.rotate(-90)
            else:
                p.translate(rect.right() + 1, rect.top())
                p.rotate(90)
            length, depth = rect.height(), rect.width()
            size = min(icon, depth - 4)
            dock.windowIcon().paint(
                p, QRect(pad // 2, (depth - size) // 2, size, size))
            p.setPen(QColor(c["text"]))
            text = QRect(pad // 2 + size + 6, 0,
                         length - size - 6 - pad, depth)
            p.drawText(text, Qt.AlignmentFlag.AlignVCenter
                       | Qt.AlignmentFlag.AlignLeft,
                       p.fontMetrics().elidedText(
                           dock.windowTitle(), Qt.TextElideMode.ElideRight,
                           text.width()))
            p.restore()
        p.end()
