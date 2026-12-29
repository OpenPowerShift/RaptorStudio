"""Analyse ▸ What If: compare scenarios with the model, paired (plan 8.2.3).

Each scenario is a name and a list of PATH=VALUE changes. Presets build one
for a block (half the repair time, one more spare, no PM, ...: the levers
Recommend proposes); any change `raptor set` accepts can be typed. Run runs
Base and every scenario with the same seed (`raptor.api.scenarios.compare`)
on a copy and lists each one's value of the chosen measure, the paired change
against Base with its error, the chance it is better, and the change in time
down per outage. The measure starts at the one that answers the model's
question (`runner.lead_metric`). Apply writes the selected scenario into the model as one undo step.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from types import MappingProxyType
from typing import Any

from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QHBoxLayout, QHeaderView, QLabel, QLayout,
    QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from raptor.api.insight.change_story import Change
from raptor.gui.widgets.number_columns import align_number_columns
from raptor.gui import cores
from raptor.gui.i18n import tr, translate_source
from raptor.gui.ui.analysis_dialog import study_seed, AnalysisDialog, Work, trials_box

RESULT_COLUMNS = ("Scenario", "Availability", "Change vs Base", "Chance better",
                  "Change in time down per outage")

#: `runner.LABELS`, spelt here for the translation catalogue, which reads the
#: GUI's own text (a test keeps the two the same).
MEASURES = {
    "availability": "Availability",
    "reliability": "Reliability",
    "mtbde": "Time between outages",
    "mdt": "Time down per outage",
    "capacity_weighted_availability": "Delivered capacity fraction",
    "lost_flow": "Lost flow",
    "grand_total": "Grand total",
}

#: Header tooltips, each with examples (U24).
SCENARIO_TIPS = (
    "A name for the scenario, shown in the results table. Example: Pump_A: one more spare",
    "What to change and its new value, as kind:name.setting=value. Several changes "
    "are separated with ;. Examples:\n"
    "  block:Pump_A.stock=3   (three spares for Pump_A)\n"
    "  pool:Seals.stock=6   (six seals in the pool)\n"
    "  resource:Fitters.units=2   (two fitters)\n"
    "  block:Pump_A.pm_freq=500   (maintenance every 500 hours)\n"
    "The command line's `raptor set` takes the same text.")
RESULT_TIPS = (
    "The scenario; Base is the model as it is",
    "The mean over the trials of the measure chosen above the table, e.g. "
    "availability 99.35 % is up 99.35 % of the time",
    "The measure minus Base's, ± 2 standard errors (about 95 %), in "
    "percentage points for a fraction: +0.40 pts ± 0.10 takes 99.35 % to "
    "99.75 %",
    "The chance that the scenario is really better than Base, from the paired "
    "differences (one-sided t test): 50 % means the trials cannot tell the two "
    "apart; 97.5 % is about two standard errors",
    "The mean time down per outage (MDT) minus Base's, ± 2 standard errors: "
    "negative is shorter outages")


def _change(delta: dict[str, Any] | None, fraction: bool) -> str:
    """"+0.40 pts ± 0.10": a change ± 2 SE, as the caption and Copy give it."""
    from raptor.api.scenarios.runner import plain
    value, sem = (delta or {}).get("mean"), (delta or {}).get("sem")
    if value is None:
        return "—"
    scale = 100 if fraction else 1
    text = plain(scale * value) + (" pts" if fraction else "")
    return text + (f" ± {plain(2 * scale * sem, 2, sign=False)}" if sem else "")


#: Longest error shown in the table; the whole text is in the tooltip.
_ERROR_CHARS = 90


class WhatIfDialog(AnalysisDialog):
    TITLE = "What If"
    #: the measure the reader chose, or None for the comparison's own
    _wanted: str | None = None
    #: the last study's changes, one for each scenario, for the story
    #: (by measure: the story follows the Metric box, as the table does)
    _changes: Mapping[str, Sequence[Change | None]] = MappingProxyType({})
    INTRO = ("Compare changes with this model. Pick a block and a ready-made "
             "change, or type your own, such as <code>block:Pump_A.stock=3</code> "
             "(what to change, then = and the new value). Base and every "
             "scenario run with the same seed, so the difference is measured "
             "pair by pair. Runs on a copy: the model changes only when you "
             "press Apply.")
    FIRST_LABEL = "Running Base"
    SIZE = (1040, 620)

    # ---- inputs: the scenario list --------------------------------------------

    def _preset_row(self) -> QWidget:
        """The block (searchable, scoped to a hierarchy), its ready-made
        changes and the add/remove buttons."""
        from raptor.gui.ui.element_picker import ScopeBox, searchable
        self._block = searchable(QComboBox())
        # The entries are the model's own block names: never translate them
        # (a block called "Run" must stay "Run" for the look-up below).
        self._block.setProperty("raptor_ignore_i18n", True)
        self._block.setMinimumWidth(180)
        self._block.setToolTip("The block the preset changes: type part of a "
                               "name to find it")
        self._scope = ScopeBox(self._win._rbd, self._block, [])
        self._preset = QComboBox()
        self._preset.setMinimumWidth(220)
        self._block.currentTextChanged.connect(self._fill_presets)
        add_preset = QPushButton("Add scenario")
        add_preset.setToolTip("Add a scenario with the preset change for this block")
        add_preset.clicked.connect(self._add_preset)
        add_blank = QPushButton("Add blank")
        add_blank.setToolTip("Add an empty scenario to type changes into")
        add_blank.clicked.connect(lambda: self.add_scenario("Scenario", []))
        remove = QPushButton("Remove")
        remove.clicked.connect(self._remove)
        presets = QWidget()
        row = QHBoxLayout(presets)
        row.setContentsMargins(0, 0, 0, 0)
        # Each control under its own label: "Block" sat over the scope
        # box ("Whole model") and the block picker had none (G46).
        scope_label = QLabel("Scope")
        scope_label.setBuddy(self._scope)
        # The scope box is hidden for a model with no hierarchies.
        scope_label.setVisible(not self._scope.isHidden())
        row.addWidget(scope_label)
        row.addWidget(self._scope)
        block_label = QLabel("Block")
        block_label.setBuddy(self._block)
        row.addWidget(block_label)
        row.addWidget(self._block)
        row.addWidget(QLabel("Change"))
        row.addWidget(self._preset)
        row.addWidget(add_preset)
        row.addSpacing(12)
        row.addWidget(add_blank)
        row.addWidget(remove)
        row.addStretch(1)
        # Enter in the block or change box must not add a scenario (#824).
        from raptor.gui.ui.enter_key import not_on_enter
        not_on_enter(add_preset, add_blank, remove)
        return presets


    def build_inputs(self) -> QLayout:
        win = self._win
        presets = self._preset_row()

        self.scenarios = QTableWidget(0, 2)
        self.scenarios.setHorizontalHeaderLabels(
            ("Scenario", "Changes (separate with ;)"))
        for column, tip in enumerate(SCENARIO_TIPS):
            if (heading := self.scenarios.horizontalHeaderItem(column)) is not None:
                heading.setToolTip(tip)
        self.scenarios.verticalHeader().setVisible(False)
        self.scenarios.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.scenarios.setColumnWidth(0, 240)
        self.scenarios.setMinimumHeight(110)
        self.scenarios.setMaximumHeight(170)

        self.scenarios.itemSelectionChanged.connect(self._scenario_picked)
        # an edited change is no longer the one that was measured
        self.scenarios.itemChanged.connect(lambda _item: self._scenario_picked())

        self._trials = trials_box(win, "Trials for Base and for every scenario (paired)")
        settings = QWidget()
        srow = QHBoxLayout(settings)
        srow.setContentsMargins(0, 0, 0, 0)
        srow.addWidget(QLabel("Trials"))
        srow.addWidget(self._trials)
        srow.addStretch(1)

        layout = QVBoxLayout()
        layout.addWidget(presets)
        layout.addWidget(self.scenarios)
        layout.addWidget(settings)
        self._fill_blocks()
        return layout

    def _fill_blocks(self) -> None:
        rbd = self._win._rbd
        rows = [r for r in (rbd.section("BLOCK_DATA").rows if rbd is not None else [])
                if str(r.get("ID", "0")) != "0"]
        names = [str(r.get("blockName") or r.get("ID")) for r in rows]
        self._block.addItems(names)
        homes: list[int | None] = []
        for r in rows:
            try:
                homes.append(int(float(r.get("ParentId") or 0)))
            except (TypeError, ValueError):
                homes.append(0)
        self._scope.set_homes(homes)
        chosen = self._selected_block()
        if chosen in names:
            self._block.setCurrentIndex(names.index(chosen))
        self._fill_presets(self._block.currentText())

    def _selected_block(self) -> str | None:
        view = self._win._diagram_dock.view
        rbd = self._win._rbd
        for bid, item in getattr(view, "_block_items", {}).items():
            if item.isSelected() and rbd is not None:
                for row in rbd.section("BLOCK_DATA").rows:
                    if str(row.get("ID")) == str(bid):
                        return str(row.get("blockName") or bid)
        return None

    def _fill_presets(self, block: str) -> None:
        from raptor.api.scenarios.recommend import presets
        self._preset.clear()
        if not block or self._win._rbd is None:
            return
        try:
            options = presets(self._win._rbd, block)
        except ValueError:
            options = []
        for label, changes in options:
            self._preset.addItem(label, list(changes))
        self._preset.setEnabled(bool(options))
        if not options:
            self._preset.addItem("no ready-made change for this block")

    def _add_preset(self) -> None:
        changes = self._preset.currentData()
        if changes:
            self.add_scenario(f"{self._block.currentText()}: {self._preset.currentText()}",
                              list(changes))

    def add_scenario(self, name: str, changes: list[str]) -> None:
        row = self.scenarios.rowCount()
        self.scenarios.insertRow(row)
        self.scenarios.setItem(row, 0, QTableWidgetItem(name))
        self.scenarios.setItem(row, 1, QTableWidgetItem("; ".join(changes)))
        self.scenarios.setCurrentCell(row, 1)

    def _remove(self) -> None:
        row = self.scenarios.currentRow()
        if row >= 0:
            self.scenarios.removeRow(row)

    def scenario_list(self) -> list[dict[str, Any]]:
        out = []
        for row in range(self.scenarios.rowCount()):
            name_item, changes_item = self.scenarios.item(row, 0), self.scenarios.item(row, 1)
            name = (name_item.text() if name_item else "").strip() or f"Scenario {row + 1}"
            text = changes_item.text() if changes_item else ""
            changes = [c.strip() for c in text.replace("\n", ";").split(";") if c.strip()]
            out.append({"name": name, "changes": changes})
        return out

    # ---- results -----------------------------------------------------------------

    def _measure_row(self) -> QHBoxLayout:
        """The measure the table and the verdict use. Every run holds them
        all, so a new choice needs no new run."""
        self._measure = QComboBox()
        self._measure.setMinimumWidth(220)
        self._measure.setToolTip(
            "The measure that the table, the sentence and Copy judge the "
            "scenarios on. It starts at the one that answers this model's "
            "question: delivered capacity for a capacity model, Reliability "
            "for a model with mission phases, otherwise Availability")
        self._measure.setEnabled(False)          # filled from the results
        self._measure.activated.connect(self._measure_chosen)
        label = QLabel("Metric")
        label.setBuddy(self._measure)
        row = QHBoxLayout()
        row.addWidget(label)
        row.addWidget(self._measure)
        row.addSpacing(16)
        # in sight, not only in the headings' tooltips
        row.addWidget(QLabel("± is 2 standard errors of the change, about 95 %."))
        row.addStretch(1)
        return row

    def _measure_chosen(self, _index: int) -> None:
        self._wanted = self._measure.currentData()
        if self.result is not None and not self.running():
            row = self.table.currentRow()
            self._fill_results(self.result)
            if self._standing:
                self.caption.setText(
                    f"{translate_source(self._standing)}\n{self.caption.text()}")
            self.table.selectRow(row)
            self.sync_buttons()

    def _fill_measures(self, result: Any) -> str:
        """Offer the measures this result has; the one to show now."""
        from raptor.api.scenarios.runner import LABELS, shown_metrics
        offered = shown_metrics(result)
        lead = getattr(result, "metric", "availability") or "availability"
        # the reader's own choice stays for the next run
        shown = self._wanted if self._wanted in offered else lead
        self._measure.clear()
        for key in offered:
            self._measure.addItem(tr(MEASURES.get(key, LABELS.get(key, key))), key)
        self._measure.setCurrentIndex(self._measure.findData(shown))
        self._measure.setEnabled(len(offered) > 1)
        return shown

    def build_result_area(self) -> QWidget:
        self.table = QTableWidget(0, len(RESULT_COLUMNS))
        self.table.setHorizontalHeaderLabels(
            RESULT_COLUMNS)
        align_number_columns(self.table, range(1, len(RESULT_COLUMNS)))
        for column, tip in enumerate(RESULT_TIPS):
            if (heading := self.table.horizontalHeaderItem(column)) is not None:
                heading.setToolTip(tip)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column in range(1, len(RESULT_COLUMNS)):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        self.table.itemSelectionChanged.connect(self.sync_buttons)
        self.table.itemSelectionChanged.connect(self._result_picked)
        area = QWidget()
        inside = QVBoxLayout(area)
        inside.setContentsMargins(0, 0, 0, 0)
        inside.addLayout(self._measure_row())
        inside.addWidget(self.table, 1)
        return area

    def make_work(self) -> Work | str:
        scenarios = self.scenario_list()
        if not scenarios:
            return "Add a scenario first: pick a block and a change, or Add blank and type one."
        if any(not s["changes"] for s in scenarios):
            empty = next(s["name"] for s in scenarios if not s["changes"])
            return (f"{empty} has no change: type one such as "
                    "block:Pump_A.stock=3, or remove it.")
        trials, workers = self._trials.value(), cores.chosen()

        seed = study_seed(self._win)
        tested: dict[str, list[Change | None]] = {}
        self._changes = tested

        def work(ws, mid, progress, abort):
            from raptor.api.insight.change_story import changes_by_measure
            from raptor.api.scenarios import compare
            from raptor.api.scenarios.runner import shown_metrics
            result = compare(ws, mid, scenarios, trials=trials, workers=workers, seed=seed,
                             timeout_s=24 * 3600.0, progress=progress, abort=abort)
            # the runs go with the private workspace: keep what a story needs
            tested.update(changes_by_measure(ws, result, shown_metrics(result)))
            return result
        return work

    def _build_buttons(self) -> QHBoxLayout:
        from raptor.gui.ui.story_player import play_button
        buttons = super()._build_buttons()
        self._play_btn = play_button(self, self.play_selected)
        buttons.insertWidget(buttons.indexOf(self._copy_btn) + 1, self._play_btn)
        return buttons

    def _selected_change(self) -> Change | None:
        index = self.table.currentRow() - 1          # row 0 is Base
        changes = self._changes.get(self._measure.currentData(), ())
        if (self.result is None or self.running() or getattr(self, "_partial", False)
                or not 0 <= index < len(changes)):
            return None
        return changes[index]

    def sync_buttons(self) -> None:
        super().sync_buttons()
        self._play_btn.setEnabled(self._selected_change() is not None)

    def play_selected(self) -> Any:
        from raptor.gui.ui.story_player import play_change
        change = self._selected_change()
        return play_change(self, change, self._win) if change is not None else None

    def show_result(self, result: Any) -> None:
        self._fill_results(result)
        self._scenario_picked()
        if self.table.currentRow() < 0 and self.table.rowCount() > 1:
            self.table.selectRow(1)

    def _scenario_picked(self) -> None:
        """One selection for the two tables: the results row follows the
        scenario picked above, so Apply writes that one (#721). A scenario
        added or edited since the run has no results row to select."""
        if self.result is None or self.running() or self.table.rowCount() < 2:
            return
        row, listed = self.scenarios.currentRow(), self.scenario_list()
        if not 0 <= row < len(listed):
            return
        measured = [(r["name"], list(r["changes"])) for r in self.result.rows]
        picked = (listed[row]["name"], listed[row]["changes"])
        if row < len(measured) and measured[row] == picked:
            self.table.selectRow(row + 1)
        elif picked in measured:
            self.table.selectRow(measured.index(picked) + 1)
        else:
            self.table.clearSelection()
            self.table.setCurrentCell(-1, -1)
            self.sync_buttons()

    def _result_picked(self) -> None:
        """The other way: a click on a result shows which scenario it is."""
        index, result = self.table.currentRow() - 1, self.result
        if result is None or not 0 <= index < len(result.rows):
            return
        listed = [(s["name"], s["changes"]) for s in self.scenario_list()]
        wanted = (result.rows[index]["name"], list(result.rows[index]["changes"]))
        if wanted in listed:
            row = index if index < len(listed) and listed[index] == wanted \
                else listed.index(wanted)
            if row != self.scenarios.currentRow():
                blocked = self.scenarios.blockSignals(True)
                self.scenarios.setCurrentCell(row, 1)
                self.scenarios.blockSignals(blocked)

    def _fill_results(self, result: Any) -> None:
        """The table and the sentence, both judged on the chosen measure."""
        from raptor.api.scenarios.runner import FRACTIONS, caption_for, plain
        lead = self._fill_measures(result)
        fraction = lead in FRACTIONS
        lead_header = self.table.horizontalHeaderItem(1)
        if lead_header is not None:
            lead_header.setText(tr(MEASURES.get(lead, "Availability")))
        base = (result.base.get("metrics") or {}).get(lead) or {}
        rows: list[tuple[Any, ...]] = [("Base", base.get("mean"), None, None, None, None,
                                        False)]
        for row in result.rows:
            metric = (row.get("metrics") or {}).get(lead) or {}
            mdt = (row.get("metrics") or {}).get("mdt") or {}
            rows.append((row["name"], (metric.get("value") or {}).get("mean"),
                         metric.get("delta"), metric.get("p_better"), mdt.get("delta"),
                         row.get("error"), bool(row.get("no_effect"))))
        units = (self._win._current_units() or "") if hasattr(self._win, "_current_units") else ""
        header = self.table.horizontalHeaderItem(len(RESULT_COLUMNS) - 1)
        if header is not None:
            header.setText(translate_source(
                f"{RESULT_COLUMNS[-1]} ({units})" if units else RESULT_COLUMNS[-1]))
        # the same figures twice when the measure is the time down itself
        self.table.setColumnHidden(len(RESULT_COLUMNS) - 1, lead == "mdt")
        self.table.setRowCount(len(rows))
        for index, (name, value, delta, chance, mdt, error, idle) in enumerate(rows):
            short = error if not error or len(error) <= _ERROR_CHARS else (
                error[:_ERROR_CHARS].rsplit(" ", 1)[0] + " …")
            texts = (name,
                     "—" if value is None else f"{100 * value:.5g} %" if fraction
                     else plain(value, 5, sign=False),
                     ("did not run: " + short) if error else
                     "no effect: identical to Base" if idle else _change(delta, fraction),
                     "—" if chance is None or idle else f"{100 * chance:.0f} %",
                     "—" if idle else _change(mdt, False))
            for column, text in enumerate(texts):
                item = QTableWidgetItem(text)
                if index:
                    tip = "; ".join(result.rows[index - 1]["changes"])
                    item.setToolTip(f"{tip}\n\n{error}" if error else tip)
                self.table.setItem(index, column, item)
        self.caption.setText(f"{caption_for(result, lead)}\n{result.note}")

    def selection(self) -> tuple[Any, str, list[str]] | None:
        result = self.result
        index = self.table.currentRow() - 1          # row 0 is Base
        if result is None or not 0 <= index < len(result.rows):
            return None
        row = result.rows[index]
        if row.get("error") or row.get("no_effect"):
            # nothing to apply: it failed, or it changes nothing
            return None
        return index, row["name"], list(row["changes"])

    def result_text(self) -> str:
        from raptor.api.scenarios.runner import comparison_lines
        return ("\n".join(comparison_lines(self.result, self._measure.currentData()))
                if self.result is not None else "")


def open_whatif(win: Any) -> WhatIfDialog:
    from raptor.gui.ui.analysis_dialog import open_analysis
    dlg = open_analysis(win, WhatIfDialog, "_whatif_dialog")
    assert isinstance(dlg, WhatIfDialog)
    return dlg
