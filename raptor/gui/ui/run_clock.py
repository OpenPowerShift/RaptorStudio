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
first and keep their place from the bar's left edge; the run mode keeps
a reserved cell (so a short mode change does not move the estimate) but
grows to its full words when the bar has room, and only then elides
(with the full words in its tooltip). The estimate ("≈ 4 min left")
follows in a fixed cell, its full sentence in its tooltip.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QFontMetrics
from PySide6.QtWidgets import QHBoxLayout, QLabel, QSizePolicy, QWidget

from raptor.gui import i18n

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
    widest = max(_DIGITS, key=fm.horizontalAdvance)
    digit = fm.horizontalAdvance(widest)
    per_glyph = sum(digit if ch in _DIGITS else fm.horizontalAdvance(ch)
                    for ch in sample)
    # Measured whole as well: kerning and sub-pixel rounding can make a
    # string wider than the sum of its glyphs.
    whole = fm.horizontalAdvance(
        "".join(widest if ch in _DIGITS else ch for ch in sample))
    return max(per_glyph, whole)


class ElidedLabel(QLabel):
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
        fm = self.fontMetrics()
        # elidedText can shorten a text that exactly fits: check first.
        shown = (self._full if fm.horizontalAdvance(self._full) <= self.width()
                 else fm.elidedText(self._full, Qt.TextElideMode.ElideRight,
                                    max(0, self.width())))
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
            # The colours come from `QStatusBar QLabel` (and its
            # `statusMuted` variant) in the global stylesheet, so a theme
            # switch re-colours every field without touching this widget.
            if caption:
                lbl.setProperty("statusMuted", True)
            lbl.setStyleSheet("QLabel { padding: 0; }")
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

        # Gaps belong to the label before them, so a dropped caption
        # (`fit`) takes its gap with it.
        self._run_caption = label(caption=True)
        self._run_caption.setContentsMargins(0, 0, 4, 0)
        self._run = label(align_right=True)
        self._run_after = label(caption=True)
        # Its gap belongs to it: hidden (the usual case) it takes no room.
        self._run_after.setContentsMargins(4, 0, 0, 0)
        row.addSpacing(6)
        self._time_caption = label(caption=True)
        self._time_caption.setText("t =")
        self._time_caption.setContentsMargins(0, 0, 4, 0)
        self._time = label(align_right=True)
        row.addSpacing(6)
        # A reserved cell, sized for "Running (88 cores)": a mode change
        # within that width never moves the estimate. A longer mode
        # ("Paused (2 of 8 cores)", "Stopping (12 cores)") grows the cell
        # when the bar has the room; only a short bar ends it in "…" (the
        # full words stay in its tooltip) rather than crowding the
        # readouts. It is also the one cell that gives way first (`fit`).
        self._mode = ElidedLabel()
        self._mode.setProperty("statusMuted", True)
        self._mode.setStyleSheet("QLabel { padding: 0; }")
        # measured in `_size_cells`; the current words are at least the above
        self._mode_natural = self._mode_want = 0
        self._mode.setSizePolicy(QSizePolicy.Policy.Fixed,
                                 QSizePolicy.Policy.Preferred)
        row.addWidget(self._mode)
        row.addSpacing(6)            # `fit` closes it when the mode goes
        self._eta = ElidedLabel()
        self._eta.setStyleSheet("QLabel { padding: 0; }")
        tabular_figures(self._eta)
        self._eta.setSizePolicy(QSizePolicy.Policy.Fixed,
                                QSizePolicy.Policy.Preferred)
        row.addWidget(self._eta)
        row.addStretch(1)
        self._time_room, self._total = 0, -1
        self._eta_natural = 0
        self._timed = self._complete = False
        #: The captions ("Run", "t =") are dropped to make room (`fit`).
        self._compact = False
        self._cells_font = ""
        self.hide()

    def _size_cells(self) -> None:
        """Size the word cells for the font the labels really draw with.

        Measured on first use, after the style sheet has given the labels
        their font (the bar names its own font family): measured in the
        constructor they took the platform font's widths, and a wider
        style-sheet font then cut the estimate short."""
        for lbl in (self._run_caption, self._run, self._run_after,
                    self._time_caption, self._time, self._mode, self._eta):
            lbl.ensurePolished()
        key = self._eta.font().key() + self._mode.font().key()
        if key == self._cells_font:
            return
        self._cells_font = key
        # Sized for the longest short form ("≈ 9 h 54 min left"), so the
        # estimate is never cut short; the full sentence is its tooltip.
        from raptor.gui.ui.run_eta import short_samples
        self._eta_natural = max(
            widest_width(self._eta.fontMetrics(), sample)
            for sample in short_samples()) + 2
        self._mode_natural = widest_width(self._mode.fontMetrics(),
                                          "Running (88 cores)")
        self._mode_want = max(
            self._mode_natural,
            widest_width(self._mode.fontMetrics(), self._mode.full_text()))
        self._mode.setFixedWidth(self._mode_want)
        # The number cells are re-measured on their next value.
        self._total = -1
        self._time_room = 0

    def fit(self, room: int) -> bool:
        """Fit the clock into *room* pixels; False if even its minimum
        does not fit.

        What gives way, in order: the run mode's cell narrows (ending in
        "…", its words in the tooltip) and then goes; then the "Run" and
        "t =" captions go. The mode's cell is normally at least the width
        of its common sample, and grows to its full current words when
        *room* allows, so a longer mode is only cut when the bar is
        genuinely short. The numbers and the estimate keep their cells:
        they are what the clock is for. Changes only with the room or the
        kind of run, never with the values."""
        gap = 6
        fixed = self.minimum_width()
        captions = ((0 if self._complete
                     else self._run_caption.sizeHint().width())
                    + (self._time_caption.sizeHint().width() if self._timed
                       else 0))
        room = int(room)
        compact = room < fixed + captions
        spare = room - fixed - (0 if compact else captions) - gap
        # A sliver of a mode ("R…") says nothing: below a few letters, none.
        mode = (min(self._mode_want, spare)
                if spare >= 24 and not compact else 0)
        if mode != self._mode.width():
            self._mode.setFixedWidth(mode)
        self._mode.setVisible(mode > 0)
        layout = self.layout()
        if layout is not None:
            # The gap after the mode goes with it.
            item = layout.itemAt(layout.indexOf(self._mode) + 1)
            spacer = item.spacerItem() if item is not None else None
            if spacer is not None:
                spacer.changeSize(gap if mode else 0, 0)
                layout.invalidate()
        self._compact = compact
        self._apply_captions()
        return room >= fixed

    def mode_cut(self) -> bool:
        """True when the run-mode cell is narrower than its words."""
        return bool(self._mode.full_text()) and (
            not self._mode.isVisibleTo(self)
            or self._mode.width() < self._mode_want)

    def minimum_width(self) -> int:
        """The width of what never gives way: the numbers and the
        estimate, with no captions and no run mode."""
        gap = 6
        return (self._run.width()
                + (self._run_after.sizeHint().width() if self._complete
                   else 0)
                + gap
                + (self._time.width() + gap if self._timed else 0)
                + self._eta.width())

    def _apply_captions(self) -> None:
        self._run_caption.setVisible(not self._complete and not self._compact)
        self._time_caption.setVisible(self._timed and not self._compact)

    def reset(self) -> None:
        """A new batch: forget the widths the previous one grew to."""
        self._time_room = 0
        self._total = -1

    def show_run(self, mode: str, current: int, total: int, *,
                 complete: bool = False, t: float | None = None,
                 horizon: float | None = None, eta: str = "",
                 eta_short: str | None = None, estimates: bool = True,
                 mode_tip: str = "") -> None:
        """Update the fields.

        *current* of *total*: the run in progress ("Run 3 of 10"), or with
        *complete* the runs finished ("3 of 10 runs complete"). *t* is the
        simulated time (None hides the time field); *horizon* the run
        length, which sizes the time field before the run gets there. A run
        that never *estimates* its time left keeps no room for it.
        *mode_tip* follows the mode's words in its tooltip.
        """
        self._size_cells()
        total = max(int(total), 0)
        if total != self._total:
            self._total = total
            sample = i18n.tr("{current} of {total}").format(
                current=f"{total:,}", total=f"{total:,}")
            self._run.setFixedWidth(
                widest_width(self._run.fontMetrics(), sample) + 2)
        # The noun, not the ribbon verb: the Results context has it.
        self._run_caption.setText(i18n.tr("Run", "Results"))
        self._complete = complete
        self._run.setText(i18n.tr("{current} of {total}").format(
            current=f"{int(current):,}", total=f"{total:,}"))
        self._run_after.setText(
            "" if not complete else i18n.tr("run complete") if total == 1
            else i18n.tr("runs complete"))
        self._run_after.setVisible(complete)
        timed = t is not None
        self._timed = timed
        self._apply_captions()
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
        self._mode.set_full_text(
            mode, tip=f"{mode}\n{mode_tip}" if mode_tip else None)
        # The reserved cell covers the common sample; the current words
        # may need more, and get it whenever `fit` has the room.
        self._mode_want = max(
            self._mode_natural,
            widest_width(self._mode.fontMetrics(), mode))
        # The cell shows the short form; the sentence is its tooltip and
        # accessible description.
        self._eta.setFixedWidth(self._eta_natural if estimates else 0)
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
