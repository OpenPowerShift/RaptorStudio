"""Breakpoints dock and model persistence for the structured phase-1 debugger."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any
from uuid import uuid4

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QDockWidget

from raptor.core.debug.breakpoints import (
    BreakpointPlan, BreakpointSpec, BreakpointRuntime,
    cleaned_spec, runtime_for, validate_spec,
)
from raptor.core.debug import store
from raptor.gui.i18n import tr
from raptor.core.debug.refs import ElementKind, ElementRef
from raptor.gui.resources.design_tokens import px
from raptor.gui.ui.breakpoint_dialog import BreakpointDialog
from raptor.gui.ui.breakpoint_labels import name_label, state_label
from raptor.gui.ui.breakpoints_panel import BreakpointsPanel

if TYPE_CHECKING:
    from PySide6.QtWidgets import QMainWindow as _Base
    import PySide6.QtWidgets
else:
    _Base = object


class BreakpointMixin(_Base):
    """Owner of the breakpoint list, its dock and its `.rbds` section."""

    if TYPE_CHECKING:  # pragma: no cover - typing only
        _rbd: Any
        _inspector_dock: PySide6.QtWidgets.QDockWidget
        _explorer_dock: PySide6.QtWidgets.QDockWidget
        _dock_chrome: dict
        _dock_chrome_entries: dict
        _dock_stubs: dict
        _step_continue_state: Any
        _run_in_progress: bool
        _statusbar: PySide6.QtWidgets.QStatusBar

        def _set_dock_icon(self, dock: Any, name: str, token: str = ...) -> None: ...
        def _mark_dirty(self) -> None: ...
        def _refresh_commands(self, *args: Any, **kwargs: Any) -> None: ...

    def _build_breakpoints_dock(self) -> None:
        self._breakpoints_panel = BreakpointsPanel()
        self._breakpoints_panel.add_requested.connect(self._on_breakpoint_add)
        self._breakpoints_panel.edit_requested.connect(self._on_breakpoint_edit)
        self._breakpoints_panel.delete_requested.connect(
            self._on_breakpoint_delete)
        self._breakpoints_panel.toggle_requested.connect(
            self._on_breakpoint_toggle)
        self._breakpoints_panel.active_changed.connect(
            self._on_breakpoints_active)
        dock = QDockWidget("Breakpoints", self)
        dock.setObjectName("BreakpointsDock")
        self._set_dock_icon(dock, "breakpoint_icon")
        dock.setWidget(self._breakpoints_panel)
        dock.setMinimumSize(px(340), 1)
        # Breakpoints sit with the model navigation, not the Inspector:
        # the Live Log can then stay open beside the canvas while a
        # condition is being edited.
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, dock)
        self.tabifyDockWidget(self._explorer_dock, dock)
        dock.hide()
        self._breakpoints_dock = dock
        self._breakpoints_specs: list[BreakpointSpec] = []
        self._breakpoints_active = True
        self._breakpoint_runtime: dict[str, BreakpointRuntime] = {}
        self._breakpoints_loading = False
        self._debug_dirty = False

    def _block_state_policy(self) -> dict[tuple[str, int], frozenset[str]]:
        """States a block can never enter, from its repair and PM settings."""
        rbd = getattr(self, "_rbd", None)
        section = (rbd.sections.get("BLOCK_DATA") if rbd is not None else None)
        out: dict[tuple[str, int], frozenset[str]] = {}
        for row in (section.rows if section else []):
            try:
                bid = int(float(row.get("ID", 0) or 0))
                dist = int(float(row.get("RDist",
                                         row.get("repair_dist", 0)) or 0))
            except (TypeError, ValueError):
                continue
            hidden: set[str] = set()
            if dist == 18:
                hidden.update(("Repairing", "RepHold"))
            uses_pm = str(row.get("usesPM", "")).strip().lower()
            if uses_pm in ("0", "false", "no"):
                hidden.update(("PM", "PMhold"))
            out[(ElementKind.BLOCK.value, bid)] = frozenset(hidden)
        return out

    def _show_breakpoints_dock(self, *, focus: bool = True) -> None:
        dock = getattr(self, "_breakpoints_dock", None)
        if dock is None:
            return
        entry = ((getattr(self, "_dock_chrome_entries", None) or {})
                 .get(dock)) or {}
        if entry.get("closed"):
            stub = (getattr(self, "_dock_stubs", None) or {}).get(dock)
            if stub is not None:
                stub(False)
        if entry.get("minimized"):
            chrome = (getattr(self, "_dock_chrome", None) or {}).get(
                dock.windowTitle())
            if chrome is not None:
                chrome["set_minimized"](False)
        dock.show()
        dock.raise_()
        self._sync_breakpoints_panel()
        if focus:
            self._breakpoints_panel.focus_list()

    def _breakpoints_outside_scope(self, plan: BreakpointPlan,
                                   session: Any) -> list[ElementRef]:
        """Targets that do not exist in the (possibly isolated) run model."""
        from raptor.core.debug.refs import state_of
        return [ref for spec in plan.specs for ref in spec.targets
                if state_of(session, ref) is None]

    def _breakpoint_preflight(self) -> str:
        """Warn before a run that definitions will be skipped or cannot occur."""
        specs = [spec for spec in getattr(self, "_breakpoints_specs", [])
                 if spec.enabled and self._breakpoints_active]
        invalid = [spec for spec in specs
                   if validate_spec(spec) is not None]
        if invalid:
            return tr("{count} breakpoint(s) are invalid and will be skipped"
                      ).format(count=len(invalid))
        policy = self._block_state_policy()
        impossible: list[str] = []
        for spec in specs:
            for ref in spec.targets:
                hidden = policy.get(ref.key, frozenset())
                for state in spec.effective_states():
                    if state in hidden:
                        impossible.append(
                            f"{ref.label()} — {state_label(ref.kind, state)}")
        if impossible:
            return tr("{count} breakpoint state(s) cannot occur: {detail}"
                      ).format(count=len(impossible),
                               detail=", ".join(impossible[:3]))
        return ""

    def _sync_breakpoints_panel(self) -> None:
        panel = getattr(self, "_breakpoints_panel", None)
        if panel is None:
            return
        read_only = bool(getattr(self, "_step_continue_state", None) is not None
                         or getattr(self, "_run_in_progress", False))
        try:
            panel.set_state(self._breakpoints_specs, self._breakpoint_runtime,
                            active=self._breakpoints_active,
                            read_only=read_only)
        except RuntimeError:
            pass            # the window/panel is being torn down

    def _resolve_spec_targets(self, spec: BreakpointSpec, current: dict,
                              *, fresh: bool = False) -> bool:
        """Reattach live refs, but never reattach a different element that
        reused the old id. Returns True when the spec changed."""
        kept: list[ElementRef] = []
        missing: list[ElementRef] = []
        for ref in spec.targets:
            live = current.get(ref.key)
            changed_identity = (
                (bool(ref.path) and live is not None
                 and live.path != ref.path)
                or (bool(ref.name) and live is not None
                    and live.name != ref.name))
            replaced = (live is not None
                        and (fresh or ref.key in spec.missing_keys)
                        and changed_identity)
            if live is None or replaced:
                missing.append(ref)
                spec.missing_keys.add(ref.key)
                kept.append(ref)
            else:
                kept.append(live)
                spec.missing_keys.discard(ref.key)
        issue = (tr("missing or replaced element: {names}").format(
                     names=", ".join(r.label() for r in missing))
                 if missing else "")
        changed = (issue != spec.issue
                   or tuple(kept) != spec.targets)
        spec.issue = issue
        spec.targets = tuple(kept)
        return changed

    def _load_breakpoints_from_model(self) -> None:
        if not hasattr(self, "_breakpoints_specs"):
            return
        self._breakpoints_loading = True
        try:
            specs, active = store.load(self._rbd)
            specs = [cleaned_spec(spec) for spec in specs]
            current = {(r.kind, r.id): r for r in self._all_element_refs()}
            for spec in specs:
                self._resolve_spec_targets(spec, current, fresh=True)
            self._breakpoints_specs = specs
            self._breakpoints_active = active
            self._breakpoint_runtime = {}
            self._debug_dirty = False
            if hasattr(self, "_breakpoints_panel"):
                self._breakpoints_panel.clear_stop()
            self._sync_breakpoints_panel()
        finally:
            self._breakpoints_loading = False
        refresh = getattr(self, "_refresh_commands", None)
        if refresh is not None:
            refresh(only={"can_continue_step", "can_continue_limits"})

    def _refresh_breakpoint_targets(self) -> None:
        if not getattr(self, "_breakpoints_specs", None):
            return
        current = {(r.kind, r.id): r for r in self._all_element_refs()}
        changed = False
        for spec in self._breakpoints_specs:
            if self._resolve_spec_targets(spec, current):
                changed = True
        if changed:
            self._sync_breakpoints_panel()
            self._refresh_commands(
                only={"can_continue_step", "can_continue_limits"})

    def _persist_breakpoints(self, *, dirty: bool = True,
                             sync: bool = True) -> None:
        if self._rbd is None or not hasattr(self, "_breakpoints_specs"):
            return
        store.save(self._rbd, self._breakpoints_specs,
                   active=self._breakpoints_active)
        if sync:
            self._sync_breakpoints_panel()
        if dirty and not self._breakpoints_loading:
            self._debug_dirty = True
            self._mark_dirty()

    def _reset_breakpoints(self) -> None:
        if not hasattr(self, "_breakpoints_specs"):
            return
        self._breakpoints_specs = []
        self._breakpoints_active = True
        self._breakpoint_runtime = {}
        self._debug_dirty = False
        if hasattr(self, "_breakpoints_panel"):
            self._breakpoints_panel.clear_stop()
        self._sync_breakpoints_panel()

    def _all_element_refs(self) -> list[ElementRef]:  # noqa: C901
        rbd = getattr(self, "_rbd", None)
        if rbd is None:
            return []
        hiers: dict[int, tuple[str, int]] = {}
        hsec = rbd.sections.get("HIERARCHY_DATA")
        for row in (hsec.rows if hsec else []):
            try:
                hid = int(float(row.get("ID", 0) or 0))
                hiers[hid] = (str(row.get("hierarchyName", "") or ""),
                              int(float(row.get("Parent", 0) or 0)))
            except (TypeError, ValueError):
                continue

        def parent_path(pid: int) -> str:
            parts, seen = [], set()
            while pid and pid in hiers and pid not in seen:
                seen.add(pid)
                name, pid = hiers[pid]
                parts.append(name)
            return " / ".join(reversed(parts))

        out: list[ElementRef] = []
        for section, kind, name_key, parent_key in (
                ("BLOCK_DATA", ElementKind.BLOCK, "blockName", "ParentId"),
                ("NODE_DATA", ElementKind.NODE, "Name", "parent"),
                ("EVENT_DATA", ElementKind.EVENT, "eventName", "ParentId"),
                ("HIERARCHY_DATA", ElementKind.HIER, "hierarchyName",
                 "Parent")):
            sec = rbd.sections.get(section)
            for row in (sec.rows if sec else []):
                try:
                    eid = int(float(row.get("ID", 0) or 0))
                except (TypeError, ValueError):
                    continue
                if eid == 0 and kind is not ElementKind.NODE:
                    continue
                name = str(row.get(name_key, "") or "")
                try:
                    pid = int(float(row.get(parent_key, 0) or 0))
                except (TypeError, ValueError):
                    pid = 0
                where = parent_path(pid)
                path = f"{where} / {name}" if where else name
                out.append(ElementRef(kind, eid, path, name))
        out.sort(key=lambda r: (r.kind.value, r.path.casefold(), r.id))
        return out

    def _selected_element_refs(self) -> list[ElementRef]:
        view = getattr(getattr(self, "_diagram_dock", None), "view", None)
        if view is None:
            return []
        try:
            blocks, nodes, events, hiers = view.selected_elements()
        except Exception:
            return []
        ids = ([(ElementKind.BLOCK, i) for i in blocks]
               + [(ElementKind.NODE, i) for i in nodes]
               + [(ElementKind.EVENT, i) for i in events]
               + [(ElementKind.HIER, i) for i in hiers])
        by_key = {(r.kind, r.id): r for r in self._all_element_refs()}
        return [by_key[k] for k in ids if k in by_key]

    def _breakpoint_plan(self) -> BreakpointPlan:
        if not getattr(self, "_breakpoints_active", True):
            return BreakpointPlan()
        return BreakpointPlan.from_specs(
            getattr(self, "_breakpoints_specs", []))

    def _reseed_breakpoint_runtime(self, session: Any) -> None:
        """Keep session counters across a trial boundary, but let rising-edge
        conditions re-seed against the new trial's starting state."""
        if not getattr(self, "_breakpoint_runtime", None):
            return
        for runtime in self._breakpoint_runtime.values():
            runtime.seeded = False
            runtime.initial_checked = False
        self._seed_breakpoint_runtime(self._breakpoint_plan(), session)

    def _seed_breakpoint_runtime(self, plan: BreakpointPlan,
                                 session: Any) -> dict[str, BreakpointRuntime]:
        runtime = self._breakpoint_runtime
        if not runtime:
            runtime = runtime_for(plan)
            self._breakpoint_runtime = runtime
        plan.seed(session, runtime)
        if int(getattr(session, "steps_taken", 0) or 0) > 0:
            # A breakpoint created mid-session must not fire for a kickoff
            # event the user has already stepped past.
            for spec in plan.specs:
                runtime.setdefault(spec.id, BreakpointRuntime()).initial_checked = True
        return runtime

    def _on_canvas_breakpoint_requested(self, kind: str,
                                        element_id: int) -> None:
        targets = self._selected_element_refs()
        if kind:
            try:
                wanted = ElementKind(str(kind))
            except ValueError:
                wanted = None
            if wanted is not None:
                ref = next((r for r in self._all_element_refs()
                            if r.kind is wanted and r.id == int(element_id)),
                           None)
                if ref is not None:
                    targets = [ref]
        self._open_breakpoint_dialog(targets)

    def _breakpoints_locked(self) -> bool:
        """A run (batch, stepped or being finalized) owns the definitions."""
        return bool(getattr(self, "_run_in_progress", False)
                    or getattr(self, "_step_continue_state", None) is not None
                    or getattr(self, "_step_finalize_state", None) is not None)

    def _open_breakpoint_dialog(self, targets: list[ElementRef]) -> None:
        if self._breakpoints_locked():
            self._statusbar.showMessage(
                "Breakpoints are locked while a run is in progress", 6000)
            return
        from raptor.gui.ui.modality import exec_dialog
        dlg = BreakpointDialog(
            self, targets=targets, all_refs=self._all_element_refs(),
            state_policy=self._block_state_policy())
        if exec_dialog(dlg) != dlg.DialogCode.Accepted:
            return
        spec = dlg.result_spec()
        if spec is None:
            return
        if not spec.id:
            spec.id = uuid4().hex
        self._breakpoints_specs.append(spec)
        self._persist_breakpoints()
        self._sync_breakpoints_panel()
        self._breakpoints_panel.select_breakpoint(spec.id)
        self._show_breakpoints_dock()
        self._statusbar.showMessage(
            tr("Breakpoint added: {name}").format(name=name_label(spec)),
            6000)
        self._refresh_commands()

    def _on_breakpoint_add(self) -> None:
        self._open_breakpoint_dialog(self._selected_element_refs())

    def _on_breakpoint_edit(self, bid: str) -> None:
        if self._breakpoints_locked():
            return
        spec = next((s for s in self._breakpoints_specs if s.id == bid), None)
        if spec is None:
            return
        if spec.issue:
            from raptor.gui.ui import msgbox
            msgbox.warning(
                self, "Breakpoint cannot be edited",
                spec.issue + "\n\nDelete the breakpoint and create it again "
                "from the current model.")
            return
        from raptor.gui.ui.modality import exec_dialog
        dlg = BreakpointDialog(
            self, spec=spec, targets=list(spec.targets),
            all_refs=self._all_element_refs(),
            state_policy=self._block_state_policy())
        if exec_dialog(dlg) != dlg.DialogCode.Accepted:
            return
        new = dlg.result_spec()
        if new is None:
            return
        idx = self._breakpoints_specs.index(spec)
        self._breakpoints_specs[idx] = new
        self._breakpoint_runtime.pop(bid, None)
        self._persist_breakpoints()
        self._sync_breakpoints_panel()
        self._breakpoints_panel.select_breakpoint(new.id)
        self._statusbar.showMessage(
            tr("Breakpoint updated: {name}").format(name=name_label(new)),
            6000)
        self._refresh_commands()

    def _on_breakpoint_delete(self, bid: str) -> None:
        if self._breakpoints_locked():
            return
        spec = next((s for s in self._breakpoints_specs if s.id == bid), None)
        if spec is None:
            return
        from raptor.gui.ui.dialogs import question_box
        if not question_box(
                self, "Delete breakpoint",
                tr("Delete the breakpoint “{name}”? This cannot be undone."
                   ).format(name=name_label(spec)),
                yes_text="Delete", no_text="Cancel"):
            return
        self._breakpoints_specs = [
            s for s in self._breakpoints_specs if s.id != bid]
        self._breakpoint_runtime.pop(bid, None)
        self._persist_breakpoints()
        self._sync_breakpoints_panel()
        self._refresh_commands()

    def _on_breakpoint_toggle(self, bid: str, enabled: bool) -> None:
        if self._breakpoints_locked():
            self._sync_breakpoints_panel()
            return
        spec = next((s for s in self._breakpoints_specs if s.id == bid), None)
        if spec is None or bool(enabled) == spec.enabled:
            return          # a rebuild re-setting the same check mark
        spec.enabled = bool(enabled)
        self._breakpoint_runtime.pop(bid, None)
        # Do not clear/rebuild the tree from inside its itemChanged signal.
        self._persist_breakpoints(sync=False)
        if not self._breakpoint_plan().specs:
            self._breakpoints_panel.clear_stop()
        QTimer.singleShot(0, self._sync_breakpoints_panel)
        self._refresh_commands()

    def _on_breakpoints_active(self, active: bool) -> None:
        if self._breakpoints_locked():
            self._sync_breakpoints_panel()
            return
        self._breakpoints_active = bool(active)
        self._breakpoint_runtime = {}
        self._persist_breakpoints()
        if not active:
            self._breakpoints_panel.clear_stop()
        self._refresh_commands()

    def _breakpoint_has_any(self) -> bool:
        """True when Continue has at least one breakpoint it can stop on.

        The plan applies the global switch, each row's enabled flag, the
        target checks and the mode validation in one place, so the command
        state cannot disagree with what Continue will actually do."""
        return bool(self._breakpoint_plan().specs)
