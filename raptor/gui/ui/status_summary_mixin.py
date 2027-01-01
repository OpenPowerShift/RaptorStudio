"""The status-bar readouts: run summary, phase labels and the system swatch.

Expects on `self`: `_statusbar` and the latest report data."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from raptor.gui.ui import phase_scope_text
from raptor.gui.ui.window_support import _NoMinimumWidth

from raptor.gui.ui.qtcompat import req

from PySide6.QtCore import (Qt)
from PySide6.QtWidgets import (
    QLabel, QHBoxLayout,
)



from raptor.api import phase_scope
from raptor.gui import i18n
from raptor.gui.resources.design_tokens import (
    APPENDIX_D_STATE_COLOURS, active_colour,
)


if TYPE_CHECKING:
    # Mixin methods call Qt on `self`; type-check them as a main window.
    from PySide6.QtWidgets import QMainWindow as _Base
    import PySide6.QtGui
    import PySide6.QtWidgets
    import raptor.gui.ui.window_support
else:
    _Base = object


class RunningMeans:
    """Means of some fields over a growing list of runs. Each call reads
    only the runs that are new since the last, so the readouts can follow a
    long batch run by run."""

    def __init__(self, *fields: str) -> None:
        self._fields = fields
        self._rows: Any = None
        self._start()

    def _start(self) -> None:
        self._read = 0
        self._sums = dict.fromkeys(self._fields, 0.0)
        self._counts = dict.fromkeys(self._fields, 0)

    def of(self, rows: Any) -> dict[str, float | None]:
        count = len(rows)       # the engine's thread may be appending
        if rows is not self._rows or count < self._read:
            self._rows = rows
            self._start()
        for row in rows[self._read:count]:
            for name in self._fields:
                value = getattr(row, name)
                if value is not None:
                    self._sums[name] += value
                    self._counts[name] += 1
        self._read = count
        return {name: self._sums[name] / n if (n := self._counts[name])
                else None for name in self._fields}


class StatusSummaryMixin(_Base):
    """The status-bar readouts: run summary, phase labels and the system swatch."""

    if TYPE_CHECKING:      # pragma: no cover - typing only
        # What this mixin needs from the host (checked by mypy, so a typo or a removed
        # member is an error here rather than an AttributeError at run time).
        # `x: Any  # really T | None` marks an attribute the host sets to None first and
        # fills in later: declaring it as `T` would be wrong and `T | None` would force
        # a None check at every use, so it stays Any with its real type noted.
        _SUMMARY_SAMPLES: dict[str, str]
        def _clear_run_eta(self) -> None: ...
        def _set_run_outcome(self, text: str) -> None: ...
        _cycles_label: PySide6.QtWidgets.QLabel
        _live_sim_action: PySide6.QtGui.QAction
        _mission_label: PySide6.QtWidgets.QLabel
        _phase_label: PySide6.QtWidgets.QLabel
        _rbd: Any  # really raptor.core.fileio.rbd.RbdFile | None
        _live_status: raptor.gui.ui.window_support._NoMinimumWidth
        _readouts: raptor.gui.ui.window_support._NoMinimumWidth
        _statusbar: PySide6.QtWidgets.QStatusBar
        _summary_labels: dict[str, PySide6.QtWidgets.QLabel]
        _summary_last: Any  # really tuple[list, str | None] | None
        _summary_units_cache: Any  # really Any | None
        _system_swatch: PySide6.QtWidgets.QLabel

    #: this batch's running means, and the characters each padded figure has
    #: grown to (`_steady`)
    _summary_means: RunningMeans | None = None
    _summary_room: dict[str, int] = {}

    def _ensure_summary_labels(self):
        """Create the permanent status-bar stat readouts once."""
        if hasattr(self, "_summary_labels"):
            return
        from PySide6.QtWidgets import QLabel, QSizePolicy
        self._summary_labels = {}
        # The live system/phase group sits directly beside each other and
        # outside the hideable summary readouts: a Step/Multi/Continue
        # status message hides the summary cells, but the system-status
        # square and the active phase chip must remain visible for the
        # whole phased run, paused or stepping.
        self._live_status = _NoMinimumWidth()
        self._live_status.setSizePolicy(QSizePolicy.Policy.Preferred,
                                        QSizePolicy.Policy.Preferred)
        _live = QHBoxLayout(self._live_status)
        _live.setContentsMargins(4, 0, 4, 0)
        _live.setSpacing(0)
        self._statusbar.addPermanentWidget(self._live_status)
        # System-status square: one small colour swatch replacing the
        # original's per-view status graphics -- any time Show Simulation
        # is on, the current system state is visible at a glance in the
        # status bar. Updated from the engine's live SystemColor (see
        # _update_system_swatch).
        self._system_swatch = QLabel()
        self._system_swatch.setFixedSize(10, 10)
        self._system_swatch.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._system_swatch.setAccessibleName("System status")
        self._system_swatch.setToolTip(
            "Current system status (live):\nGreen = fully working · "
            "Yellow = degraded · Red = fully down · Done = life exhausted")
        # Selector-scoped rule: an unscoped `background: ...` declaration
        # applies to the widget and its logical descendants in Qt's
        # stylesheet engine, and the tooltip window painted for this
        # widget picks that background up -- the swatch's tooltip would
        # be tinted with the current system colour (green/yellow/red box
        # instead of the themed tooltip every other status-bar widget
        # shows). Scoping it to `QLabel` keeps the rule off the tip
        # window.
        self._system_colour = None
        self._paint_system_swatch(APPENDIX_D_STATE_COLOURS["running"])
        self._system_swatch.hide()
        _live.addWidget(self._system_swatch)
        # The active phase channel is next to the swatch (Raptor 7's
        # panels 2/3/4); the mission flag follows it. Hidden until a
        # phased run/FEV is active.
        self._phase_label = QLabel("")
        self._phase_label.setToolTip("Current phase and phase count (live)")
        self._phase_label.setStyleSheet("QLabel { padding: 0 6px; }")
        self._phase_label.setAccessibleName("Active phase")
        self._freeze_status_label(
            self._phase_label, self._PHASE_ROOM)
        self._phase_label.hide()
        _live.addWidget(self._phase_label)
        self._mission_label = QLabel("")
        self._mission_label.setToolTip(
            "Whether the current phase is a mission (time counts toward "
            "mission statistics) or non-mission")
        self._mission_label.setStyleSheet("QLabel { padding: 0 6px; }")
        self._freeze_status_label(self._mission_label, "Nonmission")
        self._mission_label.hide()
        _live.addWidget(self._mission_label)
        self._cycles_label = QLabel("")
        self._cycles_label.setToolTip(
            "Completed phase cycles this run (CycleSim termination "
            "condition)")
        # `QStatusBar QLabel` supplies the colour; no hardcoded bright text.
        self._cycles_label.setStyleSheet("QLabel { padding: 0 6px; }")
        self._freeze_status_label(self._cycles_label,
                                  "999999 cycles completed")
        self._cycles_label.hide()
        _live.addWidget(self._cycles_label)
        # The summary readouts share one container that does not count
        # toward the window's minimum width (they made it 916 px) and is
        # hidden when the window is too narrow for it
        # (`_fit_status_readouts`); the Results panel has the same numbers.
        self._readouts = _NoMinimumWidth()
        self._readouts.setSizePolicy(QSizePolicy.Policy.Preferred,
                                     QSizePolicy.Policy.Preferred)
        _ro = QHBoxLayout(self._readouts)
        _ro.setContentsMargins(0, 0, 0, 0)
        _ro.setSpacing(0)
        self._statusbar.addPermanentWidget(self._readouts)
        # Fixed widths for every live-updating readout: each label keeps
        # the width of its longest plausible rendering, centred inside
        # its cell, so updates don't shift the neighbouring items
        # horizontally. `_freeze_status_label` recomputes on demand
        # (units change per model).
        self._summary_units_cache = None
        # Shown while the Results panel counts some of the phases only
        # (`_mark_status_phases`): these readouts are always of the whole run.
        self._summary_phases = QLabel("")
        self._summary_phases.setStyleSheet(
            "QLabel { padding: 0 6px; font-weight: 600; }")
        self._summary_phases.hide()
        _ro.addWidget(self._summary_phases)
        self._summary_some_phases = False
        self._summary_tips: dict[str, str] = {}
        for key in ("Ao", "MTBDE", "MDT", "R", "G/Y/R"):
            lbl = QLabel("—")
            lbl.setToolTip(
                {"Ao": "Availability — fraction of time at least partially "
                       "working, averaged over the completed runs: the "
                       "same figure as the Overview's Availability card",
                 "MTBDE": "Mean Time Between Downing Events",
                 "MDT": "Mean Down Time per downing event",
                 "R": "Tracked average Reliability — missions completed "
                      "without failure / missions attempted, averaged "
                      "across runs",
                 "Red%": "Percent of time fully down",
                 "G/Y/R": "Average time split: fully working / "
                          "degraded / fully down"}.get(
                    key, "Simulation statistic"))
            _ro.addWidget(lbl)
            self._summary_labels[key] = lbl
            self._summary_tips[key] = lbl.toolTip()
            # The bold status stylesheet first (fixed width must be
            # measured with the font the label will actually render
            # -- freezing with the default weight and then bolding would
            # let the bold glyphs overflow the frozen cell). The colour
            # comes from `QStatusBar QLabel` in the global stylesheet.
            if key != "G/Y/R":
                lbl.setStyleSheet(
                    "QLabel { padding: 0 6px; font-weight: 600; }")
            self._freeze_status_label(
                lbl, self._summary_sample(key, ""))

    def _summary_sample(self, key: str, units: str = "") -> str:
        base = self._SUMMARY_SAMPLES.get(key, "—")
        if key in ("MTBDE", "MDT") and units:
            # the units suffix is appended verbatim to the number
            base = f"{base} {i18n.translate_unit(units)}"
        return base

    def _freeze_status_label(self, lbl, sample: str, pad: int = 16):
        """Pin a status-bar readout to the width of its longest
        plausible rendering so status items don't shift as the live
        values change. Right-aligned inside the frozen cell: with
        centred text a growing number still slides around within its
        own slot, while right-aligned digits stay put, the way every
        right-justified numeric column behaves."""
        from raptor.gui.ui.run_clock import tabular_figures, widest_width
        # Tabular figures: a right-aligned number whose digits change width
        # still wobbles inside its cell.
        tabular_figures(lbl)
        fm = lbl.fontMetrics()
        lbl.setFixedWidth(max(fm.horizontalAdvance(sample),
                              widest_width(fm, sample)) + pad)
        lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

    def _refresh_summary_freeze(self, units: str | None = None) -> None:
        """Re-freeze the units-suffixed readouts (MTBDE/MDT) for a new
        units string; called at model open so the widths are already
        final before any run starts."""
        self._summary_units_cache = units
        for key in ("MTBDE", "MDT"):
            self._freeze_status_label(
                self._summary_labels[key],
                self._summary_sample(key, units or ""))

    def _size_phase_cells(self, phases: list[str]) -> None:
        """Fix the phase and mission cells to the widest words this model
        shows in the language on screen. A cell for any phase name took the
        run clock's room; one for the English words cut longer ones."""
        def widest(label, words) -> str:
            return max(map(i18n.translate_source, words),
                       key=label.fontMetrics().horizontalAdvance)

        self._freeze_status_label(self._phase_label, min(
            widest(self._phase_label, phases), self._PHASE_ROOM,
            key=self._phase_label.fontMetrics().horizontalAdvance))
        self._freeze_status_label(self._mission_label, widest(
            self._mission_label, ("MISSION", "Nonmission")))

    #: The most room the phase cell takes.
    _PHASE_ROOM = "Phase 99/99 · " + "M" * 20

    def _update_phase_labels(self, system_state) -> None:
        """Refresh the cycles / phase-name / MISSION-Nonmission status
        readouts from the engine's live SystemState (Raptor 7's
        status-bar panels 2/3/4). Shown only while a phased model is
        actually simulating; hidden when the model has no phases, when
        idle, or at run end (Raptor 7 clears those panels at batch
        end)."""
        self._ensure_summary_labels()
        rbd = getattr(self, "_rbd", None)
        phase_rows = (rbd.sections.get("PHASES").rows
                      if rbd is not None
                      and rbd.sections.get("PHASES") is not None else [])
        if not phase_rows or system_state is None:
            self._cycles_label.hide()
            self._phase_label.hide()
            self._mission_label.hide()
            return
        try:
            from raptor.core.fileio.typed import system_config_from_row
            cfg = system_config_from_row(
                req(self._rbd).sections["SYSTEM_DATA"].rows[0])
        except (ValueError, KeyError, IndexError, AttributeError):
            cfg = None
        term_type = getattr(cfg, "termination_type", "") if cfg else ""
        if term_type == "CycleSim":
            n = int(getattr(system_state, "term_counter", 0) or 0)
            self._cycles_label.setText(
                f"{n} cycle{'s' if n != 1 else ''} completed")
            self._cycles_label.show()
        else:
            self._cycles_label.hide()
        phase_idx = int(getattr(system_state, "current_phase", 1) or 1)
        if 1 <= phase_idx <= len(phase_rows):
            from raptor.core.fileio.typed import phase_from_row
            phase = phase_from_row(phase_rows[phase_idx - 1])
            if self._phase_label.isHidden():
                self._size_phase_cells([
                    f"Phase {i}/{len(phase_rows)} · "
                    f"{phase_from_row(row).phase_name}"
                    for i, row in enumerate(phase_rows, 1)])
            self._phase_label.setText(
                f"Phase {phase_idx}/{len(phase_rows)} · {phase.phase_name}")
            self._phase_label.setToolTip(
                f"Active phase: {phase.phase_name} "
                f"(phase {phase_idx} of {len(phase_rows)})")
            self._phase_label.show()
        else:
            self._phase_label.hide()
        from raptor.core.engine.system_status import MissionStatus
        self._mission_label.setText(
            "MISSION" if getattr(system_state, "mission_status",
                                 None) is MissionStatus.MISSION
            else "Nonmission")
        self._mission_label.show()

    def _update_phase_labels_from_snapshot(self, snapshot) -> None:
        """Refresh the phase chip from a worker poll's plain tuple:
        `(phase_index, is_mission, cycles_completed)`."""
        if not snapshot:
            return
        from types import SimpleNamespace
        from raptor.core.engine.system_status import MissionStatus
        idx, is_mission, cycles = snapshot
        ph = SimpleNamespace(
            current_phase=idx, term_counter=cycles,
            mission_status=(MissionStatus.MISSION if is_mission
                            else MissionStatus.NON_MISSION))
        self._update_phase_labels(ph)

    def _hide_phase_labels(self) -> None:
        """Batch end / model closed: Raptor 7 clears its cycle and
        phase panels."""
        if getattr(self, "_cycles_label", None) is not None:
            self._cycles_label.hide()
            self._phase_label.hide()
            self._mission_label.hide()

    def _paint_system_swatch(self, fill: str) -> None:
        """Colour the small rounded status chip with a harmonious border.

        The border is a slightly darker shade of the state fill rather than
        a hard-coded near-black outline, and the rule stays scoped to
        `QLabel` so it cannot tint the tooltip window.
        """
        from PySide6.QtGui import QColor
        edge = QColor(fill).darker(135).name()
        self._system_swatch.setStyleSheet(
            f"QLabel {{ background-color: {fill}; "
            f"border: 1px solid {edge}; border-radius: 2px; }}")

    def _update_system_swatch(self, colour, force: bool = False) -> None:
        """Repaint the status-bar system-status chip from a live
        `SystemColor`. Hidden when Show Simulation is off, unless `force`
        (Failure Effects View always shows it)."""
        if colour is None or not (force or self._live_sim_action.isChecked()):
            self._system_colour = None
            self._system_swatch.hide()
            return
        from raptor.core.engine.system_status import SystemColor
        c = active_colour()
        fill = {SystemColor.GREEN: APPENDIX_D_STATE_COLOURS["running"],
                SystemColor.YELLOW: APPENDIX_D_STATE_COLOURS["maintenance"],
                SystemColor.RED: APPENDIX_D_STATE_COLOURS["repairing"],
                SystemColor.DONE: c["muted"]}.get(colour, c["muted"])
        words = {
            SystemColor.GREEN: ("Green", "fully working"),
            SystemColor.YELLOW: ("Yellow", "degraded but working"),
            SystemColor.RED: ("Red", "fully down"),
            SystemColor.DONE: ("Done", "life exhausted"),
        }
        word, meaning = words.get(colour, ("Unknown", "state unavailable"))
        self._system_colour = colour
        self._paint_system_swatch(fill)
        self._system_swatch.setAccessibleName(f"System status: {word}")
        self._system_swatch.setToolTip(
            f"Current system status (live): {word} — {meaning}\n"
            "Green = fully working · Yellow = degraded · Red = fully down · "
            "Done = life exhausted")
        self._system_swatch.show()

    def _reset_status_summary(self):
        """Run starts with the readouts cleared -- no stale values from
        the previous batch."""
        self._ensure_summary_labels()
        self._clear_run_eta()
        self._set_run_outcome("")
        # Nothing to replay for a theme switch any more: these readouts now
        # belong to the run that is finishing, not to a previous batch.
        self._summary_last = None
        self._summary_means = None
        self._summary_room = {}
        for key in ("Ao", "MTBDE", "MDT", "R", "G/Y/R"):
            lbl = self._summary_labels.get(key)
            if lbl is not None:
                base = "G/Y/R" if key == "G/Y/R" else key
                lbl.setText(f"{base} —")

    def _hide_summary_while_stepping(self, stepping: bool) -> None:
        """A debug (step) session hides the batch readouts: they belong to
        the previous batch run, while the canvas and Live Log show the
        single run being stepped (G22: both were on screen, untied).
        They come back as they were when the session ends."""
        labels = getattr(self, "_summary_labels", None)
        if not labels:
            return
        if stepping == bool(getattr(self, "_summary_hidden_for_step", False)):
            return
        self._summary_hidden_for_step = stepping
        self._summary_phases.setVisible(self._summary_some_phases and not stepping)
        if stepping:
            self._summary_shown_before_step = {
                key: not lbl.isHidden() for key, lbl in labels.items()}
            for lbl in labels.values():
                lbl.hide()
            return
        shown = getattr(self, "_summary_shown_before_step", {})
        for key, lbl in labels.items():
            lbl.setVisible(shown.get(key, True))

    def _mark_status_phases(self, scope: str) -> None:
        """Say that the readouts cover all phases while the Results panel's
        cards count only some of them."""
        self._ensure_summary_labels()
        some = self._summary_some_phases = scope != phase_scope.ALL
        self._summary_phases.setText(i18n.tr(phase_scope_text.STATUS_ALL))
        why = i18n.tr(phase_scope_text.STATUS_TIP)
        self._summary_phases.setToolTip(why)
        self._summary_phases.setVisible(some and not getattr(
            self, "_summary_hidden_for_step", False))
        for key, tip in self._summary_tips.items():
            self._summary_labels[key].setToolTip(
                f"{i18n.tr(tip)}\n{why}" if some else i18n.tr(tip))
        fit = getattr(self, "_fit_status_readouts", None)
        if fit is not None:
            fit()           # they need more room, or less

    def _steady(self, key: str, value: float) -> str:
        """*value* to three places, padded with figure spaces to the most
        digits it has had this batch: the readout is right-aligned, so its
        name moved sideways each time a mean crossed 10, 100 or 1,000."""
        text = f"{value:.3f}"
        room = max(len(text), self._summary_room.get(key, 0))
        self._summary_room = {**self._summary_room, key: room}
        return text.rjust(room, "\u2007")

    def _update_status_summary(self, report_data: list, units: str | None,
                               *, final: bool = False):
        """Raptor-style cumulative key statistics, permanently visible in
        the status bar after a run (like the real Simulation view's own
        status readout): Availability, MTBDE, MDT, and % fully down.
        `final`: the batch has ended."""
        self._ensure_summary_labels()
        if not report_data:
            return
        if final:
            # Nothing moves any more, so the padding that kept the names in
            # place is only a gap in front of the figure.
            self._summary_room = {}
        # Kept so a theme switch can re-render the traffic-light dots (their
        # shades differ per theme) without waiting for the next run update.
        self._summary_last = (report_data, units)
        # The status readouts only need the system-level scalars. A
        # `RunBatch`'s compact rows have those; iterating the batch itself
        # would load every run's spooled per-element detail, on every
        # completed run (O(runs x elements) x O(runs)).
        rows = (report_data.compact_rows()
                if hasattr(report_data, "compact_rows") else report_data)
        if self._summary_means is None:
            self._summary_means = RunningMeans(
                "availability", "mtbde", "mdt", "reliability",
                "green_percent", "yellow_percent", "red_percent")
        means = self._summary_means.of(rows)

        c = active_colour()
        u = f" {i18n.translate_unit(units)}" if units else ""
        # Re-freeze the time-dimensioned readouts when the model's own
        # units change (the suffix is part of the frozen sample).
        if units != self._summary_units_cache:
            self._refresh_summary_freeze(units)
        ao, mtbde, mdt = means["availability"], means["mtbde"], means["mdt"]
        red = means["red_percent"]
        green = means["green_percent"]
        yellow = means["yellow_percent"]
        self._summary_labels["Ao"].setText(
            f"Ao {ao:.9f}" if ao is not None else "Ao —")
        # Fixed decimal places (not %g's adaptive significant-digit
        # count) so the number's width and decimal-point position don't
        # jump between updates as the running mean shifts during a live
        # run.
        self._summary_labels["MTBDE"].setText(
            f"MTBDE {self._steady('MTBDE', mtbde)}{u}" if mtbde is not None else "MTBDE —")
        self._summary_labels["MDT"].setText(
            f"MDT {self._steady('MDT', mdt)}{u}" if mdt is not None else "MDT —")
        # Tracked average reliability: the mission-success fraction
        # averaged across completed runs, same number the report's
        # Reliability row averages.
        rel = means["reliability"]
        self._summary_labels["R"].setText(
            f"R {rel:.3f}" if rel is not None else "R —")

        def pct(v):
            # Padded to "100.0%" with figure spaces (a digit's width), so
            # the yellow and red dots stay put as green crosses 10% or 100%.
            if v is None:
                return "—"
            return f"{v:5.1f}%".replace(" ", "\u2007")
        colour_lbl = self._summary_labels.setdefault("G/Y/R", QLabel("—"))
        colour_lbl.setToolTip(
            "Average percent of time fully working / degraded / "
            "fully down, across completed runs")
        # G/Y/R as three coloured dots with their averages. Only the dots
        # carry an inline colour: the figures themselves stay unstyled so
        # they inherit the status bar's text colour, which keeps the
        # readout legible after a theme switch without re-writing the text.
        gy = self._summary_labels["G/Y/R"]
        gy.setTextFormat(Qt.TextFormat.RichText)
        gy.setText(
            f"<span style='color:{c['result_green']};'>●</span>"
            f"<span>{pct(green)}&nbsp;&nbsp;</span>"
            f"<span style='color:{c['result_yellow']};'>●</span>"
            f"<span>{pct(yellow)}&nbsp;&nbsp;</span>"
            f"<span style='color:{c['result_red']};'>●</span>"
            f"<span>{pct(red)}</span>")
        gy.show()

    def _retheme_status_summary(self) -> None:
        """Re-render the traffic-light dots for the current theme.

        The plain readout text follows `QStatusBar QLabel`; only the dot
        shades are chosen per theme, so the last summary is replayed when
        the theme changes."""
        colour = getattr(self, "_system_colour", None)
        swatch = getattr(self, "_system_swatch", None)
        if colour is not None and swatch is not None \
                and not swatch.isHidden():
            from raptor.core.engine.system_status import SystemColor
            c = active_colour()
            fill = {SystemColor.GREEN: APPENDIX_D_STATE_COLOURS["running"],
                    SystemColor.YELLOW: APPENDIX_D_STATE_COLOURS["maintenance"],
                    SystemColor.RED: APPENDIX_D_STATE_COLOURS["repairing"],
                    SystemColor.DONE: c["muted"]}.get(colour, c["muted"])
            self._paint_system_swatch(fill)
        last = getattr(self, "_summary_last", None)
        if last is None or getattr(self, "_summary_hidden_for_step", False):
            return
        self._update_status_summary(*last)
