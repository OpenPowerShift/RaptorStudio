"""*Stop early when Availability is within 10 % at 95 % confidence.*

One line of controls for the experiment's `stop_when`, shown both in the Run
panel and on the Results Overview: the same setting, so each follows the
other. It works during a run too. On the Overview a line under it says how
precise the runs so far are.
"""
from __future__ import annotations

import math
from typing import Any

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QLabel, QPushButton, QVBoxLayout, QWidget,
)

from raptor.api.scenarios.stopping import CONFIDENCES, STOP_DEFAULTS
from raptor.gui import i18n
from raptor.gui.ui.flow_layout import FlowLayout

#: (metric, label), as Simulate > Trials to Precision names them
METRICS = (("system.ao", "Availability"), ("system.r", "Reliability"),
           ("system.capacity", "Delivered capacity fraction"),
           ("system.mtbde", "Time between outages"), ("system.mdt", "Mean downtime"))
#: What the share is a share of, where that is not the value itself.
LOST_PART = {"system.ao": "of the unavailability", "system.r": "of 1 − reliability",
             "system.capacity": "of the lost flow"}


_USE_TIP = ("Set Trials to the number of runs it took and turn this off, as one "
            "undo step. A run on several cores divides its trials differently "
            "for a different total, so the next result is as precise but not "
            "digit for digit the same.")
_RAISE_TIP = ("Set Trials to about what the target needs, as one undo step, and "
              "leave this on: the next run starts again and ends as soon as it "
              "is precise enough.")
#: The most trials the Run panel takes.
MOST_TRIALS = 10_000_000


def more_trials(needed: int) -> int:
    """`needed` with a tenth to spare, rounded up to two figures: it is an
    estimate, and falling just short again would waste the run. 0 if no run
    can have so many."""
    if needed <= 0:
        return 0
    spare = math.ceil(needed * 1.1)
    step = 10 ** max(len(str(spare)) - 2, 0)
    trials = -(-spare // step) * step
    return trials if trials <= MOST_TRIALS else 0


def precision_of(setting: dict) -> Any:
    from raptor.api.scenarios import Precision
    return Precision(metric=setting["metric"], relative=setting["within"],
                     confidence=setting["confidence"])


def precision_words(now: Any, setting: dict, total: int = 0) -> str:
    """How precise the runs so far are. `total`: the runs asked for, while
    they are still going."""
    from raptor.api.insight.axes import pct
    label = i18n.tr(dict(METRICS)[setting["metric"]])
    if now.relative is None:
        return i18n.tr("{measure}: not enough outages yet to say how precise it "
                       "is.").format(measure=label)
    part = i18n.tr(LOST_PART.get(setting["metric"], "of its value"))
    text = i18n.tr("{measure} is within ± {share} {part} after {runs} runs.").format(
        measure=label, share=pct(now.relative), part=part, runs=f"{now.runs:,}")
    if now.met:
        return text + " " + i18n.tr("That is precise enough.")
    needed = now.runs_needed
    if total and needed:
        more = needed - now.runs
        text += " " + (
            i18n.tr("About {more} more runs to reach {target}.") if needed <= total
            else i18n.tr("{target} needs about {needed} runs in all, more than the "
                         "trials set.")
        ).format(more=f"{max(more, 1):,}", target=pct(setting["within"]),
                 needed=f"{needed:,}")
    return text


class StopWhen(QWidget):
    #: The user changed it: the whole setting.
    changed = Signal(dict)
    #: "Use these trials": the number of runs the batch ended after.
    use_trials = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._setting = dict(STOP_DEFAULTS)
        self._runs = 0
        tip = ("End the run before its last trial once the answer is precise "
               "enough. Trials is then the most it will run. You can turn this "
               "on or off, or change it, during a run.")
        self.box = QCheckBox("Stop early when")
        self.box.setToolTip(tip)
        self.measure = QComboBox()
        for key, label in METRICS:
            self.measure.addItem(label, key)
        self.measure.setAccessibleName("Measure to watch")
        self.within = QDoubleSpinBox()
        self.within.setRange(0.5, 50.0)
        self.within.setDecimals(1)
        self.within.setPrefix("± ")
        self.within.setSuffix(" %")
        self.within.setAccessibleName("Precision to reach")
        self.within.setToolTip(
            "Half the width of the confidence interval, as a share of the "
            "value. For availability, reliability and delivered capacity fraction it is "
            "a share of the part that is lost.")
        self.confidence = QComboBox()
        for level in CONFIDENCES:
            self.confidence.addItem(i18n.tr("{n} % confidence").format(
                n=f"{100 * level:.0f}"), level)
        self.confidence.setAccessibleName("Confidence")
        self.confidence.setToolTip(
            "How sure to be that the true value is inside the interval. The "
            "± on the Overview cards uses it too.")
        self.status = QLabel("")
        self.status.setObjectName("SectionNote")
        self.status.setWordWrap(True)
        self.status.hide()
        self.use = QPushButton("Use these trials")
        self.use.clicked.connect(lambda: self.use_trials.emit(self._runs))
        self.use.hide()

        row = self._row = FlowLayout(spacing=6)
        for widget in (self.box, self.measure, QLabel("is within"), self.within,
                       QLabel("at"), self.confidence, self.use):
            row.addWidget(widget)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        lay.addLayout(row)
        lay.addWidget(self.status)
        self.show_setting(self._setting)
        self.box.toggled.connect(self._changed)
        self.measure.currentIndexChanged.connect(self._changed)
        self.confidence.currentIndexChanged.connect(self._changed)
        self.within.editingFinished.connect(self._changed)

    def setting(self) -> dict:
        return dict(self._setting)

    def show_setting(self, setting: dict) -> None:
        """Follow the model, without `changed`."""
        self._setting = dict(setting)
        for widget in (self.box, self.measure, self.within, self.confidence):
            widget.blockSignals(True)
        self.box.setChecked(setting["on"])
        self.measure.setCurrentIndex(self.measure.findData(setting["metric"]))
        self.within.setValue(100 * setting["within"])
        self.confidence.setCurrentIndex(
            self.confidence.findData(setting["confidence"]))
        for widget in (self.box, self.measure, self.within, self.confidence):
            widget.blockSignals(False)

    def line_width(self) -> int:
        """The width that keeps the sentence on one line. The button that
        follows it after some runs is not part of it."""
        width = self._row.line_width()
        if not self.use.isHidden():
            width -= self.use.sizeHint().width() + self._row.spacing()
        return width

    def show_status(self, text: str, ended_after: int = 0, more: int = 0) -> None:
        """`ended_after`: the batch ended early after so many runs. `more`: it
        missed its target, which needs about so many."""
        self.status.setText(text)
        self.status.setVisible(bool(text))
        self._runs = ended_after or more
        self.use.setText(
            i18n.tr("Raise trials to {n}").format(n=f"{more:,}") if more
            else i18n.tr("Use these trials"))
        self.use.setToolTip(i18n.tr(_RAISE_TIP if more else _USE_TIP))
        self.use.setVisible(self._runs > 0)

    def _changed(self, *_args: Any) -> None:
        new = {"on": self.box.isChecked(), "metric": self.measure.currentData(),
               "within": round(self.within.value() / 100, 4),
               "confidence": self.confidence.currentData()}
        if new != self._setting:
            self._setting = new
            self.changed.emit(dict(new))
