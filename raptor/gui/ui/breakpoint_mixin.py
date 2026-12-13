"""Breakpoints dock and model persistence for the structured phase-1 debugger."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any
from uuid import uuid4

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDockWidget

from raptor.core.debug.breakpoints import (
    BreakpointMode, BreakpointPlan, BreakpointSpec, BreakpointRuntime,
    runtime_for,
)
from raptor.core.debug import store
from raptor.core.debug.refs import ElementKind, ElementRef
from raptor.gui.ui.breakpoint_dialog import BreakpointDialog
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
        _step_continue_state: Any
        _run_in_progress: bool

        def _set_dock_icon(self, dock: Any, name: str, token: str = ...) -> None: ...
        def _mark_dirty(self) -> None: ...
        def _bp_name(self) -> str | None: ...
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
        dock.setMinimumSize(340, 1)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, dock)
        self.tabifyDockWidget(self._inspector_dock, dock)
        dock.hide()
        self._breakpoints_dock = dock
        self._breakpoints_specs: list[BreakpointSpec] = []
        self._breakpoints_active = True
        self._breakpoint_runtime: dict[str, BreakpointRuntime] = {}
        self._breakpoints_loading = False

    def _show_breakpoints_dock(self) -> None:
        if getattr(self, "_breakpoints_dock", None) is None:
            return
        self._breakpoints_dock.show()
        self._breakpoints_dock.raise_()
        self._sync_breakpoints_panel()

    def _sync_breakpoints_panel(self) -> None:
        panel = getattr(self, "_breakpoints_panel", None)
        if panel is None:
            return
        read_only = bool(getattr(self, "_step_continue_state", None) is not None
                         or getattr(self, "_run_in_progress", False))
        panel.set_state(self._breakpoints_specs, self._breakpoint_runtime,
                        active=self._breakpoints_active, read_only=read_only)

    def _load_breakpoints_from_model(self) -> None:
        if not hasattr(self, "_breakpoints_specs"):
            return
        self._breakpoints_loading = True
        try:
            specs, active = store.load(self._rbd)
            current = {(r.kind, r.id): r for r in self._all_element_refs()}
            for spec in specs:
                spec.targets = tuple(
                    current.get((r.kind, r.id), r) for r in spec.targets)
            self._breakpoints_specs = specs
            self._breakpoints_active = active
            self._breakpoint_runtime = {}
            if hasattr(self, "_breakpoints_panel"):
                self._breakpoints_panel.clear_stop()
            self._sync_breakpoints_panel()
        finally:
            self._breakpoints_loading = False

    def _refresh_breakpoint_targets(self) -> None:
        if not hasattr(self, "_breakpoints_specs"):
            return
        current = {(r.kind, r.id): r for r in self._all_element_refs()}
        changed = False
        for spec in self._breakpoints_specs:
            refreshed = tuple(current.get((r.kind, r.id), r)
                              for r in spec.targets)
            if refreshed != spec.targets:
                spec.targets = refreshed
                changed = True
        if changed:
            self._sync_breakpoints_panel()

    def _persist_breakpoints(self, *, dirty: bool = True) -> None:
        if self._rbd is None or not hasattr(self, "_breakpoints_specs"):
            return
        store.save(self._rbd, self._breakpoints_specs,
                   active=self._breakpoints_active)
        self._sync_breakpoints_panel()
        if dirty and not self._breakpoints_loading:
            self._mark_dirty()

    def _reset_breakpoints(self) -> None:
        if not hasattr(self, "_breakpoints_specs"):
            return
        self._breakpoints_specs = []
        self._breakpoints_active = True
        self._breakpoint_runtime = {}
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
                              int(float(row.get("ParentId", 0) or 0)))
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
        for section, kind, name_key in (
                ("BLOCK_DATA", ElementKind.BLOCK, "blockName"),
                ("NODE_DATA", ElementKind.NODE, "Name"),
                ("EVENT_DATA", ElementKind.EVENT, "eventName"),
                ("HIERARCHY_DATA", ElementKind.HIER, "hierarchyName")):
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
                    pid = int(float(row.get("ParentId", 0) or 0))
                except (TypeError, ValueError):
                    pid = 0
                path = (f"{parent_path(pid)} / {name}" if parent_path(pid)
                        else name)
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

    def _quick_breakpoint_spec(self) -> BreakpointSpec | None:
        combo = getattr(self, "_breakpoint_combo", None)
        if combo is None or combo.currentData() is None:
            return None
        try:
            bid = int(combo.currentData())
        except (TypeError, ValueError):
            return None
        name = self._bp_name() or f"Block {bid}"
        ref = ElementRef(ElementKind.BLOCK, bid, name, name)
        return BreakpointSpec(
            id="quick", name=f"{name} fails",
            mode=BreakpointMode.ENTERS, targets=(ref,), state="Repairing")

    def _breakpoint_plan(self) -> BreakpointPlan:
        if not self._breakpoints_active:
            return BreakpointPlan()
        specs = list(self._breakpoints_specs)
        quick = self._quick_breakpoint_spec()
        if quick is not None and not any(
                s.targets and s.targets[0].key == quick.targets[0].key
                for s in specs):
            specs.append(quick)
        return BreakpointPlan.from_specs(specs)

    def _seed_breakpoint_runtime(self, plan: BreakpointPlan,
                                 session: Any) -> dict[str, BreakpointRuntime]:
        runtime = self._breakpoint_runtime
        if not runtime:
            runtime = runtime_for(plan)
            self._breakpoint_runtime = runtime
            plan.seed(session, runtime)
        return runtime

    def _breakpoint_targets_for_new(self) -> list[ElementRef]:
        return self._selected_element_refs() or self._all_element_refs()[:1]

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

    def _open_breakpoint_dialog(self, targets: list[ElementRef]) -> None:
        dlg = BreakpointDialog(
            self, targets=targets, all_refs=self._all_element_refs())
        if dlg.exec() != dlg.DialogCode.Accepted:
            return
        spec = dlg.result_spec()
        if spec is None:
            return
        if not spec.id:
            spec.id = uuid4().hex
        self._breakpoints_specs.append(spec)
        self._persist_breakpoints()
        self._sync_breakpoints_panel()
        self._refresh_commands()

    def _on_breakpoint_add(self) -> None:
        self._open_breakpoint_dialog(self._selected_element_refs())

    def _on_breakpoint_edit(self, bid: str) -> None:
        spec = next((s for s in self._breakpoints_specs if s.id == bid), None)
        if spec is None:
            return
        dlg = BreakpointDialog(self, spec=spec,
                               targets=list(spec.targets),
                               all_refs=self._all_element_refs())
        if dlg.exec() != dlg.DialogCode.Accepted:
            return
        new = dlg.result_spec()
        if new is None:
            return
        idx = self._breakpoints_specs.index(spec)
        self._breakpoints_specs[idx] = new
        self._breakpoint_runtime.pop(bid, None)
        self._persist_breakpoints()
        self._sync_breakpoints_panel()
        self._refresh_commands()

    def _on_breakpoint_delete(self, bid: str) -> None:
        self._breakpoints_specs = [
            s for s in self._breakpoints_specs if s.id != bid]
        self._breakpoint_runtime.pop(bid, None)
        self._persist_breakpoints()
        self._sync_breakpoints_panel()
        self._refresh_commands()

    def _on_breakpoint_toggle(self, bid: str, enabled: bool) -> None:
        for spec in self._breakpoints_specs:
            if spec.id == bid:
                spec.enabled = bool(enabled)
                break
        self._persist_breakpoints()
        self._refresh_commands()

    def _on_breakpoints_active(self, active: bool) -> None:
        self._breakpoints_active = bool(active)
        self._persist_breakpoints()
        self._refresh_commands()

    def _breakpoint_has_any(self) -> bool:
        return bool(getattr(self, "_breakpoints_specs", [])
                    or self._quick_breakpoint_spec())
