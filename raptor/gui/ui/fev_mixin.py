"""Failure Effects View in the main window.

Raptor 7's Failure Effects View is a mode of its own: the model is shown in
its all-operating state (phase 1), a click fails or restores an element, the
phase arrows and the two erasers move through the scenario, and a text summary
and a log file say what the system is doing. Nothing is simulated. The engine
side is `raptor.core.engine.fev.FevSession`; this module is only the window.

A mixin rather than a collaborator for the same reason as
`run_experiment_mixin`: every method reaches a dozen pieces of window state.

Expects on `self`: `_rbd`, `_diagram_dock.view`, `_statusbar`,
`_fev_view_action`, `_fev_undo_stack`, `_undo_group`, `_fev_status_dialog`,
`_fev_status_text`, `_fev_inspector`, `_fev_inspector_dock`,
`_inspector_dock`, `_step_session`, `_run_or_step_active()`,
`_invalidate_step_session()`, `_refresh_commands()`, `_update_system_swatch()`.
"""
from __future__ import annotations

from raptor.gui.ui import msgbox

from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from PySide6.QtGui import QUndoCommand
from PySide6.QtWidgets import QApplication, QMessageBox, QWidget

from raptor.core.engine.fev_history import FevHistory
from raptor.gui.ui import filedialogs as fdg

if TYPE_CHECKING:
    import PySide6.QtGui
    import PySide6.QtWidgets
    import raptor.core.fileio.rbd
    import raptor.gui.ui.diagram
    from raptor.core.engine.fev import FevSession


class FevMixin:
    """Enter / leave Failure Effects View, act on elements, move through phases."""

    _fev: FevSession | None = None
    _fev_status_dialog: Any = None
    _fev_status_text: Any = None
    _fev_history: FevHistory | None = None

    if TYPE_CHECKING:      # pragma: no cover - typing only
        # What this mixin needs from the host (checked by mypy, so a typo or a removed
        # member is an error here rather than an AttributeError at run time).
        # `x: Any  # really T | None` marks an attribute the host sets to None first and
        # fills in later: declaring it as `T` would be wrong and `T | None` would force
        # a None check at every use, so it stays Any with its real type noted.
        _diagram_dock: raptor.gui.ui.diagram.DiagramDock
        def _hide_panel(self, dock: Any) -> None: ...
        def _show_panel(self, dock: Any, *, raise_: bool = ...) -> None: ...
        _fev_undo_stack: PySide6.QtGui.QUndoStack
        _undo_stack: PySide6.QtGui.QUndoStack
        _undo_group: PySide6.QtGui.QUndoGroup
        _fev_inspector: Any
        def _on_fev_element_locate(self, kind: str, element_id: int) -> None: ...
        def _hide_phase_labels(self) -> None: ...
        def _invalidate_step_session(self) -> Any: ...
        def _model_for_engine(self, copy: bool = ...) -> Any: ...
        def _update_phase_labels(self, system_state: Any) -> None: ...
        def _note_whole_model_tool(self, tool: str) -> None: ...
        def _selected_element_refs(self) -> list: ...
        def _open_breakpoint_dialog(self, targets: list) -> None: ...
        _rbd: Any  # really raptor.core.fileio.rbd.RbdFile | None
        def _refresh_commands(self, state: Any = ..., only: set[str] | None = ...) -> None: ...
        _statusbar: PySide6.QtWidgets.QStatusBar
        def _update_system_swatch(self, colour: Any, force: bool = ...) -> None: ...
        def _zoom_to_selection(self) -> Any: ...

    # ---- entering and leaving ------------------------------------------------

    def _on_fev_toggle(self, checked: bool) -> None:
        if checked:
            if not self._enter_fev():
                self._set_fev_check(False)
        else:
            self._leave_fev()

    def _set_fev_check(self, on: bool) -> None:
        act = getattr(self, "_fev_view_action", None)
        if act is not None and act.isChecked() != on:
            act.blockSignals(True)
            act.setChecked(on)
            act.blockSignals(False)

    def _enter_fev(self) -> bool:
        if self._fev is not None:
            return True
        if self._rbd is None:
            return False
        if getattr(self, "_run_in_progress", False):
            self._statusbar.showMessage(
                "Failure Effects: stop the run first", 6000)
            return False
        if getattr(self, "_step_session", None) is not None:
            ans = QMessageBox.question(
                self,  # type: ignore[arg-type]
                "Failure Effects",
                "A stepped run is in progress. Opening Failure Effects View "
                "discards it. Continue?")
            if ans != QMessageBox.StandardButton.Yes:
                return False
            self._invalidate_step_session()
        from raptor.core.engine.errors import UnrunnableModel
        from raptor.core.engine.fev import FevSession
        # Building the engine model is the long pole on a large model. It
        # runs on the GUI thread (the engine is single-threaded by design),
        # so report its own progress and pump the event loop between slices;
        # otherwise the window is a white rectangle that looks hung for as
        # long as the build takes.
        self._note_whole_model_tool("Failure Effects")  # type: ignore[attr-defined]
        progress = _FevProgress(self)  # type: ignore[arg-type]
        QApplication.setOverrideCursor(_wait_cursor_shape())
        try:
            session = FevSession(self._model_for_engine(), progress=progress.report)
        except UnrunnableModel as exc:
            QApplication.restoreOverrideCursor()
            progress.close()
            msgbox.warning(self, "Failure Effects", str(exc))
            return False
        except Exception as exc:      # noqa: BLE001 - shown to the user, not swallowed
            QApplication.restoreOverrideCursor()
            progress.close()
            msgbox.critical(
                self, "Failure Effects",
                f"Failure Effects View could not start:\n{exc}")
            return False
        QApplication.restoreOverrideCursor()
        try:
            self._activate_fev(session, progress)
        finally:
            progress.close()
        return True

    def _activate_fev(self, session, progress) -> None:
        """Put a built session into the window and paint its first state."""
        progress.report("Colouring the diagram", 0, 1)
        self._fev = session
        self._fev_history = FevHistory(session)
        self._fev_undo_stack.clear()
        self._undo_group.setActiveStack(self._fev_undo_stack)
        self._set_fev_check(True)
        if not self._diagram_dock.isVisible():
            self._diagram_dock.show()
        self._diagram_dock.view.set_fev_view_open(True)
        self._refresh_commands()
        refresh_chips = getattr(self, "_refresh_breakpoint_chips", None)
        if callable(refresh_chips):
            refresh_chips()
        fev_inspector_dock = getattr(self, "_fev_inspector_dock", None)
        if fev_inspector_dock is not None:
            self._show_panel(fev_inspector_dock)
        # Applying a new colour to every visible item is a bulk paint,
        # not an animation. Freeze the canvas while it happens so the
        # progress dialog's event pumps do not repaint the whole scene
        # once per slice; one repaint follows when the state is final.
        view = self._diagram_dock.view
        view.setUpdatesEnabled(False)
        try:
            self._fev_refresh(
                "Failure Effects View — click a block to fail or restore it",
                progress=progress.report)
        finally:
            view.setUpdatesEnabled(True)
            view.viewport().update()
            # The first paint after the bulk update is the expensive
            # one: do it while the progress window still explains the
            # wait, not after it has vanished.
            QApplication.processEvents()

    def _update_fev_phase_labels(self, session) -> None:
        """Show the active phase chip beside the system swatch in FEV."""
        from types import SimpleNamespace
        from raptor.core.engine.system_status import MissionStatus
        if not getattr(session, "phased", False):
            self._hide_phase_labels()
            return
        phases = getattr(session.model, "phases", []) or []
        idx = int(getattr(session, "phase_number", 1) or 1)
        mission = (bool(phases[idx - 1].mission)
                   if 1 <= idx <= len(phases) else False)
        ss = getattr(getattr(session, "cascade", None), "system_state", None)
        ph = SimpleNamespace(
            current_phase=idx,
            term_counter=int(getattr(ss, "term_counter", 0) or 0),
            mission_status=(MissionStatus.MISSION if mission
                            else MissionStatus.NON_MISSION))
        self._update_phase_labels(ph)

    def _leave_fev(self) -> None:
        if self._fev is None:
            return
        if getattr(self, "_fev_status_dialog", None) is not None:
            self._fev_status_dialog.close()
        self._fev = self._fev_history = None
        self._undo_group.setActiveStack(self._undo_stack)
        self._fev_undo_stack.clear()
        view = self._diagram_dock.view
        view.set_fev_view_open(False)
        view.clear_live_states()
        self._update_system_swatch(None)
        self._hide_phase_labels()
        fev_inspector_dock = getattr(self, "_fev_inspector_dock", None)
        if fev_inspector_dock is not None:
            self._hide_panel(fev_inspector_dock)
        inspector_dock = getattr(self, "_inspector_dock", None)
        if inspector_dock is not None and inspector_dock.isVisible():
            # The Failure Effects tab shared the Inspector's slot; put the
            # normal property editor back in front when the mode ends.
            inspector_dock.raise_()
        self._set_fev_check(False)
        self._refresh_commands()
        refresh_chips = getattr(self, "_refresh_breakpoint_chips", None)
        if callable(refresh_chips):
            refresh_chips()
        self._statusbar.showMessage("Left Failure Effects View", 4000)

    # ---- drawing -------------------------------------------------------------

    def _fev_refresh(self, message: str = "", *, progress=None) -> None:
        s = self._fev
        if s is None:
            return
        self._diagram_dock.view.update_live_states(
            s.model.blocks_by_id, model=s.model,
            phase=s.phase_number if s.phased else None,
            progress=progress)
        self._update_system_swatch(s.system_color, force=True)
        self._update_fev_phase_labels(s)
        refresh_chips = getattr(self, "_refresh_breakpoint_chips", None)
        if callable(refresh_chips):
            refresh_chips()
        show_criticality = self._fev_show_criticality()
        flow = s.capacity()
        fev_inspector = getattr(self, "_fev_inspector", None)
        if fev_inspector is not None:
            fev_inspector.update_session(
                s, show_criticality=show_criticality, capacity=flow,
                usual_flow=self._fev_history.usual_flow()
                if flow is not None and self._fev_history else None)
        text = f"{message} — " if message else ""
        text += f"System {s.system_color.value}"
        if s.phased:
            n = len(s.model.phases)
            text += f" — Phase {s.phase_number}/{n} \"{s.model.phases[s.phase_number - 1].phase_name}\""
        if s.fev_dep_group:
            text += f" — {len(s.fev_dep_group)} induced (hatched)"
        if show_criticality:
            from raptor.core.engine.reports import real_to_str
            text += f" — Criticality = {real_to_str(s.criticality)}"
        if flow is not None:
            # Not in Raptor 7's view: the flow this state delivers, as the
            # CLI's `fev --capacity` and the MCP tools report it.
            share = (f" ({flow['delivered_fraction']:.1%})"
                     if flow["delivered_fraction"] is not None else "")
            text += f" — Flow {flow['delivered']} of {flow['flow_generated']}{share}"
        self._statusbar.showMessage(text)
        if getattr(self, "_fev_status_dialog", None) is not None \
                and self._fev_status_dialog.isVisible():
            self._fev_status_text.setPlainText(self._fev_text())

    @staticmethod
    def _fev_show_criticality() -> bool:
        """The `show_criticality` developer option (Raptor 7's master-switch line
        `Criticality = x` in the status bar, the FMECA text and the SPF file)."""
        from raptor.gui import dev_settings
        return dev_settings.current_options().show_criticality

    def _fev_text(self) -> str:
        """The Failure Effects text, then the capacity lines for a model with
        capacity analysis (the written log keeps Raptor 7's format)."""
        from raptor.core.engine.fmeca import build_fmeca, capacity_lines
        session = self._fev
        assert session is not None   # only called while the view is open
        lines = build_fmeca(session, show_criticality=self._fev_show_criticality())
        flow = session.capacity()
        if flow is not None:
            lines = [*lines, *capacity_lines(flow)]
        return "\n".join(lines)

    # ---- acting on elements --------------------------------------------------

    def _fev_selected(self):
        """("block"|"event", id, name) for the single selected block or event."""
        from raptor.gui.ui.diagram import _BlockItem, _EventItem
        v = self._diagram_dock.view
        chosen = [it for it in v._scene.selectedItems()
                  if isinstance(it, (_BlockItem, _EventItem))]
        if len(chosen) != 1:
            return None
        it = chosen[0]
        if isinstance(it, _BlockItem):
            return "block", it._block_id, v.blocks[it._block_id].name
        return "event", it._event_id, v.events[it._event_id].name

    def _on_fev_fail(self) -> None:
        self._fev_trigger("fail")

    def _on_fev_repair(self) -> None:
        self._fev_trigger("repair")

    def _fev_trigger(self, mode: str) -> None:
        """Either order: an element already selected acts at once; otherwise the
        next click on one does."""
        if not self._enter_fev():
            self._set_fev_check(self._fev is not None)
            return
        picked = self._fev_selected()
        if picked is not None:
            self._fev_apply(mode, *picked)
            return
        self._diagram_dock.view.set_fev_armed(mode)
        self._statusbar.showMessage(
            f"{mode.title()} armed — click a block on the canvas (Esc to cancel)")

    def _on_fev_target_clicked(self, element_id: int, mode: str) -> None:
        """A click on the canvas while Failure Effects View is open."""
        if self._fev is None:
            return
        view = self._diagram_dock.view
        if mode == "event":
            event = self._fev.model.events_by_id.get(element_id)
            self._fev_apply("click", "event", element_id, event.name if event else "event")
        else:
            b = self._fev.model.blocks_by_id.get(element_id)
            self._fev_apply(mode, "block", element_id, b.name if b else "block")
        if mode in ("fail", "repair"):
            view.set_fev_armed("click")

    def _fev_apply(self, mode: str, kind: str, element_id: int, name: str) -> None:
        from raptor.core.model import BlockStatus, EventStatus
        s = self._fev
        if s is None:
            return
        if kind == "event":
            event = s.model.events_by_id[element_id]
            if (mode == "fail" and event.op_status != EventStatus.SUCCESS) or \
                    (mode == "repair" and event.op_status != EventStatus.FAILURE):
                self._statusbar.showMessage(f"Failure Effects — {name} is {event.op_status.value}; nothing to {mode}")
                return
            self._fev_do(self._fev_word(mode, event.op_status.value, name),
                         "click_event", element_id)
        else:
            b = s.model.blocks_by_id[element_id]
            operating = b.op_status == BlockStatus.RUNNING or (
                b.op_status == BlockStatus.STANDBY and b.sb_stress > 0.0)
            failed = b.op_status in (BlockStatus.REPAIRING, BlockStatus.PM)
            if (mode == "fail" and not operating) or (mode == "repair" and not failed):
                self._statusbar.showMessage(
                    f"Failure Effects — {name} is {b.op_status.value}; nothing to {mode}")
                return
            hatched = b.run_state.fev_induced_by_dependency
            self._fev_do(self._fev_word(mode, b.op_status.value, name),
                         "repair_block" if mode == "repair" else "click_block", element_id)
            if hatched and b.op_status == BlockStatus.IDLE and not (operating or failed):
                self._fev_refresh(name)
                self._statusbar.showMessage(
                    f"Failure Effects — {name} is Idle until what it depends on works again")
                return
            if not (operating or failed or hatched):
                # Raptor 7 ignores the click; say why nothing happened.
                self._fev_refresh(name)
                self._statusbar.showMessage(
                    f"Failure Effects — {name} is {b.op_status.value}, so a click does not fail it")
                return
        self._fev_refresh(name)

    @staticmethod
    def _fev_word(mode: str, state: str, name: str) -> str:
        """What a click did, for *Undo*."""
        if mode == "fail" or state in ("Running", "Standby", "Success"):
            return f"Fail {name}"
        if mode == "repair" or state in ("Repairing", "PM", "Failure"):
            return f"Repair {name}"
        return f"Change {name}"

    def _fev_do(self, text: str, action: str, *args: int) -> None:
        """Take a `FevSession` action, as one step of *Undo*."""
        history = self._fev_history
        if history is None:
            return
        before = history.actions
        if history.do(action, *args):
            self._fev_undo_stack.push(_FevStep(
                text, before, history.actions, self._fev_restore))

    def _fev_restore(self, actions: tuple) -> None:
        if self._fev is not None and self._fev_history is not None:
            self._fev_history.restore(actions)
            self._fev_refresh()

    def _on_fev_act(self, mode: str, kind: str, element_id: int) -> None:
        """*Fail* or *Repair* in a right-click menu."""
        if self._fev is None:
            return
        found = (self._fev.model.events_by_id if kind == "event"
                 else self._fev.model.blocks_by_id).get(element_id)
        if found is not None:
            self._fev_apply(mode, kind, element_id, found.name)

    # ---- phases and erasers --------------------------------------------------

    def _on_fev_phase_prev(self) -> None:
        if self._fev is not None and self._fev.phased:
            self._fev_do("Go to Phase", "previous_phase")
            self._fev_refresh()

    def _on_fev_phase_next(self) -> None:
        if self._fev is not None and self._fev.phased:
            self._fev_do("Go to Phase", "next_phase")
            self._fev_refresh()

    def _choose_fev_phase(self, labels: list[str], current: int) -> int | None:
        """Ask which phase to go to (Raptor 7's Go To Phase menu,  205): its position in `labels`,
        or None if cancelled. A seam: tests replace it."""
        from PySide6.QtWidgets import QInputDialog
        label, ok = QInputDialog.getItem(
            self,  # type: ignore[arg-type]
            "Go To Phase", "Phase:", labels, current - 1, False)
        return labels.index(label) + 1 if ok else None

    def _on_fev_goto_phase(self) -> None:
        s = self._fev
        if s is None or not s.phased:
            return
        labels = [f"{i:03d}  {p.phase_name}" for i, p in enumerate(s.model.phases, 1)]
        choice = self._choose_fev_phase(labels, s.phase_number)
        if choice is not None:
            self._on_fev_phase_chosen(choice)

    def _on_fev_phase_chosen(self, number: int) -> None:
        if self._fev is not None and self._fev.phased \
                and number != self._fev.phase_number:
            self._fev_do("Go to Phase", "goto_phase", number)
            self._fev_refresh()

    def _fev_element_at(self, global_pos: Any) -> tuple[str, int] | None:
        """The element under the pointer, which the menu then acts on."""
        view = self._diagram_dock.view
        if global_pos is None:
            return None
        item = view._menu_item(view.mapToScene(
            view.viewport().mapFromGlobal(global_pos)))
        for kind, attribute in (("block", "_block_id"), ("event", "_event_id"),
                                ("hier", "_hier_id"), ("node", "_node_id")):
            oid = getattr(item, attribute, None)
            if oid is not None:
                if not item.isSelected():
                    view._scene.clearSelection()
                    item.setSelected(True)
                return kind, int(oid)
        return None

    def _add_fev_element_entries(self, menu: Any, element: tuple[str, int]) -> None:
        from raptor.gui.ui.fev_inspector import add_causes, add_fail_and_repair
        if element[0] in ("block", "event"):
            add_fail_and_repair(menu, self._fev, element, self._on_fev_act)
        add_causes(menu, self._fev_inspector.causes_of(element),
                   lambda target: self._on_fev_element_locate(*target))
        menu.group()

    def _build_fev_menu(self, element: tuple[str, int] | None = None):
        """What can be done with `element`, then Raptor 7's Failure Effects
        right-click menu, with the ribbon's names and icons. As there, an
        entry is disabled with no phases, or at the top level."""
        from raptor.gui.ui.context_menu import ContextMenu
        menu = ContextMenu(cast(QWidget, self))
        if element is not None:
            self._add_fev_element_entries(menu, element)
        view = self._diagram_dock.view
        below = view._current_parent != 0
        phased = bool(self._fev and self._fev.phased)
        menu.command("analyse.fev_erase_phase", self._on_fev_erase_phase,
                     enabled=phased, why="this model has no phases",
                     tip="Clear the failures of this phase")
        menu.command("analyse.fev_erase_all", self._on_fev_erase_all,
                     tip="Everything operating, in every phase")
        menu.group()
        menu.command("analyse.fev_status", self._on_fev_show_status)
        menu.group()
        for command, run in (("model.hier_home", view.go_home),
                             ("model.hier_up", view.go_up)):
            menu.command(command, run, enabled=below,
                         why="this is the top level")
        menu.command("arrange.zoom_selection", self._zoom_to_selection,
                     text="Zoom to Selection")
        menu.group()
        # Same Breakpoints submenu as the normal canvas (creation-only in FEV:
        # FEV is a what-if view and never evaluates breakpoints).
        selected = []
        getter = getattr(self, "_selected_element_refs", None)
        if callable(getter):
            try:
                selected = getter()
            except Exception:
                selected = []
        bp_menu = menu.submenu("Breakpoints", "breakpoint_icon:text",
                               enabled=bool(selected),
                               why="select an element first")
        if selected:
            builder = getattr(self, "_build_breakpoint_submenu", None)
            if callable(builder):
                if len(selected) == 1:
                    ref = selected[0]
                    eid = int(ref.id)
                    if ref.kind.value == "link":
                        idx = self._debug_index() if hasattr(self, "_debug_index") else None
                        info = idx.links.get(eid) if idx is not None else None
                        if info is not None:
                            eid = int(info.file_id)
                    builder(bp_menu, ref.kind.value, eid)
                else:
                    builder(bp_menu, "", 0)
            else:
                act = bp_menu.addAction("Breakpoint…")
                act.triggered.connect(self._on_fev_breakpoint)
        return menu

    def _on_fev_breakpoint(self) -> None:
        targets = self._selected_element_refs()
        if targets:
            self._open_breakpoint_dialog(targets)

    def _exec_fev_menu(self, menu, global_pos) -> None:
        """A seam: `QMenu.exec` cannot be stubbed, so tests replace this."""
        menu.run(menu.ask(global_pos))

    def _on_fev_menu(self, global_pos) -> None:
        if self._fev is not None:
            self._exec_fev_menu(
                self._build_fev_menu(self._fev_element_at(global_pos)),
                global_pos)

    def _on_fev_erase_phase(self) -> None:
        if self._fev is not None and self._fev.phased:
            self._fev_do("Clear Failures", "refresh_phase")
            self._fev_refresh("Failures cleared")

    def _on_fev_erase_all(self) -> None:
        if self._fev is not None:
            self._fev_do("Reset All", "refresh_all")
            self._fev_refresh("Everything operating")

    # ---- the report ----------------------------------------------------------

    def _on_fev_show_status(self) -> None:
        """The state as text, in Raptor 7's layout, in a window that follows
        the session: to read, copy or save."""
        if self._fev is None:
            self._statusbar.showMessage("Failure Effects: open Failure Effects View first")
            return
        from PySide6.QtGui import QFontDatabase
        from PySide6.QtWidgets import (
            QDialog, QHBoxLayout, QPlainTextEdit, QPushButton, QVBoxLayout,
        )
        dlg = self._fev_status_dialog
        if dlg is None or not dlg.isVisible():
            dlg = QDialog(self)  # type: ignore[arg-type]
            dlg.setWindowTitle("Failure Effects Report")
            dlg.resize(640, 480)
            v = QVBoxLayout(dlg)
            self._fev_status_text = QPlainTextEdit()
            self._fev_status_text.setReadOnly(True)
            self._fev_status_text.setAccessibleName("Failure Effects Report")
            self._fev_status_text.setFont(
                QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
            v.addWidget(self._fev_status_text)
            row = QHBoxLayout()
            from raptor.gui.ui.dialog_help import add_help_button
            add_help_button(dlg, row)
            row.addStretch(1)
            for text, run in (("Copy", self._copy_fev_report),
                              ("Save As…", self._save_fev_report),
                              ("Close", dlg.close)):
                button = QPushButton(text)
                button.setAutoDefault(False)
                button.clicked.connect(run)
                row.addWidget(button)
            v.addLayout(row)
            self._fev_status_dialog = dlg
        self._fev_status_text.setPlainText(self._fev_text())
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()

    def _copy_fev_report(self) -> None:
        QApplication.clipboard().setText(self._fev_text())
        self._statusbar.showMessage("Copied the report", 4000)

    def _save_fev_report(self) -> None:
        path, _ = fdg.getSaveFileName(
            self._fev_status_dialog, "Save Failure Effects Report",
            "failure_effects.txt", "Text files (*.txt)")
        if not path:
            return
        try:
            Path(path).write_text(self._fev_text() + "\n", encoding="utf-8")
        except OSError as problem:
            msgbox.warning(self._fev_status_dialog, "Failure Effects Report",
                           f"Could not save the report:\n{problem}")
            return
        self._statusbar.showMessage(f"Saved {Path(path).name}", 6000)


class _FevStep(QUndoCommand):
    """One action of Failure Effects View."""

    def __init__(self, text: str, before: tuple, after: tuple,
                 restore: Callable[[tuple], None]) -> None:
        super().__init__(text)
        self._before, self._after = before, after
        self._restore = restore
        self._taken = True               # pushing a command calls redo()

    def undo(self) -> None:
        self._restore(self._before)

    def redo(self) -> None:
        if not self._taken:
            self._restore(self._after)
        self._taken = False


class _FevProgress:
    """A determinate "Preparing Failure Effects View" indicator.

    The engine build runs on the GUI thread; its progress callback is the
    only chance to repaint. Keep the dialog out of the way for the common
    sub-second build, and show it only once the work has actually outlived
    a brief threshold. Event pumping is throttled: each pump also lets the
    window paint, and pumping on every slice made a large level slower than
    the work it was reporting.
    """

    #: Do not flash a modal window for the usual fast model.
    SHOW_AFTER = 1.0

    def __init__(self, parent: QWidget) -> None:
        import time
        self._parent = parent
        self._started = time.monotonic()
        self._dialog: Any = None
        self._closed = False
        self._last = -1
        self._last_pump = 0.0

    def _ensure_dialog(self):
        if self._dialog is not None:
            return self._dialog
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QProgressDialog
        dlg = QProgressDialog(self._parent)
        dlg.setWindowTitle("Failure Effects View")
        dlg.setLabelText("Preparing Failure Effects View…")
        dlg.setRange(0, 100)
        dlg.setValue(0)
        dlg.setCancelButton(None)
        dlg.setMinimumDuration(0)
        dlg.setAutoClose(False)
        dlg.setAutoReset(False)
        dlg.setWindowModality(Qt.WindowModality.ApplicationModal)
        dlg.setMinimumWidth(420)
        self._dialog = dlg
        return dlg

    def report(self, stage: str, done: int, total: int) -> None:
        if self._closed:
            return
        import time
        done = max(0, int(done))
        total = max(0, int(total))
        if stage == "Reading blocks":
            value = 1 + int(54 * (done / total if total else 1.0))
        elif stage == "Analysing paths":
            value = 55 + int(35 * (done / total if total else 1.0))
        elif stage == "Preparing the view":
            value = 90 + int(5 * (done / total if total else 1.0))
        elif stage == "Colouring the diagram":
            value = 96 + int(4 * (done / total if total else 1.0))
        else:
            value = None
        now = time.monotonic()
        if now - self._started < self.SHOW_AFTER:
            return
        dlg = self._ensure_dialog()
        first_show = not dlg.isVisible()
        if first_show:
            dlg.show()
        if value is not None:
            value = max(value, self._last)
            self._last = value
            dlg.setValue(value)
        dlg.setLabelText(
            f"{stage} — {done:,} of {total:,}" if total > 1 else stage)
        # Repainting this dialog is not free (and each pump also lets the
        # window paint). Twice a second is enough to read as live; pumping
        # on every 64-item slice made a large flat level slower.
        if first_show or now - self._last_pump >= 0.5:
            self._last_pump = now
            QApplication.processEvents()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        dlg = self._dialog
        self._dialog = None
        if dlg is not None:
            dlg.close()
            dlg.deleteLater()
            QApplication.processEvents()


def _wait_cursor_shape():
    from PySide6.QtCore import Qt
    return Qt.CursorShape.WaitCursor
