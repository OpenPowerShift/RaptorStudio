"""The stepping debugger: step, run-to, breakpoints, jump, finish and terminate.

Expects on `self`: `_step_session`, `_rbd`, `_diagram_dock`, `_statusbar` and the run state."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any
import contextlib
import time


from raptor.gui.ui import msgbox
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QApplication,
)

from raptor.core.fileio.typed import system_config_from_row
from raptor.core.engine.step_session import StepSession
from raptor.core.debug.advance import AdvancePolicy, AdvanceResult, advance
from raptor.core.debug.context import at_instant_end
from raptor.core.debug.refs import snapshot_states
from raptor.core.debug.breakpoints import BreakpointPlan
from raptor.core.debug.step_gate import (
    StepGate, begin_fast_handoff, end_fast_handoff)
from raptor.gui.i18n import tr
from raptor.gui.ui.breakpoint_labels import hit_label, name_label
from raptor.gui.ui.live_frames import InputHold, LiveFrames, VisibleSteps
from raptor.gui.ui.window_support import WorkerThread




if TYPE_CHECKING:
    # Mixin methods call Qt on `self`; type-check them as a main window.
    from PySide6.QtWidgets import QMainWindow as _Base
    import PySide6.QtGui
    import PySide6.QtWidgets
    import raptor.gui.ui.diagram
    import raptor.gui.ui.live_log_panel
    import raptor.gui.ui.results
    import raptor.gui.ui.run_panel
else:
    _Base = object


def _event_log_count(logs) -> int:
    """Count log lines that are not synthetic Logpoint rows."""
    return sum(1 for line in logs if "\tLogpoint\t" not in line)


def _advance_session(session, *, plan=None, runtime=None, max_steps=None,
                     target_time=None, until_time_changes=False,
                     should_stop=None, on_step=None):
    """Advance `session` without touching Qt.

    Shared by the Next Time/Multi/Run-To driver and by `Step`'s loop;
    Continue's worker thread calls `core.debug.advance.advance`.
    Returns
    `(outcome, prev_statuses, prev_lines, hits)` where `outcome` is one of
    "end", "breakpoint", "budget" or "stopped"; `prev_statuses` and
    `prev_lines` are from before the advance, so the caller can describe
    the last change, and `hits` holds the breakpoints that fired (if any)."""
    start_time = session.time
    refs = plan.targets() if plan is not None else ()
    runtime = runtime if runtime is not None else {}
    prev_statuses = {b.id: b.op_status for b in session.blocks}
    prev_lines = len(session.logs)
    prev_visible = _event_log_count(session.logs)
    if plan is not None:
        initial = plan.evaluate_kickoff(session, runtime)
        if initial:
            return "breakpoint", prev_statuses, prev_lines, initial
    if target_time is not None and session.time >= target_time:
        return "budget", prev_statuses, prev_lines, []
    while True:
        if should_stop is not None and should_stop():
            return "stopped", prev_statuses, prev_lines, []
        prev_states = snapshot_states(session, refs)
        advanced = session.step()
        if advanced and on_step is not None:
            on_step(session)
        if not advanced:
            return "end", prev_statuses, prev_lines, []
        if plan is not None:
            current = snapshot_states(session, refs)
            hits = plan.evaluate(session, prev_states, current, runtime,
                                 timing="entry")
            if plan.has_instant and at_instant_end(session):
                hits += plan.evaluate(session, prev_states, current,
                                      runtime, timing="instant")
            if hits:
                return "breakpoint", prev_statuses, prev_lines, hits
        if advanced and _event_log_count(session.logs) == prev_visible \
                and target_time is None and max_steps is None:
            # A silent calendar wake does not pause a Next Time/Continue
            # advance, but the breakpoint check above already had its say.
            continue
        if max_steps is not None:
            max_steps -= 1
            if max_steps <= 0:
                return "budget", prev_statuses, prev_lines, []
        if target_time is not None and session.time >= target_time:
            return "budget", prev_statuses, prev_lines, []
        if until_time_changes and session.time > start_time \
                and at_instant_end(session):
            return "budget", prev_statuses, prev_lines, []


def _flow_shown(session: Any) -> tuple[dict, dict] | None:
    """The flow and capacity of each node now, for the canvas; None when the
    model has no capacity analysis. Copies: the engine writes to its own."""
    state = getattr(session, "capacity_state", None)
    if state is None:
        return None
    return dict(state.node_flow), dict(state.node_capacity)


class StepMixin(_Base):
    """The stepping debugger: step, run-to, breakpoints, jump, finish and terminate."""

    if TYPE_CHECKING:      # pragma: no cover - typing only
        # What this mixin needs from the host (checked by mypy, so a typo or a removed
        # member is an error here rather than an AttributeError at run time).
        # `x: Any  # really T | None` marks an attribute the host sets to None first and
        # fills in later: declaring it as `T` would be wrong and `T | None` would force
        # a None check at every use, so it stays Any with its real type noted.
        _STEP_CONTINUE_POLL_MS: int
        def _effective_event_delay(self) -> float: ...
        def _go_faster_tip(self) -> str: ...
        _debug_page_index: int
        _breakpoints_active: bool
        _breakpoint_runtime: dict
        _step_status_text: str
        _foreground_run: Any
        _pause_action: Any
        def _stop_bg_run(self) -> Any: ...
        _step_pause_action: Any
        def _toggle_bg_pause(self) -> None: ...
        def _track_paused_eta(self, paused: bool) -> None: ...
        def _update_readiness(self) -> None: ...
        def _on_step_terminate(self) -> None: ...
        def _show_run_clock(self, mode: str, current: int, total: int, *,
                            done: int | None = ..., complete: bool = ...,
                            t: float | None = ..., eta: str | None = ...,
                            eta_short: str | None = ...) -> None: ...
        def _debug_index(self, refresh: bool = ...) -> Any: ...
        def _units_info(self) -> tuple[str, Any, float]: ...
        def _breakpoint_plan(self) -> BreakpointPlan: ...
        def _seed_breakpoint_runtime(self, plan: BreakpointPlan, session: Any) -> dict: ...
        def _sync_breakpoints_panel(self) -> None: ...
        def _show_breakpoints_dock(self, *, focus: bool = ...) -> None: ...
        def _build_run_manifest(self, rbd: Any = ..., isolation: Any = ..., seed: int = ...) -> dict: ...
        def _clear_run_eta(self) -> None: ...
        def _command_state(self, *, reuse_validity: bool = ...) -> Any: ...
        def _current_experiment(self) -> dict: ...
        _diagram_dock: raptor.gui.ui.diagram.DiagramDock
        def _disable_run_panel_for_run(self) -> None: ...
        def _hide_panel(self, dock: Any) -> None: ...
        def _sync_dock_toggles(self) -> None: ...
        def _show_panel(self, dock: Any, *, raise_: bool = ...) -> None: ...
        _edit_run_abandoned: bool
        def _end_step_session(self, *, clear_sink: bool = ...) -> bool: ...
        _focus_event_action: Any
        _inspector_dock: PySide6.QtWidgets.QDockWidget
        _last_run_model: Any  # really raptor.core.fileio.rbd.RbdFile | None
        _fev_inspector_dock: PySide6.QtWidgets.QDockWidget
        _live_log_dock: PySide6.QtWidgets.QDockWidget
        _live_log_panel: raptor.gui.ui.live_log_panel.LiveLogPanel
        _live_log_session_shown: bool
        _live_log_tree: PySide6.QtWidgets.QTreeWidget
        _live_sim_action: PySide6.QtGui.QAction
        def _leave_fev(self) -> None: ...
        def _on_fev_log_close(self) -> None: ...
        def _begin_step_finish(self, *, announce: bool = ...) -> None: ...
        def _prepare_run_model(self, copy: bool = ...) -> Any: ...
        def _present_run_results(self, event_logs: Any, eor_lines: Any, final_lines: Any, report_data: Any, ao_lines: list[str] | None = ..., cap_lines: list[str] | None = ..., manifest: Any = ...) -> Any: ...
        _rbd: Any  # really raptor.core.fileio.rbd.RbdFile | None
        _ribbon: Any  # really raptor.gui.widgets.ribbon.Ribbon
        def _refresh_commands(self, state: Any = ..., only: set[str] | None = ...) -> None: ...
        def _reset_live_log(self) -> Any: ...
        _results: raptor.gui.ui.results.ResultsDock
        _results_dock: PySide6.QtWidgets.QDockWidget
        _run_panel: raptor.gui.ui.run_panel.RunPanel
        _run_progress: PySide6.QtWidgets.QProgressBar
        _run_progress_label: PySide6.QtWidgets.QLabel
        _run_in_progress: bool
        _run_to_time_spin: PySide6.QtWidgets.QDoubleSpinBox
        _statusbar: PySide6.QtWidgets.QStatusBar
        _step_ao: list[str]
        _step_count_spin: PySide6.QtWidgets.QSpinBox
        _step_continue_state: Any
        _step_continue_thread: Any
        _step_continue_timer: PySide6.QtCore.QTimer
        _step_continue_presenting: bool
        _step_finalize_state: Any
        _step_isolation: Any  # really None
        _step_session: Any
        _step_sink: list
        def _sync_dock_tab_bars(self) -> Any: ...
        def _sync_run_settings_lock(self, *, announce: bool = ...) -> None: ...
        def _update_system_swatch(self, colour: Any, force: bool = ...) -> None: ...
        def _hide_phase_labels(self) -> None: ...
        def _update_phase_labels(self, system_state: Any) -> None: ...
        def _update_phase_labels_from_snapshot(self, snapshot: Any) -> None: ...

    def _ensure_step_session(self, *, show_debug: bool = True):
        """Lazily build the interactive single-run session. Full kickoff
        (resets + synchronous initialization) happens HERE, synchronously,
        without advancing the clock."""
        # A Run-panel field commits on editingFinished; F6/Continue may be
        # triggered by a shortcut or ribbon action without moving focus.
        # Commit the edit before creating the session so its trial count is
        # the number on screen.
        commit_pending = getattr(self, "_commit_pending_run_edits", None)
        if callable(commit_pending):
            commit_pending()
        if getattr(self, "_fev", None) is not None:
            # Stepping is a simulation, so it supersedes Failure Effects
            # View exactly as Run does. Leaving both modes open let a step
            # repaint the canvas while the FEV toggle and panel still
            # claimed to show the FEV state.
            self._leave_fev()
        if self._step_session is None or self._step_sink is None:
            # Step honours the Run panel's scope like Run does: a hierarchy
            # scope steps the isolated extract. The extract keeps the source
            # model's element ids, so the live colours land on the canvas.
            step_model, self._step_isolation = self._prepare_run_model()
            if step_model is None:
                return None
            self._last_run_model = step_model
            self._step_sink = []
            self._step_ao: list[str] = []
            self._results.clear(keep_chart_state=True)   # new debug session: clear stale results
            self._diagram_dock.view.clear_result_overlays()
            self._edit_run_abandoned = False
            # The session spans the configured runs, as Raptor 7's does: Jump goes on to the next run
            # and Finish completes every run that is left.
            self._step_session = StepSession(
                step_model, report_sink=self._step_sink,
                ao_sink=self._step_ao,
                num_runs=int(self._current_experiment()["trials"]),
                seed=self._step_seed())
            self._step_continue_at_run_end = False
            if hasattr(self, "_breakpoint_runtime"):
                self._breakpoint_runtime = {}
            if hasattr(self, "_breakpoints_panel"):
                self._breakpoints_panel.clear_stop()
            sync_panel = getattr(self, "_sync_breakpoints_panel", None)
            if sync_panel is not None:
                sync_panel()
            # A stepped session is a run for as long as it is open -- it
            # holds live engine objects and sits idle between clicks. The
            # run settings lock with it, exactly as for a batch; without
            # this the Simulate tab's Analyses toggles stay live, and each one
            # writes the model and so trips the edit-during-run guard's
            # modal.
            self._disable_run_panel_for_run()
            # A stepped run can be started from any tab (F6), and what it
            # needs next -- Finish, Restart, Terminate, the other steps --
            # is on Debug. Starting one used to leave the ribbon where it
            # was, with nothing on screen to end the session by. Continue
            # passes show_debug=False: while it runs the normal run display
            # stays, and Debug comes forward when it stops (#599).
            if show_debug:
                self._show_debug_page()
                # The breakpoints, the stop reason and the Watch values
                # are what a debug session reads: bring the Breakpoints
                # tab forward in its dock (without taking the keyboard).
                # Continue brings it forward when it stops.
                self._show_breakpoints_dock(focus=False)
        return self._step_session

    def _show_debug_page(self) -> None:
        """Bring the Debug ribbon tab forward (a stepped run is paused)."""
        try:
            self._ribbon.select_page_index(self._debug_page_index)
        except (AttributeError, KeyError):
            pass

    def _show_breakpoint_stop(self, hits, session) -> None:
        """Show the hit in the dock and name it in the status bar."""
        panel = getattr(self, "_breakpoints_panel", None)
        if panel is not None:
            # No sentence: the rule that fired is highlighted in the table,
            # and the status bar names it.
            panel.show_stop("", matched_ids={hit.id for hit in hits})
        self._sync_breakpoints_panel()
        if panel is not None:
            panel.reveal_paused()
        self._name_breakpoint_in_status(hits)

    def _name_breakpoint_in_status(self, hits) -> None:
        """Prefix the step's status text with the breakpoint that fired,
        so the reason for the stop is visible without the dock."""
        if getattr(self, "_statusbar", None) is None or not hits:
            return
        # "Breakpoint 1: Main_Oven entered Failed" -- the rule and what
        # matched, not the step's last change (which may be another
        # element). "; " between rules: a name may contain a comma.
        names = "; ".join(self._hit_status_label(hit) for hit in hits)
        self._step_status(
            getattr(self, "_step_session", None),
            tr("Paused — {names}").format(names=names))

    def _hit_status_label(self, hit) -> str:
        name = self._hit_label_with_name(hit)
        spec = next((s for s in getattr(self, "_breakpoints_specs", [])
                     if s.id == hit.id), None)
        if spec is None or not spec.name.strip():
            return name
        detail = self._hit_detail(hit)
        # What matched, when it is short; a long condition is in the
        # highlighted row of the Breakpoints dock.
        if detail and detail != name and len(detail) <= 60:
            return f"{name}: {detail}"
        return name

    def _step_status(self, session, text: str) -> None:
        """The stepped session's status line.

        The run clock (run N of M, simulated time) stays up, as in an
        ordinary run, and *text* -- what the debugger did -- is its mode
        field. A debug message used to replace the whole line, hiding
        where the run stood."""
        self._step_status_text = text
        show = getattr(self, "_show_run_clock", None)
        if session is None or show is None \
                or getattr(self, "_run_clock", None) is None:
            self._statusbar.showMessage(text)
            return
        show(text, int(getattr(session, "run_index", 0)) + 1,
             max(1, int(getattr(session, "num_runs", 1) or 1)),
             t=float(getattr(session, "time", 0.0)), eta="", eta_short="",
             mode_tip=self._continue_tip())

    def _continue_tip(self) -> str:
        """How to make a Continue in progress go faster ("" at full speed)."""
        if self._step_continue_state is None \
                or not self._effective_event_delay():
            return ""
        return self._go_faster_tip()

    def step_status_text(self) -> str:
        """The status line as the user reads it (tests, accessibility):
        a transient message when one shows, else the run clock."""
        current = self._statusbar.currentMessage()
        if current:
            return current
        clock = getattr(self, "_run_clock", None)
        # Shown, not on screen: a window not yet shown still has a line.
        return clock.text() if clock is not None and not clock.isHidden() \
            else ""

    def _group_for_hit(self, hit):
        return next(
            (g for g in getattr(self, "_breakpoint_groups", [])
             if isinstance(g, dict) and str(g.get("id")) == hit.id), None)

    def _hit_detail(self, hit) -> str:
        spec = next((s for s in getattr(self, "_breakpoints_specs", [])
                     if s.id == hit.id), None)
        if spec is not None:
            return hit_label(hit, spec)
        group = self._group_for_hit(hit)
        if group is not None:
            title = str(group.get("name") or "").strip() or tr("Group")
            return f"{title}: {hit.summary}"
        return hit.summary

    def _hit_label_with_name(self, hit) -> str:
        """The rule's name only: the dock row already shows its condition.

        An unnamed rule's name is its condition (or, for a structured
        rule, what matched), so the note stays short either way."""
        spec = next((s for s in getattr(self, "_breakpoints_specs", [])
                     if s.id == hit.id), None)
        if spec is not None:
            if spec.name.strip():
                return name_label(spec)
            return self._hit_detail(hit)
        group = self._group_for_hit(hit)
        if group is not None:
            title = str(group.get("name") or "").strip() or tr("Group")
            if str(group.get("match", "all")) != "all" and hit.summary:
                # An Any group names the member(s) that fired.
                return f"{title} ({hit.summary})"
            return title
        return hit.summary

    def _breakpoint_message(self, hits, session) -> str:
        """Why the run paused, in one line: which rule, which run, when."""
        run_text = tr("run {run} of {runs}").format(
            run=getattr(session, "run_index", 0) + 1,
            runs=getattr(session, "num_runs", 1))
        if not hits:
            return tr("Paused at t = {time:.3f} ({run})").format(
                time=session.time, run=run_text)
        detail = ", ".join(self._hit_label_with_name(hit) for hit in hits)
        return tr("Paused at breakpoint {detail} — {run}, t = {time:.3f}"
                  ).format(detail=detail, run=run_text, time=session.time)

    def _show_inspector_dock(self) -> None:
        """Bring the Inspector to the front, opening its dock if need be."""
        self._show_panel(self._inspector_dock)

    def _return_to_inspector(self) -> None:
        """Put the Inspector back in front of the panel that covered it. A
        user who hid it, or collapsed its dock, keeps it that way."""
        if not self._inspector_dock.isHidden() \
                and not self._inspector_dock.isFloating():
            self._inspector_dock.raise_()

    def _show_live_log_dock(self, show: bool, *, tabify: bool = True,
                            raise_: bool = True):
        """Swap right-side docks: Live Log during stepping, Inspector
        otherwise. Tabified on the same area so the user's layout is
        preserved. Repeated steps pass `tabify=False, raise_=False`:
        re-tabifying or raising on every event would pull the tab back
        from the Inspector and rebuild tab bars needlessly."""
        if show:
            if tabify or self._live_log_dock.isHidden():
                self._show_panel(self._live_log_dock, raise_=raise_)
            elif raise_:
                self._live_log_dock.raise_()
            self._live_log_session_shown = True
        else:
            self._hide_panel(self._live_log_dock)
            self._return_to_inspector()
        self._refresh_commands(self._command_state(reuse_validity=True),
                               only={"live_session"})

    def _park_session_panels(self) -> None:
        """Hide the panels that only mean something in a mode or a session.
        A restored layout can hold one, even as its own window."""
        for dock in (self._live_log_dock, self._fev_inspector_dock):
            if dock is self._fev_inspector_dock \
                    and getattr(self, "_fev", None) is not None:
                continue
            if dock.isFloating():
                # Docked before it is hidden, or the next Show reopens a
                # window over the Inspector.
                dock.setFloating(False)
            dock.hide()

    def _reset_right_docks(self):
        """The one right-hand dock policy for an unrun/closed session.

        A new or opened model, and the end of a stepped run, bring the
        Inspector back to the front; the Live Log is hidden and emptied
        until a session starts. Other docks are deliberately left alone: a
        user's Results/Run/Explorer arrangement, an Inspector they hid or
        a dock they collapsed is not this method's business."""
        try:
            self._park_session_panels()
            self._reset_live_log()
            self._return_to_inspector()
            self._sync_dock_toggles()
        except RuntimeError:
            pass
        self._live_log_session_shown = False
        self._refresh_commands(self._command_state(reuse_validity=True),
                               only={"live_session"})

    def _on_live_log_row_clicked(self):
        """Focus the canvas on the selected live-log row's element."""
        items = self._live_log_tree.selectedItems()
        if not items:
            return
        item = items[0]
        row_kind = item.text(1).strip()
        name = item.text(2).strip()
        low = row_kind.lower()
        if low == "logpoint":
            # A logpoint row names the rule, not a canvas element; select its
            # breakpoint in the dock when one matches.
            from raptor.core.debug.breakpoints import logpoint_spec_for
            spec = logpoint_spec_for(
                getattr(self, "_breakpoints_specs", []), name)
            if spec is not None:
                self._show_breakpoints_dock(focus=False)
                panel = getattr(self, "_breakpoints_panel", None)
                if panel is not None:
                    panel.select_breakpoint(spec.id)
                message = item.data(3, Qt.ItemDataRole.UserRole) or \
                    item.text(4)
                self._statusbar.showMessage(
                    f"Logpoint: {name} — {str(message).strip()}", 5000)
            else:
                self._statusbar.showMessage(
                    "Logpoint message row — open Breakpoints to see its "
                    "condition", 4000)
            return
        if not name or low in ("system", "trigger", "pool", "capacity"):
            return
        # `_on_result_element_clicked` locates a block or node by name and
        # says so in the status bar when there is no match; a system-level
        # row ("System") simply has nothing to locate.
        for kind in ("block", "node"):
            if self._diagram_dock.view.locate_element(kind, name):
                return
        if low == "hier" and self._diagram_dock.view.locate_element(
                "hier", name):
            return
        self._statusbar.showMessage(
            f"Live log row has no canvas element named '{name}'", 4000)

    def _note_whole_model_tool(self, tool: str) -> None:
        """Failure Effects and the batch tools always use the whole model;
        say so when a hierarchy run scope is selected, rather than leave
        the user to assume they follow it."""
        panel = getattr(self, "_run_panel", None)
        if panel is not None and panel.hierarchy_scope():
            self._statusbar.showMessage(
                f"{tool} uses the whole model; the Run panel's hierarchy "
                "scope applies to Run and Step only", 8000)

    def _step_scope_suffix(self) -> str:
        iso = getattr(self, "_step_isolation", None)
        name = getattr(iso, "hierarchy", "") if iso is not None else ""
        return f" hierarchy “{name}”" if name else ""

    def _refresh_live_step_view(self, session, *, pump: bool = True):
        # Refresh after every step (no throttle -- stepping is user-paced,
        # the whole point is watching each event land).
        live = self._live_sim_action.isChecked()
        if live and not self._diagram_dock.isVisible():
            self._diagram_dock.show()
        # Manual stepping is user-paced: paint the live colours (and
        # cache them for level traversal) even with Animate off. Finishing
        # and terminating clear them explicitly.
        self._diagram_dock.view.update_live_states(
            session.blocks, cap_data=_flow_shown(session),
            model=session.model,
            phase=getattr(getattr(session.cascade, "system_state", None),
                          "current_phase", None))
        # Status-bar system square and active-phase chip track stepping
        # too, including with Animate off (force shows the square without
        # the live-run gate).
        ss = getattr(getattr(session, "cascade", None), "system_state", None)
        self._update_system_swatch(getattr(ss, "color", None), force=True)
        self._update_phase_labels(ss)
        # The Live Log belongs to the stepped session, not to the Animate
        # canvas overlay: show it even when Animate is off, so Step always
        # has an event list to read. Tabify/raise only on the session's
        # first step, so repeated steps do not steal the Inspector tab.
        first_view = not getattr(self, "_live_log_session_shown", False)
        self._show_live_log_dock(True, tabify=first_view,
                                 raise_=first_view)
        if first_view:
            self._live_log_session_shown = True
        # Follows the run being stepped, across run boundaries; the
        # selector keeps the finished runs readable.
        iso = getattr(self, "_step_isolation", None)
        self._live_log_panel.set_scope_note(
            getattr(iso, "hierarchy", None) if iso is not None else None)
        self._live_log_panel.update_session(
            session.finished_logs, session.logs, getattr(session, "num_runs", 1), session.time)
        logs = session.logs
        self._step_status(
            session,
            f"Stepping{self._step_scope_suffix()} · {len(logs)} event-log "
            f"lines{self._phase_status_suffix(session)}")
        # Live progress in the Live Log's title, which its tab and its title
        # bar both show.
        self._live_log_dock.setWindowTitle(
            f"Live Log — t = {session.time:.3f} ({len(logs)} events)")
        if self._results_dock.isVisible() and live \
                and getattr(self, "_foreground_run", None) is None:
            self._results.show_live_logs(
                [lg for lg, _ in session.completed] + [logs],
                session.num_runs)
        self._sync_watch_after_pause()
        if pump:
            # A user action runs this on the GUI thread and wants the
            # repaint now. Continue's poll calls it with pump=False: it
            # returns to the event loop straight after, and pumping inside
            # the presentation would deliver input while the result is
            # still being painted.
            QApplication.processEvents()

    # -- an animated run ------------------------------------------------------
    def _show_batch_live_log(self, run: Any, *, ended: bool = False) -> None:
        """The Live Log of an animated run, with the worker parked. It opens
        once; after that the user may close it or bring the Inspector back."""
        first = not self._live_log_session_shown
        if not (first or ended) \
                and self._live_log_dock.visibleRegion().isEmpty():
            return
        session, panel = run.session, self._live_log_panel
        logs = run.current_log()
        if run.event_logs is not None:
            panel.set_scope_note(getattr(run.isolation, "hierarchy", None))
        panel.set_batch(ended=ended, recorded=run.event_logs is not None)
        if ended and run.event_logs is None:
            return          # the engine has let the last log go: keep the rows
        panel.set_brief(not ended and not run.gate.delay)
        panel.update_session(session.finished_logs, logs, session.num_runs,
                             session.time)
        self._live_log_dock.setWindowTitle(
            f"Live Log — t = {session.time:.3f} ({len(logs)} events)")
        if first:
            self._show_live_log_dock(True)

    def _show_paused_batch(self, run: Any) -> None:
        """The animated run has paused: the debug controls take it over."""
        session, shown = run.session, self._live_log_session_shown
        self._run_in_progress = False
        self._step_isolation = run.isolation
        self._step_sink, self._step_ao = [], []
        self._breakpoint_runtime = {}
        self._step_continue_at_run_end = False
        self._step_session = session
        self._live_log_session_shown = shown
        self._live_log_panel.set_brief(False)
        self._refresh_live_step_view(session, pump=False)
        self._step_status(session, tr("Paused — F9 resumes, Esc stops"))
        self._track_paused_eta(True)
        self._batch_pause_changed()

    def _show_resumed_batch(self) -> None:
        """The animated run goes on by itself, or is ending."""
        self._step_session = None
        self._run_in_progress = True
        self._step_continue_at_run_end = False
        self._step_status_text = ""
        panel = getattr(self, "_breakpoints_panel", None)
        if panel is not None:
            panel.clear_stop()
        self._track_paused_eta(False)
        self._batch_pause_changed()

    def _on_debug_pause(self) -> None:
        """Pause on the Debug tab: a Continue, or the animated run."""
        if self._foreground_run is not None:
            self._toggle_bg_pause()
        else:
            self._stop_bg_run()

    def _name_pause_buttons(self, *, over: bool = False) -> None:
        """What the two Pause buttons do next to an animated run."""
        run = self._foreground_run
        if run is None:
            return
        held = (run.paused or run.pausing) and not over \
            and self._step_continue_state is None
        for action in (self._pause_action, self._step_pause_action):
            action.setText("Resume" if held else "Pause")

    def _batch_pause_changed(self) -> None:
        self._sync_run_settings_lock(announce=False)
        self._sync_breakpoints_panel()
        self._update_readiness()

    def _sync_watch_after_pause(self) -> None:
        sync_panel = getattr(self, "_sync_breakpoints_panel", None)
        if callable(sync_panel):
            try:
                sync_panel()
                return
            except RuntimeError:
                pass
        fn = getattr(self, "_refresh_watch_values", None)
        if callable(fn):
            fn()

    def _describe_and_focus_step(self, session, prev_statuses,
                                 prev_line_count):
        """After one step: status-bar wording for WHAT changed + optional
        canvas centring on that element (Raptor 7's step semantics —
        'advance to the next event that results in a color change')."""
        new_lines = session.logs[prev_line_count:]
        v = self._diagram_dock.view
        target_item = None
        message = None
        focus_index = None
        # The event described is the FIRST new log line of the last instant
        # that is not System bookkeeping: the block that failed, not the
        # nodes that went down with it. At the first instant of a run
        # nothing has happened yet, and the last line sums it up.
        # Keep its absolute index: that exact Live Log row is
        # selected, whether or not the element lives on the canvas level
        # currently shown (a block inside a hierarchy has no current-level
        # item; the row must still be the described one).
        parsed: list[tuple[int, list[str]]] = []
        for offset, line in enumerate(new_lines):
            parts = [p.strip() for p in line.split("\t")]
            if len(parts) >= 4 and parts[1] != "Logpoint":
                parsed.append((prev_line_count + offset,
                               parts))  # time, Kind, Name, Status, [comment]
        described: tuple[int, list[str]] | None = None
        elements = [(index, parts) for index, parts in parsed
                    if parts[1] != "System" and parts[2] != "--"]
        if elements:
            stamp = elements[-1][1][0]
            described = next(e for e in elements if e[1][0] == stamp)
            if stamp == session.logs[0].split("\t")[0].strip():
                described = elements[-1]
        if described is None and parsed:
            # Only System bookkeeping in this step: describe/select the
            # newest one rather than leaving the previous row current.
            described = parsed[-1]
        if described is not None:
            focus_index, parts = described
            kind, name, status = parts[1], parts[2], parts[3]
            message = f"{kind} {name} → {status}"
            # Best effort at centring the canvas: a hierarchy target (or a
            # trigger) simply has no item on the level shown -- do not
            # navigate to find it.
            target_item = self._canvas_item_for_log(kind, name)
        # Fall back to block-status diff when log parsing finds nothing.
        if message is None:
            for b in session.blocks:
                if prev_statuses.get(b.id) != b.op_status:
                    message = (f"{b.name} → "
                               f"{getattr(b.op_status, 'value', b.op_status)}")
                    target_item = v._block_items.get(b.id)
                    focus_index = None
                    break
        if self._focus_event_action.isChecked():
            # Navigate to the level the event actually belongs to. This
            # enters a hierarchy for an inner block/node/event and leaves
            # it again when the next event is at Home or in a sibling.
            navigated = False
            if described is not None:
                navigated = v.locate_log_element(described[1][1],
                                                 described[1][2])
            if not navigated and target_item is not None \
                    and not v.in_full_view(target_item):
                v.centerOn(target_item)
            if focus_index is not None:
                self._live_log_panel.focus_event(focus_index)
        shown = (message or tr("Step")) + self._phase_status_suffix(session)
        self._step_status(session, shown)
        return message

    def _phase_status_suffix(self, session) -> str:
        """Raptor 7 status-bar readout during step sim: current
        phase name + Mission/Non-Mission flag (`SystemState.current_
        phase`/`mission_status`, both live-updated by the engine). Empty
        for a non-phased model -- it's always implicitly "phase 1",
        nothing worth surfacing."""
        phases = getattr(session.model, "phases", None)
        if not phases:
            return ""
        ss = session.cascade.system_state
        idx = ss.current_phase
        name = (phases[idx - 1].phase_name
                if 1 <= idx <= len(phases) else "")
        mission = getattr(ss.mission_status, "value", ss.mission_status)
        label = f'Phase {idx}/{len(phases)}'
        if name:
            label += f' "{name}"'
        return f" — {label} ({mission})"

    def _canvas_item_for_log(self, kind: str, name: str):
        """The canvas item a log row names, by the row's OWN kind. No
        cross-kind fallback: a `Hier` row must not select a same-named
        node, and a Trigger/Pool/System row has no canvas target."""
        v = self._diagram_dock.view
        if kind == "Block":
            return next((it for bid, it in v._block_items.items()
                         if v.blocks[bid].name == name), None)
        if kind == "Node":
            return next((it for nid, it in v._node_items.items()
                         if v.nodes[nid].node_name == name), None)
        if kind == "Event":
            return next((it for eid, it in v._event_items.items()
                         if v.events[eid].name == name), None)
        if kind == "Hier":
            hid = next((h for h in v.hiers if v.hiers[h].name == name), None)
            return v._hier_items.get(hid) if hid is not None else None
        return None

    def _clear_failed_step(self) -> None:
        """A step path failed: drop its live colours and stale Live Log."""
        self._diagram_dock.view.clear_live_states()
        self._reset_live_log()
        self._sync_run_settings_lock()

    def _on_step(self):
        panel = getattr(self, "_breakpoints_panel", None)
        if panel is not None:
            panel.clear_stop()
        if self._rbd is None or self._step_finalize_state is not None \
                or self._step_continue_state is not None \
                or self._step_continue_presenting:
            return
        gate = getattr(self, "_breakpoint_validation_gate", None)
        if callable(gate) and not gate():
            return
        self._step_continue_at_run_end = False
        try:
            session = self._ensure_step_session()
            if session is None:           # isolation refused; user told why
                return
            prev = {b.id: b.op_status for b in session.blocks}
            prev_lines = len(session.logs)
            prev_visible = _event_log_count(session.logs)
            plan = self._breakpoint_plan()
            runtime = self._seed_breakpoint_runtime(plan, session)
            initial = plan.evaluate_kickoff(session, runtime)
            if initial:
                self._refresh_live_step_view(session)
                self._show_breakpoint_stop(initial, session)
                return
            # Step pauses only when system state actually changed (Raptor 7's
            # TimeAdvance `IF SystemStateChange`): silent
            # calendar wakes (GenerateAoPlotData's AoPlotInterval timer,
            # CalculateInterimCost's CostPlotInterval timer) produce no
            # log lines and no pause. Skip them, or Next lands on an
            # AoPlot wake with nothing in the live log -- but a
            # breakpoint still gets the chance to stop on one.
            hits = []
            while True:
                prev_states = snapshot_states(session, plan.targets())
                advanced = session.step()
                if advanced:
                    current = snapshot_states(session, plan.targets())
                    hits = plan.evaluate(session, prev_states, current,
                                         runtime, timing="entry")
                    if plan.has_instant and at_instant_end(session):
                        hits += plan.evaluate(session, prev_states, current,
                                              runtime, timing="instant")
                if hits or not advanced or \
                        _event_log_count(session.logs) > prev_visible:
                    break
            self._refresh_live_step_view(session)
            if not advanced:
                self._end_of_stepped_run(session)
                return
            self._describe_and_focus_step(session, prev, prev_lines)
            if hits:
                self._show_breakpoint_stop(hits, session)
        except Exception:
            import traceback
            QApplication.restoreOverrideCursor()
            msgbox.critical(
                self, "Step Failed",
                "The step could not be executed:\n\n"
                + traceback.format_exc(limit=4))
            self._end_step_session()
            self._reset_live_log()

    def _on_step_change(self):
        """Step to the next system-state change (Raptor 7's Step; `StepSession.step_to_change`)."""
        panel = getattr(self, "_breakpoints_panel", None)
        if panel is not None:
            panel.clear_stop()
        if self._rbd is None or self._step_finalize_state is not None \
                or self._step_continue_state is not None \
                or self._step_continue_presenting:
            return
        gate = getattr(self, "_breakpoint_validation_gate", None)
        if callable(gate) and not gate():
            return
        self._step_continue_at_run_end = False
        try:
            session = self._ensure_step_session()
            if session is None:           # isolation refused; user told why
                return
            prev = {b.id: b.op_status for b in session.blocks}
            prev_lines = len(session.logs)
            plan = self._breakpoint_plan()
            runtime = self._seed_breakpoint_runtime(plan, session)
            initial = plan.evaluate_kickoff(session, runtime)
            if initial:
                self._refresh_live_step_view(session)
                self._show_breakpoint_stop(initial, session)
                return
            # Step-to-change must still see transient breakpoint matches
            # inside the batch, so evaluate after every scheduler entry and
            # stop as soon as a condition fires (or the system change lands).
            cascade = session.cascade
            scheduler = session._driver.scheduler
            checks = (cascade.status_checks
                      if session.time > 0.0 or cascade.status_checks else -1)
            hits = []
            advanced = False
            while True:
                changed = (cascade._system_state_changed
                           or cascade.status_checks != checks)
                nxt = scheduler.next_time()
                if changed and (nxt is None or nxt > scheduler.time):
                    advanced = True
                    break
                prev_states = snapshot_states(session, plan.targets())
                advanced = session.step()
                if not advanced:
                    break
                current = snapshot_states(session, plan.targets())
                hits = plan.evaluate(session, prev_states, current, runtime,
                                     timing="entry")
                if plan.has_instant and at_instant_end(session):
                    hits += plan.evaluate(session, prev_states, current,
                                          runtime, timing="instant")
                if hits:
                    break
            self._refresh_live_step_view(session)
            if not advanced:
                self._end_of_stepped_run(session)
                return
            self._describe_and_focus_step(session, prev, prev_lines)
            if hits:
                self._show_breakpoint_stop(hits, session)
        except Exception:
            import traceback
            QApplication.restoreOverrideCursor()
            msgbox.critical(
                self, "Step Failed",
                "The step could not be executed:\n\n" + traceback.format_exc(limit=4))
            self._end_step_session()
            self._reset_live_log()

    def _advance_until(self, *, max_steps=None, target_time=None,
                       until_time_changes=False):
        """Shared Multi/Run-To/Next-Time driver: steps until whichever
        comes first -- step budget exhausted, breakpoint hit, target
        time reached, the next moment of simulation time is finished
        (`until_time_changes`), or the run ends. Focuses/describes only
        the LAST change (per-event centring during a multi-step would
        be seizure-inducing). Returns True if a breakpoint fired."""
        if self._step_finalize_state is not None \
                or self._step_continue_state is not None \
                or self._step_continue_presenting:
            return False
        gate = getattr(self, "_breakpoint_validation_gate", None)
        if callable(gate) and not gate():
            return False
        panel = getattr(self, "_breakpoints_panel", None)
        if panel is not None:
            panel.clear_stop()
        self._step_continue_at_run_end = False
        session = self._ensure_step_session()
        if session is None:               # isolation refused; user told why
            return False
        plan = self._breakpoint_plan()
        runtime = self._seed_breakpoint_runtime(plan, session)
        outcome, prev_statuses, prev_lines, hits = _advance_session(
            session, plan=plan, runtime=runtime,
            max_steps=max_steps, target_time=target_time,
            until_time_changes=until_time_changes)
        fired = outcome == "breakpoint"
        if outcome == "end":
            self._end_of_stepped_run(session)
        else:
            # Multi/Run-To/Next-Time are one user action: paint and tell
            # the Live Log only the final state. Per-internal-event
            # repaints now that stepping always colours would animate the
            # whole batch and slow it down.
            self._refresh_live_step_view(session)
            self._describe_and_focus_step(
                session, prev_statuses, prev_lines)
            if outcome == "budget" and len(session.logs) == prev_lines:
                if until_time_changes:
                    message = tr("Next Time")
                elif target_time is not None:
                    message = tr("Run to time")
                else:
                    message = tr("Multi")
                self._step_status(session, message)
        if fired:
            # After the description: said before it, the narration of the
            # last change overwrote it and the stop looked unexplained.
            self._show_breakpoint_stop(hits, session)
        return fired

    def _step_seed(self) -> int:
        """The seed saved with the model, so a stepped run shows the trials
        a batch on one core runs. "New each run" steps Raptor 7's own."""
        exp = self._current_experiment()
        return int(exp.get("seed") or 0) if exp.get("seed_mode") == "number" else 0

    def _on_step_next_time(self):
        """"Next Time": several events often share the exact same SimTime
        (simultaneous transitions), so stepping one event at a time
        means clicking through all of them before anything visually new
        happens. This goes to the next moment and stops when
        everything due then is done, or when a breakpoint or the run's end
        intervenes. It used to stop after the first event of that moment,
        showing a state the system is never left in."""
        if self._rbd is None:
            return
        self._advance_until(until_time_changes=True)

    def _on_step_multi(self):
        if self._rbd is None:
            return
        n = self._step_count_spin.value()
        self._advance_until(max_steps=n)

    @staticmethod
    def _note_live_status(state: dict, system_state,
                          t: float | None = None) -> None:
        """Record, as plain data, what the status bar's phase chip and
        system square should show. Called on Continue's worker thread, so
        it only writes the dict; `_show_live_status` paints it."""
        if t is not None:
            state["t"] = t
        if system_state is None:
            return
        from raptor.core.engine.system_status import MissionStatus
        state["phase"] = (
            int(getattr(system_state, "current_phase", 1) or 1),
            getattr(system_state, "mission_status", None)
            is MissionStatus.MISSION,
            int(getattr(system_state, "term_counter", 0) or 0))
        colour = getattr(system_state, "color", None)
        if colour is not None:
            state["system_color"] = colour

    def _show_live_status(self, state: dict) -> None:
        """Paint the latest phase/system snapshot (GUI thread)."""
        snapshot = state.get("phase")
        if snapshot != state.get("shown_phase"):
            state["shown_phase"] = snapshot
            self._update_phase_labels_from_snapshot(snapshot)
        colour = state.get("system_color")
        if colour is not None and colour != state.get("shown_color"):
            state["shown_color"] = colour
            self._update_system_swatch(colour, force=True)

    def _on_step_continue(self, *, max_entries: int | None = None,
                          max_time: float | None = None,
                          cross_runs: bool = False,
                          cross_one: bool = False):
        """Continue: run the stepped session until any enabled breakpoint,
        an optional time/entry limit, the run ends, or Stop is pressed. With
        Animate on it runs at the animation speed, drawn as an animated run
        is; with Animate off it runs at full speed.

        The events and condition checks run on a worker thread (the session is
        not thread-safe); the GUI only reads plain state until the worker
        reports done, then paints the final position."""
        if self._rbd is None or self._step_finalize_state is not None \
                or self._step_continue_state is not None \
                or self._step_continue_presenting:
            return
        gate = getattr(self, "_breakpoint_validation_gate", None)
        if callable(gate) and not gate():
            return
        plan = self._breakpoint_plan()
        session = self._ensure_step_session(show_debug=False)
        if session is None:               # isolation refused; user told why
            return
        resumed_run = False
        if getattr(self, "_step_continue_at_run_end", False) \
                and session.has_next_run:
            session.jump_to_next_run_start()
            self._step_continue_at_run_end = False
            resumed_run = True
        runtime = self._seed_breakpoint_runtime(plan, session)
        if resumed_run:
            plan.begin_run(session, runtime)
        gate = StepGate()
        gate.set_delay(self._effective_event_delay())
        # Setting it also ends an animation delay in progress.
        stop_ev = gate.stop_event
        state = {
            "gate": gate,
            "frames": LiveFrames(self._diagram_dock.view, gate),
            "done": False, "error": None, "result": None,
            "t": session.time, "session": session, "stop_ev": stop_ev,
            "discard": False, "discard_message": None,
            "rbd": self._rbd, "cross_runs": cross_runs,
            "cross_one": cross_one,
            "prev": {b.id: b.op_status for b in session.blocks},
            "prev_lines": len(session.logs),
            "max_entries": max_entries,
            "max_time": max_time,
        }
        # The phase chip and system square follow Continue too: the worker
        # writes plain snapshots, the poll paints them on the GUI thread.
        ss = getattr(getattr(session, "cascade", None), "system_state", None)
        self._note_live_status(state, ss)
        self._step_continue_state = state
        self._run_in_progress = True
        self._disable_run_panel_for_run()
        if hasattr(self, "_breakpoints_panel"):
            self._breakpoints_panel.clear_stop()
        self._sync_breakpoints_panel()
        state["words"] = self._continue_words()
        self._step_status(session, state["words"])
        outside = []
        check_scope = getattr(self, "_breakpoints_outside_scope", None)
        if check_scope is not None:
            outside = check_scope(plan, session)
        if outside:
            message = tr("{count} breakpoint target(s) are outside the run "
                         "scope and will not fire").format(
                             count=len(outside))
            # Noted in the Breakpoints panel for when it is opened or the
            # run stops; it neither opens the dock nor replaces the normal
            # run display (#599).
            panel = getattr(self, "_breakpoints_panel", None)
            if panel is not None:
                panel.show_stop(message)
        warning = getattr(self, "_breakpoint_preflight", lambda: "")()
        if warning:
            panel = getattr(self, "_breakpoints_panel", None)
            if panel is not None:
                panel.show_stop(warning)

        def on_step(s):
            # Park here while the GUI repaints or changes level (see
            # `StepGate`): between steps the session is consistent.
            gate.checkpoint()
            self._note_live_status(
                state, getattr(getattr(s, "cascade", None),
                               "system_state", None), s.time)

        steps = VisibleSteps()

        def pace():
            # The animation delay, after a step that shows.
            if gate.delay and steps.shows(
                    session.time, session.blocks, model=session.model,
                    system_state=getattr(getattr(session, "cascade", None),
                                         "system_state", None)):
                gate.pace()

        def worker():
            try:
                remaining = max_entries
                total_entries = 0
                result = None
                boundaries = 0
                while True:
                    policy = AdvancePolicy(
                        plan=plan, runtime=runtime, stop_event=stop_ev,
                        max_entries=remaining, max_time=max_time,
                        pace=pace, finish_instant=True)
                    result = advance(session, policy, on_step=on_step)
                    total_entries += result.entries
                    if result.reason != "end" or not cross_runs \
                            or not session.has_next_run:
                        break
                    if cross_one and boundaries >= 1:
                        break
                    session.jump_to_next_run_start()
                    boundaries += 1
                    plan.begin_run(session, runtime)
                    kick = plan.evaluate_kickoff(session, runtime)
                    if kick:
                        result = AdvanceResult(
                            "breakpoint", hits=list(kick), runtime=runtime,
                            time=session.time, run=session.run_index + 1,
                            entries=total_entries, log_from=0,
                            breakpoints_off=not plan.specs)
                        break
                    state["prev"] = {
                        b.id: b.op_status for b in session.blocks}
                    state["prev_lines"] = len(session.logs)
                    state["t"] = session.time
                    if remaining is not None:
                        remaining = max(0, remaining - result.entries)
                        if remaining <= 0:
                            result.reason = "entry_limit"
                            break
                result.entries = total_entries
                state["result"] = result
            except Exception as e:
                import traceback
                traceback.print_exc()
                state["error"] = (
                    "".join(traceback.format_exception_only(type(e), e)
                            ).strip()
                    + "\n" + traceback.format_exc(limit=8))
            finally:
                gate.finish()
                end_fast_handoff()
                state["done"] = True

        thread = WorkerThread(target=worker, daemon=True,
                              name="raptor-step-continue")
        self._step_continue_thread = thread
        begin_fast_handoff()
        try:
            thread.start()
        except Exception as e:
            end_fast_handoff()
            self._step_continue_thread = None
            self._step_continue_state = None
            self._run_in_progress = False
            self._sync_run_settings_lock()
            self._sync_breakpoints_panel()
            msgbox.critical(
                self, "Continue Failed",
                f"The Continue worker could not start:\n\n{e}")
            return
        state["input_hold"] = InputHold(gate, state["frames"])
        self._set_continue_poll_interval()
        self._step_continue_timer.start()

    def _continue_words(self) -> str:
        """The status bar's words while Continue runs. With an animation
        speed set they say so: it is why Continue takes its time."""
        delay = self._effective_event_delay()
        if not delay:
            return tr("Continuing — select Pause to pause")
        return tr("Animating at {speed} ev/s — Esc pauses").format(
            speed=f"{1.0 / delay:g}")

    def _set_continue_poll_interval(self) -> None:
        """Look at the worker as often as the canvas is drawn."""
        interval = (int(1000 * LiveFrames.ANIMATED)
                    if self._live_sim_action.isChecked()
                    else self._STEP_CONTINUE_POLL_MS)
        if self._step_continue_timer.interval() != interval:
            self._step_continue_timer.setInterval(interval)

    def _on_step_continue_all(self):
        """Continue across every remaining trial, not just this one."""
        self._on_step_continue(cross_runs=True)

    def _on_step_continue_limits(self):
        """Open the optional time/entry bounds, then Continue."""
        if self._rbd is None:
            return
        from raptor.core.units_conv import display_to_native, native_to_display
        from raptor.gui.ui.advance_dialog import ContinueLimitsDialog
        try:
            units = system_config_from_row(
                self._rbd.sections["SYSTEM_DATA"].rows[0]).units
        except (ValueError, KeyError, IndexError, AttributeError):
            units = ""
        current_native = (self._step_session.time
                          if self._step_session is not None else 0.0)
        current = native_to_display(
            current_native, units, getattr(self._rbd, "display_unit", None))
        display_unit = getattr(self._rbd, "display_unit", None)
        from raptor.gui.ui.modality import exec_dialog
        session = getattr(self, "_step_session", None)
        current_run = (int(getattr(session, "run_index", 0)) + 1
                       if session is not None else 1)
        try:
            num_runs = int(self._current_experiment()["trials"])
        except Exception:
            num_runs = 1
        run_end = None
        try:
            idx = self._debug_index()
            if idx.termination_type == "TimeSim" and idx.run_length > 0:
                run_end = native_to_display(
                    float(idx.run_length), units, display_unit)
        except Exception:
            run_end = None
        dlg = ContinueLimitsDialog(
            self, units=display_unit or units or "time",
            current_time=current, current_run=current_run,
            num_runs=num_runs, run_end=run_end)
        if exec_dialog(dlg) != dlg.DialogCode.Accepted:
            return
        entries, display_target = dlg.limits()
        target = (display_to_native(display_target, units,
                                    getattr(self._rbd, "display_unit", None))
                  if display_target is not None else None)
        cross = dlg.cross_runs()
        self._on_step_continue(max_entries=entries, max_time=target,
                               cross_runs=cross, cross_one=cross)

    def _hold_step_worker(self):
        """Pause a running Continue or animated run at its next step for a
        block of GUI work (a level change) and what it leaves to the event
        loop (`InputHold`); a no-op otherwise."""
        run = getattr(self, "_foreground_run", None)
        state = self._step_continue_state
        hold = (state.get("input_hold") if state is not None
                else run.input_hold if run is not None else None)
        return contextlib.nullcontext() if hold is None else hold.during()

    def _paint_continue_live_states(self, state: dict) -> None:
        """Repaint the canvas from the running session when a picture is
        due: as smoothly as an animated run with Animate on, now and then
        with it off (`LiveFrames`)."""
        session, frames = state.get("session"), state["frames"]
        if session is None or frames.wait(self._live_sim_action.isChecked()):
            return
        with frames.moment() as parked:
            if parked and not state.get("done"):
                frames.draw(
                    session.blocks, model=session.model,
                    system_state=getattr(getattr(session, "cascade", None),
                                         "system_state", None),
                    cap_data=_flow_shown(session))

    def _show_continue_clock(self, state: dict, session: Any) -> None:
        """Where the run stands, as a background run shows it: the run and
        time move on while Continue runs (Continue Runs crosses runs, which
        the start message alone never showed)."""
        run = int(getattr(session, "run_index", 0))
        key = (run, state.get("t"))
        if key == state.get("clock_key"):
            return
        state["clock_key"] = key
        self._show_live_status(state)
        total = max(1, int(getattr(session, "num_runs", 1) or 1))
        show = getattr(self, "_show_run_clock", None)
        if show is not None and not state["stop_ev"].is_set():
            show(getattr(self, "_step_status_text", ""), run + 1, total,
                 t=float(state.get("t") or 0.0), eta="", eta_short="",
                 mode_tip=self._continue_tip())
        if state.get("cross_runs") and total > 1:
            pct = 100 * run // total
            self._run_progress.setValue(pct)
            self._run_progress.setVisible(True)
            self._run_progress_label.setText(f"{pct}%")
            self._run_progress_label.setVisible(True)

    def _step_continue_poll_tick(self):
        """Present a Continue result on the GUI thread, or refresh its clock
        while the worker is still running."""
        state = self._step_continue_state
        if state is None:
            self._step_continue_timer.stop()
            return
        if not state["done"]:
            # Animate and the speed may change while Continue runs.
            state["gate"].set_delay(self._effective_event_delay())
            state["input_hold"].watch_windows()
            self._set_continue_poll_interval()
            words = self._continue_words()
            if words != state["words"]:
                state["words"], state["clock_key"] = words, None
                self._step_status_text = words
            session = state.get("session")
            if session is not None:
                # Parked for all of it: against a busy worker the status
                # bar alone took tens of milliseconds.
                with state["gate"].hold(LiveFrames.PARK_WAIT):
                    self._paint_continue_live_states(state)
                    self._show_continue_clock(state, session)
                    state["frames"].paint_now()
            return
        self._step_continue_timer.stop()
        state["input_hold"].close()
        if state.get("cross_runs"):
            self._run_progress.setVisible(False)
            self._run_progress_label.setVisible(False)
        self._step_continue_thread = None
        self._step_continue_state = None
        self._step_continue_presenting = True
        logged = 0
        try:
            if self._rbd is not state.get("rbd"):
                self._end_step_session()
                self._reset_live_log()
                self._statusbar.showMessage(
                    "Continue discarded — the model changed", 6000)
                return
            if state.get("discard"):
                message = state.get("discard_message") or "Continue stopped"
                self._end_step_session()
                self._reset_live_log()
                self._statusbar.showMessage(message, 6000)
                return
            if state.get("error"):
                self._show_breakpoints_dock(focus=False)
                msgbox.critical(
                    self, "Continue Failed",
                    "The simulation could not be continued:\n\n"
                    + str(state["error"]))
                self._end_step_session()
                self._reset_live_log()
                self._statusbar.showMessage(
                    "Continue failed — see the message above", 6000)
                return
            result = state.get("result")
            session = state["session"]
            if result is None:
                self._end_step_session()
                self._reset_live_log()
                self._statusbar.showMessage("Continue failed — no result", 6000)
                return
            self._breakpoint_runtime = dict(result.runtime or {})
            # Continue has stopped, so the run is paused: its controls are
            # on Debug (it was left alone while the run went on).
            self._show_debug_page()
            logged = len(getattr(result, "logs", None) or ())
            panel = getattr(self, "_breakpoints_panel", None)
            self._step_continue_at_run_end = False
            if result.reason == "end":
                self._refresh_live_step_view(session, pump=False)
                breakpoints_off = bool(
                    getattr(result, "breakpoints_off", False))
                if breakpoints_off:
                    self._show_breakpoints_dock(focus=False)
                    if panel is not None:
                        panel.show_stop(
                            tr("Breakpoints off — ran to the end of run "
                               "{run}").format(run=session.run_index + 1),
                            sticky=True)
                    if session.has_next_run:
                        self._step_continue_at_run_end = True
                    self._step_status(session, tr(
                        "Breakpoints off — ran to the end of the run"))
                    self._refresh_commands()
                    if not session.has_next_run:
                        self._end_of_stepped_run(session, pump=False)
                    return
                if state.get("cross_one") and session.has_next_run:
                    self._show_breakpoints_dock(focus=False)
                    if panel is not None:
                        panel.show_stop(
                            tr("Stopped at the end of run {run} — Continue "
                               "starts run {next}").format(
                                   run=session.run_index + 1,
                                   next=session.run_index + 2))
                    self._step_continue_at_run_end = True
                    self._step_status(
                        session, tr("Stopped at the end of the run"))
                    self._refresh_commands()
                    return
                if session.has_next_run:
                    self._show_breakpoints_dock(focus=False)
                    if panel is not None:
                        panel.show_stop(
                            tr("Reached the end of run {run} — Continue "
                               "starts run {next}").format(
                                   run=session.run_index + 1,
                                   next=session.run_index + 2))
                    self._step_continue_at_run_end = True
                    self._step_status(
                        session, tr("Stopped at the end of the run"))
                    self._refresh_commands()
                    return
                if panel is not None:
                    # Say why Continue ended, as the breakpoints-off path
                    # does: no breakpoint fired before the last run ended.
                    panel.show_stop(
                        tr("No breakpoint fired — ran to the end of run "
                           "{run}, the last run").format(
                               run=session.run_index + 1),
                        sticky=True)
                self._end_of_stepped_run(session, pump=False)
                return
            self._refresh_live_step_view(session, pump=False)
            self._describe_and_focus_step(
                session, state.get("prev") or {},
                int(state.get("prev_lines") or 0))
            if result.reason == "breakpoint":
                self._show_breakpoints_dock(focus=False)
                if panel is not None:
                    panel.show_stop(
                        "", matched_ids={hit.id for hit in result.hits})
                    panel.reveal_paused()
                self._name_breakpoint_in_status(result.hits)
            elif result.reason == "cancelled":
                self._show_breakpoints_dock(focus=False)
                if panel is not None:
                    panel.show_stop(
                        tr("Paused — t = {time:.3f}. Select Continue to "
                           "resume.").format(time=session.time))
                self._step_status(
                    session, tr("Paused — select Continue to resume"))
            elif result.reason == "entry_limit":
                self._show_breakpoints_dock(focus=False)
                if panel is not None:
                    panel.show_stop(
                        tr("Stopped at entry limit — t = {time:.3f}").format(
                            time=session.time))
                unit = tr("entry") if result.entries == 1 else tr("entries")
                self._step_status(session, tr(
                    "Continue stopped after {count} scheduler {unit}"
                ).format(count=result.entries, unit=unit))
            elif result.reason == "time_limit":
                self._show_breakpoints_dock(focus=False)
                requested = state.get("max_time")
                if panel is not None:
                    if requested is not None:
                        panel.show_stop(
                            tr("Stopped at time limit ({target:g} requested) "
                               "— t = {time:.3f}").format(
                                   target=float(requested),
                                   time=session.time))
                    else:
                        panel.show_stop(
                            tr("Stopped at time limit — t = {time:.3f}").format(
                                time=session.time))
                if requested is not None:
                    self._step_status(session, tr(
                        "Continue stopped at the time limit ({target:g} "
                        "requested)").format(target=float(requested)))
                else:
                    self._step_status(
                        session, tr("Continue stopped at the time limit"))
            else:
                if panel is not None:
                    panel.clear_stop()
        finally:
            self._step_continue_presenting = False
            if state.get("then_terminate") and not state.get("discard") \
                    and self._step_session is not None:
                # Terminate was pressed while Continue ran: the run has
                # paused, so terminate it now (after this presentation).
                QTimer.singleShot(0, self._on_step_terminate)
            if logged:
                # Logpoints write to the Live Log only: say they did.
                current = getattr(self, "_step_status_text", "")
                note = (tr("1 logpoint message in the Live Log")
                        if logged == 1 else
                        tr("{count} logpoint messages in the Live Log")
                        ).format(count=logged)
                self._step_status(
                    getattr(self, "_step_session", None),
                    f"{current} · {note}" if current else note)
                live = getattr(self, "_live_log_panel", None)
                if live is not None and hasattr(live, "offer_logpoint_filter"):
                    live.offer_logpoint_filter(logged)
            run = getattr(self, "_foreground_run", None)
            if self._step_finalize_state is None \
                    and (run is None or run.paused):
                self._run_in_progress = False
                flush = getattr(self, "_flush_pending_breakpoint_changes",
                                None)
                if callable(flush):
                    flush()
                self._sync_run_settings_lock(announce=False)
                update = getattr(self, "_update_readiness", None)
                if update is not None:
                    update()
            self._sync_breakpoints_panel()

    def _discard_step_continue(self, message: str | None = None) -> None:
        """Stop a running Continue and discard its result (model edited,
        window closing). The worker winds down after the event in hand;
        its poll clears the state."""
        state = self._step_continue_state
        if state is None:
            return
        state["discard"] = True
        state["stop_ev"].set()
        # The worker still has the event in hand; do not leave the old
        # session's colours over a model the user has just edited.
        self._diagram_dock.view.clear_live_states()
        self._reset_live_log()
        if message:
            state["discard_message"] = message
            self._statusbar.showMessage(message, 6000)

    def _wait_step_continue(self, timeout: float = 15.0) -> bool:
        """Pump events until a discarded Continue worker is done and its
        poll has cleared the state. True when nothing is left."""
        thread = self._step_continue_thread
        deadline = time.monotonic() + timeout
        while thread is not None and thread.is_alive() \
                and time.monotonic() < deadline:
            QApplication.processEvents()
            thread.join(0.02)
        state = self._step_continue_state
        if state is not None and state.get("done"):
            self._step_continue_poll_tick()
        return self._step_continue_state is None

    def _on_run_to(self):
        if self._rbd is None:
            return
        from raptor.core.units_conv import display_to_native
        try:
            native_units = system_config_from_row(
                self._rbd.sections["SYSTEM_DATA"].rows[0]).units
        except (ValueError, KeyError, IndexError, AttributeError):
            native_units = ""
        raw = self._run_to_time_spin.value()
        target = display_to_native(
            raw, native_units,
            getattr(self._rbd, "display_unit", None))
        current = (self._step_session.time
                   if self._step_session is not None else 0.0)
        if target <= current:
            self._statusbar.showMessage(
                tr("Run to time must be later than the current time"), 6000)
            return
        try:
            idx = self._debug_index()
            if idx.termination_type == "TimeSim" and idx.run_length > 0 \
                    and target > float(idx.run_length):
                unit = self._units_info()[0] or idx.units or "time"
                self._statusbar.showMessage(
                    tr("Run to time is past the run end ({end:g} {unit}); "
                       "the run will end first.").format(
                           end=float(idx.run_length), unit=unit), 8000)
        except Exception:
            pass
        self._advance_until(target_time=target)

    def _end_of_stepped_run(self, session, *, pump: bool = True) -> None:
        """A stepped run has no events left. Raptor 7 stays in step mode
        across trials: the next trial starts and pauses at its first
        change (what Jump does). Only after the last trial do the results
        come up. This used to call Finish, which ran every remaining trial
        at full speed -- one stepped run, then hundreds unseen."""
        self._step_continue_at_run_end = False
        if not session.has_next_run:
            self._begin_step_finish()
            return
        session.jump_to_next_run_start()
        reseed = getattr(self, "_reseed_breakpoint_runtime", None)
        if reseed is not None:
            reseed(session)
            self._sync_breakpoints_panel()
        plan = self._breakpoint_plan()
        runtime = self._seed_breakpoint_runtime(plan, session)
        initial = plan.evaluate_kickoff(session, runtime)
        if initial:
            self._refresh_live_step_view(session, pump=pump)
            self._show_breakpoint_stop(initial, session)
            self._refresh_commands()
            return
        # Snapshot AFTER the jump: it replaces the driver's log list, so
        # a `prev_lines` taken before points past the new run's lines and
        # Focus Event would have no row to select.
        prev = {b.id: b.op_status for b in session.blocks}
        prev_lines = len(session.logs)
        prev_states = snapshot_states(session, plan.targets())
        session.step_to_change()
        if len(session.logs) == prev_lines:
            # The new run paused on its kickoff rows (they were already in
            # the fresh log); they are the event to show.
            prev_lines = 0
        current_states = snapshot_states(session, plan.targets())
        landing_hits = plan.evaluate(
            session, prev_states, current_states, runtime, timing="entry")
        if plan.has_instant and at_instant_end(session):
            landing_hits += plan.evaluate(
                session, prev_states, current_states, runtime,
                timing="instant")
        self._refresh_live_step_view(session, pump=pump)
        if landing_hits:
            self._show_breakpoint_stop(landing_hits, session)
            self._refresh_commands()
            return
        description = self._describe_and_focus_step(session, prev, prev_lines)
        finished = (
            tr("Run {run} finished — now stepping the next run")
            if getattr(self, "_foreground_run", None) is not None else
            tr("Run {run} finished — now stepping the next run (Finish runs "
               "the rest without stopping)"))
        self._step_status(session, finished.format(run=session.run_index)
            + (f" · {description}" if description else ""))
        self._refresh_commands()

    def _on_step_jump(self):
        """Jump: the rest of this run goes by, and the next run stops at its first
        change (`StepSession.jump_to_next_run_start`)."""
        session = self._step_session
        if session is None or not session.has_next_run \
                or self._step_continue_state is not None \
                or self._step_continue_presenting:
            return
        gate = getattr(self, "_breakpoint_validation_gate", None)
        if callable(gate) and not gate():
            return
        panel = getattr(self, "_breakpoints_panel", None)
        if panel is not None:
            panel.clear_stop()
        self._step_continue_at_run_end = False
        try:
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                plan = self._breakpoint_plan()
                runtime = self._seed_breakpoint_runtime(plan, session)
                session.jump_to_next_run_start()
                reseed = getattr(self, "_reseed_breakpoint_runtime", None)
                if reseed is not None:
                    reseed(session)
                runtime = self._seed_breakpoint_runtime(plan, session)
                initial = plan.evaluate_kickoff(session, runtime)
                if initial:
                    self._refresh_live_step_view(session)
                    self._show_breakpoint_stop(initial, session)
                    self._refresh_commands()
                    return
                prev = {b.id: b.op_status for b in session.blocks}
                prev_lines = len(session.logs)
                prev_states = snapshot_states(session, plan.targets())
                session.step_to_change()
                if len(session.logs) == prev_lines:
                    # Kickoff already logged this run's first rows: they
                    # are the step Focus Event should reveal.
                    prev_lines = 0
                current_states = snapshot_states(session, plan.targets())
                landing_hits = plan.evaluate(
                    session, prev_states, current_states, runtime,
                    timing="entry")
                if plan.has_instant and at_instant_end(session):
                    landing_hits += plan.evaluate(
                        session, prev_states, current_states, runtime,
                        timing="instant")
            finally:
                QApplication.restoreOverrideCursor()
            self._refresh_live_step_view(session)
            description = self._describe_and_focus_step(
                session, prev, prev_lines)
            if landing_hits:
                self._show_breakpoint_stop(landing_hits, session)
                self._refresh_commands()
                return
            self._step_status(
                session, tr("Skipped to run {run}").format(
                    run=int(getattr(session, "run_index", 0)) + 1)
                + (f" · {description}" if description else ""))
            self._sync_breakpoints_panel()
            self._refresh_commands()
        except Exception:
            import traceback
            msgbox.critical(
                self, "Jump Failed",
                "The jump could not be executed:\n\n" + traceback.format_exc(limit=4))
            self._end_step_session()
            self._reset_live_log()
