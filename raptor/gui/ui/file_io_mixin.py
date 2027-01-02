"""File commands: new, open, save, save as, close, quit and the busy cursor.

Expects on `self`: `_rbd`, `_current_file`, `_diagram_dock`, `_statusbar`."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from raptor.gui import i18n
from raptor.gui.ui.qtcompat import req

from raptor.gui.ui import msgbox
import json
import os
import re
from pathlib import Path
from PySide6.QtCore import (Qt, QTimer)
from PySide6.QtWidgets import (
    QAbstractSpinBox, QApplication, QFileDialog, QLineEdit,
)

from raptor.gui.ui import filedialogs as fdg
from raptor.gui.ui import settings
from raptor.gui.ui.row_highlight import edited_table
from raptor.core import run_experiment
from raptor.core.fileio.rbd import save_rbd, RbdFile
from raptor.core.fileio import rbds as rbds_io
from raptor.core.fileio.typed import system_config_from_row
from raptor.core.edit.new_model import build_new_model




if TYPE_CHECKING:
    # Mixin methods call Qt on `self`; type-check them as a main window.
    from PySide6.QtWidgets import QMainWindow as _Base
    import PySide6.QtGui
    import PySide6.QtWidgets
    import raptor.gui.ui.data_tables
    import raptor.gui.ui.diagram
    import raptor.gui.ui.explorer
    import raptor.gui.ui.inspector
    import raptor.gui.ui.results
    import raptor.gui.ui.run_panel
    def _reset_breakpoints(self) -> None: ...
    def _load_breakpoints_from_model(self) -> None: ...
    def _persist_breakpoints(self, *, dirty: bool = ...) -> None: ...
else:
    _Base = object


def _suffix_for_filter(name_filter: str, default: str) -> str:
    """The extension a Save dialog's chosen name filter asks for.

    Qt does not append the filter's extension for us, so typing a bare
    name while "RAPTOR Studio Models and Results (*.rbdz)" is selected used to save
    `plant.rbds` anyway.  Longest suffixes are checked first so `*.rbdz`
    is not mistaken for `*.rbd`.
    """
    lower = (name_filter or "").lower()
    for suffix in (".rbdz", ".rbds", ".rbd"):
        if f"*{suffix}" in lower:
            return suffix
    return default



def _debug_items_lost_in_rbd(debug) -> list[str]:
    """Describe the debugger items a .rbd save drops, one phrase each."""
    if not isinstance(debug, dict):
        return []
    out = []
    for key, text in (
            ("breakpoints", i18n.tr("{n} breakpoint(s)")),
            ("groups", i18n.tr("{n} breakpoint group(s)")),
            ("watch", i18n.tr("{n} watch expression(s)"))):
        n = len(debug.get(key) or [])
        if n:
            out.append(text.format(n=n))
    return out

class FileIoMixin(_Base):
    """File commands: new, open, save, save as, close, quit and the busy cursor."""

    if TYPE_CHECKING:      # pragma: no cover - typing only
        # What this mixin needs from the host (checked by mypy, so a typo or a removed
        # member is an error here rather than an AttributeError at run time).
        # `x: Any  # really T | None` marks an attribute the host sets to None first and
        # fills in later: declaring it as `T` would be wrong and `T | None` would force
        # a None check at every use, so it stays Any with its real type noted.
        def _block_defaults(self) -> dict: ...
        def _apply_hier_status(self, report_data: Any, prepared: Any = ...) -> None: ...
        def _bump_model_revision(self) -> None: ...
        _busy_dialog: Any  # really PySide6.QtWidgets.QProgressDialog | None
        def _cancel_pending_block_selection(self) -> None: ...
        def _settle_edit_questions(self) -> None: ...
        def _confirm_discard_unsaved(self, *, closing: bool = ...,
                                     on_close: bool = ...) -> bool: ...
        def _screen_results_size(self, suffix: str | None = ...
                                 ) -> tuple[int, bool]: ...
        def _results_are_stale(self) -> bool: ...
        def _current_dock_extents(self) -> dict | None: ...
        _current_file: str | None
        _data_tables: raptor.gui.ui.data_tables.DataTablesDock
        _diagram_dock: raptor.gui.ui.diagram.DiagramDock
        _dirty: bool
        _save_redirected: bool
        _save_as_suggestion: str | None
        _dock_extents_at_load_start: Any  # really dict[Any, Any] | None
        def _ensure_validation_timer(self) -> Any: ...
        def _ensure_status_bar_visible(self) -> Any: ...
        _explorer: raptor.gui.ui.explorer.ExplorerDock
        def _find_combo_refresh(self, _filter_text: str = ...) -> Any: ...
        def _fit_status_readouts(self) -> Any: ...
        def _give_canvas_room(self, *, force: bool = ...) -> Any: ...
        def _hide_phase_labels(self) -> None: ...
        _inspector: raptor.gui.ui.inspector.InspectorDock
        def _invalidate_step_session(self) -> Any: ...
        def _reset_breakpoints(self) -> None: ...
        def _load_breakpoints_from_model(self) -> None: ...
        def _persist_breakpoints(self, *, dirty: bool = ...) -> None: ...
        _loading_model: bool
        _archive_baseline_file: str | None
        def _migrate_report_stream_settings(self) -> None: ...
        def _open_path(self, path: str) -> Any: ...
        def _spawn_window(self) -> Any: ...
        _opened_legacy_format: bool
        def _push_hierarchy_options(self) -> Any: ...
        _rbd: Any  # really raptor.core.fileio.rbd.RbdFile | None
        def _refresh_commands(self, state: Any = ..., only: set[str] | None = ...) -> None: ...
        def _refresh_goto_combo(self) -> Any: ...
        def _refresh_run_scope_options(self) -> None: ...
        def _refresh_summary_freeze(self, units: str | None = ...) -> None: ...
        def _refuse_during_run(self, what: str) -> bool: ...
        def _remember_recent(self, path: str) -> Any: ...
        def _reset_right_docks(self) -> Any: ...
        def _reset_status_summary(self) -> Any: ...
        _results: raptor.gui.ui.results.ResultsDock
        _results_float_action: Any
        _results_show_action: Any
        _run_panel: raptor.gui.ui.run_panel.RunPanel
        _run_progress: PySide6.QtWidgets.QProgressBar
        _run_progress_label: PySide6.QtWidgets.QLabel
        _run_scope_return_level: int | None
        _run_to_label: PySide6.QtWidgets.QLabel
        def _schedule_validation(self) -> Any: ...
        _statusbar: PySide6.QtWidgets.QStatusBar
        def _sync_analysis_checkboxes(self) -> Any: ...
        def _sync_block_label_controls(self) -> None: ...
        def _sync_link_routing_combo(self) -> None: ...
        def _sync_overlay_actions(self, report_data: Any) -> None: ...
        def _sync_run_mirrors(self) -> None: ...
        def _sync_run_panel_units(self) -> None: ...
        def _apply_currency(self, *, changed: bool = ...) -> None: ...
        def _sync_simulate_enabled_state(self) -> Any: ...
        _undo_stack: PySide6.QtGui.QUndoStack
        _units_chip: PySide6.QtWidgets.QLabel
        def _update_overlay_chip(self) -> None: ...
        def _update_readiness(self) -> None: ...
        def _update_system_swatch(self, colour: Any, force: bool = ...) -> None: ...
        def _update_title(self) -> Any: ...
        def _validate_model(self, quiet: bool = ...) -> Any: ...
        _validation_badge: PySide6.QtWidgets.QPushButton
        def _window_for_open(self, path: str | None = ...) -> Any: ...
        def show_start_page(self) -> None: ...
        # `results_file_mixin.ResultsFileMixin`
        _file_results_generation: int | None
        def _can_hold_results(self, path: str | None = ...) -> bool: ...
        def _saves_results(self, path: str | None = ...) -> bool: ...
        def _reset_results_setting(self) -> None: ...
        def _load_results_setting(self, path: str | None) -> None: ...
        def _update_results_indicator(self) -> None: ...
        def _result_sources(self, path: str) -> dict[str, Any] | None: ...
        def _note_results_saved(self, size: int) -> None: ...
        def _populate_results(self, populate: Any, *, follow_up: bool = ...
                              ) -> tuple[bool, Any]: ...
        _save_results: bool
        _file_results_bytes: int
        def _file_holds_results(self) -> bool: ...
        def _has_unsaved_changes(self) -> bool: ...

    def _make_file_dialog(self, caption: str, mode: QFileDialog.AcceptMode) -> QFileDialog:
        """A pre-configured non-native file dialog. The native/stock one
        rendered its toolbar icons (back/forward, view-mode buttons) at a
        few pixels -- our global QToolButton stylesheet starves them.
        Building the dialog ourselves lets us restore sane icon sizes and
        keep the theme's stylesheet."""
        from raptor.gui.i18n import tr
        dlg = QFileDialog(self, tr(caption, "Gui"))
        dlg.setAcceptMode(mode)
        dlg.setOption(QFileDialog.Option.DontUseNativeDialog, True)
        fdg.theme_file_dialog(dlg)
        if mode == QFileDialog.AcceptMode.AcceptOpen:
            # Open shows both formats by default, not just .rbds with
            # .rbd hidden behind the filter dropdown -- the combined
            # filter is listed first (Qt's default-active-filter
            # convention) so nothing is hidden on open; the two
            # single-format filters stay available for narrowing.
            dlg.setNameFilter(
                "All RAPTOR models (*.rbds *.rbdz *.rbd);;"
                "RAPTOR Studio Models (*.rbds);;"
                "RAPTOR Studio Models and Results (*.rbdz);;"
                "Classic RAPTOR (*.rbd)")
        else:
            dlg.setNameFilter(
                "RAPTOR Studio Models (*.rbds);;"
                "RAPTOR Studio Models and Results (*.rbdz);;"
                "Classic RAPTOR (*.rbd)")
            # The Save filter's active default matches the open file's
            # own extension. Plain Save keeps the open format; only
            # Save As deliberately suggests .rbds (its own selectFile
            # below).
            if str(self._current_file or "").lower().endswith(".rbd"):
                dlg.selectNameFilter("Classic RAPTOR (*.rbd)")
        return dlg

    def _commit_open_edits(self) -> bool:
        """Take in what is still being typed, before the model is saved or
        asked about unsaved changes: neither takes the focus away, which is
        what commits a table cell or a field.

        False when the value was refused, so that a close can stop and let
        the user correct it."""
        stack = self._diagram_dock.view._stack
        refusals = getattr(stack, "refusals", 0)
        invalid: list[str] = []
        signals = (self._inspector.validation_failed,
                   self._data_tables.validation_failed)
        for signal in signals:
            signal.connect(invalid.append)
        try:
            self._commit_typed_value()
        finally:
            for signal in signals:
                signal.disconnect(invalid.append)
        return not invalid and getattr(stack, "refusals", 0) == refusals

    def _commit_typed_value(self) -> None:
        focus = QApplication.focusWidget()
        table = edited_table(focus)
        if table is not None:
            table.setFocus()                 # commits and closes the editor
        elif isinstance(focus, (QLineEdit, QAbstractSpinBox)):
            focus.clearFocus()
            focus.setFocus()
        # Before the comment, which would be a step on top of the edit.
        self._settle_edit_questions()
        self._inspector.flush_pending_comment()

    def _close_current_file(self):
        """File ▸ Close (save prompt). With another model window open,
        this window closes and the most recently used other one comes
        forward; the last window instead goes back to the no-model state
        (the start page)."""
        if self._refuse_during_run("close the model"):
            return
        # The discard prompt must see what is being typed as part of the
        # model; otherwise Cancel/Don't Save loses/writes it too late.
        if not self._commit_open_edits() \
                or not self._confirm_discard_unsaved(closing=True, on_close=True):
            return
        from raptor.gui import open_models
        target = open_models.most_recent_other(self)
        if target is not None:
            # The prompt is answered: Save left the model clean, Discard
            # means its edits go. Clean, the window's own close (which
            # unregisters it and tidies up) does not ask a second time.
            was_dirty = self._dirty
            was_debug_dirty = getattr(self, "_debug_dirty", False)
            self._dirty = False
            self._debug_dirty = False
            if self.close():
                self._clear_archive_results_temp()
                if target.isMinimized():
                    target.showNormal()
                target.raise_()
                target.activateWindow()
                # Offscreen and some window managers deliver no activation
                # event: record the choice here as well.
                open_models.note_activated(target)
                return
            # Something refused the close (a save still finishing): keep
            # this window as it was.
            self._dirty = was_dirty
            self._debug_dirty = was_debug_dirty
            return
        self._invalidate_step_session()
        self._reset_breakpoints()
        # Closing the model is not an edit: always return the right-hand
        # docks to their unrun state.
        self._clear_archive_results_temp()
        self._reset_right_docks()
        # Reset the view's per-file state, then leave the canvas EMPTY.
        # It used to keep showing that placeholder model -- a diagram, a full
        # Explorer and "Model OK" over a ribbon with everything disabled.
        view = self._diagram_dock.view
        view.load_rbd(build_new_model("Closed"))
        view.clear_model()
        view.hiers.clear()
        # The placeholder is not a model to draw on: a placing tool left
        # armed put an orphan box on the empty canvas (G17).
        view.has_model = False
        view.tool_mode = "select"
        self._bump_model_revision()      # no model: nothing to reuse
        self._rbd = None
        self._current_file = None
        # The zoom readouts belong to the closed canvas.
        for name in ("_zoom_chip", "_canvas_zoom_chip"):
            zoom_chip = getattr(self, name, None)
            if zoom_chip is not None:
                zoom_chip.setVisible(False)
        self._reset_results_setting()
        # The history goes with the model: its commands hold rows that no
        # longer exist, so the browser must not offer a jump into them.
        self._undo_stack.clear()
        apply_limit = getattr(self, "_apply_undo_limit", None)
        if apply_limit is not None:
            apply_limit()
        close_history = getattr(self, "_close_undo_history", None)
        if close_history is not None:
            close_history()
        self._dirty = False
        self._version_basis = None
        self._version_basis_id = None
        self._results.clear()
        self._results.forget_previous_run()
        self._update_results_indicator()
        self._results_show_action.setEnabled(False)
        self._results_float_action.setEnabled(False)
        self._sync_overlay_actions([])
        self._reset_status_summary()
        # The placeholder model above must not leave an Explorer tree (it
        # lists the model's rows, which the placeholder still has), a Data
        # Tables row or a live Run panel behind with no model underneath.
        self._explorer.set_view(None)
        # The Part Library lists the model's own parts and the libraries
        # it attached; leave neither on screen as if it still had a model.
        library_dock = getattr(self, "_library_dock_widget", None)
        if library_dock is not None:
            library_dock.refresh()
        self._data_tables.set_view(None)
        self._run_panel.set_enabled(False)
        self._run_panel.set_units("", None)
        self._inspector.set_rbd(None)
        self._inspector.clear_selection()
        if hasattr(self, "_validation_badge"):
            self._validation_badge.setText("")
        self._refresh_commands()
        self._update_readiness()
        self._update_title()
        self._statusbar.showMessage("Model closed", 4000)
        self.show_start_page()

    def _quit_all(self):
        """Quit the application, not just the active window.

        Each window gets its normal close event (and dirty prompt). If a
        user cancels one, stop closing the rest and stay open.
        """
        from raptor.gui import open_models
        for win in list(open_models.windows()):
            if not win.close():
                return
        # Last-window close already did this; also covers a quit with no
        # windows left (and any path that skipped closeEvent).
        from raptor.gui.ui.help_service import close_help_viewer
        close_help_viewer()
        QApplication.quit()

    def _new_file(self):
        target = self._window_for_open()
        if target is not self:
            target._new_file()
            return
        if self._refuse_during_run("create a new model"):
            return
        if not self._commit_open_edits() \
                or not self._confirm_discard_unsaved(closing=True):
            return
        # A new model is seeded from the Preferences dialog's "Advanced"
        # section -- the time unit AND the starting experiment profile -- so
        # "what a new model starts with" is one setting the user controls
        # rather than a constant buried in a template string.
        try:
            rbd = build_new_model(
                "NewModel",
                units=settings.get("new_model/units", "hours"),
                profile=settings.get("experiments/last_used",
                                    run_experiment.DEFAULT_PROFILE))
        except Exception as e:
            msgbox.critical(self, "New Model Failed", f"Could not create a new model:\n{e}")
            return
        self._load_into_app(rbd, None)
        self._statusbar.showMessage("New model created — click Add Block, "
                                    "then the canvas, to build your diagram")

    def _begin_busy(self, message: str) -> bool:
        """Show the modal "working…" indicator. True if this call created
        it (and so must close it).

        Deliberately a QProgressDialog with an indeterminate range: Qt
        animates its busy bar while events are processed, and its
        application modality blocks a second Open from landing in the
        middle of the first one's rebuild.
        """
        if getattr(self, "_busy_dialog", None) is not None:
            return False
        from PySide6.QtWidgets import QProgressDialog
        dlg = QProgressDialog(self)
        dlg.setWindowTitle("RAPTOR Studio")
        dlg.setLabelText(message)
        dlg.setRange(0, 0)
        dlg.setCancelButton(None)
        dlg.setMinimumDuration(0)
        dlg.setAutoClose(False)
        dlg.setAutoReset(False)
        dlg.setWindowModality(Qt.WindowModality.ApplicationModal)
        dlg.setMinimumWidth(380)
        dlg.show()
        self._busy_dialog: QProgressDialog | None = dlg
        QApplication.processEvents()
        return True

    def _end_busy(self, created: bool) -> None:
        if not created:
            return
        dlg = getattr(self, "_busy_dialog", None)
        self._busy_dialog = None
        if dlg is not None:
            dlg.close()
            dlg.deleteLater()
        QApplication.processEvents()

    def _load_into_app(self, rbd: RbdFile, path: str | None):
        """Put a freshly read model into the window, with an indicator.

        Reading the file is only part of an Open: rebuilding the canvas,
        the Explorer, the Inspector and the run mirrors, then validating
        the whole model, takes seconds on a large file. The window is
        single-threaded for all of it, so the previous behaviour was an
        unexplained white screen. The indicator is application-modal, so
        a click that lands during the rebuild cannot start a second Open.
        """
        self._dock_extents_at_load_start = self._current_dock_extents()
        #: The name Save As proposes for a model with no file; an example
        #: sets it (`_open_example`) after this load.
        self._untitled_name: str | None = None
        #: The file's "Save results in this file" setting (see
        #: `results_file_mixin`): off until the file says otherwise.
        self._reset_results_setting()
        # The previous archive's extracted result files belong to the old
        # model; keep them until the new load is about to replace it.
        self._clear_archive_results_temp()
        # Must run before `_loading_model` and before the model swap: the
        # draft belongs to the old model and its old Inspector editor.
        self._inspector.flush_pending_comment()
        self._loading_model = True
        busy = False
        try:
            busy = self._begin_busy(
                f"Opening {Path(path).name}…" if path else "Creating model…")
            from raptor.core.fileio.view_transform import uses_fixed_grid
            # Loading converts a model that predates the fixed grid.
            converted = bool(path) and not uses_fixed_grid(rbd)
            self._apply_loaded_model(rbd, path)
            # The setting, and the results the file holds, come from the
            # file. Read them while the indicator is still up: an `.rbdz`
            # re-reads its model entry to verify the manifest, which is
            # measurable on a large model.
            self._load_results_setting(path)
            if converted:
                self._statusbar.showMessage(
                    "Converted to the fixed drawing grid, keeping the "
                    "arrangement. Save to keep the conversion.", 12000)
        finally:
            self._loading_model = False
            self._end_busy(busy)

    def _apply_loaded_model(self, rbd: RbdFile, path: str | None):
        # Give the canvas dock priority height once the docks have real
        # layouts — without this, Results/Data Tables crush the diagram
        # to a ~316px strip and fit-zoom shrinks blocks to ant-scale.
        QTimer.singleShot(0, self._give_canvas_room)
        self._bump_model_revision()      # a different model entirely
        self._cancel_pending_block_selection()
        # A build tool armed on the previous model (Add Node, Connect...)
        # must not carry over: the new model showed its cursor and the
        # first click placed an element. The view's mode change also
        # unchecks the ribbon button.
        self._diagram_dock.view.tool_mode = "select"
        self._rbd = rbd
        refresh_library = getattr(self, "_refresh_library_dock", None)
        if refresh_library is not None:
            QTimer.singleShot(0, refresh_library)
        # a stepped session belongs to the previous model -- stepping
        # after an Open must never touch the old engine context
        self._invalidate_step_session()
        # A New/Open model is unrun even when no step session was open:
        # Inspector front, Live Log parked.
        self._reset_right_docks()
        self._current_file = path
        # The document stores attachment paths relative to itself; the
        # live model holds the resolved absolute paths so a later Save As,
        # undo or version restore cannot reinterpret them in another
        # folder. Saving renders them relative again.
        from raptor.api.library.attachments import (
            normalize_attached_library_paths,
        )
        normalize_attached_library_paths(rbd, path)
        #: The archive whose own results are on screen; see
        #: `_archive_results_diverged`. Set once the open has finished.
        self._archive_baseline_file = None
        # Retention rule: a file opened as legacy .rbd keeps saving as
        # .rbd; new models and .rbds files default to .rbds.
        self._opened_legacy_format = bool(path) and \
            not str(path).lower().endswith((".rbds", ".rbdz"))
        # The history belongs to the previous model: its commands hold
        # that model's blocks and rows, and jumping to one after an Open
        # would write them into this model. Clearing also makes the
        # configured cap apply (Qt only takes a limit on an empty stack).
        self._undo_stack.clear()
        self._dirty = False
        # Which saved version the file on screen is (none for a new model).
        self._version_basis = None
        self._version_basis_id = None
        self._copy_of = None
        self._rescan_version_basis(path, keep=False)
        # units chip
        cap_on = False
        try:
            cfg = system_config_from_row(
                self._rbd.sections["SYSTEM_DATA"].rows[0])
            u = cfg.units
            cap_on = bool(cfg.capacity_analysis)
        except (ValueError, KeyError, IndexError, AttributeError):
            u = ""
        if hasattr(self, "_units_chip"):
            shown = i18n.translate_unit(u) if u else ""
            self._units_chip.setText(
                f" {i18n.tr('units: %1').replace('%1', shown)} " if shown else "")
        try:
            self._results.set_y_axis_min(cfg.graph_ymin)
        except (NameError, AttributeError, UnboundLocalError):
            pass
        try:
            self._results.set_targets(getattr(self._rbd, "targets", None))
        except (NameError, AttributeError, UnboundLocalError):
            pass
        # Freeze the MTBDE/MDT readouts to the new units now: if the
        # frozen width only adapted at the first run's first update, the
        # run start would visibly reflow the bar.
        if hasattr(self, "_summary_labels"):
            self._refresh_summary_freeze(u)
        # Capacity plot availability follows the model's own Capacity
        # Grey the capacity mode out when the model can't produce
        # capacity data.
        if hasattr(self, "_results"):
            self._results.set_capacity_available(cap_on)
        if hasattr(self, "_run_to_label"):
            # "Run To" is a real sim-time target, so its label/entry
            # follow the same display-unit override as every other time
            # field, not just the model's native unit.
            shown_u = getattr(self._rbd, "display_unit", None) or u
            self._run_to_label.setText(
                f"Run to ({shown_u.lower()})" if shown_u else "Run to (time)")
            self._run_to_unit = (shown_u or "").lower()
            sync = getattr(self, "_sync_step_menu_text", None)
            if callable(sync):
                sync()
        v = self._diagram_dock.view
        defaults = self._block_defaults()
        v.default_block_fdist = defaults["fdist"]
        v.default_block_fparams = defaults["fparams"]
        v.default_block_rdist = defaults["rdist"]
        v.default_block_rparams = defaults["rparams"]
        v.default_block_sparing = defaults["sparing"]
        # The view options the file was saved with, before the canvas draws
        # (link routes depend on them); a file without any keeps ours.
        v.apply_view_options(getattr(rbd, "view", None) or {})
        self._sync_link_routing_combo()
        v.load_rbd(rbd)
        apply_limit = getattr(self, "_apply_undo_limit", None)
        if apply_limit is not None:
            apply_limit()
        self._sync_block_label_controls()
        # The canvas rebuild is the one long block the indicator can be
        # repainted after: without a yield it stays as the first frame
        # (or, on some platforms, an unpainted window) until the end.
        QApplication.processEvents()
        self._sync_block_label_controls()
        self._update_overlay_chip()
        self._push_hierarchy_options()
        v.model_changed.connect(self._schedule_validation)
        # The timer exists from the first load, with both of its slots
        # wired, even though the load validates explicitly at its end.
        self._ensure_validation_timer()
        self._sync_analysis_checkboxes()
        self._explorer.set_view(v)
        self._data_tables.set_view(v, defer_large=True)
        # The Data Tables dock's own Failure/Repair Mean/Std Dev/PM
        # Frequency columns are sim-time quantities, so they carry the
        # model's configured unit (results.py's equivalent columns
        # already append it).
        cfg_sec = rbd.sections.get("SYSTEM_DATA")
        self._data_tables.set_units(
            system_config_from_row(cfg_sec.rows[0]).units
            if cfg_sec and cfg_sec.rows else "")
        self._inspector.set_rbd(rbd)
        self._inspector.clear_selection()
        self._results.clear()
        self._results.forget_previous_run()
        # A new model has no result data: clear the old model's canvas
        # overlay and uncheck its button. Otherwise Weak Links stayed
        # "on" over a diagram that painted nothing.
        self._sync_overlay_actions([])
        # Opening a file clears the old model's results: the Results
        # dock's clear() above empties the cards/tables, but the status
        # bar's cross-run readouts, live system swatch, run-progress
        # widgets and phase/mission panels are all owned here and would
        # otherwise survive an Open as stale numbers from the previous
        # model. Reset the whole set.
        self._reset_status_summary()
        self._update_system_swatch(None)
        self._hide_phase_labels()
        self._run_progress.setVisible(False)
        self._run_progress_label.setVisible(False)
        # Availability of every "needs a model" command follows ONE rule
        # (`enabled_when` in command_table.py). It used to be ~50
        # hand-written lines here, mirrored by a shorter list in
        # `_close_current_file` -- which is how 37 commands stayed enabled
        # after File > Close.
        self._refresh_commands()
        # _align_btn is NOT force-enabled here: it needs a 2+ selection,
        # so it comes up disabled and `_sync_annotation_order_actions`
        # (via selection_changed) enables it the moment that holds.
        #
        # One whole-model validation, inside the load indicator. The
        # debounced timer started above used to be the FIRST of four
        # passes this load cost (the command refresh, the readiness line
        # and the badge each asked again); now they all read this one
        # answer, and the timer's later fire is a cache hit. It runs
        # BEFORE the command refresh below so that refresh sees the real
        # answer, not the "still loading" placeholder.
        self._validate_model(quiet=True)
        self._sync_simulate_enabled_state()
        self._load_breakpoints_from_model()
        self._refresh_goto_combo()
        self._find_combo_refresh()
        # Seed the run experiment and every mirror from the freshly
        # loaded model. Before that, carry an upgrading user's
        # `reports/*` recording choices onto it, once -- see
        # `_migrate_report_stream_settings` for why this is a silent
        # regression if it is missing.
        self._migrate_report_stream_settings()
        # `_current_experiment` derives one from the
        # SYSTEM_DATA columns when the file has no experiment block (a
        # legacy .rbd, or a .rbds written before the block existed), so
        # a loaded model never silently reports defaults that contradict
        # its own row.
        self._sync_run_mirrors()
        self._sync_run_panel_units()
        self._apply_currency()
        # A new model starts on whole-model scope even if a hierarchy id
        # from the previous file happens to collide.
        self._run_scope_return_level = None
        self._run_panel.set_hierarchies([])
        self._refresh_run_scope_options()
        self._update_readiness()
        name = Path(path).name if path else "NewModel"
        nb, nn, ne, nl = self._model_totals()
        msg = (f"Loaded: {name} — "
               f"{nb} blocks, {nn} nodes, {ne} events, {nl} links")
        self._statusbar.showMessage(msg)
        self._update_title()

    def _model_totals(self) -> tuple[int, int, int, int]:
        """Whole-model counts, not the current hierarchy level.

        The status bar used the VIEW's dicts, which only hold the level
        on screen; a model with hierarchy levels was reported as
        "8 blocks, 8 nodes" while its own Inspector said 17/18.
        """
        if self._rbd is None:
            return (0, 0, 0, 0)

        rbd = self._rbd

        def n(section: str, skip_default_block: bool = False) -> int:
            sec = rbd.sections.get(section)
            if sec is None:
                return 0
            if not skip_default_block:
                return len(sec.rows)
            return sum(1 for r in sec.rows
                       if str(r.get("ID", "")).strip() not in
                       ("0", "0.0", "0.000000"))
        return (n("BLOCK_DATA", True), n("NODE_DATA"),
                n("EVENT_DATA"), n("LINK_DATA"))

    def _open_file(self):
        # No unsaved-changes question here: `_open_path` asks it once a
        # file is actually chosen. Asking first as well put the question
        # twice, and before the user had even picked a file.
        dlg = self._make_file_dialog("Open RBD File", QFileDialog.AcceptMode.AcceptOpen)
        if not dlg.exec() or not dlg.selectedFiles():
            return
        path = dlg.selectedFiles()[0]
        if not path:
            return
        self._open_path(path)

    def _import_awb(self):
        """File ▸ Import Availability Workbench…: read an AWB project."""
        if self._refuse_during_run("import an Availability Workbench project"):
            return
        path, _ = fdg.getOpenFileName(
            self, "Import Availability Workbench Project", "",
            "Availability Workbench projects (*.awb);;All files (*)")
        if not path:
            return
        if not self._commit_open_edits() \
                or not self._confirm_discard_unsaved(closing=True):
            return
        from raptor.core.fileio.awb import import_awb
        try:
            rbd, report = import_awb(path, source=path)
        except Exception as exc:  # noqa: BLE001 - show the file, don't crash
            msgbox.critical(
                self, "Import Failed",
                f"Could not read {Path(path).name}:\n\n{exc}")
            return
        self._load_into_app(rbd, None)
        self._show_awb_report("Availability Workbench import",
                              report, path, wrote=False)
        self._statusbar.showMessage(
            f"Imported {Path(path).name}; save it as .rbds to keep it", 10000)

    def _show_awb_report(self, title: str, report: Any, path: str,
                         *, wrote: bool) -> None:
        """The conversion summary, with the full Markdown report behind
        'Show Details' so a long list does not fill the dialog."""
        from PySide6.QtWidgets import QMessageBox
        box = QMessageBox(self)
        box.setWindowTitle(title)
        if report.direction == "rbds-to-awb":
            box.setText(f"Wrote {path}." if wrote
                        else f"Preview for {path}; nothing was written.")
        else:
            box.setText(f"Imported {path}.")
        from raptor.gui import i18n
        box.setInformativeText("\n\n".join(self._awb_report_lines(report)))
        box.setDetailedText(report.summary_text())
        box.setIcon(QMessageBox.Icon.Warning if report.warnings
                    else QMessageBox.Icon.Information)
        i18n.exec_translated(box)

    @staticmethod
    def _awb_report_lines(report: Any) -> list[str]:
        """What the summary says without its details: every warning, then
        whether features were left out. "Every feature" only without either."""
        out = []
        if report.sidecar_problem:
            out.append(i18n.tr(
                "The sidecar (.raptor.json) beside the project was not used, "
                "so the model has only what the .awb file holds. AWB cannot "
                "hold costs, waits, flows, tags or expressions: they are not in "
                "this model. The details give the reason."))
        out += [w for w in report.warnings if w != report.sidecar_problem]
        if losses := len(report.not_in_target):
            out.append(i18n.translate_source(
                f"{losses} kind(s) of feature have no equivalent in the "
                "destination. Nothing in the source file was changed; "
                "the details say what was left out."))
        elif not out:
            out.append(i18n.tr(
                "Every feature in the source was represented in the "
                "destination."))
        return out

    def _render_for_save(self, rbd: RbdFile, path: str) -> str:
        """Render the model; attachment paths are already absolute.

        Absolute library paths mean a Save As, an undo snapshot and a
        version restore all keep pointing at the same file. `path` is
        accepted so a future format that needs rebasing has one hook.
        """
        del path
        return rbds_io.render_for_save(rbd)

    def _write_model(self, path: str) -> bool:
        """Write the model in the format its EXTENSION asks for
        (.rbds JSON vs legacy .rbd). One place so every save path
        behaves identically. Returns False if the user CANCELLED at a
        legacy-format data-loss confirmation (rates/formulas -- see
        below) -- callers must not treat that as a completed save
        (clearing the dirty flag, updating the title, ...)."""
        #: Set when a legacy-format save is redirected to Save As .rbds;
        #: the caller must treat that as a completed save, not a cancel.
        self._save_redirected = False
        if getattr(self._rbd, "protected_file", False):
            msgbox.warning(
                self, "Protected File",
                "This model is marked as overwrite-protected: it cannot be "
                "saved. Copy "
                "the file outside the app if you need an editable copy.")
            return False
        # A value or comment still being typed is part of
        # what the user is saving; commit it before the write-back.
        self._commit_open_edits()
        self._diagram_dock.view.write_back_to_rbd(self._rbd)
        # Resync annotation geometry/text/props (and deletions --
        # delete_selected_annotations reassigns view.annotations to a
        # fresh list rather than mutating in place, which breaks its
        # aliasing with self._rbd.annotations) into the model before
        # serializing, so deleted/edited annotations don't survive in
        # the saved file.
        self._diagram_dock.view.write_back_annotations()
        self._persist_breakpoints(dirty=False)
        if str(path).lower().endswith(".rbdz"):
            # The archive carries the model AND whatever result set is on
            # screen. The model entry keeps the .rbds name so a reopened
            # result's report cover still says the right thing.
            from datetime import datetime
            rbd = req(self._rbd)
            rbd.file_name = Path(path).with_suffix(".rbds").name
            include = self._saves_results(path)
            found = self._result_sources(path)
            if found is None:
                return False
            sources = found
            created = datetime.now().isoformat(timespec="seconds")
            manifest: dict[str, Any] = {
                "model": {"file_name": Path(path).name},
            }
            if include:
                # The file's setting; stored only when on.
                manifest["save_results"] = True
                summary = {}
                text = sources.get("summary.json")
                if isinstance(text, str):
                    try:
                        summary = json.loads(text)
                    except ValueError:
                        summary = {}
                # The manifest is what a reviewer reads before opening:
                # name the run and the model it was run against.
                manifest["results"] = {
                    key: summary.get(key) for key in
                    ("run_id", "model_hash", "num_runs", "units", "run_at",
                     "model_name")
                    if summary.get(key) is not None
                }
            # The versions inside the file: a save of the open file keeps
            # them (plus any queued changes, and versions still kept on
            # this computer for it); a Save As to another file starts it
            # with none (Save As copies them afterwards, if asked).
            same = self._is_current_file(path)
            edits = self._version_edits_for_save(path) if same else None
            # Attachment paths follow the file, not the live model; the
            # render helper rebases them only for the text being written.
            # Snapshot on this thread (model text: ~20 ms); compress and
            # write on a worker. Returns when the file is complete.
            from raptor.core.fileio import rbdz as rbdz_mod
            from raptor.gui.ui.save_progress import save_archive_blocking
            save_archive_blocking(self, path, self._render_for_save(rbd, path),
                                  sources, manifest, created,
                                  # The file itself, when it is already
                                  # an archive (a new file has none).
                                  versions_from=(rbdz_mod.SAME_FILE
                                                 if same else None),
                                  version_edits=edits)
            if same:
                self._after_versions_saved(path)
            # Like an .rbds save: the archive is a version, and the
            # results it carries are now saved with it.
            self._archive_had_results = bool(sources)
            # The size the results take IN the file (compressed): the one
            # `file_results_state` and History report.
            from raptor.core.fileio.rbdz import results_stored_size
            self._note_results_saved(
                results_stored_size(path) if sources else 0)
            return True
        if str(path).lower().endswith(".rbds"):
            # An .rbds keeps the model and its versions in one document.
            # An old one that holds results keeps those (not the ones on
            # screen) until they are removed.
            from raptor.core.fileio import rbds_versions
            from raptor.core.history import _atomic_write
            texts: dict[str, str] = {}
            if (self._saves_results(path) and self._is_current_file(path)
                    and self._file_holds_results()):
                from raptor.core.fileio.result_entries import without_folders
                texts = without_folders(rbds_io.read_saved_results(path)[1])
            if not texts:
                self._save_results = False
            model_text = self._render_for_save(req(self._rbd), path)
            same = self._is_current_file(path)
            edits = self._version_edits_for_save(path) if same else None
            block = rbds_versions.prepare_versions(
                path, edits, json.loads(model_text),
                versions_from=path if same else None)
            text = rbds_versions.embed_versions(model_text, block)
            text = rbds_io.with_results(text, texts,
                                        save_results=bool(texts))
            _atomic_write(Path(path), text.encode("utf-8"))
            if same:
                self._after_versions_saved(path)
            self._archive_had_results = bool(texts)
            from raptor.core.fileio.result_entries import payload_bytes
            # The file's earlier results were written back: they are the
            # ones on screen only if they already were (not after a new run).
            own = getattr(self, "_file_results_generation", None)
            self._note_results_saved(payload_bytes(texts))
            if texts:
                self._file_results_generation = own
            # The open model is now THIS file: reports and the run
            # manifest title themselves with `RbdFile.file_name`, so a
            # Save As has to move it with the file instead of leaving
            # the template's "NewModel.rbd" behind. (`save_rbd` does the
            # same for the legacy format.)
            rbd = req(self._rbd)
            rbd.file_name = Path(path).name
            return True
        # The legacy format has no place for the model's own Part Library,
        # its links or the library files it remembers. Dropping them used
        # to happen without a word, so a model that followed part types
        # quietly became an ordinary model after a Save.
        from raptor.api.library.attachments import attached_library_paths
        from raptor.api.library.links import all_links, local_parts
        n_parts = len(local_parts(self._rbd))
        n_links = len(all_links(self._rbd))
        n_libs = len(attached_library_paths(self._rbd))
        if n_parts or n_links or n_libs:
            from PySide6.QtWidgets import QMessageBox as _Box
            from raptor.gui.ui.dialogs import choice_box
            lost = []
            if n_parts:
                lost.append(f"{n_parts} part(s)")
            if n_links:
                lost.append(f"{n_links} element link(s) to part types")
            if n_libs:
                lost.append(f"{n_libs} attached library file(s)")
            text = i18n.tr(
                "The .rbd format cannot store the Part Library. Saving this "
                "model as .rbd drops {lost}.\n\n"
                "Element values stay as they are, but linked elements stop "
                "following their part types and the model stops remembering "
                "its library files. Save in .rbds (or .rbdz) to keep them."
            ).replace("{lost}", ", ".join(lost))
            answer = choice_box(
                self,
                i18n.tr("Part Library not supported in the .rbd format"),
                text,
                [("rbds", i18n.tr("Save As .rbds (keeps the library)")),
                 ("anyway", i18n.tr("Save .rbd without it"))],
                cancel_text=i18n.tr("Cancel"), default="rbds",
                icon=_Box.Icon.Warning)
            if answer is None:
                return False
            if answer == "rbds":
                # The safe answer is one click, not "cancel, then find
                # Save As": this save stops here and Save As writes the
                # whole document, Part Library included. Keep the name and
                # folder the user chose, only changing the format.
                self._save_as_suggestion = str(Path(path).with_suffix(".rbds"))
                self._save_redirected = bool(self._save_file_as(".rbds"))
                return False
            # Saving the .rbd moves `_current_file` to a possibly different
            # folder while the (dropped) attachments stay in memory.
            # Absolute paths keep a later Save As .rbds resolving the same
            # libraries instead of looking beside the new .rbd.
            from raptor.api.library.attachments import (
                normalize_attached_library_paths,
            )
            normalize_attached_library_paths(self._rbd, self._current_file)
        n_ann = len(getattr(self._rbd, "annotations", []) or [])
        if n_ann:
            msgbox.warning(
                self, "Annotations not supported in the .rbd format",
                f"{n_ann} annotation(s) (text/shapes) cannot be "
                f"stored in the .rbd format and will be "
                f"DROPPED. Save as .rbds to keep them.")
        if getattr(self._rbd, "tags", None) or \
                getattr(self._rbd, "tag_info", None):
            msgbox.warning(
                self, "Tags not supported in the .rbd format",
                "The component tags cannot be stored in the .rbd format "
                "and will be DROPPED. They are navigation metadata only; "
                "the model and its results are unaffected. Save as .rbds "
                "or .rbdz to keep them.")
        if getattr(self._rbd, "patterns", None):
            msgbox.warning(
                self, "Pattern answers not supported in the .rbd format",
                "The blocks of each pattern are saved, but the answers they "
                "were built from will be DROPPED: Edit Pattern will not be "
                "available when this .rbd file is reopened. The model and its "
                "results are unaffected. Save as .rbds to keep them.")
        if getattr(self._rbd, "display_unit", None):
            msgbox.warning(
                self, "Display unit not supported in the .rbd format",
                "The chosen display unit (" + str(req(self._rbd).display_unit) +
                ") cannot be stored in the .rbd format and will "
                "be DROPPED -- reopening this .rbd file will show "
                "values in the model's own native unit again. The "
                "underlying numbers are unaffected either way. Save as "
                ".rbds to keep the preference.")
        if getattr(self._rbd, "targets", None):
            msgbox.warning(
                self, "Result targets not supported in the .rbd format",
                "The availability and capacity targets cannot be stored "
                "in the .rbd format and will be DROPPED; the dashed target "
                "lines disappear when the file is reopened. The model and "
                "its results are unaffected. Save as .rbds to keep them.")
        if getattr(self._rbd, "fixed_costs", None):
            msgbox.warning(
                self, "Fixed yearly costs not supported in the .rbd format",
                "The fixed yearly costs cannot be stored in the .rbd format "
                "and will be DROPPED when the file is reopened. The Grand "
                "total is unaffected. Save as .rbds to keep them.")
        if getattr(self._rbd, "currency", "$") not in ("", "$"):
            msgbox.warning(
                self, "Currency not supported in the .rbd format",
                "The currency (" + str(req(self._rbd).currency) + ") cannot "
                "be stored in the .rbd format and will be DROPPED; money "
                "shows as $ when the file is reopened. The costs themselves "
                "are unaffected. Save as .rbds to keep it.")
        from raptor.core.fileio.out_of_service import states
        n_out = len(states(self._rbd))
        if n_out:
            msgbox.warning(
                self, "Out of service not supported in the .rbd format",
                f"{n_out} element(s) are out of service (cut or linked). The "
                ".rbd format cannot store that, so it will be DROPPED: the "
                "reopened model has them in service and gives DIFFERENT "
                "results. Save as .rbds to keep them out of service.")
        lost_debug = _debug_items_lost_in_rbd(
            getattr(self._rbd, "debug", None))
        if lost_debug:
            msgbox.warning(
                self, i18n.tr("Breakpoints not supported in the .rbd format"),
                i18n.tr("The debugger settings ({items}) cannot be stored in the "
                   ".rbd format and will be DROPPED; reopening this .rbd "
                   "file will show none of them. Save as .rbds to keep them."
                   ).format(items=", ".join(lost_debug)))
        if getattr(self._rbd, "project_meta", None):
            msgbox.warning(
                self, "Print title block not supported in the .rbd format",
                "The print title block (project / revision / date) "
                "cannot be stored in the .rbd format and will be "
                "DROPPED. Printouts from this file will fall back to the "
                "file's own name. Save as .rbds to keep it.")
        block_sec = req(self._rbd).sections.get("BLOCK_DATA")
        age_blocks = 0
        for row in (block_sec.rows if block_sec is not None else []):
            try:
                if (float(row.get("_DutyCycle", 1.0)) != 1.0
                        or float(row.get("_StartAge", 0.0)) != 0.0
                        or float(row.get("_RestoreFactor", 0.0)) != 0.0
                        or int(float(row.get("_RestoreType", 0))) != 0):
                    age_blocks += 1
            except (TypeError, ValueError):
                continue
        if age_blocks:
            msgbox.warning(
                self, "Age settings not supported in the .rbd format",
                f"{age_blocks} block(s) use duty cycle, start age or "
                "restoration settings. The .rbd format has no "
                "columns for them and they will be DROPPED. The simulation "
                "values that follow are unaffected in this session; save as "
                ".rbds to keep the settings.")
        # Rates/formulas: unlike annotations, the field's own numeric
        # value is already a plain float in `sections` regardless --
        # what legacy can't hold is the formula/rate record explaining
        # where that number came from. Ask with a blocking Yes/No rather
        # than a fire-and-forget warning, since declining cancels the
        # save outright instead of silently dropping the basis.
        n_forms = len(getattr(self._rbd, "formulas", {}) or {})
        n_rates = len(getattr(self._rbd, "rates", []) or [])
        if n_forms or n_rates:
            parts = []
            if n_forms:
                parts.append(f"{n_forms} field formula(s)/expression link(s)")
            if n_rates:
                parts.append(f"{n_rates} saved expression(s)")
            from raptor.gui.ui.dialogs import question_box
            if not question_box(
                    self, "Formulas not supported in the .rbd format",
                    "The .rbd format has no way to store "
                    + " and ".join(parts) + " -- only the plain computed "
                    "numbers they produced. Continuing will save those "
                    "plain values and PERMANENTLY drop the formulas/expressions "
                    "themselves (this model's own copy is untouched; "
                    "only the .rbd FILE loses them). Save as .rbds instead to "
                    "keep them.\n\nContinue and save plain values only?",
                    yes_text="Continue, save plain values",
                    no_text="Cancel"):
                return False
        from raptor.core import run_experiment
        run_lost = run_experiment.lost_in_rbd(
            getattr(self._rbd, "experiment", None) or {})
        if run_lost:
            msgbox.warning(
                self, "Run settings not supported in the .rbd format",
                "The .rbd format has no place for these run settings, so "
                "they will be DROPPED: " + ", ".join(run_lost) + ". "
                "Reopening the .rbd gives the defaults. Save as .rbds to "
                "keep them.")
        save_rbd(req(self._rbd), path)
        self._note_results_saved(0)       # an .rbd cannot hold results
        # The layout is exported as it is (the same note the CLI and MCP
        # export give): say so when Raptor 7 would draw it overlapping, or
        # could not show it at all.
        from raptor.api.validate import layout_warning
        crowded = layout_warning(req(self._rbd), for_rbd=True)
        if crowded:
            msgbox.warning(self, "Layout exported as it is",
                           "The .rbd was saved with this layout, but "
                           + crowded)
        return True

    # -- versions inside a model file --------------------------------------
    def _is_current_file(self, path: str | None) -> bool:
        current = getattr(self, "_current_file", None)
        if not current or not path:
            return False
        return (os.path.normcase(os.path.abspath(current))
                == os.path.normcase(os.path.abspath(path)))

    def _queue_version_edits(self, edits: Any) -> None:
        """Version changes the next save of this file writes."""
        pending = getattr(self, "_pending_version_edits", None)
        self._pending_version_edits = (edits if pending is None
                                       else pending.merged(edits))

    def _version_edits_for_save(self, path: str) -> Any:
        """The queued version changes, plus the versions an older release
        kept for this file on this computer (moved into the file by this
        save; see `_after_versions_saved`)."""
        from raptor.api import history
        edits = getattr(self, "_pending_version_edits", None)
        merged, ids = history.legacy_edits(path, edits)
        self._migrating_ids = ids
        return merged

    def _after_versions_saved(self, path: str) -> None:
        """The save wrote the queued changes: forget them, and remove from
        this computer the versions now inside the file (only those the file
        really holds; any other stays where it was)."""
        self._pending_version_edits = None
        ids = list(getattr(self, "_migrating_ids", []) or [])
        self._migrating_ids = []
        if not ids:
            self._versions_moved = 0
            return
        from raptor.api import history
        self._versions_moved = history.discard_migrated(path, ids)

    def _screen_result_sources(self, progress=None) -> dict[str, Any]:
        """The result entries on screen, as a save would write them,
        whatever the file's "Save results in this file" setting.

        `progress` is handed to `archive_payload`, which calls it per run
        while it builds the per-run rows."""
        sources = dict(self._results.archive_payload(progress=progress) or {})
        if getattr(self._results, "_archive_source", ""):
            for name, source in (getattr(self, "_archive_files", None)
                                 or {}).items():
                sources.setdefault(name, source)
        return sources

    def _version_dialog_info(self) -> dict[str, Any]:
        """What the Save Version dialog shows."""
        from raptor.api import history
        from raptor.core.history import format_bytes
        keeps = history.keeps_results(self._current_file)
        shown = keeps and self._results.has_results()
        runs = self._results.run_count() if shown else 0
        # The size the file would keep: what the status chip shows too.
        size = self._screen_results_size(".rbdz")[0] if runs else 0
        dirty = bool(getattr(self, "_dirty", False))
        return {"runs": runs, "size_text": format_bytes(size),
                "default_include": bool(getattr(self, "_save_results",
                                                False)),
                "dirty": dirty,
                # Results older than the unsaved edits: the model may have
                # changed since the run (any edit while results show).
                "results_stale": dirty and runs > 0 and (
                    getattr(self, "_results_basis", None) is None
                    or bool(self._results_are_stale()))}

    def _save_version_in_file(self, label: str, description: str,
                              include_results: bool) -> str | None:
        """Save Version: save the file (the model on screen) with a new
        version inside it; the new version's id, or None when the save was
        cancelled or failed."""
        from raptor.api import history
        path = self._current_file
        if not path:
            return None
        include_results = include_results and history.keeps_results(path)
        # An unchanged document does not need a duplicate version: naming or
        # describing the newest entry, or adding one for a different label,
        # is what `record` already does.
        if not self._has_unsaved_changes() and not include_results:
            shots = history.snapshots(path)
            if shots and history.digest(path) == shots[0].sha256:
                shot = history.record(path, reason="manual", label=label,
                                      description=description)
                if shot is None:
                    shots = history.snapshots(path)
                    shot = shots[0] if shots else None
                if shot is not None:
                    self._set_version_basis_by_id(shot.id)
                    return shot.id
                return None
        results = (self._screen_result_sources()
                   if include_results and self._results.has_results()
                   else None)
        before = {shot.id for shot in history.snapshots(path)}
        new = history.NewVersion(label=label, description=description,
                                 results=results or None)
        saved_edits = getattr(self, "_pending_version_edits", None)
        self._queue_version_edits(history.VersionEdits(add=[new]))
        if not self._save_file():
            self._pending_version_edits = saved_edits
            return None
        added = [shot.id for shot in history.snapshots(path)
                 if shot.id not in before]
        if added:
            self._set_version_basis_by_id(added[0])
        return added[0] if added else None

    def _edit_versions_in_file(self, edits: Any, title: str,
                               confirmed: bool = False) -> bool:
        """Delete a version (or its results) inside the open file.

        A document with no unsaved changes: the file's versions are
        rewritten now (its model and results copied as they are). With
        unsaved changes the file can only be written with them, so ask:
        Save and delete, or Cancel. Never half: a failed write leaves the
        file as it was.
        """
        from raptor.gui.ui.dialogs import question_box
        path = self._current_file
        if not path:
            return False
        if self._has_unsaved_changes():
            if not confirmed and not question_box(
                    self, title,
                    i18n.tr("{name} has unsaved changes. Deleting from the "
                            "file writes it, so your changes are saved "
                            "too.").format(name=Path(path).name),
                    yes_text=i18n.tr("Save and delete"),
                    no_text=i18n.tr("Cancel")):
                return False
            saved_edits = getattr(self, "_pending_version_edits", None)
            self._queue_version_edits(edits)
            if not self._save_file():
                self._pending_version_edits = saved_edits
                return False
            return True
        from raptor.api import history
        try:
            history.apply(path, edits)
        except Exception as exc:  # noqa: BLE001 - say why; the file is intact
            msgbox.critical(self, "Versions Not Changed",
                            i18n.tr("{name} was not changed:\n\n{exc}")
                            .format(name=Path(path).name, exc=exc))
            return False
        self._load_results_setting(path)
        return True

    def _restore_in_file_version(self, snapshot: Any) -> None:
        """Restore a version kept inside the open file: its model, and its
        results if it kept them, come into the window as unsaved changes.
        The file is written by the next Save, which first keeps the file as
        it is now as a "Before restore" version (its model, and its results
        when it holds any)."""
        from raptor.api import history
        path = self._current_file
        if not path:
            return
        from raptor.gui.ui.history_dialog import version_name
        with_results = bool(getattr(snapshot, "has_results", False))
        holds = self._file_holds_results()
        which = version_name(snapshot)
        text = (i18n.tr("Restore {which} and its results?") if with_results
                else i18n.tr("Restore {which}?")).format(which=which)
        text += "\n\n" + i18n.tr(
            "{name} is not changed until you save. When you do, the file as "
            "it is now is kept first as a \"Before restore\" version, so "
            "this is reversible.").format(name=Path(path).name)
        if not history.keeps_results(path) and holds and not with_results:
            text += "\n\n" + i18n.tr(
                "The results saved in this file are removed when you save.")
        if not self._ask_restore(text):
            return
        try:
            restored = self._snapshot_model(snapshot)
        except Exception as exc:  # noqa: BLE001
            msgbox.critical(self, "Restore Failed",
                            f"Could not restore the version:\n\n{exc}")
            return
        self._load_into_app(restored, path)
        if with_results:
            self._restore_archive_results(path, version_id=snapshot.id)
            # The restored state holds results: the next Save keeps them.
            self._save_results = True
            self._file_results_generation = None
        elif history.keeps_results(path) is False and holds:
            # An .rbds version keeps the model only: the file's old results
            # describe a different model and go on the next Save.
            self._save_results = False
        self._arm_archive_baseline(path)
        self._queue_version_edits(history.VersionEdits(add=[
            history.NewVersion(kind=history.KIND_BEFORE_RESTORE,
                               from_disk=True, disk_results=holds)]))
        self._set_version_basis(snapshot)
        self._dirty = True
        self._update_title()
        self._update_results_indicator()
        self._statusbar.showMessage(
            i18n.tr("Restored {which}; save to write it to {name}").format(
                which=version_name(snapshot), name=Path(path).name), 10000)

    def _ask_restore(self, text: str) -> bool:
        """The one restore question, asked before anything else. With
        unsaved changes it carries their fate too: Save first and restore,
        Restore and discard them, or Cancel (which touches nothing). True
        to go ahead (the changes already saved when that was chosen)."""
        from raptor.gui.ui import dialogs
        title = i18n.tr("Restore Version")
        if not self._has_unsaved_changes():
            return dialogs.question_box(
                self, title, text, yes_text=i18n.tr("Restore"),
                no_text=i18n.tr("Cancel"))
        first = text.split("\n\n", 1)
        text = first[0] + " " + i18n.tr(
            "You have unsaved changes. Save them first, or discard them "
            "and restore?") + (
            "\n\n" + first[1] if len(first) > 1 else "")
        answer = dialogs.choice_box(
            self, title, text,
            [("save", i18n.tr("Save first and restore")),
             ("discard", i18n.tr("Restore and discard changes"))],
            cancel_text=i18n.tr("Cancel"), default="save")
        if answer is None:
            return False
        if answer == "save":
            self._save_file()
            return not self._dirty      # a failed or cancelled save stops it
        return True

    def _history_changed_on_disk(self, path: str) -> bool:
        """True when the file no longer matches its newest recorded version.

        Another program (or a previous session with history switched off)
        can change the file while this window still shows the old model.
        Restoring would throw that change away, so the caller warns first
        even though the replaced bytes are recorded.
        """
        from raptor.api import history
        shots = history.snapshots(path)
        if not shots or not shots[0].sha256:
            return False
        # Compare the model alone: versions never include the whole file.
        disk = history.digest(path)
        return bool(disk) and disk != shots[0].sha256

    def _open_model_any(self, path: str):
        """Read .rbds or legacy .rbd by extension: the loader the CLI and MCP
        server use too, with the same schema check and messages."""
        from raptor.core.fileio.model_file import load_model_file
        return load_model_file(path)

    def _snapshot_model(self, snapshot: Any) -> Any:
        """A version as a model, verifying the file's current contents."""
        from raptor.api import history
        path = self._current_file
        if path and history.in_file(path):
            from raptor.core.fileio.rbds import parse_rbds
            payload = history.store_for(path).read(snapshot)
            return parse_rbds(payload.decode("utf-8-sig"))
        return self._open_model_any(str(snapshot.path))

    def _history_current_state(self):
        """The working state for the history dialog's Current row: the open
        model as Save would write it, and the run its archive would carry."""
        from raptor.gui.ui.history_dialog import CurrentState
        self._commit_open_edits()
        self._diagram_dock.view.write_back_to_rbd(self._rbd)
        self._diagram_dock.view.write_back_annotations()
        results = self._results
        run_id = results.run_id()
        if (run_id is None and results.has_results()
                and not getattr(results, "_archive_source", "")):
            # Results with no manifest have no digest, and an archive without
            # one has none either: None == None would call a new run "the
            # same as the version". Results the archive did not supply are
            # never its own, so give them an identity no archive can match.
            run_id = f"unrecorded-{id(results._manifest)}-{self._content_stamp()}"
        return CurrentState(self._rbd, dirty=self._has_unsaved_changes(),
                            run_id=run_id)

    def _save_for_history(self) -> bool:
        """Save unsaved edits so a version can checkpoint them; False when
        the save was cancelled or failed (the model stays dirty).

        A run that finishes during the save leaves the window unsaved, but
        the save itself succeeded, so that is not a failure here.
        """
        if not self._has_unsaved_changes():
            return True
        return bool(self._save_file())

    def _save_version_now(self):
        """File ▸ Save Version Now: the history dialog, straight to the save."""
        self._open_history_dialog(save_now=True)

    def _history_dialog(self, *, save_now: bool = False) -> Any:
        """The Version History dialog for the open file (not yet shown):
        an .rbdz's versions are the ones inside it."""
        from raptor.gui.ui.history_dialog import HistoryDialog
        from raptor.api import history
        assert self._current_file
        in_file = history.in_file(self._current_file)
        return HistoryDialog(self, self._current_file,
                             history.store_for(self._current_file),
                             current_model=self._rbd,
                             save_current=self._save_for_history,
                             current_state=self._history_current_state,
                             start_save=save_now,
                             version_saved=self._set_version_basis_by_id,
                             versions_changed=self._versions_changed,
                             save_version=(self._save_version_in_file
                                           if in_file else None),
                             version_info=self._version_dialog_info,
                             edit_versions=(self._edit_versions_in_file
                                            if in_file else None))

    def _open_history_dialog(self, *_checked, save_now: bool = False):
        """File ▸ Version History: browse or restore saved versions."""
        if not self._current_file:
            return
        from PySide6.QtWidgets import QDialog
        from raptor.api import history
        in_file = history.in_file(self._current_file)
        dialog = self._history_dialog(save_now=save_now)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        snapshot = dialog.snapshot
        if snapshot is None:
            return
        if dialog.action == "open":
            try:
                rbd = self._snapshot_model(snapshot)
            except Exception as exc:  # noqa: BLE001 - show the snapshot file
                msgbox.critical(
                    self, "Open Version Failed",
                    f"Could not open {snapshot.time_text()}:\n\n{exc}")
                return
            target = self._spawn_window()
            target._load_into_app(rbd, None)
            from raptor.gui.ui.history_dialog import version_name
            target._copy_of = (Path(self._current_file).stem,
                               version_name(snapshot))
            target._update_title()
            with_results = bool(
                in_file and getattr(snapshot, "has_results", False)
                and target._restore_archive_results(
                    self._current_file, version_id=snapshot.id))
            target._statusbar.showMessage(
                (i18n.tr("Opened {which} and its results as an unsaved "
                         "model — Save As to keep it") if with_results else
                 i18n.tr("Opened {which} as an unsaved model — Save As to "
                         "keep it")).format(which=version_name(snapshot)),
                10000)
            return
        if dialog.action == "restore":
            if self._refuse_during_run("restore a version"):
                return
            if getattr(self._rbd, "protected_file", False):
                msgbox.warning(
                    self, "Protected File",
                    "This model is marked as overwrite-protected: it cannot "
                    "be restored. Save a copy instead.")
                return
            if in_file:
                self._restore_in_file_version(snapshot)
                return
            from raptor.gui.ui.dialogs import question_box
            from raptor.gui.ui.history_dialog import version_name
            if self._history_changed_on_disk(self._current_file):
                if not question_box(
                        self, "File Changed Outside RAPTOR Studio",
                        f"{Path(self._current_file).name} is different on "
                        "disk from the newest version in History: another "
                        "program, or an earlier session, changed it.\n\n"
                        "Restoring replaces those changes. A copy of the "
                        "file as it is now is recorded in History first, so "
                        "you can recover them from this list.\n\nContinue?",
                        yes_text="Continue", no_text="Cancel"):
                    return
            # Versions keep the model only: results the file holds now are
            # not recorded, so say they go.
            results_note = ("\n\n" + i18n.tr(
                "The results saved in the file are not kept in History; "
                "restoring removes them.")) if self._file_holds_results() \
                else ""
            # The restore question comes first, with the unsaved-changes
            # choice folded into it: Cancel leaves the edits untouched.
            if not self._ask_restore(
                    i18n.tr("Replace {name} with {which}?").format(
                        name=Path(self._current_file).name,
                        which=version_name(snapshot))
                    + "\n\n" + i18n.tr(
                        "The current file is recorded in History first, so "
                        "this is reversible.") + results_note):
                return
            try:
                # An .rbd cannot hold versions, so there is nowhere in the
                # file to keep the state being replaced. Restore the legacy
                # state-folder version directly.
                history.restore(self._current_file, snapshot.id)
                restored = self._open_model_any(self._current_file)
                self._load_into_app(restored, self._current_file)
                self._arm_archive_baseline(self._current_file)
                self._undo_stack.setClean()
                self._dirty = False
                self._set_version_basis(snapshot)
                self._update_title()
            except Exception as exc:  # noqa: BLE001
                msgbox.critical(self, "Restore Failed",
                                f"Could not restore the version:\n\n{exc}")
                return
            self._statusbar.showMessage(
                i18n.tr("Restored {which}").format(
                    which=version_name(snapshot)), 8000)

    def _content_stamp(self) -> tuple[int, str | None, int]:
        """What "the document as it is now" is: undo position, the result
        set on screen, and a counter bumped whenever the results change.

        A save compares the stamp from before the write with the one after
        it: a run that finished while the archive was being written changed
        the document, so the file does not hold it and the window stays
        unsaved.
        """
        return (self._undo_stack.index(), self._results.run_id(),
                getattr(self, "_content_generation", 0))

    def _mark_saved(self, stamp: tuple[int, str | None, int]) -> None:
        """Clear the unsaved flag, unless the document changed mid-save."""
        if self._undo_stack.index() == stamp[0]:
            self._undo_stack.setClean()
        self._dirty = self._content_stamp() != stamp
        self._debug_dirty = False
        self._update_title()

    # -- which version the model on screen is based on ------------------
    _version_basis: str | None = None
    #: ``(file stem, version name)`` of a version opened as a copy, for the
    #: title of its unsaved window.
    _copy_of: tuple[str, str] | None = None
    #: The status-bar text of the last "Opened saved results" message.
    _opened_results_message: str | None = None
    #: The basis version's id, and the model revision at which the model on
    #: screen equals it (None: it no longer does, so the title says "based
    #: on").
    _version_basis_id: str | None = None
    _version_basis_index: int | None = None

    def _undo_index(self) -> int:
        """Counts model edits (`_mark_dirty`) and loads: the stamp that
        says whether the model on screen is still the basis version's."""
        return int(getattr(self, "_model_revision", 0))

    def _set_version_basis(self, shot: Any, *, exact: bool = True) -> None:
        from raptor.gui.ui.history_dialog import version_name
        self._version_basis = version_name(shot)
        self._version_basis_id = shot.id
        self._version_basis_index = self._undo_index() if exact else None

    def _version_basis_title(self) -> str:
        """The basis for the title bar: the version's name when the model on
        screen is that version, "based on <name>" once it has moved on."""
        basis = getattr(self, "_version_basis", None)
        if not basis:
            return ""
        index = getattr(self, "_version_basis_index", None)
        if index is not None and index == self._undo_index():
            return basis
        return i18n.tr("based on {version}").format(version=basis)

    def _rescan_version_basis(self, path: str | None, *, keep: bool) -> None:
        """Name the version the file on disk is. The current basis stays when
        it still matches (a newer version may hold the same model); else
        the newest match. With *keep*, a file that matches none (edited
        since) keeps its basis, shown as "based on"; a basis that no longer
        exists is cleared."""
        from raptor.api import history
        snaps: list[Any] = []
        digest = None
        if path:
            try:
                digest = history.digest(path)
                snaps = list(history.snapshots(path))
            except Exception:  # noqa: BLE001 - no version shown
                snaps = []
        current_id = self._version_basis_id if keep else None
        cur = next((s for s in snaps if s.id == current_id), None)
        matches = [s for s in snaps if digest and s.sha256 == digest]
        was_exact = (cur is not None
                     and self._version_basis_index == self._undo_index())
        if cur is not None and any(s.id == cur.id for s in matches):
            self._set_version_basis(cur, exact=True)
            if not was_exact and self._has_unsaved_changes():
                self._version_basis_index = None
        elif matches:
            self._set_version_basis(
                max(matches, key=lambda s: s.created), exact=True)
        elif cur is not None:
            self._set_version_basis(cur, exact=False)
        else:
            self._version_basis = None
            self._version_basis_id = None
            self._version_basis_index = None

    def _versions_changed(self) -> None:
        """A version was renamed or deleted in the History dialog: the title
        follows (a deleted basis is cleared)."""
        if self._current_file:
            self._rescan_version_basis(self._current_file, keep=True)
            self._update_title()

    def _set_version_basis_by_id(self, version_id: str) -> None:
        from raptor.api import history
        if not self._current_file:
            return
        try:
            shot = next((s for s in history.snapshots(self._current_file)
                         if s.id == version_id), None)
        except Exception:  # noqa: BLE001
            return
        if shot is not None:
            self._set_version_basis(shot)
            self._update_title()

    def _save_failed_text(self, exc: BaseException, path: str) -> str:
        from raptor.gui.run_text import save_disk_full_text
        return (save_disk_full_text(exc, path)
                or f"Failed to save:\n{exc}")

    def _arm_archive_baseline(self, path: str | None) -> None:
        """Results shown on an open `.rbdz` that are not its own make it
        unsaved. Armed after every load of an archive (open, restore of a
        version), not only the Open command."""
        self._archive_baseline_file = (
            path if path and str(path).lower().endswith((".rbdz", ".rbds"))
            else None)
        self._update_results_indicator()

    def _archive_results_diverged(self) -> None:
        """Results are part of a document that saves them (an .rbdz or
        .rbds with "Save results in this file" on): when the ones on screen
        stop being the file's own (a new run, or cleared), the document has
        unsaved changes, so Save, the close prompt and Save version now
        write the file with the current results first. A file that does not
        save results is untouched. Runs from the Results dock's
        `contents_changed`; ignored while a file is being opened.
        """
        self._content_generation = getattr(self, "_content_generation", 0) + 1
        self._update_results_indicator()
        # "Opened saved results from ..." no longer describes the screen
        # once the results change (a run, or cleared).
        opened = getattr(self, "_opened_results_message", None)
        if opened and not getattr(self, "_loading_model", False):
            if self._statusbar.currentMessage() == opened:
                self._statusbar.clearMessage()
            self._opened_results_message = None
        current = getattr(self, "_current_file", None)
        if (not current or not self._can_hold_results()
                or not self._saves_results()
                or getattr(self, "_archive_baseline_file", None) != current
                or getattr(self, "_loading_model", False)):
            return
        results = self._results
        shown = results.has_results()
        own = bool(getattr(results, "_archive_source", ""))
        if (shown and not own) or (
                not shown and getattr(self, "_archive_had_results", False)):
            if not self._dirty:
                self._dirty = True
                self._update_title()

    def _clear_archive_results_temp(self) -> None:
        """Drop the extracted result files of a previously opened `.rbdz`."""
        temp = getattr(self, "_archive_temp", None)
        self._archive_temp: Any = None    # a TemporaryDirectory while open
        self._archive_files: dict[str, Any] = {}
        self._archive_had_results = False
        if temp is not None:
            try:
                temp.cleanup()
            except OSError:
                pass

    def _restore_archive_results(self, path: str,
                                 version_id: str | None = None) -> bool:
        """Put a file's saved result set back on the Results dock (with
        *version_id*: the results kept with that version inside an .rbdz).

        The result entries (an `.rbdz`'s `results/`, an `.rbds`'s `results`
        key) are written to a temporary directory and passed as lazy line
        sources, so a 475 MB plot is never read into memory just to reopen
        the archive.

        Decompressing the entries runs on a worker with the status bar's
        loading progress: a large archive used to freeze the window here,
        after the "Opening…" indicator had already gone. The dock's own
        build then runs under the same stage progress a live run uses, so
        the window keeps painting throughout.
        """
        import json
        import tempfile
        self._clear_archive_results_temp()
        temp = tempfile.TemporaryDirectory(prefix="raptor_rbdz_")
        destination = temp.name
        suffix = str(path).lower()

        def work(progress):
            if version_id is not None:
                from raptor.core.fileio.rbdz_versions import (
                    extract_version_results)
                return extract_version_results(
                    path, version_id, destination, progress=progress)
            if suffix.endswith(".rbds"):
                from raptor.core.fileio.result_entries import write_entries
                return write_entries(
                    rbds_io.read_saved_results(path)[1], destination)
            from raptor.core.fileio.rbdz import extract_results
            files, _manifest = extract_results(
                path, destination, progress=progress)
            return files

        self._statusbar.showMessage(
            i18n.tr("Loading saved results from {name}…").format(
                name=Path(path).name))
        try:
            from raptor.gui.ui import save_progress
            files = save_progress.run_load_blocking(
                self, work, name=Path(path).name)
        except Exception as exc:  # noqa: BLE001 - show the file, don't crash
            temp.cleanup()
            msgbox.warning(
                self, "Saved Results Not Read",
                f"{Path(path).name} opened, but its saved results could not "
                f"be read:\n\n{exc}")
            return False
        if not files:
            temp.cleanup()
            if suffix.endswith(".rbdz"):
                self._statusbar.showMessage(
                    f"{Path(path).name}: no saved results in this archive",
                    6000)
            return False
        summary = {}
        summary_path = files.get("summary.json")
        if summary_path is not None:
            try:
                summary = json.loads(summary_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                summary = {}
        self._archive_temp = temp
        self._archive_files = dict(files)
        self._archive_had_results = True
        summary_dict = summary if isinstance(summary, dict) else {}
        from raptor.core.fileio.result_entries import name_only
        source_name = (name_only(str(summary_dict.get("model_name") or ""))
                       or Path(path).name)

        def populate(progress):
            return self._results.set_archive_results(
                files, summary_dict, rbd=self._rbd, source_name=source_name,
                progress=progress)

        ran, shown = self._populate_results(populate)
        if not ran:
            # Another population owns the dock (not an Open path, which is
            # refused while a run is in flight); do what this call did
            # before the progress wrapper rather than leave results out.
            shown = populate(None)
        if shown:
            self._results_show_action.setEnabled(True)
            self._results_float_action.setEnabled(True)
            # The archive carries the structured analyses too, so the
            # canvas overlays and hierarchy status are available exactly
            # as after a live run.
            self._sync_overlay_actions(self._results._report_data)
            self._apply_hier_status(self._results._report_data)
            runs = summary.get("num_runs") if isinstance(summary, dict) else None
            if version_id is None:
                name = Path(path).name
                if isinstance(runs, int):
                    text = (i18n.tr("Opened saved results from {name} "
                                    "({runs:,} run)") if runs == 1 else
                            i18n.tr("Opened saved results from {name} "
                                    "({runs:,} runs)"))
                else:
                    text = i18n.tr("Opened saved results from {name}")
                opened = text.format(name=name, runs=runs or 0)
                self._opened_results_message = opened
                self._statusbar.showMessage(opened, 8000)
            self._file_results_generation = getattr(
                self, "_content_generation", 0)
        else:
            self._clear_archive_results_temp()
        self._update_results_indicator()
        # Restoring results can grow the Results dock's minimum height and
        # add/remove status items after the window was last laid out. On a
        # maximised window no resize follows to trigger the usual self-heal,
        # so ask for one here: the status bar must stay visible and sized.
        QTimer.singleShot(0, self, self._ensure_status_bar_visible)
        QTimer.singleShot(0, self, self._fit_status_readouts)
        return shown


    def _save_message(self, path: str) -> tuple[str, int]:
        """The status-bar text after a successful save, and how long to show it."""
        name = Path(path).name
        suffix = Path(path).suffix.lower()
        saves = (suffix in (".rbds", ".rbdz")
                 and bool(getattr(self, "_save_results", False)))
        if suffix == ".rbds":
            if saves and self._file_holds_results():
                return i18n.tr(
                    "Saved: {name} (the results it already held are kept; "
                    "Remove Results from File drops them)"
                ).format(name=name), 8000
            if self._results.has_results():
                return i18n.tr(
                    "Saved: {name} (model only — save as .rbdz to keep "
                    "results)").format(name=name), 8000
        if suffix != ".rbdz":
            return i18n.tr("Saved: {name}").format(name=name), 4000
        if not saves and self._results.has_results():
            return i18n.tr(
                "Saved archive: {name} (model only — results left out)"
            ).format(name=name), 8000
        runs = self._results.run_count()
        if runs == 1:
            return i18n.tr(
                "Saved archive: {name} ({runs:,} run of results included)"
            ).format(name=name, runs=runs), 8000
        if runs:
            return i18n.tr(
                "Saved archive: {name} ({runs:,} runs of results included)"
            ).format(name=name, runs=runs), 8000
        return i18n.tr(
            "Saved archive: {name} (model only — run the model to include "
            "results)").format(name=name), 8000

    def _save_file(self) -> bool:
        """Save to the current file. True when the file was written."""
        if self._rbd is None or getattr(self, "_save_in_progress", False):
            return False
        if self._current_file is None:
            # New, never-saved model: Save means "choose a location".
            return bool(self._save_file_as())
        try:
            self._commit_open_edits()        # before the stamp: it is an edit
            stamp = self._content_stamp()
            if not self._write_model(self._current_file):
                if getattr(self, "_save_redirected", False):
                    # The Part Library question sent this save to Save As
                    # .rbds, which wrote the file and marked it saved.
                    self._save_redirected = False
                    return True
                self._statusbar.showMessage("Save cancelled")
                return False
            self._mark_saved(stamp)
            self._rescan_version_basis(self._current_file, keep=True)
            self._update_title()
            self._update_results_indicator()
            message, timeout = self._save_message(self._current_file)
            moved = int(getattr(self, "_versions_moved", 0) or 0)
            self._versions_moved = 0
            if moved:
                message = (i18n.tr("{message} — moved {n} version from this "
                                   "computer into the file")
                           if moved == 1 else
                           i18n.tr("{message} — moved {n} versions from "
                                   "this computer into the file")
                           ).format(message=message, n=moved)
                timeout = max(timeout, 10000)
            self._statusbar.showMessage(message, timeout)
            return True
        except Exception as e:
            msgbox.critical(self, "Save Failed",
                            self._save_failed_text(e, self._current_file))
            return False

    def _untitled_save_path(self) -> str:
        """Where Save As starts for a model with no file: its title, else
        the name of the example it was opened from (or "Untitled"), in the
        folder of the most recent file, else Documents."""
        meta = getattr(self._rbd, "project_meta", None) or {}
        name = re.sub(r'[\\/:*?"<>|]+', "_", meta.get("name") or "") \
            or getattr(self, "_untitled_name", None) or "Untitled"
        recent = [p for p in settings.get_list("files/recent") if p]
        # A recent entry can be relative (an example opened by a relative
        # path). Save As must still propose an absolute folder.
        folder = (os.path.dirname(os.path.abspath(recent[0])) if recent
                  else os.path.join(os.path.expanduser("~"), "Documents"))
        if not os.path.isdir(folder):
            folder = os.path.expanduser("~")
        return os.path.join(folder, name + ".rbds")

    def _default_save_path(self, file_name: str) -> str:
        """A full path for a Save/Export dialog that writes `file_name`
        (an extension or a suffix such as "_data_table.xlsx" after the
        model's name): the model's own name and folder; for a model with no
        file, the name and folder Save As would propose. A bare name made
        the dialog open in the program's working folder."""
        base = self._current_file or self._untitled_save_path()
        folder, stem = os.path.dirname(base), Path(base).stem
        return os.path.join(folder, stem + file_name)

    def _save_file_as(self, suffix: str | None = None) -> bool:
        """Save under a new name. True when the file was written.

        `suffix` (".rbdz") is the format to suggest; by default the open
        file's own archive format, else .rbds."""
        if self._rbd is None or getattr(self, "_save_in_progress", False):
            return False
        self._commit_open_edits()
        dlg = self._make_file_dialog("Save Model As", QFileDialog.AcceptMode.AcceptSave)
        # Save As suggests the open file's own format: docs/RBDS_FORMAT.md
        # says a legacy .rbd "is re-saved as .rbd unless you explicitly
        # Save As .rbds", and the dialog's filter already selects Classic
        # RAPTOR for one. A model with no file gets .rbds. A redirect from
        # the legacy Part Library warning supplies the target the user
        # already chose (same folder and stem, .rbds).
        suggested = (getattr(self, "_save_as_suggestion", None)
                     or self._current_file
                     or self._untitled_save_path())
        self._save_as_suggestion = None
        own = Path(str(suggested)).suffix.lower()
        suffix = suffix or (own if own in (".rbdz", ".rbd") else ".rbds")
        stem = suggested.rsplit(".", 1)[0] if "." in suggested \
            else suggested
        suggested = stem + suffix
        dlg.selectFile(suggested)
        if not dlg.exec() or not dlg.selectedFiles():
            return False
        path = dlg.selectedFiles()[0]
        if not path:
            return False
        if not str(path).lower().endswith((".rbds", ".rbdz", ".rbd")):
            # No extension: the filter the user chose names the format, so
            # selecting "RAPTOR Studio Models and Results" and typing "plant" saves
            # plant.rbdz instead of silently falling back to .rbds.
            path += _suffix_for_filter(dlg.selectedNameFilter(), suffix)
        from raptor.gui import open_models
        other = open_models.window_for_file(path)
        if other is not None and other is not self:
            msgbox.warning(
                self, "File Already Open",
                f"{Path(path).name} is open in another RAPTOR Studio "
                "window. Close that window or save to a different file.")
            return False
        old_file = self._current_file
        options = self._ask_save_as_options(old_file, path)
        if options is None:
            self._statusbar.showMessage("Save cancelled")
            return False
        was_saving = getattr(self, "_save_results", False)
        was_bytes = getattr(self, "_file_results_bytes", 0)
        if str(path).lower().endswith(".rbdz"):
            self._save_results = options.include_results
        try:
            stamp = self._content_stamp()
            if not self._write_model(path):
                if getattr(self, "_save_redirected", False):
                    # The legacy Part Library question sent this Save As to
                    # a .rbds path, which wrote and saved itself.
                    self._save_redirected = False
                    return True
                self._save_results = was_saving
                self._file_results_bytes = was_bytes
                self._statusbar.showMessage("Save cancelled")
                return False
        except Exception as e:
            self._save_results = was_saving
            self._file_results_bytes = was_bytes
            msgbox.critical(self, "Save Failed",
                            self._save_failed_text(e, path))
            return False
        copied = 0
        if options.copy_versions and old_file:
            copied = self._copy_versions(old_file, path)
        # Queued version changes were for the old file, which this did not
        # write; the new file starts from what was just saved.
        self._pending_version_edits = None
        self._migrating_ids = []
        self._current_file = path
        self._arm_archive_baseline(path)
        self._mark_saved(stamp)
        self._rescan_version_basis(path, keep=False)
        # A model saved for the first time now has a file: Save becomes
        # available.
        self._refresh_commands()
        self._update_title()
        self._remember_recent(path)
        message, timeout = self._save_message(path)
        if copied:
            message = (i18n.tr("{message} — {n} version brought along")
                       if copied == 1 else
                       i18n.tr("{message} — {n} versions brought along")
                       ).format(message=message, n=copied)
            timeout = max(timeout, 8000)
        self._statusbar.showMessage(message, timeout)
        return True

    def _ask_save_as_options(self, old_file: str | None, path: str):
        """What Save As takes along (see `save_options`); None = cancel.

        Asks only when the old file has versions the new one would not
        share (another name or format) or an archive could carry results.
        """
        from raptor.api import history
        from raptor.gui.ui import save_options
        versions = 0
        results_dropped = False
        lost_n = lost_bytes = 0
        if old_file and not history.shares_history(old_file, path):
            try:
                shots = history.available_snapshots(old_file)
            except Exception:  # noqa: BLE001 - an unreadable history asks nothing
                shots = []
            # A legacy .rbd cannot hold versions, so there is nothing to
            # offer to bring into one.
            versions = len(shots) if history.supports_versions(path) else 0
            # Only an .rbdz keeps results with its versions.
            if not history.keeps_results(path):
                kept = [s for s in shots if getattr(s, "has_results", False)]
                results_dropped = bool(kept)
                lost_n = len(kept)
                lost_bytes = sum(int(getattr(s, "results_stored_bytes", 0))
                                 for s in kept)
        # The file's "Save results in this file" setting, asked when the new
        # file can hold results and there are results (or the setting is on).
        on = bool(getattr(self, "_save_results", False))
        shown = self._results.has_results()
        if (shown and self._can_hold_results(path)
                and not self._can_hold_results(old_file or "")):
            # The source (an .rbds, .rbd or a new model) could not save
            # results, so its setting says nothing: offer to keep them.
            on = True
        runs = ((self._results.run_count() if shown else 0)
                if self._can_hold_results(path) and (shown or on) else None)
        # An .rbdz saved as an .rbds: its results on screen are not kept.
        drops_screen = bool(
            shown and not self._can_hold_results(path)
            and _suffix_of(path) == ".rbds"
            and (self._can_hold_results(old_file or "")
                 or self._file_holds_results()))
        extra: dict[str, Any] = (
            {"versions_results_dropped": True,
             "versions_results_count": lost_n,
             "versions_results_bytes": lost_bytes} if results_dropped
            else {})
        if drops_screen:
            extra["screen_results_dropped"] = True
        target_versions = 0
        if (history.supports_versions(path) and Path(path).is_file()
                and (not old_file
                     or not history.shares_history(old_file, path))):
            try:
                target_versions = len(history.snapshots(path))
            except Exception:  # noqa: BLE001 - an unreadable target asks nothing
                target_versions = 0
            if target_versions:
                extra["target_versions"] = target_versions
        return save_options.ask_save_options(
            self, new_name=Path(path).name,
            old_name=Path(old_file).name if old_file else "",
            versions=versions, results_runs=runs, results_on=on, **extra)

    def _copy_versions(self, old_file: str, path: str) -> int:
        """Copy *old_file*'s versions to *path*; how many were added."""
        from raptor.api import history
        try:
            return history.copy_history(old_file, path)
        except Exception as exc:  # noqa: BLE001 - OSError, HistoryError
            msgbox.warning(
                self, "Versions not copied",
                i18n.tr("{new} was saved, but its versions could not be "
                        "copied ({exc}). They are still listed under {old}."
                        ).format(new=Path(path).name, exc=exc,
                                 old=Path(old_file).name))
            return 0


def _suffix_of(path: str | None) -> str:
    return Path(path).suffix.lower() if path else ""
