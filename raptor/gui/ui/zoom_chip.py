"""The canvas zoom level in the status bar.

The zoom was only visible in the View ribbon tab (and inside the Zoom
Percent dialog), so a wheel zoom or a Fit left no persistent reading on
screen. This chip keeps the current percentage beside the other view
state in the status bar -- units and cores -- and makes the value the
place its controls live: one click opens Fit, Actual Size, Zoom In/Out,
Zoom to Selection and the exact percentage dialog.

Sized so the bar does not shuffle as the number grows ("9%" to "100%" to
"1000%"); four digits are reserved. A five-digit zoom (only reachable
through the Zoom Percent dialog) grows the chip rather than being cut.
"""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import QToolButton

from raptor.gui.resources import icons
from raptor.gui.resources.design_tokens import ThemeManager, active_colour
from raptor.gui.ui.run_clock import tabular_figures


class ZoomChip(QToolButton):
    """A compact ``🔍 100%`` status-bar button with a zoom menu."""

    #: The widest ordinary reading. Reserving it keeps the readouts to
    #: the left from moving as the zoom crosses 99 -> 100 or 999 -> 1000.
    _SAMPLE = "9999%"

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("ZoomChip")
        self.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.setAutoRaise(True)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setIconSize(QSize(16, 16))
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        # A reserved cell keeps a change of digit count from moving the
        # menu arrow or the readouts to the left.
        tabular_figures(self)
        self._reserved = 0
        self._percent = 100
        self.setText("100%")
        self._restyle()
        ThemeManager.instance().on_changed(self._restyle)
        self.set_zoom(100)

    # -- appearance -------------------------------------------------------

    def _restyle(self, _dark: bool | None = None) -> None:
        """Follow the theme (icon colour and the scaled caption font)."""
        self.setIcon(icons.zoom_icon(active_colour()["status_text"]))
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
        return QSize(max(hint.width(), self._reserved), hint.height())

    def _fit_width(self) -> None:
        # `sizeHint` includes the icon and menu indicator; the reserve
        # covers a four-digit value in the current font. A longer value
        # (10000% and up) is allowed to grow the chip instead of being
        # clipped.
        width = max(self._reserved, self.sizeHint().width())
        if width != self.width():
            self.setFixedWidth(width)

    # -- content ----------------------------------------------------------

    def set_zoom(self, percent: int) -> None:
        """Show *percent* (the canvas zoom) and describe it."""
        percent = max(0, int(percent))
        text = f"{percent}%"
        if text != self.text():
            self.setText(text)
            self._fit_width()
        self._percent = percent
        self.setToolTip(
            f"Zoom {percent}% — click for Fit, Actual Size, Zoom In/Out, "
            "Selection or an exact percentage")
        self.setAccessibleName(f"Zoom {percent}%")
        self.setAccessibleDescription(
            "Current canvas zoom. Activate for the zoom controls.")

    def zoom_percent(self) -> int:
        """The percentage currently shown (the view's rounded value)."""
        return self._percent
