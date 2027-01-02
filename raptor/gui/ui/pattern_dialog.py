"""The Patterns dialog (#759): choose a pattern, answer it, see what it does.

The left side holds the answers, the right side a diagram to click, the quick
simulation and what will change in the model. All of it comes from
`raptor.api.patterns`; the dialog changes nothing itself: on accept,
`result_plan` holds the planned model and `PatternMixin` puts it in as one
undo step.
"""
from __future__ import annotations

import copy
import logging
from collections.abc import Callable
from functools import partial
from typing import Any

from PySide6.QtCore import QSignalBlocker, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import (
    QAbstractButton, QAbstractItemView, QButtonGroup, QCheckBox, QComboBox, QDialog,
    QDialogButtonBox, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLabel,
    QLineEdit, QPushButton, QRadioButton, QScrollArea, QSpinBox,
    QStackedWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from raptor.api import patterns
from raptor.api.patterns import Answers, Law, Member, PatternError
from raptor.api.patterns.answers import MAX_MEMBERS, more_members, shares_of
from raptor.api.patterns.commands import mean_from_rate
from raptor.api.patterns.figures import mean_of, stages, value
from raptor.api.run import model_units
from raptor.core.distro_rules import DISTRO_NAMES, DISTRO_PARAM_LABELS
from raptor.core.fileio.rbdlib import D_EXPO, D_FIXED, D_LOGNORM
from raptor.core.patterns import COMMON_CAUSE, FAULT_ISOLATION
from raptor.gui import i18n
from raptor.gui.resources.design_tokens import SPACING, active_colour, px
from raptor.gui.ui.dialog_help import add_help_button
from raptor.gui.ui.enter_key import enter_finishes_fields
from raptor.gui.ui.modality import fit_dialog
from raptor.gui.ui.param_entry import exponential_is_rate
from raptor.gui.ui.pattern_diagram import CAUSE, PatternDiagram, short
from raptor.gui.ui.window_support import WorkerQThread

log = logging.getLogger(__name__)

D_WEIBULL = 15
#: the failure laws offered for a block; any other law is kept as it is
LAWS = (D_EXPO, D_WEIBULL, D_LOGNORM)
#: how long the quick simulation may take, and its most runs
QUICK_SECONDS, QUICK_RUNS = 2.0, 1000
#: what *More runs* multiplies both by
MORE = 5


class _QuickRun(WorkerQThread):
    """The quick simulation, off the GUI thread. `done(run, result, error)`."""

    done = Signal(object, object, str)

    def __init__(self, parent: Any, plan: Any, factor: int) -> None:
        super().__init__(parent)
        self._plan, self._factor = plan, factor
        self.stopped = False

    def work(self) -> None:
        result, error = None, ""
        try:
            result = patterns.simulate(
                self._plan, runs=QUICK_RUNS * self._factor,
                seconds=QUICK_SECONDS * self._factor, stop=lambda: self.stopped)
        except PatternError as exc:
            error = str(exc)
        except Exception as exc:  # noqa: BLE001 - shown in the dialog
            log.exception("quick simulation of a pattern")
            error = str(exc)
        if not self.stopped:
            self.done.emit(self, result, error)


def _label(text: str = "", *, bold: bool = False, muted: bool = False) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    if bold:
        font = label.font()
        font.setBold(True)
        label.setFont(font)
    if muted:
        _tint(label, "muted")
    return label


def _tint(label: QLabel, colour: str) -> None:
    label.setStyleSheet(f"color: {active_colour()[colour]}; background: transparent;")


class _WrappedLabel(QLabel):
    """The words of a tick box or a choice, on as many lines as they need:
    Qt's own do not wrap, and a German one was wider than the dialog."""

    def __init__(self, button: QAbstractButton, text: str) -> None:
        super().__init__(text)
        self._button = button
        self.setWordWrap(True)

    def mouseReleaseEvent(self, event: Any) -> None:      # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._button.isEnabled():
            self._button.click()


class _StageButton(QPushButton):
    """What happens at one time. It wraps its words, measured in the bold that
    marks the chosen one, and grows taller instead of wider."""

    def __init__(self, lines: tuple[str, ...]) -> None:
        super().__init__("\n".join(lines))
        self._lines = lines
        self.setAccessibleName(", ".join(lines))
        self.setCheckable(True)
        self.setAutoDefault(False)
        self.setMinimumHeight(px(62))

    def sizeHint(self) -> QSize:                          # noqa: N802
        return QSize(px(150), self.minimumHeight())

    def minimumSizeHint(self) -> QSize:                   # noqa: N802
        return QSize(px(110), self.minimumHeight())

    def resizeEvent(self, event: Any) -> None:            # noqa: N802
        super().resizeEvent(event)
        font = self.font()
        font.setBold(True)
        metrics, room = QFontMetrics(font), self.width() - px(20)
        out: list[str] = []
        for line in self._lines:
            now = ""
            # Japanese and Chinese have no spaces: they may break anywhere
            words = line.split(" ") if " " in line or line.isascii() else list(line)
            gap = " " if len(words) == line.count(" ") + 1 else ""
            for word in words:
                longer = now + gap + word if now else word
                if now and metrics.horizontalAdvance(longer) > room:
                    out.append(now)
                    longer = word
                now = longer
            out.append(now)
        self.setText("\n".join(out))
        self.setMinimumHeight(max(px(62), len(out) * metrics.lineSpacing() + px(18)))


def _choice(button: QAbstractButton, text: str) -> QWidget:
    """`button` beside its wrapped text."""
    button.setAccessibleName(text)
    row = QWidget()
    lay = QHBoxLayout(row)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.addWidget(button, 0, Qt.AlignmentFlag.AlignTop)
    lay.addWidget(_WrappedLabel(button, text), 1)
    return row


def rate_text(mean: str) -> str:
    """The rate that is one over a mean time, as text (see `mean_from_rate`)."""
    try:
        return mean_from_rate(mean)
    except PatternError:
        return ""


class PatternDialog(QDialog):
    """`anchor` edits that pattern; otherwise a new one is placed on `blocks`
    or, with none that fit, made from new blocks on `level`."""

    def __init__(self, parent: QWidget | None, rbd: Any, *,
                 blocks: list[int] | None = None, level: int = 0,
                 anchor: str | None = None) -> None:
        super().__init__(parent)
        self._rbd, self._blocks, self._level = rbd, list(blocks or ()), level
        self.anchor = anchor
        self.units = i18n.tr(model_units(rbd) or "time units")
        self.answers: Answers | None = None
        self.figures: patterns.Figures | None = None
        self.plan: patterns.Plan | None = None
        #: set on accept
        self.result_plan: patterns.Plan | None = None
        self.quick: patterns.QuickResult | None = None
        self._run: _QuickRun | None = None
        self._factor = 1
        self._edits: list[str] = []
        self._filling = False
        self._life_as_rate = self._repair_as_rate = exponential_is_rate()
        self.setWindowTitle(i18n.tr("Edit Pattern") if anchor else i18n.tr("Patterns"))
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(350)
        self._timer.timeout.connect(self._replan)
        self._pages = QStackedWidget()
        outer = QVBoxLayout(self)
        outer.addWidget(self._pages, 1)
        self._pages.addWidget(self._build_chooser())
        self._editor = QWidget()
        self._pages.addWidget(self._editor)
        outer.addLayout(self._build_buttons())
        enter_finishes_fields(self)
        fit_dialog(self, 1180, 760)
        if anchor:
            self._start(patterns.read_pattern(rbd, anchor),
                        patterns.hand_edits(rbd, anchor))

    # ------------------------------------------------------------------
    # page 1: which pattern
    # ------------------------------------------------------------------

    def _build_chooser(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setSpacing(SPACING["md"])
        lay.addWidget(_label(i18n.tr("What happens in your system?"), bold=True))
        lay.addWidget(_label(i18n.tr(
            "{count} selected blocks will be used.").format(count=len(self._blocks))
            if self._blocks else i18n.tr(
                "No blocks are selected, so the pattern makes new ones. To use "
                "blocks you already have, close this window and select them first."),
            muted=True))
        self.choose: dict[str, QPushButton] = {}
        for kind, title, text in (
                (FAULT_ISOLATION, i18n.tr("Fault isolation"), i18n.tr(
                    "A fault stops a whole line until switches isolate it. Then "
                    "only the loads beyond it wait for the repair.")),
                (COMMON_CAUSE, i18n.tr("Common cause"), i18n.tr(
                    "Units back each other up, but one event or a shared "
                    "weakness can stop all of them at once."))):
            button = QPushButton(title)
            button.setAccessibleDescription(text)
            button.clicked.connect(lambda _=False, k=kind: self.choose_kind(k))
            self.choose[kind] = button
            row = QHBoxLayout()
            button.setMinimumSize(px(170), px(52))
            row.addWidget(button)
            row.addWidget(_label(text), 1)
            lay.addLayout(row)
        self.problem = _label()
        self.problem.setVisible(False)
        lay.addWidget(self.problem)
        self.new_blocks = QPushButton(i18n.tr("Make new blocks instead"))
        self.new_blocks.setVisible(False)
        self.new_blocks.clicked.connect(self._with_new_blocks)
        lay.addWidget(self.new_blocks, 0, Qt.AlignmentFlag.AlignLeft)
        lay.addStretch(1)
        return page

    def choose_kind(self, kind: str) -> None:
        self._kind = kind
        self.problem.setVisible(False)
        self.new_blocks.setVisible(False)
        if not self._blocks:
            self._with_new_blocks()
            return
        try:
            self._start(patterns.read_selection(self._rbd, kind, self._blocks), [])
        except PatternError as exc:
            self.problem.setText(i18n.translate_source(str(exc)))
            self.problem.setVisible(True)
            self.new_blocks.setVisible(True)

    def _with_new_blocks(self) -> None:
        self._start(patterns.new_answers(self._kind), [])

    # ------------------------------------------------------------------
    # page 2: the answers
    # ------------------------------------------------------------------

    def _start(self, answers: Answers, edits: list[str]) -> None:
        """Show the editor for these answers."""
        from raptor.api.patterns.model import default_span
        self.answers = answers
        answers.span = answers.span or default_span(self._rbd)
        self._edits, self._factor = edits, 1
        old, self._editor = self._editor, self._build_editor()
        self._pages.removeWidget(old)
        old.deleteLater()
        self._pages.addWidget(self._editor)
        self._pages.setCurrentWidget(self._editor)
        self.back_button.setVisible(self.anchor is None)
        self.place_button.setVisible(True)
        enter_finishes_fields(self)
        i18n.translate_widgets(self._editor)
        self._fill_table()
        self._pick(0)
        self._replan()

    def _build_editor(self) -> QWidget:
        assert self.answers is not None
        fault = self.answers.kind == FAULT_ISOLATION
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(_label(i18n.tr("Fault isolation") if fault
                             else i18n.tr("Common cause"), bold=True))
        lay.addWidget(_label(i18n.tr(
            "A fault stops the whole line until it is isolated. Then only the "
            "loads beyond it wait.") if fault else i18n.tr(
            "The units back each other up, but one cause can stop them all."),
            muted=True))
        if self._edits:
            warning = _label(i18n.tr(
                "Changed by hand since the pattern set them: {cells}. Apply puts "
                "the pattern's own values back.").format(cells="; ".join(self._edits)))
            _tint(warning, "warn")
            warning.setObjectName("PatternHandEdits")
            lay.addWidget(warning)
        row = QHBoxLayout()
        answers, view = self._build_answers(fault), self._build_view(fault)
        answers.setMinimumWidth(px(362))
        view.setMinimumWidth(px(540))
        left = self._scroll(answers)
        # the fields never slide out of sight sideways, whatever the language
        left.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._left, self._answers_box = left, answers
        self._fit_left()
        row.addWidget(left, 3)
        row.addWidget(self._scroll(view), 6)
        lay.addLayout(row, 1)
        return page

    @staticmethod
    def _scroll(inner: QWidget) -> QScrollArea:
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.Shape.NoFrame)
        area.setWidget(inner)
        return area

    def _field(self, name: str, get: str, label: str) -> QLineEdit:
        """A field for one of the pattern's own answers."""
        edit = QLineEdit(str(getattr(self.answers, get)))
        edit.setAccessibleName(label)
        edit.setMaximumWidth(px(130))
        edit.setAlignment(Qt.AlignmentFlag.AlignRight)
        edit.textEdited.connect(lambda text: self._set(get, text.strip()))
        self.fields[name] = edit
        return edit

    def _time_row(self, grid: QGridLayout, label: str, mean: str, sd: str) -> list[QWidget]:
        """A mean time and its ±, on a new row of `grid`, under their label: beside
        it, a longer language had one word on each line."""
        row = grid.rowCount()
        title, unit = _label(label), QLabel(self.units)
        plus = QLabel("±")
        cells = [title, self._field(mean, mean, label), plus,
                 self._field(sd, sd, i18n.tr("{what}, standard deviation").format(
                     what=label)), unit]
        cells[3].setToolTip(i18n.tr("Standard deviation. 0 makes the time fixed."))
        grid.addWidget(title, row, 0, 1, 5)
        line = QWidget()
        lay = QHBoxLayout(line)
        lay.setContentsMargins(0, 0, 0, 0)
        for cell in cells[1:]:
            lay.addWidget(cell)
        lay.addStretch(1)
        grid.addWidget(line, row + 1, 0, 1, 5)
        return [*cells, line]

    def _build_answers(self, fault: bool) -> QWidget:
        a = self.answers
        assert a is not None
        self.fields: dict[str, QLineEdit] = {}
        box = QWidget()
        lay = QVBoxLayout(box)
        grid = QGridLayout()
        grid.setColumnStretch(0, 1)
        lay.addLayout(grid)
        if fault:
            self._time_row(grid, i18n.tr("Time to isolate a fault"), "isolate", "isolate_sd")
            self.second_feed = QCheckBox()
            self.second_feed.setChecked(a.second_feed)
            grid.addWidget(_choice(self.second_feed, i18n.tr(
                "The far end can be fed another way")), grid.rowCount(), 0, 1, 5)
            extra = self._time_row(grid, i18n.tr("Then, time to the second feed"),
                                   "extra", "extra_sd")
            extra[1].setToolTip(i18n.tr("Counted from the isolation. 0 if it is on at once."))

            def feed(on: bool) -> None:
                for cell in extra:
                    cell.setVisible(on)
                self._set("second_feed", on)
            for cell in extra:
                cell.setVisible(a.second_feed)
            self.second_feed.toggled.connect(feed)
        else:
            self._build_cause(grid, a)
        self._build_members(lay, fault)
        self._build_flow(lay, a)
        self.hierarchy = QCheckBox()
        self.hierarchy.setChecked(a.own_hierarchy)
        self.hierarchy.setEnabled(self.anchor is None)
        self.hierarchy.setToolTip(i18n.tr(
            "You can then run it on its own and open it as one shape. Dissolving "
            "the hierarchy keeps the blocks and forgets the pattern."))
        self.hierarchy.toggled.connect(lambda on: self._set("own_hierarchy", on))
        lay.addWidget(_choice(self.hierarchy, i18n.tr(
            "Put the pattern in its own hierarchy")))
        lay.addWidget(_label(i18n.tr(
            "A field takes a number, a saved rate (@name) or a formula."), muted=True))
        lay.addStretch(1)
        return box

    def _build_cause(self, grid: QGridLayout, a: Answers) -> None:
        label = i18n.tr("Units needed")
        grid.addWidget(_label(label), 0, 0)
        grid.addWidget(self._field("needed", "needed", label), 0, 1)
        grid.addWidget(_label(i18n.tr("What can stop all units at once?"), bold=True),
                       1, 0, 1, 5)
        self.cause_event, self.cause_beta = QRadioButton(), QRadioButton()
        group = QButtonGroup(grid)
        for n, (button, text) in enumerate((
                (self.cause_event, i18n.tr(
                    "An outside event, such as a flood or a lost shared supply")),
                (self.cause_beta, i18n.tr(
                    "The same weakness in every unit (beta factor)")))):
            group.addButton(button)
            grid.addWidget(_choice(button, text), 2 + n, 0, 1, 5)
        (self.cause_beta if a.cause == "beta" else self.cause_event).setChecked(True)
        rows: dict[str, list[QWidget]] = {}
        for n, (name, label, unit, tip) in enumerate((
                ("between", i18n.tr("Mean time between events"), self.units, ""),
                ("beta", i18n.tr("Beta factor"), "%", i18n.tr(
                    "The share of a unit's failures that stop all units together. "
                    "The common cause gets β × the geometric mean of the unit "
                    "rates, and each exponential unit keeps the rest of its own.")))):
            rows[name] = [_label(label), self._field(name, name, label), QLabel(unit)]
            rows[name][1].setToolTip(tip)
            for column, cell in zip((0, 1, 4), rows[name]):
                grid.addWidget(cell, 4 + n, column)

        def chosen(beta: bool) -> None:
            for name, cells in rows.items():
                for cell in cells:
                    cell.setVisible((name == "beta") == beta)
            self._set("cause", "beta" if beta else "event")
        for name, cells in rows.items():
            for cell in cells:
                cell.setVisible((name == "beta") == (a.cause == "beta"))
        self.cause_beta.toggled.connect(chosen)
        self._time_row(grid, i18n.tr("Time until units run again"), "restore", "restore_sd")

    def _build_members(self, lay: QVBoxLayout, fault: bool) -> None:
        assert self.answers is not None
        head = QHBoxLayout()
        head.addWidget(_label(i18n.tr("Sections") if fault else i18n.tr("Units"), bold=True), 1)
        how_many = QLabel(i18n.tr("How many"))
        head.addWidget(how_many)
        self.count = QSpinBox()
        self.count.setRange(2, MAX_MEMBERS)
        self.count.setValue(len(self.answers.members))
        self.count.setKeyboardTracking(False)
        self.count.setAccessibleName(i18n.tr("How many"))
        self.count.valueChanged.connect(self._resize_to)
        if self.anchor is None and self.answers.members[0].id is not None:
            self.count.setEnabled(False)
            self.count.setToolTip(i18n.tr(
                "These are the blocks you selected. You can add more after the "
                "pattern is placed."))
        head.addWidget(self.count)
        lay.addLayout(head)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels([
            i18n.tr("Block"), i18n.tr("Fails every"), i18n.tr("Repair time"), i18n.tr("Flow")])
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setMinimumHeight(px(150))
        self.table.setMaximumHeight(px(210))
        self.table.setAccessibleName(i18n.tr("Blocks of the pattern"))
        self.table.itemSelectionChanged.connect(self._row_picked)
        lay.addWidget(self.table)
        row = QHBoxLayout()
        row.addWidget(_label(i18n.tr(
            "Select several rows to change them together."), muted=True), 1)
        every = QPushButton(i18n.tr("Select All"))
        every.clicked.connect(self.table.selectAll)
        row.addWidget(every)
        lay.addLayout(row)
        lay.addWidget(self._build_member_form())

    def _build_member_form(self) -> QWidget:
        """Failure, repair, flow and maintenance of the selected rows."""
        frame = QFrame()
        frame.setFrameShape(QFrame.Shape.StyledPanel)
        grid = QGridLayout(frame)
        grid.setColumnStretch(0, 1)
        self.member_title = _label(bold=True)
        grid.addWidget(self.member_title, 0, 0, 1, 4)
        self.law = QComboBox()
        self.law.setAccessibleName(i18n.tr("Failure law"))
        self.law.activated.connect(self._law_picked)
        grid.addWidget(_label(i18n.tr("Failure law")), 1, 0)
        grid.addWidget(self.law, 1, 1, 1, 3)
        self.life_as = self._rate_or_mean(i18n.tr("Enter failure as"), "life")
        grid.addWidget(_label(i18n.tr("Enter failure as")), 2, 0)
        grid.addWidget(self.life_as, 2, 1, 1, 3)
        self.p_labels, self.p_edits = [], []
        for n in range(3):
            label, edit = _label(), self._member_edit("", partial(self._law_edited, n))
            grid.addWidget(label, 3 + n, 0)
            grid.addWidget(edit, 3 + n, 1, 1, 3)
            self.p_labels.append(label)
            self.p_edits.append(edit)
        self.repair_as = self._rate_or_mean(i18n.tr("Enter repair as"), "repair")
        grid.addWidget(_label(i18n.tr("Enter repair as")), 6, 0)
        grid.addWidget(self.repair_as, 6, 1, 1, 3)
        self.repair_label = _label()
        self.repair = self._member_edit(i18n.tr("Repair time"), self._repair_edited)
        self.repair_sd = self._member_edit(i18n.tr("Repair time, standard deviation"),
                                           self._repair_edited)
        self.repair_sd.setToolTip(i18n.tr(
            "Standard deviation, a time. 0 makes the repair time fixed."))
        for column, cell in enumerate((self.repair_label, self.repair, QLabel("±"),
                                       self.repair_sd)):
            grid.addWidget(cell, 7, column)
        self.flow = self._member_edit(i18n.tr("Flow"), lambda text: self._each(
            lambda m: setattr(m, "flow", text) if m.flow_editable else None))
        self.flow_label = _label()
        grid.addWidget(self.flow_label, 8, 0)
        grid.addWidget(self.flow, 8, 1, 1, 3)
        self.pm = QCheckBox(i18n.tr("Planned maintenance"))
        self.pm.clicked.connect(self._pm_clicked)
        grid.addWidget(self.pm, 9, 0, 1, 4)
        self.pm_cells: list[QWidget] = []
        self.pm_every: QLineEdit
        self.pm_for: QLineEdit
        for n, (name, text) in enumerate((("pm_every", i18n.tr("Every")),
                                          ("pm_for", i18n.tr("For")))):
            label = _label(f"{text} ({self.units})")
            edit = self._member_edit(text, partial(self._set_each, name))
            grid.addWidget(label, 10 + n, 0)
            grid.addWidget(edit, 10 + n, 1, 1, 3)
            setattr(self, name, edit)
            self.pm_cells += [label, edit]
        return frame

    def _set_each(self, name: str, text: str) -> None:
        self._each(lambda m: setattr(m, name, text))

    def _member_edit(self, name: str, changed: Callable[[str], None]) -> QLineEdit:
        edit = QLineEdit()
        edit.setAccessibleName(name)
        edit.setAlignment(Qt.AlignmentFlag.AlignRight)
        edit.textEdited.connect(lambda text: changed(text.strip()))
        return edit

    def _rate_or_mean(self, name: str, which: str) -> QComboBox:
        combo = QComboBox()
        combo.addItem(i18n.tr("Mean time ({units})").format(units=self.units), False)
        combo.addItem(i18n.tr("Rate (per {units})").format(units=self.units), True)
        combo.setAccessibleName(name)

        def changed(_index: int) -> None:
            setattr(self, f"_{which}_as_rate", bool(combo.currentData()))
            self._fill_form()
        combo.activated.connect(changed)
        return combo

    def _build_flow(self, lay: QVBoxLayout, a: Answers) -> None:
        grid = QGridLayout()
        grid.setColumnStretch(0, 1)
        self.flow_as = QComboBox()
        self.flow_as.addItem(i18n.tr("Flow amounts"), "flow")
        self.flow_as.addItem(i18n.tr("% of the upstream flow"), "share")
        self.flow_as.setCurrentIndex(self.flow_as.findData(a.flow_as))
        self.flow_as.setAccessibleName(i18n.tr("Flow entered as"))
        self.flow_as.activated.connect(self._flow_as_changed)
        grid.addWidget(_label(i18n.tr("Flow entered as")), 0, 0)
        grid.addWidget(self.flow_as, 0, 1)
        label = i18n.tr("Upstream flow")
        grid.addWidget(_label(label), 1, 0)
        grid.addWidget(self._field("upstream", "upstream", label), 1, 1)
        lay.addLayout(grid)

    # ------------------------------------------------------------------
    # page 2: the view
    # ------------------------------------------------------------------

    def _build_view(self, fault: bool) -> QWidget:  # noqa: PLR0915 - one flat pass
        assert self.answers is not None
        box = QWidget()
        lay = QVBoxLayout(box)
        lay.setSpacing(SPACING["sm"])
        head = QHBoxLayout()
        head.addWidget(_label(i18n.tr(
            "Click a section to see what its failure does") if fault else i18n.tr(
            "Click a unit, or the common cause, to make it fail"), bold=True), 1)
        self.previous = QPushButton("◂")
        self.previous.setAccessibleName(i18n.tr("Previous block"))
        self.next = QPushButton("▸")
        self.next.setAccessibleName(i18n.tr("Next block"))
        self.goto = QSpinBox()
        self.goto.setRange(1, len(self.answers.members))
        self.goto.setAccessibleName(i18n.tr("Go to block number"))
        self.goto.valueChanged.connect(lambda n: self._pick(n - 1))
        self.of_count = QLabel()
        self.previous.clicked.connect(lambda: self.goto.stepDown())
        self.next.clicked.connect(lambda: self.goto.stepUp())
        for w in (self.previous, self.goto, self.of_count, self.next):
            head.addWidget(w)
        lay.addLayout(head)
        self.diagram = PatternDiagram()
        self.diagram.picked.connect(self._pick)
        lay.addWidget(self.diagram)
        lay.addWidget(_label(i18n.tr(
            "Green: has flow. Brown: no flow, but not broken. Red: failed."), muted=True))
        self.stage_row = QHBoxLayout()
        lay.addLayout(self.stage_row)
        self.stage_buttons: list[QPushButton] = []
        self.message = _label()
        _tint(self.message, "warn")
        lay.addWidget(self.message)
        lay.addWidget(_label(i18n.tr("Quick simulation"), bold=True))
        self.headline = _label()
        font = self.headline.font()
        font.setPixelSize(px(18))
        font.setBold(True)
        self.headline.setFont(font)
        self.headline.setObjectName("PatternHeadline")
        lay.addWidget(self.headline)
        self.detail = _label()
        lay.addWidget(self.detail)
        row = QHBoxLayout()
        row.addWidget(QLabel(i18n.tr("Simulate for the first")))
        row.addWidget(self._field("span", "span", i18n.tr("Length of each quick run")))
        row.addWidget(QLabel(self.units))
        row.addStretch(1)
        self.more = QPushButton(i18n.tr("More Runs"))
        self.more.setToolTip(i18n.tr("Run it again for longer, for a narrower interval"))
        self.more.clicked.connect(self._more_runs)
        row.addWidget(self.more)
        lay.addLayout(row)
        self.hand = _label(muted=True)
        lay.addWidget(self.hand)
        lay.addWidget(_label(i18n.tr("What changes in the model"), bold=True))
        self.changes = _label()
        lay.addWidget(self.changes)
        self.assumes = _label(i18n.tr(
            "Assumes switches that always work and a crew for every fault.")
            if fault else i18n.tr(
            "The units themselves do not fail when the cause does: they stop, and "
            "run again when it ends."), muted=True)
        lay.addWidget(self.assumes)
        lay.addStretch(1)
        return box

    def _build_buttons(self) -> QHBoxLayout:
        row = QHBoxLayout()
        self.back_button = QPushButton(i18n.tr("Choose Another Pattern"))
        self.back_button.clicked.connect(self._back)
        self.back_button.setVisible(False)
        box = QDialogButtonBox()
        self.place_button = box.addButton(
            i18n.tr("Apply") if self.anchor else i18n.tr("Place in Model"),
            QDialogButtonBox.ButtonRole.AcceptRole)
        self.place_button.setVisible(False)
        c = active_colour()          # the main action; Enter never presses it
        self.place_button.setStyleSheet(
            f"QPushButton:enabled {{ background: {c['selection_bg']}; "
            f"color: {c['selection_text']}; font-weight: bold; }}")
        box.addButton(QDialogButtonBox.StandardButton.Cancel)
        box.accepted.connect(self._accept)
        box.rejected.connect(self.reject)
        row.addWidget(self.back_button)
        row.addStretch(1)
        row.addWidget(box)
        add_help_button(self, row)
        return row

    def _back(self) -> None:
        self._stop_run()
        self._timer.stop()
        self._pages.setCurrentIndex(0)
        self.back_button.setVisible(False)
        self.place_button.setVisible(False)

    # ------------------------------------------------------------------
    # editing
    # ------------------------------------------------------------------

    def _set(self, name: str, new: Any) -> None:
        if not self._filling and self.answers is not None:
            setattr(self.answers, name, new)
            self._changed()

    def _changed(self) -> None:
        """An answer changed: plan and simulate again once typing pauses."""
        self._stop_run()
        self._factor = 1
        self.place_button.setEnabled(False)
        self._timer.start()

    def _rows(self) -> list[int]:
        return sorted({i.row() for i in self.table.selectedIndexes()})

    def _each(self, change: Callable[[Member], Any]) -> None:
        """Change every selected member."""
        assert self.answers is not None
        if self._filling:
            return
        for row in self._rows():
            change(self.answers.members[row])
        self._fill_table(keep=True)
        self._changed()

    def _resize_to(self, count: int) -> None:
        assert self.answers is not None
        a = self.answers
        up = value(a.upstream, self._rbd.rates)
        flows = [value(m.flow, self._rbd.rates) for m in a.members]
        # Loads that share the whole flow evenly go on doing that.
        even = (a.kind == FAULT_ISOLATION and self.anchor is None and up == round(up)
                and a.flow_as == "flow" and sum(flows) == up
                and max(flows) - min(flows) <= 1)
        more_members(a, count)
        if even and up >= count:
            for m, flow in zip(a.members, shares_of(round(up), count)):
                m.flow = str(flow)
        self.goto.setRange(1, count)
        self._fill_table()
        self._pick(min(self._chosen(), count - 1))
        self._changed()

    def _chosen(self) -> int:
        return max(0, self.goto.value() - 1)

    def _life_text(self, m: Member) -> str:
        mean = mean_of(m.life, self._rbd.rates)
        text = short(mean) if mean > 0 else "?"
        linked = next((p for p in m.life.params if "@" in p), "")
        if m.life.code != D_EXPO:
            return f"{text} {i18n.tr(DISTRO_NAMES.get(m.life.code, ''))}"
        return f"{text} {linked}".strip()

    def _fill_table(self, keep: bool = False) -> None:
        assert self.answers is not None
        with QSignalBlocker(self.table):
            self.table.setRowCount(len(self.answers.members))
            for row, m in enumerate(self.answers.members):
                repair = mean_of(m.repair, self._rbd.rates)
                for column, text in enumerate((
                        m.name, self._life_text(m),
                        short(repair) if repair > 0 else "?", m.flow)):
                    item = self.table.item(row, column)
                    if item is None:
                        item = QTableWidgetItem()
                        self.table.setItem(row, column, item)
                        if column >= 2:
                            item.setTextAlignment(Qt.AlignmentFlag.AlignRight
                                                  | Qt.AlignmentFlag.AlignVCenter)
                    item.setText(text)
                    item.setToolTip(text)
        self.of_count.setText(i18n.tr("of {count}").format(count=len(self.answers.members)))
        self._fit_left()
        if not keep:
            self._fill_form()

    def _fit_left(self) -> None:
        """Every heading in full, beside the values of the widest row: the
        left side grows with the language and the font. A long block name does
        not widen it without end; its tooltip has the whole name."""
        header = self.table.horizontalHeader()
        widths = [max(header.sectionSizeHint(n), self.table.sizeHintForColumn(n))
                  for n in range(4)]
        name = max(header.sectionSizeHint(0), min(widths[0], px(150)))
        header.resizeSection(0, name)
        bar = self.table.verticalScrollBar().sizeHint().width()
        self.table.setMinimumWidth(
            name + header.sectionSizeHint(1) + sum(widths[2:]) + bar + px(8))
        self._left.setMinimumWidth(
            max(px(362), self._answers_box.minimumSizeHint().width()) + bar)

    def showEvent(self, event: Any) -> None:              # noqa: N802
        super().showEvent(event)
        if self.answers is not None:                     # its real font is known now
            self._fit_left()

    def _row_picked(self) -> None:
        rows = self._rows()
        if rows:
            current = self.table.currentRow()
            self._pick(current if current in rows else rows[0], from_table=True)
        self._fill_form()

    def _pick(self, index: int, from_table: bool = False) -> None:
        """Fail member `index`, or the common cause, in the diagram."""
        if index != CAUSE:
            with QSignalBlocker(self.goto):
                self.goto.setValue(index + 1)
            if not from_table:
                with QSignalBlocker(self.table):
                    self.table.selectRow(index)
                self._fill_form()
        self.diagram.chosen = index
        self._fill_stages()

    def _fill_form(self) -> None:
        """Show the first selected member; an edit changes all of them."""
        rows = self._rows()
        if self.answers is None or not rows:
            return
        m = self.answers.members[rows[0]]
        self._filling = True
        try:
            self.member_title.setText(
                m.name if len(rows) == 1 else i18n.tr(
                    "{count} selected blocks (showing {name})").format(
                        count=len(rows), name=m.name))
            self._fill_law(m)
            self._fill_repair(m)
            share = self.answers.flow_as == "share"
            self.flow_label.setText(i18n.tr("Flow, % of upstream") if share
                                    else i18n.tr("Flow"))
            self._show(self.flow, m.flow)
            self.flow.setEnabled(m.flow_editable)
            self.pm.setChecked(m.pm)
            self.pm.setEnabled(m.pm_editable)
            self.pm.setToolTip("" if m.pm_editable else i18n.tr(
                "This block's maintenance is set up in the Inspector and is kept."))
            for cell in self.pm_cells:
                cell.setVisible(m.pm and m.pm_editable)
            self._show(self.pm_every, m.pm_every)
            self._show(self.pm_for, m.pm_for)
        finally:
            self._filling = False

    @staticmethod
    def _show(edit: QLineEdit, text: str) -> None:
        if edit.text() != text:       # keeps the cursor where it is
            edit.setText(text)

    def _fill_law(self, m: Member) -> None:
        self.law.clear()
        for code in LAWS:
            self.law.addItem(i18n.tr(DISTRO_NAMES[code]), code)
        if m.life.code not in LAWS:
            self.law.addItem(i18n.tr("{law} (kept as it is)").format(
                law=i18n.tr(DISTRO_NAMES.get(m.life.code, "?"))), m.life.code)
        self.law.setCurrentIndex(self.law.findData(m.life.code))
        expo = m.life.code == D_EXPO
        self.life_as.setEnabled(expo)
        self.life_as.setCurrentIndex(int(expo and self._life_as_rate))
        labels = list(DISTRO_PARAM_LABELS.get(m.life.code, ("", "", "")))
        if expo:
            labels[0] = i18n.tr("Failure rate") if self._life_as_rate \
                else i18n.tr("Mean time to failure")
        for n, (label, edit) in enumerate(zip(self.p_labels, self.p_edits)):
            used = bool(labels[n]) and m.life.code in LAWS and (
                n < (1 if expo else 2) or _set(m.life, n))
            label.setVisible(used)
            edit.setVisible(used)
            label.setText(i18n.tr(labels[n]))
            edit.setAccessibleName(i18n.tr(labels[n]))
            text = m.life.params[n] if n < len(m.life.params) else ""
            self._show(edit, rate_text(text) if expo and n == 0 and self._life_as_rate
                       else text)

    def _fill_repair(self, m: Member) -> None:
        plain = _plain_repair(m.repair)
        self.repair_as.setCurrentIndex(int(self._repair_as_rate))
        self.repair_as.setEnabled(plain)
        self.repair_label.setText(
            i18n.tr("Repair: {law} (kept as it is)").format(
                law=i18n.tr(DISTRO_NAMES.get(m.repair.code, "?"))) if not plain else
            i18n.tr("Repair rate") if self._repair_as_rate else i18n.tr("Mean time to repair"))
        mean = m.repair.params[0] if m.repair.params else ""
        self._show(self.repair, rate_text(mean) if self._repair_as_rate else mean)
        self.repair.setEnabled(plain)
        self.repair_sd.setEnabled(plain and m.repair.code != D_EXPO)
        self._show(self.repair_sd, "" if m.repair.code == D_EXPO else
                   m.repair.params[1] if m.repair.code == D_LOGNORM else "0")

    def _law_picked(self, _index: int) -> None:
        """Another failure law: it starts with the same mean life."""
        code = self.law.currentData()

        def change(m: Member) -> None:
            if m.life.code == code:
                return
            mean = mean_of(m.life, self._rbd.rates)
            mean = mean if mean > 0 else 50_000.0
            m.life = Law(code, {
                D_EXPO: [f"{mean:.6g}"],
                D_WEIBULL: ["2", f"{mean / 0.886226925:.6g}"],   # Γ(1.5)
                D_LOGNORM: [f"{mean:.6g}", f"{mean / 2:.6g}"]}[code])
        if code in LAWS:
            self._each(change)
            self._fill_form()

    def _law_edited(self, n: int, text: str) -> None:
        as_rate = self._life_as_rate and n == 0
        rows = self._rows()
        if self.answers is None or not rows:
            return
        code = self.answers.members[rows[0]].life.code

        def change(m: Member) -> None:
            if m.life.code != code:       # all take the law that is shown
                assert self.answers is not None
                m.life = copy.deepcopy(self.answers.members[rows[0]].life)
            while len(m.life.params) <= n:
                m.life.params.append("0")
            m.life.params[n] = _from_rate(text) if as_rate and code == D_EXPO else text
        self._each(change)

    def _repair_edited(self, _text: str) -> None:
        mean, sd = self.repair.text().strip(), self.repair_sd.text().strip() or "0"
        if self._repair_as_rate:
            mean = _from_rate(mean)

        def change(m: Member) -> None:
            if not _plain_repair(m.repair):
                return
            m.repair = Law(D_EXPO, [mean]) if m.repair.code == D_EXPO \
                else patterns.time_law(mean, sd)
        self._each(change)

    def _pm_clicked(self, on: bool) -> None:
        def change(m: Member) -> None:
            if not m.pm_editable:
                return
            m.pm = on
            if on and not m.pm_every:
                life = mean_of(m.life, self._rbd.rates)
                repair = mean_of(m.repair, self._rbd.rates)
                m.pm_every = f"{life / 5:.3g}" if life > 0 else "1000"
                m.pm_for = f"{repair / 4:.3g}" if repair > 0 else "1"
        self._each(change)
        self._fill_form()

    def _flow_as_changed(self, _index: int) -> None:
        """Amounts <-> per cent, with the same flow."""
        a, new = self.answers, self.flow_as.currentData()
        if a is None or new == a.flow_as:
            return
        up = value(a.upstream, self._rbd.rates)
        for m in a.members:
            now = value(m.flow, self._rbd.rates)
            if m.flow_editable and up > 0 and now == now:
                m.flow = f"{now / up * 100 if new == 'share' else now * up / 100:.10g}"
        a.flow_as = new
        self._fill_table()
        self._changed()

    # ------------------------------------------------------------------
    # the plan, the stages and the quick simulation
    # ------------------------------------------------------------------

    def _replan(self) -> None:
        assert self.answers is not None
        self._timer.stop()
        self._stop_run()
        self.plan = self.quick = None
        problem = ""
        try:
            self.figures = patterns.solve(self.answers, self._rbd.rates)
            self.plan = patterns.plan(self._rbd, self.answers, anchor=self.anchor,
                                      parent=self._level)
        except PatternError as exc:
            problem = i18n.translate_source(str(exc))
            self.figures = self.figures if self.plan is None and not problem else None
        self.place_button.setEnabled(self.plan is not None)
        notes = [i18n.translate_source(n) for n in self.plan.notes] if self.plan else []
        self.message.setText(problem or "\n".join(notes))
        self.message.setVisible(bool(problem or notes))
        self.changes.setText("\n".join(
            i18n.translate_source(c) for c in self.plan.changes) if self.plan else "")
        self._fill_stages()
        self._show_quick()
        if self.plan is not None:
            self._start_run()

    def _fill_stages(self) -> None:
        a, f, chosen = self.answers, self.figures, self.diagram.chosen
        for button in self.stage_buttons:
            self.stage_row.removeWidget(button)
            button.hide()
            button.deleteLater()
        self.stage_buttons = []
        if a is None or f is None or len(f.flows) != len(a.members):
            self.diagram.show_state(None, None, chosen, "failed")
            return
        chosen = min(chosen, len(a.members) - 1)
        found: list[dict[str, Any]] = [
            {"what": "stopped", "at": 0.0, "flow": 0},
            {"what": "back", "at": f.restore, "flow": f.full},
        ] if chosen == CAUSE else stages(a, f, chosen)
        name = "Common_Cause" if chosen == CAUSE else a.members[chosen].name
        words = {"failed": i18n.tr("The whole line is off") if a.kind == FAULT_ISOLATION
                 else i18n.tr("It fails alone"),
                 "stopped": i18n.tr("All units stop"),
                 "isolated": i18n.tr("Isolated: the loads beyond it wait"),
                 "second_feed": i18n.tr("The second feed is on"),
                 "repaired": i18n.tr("Repaired"), "back": i18n.tr("Back in service")}
        for s in found:
            when = i18n.tr("{name} fails").format(name=name) if not s["at"] else \
                i18n.tr("After {time} {units}").format(time=short(s["at"]), units=self.units)
            flow = i18n.tr("Flow {flow} of {full}").format(
                flow=f"{s['flow']:,}", full=f"{f.full:,}")
            button = _StageButton((when, flow, words[s["what"]]))
            button.setStyleSheet(
                f"QPushButton:checked {{ border: 2px solid {active_colour()['accent']}; "
                f"font-weight: bold; }}")
            button.clicked.connect(lambda _=False, w=s["what"]: self._show_stage(w))
            button.setProperty("stage", s["what"])
            self.stage_row.addWidget(button, 1)
            self.stage_buttons.append(button)
        known = [s["what"] for s in found]
        self.diagram.show_state(
            a, f, chosen, self.diagram.stage if self.diagram.stage in known else known[0])
        self._show_stage(self.diagram.stage)

    def _show_stage(self, what: str) -> None:
        self.diagram.stage = what
        for button in self.stage_buttons:
            button.setChecked(button.property("stage") == what)
        self.diagram.update()

    def _start_run(self) -> None:
        self._run = _QuickRun(self, self.plan, self._factor)
        self._run.done.connect(self._run_done)
        self._run.start()
        self._show_quick()

    def _stop_run(self) -> None:
        run, self._run = self._run, None
        if run is not None:
            run.stopped = True
            run.wait(10_000)
            run.deleteLater()

    def _more_runs(self) -> None:
        if self.plan is not None:
            self._stop_run()
            self._factor *= MORE
            self._start_run()

    def _run_done(self, run: Any, result: Any, error: str) -> None:
        if run is not self._run:          # an older one, already replaced
            return
        self._stop_run()
        self.quick = result
        self._show_quick(error)

    def _show_quick(self, error: str = "") -> None:
        q, f = self.quick, self.figures
        self.more.setEnabled(self._run is None and self.plan is not None)
        if q is None or f is None or not q.with_ci > 0:
            self.headline.setText(
                i18n.tr("Simulating…") if self._run is not None else
                i18n.tr("No failures in these runs") if q is not None else "")
            self.detail.setText(i18n.translate_source(error) if error else i18n.tr(
                "Simulate for longer, or use more runs.") if q is not None else "")
        else:
            self._show_result(q)
        self.hand.setText(self._hand_text())

    def _show_result(self, q: patterns.QuickResult) -> None:
        assert self.answers is not None
        fault = self.answers.kind == FAULT_ISOLATION
        amount = f"{abs(q.change):.3g} ± {q.change_ci:.2g}"
        text = i18n.tr("The common cause takes {amount} off the mean flow")
        if fault:
            text = i18n.tr("The isolation time takes {amount} off the mean flow")
            if self.answers.second_feed:
                text = i18n.tr("The second feed adds {amount} to the mean flow, "
                               "isolation time included") if q.change > 0 else i18n.tr(
                    "Isolation takes {amount} off the mean flow, even with the "
                    "second feed")
        self.headline.setText(text.format(amount=amount))
        self.detail.setText("\n".join((
            i18n.tr("Mean flow {flow} of {full} ({percent} %), ± {ci}").format(
                flow=f"{q.with_pattern:,.6g}", full=f"{q.full:,.6g}",
                percent=f"{100 * q.with_pattern / q.full:.4g}", ci=f"{q.with_ci:.2g}"),
            i18n.tr("Without it: {flow}, ± {ci}").format(
                flow=f"{q.without:,.6g}", ci=f"{q.without_ci:.2g}"),
            i18n.tr("{runs} runs of the pattern alone, all blocks new at the start, "
                    "seed {seed}. ± is the 95 % interval.").format(
                        runs=f"{q.runs:,}", seed=q.seed))))

    def _hand_text(self) -> str:
        f, q = self.figures, self.quick
        if f is None:
            return ""
        if f.hand is None:
            return i18n.tr("No figure by hand: {why}. The simulation covers it.").format(
                why=i18n.translate_source(f.no_hand))
        text = i18n.tr("By hand, in the long run: {lost} of {full} lost.").format(
            lost=f"{f.hand:.3g}", full=f"{f.full:,}")
        agrees = q.hand_agrees() if q is not None else None
        if agrees:
            return text + " " + i18n.tr("The two agree.")
        if agrees is False:
            return text + " " + i18n.tr(
                "The simulation differs: it starts with new blocks and covers only "
                "the time you gave.")
        return text

    # ------------------------------------------------------------------
    # closing
    # ------------------------------------------------------------------

    def _accept(self) -> None:
        if self._timer.isActive():
            self._replan()
        if self.plan is None:
            return
        self.result_plan = self.plan
        self.accept()

    def done(self, result: int) -> None:
        self._timer.stop()
        self._stop_run()
        super().done(result)


def _set(law: Law, n: int) -> bool:
    """Whether parameter `n` is given and is not 0."""
    return n < len(law.params) and str(law.params[n]).strip() not in ("", "0", "0.0")


def _plain_repair(law: Law) -> bool:
    """A repair law the mean and ± fields can show in full."""
    return (law.code in (D_FIXED, D_LOGNORM) and not _set(law, 2)
            and not (law.code == D_FIXED and _set(law, 1))
            ) or (law.code == D_EXPO and not _set(law, 1))


def _from_rate(text: str) -> str:
    """The mean for a typed rate; what cannot be one yet stays as typed, so
    that the check names it."""
    try:
        return mean_from_rate(text) if text else ""
    except PatternError:
        return ""


__all__ = ["PatternDialog"]
