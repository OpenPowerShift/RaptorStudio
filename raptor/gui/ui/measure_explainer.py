"""The measure explainer: what a number means, on the clock it uses.

Opens beside the Results tabs when the user clicks a metric card or a row
label.  Every sentence comes from `raptor.api.insight.measures`; the panel
only chooses what to show and draws the availability ladder when it has
one.  Non-modal: it never blocks the Results dock.
"""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QSizePolicy,
    QVBoxLayout, QWidget,
)

from raptor.api.insight import measures
from raptor.gui import i18n
from raptor.gui.resources.design_tokens import SPACING, active_colour


class LadderBar(QWidget):
    """The three availabilities as rungs, with the gap the next cause takes.

    Each rung is its label, then a bar with the percentage to its right. The
    heights follow the font, so a larger interface scale cannot run one rung
    into the next."""

    ROWS = (("inherent", "Inherent (repair only)", "#0ea5e9"),
            ("achieved", "Achieved (+ planned maintenance)", "#22c55e"),
            ("operational", "Operational (+ logistics, spares, crews)",
             "#f59e0b"))
    _BAR = 10
    _GAP = 6

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._ladder: dict[str, Any] = {}
        self.setSizePolicy(QSizePolicy.Policy.Preferred,
                           QSizePolicy.Policy.Fixed)

    def set_ladder(self, ladder: dict[str, Any] | None) -> None:
        self._ladder = ladder or {}
        self.update()

    def _rung_height(self) -> int:
        return 2 * self.fontMetrics().height() + self._GAP

    def sizeHint(self) -> QSize:  # noqa: N802 - Qt name
        return QSize(280, len(self.ROWS) * self._rung_height())

    def minimumSizeHint(self) -> QSize:  # noqa: N802 - Qt name
        return QSize(0, self.sizeHint().height())

    def _value(self, key: str) -> float | None:
        value = (self._ladder.get(key) or {}).get("value")
        return value if isinstance(value, (int, float)) else None

    def _rungs(self) -> list[tuple[QRect, QRect, QRect]]:
        """Each rung's label, bar and percentage rectangles."""
        metrics = self.fontMetrics()
        line = metrics.height()
        # One width for every percentage, so the bars share a scale.
        number = max(metrics.horizontalAdvance(self._percent(value))
                     for value in (1.0, *(self._value(key) or 0.0
                                          for key, _l, _c in self.ROWS)))
        width = self.width() - 4
        bar = max(1, width - number - self._GAP)
        rungs = []
        for i in range(len(self.ROWS)):
            top = i * self._rung_height()
            rungs.append((
                QRect(2, top, width, line),
                QRect(2, top + line + (line - self._BAR) // 2, bar, self._BAR),
                QRect(2 + bar + self._GAP, top + line, number, line)))
        return rungs

    @staticmethod
    def _percent(value: float) -> str:
        return f"{100 * value:.4g} %"

    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt name
        palette = active_colour()
        muted = QColor(palette.get("muted", "#667"))
        left = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        right = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        painter = self._painter()
        for (key, label, colour), (label_at, bar_at, number_at) in zip(
                self.ROWS, self._rungs(), strict=True):
            value = self._value(key)
            painter.setPen(muted)
            painter.drawText(label_at, left, self.fontMetrics().elidedText(
                i18n.tr(label), Qt.TextElideMode.ElideRight, label_at.width()))
            if value is None:
                painter.drawText(
                    label_at.translated(0, label_at.height()), left,
                    i18n.tr("not reported for this run"))
                continue
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(palette.get("group_header", "#eeeeee")))
            painter.drawRoundedRect(bar_at, 3, 3)
            filled = QRect(bar_at)
            filled.setWidth(int(bar_at.width() * max(0.0, min(1.0, value))))
            painter.setBrush(QColor(colour))
            painter.drawRoundedRect(filled, 3, 3)
            painter.setPen(QColor(palette.get("text", "#111111")))
            painter.drawText(number_at, right, self._percent(value))
        painter.end()

    def _painter(self):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        return painter


class MeasureExplainer(QFrame):
    """A non-modal panel with one measure's definition and this run's clock."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("MeasureExplainer")
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.setMinimumWidth(300)
        self.setMaximumWidth(420)
        self._measure_id: str | None = None

        lay = QVBoxLayout(self)
        lay.setContentsMargins(SPACING["md"], SPACING["md"],
                               SPACING["md"], SPACING["md"])
        lay.setSpacing(SPACING["sm"])

        header = QHBoxLayout()
        self._title = QLabel("")
        self._title.setObjectName("SectionTitle")
        self._title.setWordWrap(True)
        header.addWidget(self._title, 1)
        self._close = QPushButton("×")
        self._close.setObjectName("ExplainerClose")
        self._close.setFixedSize(22, 22)
        # The shared button padding is wider than this button: no room for ×.
        self._close.setStyleSheet("padding: 0;")
        self._close.setToolTip("Close the explainer")
        self._close.clicked.connect(self.hide)
        header.addWidget(self._close, 0, Qt.AlignmentFlag.AlignTop)
        lay.addLayout(header)

        self._body = QLabel("")
        self._body.setWordWrap(True)
        self._body.setTextFormat(Qt.TextFormat.PlainText)
        self._body.setAlignment(Qt.AlignmentFlag.AlignTop)
        self._body.setObjectName("ExplainerBody")

        self._ladder = LadderBar()
        self._ladder.hide()

        # The Results dock is often shorter than the text: scroll, not clip.
        content = QWidget()
        content.setObjectName("ExplainerContent")
        inner = QVBoxLayout(content)
        inner.setContentsMargins(0, 0, 0, 0)
        inner.setSpacing(SPACING["sm"])
        inner.addWidget(self._body)
        inner.addWidget(self._ladder)
        inner.addStretch(1)
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setWidget(content)
        lay.addWidget(self._scroll, 1)

    # -- public ---------------------------------------------------------

    def measure_id(self) -> str | None:
        return self._measure_id

    def show_measure(self, measure_id: str, *,
                     ladder: dict[str, Any] | None = None,
                     values: dict[str, Any] | None = None,
                     about: str = "", scope: str = "all") -> None:
        """Show one measure.  Unknown ids are ignored, not fatal. `about`
        ("{name}, mission phases") says which phases the ladder covers, and
        `scope` (`raptor.api.phase_scope`) which the definition does."""
        try:
            measure = measures.get(measure_id)
        except ValueError:
            return
        self._measure_id = measure.id
        name = f"{measure.name} ({measure.short})"
        self._title.setText(about.format(name=name) if about else name)
        self._body.setText(measures.explainer_text(
            measure.id, values=values, scope=scope))
        self._ladder.set_ladder(ladder)
        self._ladder.setVisible(ladder is not None)
        self._scroll.verticalScrollBar().setValue(0)
        self.show()

    def explain_label(self, label: str, **kwargs: Any) -> bool:
        """Show the measure a report label or acronym names."""
        measure = measures.for_label(label)
        if measure is None:
            return False
        self.show_measure(measure.id, **kwargs)
        return True
