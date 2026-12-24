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

from typing import Any

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import (QLabel, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout,
                               QWidget)

from raptor.api import run_needs
from raptor.api.insight.anatomy import Cell, icicle
from raptor.api.insight.attribution import CAUSE_LABELS, CAUSES
from raptor.api.insight.drivers import caption, top
from raptor.gui import i18n
from raptor.gui.resources.design_tokens import active_colour
from raptor.gui.ui.chart_theme import cause_brush, cause_colour, has_pattern
from raptor.gui.ui.preview_note import PreviewNote

EMPTY_TEXT = ("See what causes the downtime: which elements start the outages, and "
              "whether the time goes on repair, waiting for spares, waiting for a crew "
              "or planned maintenance. These are worked out from the event log. "
              + run_needs.gui_hint("attribution"))
NO_OUTAGE_TEXT = "No system outage occurred in {runs:,} runs, so there is no downtime to explain."
NO_OUTAGE_CAPACITY_TEXT = ("The system never went Red in {runs:,} runs, but some demand was "
                          "still not delivered: the capacity loss is below.")
CANCELLED_TEXT = ("Working out the downtime drivers was cancelled. Open this tab "
                  "again to work them out from the event log this run recorded.")
TOP_ELEMENTS = 8
ROW_H = 22
ANATOMY_H = 260
ANATOMY_DEPTH = 4
YEARS_H = 150
CAPACITY_ROWS = 6
CAPACITY_SCATTER_SIZE = 240.0
#: the scatter, its axis label and its note
CAPACITY_SCATTER_H = int(CAPACITY_SCATTER_SIZE) + 36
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

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._attribution: dict[str, Any] | None = None
        self._rows: list[dict[str, Any]] = []
        self._cells: list[Cell] = []
        self._periods: dict[str, Any] | None = None
        #: the summary for the Charts page, from one whole year a run: the
        #: year charts said "needs a run at least one whole year long" to a
        #: one-year run (this page's own trend needs two)
        self._periods_any: dict[str, Any] | None = None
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
        self.setFixedHeight(self.sizeHint().height())
        self.update()

    def set_highlight(self, kind: str, element_id: int) -> None:
        """Mark one element row as selected on the canvas."""
        self._highlight = (kind, int(element_id))
        self.update()

    def set_periods(self, summary: dict[str, Any] | None) -> None:
        """The period-by-period (yearly) summary, or None to hide the chart."""
        usable = bool(summary and summary.get("periods_per_run", 0) >= MIN_PERIODS)
        self._periods = summary if usable else None
        self._periods_any = (summary if summary and summary.get("periods_per_run", 0) >= 1
                             else None)
        self.setFixedHeight(self.sizeHint().height())
        self.update()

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
        legend_rows, line = 2, self._line_h
        h = 26 + 18 + legend_rows * line + 16 + line + 4 + len(self._rows) * self._row_h + 16
        if self._cells:
            h += 26 + ANATOMY_H + 8
        if self._periods:
            h += 26 + YEARS_H + 34
        if self._capacity:
            rows = min(CAPACITY_ROWS, len(self._capacity.get("elements") or []))
            # heading, key line, rows, gap, scatter
            h += line + 4 + line + rows * self._row_h + 18 + CAPACITY_SCATTER_H + 8
        return QSize(640, h)

    # ---- painting --------------------------------------------------------
    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt name
        if not self._attribution:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        self._hit, self._cell_hit, self._capacity_hit = [], [], []
        self._cause_hit, self._year_hit = [], []
        self._x0, self._w = 8.0, self.width() - 16.0
        colour = active_colour()
        self._text, self._muted = QColor(colour["text"]), QColor(colour["muted"])
        self._border, self._surface = QColor(colour["border"]), QColor(colour["surface"])
        self._fm = QFontMetrics(self.font())
        y = self._paint_causes(p, 6.0)
        y = self._paint_rows(p, y)
        if self._cells:
            y = self._paint_anatomy(p, y)
        if self._periods:
            y = self._paint_years(p, y)
        if self._capacity:
            self._paint_capacity(p, y)
        p.end()

    def _heading(self, p: QPainter, y: float, label: str) -> float:
        bold = QFont(self.font())
        bold.setBold(True)
        p.setFont(bold)
        p.setPen(self._text)
        p.drawText(QRectF(self._x0, y, self._w, self._line_h), Qt.AlignmentFlag.AlignLeft, label)
        p.setFont(self.font())
        return y + self._line_h + 4

    def _paint_causes(self, p: QPainter, y: float) -> float:
        """One bar: all downtime split by cause, with its legend."""
        x0, w = self._x0, self._w
        y = self._heading(p, y, i18n.tr("Where the downtime goes"))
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
        return y + self._line_h * (1 + (len(shown) - 1) // per_row if shown else 1) + 14

    def _paint_rows(self, p: QPainter, y: float) -> float:
        """The elements that start the outages, each bar split by cause."""
        x0, w, fm = self._x0, self._w, self._fm
        y = self._heading(
            p, y, i18n.tr("What starts the outages (share of system downtime)"))
        name_w = min(170.0, max((fm.horizontalAdvance(r["name"]) for r in self._rows),
                                default=60) + 10)
        value_w = 110.0
        bar_w = max(40.0, w - name_w - value_w)
        # the scale takes in the error bars, or the longest bar's is cut off
        biggest = max(((r["dtci"]["mean"] or 0.0) + 2 * (r["dtci"]["sem"] or 0.0)
                       for r in self._rows), default=1.0) or 1.0
        centre = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        for row in self._rows:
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
                       _pct(share) + (f"  ± {_pct(sem, 2)}" if sem else ""))
            y += self._row_h
        return y + 16

    def _paint_years(self, p: QPainter, y: float) -> float:
        """Availability period by period: median line, 10-90 % and 5-95 % bands,
        the worst value of each period as a dot, and the threshold line."""
        from PySide6.QtCore import QPointF
        from PySide6.QtGui import QPolygonF
        summary = self._periods or {}
        rows = [r for r in summary["by_index"] if r.get("n")]
        x0, w = self._x0 + 52, self._w - 60
        y = self._heading(
            p, y, i18n.tr("Period by period: what a bad one looks like "
                          "(line = typical, bands = 8 in 10 and 9 in 10, "
                          "dots = worst)"))
        threshold = summary.get("threshold")
        lows = [r["min"] for r in rows] + ([threshold] if threshold is not None else [])
        lo, hi = min(lows), max(r["max"] for r in rows)
        pad = max(1e-9, (hi - lo) * 0.08)
        lo, hi = max(0.0, lo - pad), min(1.0, hi + pad)

        def px(i: int) -> float:
            return x0 + (w * i / (len(rows) - 1) if len(rows) > 1 else w / 2)

        def py(v: float) -> float:
            return y + YEARS_H * (1 - (v - lo) / (hi - lo))

        accent = QColor(active_colour()["accent"])
        for low_key, high_key, alpha in (("p5", "p95", 45), ("p10", "p90", 80)):
            band = QPolygonF([QPointF(px(i), py(r[high_key])) for i, r in enumerate(rows)]
                             + [QPointF(px(i), py(r[low_key]))
                                for i, r in reversed(list(enumerate(rows)))])
            fill = QColor(accent)
            fill.setAlpha(alpha)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(fill)
            p.drawPolygon(band)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(accent, 2))
        p.drawPolyline(QPolygonF([QPointF(px(i), py(r["p50"])) for i, r in enumerate(rows)]))
        stop = QColor(active_colour()["stop"])
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(stop)
        for i, r in enumerate(rows):
            p.drawEllipse(QPointF(px(i), py(r["min"])), 2.5, 2.5)
            self._year_hit.append((QRectF(px(i) - 8, y, 16, YEARS_H), r))
        p.setBrush(Qt.BrushStyle.NoBrush)
        if threshold is not None:
            p.setPen(QPen(stop, 1, Qt.PenStyle.DashLine))
            p.drawLine(int(x0), int(py(threshold)), int(x0 + w), int(py(threshold)))
        p.setPen(QPen(self._border))
        p.drawLine(int(x0), int(y + YEARS_H), int(x0 + w), int(y + YEARS_H))
        p.setPen(self._muted)
        right = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        for value in (hi, (hi + lo) / 2, lo):
            p.drawText(QRectF(self._x0, py(value) - 8, 46, 16), right, _pct(value, 4))
        p.drawText(QRectF(x0, y + YEARS_H + 2, 80, 16), Qt.AlignmentFlag.AlignLeft, "1")
        p.drawText(QRectF(x0 + w - 80, y + YEARS_H + 2, 80, 16),
                   Qt.AlignmentFlag.AlignRight, str(rows[-1]["index"]))
        return y + YEARS_H + 34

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
            p, y, i18n.tr("Who loses the capacity, not just the uptime")
            + (i18n.tr(" ({how})").format(how=how) if how else ""))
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
        y = self._paint_capacity_rows(p, y + self._line_h, rows)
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
        return y + 18

    def _paint_capacity_scatter(self, p: QPainter, y: float,
                                capacity: dict[str, Any],
                                rows: list[dict[str, Any]]) -> float:
        from PySide6.QtCore import QPointF

        x0, w, fm = self._x0, self._w, self._fm
        left, size = x0 + 52.0, min(CAPACITY_SCATTER_SIZE, w - 90.0)
        top = y
        p.setPen(QPen(self._border))
        p.drawLine(int(left), int(top + size), int(left + size), int(top + size))
        p.drawLine(int(left), int(top), int(left), int(top + size))
        p.setPen(QPen(self._border, 1, Qt.PenStyle.DashLine))
        p.drawLine(int(left), int(top + size), int(left + size), int(top))
        p.setPen(self._muted)
        p.drawText(QRectF(left, top + size + 2, size, 16),
                   Qt.AlignmentFlag.AlignCenter,
                   i18n.tr("share of downtime →"))
        p.save()
        p.translate(left - 6, top + size)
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
        p.drawText(QRectF(left + size - 60, top + size + 2, 60, 16),
                   Qt.AlignmentFlag.AlignRight, _pct(biggest, 2))
        p.drawText(QRectF(left - 50, top + size - 8, 46, 16),
                   Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, "0")
        points = []
        for row in rows:
            time = row["dtci"]["mean"] or 0.0
            lost = row["share"]["mean"] or 0.0
            if time <= 0 or lost <= 0:
                continue
            px = left + size * min(1.0, time / biggest)
            py = top + size * (1.0 - min(1.0, lost / biggest))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(active_colour()["accent"]))
            p.drawEllipse(QPointF(px, py), 3.2, 3.2)
            points.append((abs(lost - time), px, py, row["name"]))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setFont(self.font())
        p.setPen(self._text)
        for _off, px, py, name in sorted(points, reverse=True)[:3]:
            p.drawText(QRectF(px + 5, py - 9, 120, 16), Qt.AlignmentFlag.AlignLeft,
                       fm.elidedText(name, Qt.TextElideMode.ElideRight, 116))
        note = i18n.tr(
            "Far from the diagonal: downtime overstates or understates the "
            "energy it costs.")
        if capacity.get("notes"):
            note = str(capacity["notes"][0])
        p.setPen(self._muted)
        p.drawText(QRectF(x0, top + size + 18, w, 16), Qt.AlignmentFlag.AlignLeft,
                   fm.elidedText(note, Qt.TextElideMode.ElideRight, int(w)))
        return top + size + 36

    def _paint_anatomy(self, p: QPainter, y: float) -> float:
        """Every outage as a path: started by, then, then."""
        x0, w, fm = self._x0, self._w, self._fm
        y = self._heading(
            p, y, i18n.tr("What the outages look like (started by → then → "
                          "then; height = share of downtime)"))
        col = w / (max(c.depth for c in self._cells) + 1)
        centre = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        for cell in self._cells:
            rect = QRectF(x0 + cell.depth * col, y + cell.top * ANATOMY_H,
                          col - 3, max(1.0, cell.height * ANATOMY_H - 1))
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
        return y + ANATOMY_H + 8

    # ---- interaction -----------------------------------------------------
    def mouseMoveEvent(self, event) -> None:  # noqa: N802, C901 - Qt name
        pos = event.position()
        for rect, row in self._hit:
            if rect.contains(pos):
                parts = ", ".join(f"{_cause(c)} {_pct(v, 2)}"
                                  for c, v in sorted(row["causes"].items(), key=lambda kv: -kv[1]))
                self.setToolTip(
                    f"{row['name']}\nShare of system downtime: {_pct(row['dtci']['mean'])}\n"
                    f"Share of outages started: {_pct(row['deci']['mean'])}\n"
                    f"Share of failures that failed the system: {_pct(row['fci']['mean'])}\n"
                    f"Its outages: {parts}\nClick to select it on the diagram")
                return
        for rect, cell in self._cell_hit:
            if rect.contains(pos):
                self.setToolTip(
                    f"{cell.element}: {_cause(cell.cause)}\n"
                    f"{_pct(cell.height)} of downtime passes through this step "
                    f"({cell.outages:,} outages)")
                return
        for rect, cause in self._cause_hit:
            if rect.contains(pos):
                share = ((self._attribution or {}).get("causes") or {}).get(
                    cause, 0.0)
                self.setToolTip(f"{CAUSE_LABELS[cause]}: "
                                f"{_pct(share, 2)} of system downtime")
                return
        for rect, row in self._year_hit:
            if rect.contains(pos):
                self.setToolTip(
                    f"Period {row.get('index')}: median "
                    f"{_pct(row.get('p50'))}, 5-95 % "
                    f"{_pct(row.get('p5'))}-{_pct(row.get('p95'))}, "
                    f"worst {_pct(row.get('min'))} in {row.get('n')} run(s)")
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
        self.years.hide()
        lay.addWidget(self.years)
        self.chart = DriversChart()
        self.chart.element_clicked.connect(self.element_clicked)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setWidget(self.chart)
        lay.addWidget(scroll, 1)
        self.footer = QLabel("")
        self.footer.setObjectName("SectionNote")
        lay.addWidget(self.footer)
        self._running = False
        self._attribution_on = False
        self.set_attribution(None)

    def set_running(self, running: bool, attribution_on: bool = False) -> None:
        """A batch is in flight: no attribution yet is not a missing option.

        Without this the page showed its "Turn on Detailed event log and
        run" button from the moment a re-run cleared the old results until
        the new attribution landed, even though the log was already on.
        """
        self._running = bool(running)
        self._attribution_on = bool(attribution_on)
        self.set_attribution(self._attribution)

    def set_attribution(self, attribution: dict[str, Any] | None) -> None:
        self._attribution = attribution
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
                NO_OUTAGE_TEXT).format(runs=attribution["runs"]))
        elif not has_outages:
            self.caption.setText(i18n.translate_source(
                NO_OUTAGE_CAPACITY_TEXT).format(runs=attribution["runs"]))
        else:
            self.caption.setText(caption(attribution))
        self.chart.set_attribution(attribution if (has_outages or has_capacity) else None)
        self.chart.setVisible(has_outages or has_capacity)
        if has_outages and attribution is not None:
            units = attribution.get("units") or ""
            system = attribution["system"]
            self.footer.setText(i18n.tr(
                "{runs} runs · system down {time} {unit} a run in {outages} "
                "outages · error bars are ± 2 standard errors").format(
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
        self.years.setVisible(shown)
        self.years.setText(summary.get("sentence", "") if shown and summary else "")

    def attribution(self) -> dict[str, Any] | None:
        return self._attribution

    def periods(self) -> dict[str, Any] | None:
        """For the Charts page: from one whole year a run."""
        return self.chart.chart_periods()
