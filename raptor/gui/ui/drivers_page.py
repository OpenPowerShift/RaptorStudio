"""The Drivers page: what causes the system's downtime.

Three pictures of one attribution (`raptor.api.insight.attribution`):

* a single bar splitting all downtime by cause;
* the elements that started the outages, largest first, each bar split by
  cause, with the sampling error of its share;
* the *outage anatomy*: every outage as a path from what started it to what
  kept the system down, drawn as an icicle whose heights are shares of
  downtime.

Painted with QPainter like the other plots: no plotting dependency.
"""
from __future__ import annotations

from collections import Counter
from typing import Any

from PySide6.QtCore import QEvent, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import (QLabel, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout,
                               QWidget)

from raptor.api import phase_scope, run_needs
from raptor.api.insight.anatomy import Cell, icicle
from raptor.api.insight.attribution import CAUSE_LABELS, CAUSES
from raptor.api.insight.drivers import (
    CARRIED_FLOOR, CARRIED_NOTES, NoAttribution, caption, scope_of, scoped, top)
from raptor.api.insight.periods import singular
from raptor.gui import i18n
from raptor.gui.resources.design_tokens import TYPE, active_colour, px
from raptor.gui.ui.chart_theme import cause_brush, cause_colour, has_pattern, is_dark
from raptor.gui.ui.preview_note import PreviewNote
from raptor.gui.widgets.side_nav import NavItem, SideNav

EMPTY_TEXT = ("See what causes the downtime: which elements start the outages, and "
              "whether the time goes on repair, waiting for spares, waiting for a crew "
              "or planned maintenance. These are worked out from the event log. "
              + run_needs.gui_hint("attribution"))
NO_OUTAGE_TEXT = "No system outage occurred in {runs:,} runs, so there is no downtime to explain."
NO_OUTAGE_CAPACITY_TEXT = ("The system never went Red in {runs:,} runs, but some demand was "
                          "still not delivered: the capacity loss is below.")
CANCELLED_TEXT = ("Working out the downtime drivers was cancelled. Open this tab "
                  "again to work them out from the event log this run recorded.")
#: The page's words for each kind of phase, where they say what a share is a
#: share of. All phases use the words in place.
SCOPE_TEXT = {
    phase_scope.MISSION: {
        "none": "The system was never down in the mission phases, in "
                "{runs:,} runs, so there is no downtime to explain.",
        "none_capacity": "The system was never down in the mission phases, in "
                         "{runs:,} runs, but some demand was still not "
                         "delivered: the capacity loss is below.",
        "causes": "All the downtime in the mission phases, by what the time "
                  "went on.",
        "starters": "Share of the downtime in the mission phases, in outages "
                    "each one started. The line is ± 2 standard errors.",
        "footer": "{runs} runs · down {time} {unit} a run in the mission "
                  "phases · outages started there: {outages} · error bars are "
                  "± 2 standard errors",
        "elsewhere": "it began in a non-mission phase",
    },
    phase_scope.NON_MISSION: {
        "none": "The system was never down in the non-mission phases, in "
                "{runs:,} runs, so there is no downtime to explain.",
        "none_capacity": "The system was never down in the non-mission phases, "
                         "in {runs:,} runs, but some demand was still not "
                         "delivered: the capacity loss is below.",
        "causes": "All the downtime in the non-mission phases, by what the "
                  "time went on.",
        "starters": "Share of the downtime in the non-mission phases, in "
                    "outages each one started. The line is ± 2 standard "
                    "errors.",
        "footer": "{runs} runs · down {time} {unit} a run in the non-mission "
                  "phases · outages started there: {outages} · error bars are "
                  "± 2 standard errors",
        "elsewhere": "it began in a mission phase",
    },
}
YEARS_ALL_PHASES = ("Downtime year by year covers all phases: choose All phases "
                    "to see it.")
TOP_ELEMENTS = 8
ROW_H = 22
#: the page's left and right margin, and the space above a section
MARGIN = 8.0
SECTION_GAP = 30.0
#: the outage picture: its most, and for each path side by side in it
ANATOMY_H = 260
ANATOMY_ROW_H = 56
ANATOMY_DEPTH = 4
YEARS_H = 150
CAPACITY_ROWS = 6
CAPACITY_SCATTER_SIZE = 240.0
#: how much wider than tall the scatter may be
CAPACITY_SCATTER_WIDE = 2.2
#: No band of downtime -> most, for the light and the dark theme. One hue in
#: even steps, since the bands are an order; slate, since every stronger hue
#: on this page is already a cause.
BAND_COLOURS = {False: ("#9FB0BF", "#758A9C", "#4C6274", "#1F3344"),
                True: ("#5F7689", "#879CAF", "#B3C3D1", "#E6EDF3")}
#: Where the share axis may end: a system that is rarely down needs a close-up.
SHARE_TOPS = (0.001, 0.002, 0.005, 0.01, 0.02, 0.05, 0.1, 0.2, 0.4, 0.6, 0.8, 1.0)
#: The year-by-year chart needs at least this many periods per run to say anything.
MIN_PERIODS = 2


def _cause(cause: str) -> str:
    """A cause inside a line of text, in the GUI language."""
    return i18n.tr(CAUSE_LABELS[cause].lower())


def _pct(x: float | None, digits: int = 3) -> str:
    if x is None:
        return ""
    text = f"{100 * x:.{digits}g}"
    return (f"{100 * x:.0f}" if "e" in text else text) + " %"


def _fill(p: QPainter, rect: QRectF, cause: str) -> None:
    p.fillRect(rect, cause_colour(cause))
    if has_pattern(cause) and rect.width() > 3 and rect.height() > 3:
        p.fillRect(rect, cause_brush(cause))


class DriversChart(QWidget):
    """The cause bar, the ranked elements and the outage anatomy."""

    element_clicked = Signal(str, int, str)       # kind, id, name
    #: The sections, or where they start, have changed.
    laid_out = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._height = 0
        self._tops: dict[str, float] = {}
        self._titles: dict[str, str] = {}
        self._attribution: dict[str, Any] | None = None
        self._rows: list[dict[str, Any]] = []
        self._cells: list[Cell] = []
        self._periods: dict[str, Any] | None = None
        #: the summary for the Charts page, from one whole year a run: the
        #: year charts said "needs a run at least one whole year long" to a
        #: one-year run (this page's own trend needs two)
        self._periods_any: dict[str, Any] | None = None
        #: the availability target, a fraction, and each period's share below it
        self._target: float | None = None
        self._missed: list[float] = []
        self._capacity: dict[str, Any] | None = None
        self._hit: list[tuple[QRectF, dict[str, Any]]] = []
        self._cell_hit: list[tuple[QRectF, Cell]] = []
        self._capacity_hit: list[tuple[QRectF, dict[str, Any]]] = []
        self._highlight: tuple[str, int] | None = None
        self._cause_hit: list[tuple[QRectF, str]] = []
        self._year_hit: list[tuple[QRectF, dict[str, Any]]] = []
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_attribution(self, attribution: dict[str, Any] | None) -> None:
        self._attribution = attribution
        self._rows = top(attribution, TOP_ELEMENTS) if attribution else []
        self._cells = (icicle(attribution.get("sequences") or [], ANATOMY_DEPTH, 0.004)
                       if attribution else [])
        self._capacity = (attribution or {}).get("capacity") or None
        if self._capacity and (self._capacity.get("elements") or []):
            downtime = {(e["kind"], e["id"]): e.get("dtci") or {}
                        for e in (attribution or {}).get("elements") or []}
            self._capacity = dict(self._capacity)
            self._capacity["elements"] = [
                {**row, "dtci": downtime.get((row["kind"], row["id"]),
                                             {"mean": 0.0, "sem": None})}
                for row in self._capacity["elements"]]
        else:
            self._capacity = None
        self._measure()

    def _words(self, key: str, whole: str) -> str:
        """The text for the phases on the page, translated."""
        words = SCOPE_TEXT.get(scope_of(self._attribution))
        return i18n.tr(words[key] if words else whole)

    def _downtime(self, text: str) -> str:
        """`text`, about "system downtime", for the phases on the page."""
        return phase_scope.reword(text, scope_of(self._attribution))

    def set_highlight(self, kind: str, element_id: int) -> None:
        """Mark one element row as selected on the canvas."""
        self._highlight = (kind, int(element_id))
        self.update()

    def set_periods(self, summary: dict[str, Any] | None) -> None:
        """The period-by-period (yearly) summary, or None to hide the chart."""
        usable = bool(summary and summary.get("downtime")
                      and summary.get("periods_per_run", 0) >= MIN_PERIODS)
        self._periods = summary if usable else None
        self._periods_any = (summary if summary and summary.get("periods_per_run", 0) >= 1
                             else None)
        self._count_missed()
        self._measure()

    def set_target(self, target: float | None) -> None:
        """The availability target, or None: each period shows who misses it."""
        self._target = target
        self._count_missed()
        self._measure()

    #: the period-by-period section is on the page
    _years_on = True

    def show_years(self, on: bool) -> None:
        """Leave the period-by-period section out, or put it back."""
        if on != self._years_on:
            self._years_on = on
            self._measure()

    def periods(self) -> dict[str, Any] | None:
        """The summary this page draws (two whole years a run or more)."""
        return self._periods

    def chart_periods(self) -> dict[str, Any] | None:
        """The year-by-year summary when a run holds at least one whole year."""
        return self._periods_any

    def rows(self) -> list[dict[str, Any]]:
        return list(self._rows)

    def cells(self) -> list[Cell]:
        return list(self._cells)

    @property
    def _line_h(self) -> int:
        """A line of text: taller at a larger interface scale."""
        return max(18, QFontMetrics(self.font()).height() + 1)

    @property
    def _row_h(self) -> int:
        return max(ROW_H, self._line_h + 4)

    def sizeHint(self):  # noqa: N802 - Qt name
        from PySide6.QtCore import QSize
        return QSize(640, self._height)

    def _measure(self) -> None:
        """Lay the page out at its width, to know its height and where each
        section starts: drawn with the page's own code, on nothing."""
        from PySide6.QtGui import QPixmap
        self._height = 0
        self._tops = {}
        if self._attribution:
            nowhere = QPixmap(1, 1)
            painter = QPainter(nowhere)
            painter.setFont(self.font())
            self._height = int(self._paint(painter))
            painter.end()
        self.setFixedHeight(self._height)
        self.update()
        self.laid_out.emit()

    def sections(self) -> list[tuple[str, str]]:
        """(key, title) of the sections drawn, top to bottom."""
        return [(key, self._titles[key]) for key in self._tops]

    def section_top(self, key: str) -> int:
        return int(self._tops.get(key, 0))

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt name
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width():
            self._measure()

    def changeEvent(self, event) -> None:  # noqa: N802 - Qt name
        super().changeEvent(event)
        if event.type() == QEvent.Type.FontChange:
            self._measure()

    # ---- painting --------------------------------------------------------
    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt name
        if not self._attribution:
            return
        p = QPainter(self)
        self._paint(p)
        p.end()

    def _paint(self, p: QPainter) -> float:
        """Draw every section; how far down the last one ends."""
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        self._hit, self._cell_hit, self._capacity_hit = [], [], []
        self._cause_hit, self._year_hit = [], []
        self._tops = {}
        self._x0, self._w = MARGIN, max(1.0, self.width() - 2 * MARGIN)
        colour = active_colour()
        self._text, self._muted = QColor(colour["text"]), QColor(colour["muted"])
        self._border, self._surface = QColor(colour["border"]), QColor(colour["surface"])
        self._fm = QFontMetrics(self.font())
        y = self._paint_causes(p, 4.0)
        y = self._paint_rows(p, y)
        if self._cells:
            y = self._paint_anatomy(p, y)
        if self._periods and self._years_on:
            y = self._paint_years(p, y)
        if self._capacity:
            y = self._paint_capacity(p, y)
        return y

    def _heading(self, p: QPainter, y: float, key: str, title: str,
                 says: str) -> float:
        """A section's title, and under it one line on how to read it."""
        if self._tops:
            y += SECTION_GAP
        self._tops[key] = y
        self._titles[key] = title
        big = QFont(self.font())
        big.setPixelSize(px(TYPE["body"] + 3))
        big.setWeight(QFont.Weight.DemiBold)
        p.setFont(big)
        p.setPen(self._text)
        height = QFontMetrics(big).height()
        left = Qt.AlignmentFlag.AlignLeft
        p.drawText(QRectF(self._x0, y, self._w, height), left, title)
        y += height + 2
        p.setFont(self.font())
        p.setPen(self._muted)
        wrap = left | Qt.TextFlag.TextWordWrap
        lines = self._fm.boundingRect(0, 0, int(self._w), 1000, int(wrap), says)
        p.drawText(QRectF(self._x0, y, self._w, lines.height()), int(wrap), says)
        return y + lines.height() + 10

    def _paint_causes(self, p: QPainter, y: float) -> float:
        """One bar: all downtime split by cause, with its legend."""
        x0, w = self._x0, self._w
        y = self._heading(p, y, "causes", i18n.tr("Where the downtime goes"),
                          self._words("causes", "All the system's downtime, "
                                      "by what the time went on."))
        causes = (self._attribution or {}).get("causes") or {}
        shown = [c for c in CAUSES if causes.get(c, 0.0) > 0]
        x = x0
        for cause in shown:
            rect = QRectF(x, y, w * causes[cause], 16)
            _fill(p, rect, cause)
            self._cause_hit.append((rect, cause))
            x += w * causes[cause]
        p.setPen(QPen(self._border))
        p.drawRect(QRectF(x0, y, w, 16))
        y += 22
        col_w = max(170.0, w / 3)
        per_row = max(1, int(w // col_w))
        for i, cause in enumerate(shown):
            lx = x0 + (i % per_row) * col_w
            ly = y + (i // per_row) * self._line_h
            _fill(p, QRectF(lx, ly + 3, 12, 12), cause)
            p.setPen(self._muted)
            p.drawText(QRectF(lx + 17, ly, col_w - 20, self._line_h), Qt.AlignmentFlag.AlignLeft,
                       f"{i18n.tr(CAUSE_LABELS[cause])} {_pct(causes[cause], 2)}")
        return y + self._line_h * (1 + (len(shown) - 1) // per_row if shown else 1)

    def _paint_rows(self, p: QPainter, y: float) -> float:
        """The elements that start the outages, each bar split by cause."""
        x0, w, fm = self._x0, self._w, self._fm
        y = self._heading(
            p, y, "starters", i18n.tr("What starts the outages"),
            self._words("starters", "Share of the system's downtime in outages "
                        "each one started. The line is ± 2 standard errors."))
        name_w = min(170.0, max((fm.horizontalAdvance(r["name"]) for r in self._rows),
                                default=60) + 10)
        texts = [_pct(r["dtci"]["mean"] or 0.0)
                 # ± 2 SE, as the whiskers and the footer say
                 + (f"  ± {_pct(2 * r['dtci']['sem'], 2)}" if r["dtci"]["sem"]
                    else "") for r in self._rows]
        value_w = max([110.0, *(fm.horizontalAdvance(t) + 14.0 for t in texts)])
        bar_w = max(40.0, w - name_w - value_w)
        # the scale takes in the error bars, or the longest bar's is cut off
        biggest = max(((r["dtci"]["mean"] or 0.0) + 2 * (r["dtci"]["sem"] or 0.0)
                       for r in self._rows), default=1.0) or 1.0
        centre = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        for row, text in zip(self._rows, texts, strict=True):
            share = row["dtci"]["mean"] or 0.0
            if self._highlight == (row.get("kind"), int(row.get("id", 0))):
                wash = QColor(active_colour()["accent"])
                wash.setAlpha(28)
                p.fillRect(QRectF(x0 - 4, y - 1, w + 8, self._row_h - 2), wash)
            self._hit.append((QRectF(x0, y, w, self._row_h), row))
            p.setPen(self._text)
            p.drawText(QRectF(x0, y, name_w - 6, self._row_h - 4), centre,
                       fm.elidedText(row["name"], Qt.TextElideMode.ElideRight, int(name_w - 6)))
            bx, full = x0 + name_w, bar_w * share / biggest
            for cause in CAUSES:
                part = row["causes"].get(cause, 0.0)
                if part > 0:
                    _fill(p, QRectF(bx, y + 3, full * part, self._row_h - 8), cause)
                    bx += full * part
            sem = row["dtci"]["sem"]
            if sem:
                p.setPen(QPen(self._text, 1))
                lo = int(x0 + name_w + bar_w * max(0.0, share - 2 * sem) / biggest)
                hi = int(x0 + name_w + bar_w * (share + 2 * sem) / biggest)
                mid = int(y + self._row_h / 2 - 1)
                p.drawLine(lo, mid, hi, mid)
                p.drawLine(lo, mid - 3, lo, mid + 3)
                p.drawLine(hi, mid - 3, hi, mid + 3)
            p.setPen(self._text)
            p.drawText(QRectF(x0 + name_w + bar_w + 6, y, value_w - 6, self._row_h - 4), centre,
                       text)
            y += self._row_h
        return y

    def _band_labels(self) -> list[str]:
        """What each downtime band is called, least first."""
        summary = self._periods or {}
        unit = i18n.translate_unit(str(summary.get("units") or ""))
        if summary.get("yearly"):
            return [i18n.tr("Under a day"), i18n.tr("1 to 7 days"),
                    i18n.tr("1 to 4 weeks"), i18n.tr("Over 4 weeks")]
        a, b, c = (f"{edge:,.4g}" for edge in summary["downtime"]["edges"])
        one = singular(unit) if a == "1" else unit          # "Under 1 mile"
        return [i18n.tr("Under {most} {unit}").format(most=a, unit=one),
                i18n.tr("{least} to {most} {unit}").format(least=a, most=b, unit=unit),
                i18n.tr("{least} to {most} {unit}").format(least=b, most=c, unit=unit),
                i18n.tr("Over {least} {unit}").format(least=c, unit=unit)]

    def period_name(self, index: int) -> str:
        """"Year 3", or "2,000 to 3,000 miles" when the run has no years."""
        summary = self._periods or {}
        if summary.get("yearly"):
            return i18n.tr("Year {number}").format(number=index)
        length = float(summary.get("length") or 1.0)
        return i18n.tr("{least} to {most} {unit}").format(
            least=f"{(index - 1) * length:,.6g}", most=f"{index * length:,.6g}",
            unit=i18n.translate_unit(str(summary.get("units") or "")))

    def missed(self) -> list[float]:
        """The share of runs below the target in each period; empty without one."""
        return list(self._missed)

    def _count_missed(self) -> None:
        summary, target = self._periods or {}, self._target
        self._missed = []
        if target is None or not summary.get("rows"):
            return
        below = [0] * len(self._bars())
        for row in summary["rows"]:
            if row["period"] <= len(below) and row["availability"] < target:
                below[row["period"] - 1] += 1
        self._missed = [n / row["n"] for n, row in zip(below, self._bars(), strict=True)]

    def _bars(self) -> list[dict[str, Any]]:
        """The periods drawn: those that at least a tenth of the runs reached
        (runs that stop on a count or a failure differ in length)."""
        rows = ((self._periods or {}).get("downtime") or {}).get("by_index") or []
        return [r for r in rows if r["n"] * 10 >= rows[0]["n"]]

    def _paint_years(self, p: QPainter, y: float) -> float:
        """One bar a period: the share of runs with that much downtime in it,
        the longest downtime at the bottom. What is left above a bar is the
        runs that had none."""
        from PySide6.QtCore import QPointF
        summary, bars = self._periods or {}, self._bars()
        x0, w = self._x0 + 52, self._w - 60
        if summary.get("yearly"):
            title = i18n.tr("Downtime year by year")
        else:
            title = i18n.tr("Downtime in each {length} {unit}").format(
                length=f"{summary['length']:,.6g}",
                unit=i18n.translate_unit(str(summary.get("units") or "")))
        y = self._heading(p, y, "periods", title, i18n.tr(
            "The share of runs with this much downtime. The space above a bar "
            "is the runs with none."))
        ramp = [QColor(c) for c in BAND_COLOURS[is_dark()]]
        accent = QColor(active_colour()["accent"])
        y = self._paint_year_key(p, y, ramp, accent)

        highest = max([1.0 - r["shares"][0] for r in bars] + self._missed)
        top = next((t for t in SHARE_TOPS if t >= highest), 1.0)
        slot = w / len(bars)
        bar_w = min(28.0, max(1.0, slot - 2.0))
        base = y + YEARS_H
        p.setPen(QPen(self._border))
        for share in (top, top / 2):
            p.drawLine(int(x0), int(base - YEARS_H * share / top),
                       int(x0 + w), int(base - YEARS_H * share / top))
        gap = 1.0 if bar_w > 4 else 0.0
        for i, row in enumerate(bars):
            left, floor = x0 + slot * i + (slot - bar_w) / 2, base
            for band in range(len(ramp) - 1, -1, -1):
                h = YEARS_H * row["shares"][band + 1] / top
                if h > 0:
                    p.fillRect(QRectF(left, floor - h, bar_w, max(0.6, h - gap)), ramp[band])
                    floor -= h
            self._year_hit.append((QRectF(x0 + slot * i, y, slot, YEARS_H), row))
        p.drawLine(int(x0), int(base), int(x0 + w), int(base))
        if self._missed:
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            dots = [QPointF(x0 + slot * (i + 0.5), base - YEARS_H * m / top)
                    for i, m in enumerate(self._missed)]
            p.setPen(QPen(accent, 2))
            p.drawPolyline(dots)
            p.setPen(QPen(self._surface, 1.5))
            p.setBrush(accent)
            for dot in dots if slot >= 10 else ():
                p.drawEllipse(dot, 4, 4)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        p.setPen(self._muted)
        right = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        for share in (top, top / 2, 0.0):
            p.drawText(QRectF(self._x0, base - YEARS_H * share / top - 8, 46, 16),
                       right, _pct(share, 3))
        self._paint_period_ticks(p, x0, base + 3, slot, len(bars))
        return base + self._line_h + 2

    def _paint_period_ticks(self, p: QPainter, x0: float, y: float,
                            slot: float, count: int) -> None:
        """Year numbers under the bars, or how far into the run each ends."""
        summary = self._periods or {}
        yearly, length = summary.get("yearly"), float(summary.get("length") or 1.0)

        def text(i: int) -> str:
            return str(i) if yearly else f"{i * length:,.6g}"

        need = self._fm.horizontalAdvance(text(count)) + 12
        step = next(s for s in (1, 2, 5, 10, 20, 50, 100, 200, 500, 1000, count)
                    if s * slot >= need or s >= count)
        centre = Qt.AlignmentFlag.AlignHCenter
        for i in range(step, count + 1, step):
            # a length is reached at the bar's right edge; a year is the bar
            at = x0 + slot * (i - (0.5 if yearly else 0.0))
            at = min(at, self._x0 + self._w - need / 2 + 6)     # not cut off
            p.drawText(QRectF(at - need / 2, y, need, self._line_h), centre, text(i))
        name = (i18n.tr("Year") if yearly
                else i18n.translate_unit(str(summary.get("units") or "")))
        p.drawText(QRectF(self._x0, y, 46, self._line_h), Qt.AlignmentFlag.AlignRight,
                   self._fm.elidedText(name, Qt.TextElideMode.ElideRight, 46))

    def _key_entries(self) -> list[str]:
        labels = self._band_labels()
        if self._missed:
            labels.append(i18n.tr("Below the {target} target").format(
                target=_pct(self._target, 5)))
        return labels

    def _paint_year_key(self, p: QPainter, y: float, ramp: list[QColor],
                        accent: QColor) -> float:
        x = self._x0
        for i, label in enumerate(self._key_entries()):
            width = 17 + self._fm.horizontalAdvance(label) + 16
            if x > self._x0 and x + width > self._x0 + self._w:
                x, y = self._x0, y + self._line_h
            if i < len(ramp):
                p.fillRect(QRectF(x, y + 3, 12, 12), ramp[i])
            else:
                p.fillRect(QRectF(x, y + 8, 12, 2), accent)
            p.setPen(self._muted)
            p.drawText(QRectF(x + 17, y, width, self._line_h), Qt.AlignmentFlag.AlignLeft, label)
            x += width
        return y + self._line_h + 8

    def period_tip(self, row: dict[str, Any]) -> str:
        """Every number behind one bar."""
        lines = [i18n.tr("{period}: {runs} runs").format(
            period=self.period_name(row["index"]), runs=f"{row['n']:,}"),
            i18n.tr("No downtime") + f": {_pct(row['shares'][0])}"]
        lines += [f"{label}: {_pct(share)}" for label, share
                  in zip(self._band_labels(), row["shares"][1:], strict=True)]
        if row["index"] <= len(self._missed):
            lines.append(f"{self._key_entries()[-1]}: {_pct(self._missed[row['index'] - 1])}")
        return "\n".join(lines)

    def _paint_capacity(self, p: QPainter, y: float) -> float:
        """Who loses the *energy* (issue #256): a Pareto, then share of
        downtime against share of lost capacity, with the same-share diagonal."""
        capacity = self._capacity or {}
        rule = str(capacity.get("rule") or "")
        rows = list(capacity.get("elements") or [])[:CAPACITY_ROWS]
        # the rule name read as "(split by proportional)"
        how = {
            "proportional": i18n.tr(
                "shared in proportion among the failed elements"),
            "marginal": i18n.tr("each element's own effect"),
            "first_failed": i18n.tr(
                "all to the first element to fail")}.get(rule, "")
        y = self._heading(
            p, y, "capacity", i18n.tr("Lost capacity"),
            i18n.tr("Which elements cost the most flow, not just the most "
                    "uptime.")
            + (" " + i18n.tr("Loss is {how}.").format(how=how) if how else ""))
        via = any((row.get("through_dependents") or {}).get("mean") for row in rows)
        x = self._x0
        p.setPen(self._muted)
        for label, key in ((i18n.tr("share of the lost flow"), "accent"),
                           (i18n.tr("some of it lost through blocks that "
                                    "depend on it"), "warn")):
            if key == "warn" and not via:
                continue
            p.fillRect(QRectF(x, y + 3, 12, 12), QColor(active_colour()[key]))
            p.drawText(QRectF(x + 17, y, self._w, self._line_h), Qt.AlignmentFlag.AlignLeft, label)
            x += 17 + self._fm.horizontalAdvance(label) + 18
        y = self._paint_capacity_rows(p, y + self._line_h + 6, rows)
        return self._paint_capacity_scatter(p, y, capacity, rows)

    def _paint_capacity_rows(self, p: QPainter, y: float,
                             rows: list[dict[str, Any]]) -> float:
        x0, w, fm = self._x0, self._w, self._fm
        biggest = max((row["share"]["mean"] or 0.0 for row in rows), default=1.0) or 1.0
        name_w = min(170.0, max((fm.horizontalAdvance(row["name"]) for row in rows),
                                default=60) + 10)
        value_w, centre = 120.0, (Qt.AlignmentFlag.AlignLeft
                                  | Qt.AlignmentFlag.AlignVCenter)
        bar_w = max(40.0, w - name_w - value_w)
        for row in rows:
            share = row["share"]["mean"] or 0.0
            self._capacity_hit.append((QRectF(x0, y, w, self._row_h), row))
            p.setPen(self._text)
            p.drawText(QRectF(x0, y, name_w - 6, self._row_h - 4), centre,
                       fm.elidedText(row["name"], Qt.TextElideMode.ElideRight, int(name_w - 6)))
            colour = QColor(active_colour()["accent"])
            if (row.get("through_dependents") or {}).get("mean"):
                colour = QColor(active_colour()["warn"])
            p.fillRect(QRectF(x0 + name_w, y + 3, bar_w * share / biggest,
                              self._row_h - 8), colour)
            p.setPen(self._text)
            p.drawText(QRectF(x0 + name_w + bar_w + 6, y, value_w - 6, self._row_h - 4),
                       centre, _pct(share, 3))
            y += self._row_h
        return y

    def _paint_capacity_scatter(self, p: QPainter, y: float,
                                capacity: dict[str, Any],
                                rows: list[dict[str, Any]]) -> float:
        from PySide6.QtCore import QPointF

        x0, w = self._x0, self._w
        note = i18n.tr(
            "On the dashed line the two shares are the same. Above it, an "
            "element costs more flow than its downtime suggests; below it, "
            "less.")
        if capacity.get("notes"):
            note = str(capacity["notes"][0])
        y = self._heading(p, y, "scatter",
                          i18n.tr("Downtime against lost capacity"), note)
        left, size = x0 + 60.0, min(CAPACITY_SCATTER_SIZE, max(60.0, w - 90.0))
        wide = max(size, min(size * CAPACITY_SCATTER_WIDE, w - 190.0))
        top = y + 8
        p.setPen(QPen(self._border))
        p.drawLine(int(left), int(top + size), int(left + wide), int(top + size))
        p.drawLine(int(left), int(top), int(left), int(top + size))
        p.setPen(QPen(self._border, 1, Qt.PenStyle.DashLine))
        p.drawLine(int(left), int(top + size), int(left + wide), int(top))
        p.setPen(self._muted)
        p.drawText(QRectF(left, top + size + 4, wide, 18),
                   Qt.AlignmentFlag.AlignCenter,
                   i18n.tr("share of downtime →"))
        p.save()
        p.translate(left - 38, top + size)
        p.rotate(-90)
        p.drawText(QRectF(0, -16, size, 16), Qt.AlignmentFlag.AlignCenter,
                   i18n.tr("share of lost capacity →"))
        p.restore()
        small = QFont(self.font())
        small.setPointSizeF(max(7.0, self.font().pointSizeF() - 1.5))
        p.setFont(small)
        # one scale for both axes, so the diagonal really is "same share"
        biggest = max([row["share"]["mean"] or 0.0 for row in rows]
                      + [row["dtci"]["mean"] or 0.0 for row in rows] + [0.0]) or 1.0
        p.setPen(self._muted)
        p.drawText(QRectF(left - 50, top - 8, 46, 16),
                   Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                   _pct(biggest, 2))
        p.drawText(QRectF(left + wide - 60, top + size + 4, 60, 18),
                   Qt.AlignmentFlag.AlignRight, _pct(biggest, 2))
        p.drawText(QRectF(left - 50, top + size - 8, 46, 16),
                   Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, "0")
        points = []
        for row in rows:
            time = row["dtci"]["mean"] or 0.0
            lost = row["share"]["mean"] or 0.0
            if time <= 0 or lost <= 0:
                continue
            at = left + wide * min(1.0, time / biggest)
            py = top + size * (1.0 - min(1.0, lost / biggest))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(active_colour()["accent"]))
            p.drawEllipse(QPointF(at, py), 4.0, 4.0)
            points.append((abs(lost - time), at, py, row["name"]))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setFont(self.font())
        p.setPen(self._text)
        self._paint_names(p, points, top, size)
        return top + size + 28

    def _paint_names(self, p: QPainter, points: list[tuple[float, float, float, str]],
                     top: float, size: float) -> None:
        """The three elements furthest from the diagonal, named beside their
        dots, or on the nearest free line above or below."""
        taken: list[QRectF] = []
        for _off, at, py, name in sorted(points, reverse=True)[:3]:
            box = QRectF(at + 8, py - 9, 120, 18)
            for step in (0, -1, 1, -2, 2):
                spot = box.translated(0, 16.0 * step)
                if (top - 9 <= spot.top() and spot.bottom() <= top + size + 2
                        and not any(spot.adjusted(0, 3, 0, -3).intersects(other)
                                    for other in taken)):
                    box = spot
                    break
            taken.append(box.adjusted(0, 3, 0, -3))
            p.drawText(box, Qt.AlignmentFlag.AlignLeft,
                       self._fm.elidedText(name, Qt.TextElideMode.ElideRight, 116))

    def _paint_anatomy(self, p: QPainter, y: float) -> float:
        """Every outage as a path: started by, then, then."""
        x0, w, fm = self._x0, self._w, self._fm
        says = i18n.tr("Left to right: what started an outage, then what kept "
                       "the system down. Height is the share of downtime.")
        found = (self._attribution or {}).get("phase_scope") or {}
        carried = float(found.get("carried_share") or 0.0)
        if carried >= CARRIED_FLOOR:
            other = ("non-mission" if found["scope"] == phase_scope.MISSION
                     else "mission")
            says += i18n.sentence_gap() + i18n.tr(
                CARRIED_NOTES["paths", other]).replace("%1", _pct(carried))
        y = self._heading(p, y, "anatomy", i18n.tr("How the outages unfold"),
                          says)
        # As tall as its paths need: two of them filled a third of a page.
        paths = Counter(c.depth for c in self._cells)
        tall = min(ANATOMY_H, ANATOMY_ROW_H * max(paths.values()))
        col = w / (max(c.depth for c in self._cells) + 1)
        centre = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        for cell in self._cells:
            rect = QRectF(x0 + cell.depth * col, y + cell.top * tall,
                          col - 3, max(1.0, cell.height * tall - 1))
            _fill(p, rect, cell.cause)
            self._cell_hit.append((rect, cell))
            if rect.height() < 15:
                continue
            label = (f"{cell.element} · {_cause(cell.cause)} · "
                     f"{_pct(cell.height, 2)}")
            plate = QRectF(rect.x() + 3, rect.y() + 1,
                           min(rect.width() - 6, fm.horizontalAdvance(label) + 8), 15)
            p.fillRect(plate, self._surface)
            p.setPen(self._text)
            p.drawText(plate.adjusted(4, 0, 0, 0), centre,
                       fm.elidedText(label, Qt.TextElideMode.ElideRight, int(plate.width() - 6)))
        return y + tall

    # ---- interaction -----------------------------------------------------
    def mouseMoveEvent(self, event) -> None:  # noqa: N802, C901 - Qt name
        pos = event.position()
        for rect, row in self._hit:
            if rect.contains(pos):
                parts = ", ".join(f"{_cause(c)} {_pct(v, 2)}"
                                  for c, v in sorted(row["causes"].items(), key=lambda kv: -kv[1]))
                self.setToolTip(
                    f"{row['name']}\n{self._downtime('Share of system downtime')}: "
                    f"{_pct(row['dtci']['mean'])}\n"
                    f"Share of outages started: {_pct(row['deci']['mean'])}\n"
                    f"Share of failures that failed the system: {_pct(row['fci']['mean'])}\n"
                    f"Its outages: {parts}\nClick to select it on the diagram")
                return
        for rect, cell in self._cell_hit:
            if rect.contains(pos):
                scope = scope_of(self._attribution)
                # one going when these phases began is not counted in them
                count = (f"{cell.outages:,} outages"
                         if cell.outages or scope == phase_scope.ALL
                         else SCOPE_TEXT[scope]["elsewhere"])
                self.setToolTip(
                    f"{cell.element}: {_cause(cell.cause)}\n"
                    f"{_pct(cell.height)} of downtime passes through this step "
                    f"({count})")
                return
        for rect, cause in self._cause_hit:
            if rect.contains(pos):
                share = ((self._attribution or {}).get("causes") or {}).get(
                    cause, 0.0)
                self.setToolTip(f"{CAUSE_LABELS[cause]}: "
                                f"{_pct(share, 2)} {self._downtime('of system downtime')}")
                return
        for rect, row in self._year_hit:
            if rect.contains(pos):
                self.setToolTip(self.period_tip(row))
                return
        for rect, row in self._capacity_hit:
            if rect.contains(pos):
                lost = row["lost_energy"]["mean"] or 0.0
                through = (row.get("through_dependents") or {}).get("mean") or 0.0
                self.setToolTip(
                    f"{row['name']}\nShare of lost capacity: "
                    f"{_pct(row['share']['mean'])}\nLost energy: {lost:,.4g} "
                    f"(flow x time)\n"
                    + (f"Of which through dependants: {through:,.4g}\n" if through else "")
                    + f"Share of downtime: {_pct(row['dtci']['mean'])}\n"
                    f"Click to select it on the diagram")
                return
        self.setToolTip("")

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt name
        pos = event.position()
        for rect, row in self._hit:
            if rect.contains(pos):
                self.element_clicked.emit(row["kind"], int(row["id"]), row["name"])
                return
        for rect, row in self._capacity_hit:
            if rect.contains(pos):
                self.element_clicked.emit(row["kind"], int(row["id"]), row["name"])
                return


class DriversPage(QWidget):
    """The Results dock's Drivers tab."""

    element_clicked = Signal(str, int, str)
    #: "Turn on Detailed event log and run": the run_needs keys to switch on
    enable_requested = Signal(list)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        #: while a batch runs: how many runs this is from, and what comes next
        self.preview_note = PreviewNote()
        lay.addWidget(self.preview_note)
        self.caption = QLabel(EMPTY_TEXT)
        self.caption.setWordWrap(True)
        self.caption.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(self.caption)
        self.turn_on = QPushButton(run_needs.button_text("attribution"))
        self.turn_on.clicked.connect(lambda: self.enable_requested.emit(["attribution"]))
        lay.addWidget(self.turn_on, 0, Qt.AlignmentFlag.AlignLeft)
        self.years = QLabel("")
        self.years.setWordWrap(True)
        self.years.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.years.setObjectName("SectionNote")
        self.years.hide()
        lay.addWidget(self.years)
        self.chart = DriversChart()
        self.chart.element_clicked.connect(self.element_clicked)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setWidget(self.chart)
        self._scroll = scroll
        self.nav = SideNav(scroll, i18n.tr("Drivers"))
        self.nav.chosen.connect(self._show_section)
        self._jumping = False
        scroll.verticalScrollBar().valueChanged.connect(self._sync_nav)
        self.chart.laid_out.connect(self._list_sections)
        lay.addSpacing(4)
        lay.addWidget(self.nav, 1)
        self.footer = QLabel("")
        self.footer.setObjectName("SectionNote")
        lay.addWidget(self.footer)
        self._running = False
        self._attribution_on = False
        self._phase_scope = phase_scope.ALL
        #: the year-by-year sentence, hidden while some phases are left out
        self._years_text = ""
        self.set_attribution(None)

    def _list_sections(self) -> None:
        self.nav.set_items([NavItem(key, title)
                            for key, title in self.chart.sections()])
        self._sync_nav()

    def _show_section(self, key: str) -> None:
        self._jumping = True            # the last section cannot reach the top
        self._scroll.verticalScrollBar().setValue(self.chart.section_top(key))
        self._jumping = False
        self.nav.set_current(key)

    def _sync_nav(self, _value: int = 0) -> None:
        """Mark the section at the top of the view."""
        if self._jumping:
            return
        at = self._scroll.verticalScrollBar().value() + SECTION_GAP
        here = [key for key, _title in self.chart.sections()
                if self.chart.section_top(key) <= at]
        if here:
            self.nav.set_current(here[-1])

    def set_running(self, running: bool, attribution_on: bool = False) -> None:
        """A batch is in flight: no attribution yet is not a missing option.

        Without this the page showed its "Turn on Detailed event log and
        run" button from the moment a re-run cleared the old results until
        the new attribution landed, even though the log was already on.
        """
        self._running = bool(running)
        self._attribution_on = bool(attribution_on)
        self.set_attribution(self._attribution)

    def set_phase_scope(self, scope: str) -> None:
        """Explain the downtime of all phases, or of the mission or the
        non-mission phases alone (the Results dock's Phases control)."""
        if scope == self._phase_scope:
            return
        self._phase_scope = scope
        unavailable = (self.caption.text() if self._attribution is None else "")
        offered = self.turn_on.isVisibleTo(self)
        self.set_attribution(self._attribution)
        if unavailable:                 # why there is nothing has not changed
            self.caption.setText(unavailable)
            self.turn_on.setVisible(offered)
        self._show_years()

    def set_attribution(self, attribution: dict[str, Any] | None) -> None:
        self._attribution = attribution
        reason = ""
        if attribution is not None:
            try:
                attribution = scoped(attribution, self._phase_scope)
            except (ValueError, NoAttribution) as exc:
                attribution, reason = None, str(exc)
        self._show_attribution(attribution)
        if reason:
            self.turn_on.hide()
            self.caption.setText(i18n.translate_source(
                f"{reason[:1].upper()}{reason[1:]}."))

    def _show_attribution(self, attribution: dict[str, Any] | None) -> None:
        words = SCOPE_TEXT.get(scope_of(attribution), {})
        has_outages = bool(attribution and top(attribution, 1))
        has_capacity = bool(attribution and (attribution.get("capacity") or {}).get("elements"))
        # A run in progress with the log on is not a reason to offer to
        # switch the log on: say it is filling in instead. With the log off
        # the option is genuinely missing, but starting another run is not
        # possible while this one is in flight either.
        waiting = (attribution is None and self._running
                   and self._attribution_on)
        self.turn_on.setVisible(attribution is None and not self._running)
        if attribution is None:
            self.caption.setText(
                i18n.tr("The batch is still running: the downtime drivers "
                        "are worked out as each run finishes and fill in "
                        "here during the run.")
                if waiting else EMPTY_TEXT)
        elif not has_outages and not has_capacity:
            self.caption.setText(i18n.translate_source(
                words.get("none", NO_OUTAGE_TEXT)).format(runs=attribution["runs"]))
        elif not has_outages:
            self.caption.setText(i18n.translate_source(
                words.get("none_capacity", NO_OUTAGE_CAPACITY_TEXT)).format(runs=attribution["runs"]))
        else:
            self.caption.setText(caption(attribution))
        self.chart.set_attribution(attribution if (has_outages or has_capacity) else None)
        self.chart.setVisible(has_outages or has_capacity)
        if has_outages and attribution is not None:
            units = attribution.get("units") or ""
            system = attribution["system"]
            self.footer.setText(i18n.tr(words.get(
                "footer", "{runs} runs · system down {time} {unit} a run in {outages} "
                "outages · error bars are ± 2 standard errors")).format(
                    runs=f"{attribution['runs']:,}",
                    time=f"{system['red_time']['mean']:,.4g}",
                    unit=i18n.translate_unit(units),
                    outages=f"{system['outages']['mean']:,.3g}"
                ).replace("  ", " "))
        else:
            self.footer.setText("")

    def set_unavailable(self, text: str) -> None:
        """No attribution, for a reason other than a missing event log.

        The "turn the event log on" prompt is right only when the log is
        missing; after a cancelled pass the log exists and the user needs
        the real reason instead.
        """
        self._running = False
        self.set_attribution(None)
        self.turn_on.setVisible(False)
        self.caption.setText(i18n.translate_source(text))

    def set_highlight(self, kind: str, element_id: int) -> None:
        """Mark one element row as selected on the canvas."""
        self._highlight = (kind, int(element_id))
        self.update()

    def highlight(self, kind: str, element_id: int) -> None:
        self.chart.set_highlight(kind, element_id)

    def set_periods(self, summary: dict[str, Any] | None) -> None:
        """Show the period-by-period (yearly) results under the drivers."""
        self.chart.set_periods(summary)
        shown = self.chart.periods() is not None
        self._years_text = summary.get("sentence", "") if shown and summary else ""
        self._show_years()

    def _show_years(self) -> None:
        """The years are cut on the clock, so they cover all phases."""
        whole = self._phase_scope == phase_scope.ALL
        self.chart.show_years(whole)
        self.years.setVisible(bool(self._years_text))
        self.years.setText(self._years_text if whole or not self._years_text
                           else i18n.tr(YEARS_ALL_PHASES))

    def set_target(self, target: float | None) -> None:
        self.chart.set_target(target)

    def attribution(self) -> dict[str, Any] | None:
        """The run's whole attribution, whatever phases are on the page."""
        return self._attribution

    def periods(self) -> dict[str, Any] | None:
        """For the Charts page: from one whole year a run."""
        return self.chart.chart_periods()
