"""The status bar's run clock: where a running batch stands, in fixed fields.

A run used to report itself as one sentence, re-set many times a second
("Running (1 core) — run 9 of 10, t = 1234.500 · Approximately 4 minutes
left"). Every number sat after variable-length text and grew or shrank
with its digit count, so the time and everything after it slid left and
right as the run went on.

Here each number has its own field: a fixed caption, then the value
right-aligned in a cell sized for the largest value it can show this run
(the run length for the time, the run count for the run position), drawn
with tabular figures so every digit is the same width. The numbers come
first and keep their place from the bar's left edge; the run mode and
the estimate (in its short form, "≈ 4 min left") follow in fixed cells
too, their full words in their tooltips.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QFontMetrics
from PySide6.QtWidgets import QHBoxLayout, QLabel, QSizePolicy, QWidget

from raptor.gui import i18n

#: Text colour on the status bar, which is dark navy in both themes.
_ON_BAR = "#EAF2FB"
#: Captions are quieter than the values beside them.
_CAPTION = "#A9BCD0"
_DIGITS = "0123456789"


def tabular_figures(widget: QWidget) -> None:
    """Give *widget* tabular figures (every digit the same width), so a
    changing number does not change width. Uses the font's ``tnum``
    feature where Qt offers it (6.7+); fonts that already have tabular
    digits (Segoe UI, Noto Sans) are unchanged by it."""
    font = QFont(widget.font())
    if hasattr(font, "setFeature") and hasattr(QFont, "Tag"):
        font.setFeature(QFont.Tag("tnum"), 1)
        widget.setFont(font)


def widest_width(fm: QFontMetrics, sample: str) -> int:
    """Width of *sample* with every digit drawn as the font's widest digit:
    the room a number of that shape needs, whatever its digits are, even
    in a font without tabular figures."""
    digit = max(fm.horizontalAdvance(d) for d in _DIGITS)
    return sum(digit if ch in _DIGITS else fm.horizontalAdvance(ch)
               for ch in sample)


class _ElidedLabel(QLabel):
    """A label that ends in "…" when its text does not fit, instead of
    being cut mid-word; the full text is its tooltip."""

    def __init__(self) -> None:
        super().__init__()
        self._full = ""
        self._tip = ""
        self.setSizePolicy(QSizePolicy.Policy.Ignored,
                           QSizePolicy.Policy.Preferred)

    def set_full_text(self, text: str, tip: str | None = None) -> None:
        """Show *text* (elided if need be); *tip*, default *text*, is the
        tooltip and accessible description."""
        self._full = text
        self._tip = text if tip is None else tip
        self.setToolTip(self._tip)
        self.setAccessibleDescription(self._tip)
        self._elide()

    def full_text(self) -> str:
        return self._full

    def tip_text(self) -> str:
        return self._tip

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt override
        super().resizeEvent(event)
        self._elide()

    def _elide(self) -> None:
        shown = self.fontMetrics().elidedText(
            self._full, Qt.TextElideMode.ElideRight, max(0, self.width()))
        if shown != self.text():
            super().setText(shown)


class RunClock(QWidget):
    """Run position, simulated time, run mode and estimate, in fixed fields.

    Lives at the left of the status bar (a normal, non-permanent widget):
    a temporary message covers it while it shows, and the run's writers
    clear the message when they update the clock."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("run_clock")
        self.setSizePolicy(QSizePolicy.Policy.Expanding,
                           QSizePolicy.Policy.Preferred)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)

        def label(caption: bool = False, align_right: bool = False) -> QLabel:
            lbl = QLabel("")
            colour = _CAPTION if caption else _ON_BAR
            # Scoped rule: an unscoped colour would leak into the tooltip.
            lbl.setStyleSheet(f"QLabel {{ color: {colour}; padding: 0; }}")
            if not caption:
                font = QFont(lbl.font())
                font.setWeight(QFont.Weight.DemiBold)
                lbl.setFont(font)
                tabular_figures(lbl)
            if align_right:
                lbl.setAlignment(Qt.AlignmentFlag.AlignRight
                                 | Qt.AlignmentFlag.AlignVCenter)
            row.addWidget(lbl)
            return lbl

        self._run_caption = label(caption=True)
        row.addSpacing(4)
        self._run = label(align_right=True)
        self._run_after = label(caption=True)
        # Its gap belongs to it: hidden (the usual case) it takes no room.
        self._run_after.setContentsMargins(4, 0, 0, 0)
        row.addSpacing(6)
        self._time_caption = label(caption=True)
        self._time_caption.setText("t =")
        row.addSpacing(4)
        self._time = label(align_right=True)
        row.addSpacing(6)
        # A fixed cell, sized for "Running (88 cores)": a mode change never
        # moves the estimate, and a longer mode ("Paused (2 of 8 cores)")
        # ends in "…" with the full words in its tooltip rather than
        # crowding the readouts on a 1280 px window. It is also the one
        # cell that gives way when the bar is short of room (`fit`).
        self._mode = _ElidedLabel()
        self._mode.setStyleSheet(f"QLabel {{ color: {_CAPTION}; padding: 0; }}")
        self._mode_natural = widest_width(self._mode.fontMetrics(),
                                          "Running (88 cores)")
        self._mode.setFixedWidth(self._mode_natural)
        self._mode.setSizePolicy(QSizePolicy.Policy.Fixed,
                                 QSizePolicy.Policy.Preferred)
        row.addWidget(self._mode)
        row.addSpacing(6)
        self._eta = _ElidedLabel()
        self._eta.setStyleSheet(f"QLabel {{ color: {_ON_BAR}; padding: 0; }}")
        tabular_figures(self._eta)
        # Sized for the longest short form ("≈ 9 h 54 min left"), so the
        # estimate is never cut short; the full sentence is its tooltip.
        from raptor.gui.ui.run_eta import short_samples
        self._eta.setFixedWidth(max(
            widest_width(self._eta.fontMetrics(), sample)
            for sample in short_samples()))
        self._eta.setSizePolicy(QSizePolicy.Policy.Fixed,
                                QSizePolicy.Policy.Preferred)
        row.addWidget(self._eta)
        row.addStretch(1)
        self._time_room = 0
        self._total = -1
        self.hide()

    def fit(self, room: int) -> None:
        """Make the clock at most *room* pixels wide by narrowing the run
        mode's cell (it ends in "…"; its tooltip has the words). The
        numbers and the estimate keep their cells: they are what the
        clock is for. Changes only with the room, never per tick."""
        layout = self.layout()
        if layout is None:
            return
        others = layout.minimumSize().width() - self._mode.width()
        width = max(0, min(self._mode_natural, int(room) - others))
        if width != self._mode.width():
            self._mode.setFixedWidth(width)
            self._mode.setVisible(width > 0)

    def reset(self) -> None:
        """A new batch: forget the widths the previous one grew to."""
        self._time_room = 0
        self._total = -1

    def show_run(self, mode: str, current: int, total: int, *,
                 complete: bool = False, t: float | None = None,
                 horizon: float | None = None, eta: str = "",
                 eta_short: str | None = None) -> None:
        """Update the fields.

        *current* of *total*: the run in progress ("Run 3 of 10"), or with
        *complete* the runs finished ("3 of 10 runs complete"). *t* is the
        simulated time (None hides the time field); *horizon* the run
        length, which sizes the time field before the run gets there.
        """
        total = max(int(total), 0)
        if total != self._total:
            self._total = total
            sample = f"{total:,} of {total:,}"
            self._run.setFixedWidth(
                widest_width(self._run.fontMetrics(), sample) + 2)
        # Untranslated, like the run mode beside it: the catalogue has "Run"
        # only as the verb (Executar).
        self._run_caption.setText("" if complete else "Run")
        self._run_caption.setVisible(not complete)
        self._run.setText(f"{int(current):,} of {total:,}")
        self._run_after.setText(
            "" if not complete else i18n.tr("run complete") if total == 1
            else i18n.tr("runs complete"))
        self._run_after.setVisible(complete)
        timed = t is not None
        self._time_caption.setVisible(timed)
        self._time.setVisible(timed)
        if t is not None:
            value = f"{float(t):.3f}"
            # Sized for the run length; grows (never shrinks, within a
            # batch) if the time passes it, e.g. a cycle-count stop.
            room = widest_width(self._time.fontMetrics(), value)
            if horizon:
                room = max(room, widest_width(self._time.fontMetrics(),
                                              f"{float(horizon):.3f}"))
            if room > self._time_room:
                self._time_room = room
                self._time.setFixedWidth(room + 2)
            self._time.setText(value)
        self._mode.set_full_text(mode)
        # The cell shows the short form; the sentence is its tooltip and
        # accessible description.
        self._eta.set_full_text(eta_short or eta or "", tip=eta or "")
        self.show()

    def text(self) -> str:
        """The clock as one plain line, with the full estimate sentence
        (tests, accessibility)."""
        if self._run_after.isVisibleTo(self):
            parts = [f"{self._run.text()} {self._run_after.text()}"]
        else:
            parts = [f"{self._run_caption.text()} {self._run.text()}"]
        if self._time.isVisibleTo(self):
            parts.append(f"t = {self._time.text()}")
        parts.append(self._mode.full_text())
        if self._eta.tip_text():
            parts.append(self._eta.tip_text())
        return " · ".join(p for p in parts if p)

    def time_field(self) -> QLabel:
        """The simulated-time value cell (its geometry is the contract)."""
        return self._time
