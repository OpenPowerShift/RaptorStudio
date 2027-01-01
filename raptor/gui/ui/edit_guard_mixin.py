"""Guards for editing while a run is active or results are on screen.

Expects on `self`: the window's docks, `_rbd` and `_statusbar`."""
from __future__ import annotations

import json
import time
from typing import TYPE_CHECKING, Any
from PySide6.QtCore import (QTimer)
from PySide6.QtWidgets import (
    QMessageBox,
)

from raptor.core import run_manifest
from raptor.gui import i18n




if TYPE_CHECKING:
    from PySide6.QtWidgets import QMainWindow as _Base
    import PySide6.QtWidgets
    import raptor.gui.ui.diagram
    import raptor.gui.ui.results
else:
    _Base = object


class EditGuardMixin(_Base):
    """Guards for editing while a run is active or results are on screen."""

    if TYPE_CHECKING:      # pragma: no cover - typing only
        # What this mixin needs from the host (checked by mypy, so a typo or a removed
        # member is an error here rather than an AttributeError at run time).
        # `x: Any  # really T | None` marks an attribute the host sets to None first and
        # fills in later: declaring it as `T` would be wrong and `T | None` would force
        # a None check at every use, so it stays Any with its real type noted.
        _EDIT_GUARD_MAX_PROMPTS: int
        _EDIT_GUARD_WINDOW: float
        _diagram_dock: raptor.gui.ui.diagram.DiagramDock
        def _discard_step_finalize(self, message: str | None = ...) -> bool: ...
        def _step_finalize_label(self) -> str: ...
        _edit_during_run_guard: bool
        _edit_guard_prompt_times: list[float]
        _edit_guard_reentrancy: bool
        _edit_run_abandoned: bool
        _edit_guard_stack_target: int | None
        def _current_experiment(self) -> dict[str, Any]: ...
        def _invalidate_step_session(self) -> Any: ...
        _rbd: Any  # really raptor.core.fileio.rbd.RbdFile | None
        def _reset_status_summary(self) -> Any: ...
        _results: raptor.gui.ui.results.ResultsDock
        _run_basis: tuple[str, str, tuple, str] | None
        _run_basis_stack_index: int | None
        _results_basis: Any  # really str | None
        _results_guard_pending: bool
        _results_guard_reentrancy: bool
        def _run_or_step_active(self) -> bool: ...
        _statusbar: PySide6.QtWidgets.QStatusBar
        _step_finalize_state: Any
        def _stop_bg_run(self) -> Any: ...
        _step_session: Any
        _run_in_progress: bool
        _live_log_dock: PySide6.QtWidgets.QDockWidget
        _live_log_session_shown: bool
        def _reset_live_log(self) -> Any: ...
        def _show_live_log_dock(self, show: bool, *, tabify: bool = ..., raise_: bool = ...) -> Any: ...
        def _refresh_commands(self, state: Any = ..., only: Any = ...) -> Any: ...
        def _command_state(self, *args: Any, **kwargs: Any) -> Any: ...
        def _sync_overlay_actions(self, report_data: Any) -> None: ...
        def _sync_run_settings_lock(self, *, announce: bool = ...) -> None: ...
        def _update_system_swatch(self, colour: Any, force: bool = ...) -> None: ...

    def _results_basis_hash(self) -> str | None:
        """Hash of the model as the DIAGRAM currently holds it."""
        if self._rbd is None:
            return None
        try:
            self._diagram_dock.view.write_back_to_rbd(self._rbd)
            return run_manifest.model_results_hash(self._rbd)
        except Exception:
            return None

    def _note_results_basis(self) -> None:
        """Remember which model the results now on screen came from.
        Called wherever results are handed to the Results dock."""
        self._results_basis = self._results_basis_hash()

    def _results_are_displayed(self) -> bool:
        return self._results.has_results()

    def _results_are_stale(self) -> bool:
        """Results are on screen and the model no longer matches them."""
        if getattr(self, "_results_guard_reentrancy", False):
            return False
        if not self._results_are_displayed():
            return False
        basis = getattr(self, "_results_basis", None)
        if basis is None:
            return False        # unknown origin: never nag on a guess
        now = self._results_basis_hash()
        return now is not None and now != basis

    def _arm_results_guard(self) -> None:
        if getattr(self, "_results_guard_pending", False):
            return
        self._results_guard_pending = True
        QTimer.singleShot(0, self._confirm_edit_discarding_results)

    def _settle_edit_questions(self) -> None:
        """Ask now what an edit just made has queued to ask.

        For code about to write the model or to ask about unsaved changes:
        the answer can undo the edit or discard the results, and the file
        must hold the outcome. The queued call then finds nothing to ask."""
        if getattr(self, "_edit_during_run_guard", False):
            self._confirm_edit_during_run()
        if getattr(self, "_results_guard_pending", False):
            self._confirm_edit_discarding_results()

    def _confirm_edit_discarding_results(self) -> None:
        self._results_guard_pending = False
        if getattr(self, "_results_guard_reentrancy", False):
            return
        if not self._results_are_stale():
            return              # undone, or a burst that netted out
        from raptor.gui.ui import ask_again
        if not ask_again.should_ask("confirm/results_on_screen"):
            self._discard_results()
            self._statusbar.showMessage(
                "Results discarded — the model was edited (Edit ▸ Undo "
                "takes the edit back)", 6000)
            return
        self._results_guard_reentrancy = True
        try:
            stack = getattr(self._diagram_dock.view, "_stack", None)
            can_revert = bool(stack and stack.canUndo())
            box = QMessageBox(self)
            box.setWindowTitle("Results on screen")
            box.setIcon(QMessageBox.Icon.Warning)
            box.setText(
                "These results were produced from the model as it was "
                "before this edit.\n\nKeeping the edit means discarding "
                "them; they would no longer match the model.")
            keep_btn = None
            if can_revert:
                # ResetRole is laid out on the left (the safe way out);
                # AcceptRole is the action the user asked for and sits on
                # the right. The roles, not add order, decide this: Qt
                # reorders QMessageBox buttons by role for the platform.
                keep_btn = box.addButton(
                    "Keep results (undo this edit)",
                    QMessageBox.ButtonRole.ResetRole)
            discard_btn = box.addButton(
                "Discard results && edit", QMessageBox.ButtonRole.AcceptRole)
            # Say "this removes results", not "this is the primary action":
            # the app's default-button accent made it look like the safe
            # choice. The inline style wins over QPushButton:default.
            from raptor.gui.resources.design_tokens import active_colour
            c = active_colour()
            stop = c["stop"]
            discard_btn.setStyleSheet(
                f"QPushButton {{ background: {stop}; color: {c['surface']}; "
                f"border-color: {stop}; }}")
            # Enter keeps what the user just did. User testing: with Keep
            # as the default, a new user who pressed Enter to dismiss the
            # box lost the edit they had just typed.
            box.setDefaultButton(discard_btn)
            # Says which answer it remembers: only "discard" can be
            # remembered (always undoing every edit is no way to work).
            again = ask_again.add_box(
                box, "Don't ask again: discard the results when I edit")
            i18n.exec_translated(box)
            if box.clickedButton() is discard_btn:
                if again.isChecked():
                    ask_again.stop_asking("confirm/results_on_screen")
                self._discard_results()
                self._statusbar.showMessage(
                    "Results discarded — the model was edited", 6000)
            elif keep_btn is not None and stack is not None:
                stack.undo()
                self._statusbar.showMessage(
                    "Edit undone — results kept", 6000)
            else:
                # Nothing to undo and the box was dismissed: the edit
                # already stands, so the results must go.
                self._discard_results()
        finally:
            self._results_guard_reentrancy = False

    def _discard_results(self) -> None:
        """Every surface that shows the old model's numbers."""
        self._results.clear(keep_chart_state=True)
        self._results_basis = None
        self._reset_status_summary()
        self._update_system_swatch(None)
        self._diagram_dock.view.clear_live_states(keep_result_visuals=False)
        self._diagram_dock.view._weak_colors_on = False
        self._sync_overlay_actions([])
        self._put_live_log_away()

    def _put_live_log_away(self) -> None:
        """Empty the Live Log and close its panel: with no results and no
        run it has nothing to show. A stepped run that is open keeps it."""
        if self._step_session is not None or self._run_in_progress:
            return
        shown = not self._live_log_dock.isHidden()
        self._reset_live_log()
        self._live_log_session_shown = False
        if shown:
            self._show_live_log_dock(False)
        else:
            self._refresh_commands(self._command_state(reuse_validity=True),
                                   only={"live_session"})

    def _run_basis_fingerprint(self, *, write_back: bool = False):
        """What the active run was built from: result-affecting model data,
        the experiment, out-of-service states and IgnoreStartFail.

        Layout, annotations, comments and tags deliberately do not appear:
        they cannot change a simulated number. This is the active-run twin
        of `_results_basis_hash`."""
        if self._rbd is None:
            return None
        try:
            if write_back:
                self._diagram_dock.view.write_back_to_rbd(self._rbd)
            model_hash = run_manifest.model_results_hash(self._rbd)
            experiment = json.dumps(self._current_experiment(),
                                    sort_keys=True, default=str)
            oos = tuple(sorted(
                (getattr(self._rbd, "out_of_service", None) or {}).items()))
            rows = self._rbd.sections.get("SYSTEM_DATA")
            ignore_start = (str(rows.rows[0].get("IgnoreStartFail", ""))
                            if rows is not None and rows.rows else "")
            return (model_hash, experiment, oos, ignore_start)
        except Exception:
            return None

    def _note_run_basis(self) -> None:
        """Snapshot the model the run is using, and where the undo stack was.

        Called from the one place every foreground, background and stepped
        run passes through (`_disable_run_panel_for_run`)."""
        self._run_basis = self._run_basis_fingerprint(write_back=True)
        self._edit_guard_stack_target = None
        stack = getattr(self._diagram_dock.view, "_stack", None)
        self._run_basis_stack_index = int(stack.index()) if stack else None

    def _run_basis_changed(self) -> bool:
        """True when the model no longer matches what the active run uses."""
        if not self._run_or_step_active():
            return False
        basis = getattr(self, "_run_basis", None)
        now = self._run_basis_fingerprint(write_back=True)
        if basis is None or now is None:
            return True          # an active run we cannot prove unchanged
        return now != basis

    def _arm_edit_guard(self) -> None:
        """Queue the edit-during-run prompt, coalescing a burst of edits
        into one dialog.

        The zero-timer is what does the coalescing: a multi-element paste
        calls `_mark_dirty` once per command, and the queued callback runs
        only once, after the whole burst has been pushed and the last
        command is the top of the undo stack. That is also why the dialog
        cannot be shown inline here.
        """
        if getattr(self, "_edit_guard_stack_target", None) is None:
            stack = getattr(self._diagram_dock.view, "_stack", None)
            index = int(stack.index()) if stack is not None else 0
            run_index = getattr(self, "_run_basis_stack_index", None)
            target = run_index if run_index is not None else index - 1
            self._edit_guard_stack_target = max(0, int(target))
        QTimer.singleShot(0, self._confirm_edit_during_run)

    def _edit_guard_prompt_budget(self) -> int:
        """Prompts left before the guard stops asking.

        Prunes expired timestamps as it goes, so the window is applied to
        the recorded prompts themselves rather than through a separate
        "last prompt" field that could disagree with the list.
        """
        now = time.monotonic()
        recent = [t for t in getattr(self, "_edit_guard_prompt_times", [])
                  if now - t <= self._EDIT_GUARD_WINDOW]
        self._edit_guard_prompt_times = recent
        return self._EDIT_GUARD_MAX_PROMPTS - len(recent)

    def _note_edit_guard_prompt(self) -> None:
        self._edit_guard_prompt_times.append(time.monotonic())

    def _confirm_edit_during_run(self):
        """A result-affecting edit while a run/step is active: revert it.

        Scheduled by `_arm_edit_guard` via singleShot(0) so the command has
        finished pushing. The run keeps its engine objects, and the model on
        screen keeps matching the parameters that run is using.

        `_edit_guard_reentrancy` makes the body non-re-entrant: the undo (or
        redo) back to the run-start position emits `model_changed`, which
        re-enters `_mark_dirty`; the latch and guard flag keep that second
        pass out. After `_EDIT_GUARD_MAX_PROMPTS` in the window the edit is
        still reverted, but the dialog is skipped (the status bar says why).
        """
        if getattr(self, "_edit_guard_reentrancy", False):
            return          # already inside a prompt; never stack
        if not getattr(self, "_edit_during_run_guard", False):
            # Direct call (not via the deferred scheduling path).
            self._edit_during_run_guard = True
        if not self._run_or_step_active():
            # The run finished between arming and firing.
            self._edit_during_run_guard = False
            return
        if not self._run_basis_changed():
            # A cosmetic change (layout, comment, tag, annotation): the
            # run's parameters are unchanged and the edit may stay.
            self._edit_during_run_guard = False
            return
        self._edit_guard_reentrancy = True
        importance_only = bool(
            getattr(self, "_importance_running", False)
            or (getattr(self, "_bg_state", None) or {}).get("phase")
            == "importance")
        stepped = (getattr(self, "_step_session", None) is not None
                   and getattr(self, "_foreground_run", None) is None)
        try:
            stack = getattr(self._diagram_dock.view, "_stack", None)
            target = getattr(self, "_edit_guard_stack_target", None)
            if target is None:
                target = getattr(self, "_run_basis_stack_index", None)
            if stack is None or target is None:
                # No undoable history to restore: the only way to keep the
                # run consistent is the old stop path.
                self._statusbar.showMessage(
                    "The model was edited — the run was stopped because "
                    "the edit could not be undone", 8000)
                self._stop_run_for_edit()
                return
            target = int(target)
            reverted = False
            # Breakpoint commands share the undo stack but are not run
            # inputs: unwinding past them must not delete them.
            self._breakpoint_commands_inert = True
            try:
                while stack.index() > target and stack.canUndo():
                    stack.undo()
                    reverted = True
                while stack.index() < target and stack.canRedo():
                    stack.redo()
            finally:
                self._breakpoint_commands_inert = False
            if reverted:
                # A blocked edit must not come back with Ctrl+Y.
                discard = getattr(stack, "discard_redo", None)
                if callable(discard):
                    discard()
            message = ("Model edit reverted — importance measures continue "
                       "with the parameters they started with"
                       if importance_only else
                       "Model edit reverted — the run continues with the "
                       "parameters it started with")
            self._statusbar.showMessage(message, 8000)
            if self._edit_guard_prompt_budget() <= 0:
                return
            self._note_edit_guard_prompt()
            box = QMessageBox(self)
            box.setWindowTitle(
                "Importance measures in progress" if importance_only
                else "Stepped run in progress" if stepped
                else "Simulation in progress")
            box.setIcon(QMessageBox.Icon.Warning)
            if importance_only:
                text = (
                    "The importance measures are using the baseline "
                    "results already on screen. The edit was reverted so "
                    "the parameters stay the ones those results describe.\n\n"
                    "Stop measuring to edit the model; the baseline results "
                    "stay.")
            else:
                text = (
                    "This run is using the model as it was when this run "
                    "started. The Run panel shows its experiment settings "
                    "(trials, stop time, scope and seed); model parameters "
                    "stay as they were then.\n\n"
                    "The edit was reverted, so the parameters on screen "
                    "stay the ones this run uses. "
                    + ("Finish or Terminate the stepped run"
                       if stepped else "Stop the run")
                    + " first, then edit the model. Progress already "
                    "recorded is kept.")
            box.setText(text)
            button = box.addButton(
                "Continue measuring" if importance_only else "Continue run",
                QMessageBox.ButtonRole.AcceptRole)
            box.setDefaultButton(button)
            box.setEscapeButton(button)
            i18n.exec_translated(box)
        finally:
            # Held through the undo/redo cascade above, then released.
            self._edit_during_run_guard = False
            self._edit_guard_reentrancy = False
            self._edit_guard_stack_target = None

    def _stop_run_for_edit(self):
        """The edit won: stop whatever run/step is active, using the
        Stop button's own mechanisms (sync flag / bg event / step
        session teardown)."""
        self._edit_run_abandoned = True
        if self._step_finalize_state is not None:
            # Drop a Terminate's or Finish's results and let the worker
            # wind down (a Finish stops after the event in hand; a
            # Terminate cannot be cancelled). The status says so instead
            # of silently losing the report.
            self._discard_step_finalize(
                f"{self._step_finalize_label()} results discarded — model edited")
            self._sync_run_settings_lock()
            return
        if getattr(self, "_step_session", None) is not None:
            self._invalidate_step_session()
            self._statusbar.showMessage(
                "Simulation cancelled — model edited", 6000)
            return
        self._stop_bg_run()
