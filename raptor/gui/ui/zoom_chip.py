"""The canvas zoom level, in the status bar or on the canvas.

The zoom was only visible in the View ribbon tab (and inside the Zoom
Percent dialog), so a wheel zoom or a Fit left no persistent reading on
screen. This chip makes the value the place its controls live: one click
opens Fit, Actual Size, Zoom In/Out, Selection, Hierarchy and the exact
percentage dialog.

At wide widths it sits at the right of the status bar, beside units and
cores. Below the measured threshold (with `STATUS_BAR_MIN_WIDTH` as its
floor) the bar has no room beside the live readouts and a full status
message, so the same chip floats at the canvas's top-right instead. The
zoom stays visible without taking the results readouts off the bar.

The width is reserved for four digits ("9%" to "9999%"), so the numbers
do not shuffle the menu arrow or the widgets beside it. A five-digit zoom
(only reachable through the Zoom Percent dialog) grows the chip rather
than being cut.
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QSize, Qt
from PySide6.QtWidgets import QToolButton

from raptor.gui import i18n
from raptor.gui.resources import icons
from raptor.gui.resources.design_tokens import ThemeManager, active_colour
from raptor.gui.ui.run_clock import tabular_figures

#: The floor for the status bar's measured threshold: the narrowest
#: window where the bar can carry the chip beside the live readouts and
#: a full load/run message without squeezing one of them. Below it the
#: chip floats on the canvas instead. The fit code raises the threshold
#: with the UI font when the message/readouts need more room.
STATUS_BAR_MIN_WIDTH = 1366

#: A representative permanent status message, used to reserve room for
#: the chip. Measured in the bar's current font, so a 125 % UI moves the
#: threshold with the text instead of leaving the readouts squeezed.
STATUS_BAR_SAMPLE = ("Loaded: NewModel — 1 blocks, 2 nodes, 0 events, "
                     "2 links")


class ZoomChip(QToolButton):
    """A compact ``🔍 100%`` button with a zoom menu.

    `canvas=True` styles it as a floating canvas pill and lets
    `anchor_to` keep it at the viewport's top-right; the default is a
    status-bar chip."""

    #: The widest ordinary reading. Reserving it keeps the readouts to
    #: the left from moving as the zoom crosses 99 -> 100 or 999 -> 1000.
    _SAMPLE = "9999%"

    def __init__(self, parent=None, *, canvas: bool = False):
        super().__init__(parent)
        self._canvas = bool(canvas)
        self._view = None
        self.setObjectName("CanvasZoomChip" if self._canvas else "ZoomChip")
        self.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.setAutoRaise(not self._canvas)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setIconSize(QSize(16, 16))
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        if self._canvas:
            # A 24 px target, as WCAG 2.5.8 asks; the status bar's own
            # rows are shorter and stay consistent with their neighbours.
            self.setMinimumHeight(24)
        # A reserved cell keeps a change of digit count from moving the
        # menu arrow or the readouts to the left.
        tabular_figures(self)
        self._reserved = 0
        self._percent = 100
        self.setText("100%")
        self._restyle()
        ThemeManager.instance().on_changed(self._restyle)
        self.set_zoom(100)

    # -- canvas placement -------------------------------------------------

    def anchor_to(self, view) -> None:
        """Float at the top-right of *view* and follow its resizes."""
        self._view = view
        view.viewport().installEventFilter(self)
        self._place()

    def eventFilter(self, obj, event):
        # Qt can deliver a queued event while the view is being torn down;
        # the Python wrapper then raises for the deleted C++ object.
        try:
            if self._view is not None and obj is self._view.viewport() \
                    and event.type() in (QEvent.Type.Resize,
                                         QEvent.Type.Show):
                self._place()
            return super().eventFilter(obj, event)
        except RuntimeError:
            return False

    def showEvent(self, event):
        super().showEvent(event)
        self._place()

    def _place(self) -> None:
        if self._view is None:
            return
        try:
            viewport = self._view.viewport().geometry()
        except RuntimeError:
            return
        self.resize(self.sizeHint().width(), self.sizeHint().height())
        # Top-right: the bottom-right of the viewport carries the minimap
        # and, during runs, the state-colour legend, and the legend can
        # wrap across the full width on a narrow canvas.
        self.move(viewport.left() + viewport.width() - self.width() - 10,
                  viewport.top() + 10)

    # -- appearance -------------------------------------------------------

    def _restyle(self, _dark: bool | None = None) -> None:
        """Follow the theme (icon colour and the scaled caption font)."""
        token = "text" if self._canvas else "status_text"
        self.setIcon(icons.zoom_icon(active_colour()[token]))
        # Measure the reserved cell with the base sizeHint, so the icon,
        # menu indicator and padding are whatever this style/font uses
        # rather than a hard-coded guess.
        text = self.text()
        self.setText(self._SAMPLE)
        self._reserved = super().sizeHint().width()
        self.setText(text)
        self._fit_width()

    def sizeHint(self) -> QSize:
        """The cell the chip reserves, not just its current text.

        The status bar's fit code measures permanent widgets with
        `sizeHint()`; a plain QToolButton reports the text it happens to
        have, so a chip pinned to a wider reserved cell looked narrower
        than it is and the bar squeezed the readouts instead of hiding
        them."""
        hint = super().sizeHint()
        return QSize(max(hint.width(), getattr(self, "_reserved", 0)),
                     hint.height())

    def _fit_width(self) -> None:
        # `sizeHint` includes the icon and menu indicator; the reserve
        # covers a four-digit value in the current font. A longer value
        # (10000% and up) is allowed to grow the chip instead of being
        # clipped.
        width = max(self._reserved, self.sizeHint().width())
        if width != self.width():
            self.setFixedWidth(width)
            if self._view is not None:
                self._place()

    # -- content ----------------------------------------------------------

    def set_zoom(self, percent: int) -> None:
        """Show *percent* (the canvas zoom) and describe it."""
        percent = max(0, int(percent))
        text = f"{percent}%"
        if text != self.text():
            self.setText(text)
            self._fit_width()
        self._percent = percent
        self.setToolTip(i18n.tr(
            "Zoom %1% — click for Fit, Actual Size, Zoom In/Out, "
            "Selection or an exact percentage").replace("%1", str(percent)))
        self.setAccessibleName(
            i18n.tr("Zoom %1%").replace("%1", str(percent)))
        self.setAccessibleDescription(i18n.tr(
            "Current canvas zoom. Activate for the zoom controls."))

    def zoom_percent(self) -> int:
        """The percentage currently shown (the view's rounded value)."""
        return self._percent
