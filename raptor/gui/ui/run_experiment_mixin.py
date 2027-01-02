"""Run-experiment ownership: the single writer for every run setting.

Extracted from `main_window.py`, which had grown to 8230 lines and 241
methods. This is the one part of it with a genuinely clean boundary --
everything here is about "what is this run's configuration, and who is
allowed to change it" -- and extracting it is what makes that rule
enforceable rather than aspirational.

It is a MIXIN, not a service class, deliberately. These methods reach
into a dozen pieces of MainWindow state (the model, the undo stack, the
panel, the ribbon's mirror actions, the status bar, the current time
units), and turning them into a collaborator with an eight-argument
injected interface would have moved the coupling rather than removed
it. As a mixin the dependency is still explicit and greppable, but the
file is now readable on its own and `MainWindow` is 390 lines smaller.

The rule this module exists to enforce: exactly ONE writer
(`set_experiment_field`) for trials, termination, statistics start and
the analysis flags, and one mirror sync after every change. The failure
mode it replaces was three editors of the trial count with a
hand-maintained two-way sync, one of which (Project Settings) never
took part.

Collaborators it expects on `self`:
  _rbd, _diagram_dock.view (for the undo stack), _run_panel,
  _run_dock, _run_count_spin, _analysis_actions,
  _report_stream_actions, _statusbar, _inspector, _mark_dirty(),
  _current_units(), _validation_issues(), _sync_dock_toggles()
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import PySide6.QtWidgets
    import raptor.gui.ui.diagram
    import raptor.gui.ui.inspector
    import raptor.gui.ui.run_panel
    import raptor.gui.widgets.ribbon

from PySide6.QtCore import QTimer
from PySide6.QtGui import QAction, QUndoCommand
from PySide6.QtWidgets import QSpinBox

from raptor.core import run_experiment
from raptor.core import run_manifest
from raptor.core.fileio.rbd import RbdFile
from raptor.gui import i18n
from raptor.gui.ui import settings
from raptor.gui.ui.diagram_commands import apply_row_edits
from raptor import __version__


def _engine_version() -> str:
    """The version string recorded in a run manifest, so a result can be
    traced back to the engine that produced it."""
    return f"raptor-studio {__version__}"


#: `SYSTEM_DATA` column -> its human label. Used when a disabled analysis
#: toggle has to explain itself.
_ANALYSIS_LABELS = {
    "weakAnalysis": "Weak Link",
    "costAnalysis": "Cost",
    "capacityAnalysis": "Capacity",
}

#: The ENABLED-state tooltip for each analysis toggle, in full.
#:
#: Authoritative for both the ribbon (at construction) and the unlock
#: path, so re-enabling can never leave a control describing the locked
#: state. The trailing clause is load-bearing: these flags ARE written to
#: the model, because the engine reads them from `SYSTEM_DATA`
#: (`core/engine/load.py:176`). Unlike the Animate toggle they are
#: engineering data, not display state -- which is exactly why they must
#: be locked during a run rather than merely written.
_ANALYSIS_TIPS = {
    "weakAnalysis": "Track per-element state times for the Weak Link "
                    "view — writes this model's settings",
    "costAnalysis": "Accumulate life-cycle cost so the Cost tab "
                    "populates — writes this model's settings",
    "capacityAnalysis": "Record flow/capacity samples for the Capacity "
                        "plot — writes this model's settings",
}


class RunExperimentMixin:
    """Every read and write of the run experiment.

    `MainWindow` inherits this; the methods keep their leading
    underscore so the public surface of the window is unchanged and
    every existing call site and test keeps working untouched."""

    # The interface this mixin expects. Declared rather than left
    # implicit so the contract is visible at the top of the file AND so
    # the type checker can see it -- a mixin that reaches for
    # `self._rbd` without saying so is 40 "has no attribute" errors and
    # a dependency list you only find by reading every method.
    # All are provided by MainWindow; none is defined here.
    if TYPE_CHECKING:      # pragma: no cover - typing only
        _rbd: RbdFile | None
        _diagram_dock: raptor.gui.ui.diagram.DiagramDock
        _inspector: raptor.gui.ui.inspector.InspectorDock
        _statusbar: PySide6.QtWidgets.QStatusBar
        _run_panel: raptor.gui.ui.run_panel.RunPanel
        _run_dock: raptor.gui.ui.run_panel.RunPanelDock
        def _show_panel(self, dock: Any, *, raise_: bool = ...) -> None: ...
        _run_count_spin: QSpinBox
        _analysis_actions: dict[str, QAction]
        _report_stream_actions: dict[str, QAction]
        _ribbon: raptor.gui.widgets.ribbon.Ribbon
        _simulate_page_index: int

        def _mark_dirty(self) -> None: ...
        def _note_run_basis(self) -> None: ...
        def _current_units(self) -> str: ...
        def _validation_issues(self) -> list[str]: ...
        def _run_or_step_active(self) -> bool: ...
        def _carry_validity_across_run_setting_edit(self) -> None: ...
        def _sync_analysis_checkboxes(self) -> None: ...
        def _push_weak_settings(self) -> None: ...
        def _model_is_valid(self) -> bool: ...
        def _run_simulation(self) -> None: ...
        def _validate_model(self, quiet: bool = False) -> Any: ...
        _live_sim_action: QAction

    def _current_experiment(self) -> dict:
        """The open model's experiment, or a fresh default when none is
        open. Always returns a normalised copy, so a caller cannot
        corrupt the stored object by mutating what it is handed."""
        rbd = self._rbd
        if rbd is None:
            return run_experiment.defaults()
        if rbd.experiment is None:
            # No block yet (a legacy .rbd, or a .rbds written before the
            # block existed): derive one from the SYSTEM_DATA columns the
            # legacy format does have, so the model does not silently
            # report defaults that contradict its own row.
            sec = rbd.sections.get("SYSTEM_DATA")
            row = sec.rows[0] if sec and sec.rows else {}
            rbd.experiment = run_experiment.from_system_row(row)
        return run_experiment.normalise(rbd.experiment)

    def _set_recording(self, key: str, value: bool) -> None:
        """One recording/plot toggle -> the experiment, then every mirror
        (the panel's checkboxes, the ribbon's toggles) is re-synced from
        it, so no caller can leave a display out of step with the value
        the run will actually use."""
        if self._rbd is None:
            return
        if self._run_or_step_active() and not getattr(
                self, "_run_own_change", False):
            self._statusbar.showMessage(
                "Run settings are locked while the run is in progress", 6000)
            self._sync_run_mirrors()
            return
        experiment = self._current_experiment()
        if bool(experiment["recording"].get(key)) == bool(value):
            return
        experiment["recording"][key] = bool(value)
        self._rbd.experiment = experiment
        self._sync_run_mirrors()
        self._mark_dirty()

    def _effective_run_interval(self, key: str) -> float:
        """The sampling interval a run will actually use.

        Read from the model with a documented fallback, never from app
        settings: these were global QSettings values, so two models open
        side by side fought over them and neither was written down
        anywhere. `_migrate_run_interval` seeds the open model once from
        whatever the user had tuned, so upgrading does not silently
        change the resolution of anyone's existing runs.
        """
        exp: dict = self._current_experiment()
        try:
            return float(exp["recording"].get(
                key, run_experiment.RUN_DEFAULTS["recording"][key]))
        except (TypeError, ValueError):
            return float(run_experiment.RUN_DEFAULTS["recording"][key])

    def _commit_pending_run_edits(self) -> None:
        """Commit a Run panel spin-box edit before a run/step reads it.

        The panel's numeric fields commit on `editingFinished`; a keyboard
        shortcut or ribbon action (F5, F6, Continue) does not move focus,
        so a value typed but not yet confirmed stayed only in the widget.
        Clear focus and pump the event loop, as the normal Run path does,
        so the model and the session see the number on screen.
        """
        from PySide6.QtWidgets import QApplication
        focused = QApplication.focusWidget()
        if focused is not None:
            focused.clearFocus()
            QApplication.processEvents()

    def _set_exp_field(self, key: str, value) -> None:
        """One experiment field (trials, termination, ...): see
        `_set_exp_fields`."""
        self._set_exp_fields({key: value})

    def _set_exp_fields(self, changes: dict) -> None:
        """Experiment fields (trials, termination, ...) -> the
        experiment, AND into the legacy SYSTEM_DATA columns, as a single
        undoable step however many fields change.

        Both destinations are written because both are read: the engine
        still reads trials/termination/analyses from SYSTEM_DATA (a
        legacy file, or the MCP/API path, sees no experiment block), and
        the recording selection has no legacy column at all. Keeping
        them in step here is what stops the two from drifting -- the
        failure mode that had the run count editable in three places.
        """
        if self._rbd is None:
            return
        if self._run_or_step_active() and not getattr(
                self, "_run_own_change", False):
            self._statusbar.showMessage(
                "Run settings are locked while the run is in progress", 6000)
            self._sync_run_mirrors()
            return
        experiment = self._current_experiment()
        changes = {k: v for k, v in changes.items() if experiment.get(k) != v}
        if not changes:
            return
        # Mark the writes as run-setting writes BEFORE the first undoable
        # command lands: `_mark_dirty` reads this to avoid invalidating a
        # still-good validity answer (see `_carry_validity_across_run_
        # setting_edit`).
        self._in_run_setting_edit = True
        v = self._diagram_dock.view
        old = run_experiment.normalise(self._rbd.experiment)
        experiment.update(changes)
        # The experiment itself is part of the undo step, with the legacy
        # columns below: undoing used to put NumRuns back but leave the
        # experiment (which the panel and the next run read) at the new
        # value, so the model contradicted itself.
        experiment_cmd = _ExperimentCmd(self, old, experiment)
        try:
            sec = self._rbd.sections.get("SYSTEM_DATA")
            if not sec or not sec.rows:
                v._stack.push(experiment_cmd)
                self._mark_dirty()
                return
            row = sec.rows[0]
            wanted = dict(run_experiment.to_system_row(experiment))
            # Run settings are NOT structural: the rule gate would
            # deep-copy the whole model and run every link/block rule
            # twice (before and after) to prove that changing a trial
            # count broke no link -- over a second per edit on a large
            # model. The panel's widgets constrain every value they can
            # write, and `_carry_validity_across_run_setting_edit` still
            # re-checks the SYSTEM_DATA rules afterwards, so an invalid
            # value disables Run rather than being refused here.
            with v._stack.ungated():
                apply_row_edits(v, "SYSTEM_DATA", 0, row, wanted.items(),
                                "Run settings", also=(experiment_cmd,))
            # The ribbon's read-only mirrors show values that came from
            # this row.
            self._sync_run_mirrors()
            self._mark_dirty()
        finally:
            self._in_run_setting_edit = False
        # Changing a run setting cannot break the model's structure, so
        # do not pay for a whole-model re-validation 600 ms later. See
        # `_carry_validity_across_run_setting_edit`.
        self._carry_validity_across_run_setting_edit()

    #: The running batch's early stop, if one is running.
    _early_stop: Any = None

    def _set_stop_when(self, setting: dict) -> None:
        """*Stop early when*, from the Run panel or the Overview. The one run
        setting that may change during a run: it decides only where the batch
        ends, and the run records the setting it ended by."""
        if self._early_stop is not None:
            self._early_stop.setting = dict(setting)
        before = getattr(self, "_run_own_change", False)
        self._run_own_change = True
        try:
            self._set_exp_fields({"stop_when": dict(setting)})
        finally:
            self._run_own_change = before

    def _use_trials(self, runs: int) -> None:
        """The runs an early stop took become the trials. The stop goes off
        with it: left on, that count would be the most any later run gets.
        More trials than now are for a target the run missed: it stays on."""
        experiment = self._current_experiment()
        more = int(runs) > int(experiment["trials"])
        rule = {**experiment["stop_when"], "on": more}
        self._set_exp_fields({"trials": int(runs), "stop_when": rule})

    def _sync_run_mirrors(self) -> None:
        """Push the experiment onto the ribbon's read-only display
        widgets and the run panel, if they exist."""
        experiment = self._current_experiment()
        spin = getattr(self, "_run_count_spin", None)
        if spin is not None and spin.value() != experiment["trials"]:
            spin.blockSignals(True)
            spin.setValue(int(experiment["trials"]))
            spin.blockSignals(False)
        for key, act in (getattr(self, "_analysis_actions", None) or {}).items():
            col = {"weakAnalysis": "weak", "costAnalysis": "cost",
                   "capacityAnalysis": "capacity"}[key]
            want = col in experiment["analyses"]
            if act.isChecked() != want:
                act.blockSignals(True)
                act.setChecked(want)
                act.blockSignals(False)
        for key, act in (getattr(self, "_report_stream_actions", None)
                         or {}).items():
            want = bool(experiment["recording"].get(key, False))
            if act.isChecked() != want:
                act.blockSignals(True)
                act.setChecked(want)
                act.blockSignals(False)
        results = getattr(self, "_results", None)
        if results is not None:
            results.set_stop_when(experiment["stop_when"])
        panel = getattr(self, "_run_panel", None)
        if panel is not None:
            # A push that lands after File > Close must not re-enable the
            # panel: there is no model underneath it any more. This used to
            # depend on event ordering, so a closed window could come back
            # with an editable run panel.
            panel.set_experiment(
                experiment, enabled=self._rbd is not None
                and not getattr(self, "_run_in_progress", False))
            self._sync_run_panel_units()

    def _sync_run_panel_units(self) -> None:
        """Show the model's time unit and system-level values on the panel."""
        panel = getattr(self, "_run_panel", None)
        if panel is None:
            return
        from raptor.api.money import model_currency
        if hasattr(panel, "set_currency"):
            panel.set_currency(model_currency(self._rbd))
        if hasattr(panel, "set_fixed_costs"):
            from raptor.api.fixed_costs import fixed_costs_of
            panel.set_fixed_costs(sum(fixed_costs_of(self._rbd).values()))
        if self._rbd is None:
            # Called during dock setup, before any model is open.
            panel.set_units("", None)
            panel.set_system_config(None)
            if hasattr(panel, "set_importance_blocks"):
                panel.set_importance_blocks(0)
            if hasattr(panel, "set_storage_model"):
                panel.set_storage_model(None, 0)
            return
        units = self._current_units() or ""
        panel.set_units(units, getattr(self._rbd, "display_unit", None))
        sec = self._rbd.sections.get("SYSTEM_DATA")
        if sec and sec.rows:
            from raptor.core.fileio.typed import system_config_from_row
            panel.set_system_config(system_config_from_row(sec.rows[0]))
        else:
            panel.set_system_config(None)
        # The importance cost estimate is per block, so the panel needs the
        # count of the open model. `block_rows` is the same list the
        # analysis walks, so the estimate cannot disagree with the work.
        if hasattr(panel, "set_importance_blocks"):
            from raptor.api.importance import block_rows
            panel.set_importance_blocks(len(block_rows(self._rbd)))
        # The size-on-disk estimate needs how often the model's blocks fail.
        if hasattr(panel, "set_storage_model"):
            from raptor.core.storage_estimate import (block_count,
                                                     cycles_per_time,
                                                     element_count)
            panel.set_storage_model(cycles_per_time(self._rbd)[0],
                                    element_count(self._rbd),
                                    block_count(self._rbd))

    def _migrate_report_stream_settings(self) -> None:
        """Carry an upgrading user's `reports/*` recording choices onto
        the model being opened, ONCE.

        Without this, moving recording out of application settings into
        the model would silently switch every plot OFF for every model a
        returning user opens: their ticked boxes are in a `reports/`
        key that nothing reads any more, and the model's own experiment
        has no record of them. The review named this as the
        highest-probability silent regression in the whole change.

        Guarded by a one-shot marker so a deliberately-cleared recording
        is not re-applied by the next file the user opens, and so a
        SECOND model does not inherit the first's plots.
        """
        if settings.get_bool("experiments/recording_migrated"):
            return
        legacy = {}
        for key in ("event_log", "ao_plot", "capacity_plot", "cost_plot"):
            if settings.contains(f"reports/{key}"):
                legacy[key] = settings.get(f"reports/{key}")
        if legacy and self._rbd is not None:
            experiment = self._current_experiment()
            for key, value in legacy.items():
                experiment["recording"][key] = bool(value)
            self._rbd.experiment = experiment
            self._statusbar.showMessage(
                "Carried your previous plot/report choices onto this model", 6000)
        for key in ("event_log", "ao_plot", "capacity_plot", "cost_plot"):
            settings.remove(f"reports/{key}")
        settings.set_value("experiments/recording_migrated", True)

    def _resolve_run_seed(self) -> int:
        """The seed the run starting now uses (#292): 0 for Raptor 7's
        fixed table. A New run draws one here, once, on the GUI thread;
        the panel keeps it so Seed ▸ Number can repeat that run."""
        seed = run_experiment.resolve_seed(self._current_experiment())
        self._last_run_seed = seed
        panel = getattr(self, "_run_panel", None)
        if seed and panel is not None:
            panel.last_seed = seed
        return seed

    def _build_run_manifest(self, rbd=None, isolation=None,
                            seed: int = 0) -> dict:
        """Freeze what this run is, for the results to carry.

        Built on the calling thread, once, before the engine starts. It
        records the model's ENGINEERING content hash (which deliberately
        excludes the trial count, run length and analysis flags), so
        changing a run setting does not retroactively invalidate results
        already produced, while an actual change to the reliability model
        does. See `core/run_manifest.py` for why the ordering matters.

        A hierarchy run passes its in-memory extract and isolation record:
        the manifest then describes the model that actually ran, and the
        results can never be read as whole-model figures."""
        model = rbd if rbd is not None else self._rbd
        if model is None:
            return {}
        try:
            m = run_manifest.build_manifest(
                model, self._current_experiment(),
                profile=self._run_panel_profile()
                if getattr(self, "_run_panel", None) else "",
                engine_version=_engine_version(), seed=seed)
            if isolation is not None:
                m["isolation"] = isolation.to_dict()
                m["model_name"] = (
                    f"{getattr(self._rbd, 'file_name', '') or '(unnamed)'}"
                    f" / {isolation.hierarchy} (isolated)")
            m["digest"] = run_manifest.manifest_digest(m)
            return m
        except Exception as exc:      # a manifest must never block a run
            self._statusbar.showMessage(
                f"Could not build the run manifest: {exc}", 6000)
            return {}

    def _run_panel_profile(self) -> str:
        panel = getattr(self, "_run_panel", None)
        if panel is None:
            return ""
        try:
            return str(panel._profile.currentData() or "")
        except AttributeError:
            return ""

    def _show_run_panel(self) -> None:
        """Bring the Run panel up.

        The ribbon's read-only trial spinner and the More Steps menu items
        both point here, which is how a value can stay out of the ribbon
        without becoming hard to reach: the control you click is adjacent
        to the setting it stands for, and the panel is where the edit
        happens."""
        dock = getattr(self, "_run_dock", None)
        if dock is None:
            return
        self._show_panel(dock)
        if self._ribbon.tab_bar.currentIndex() != \
                getattr(self, "_simulate_page_index", -1):
            self._ribbon.select_page_index(self._simulate_page_index)
        panel = getattr(self, "_run_panel", None)
        if panel is not None:
            panel.setFocus()

    def _turn_on_and_run(self, keys: list[str]) -> None:
        """A result's "Turn on … and run": switch the run options it needs
        on, as one undo step, and run again."""
        from raptor.api import run_needs
        if self._rbd is None:
            return
        gate = getattr(self, "_simulate_validation_gate", None)
        if callable(gate) and not gate():
            return
        current = self._current_experiment()
        wanted = run_needs.turn_on(current, keys)
        changed = {k: wanted[k] for k in ("analyses", "recording", "importance")
                   if wanted.get(k) != current.get(k)}
        if changed:
            label = run_needs.button_text(*keys).removesuffix(" and run")
            self._set_exp_fields(changed)
            self._statusbar.showMessage(f"{label}: running again (Edit ▸ Undo "
                                        "takes the setting back)", 8000)
        self._run_simulation()

    def _on_panel_experiment(self, experiment: dict) -> None:
        """The panel edited something -> the model, through the one
        writer. The panel is a view; it never touches the row itself, so
        undo, dirty-tracking and the legacy-column mirror all stay in one
        place.

        Run settings are not structural, so this takes the same shortcut
        as `_set_exp_field`: the rule gate would deep-copy the model and
        run every link/block rule twice (about a second on a large model)
        to prove that ticking Weak Link broke no link, and the debounced
        whole-model validation would then run again 600 ms later. The
        SYSTEM_DATA rules are still re-checked, and a value that breaks
        them keeps the full validation queued.
        """
        if self._rbd is None:
            return
        # Through `_set_exp_fields`, the writer with the undo command: this
        # wrote the experiment directly, so a field with no SYSTEM_DATA
        # column (seed, streams, importance, recording) changed with no
        # undo step at all, and Undo skipped it.
        wanted = run_experiment.normalise(experiment)
        current = self._current_experiment()
        changes = {k: v for k, v in wanted.items() if current.get(k) != v}
        if changes:
            self._set_exp_fields(changes)
        self._update_readiness()

    def _on_panel_dependency(self, key: str, label: str) -> None:
        """The panel refused a dependent plot. Say why, and point at the
        fix, rather than silently unticking it."""
        self._statusbar.showMessage(
            f"{label} plot needs the {label} analysis — tick it above "
            f"first", 8000)

    def _sync_run_settings_lock(self, *, announce: bool = True) -> None:
        """Derive the run-settings lock from live state, and apply it.

        DERIVED, not remembered, on purpose. The lock has several entries
        (batch run start, batch run end) and many ways to end a step
        session (finish, terminate, discard-on-edit, Esc, restart).
        Tracking it as a flag is how a control ends up greyed out
        forever after a run that ended oddly; re-reading
        `_run_or_step_active()` every time means the only way to be wrong
        is if the thing being read is wrong.

        Safe to call anywhere, including from inside the run lifecycle's
        own start/end code -- which is why the two wrappers below both
        delegate here rather than each setting the state themselves.
        """
        active = bool(self._run_or_step_active())
        # Two independent reasons the panel must be read-only: a run is in
        # flight, OR there is no model underneath it. The second used to be
        # missing here, so any late call to this method -- it runs off
        # `_validation_timer`, which a queued event can land after File ▸
        # Close -- re-enabled an editable Run panel over an empty window.
        # `_sync_run_mirrors` had the same guard; this is the other entry.
        editable = self._rbd is not None and not active
        panel = getattr(self, "_run_panel", None)
        if panel is not None:
            panel.set_enabled(editable)
        # The ribbon's analysis toggles keep their old rule (a run locks
        # them, nothing else does): with no model open they are inert
        # anyway -- every writer they reach guards on `_rbd` -- and the
        # ribbon snapshot pins their post-close state.
        self._set_analysis_toggles_enabled(not active)
        hide = getattr(self, "_hide_summary_while_stepping", None)
        if hide is not None:
            hide(getattr(self, "_step_session", None) is not None
                 and getattr(self, "_foreground_run", None) is None
                 and not getattr(self, "_run_in_progress", False))
        if active and announce:
            self._statusbar.showMessage(
                "Run settings are locked while the run is in progress")
        # Whether a stepped session exists (and has a later run to Jump to) is part of command availability.
        refresh = getattr(self, "_refresh_commands", None)
        if refresh is not None:
            refresh()

    def _sync_experiment_from_row(self) -> None:
        """Adopt the `SYSTEM_DATA` run fields into the run experiment.

        The chokepoint for a dialog that writes the row directly.

        Project Settings (`dialogs.show_system_config`) is the legacy
        system-settings form and still owns termination, run length,
        statistics start and the analysis flags, so it cannot simply stop
        editing them. But it writes the ROW, while the run panel and the
        ribbon read the EXPERIMENT -- and nothing joined the two. That is
        how the trial count ended up showing 20 in Project Settings and 1
        in the panel at the same time.

        Called after such a dialog commits, so there is exactly one
        direction of flow: row -> experiment -> every mirror. The
        experiment stays the single reader for the run, and the legacy
        columns stay writable for the engine and for older tools.
        """
        if self._rbd is None:
            return
        sec = self._rbd.sections.get("SYSTEM_DATA")
        if not sec or not sec.rows:
            return
        row = sec.rows[0]
        # Only the row-owned fields move; recording, importance, seed and
        # the block-streams choice have no SYSTEM_DATA column and stay as
        # the user set them (#521).
        current = self._current_experiment()
        experiment = run_experiment.with_system_row(current, row)
        # A plot whose analysis is off cannot be collected. The modal path
        # used to carry its tick over unconditionally, leaving a checked
        # plot that produced nothing.
        for plot_key, (need, _label) in run_experiment.RECORDING_REQUIRES.items():
            if need not in experiment["analyses"]:
                experiment["recording"][plot_key] = False
        if experiment == current:
            return
        self._rbd.experiment = experiment
        self._sync_run_mirrors()
        self._update_readiness()

    def _schedule_settings_resync(self, _index: int | None = None) -> None:
        """Queue one resync after an undo/redo (or any stack change).

        The row is the persisted truth; the experiment and every mirror
        must follow it. Deferred one event-loop turn so a macro is fully
        pushed/popped before it is read.
        """
        if getattr(self, "_settings_resync_pending", False):
            return
        self._settings_resync_pending = True
        QTimer.singleShot(0, self._sync_settings_from_model)

    def _sync_settings_from_model(self) -> None:
        self._settings_resync_pending = False
        if getattr(self, "_rbd", None) is None:
            return
        try:
            self._sync_experiment_from_row()
            # Thresholds/metric are not part of the run experiment; read
            # them from the same row, then refresh every consumer.
            self._sync_analysis_checkboxes()
            self._sync_run_panel_units()
            self._push_weak_settings()
            # This resync runs one event-loop turn after every edit, when
            # the model's validity is not known yet, and the debounced
            # validation pass that is about to run ends by updating the
            # readiness line itself. Updating it here as well ran the
            # whole-model validation (an engine load) synchronously after
            # every edit: over a second per edit on a 1,000-block model.
            cached = getattr(self, "_validity_cache", None)
            timer = getattr(self, "_validation_timer", None)
            pending = (timer is not None and timer.isActive()
                       and (cached is None
                            or cached[0] != getattr(self, "_model_revision", 0)))
            if not pending:
                self._update_readiness()
        except RuntimeError:
            # The deferred singleShot can fire after the window's C++
            # widgets were deleted (tests close windows aggressively).
            return

    def _disable_run_panel_for_run(self) -> None:
        """A run has started, so lock the run settings.

        Delegates to `_sync_run_settings_lock`, which derives rather than
        assumes: at this point a run IS active, so the derived answer is
        "locked", and the same call at the end of the run unlocks without
        needing a paired method that has to stay in step with it.
        """
        # Remember exactly what this run is using, so an edit can be told
        # apart from a layout/comment change (and reverted before it lands).
        self._note_run_basis()
        self._sync_run_settings_lock()
        self._update_readiness()

    def _reenable_run_panel(self) -> None:
        self._sync_run_settings_lock()
        self._update_readiness()

    def _set_analysis_toggles_enabled(self, enabled: bool) -> None:
        """Enable/disable the Simulate tab's analysis toggles in step
        with the run panel's Analysis group.

        The same three flags, two places -- so they must move together.
        A disabled toggle says WHY, per the spec requirement that every
        disabled control explain its unmet condition
        (the internal UI blueprint); the reason here is the one
        thing a user cannot guess, because the controls work perfectly
        well the moment the run ends.
        """
        acts = getattr(self, "_analysis_actions", None) or {}
        for col, act in acts.items():
            act.setEnabled(bool(enabled))
            if enabled:
                act.setToolTip(_ANALYSIS_TIPS.get(col, ""))
            else:
                act.setToolTip(
                    f"{_ANALYSIS_LABELS.get(col, col)} analysis is a run "
                    f"setting, so it is locked while a simulation is in "
                    f"progress or a stepped session is open. It applies to "
                    f"the NEXT run.")

    def _update_readiness(self) -> None:
        """The ready / not-ready line, carrying the REASON.

        The spec requires a disabled action to explain itself
        (`blueprint:125`) and a readiness state per the job machine
        (`blueprint:484-491`). A greyed Run button with a generic tooltip
        is what the review called the worst discoverability gap, so the
        reason is computed here and shown, not merely set on a tooltip.
        """
        panel = getattr(self, "_run_panel", None)
        if panel is None:
            return
        if self._rbd is None:
            panel.set_readiness(
                False, "No model open — File ▸ Open or New to begin.")
            return
        # Validity is memoised per model revision and costs nothing when
        # it is already known. Ask for the whole issue LIST only when the
        # model is actually invalid: readiness needs the count, not the
        # list, and rebuilding the list on every Simulate-tab click is
        # what made opening the tab pause on a large model.
        valid = self._model_is_valid()
        issues = [] if valid else self._validation_issues()
        experiment = self._current_experiment()
        trials = int(experiment['trials'])
        trials_label = i18n.tr(
            "%1 trial" if trials == 1 else "%1 trials").replace(
                "%1", f"{trials:,}")
        summary = f"{trials_label} · {self._term_words(experiment)}"
        if getattr(self, "_run_or_step_active", lambda: False)():
            run = getattr(self, "_foreground_run", None)
            stepped = (run is None
                       and getattr(self, "_step_session", None) is not None
                       and not getattr(self, "_run_in_progress", False))
            if stepped:
                panel.set_readiness(
                    False,
                    "■ Step session in progress — Finish or Terminate to "
                    "run again.")
                return
            state = getattr(self, "_bg_state", None) or {}
            paused = bool(run.paused if run is not None
                          else state.get("paused"))
            # Cores stays live on a multi-core batch (`_sync_cores_box`);
            # the banner said every setting was locked beside a Cores hint
            # saying "Takes effect while the run is going".
            cores_live = bool(getattr(self, "_run_in_progress", False)
                              and not state.get("done")
                              and int(state.get("workers", 1)) > 1)
            panel.set_readiness(
                False,
                f"{'⏸ Paused' if paused else '▶ Running'} — {summary}. "
                + ("Run settings except Cores are locked until it finishes."
                   if cores_live else
                   "Run settings are locked until it finishes."))
            return
        if issues:
            # The count and a way to the list -- the Issues list is where
            # problems are read. This line quoted the first one in full,
            # which made the Run panel read like a validation report.
            n = len(issues)
            panel.set_readiness(
                False,
                f"✖ Not ready — the model has {n} problem"
                f"{'s' if n != 1 else ''}. <a href='issues'>Show them</a>",
                link=lambda _href: self._validate_model(quiet=False))
            return
        # DELEGATED (review E-15). This used to report the panel as *not
        # ready* -- a blocking red banner -- while `run_panel`'s field
        # styling drew a red border and explained itself. Same condition,
        # same screen, two severities. `stats_start_is_blocking()` is the
        # severity question, answered once: it is a warning, because the run
        # still executes and still produces numbers.
        from raptor.core.run_experiment import (
            stats_start_is_blocking, stats_start_warning,
        )
        warn = stats_start_warning(experiment)
        # Model warnings are NOT repeated here: they are the Issues list's
        # (the ribbon's Issues button and the status-bar badge). This line
        # is about the RUN -- its size and its own settings.
        # What the run will be, in plain sight (review #286): its size, its
        # scope and its cores -- the two settings that change what the
        # numbers MEAN are named here even with More options closed -- and
        # what it will take on disk. ✔/✖ so the state is not colour alone.
        from raptor.core.storage_estimate import format_bytes
        scope_cores = panel.more_options_summary()
        size = panel.storage_estimate().total_bytes
        # Importance multiplies the work: the line is what a user checks
        # before pressing Run, so it says the total, not just the trials.
        extra = panel.importance_runs()
        if extra:
            summary = summary.replace(
                trials_label,
                i18n.tr("%1 + importance (about %2 runs)").replace(
                    "%1", trials_label).replace("%2", f"{extra:,}"), 1)
        text = f"✔ {i18n.tr('Ready')} · {summary} · {scope_cores}"
        if size:
            text += " · " + i18n.tr("about %1").replace(
                "%1", format_bytes(size))
        text += i18n.full_stop()
        if warn:
            text += i18n.sentence_gap() + i18n.tr("Warning: %1").replace("%1", i18n.tr(warn))
        panel.set_readiness(not (warn and stats_start_is_blocking()), text)

    def _term_words(self, experiment: dict) -> str:
        units = self._current_units() or ""
        t = experiment["termination_type"]
        n = experiment["term_condition"]
        if t == "TimeSim":
            unit = i18n.translate_unit(units) if units else i18n.tr("time units")
            return f"{n:g} {unit}"
        if t == "FailSim":
            return f"{n:g} {i18n.tr('system failures')}"
        return f"{n:g} {i18n.tr('phase cycles')}"

    def _on_run_count_spin_edited(self):
        """Ribbon "Trials" spinner -> the run experiment.

        This used to write `SYSTEM_DATA/NumRuns` directly, which is how
        the same value ended up editable in three places (this spinner,
        Sim Options, and Project Settings) with a hand-maintained
        two-way sync between them -- and Project Settings did not push
        back here at all, so the two could and did drift. There is now
        ONE writer (`_set_exp_field`), and the spinner is one of its
        callers, along with the run panel.

        `editingFinished`, not `valueChanged`, is the signal: a spin box
        emitting on every keystroke would push an undo command per
        digit."""
        if self._rbd is None:
            return
        self._set_exp_field("trials", self._run_count_spin.value())

    def _set_analysis_flag(self, column: str, on: bool, label: str):
        """One analysis toggle -> the run experiment's `analyses` list
        (undoable, and mirrored into the legacy flags by
        `_set_exp_field`).

        Also drives the dependent recording row: turning Capacity off
        while the capacity plot is ticked is exactly the unenforced
        dependency the review found, so it is resolved here -- at the
        point the user acts -- as well as in the command layer.

        Refuses while a run or step session is open. Disabling the
        actions is what stops a *mouse*; this stops everything else, and
        it is the same rule the Run panel already applies to its own
        controls (`RunPanel._emit_change` returns early when disabled).
        A `QAction` disabled via `setEnabled(False)` still emits
        `toggled` if anything sets its checked state in code, and the
        write that follows would raise the edit-during-run guard's modal
        -- the exact "pile of dialogs" this locking exists to remove.
        The checkbox is put back, so the button cannot be left showing
        a state the model does not have.
        """
        if self._rbd is None:
            return
        name = {"weakAnalysis": "weak", "costAnalysis": "cost",
                "capacityAnalysis": "capacity"}.get(column)
        if name is None:
            return
        if self._run_or_step_active():
            # Snap the button back to what the MODEL says, not to `not on`.
            # By the time `toggled` fires, Qt has already set the action to
            # the new value, so `on` is the wrong thing to compare
            # against: the action reads True while the model still reads
            # 0, and reverting to `not on` would leave the control showing
            # a state the model does not have -- and, worse, a later
            # `setChecked` to that same value would then be a no-op and
            # emit nothing, so the toggle would appear stuck off. Reading
            # the experiment keeps the control a mirror of the truth even
            # when it refuses.
            act = (getattr(self, "_analysis_actions", None) or {}).get(column)
            if act is not None:
                want = name in self._current_experiment()["analyses"]
                if act.isChecked() != want:
                    act.blockSignals(True)
                    act.setChecked(want)
                    act.blockSignals(False)
            return
        experiment = self._current_experiment()
        analyses = [a for a in experiment["analyses"] if a != name]
        if on:
            analyses.append(name)
        self._set_exp_field("analyses", analyses)

        if column == "capacityAnalysis" and hasattr(self, "_results"):
            # Capacity plot availability follows the flag live (grey the
            # mode out when the analysis is off).
            self._results.set_capacity_available(on)
        # Drop a now-impossible dependent plot rather than letting the
        # run silently produce nothing.
        dep = {"capacity": ("capacity_plot", "Capacity"),
               "cost": ("cost_plot", "Cost")}.get(name)
        if dep and not on:
            key, label2 = dep
            if experiment["recording"].get(key):
                self._set_recording(key, False)
                self._statusbar.showMessage(
                    f"{label2} plot recording turned off — it needs the "
                    f"{label2} analysis", 6000)
                return
        self._statusbar.showMessage(
            f"{label} analysis {'enabled' if on else 'disabled'} "
            f"for the NEXT run", 6000)


class _ExperimentCmd(QUndoCommand):
    """The run experiment before and after one Run-settings edit."""

    def __init__(self, win: Any, old: dict, new: dict) -> None:
        super().__init__("Run settings")
        self._win, self._old, self._new = win, old, run_experiment.normalise(new)

    def _set(self, experiment: dict) -> None:
        if self._win._rbd is None:
            return
        self._win._rbd.experiment = run_experiment.normalise(experiment)
        self._win._sync_run_mirrors()

    def redo(self) -> None:
        self._set(self._new)

    def undo(self) -> None:
        self._set(self._old)
