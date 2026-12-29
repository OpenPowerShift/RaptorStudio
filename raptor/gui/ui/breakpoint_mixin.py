"""Breakpoints dock, debug persistence, scope, validation and navigation."""
from __future__ import annotations

import copy
from collections.abc import Callable
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QUndoCommand
from PySide6.QtWidgets import QDockWidget, QMenu

from raptor.core.debug import store
from raptor.core.debug.breakpoints import (
    BreakpointPlan, BreakpointRuntime, BreakpointSpec, cleaned_spec,
    compile_spec_log_parts, logs, runtime_for, validate_spec,
)
from raptor.core.debug.context import DebugContext
from raptor.core.debug.expr import (
    ExpressionError, compile_expression, load_stored_expression,
    serialise_expression,
)
from raptor.core.debug.model_index import DebugScope, ModelIndex
from raptor.core.debug.refs import ELEMENT_KINDS, ElementKind, ElementRef
from raptor.gui.i18n import tr
from raptor.gui.resources.design_tokens import px
from raptor.gui.ui.breakpoint_dialog import BreakpointDialog
from raptor.gui.ui.breakpoint_labels import (
    name_label, state_label, summary_label,
)
from raptor.gui.ui.expr_style import monospace_font, rich_expression_html
from raptor.gui.ui.breakpoints_panel import BreakpointsPanel, WATCH_NOT_AVAILABLE

if TYPE_CHECKING:
    from PySide6.QtWidgets import QMainWindow as _Base
else:
    _Base = object


def _changes_name(refs) -> str:
    """The plain name *Pause when this changes…* gives its rule."""
    labels = [r.short_label() for r in refs]
    if not labels:
        return ""
    if len(labels) == 1:
        return tr("{name} changes").format(name=labels[0])
    shown = ", ".join(labels[:3])
    if len(labels) > 3:
        shown += f" +{len(labels) - 3}"
    return tr("Any of {names} changes").format(names=shown)


def _merge_by_id(current: list, src: list, dst: list,
                 key: Callable[[Any], str]) -> tuple[list, set[str]]:
    """Apply the src -> dst change of an id-keyed list to ``current``.

    Items the command did not touch keep their current value, so a later
    change that never went on the undo stack (a checkbox toggle, say)
    survives undoing an earlier command. Returns the new list and the ids
    that were added, removed or changed.
    """
    src_by = {key(x): x for x in src}
    dst_by = {key(x): x for x in dst}
    touched: set[str] = set()
    out: list = []
    for item in current:
        k = key(item)
        if k in src_by and k not in dst_by:
            touched.add(k)
            continue
        if k in src_by and k in dst_by and src_by[k] != dst_by[k]:
            out.append(copy.deepcopy(dst_by[k]))
            touched.add(k)
            continue
        out.append(item)
    present = {key(x) for x in out}
    dst_order = [key(x) for x in dst]
    for pos, k in enumerate(dst_order):
        if k in src_by or k in present:
            continue
        at = 0
        for prev in reversed(dst_order[:pos]):
            j = next((i for i, x in enumerate(out) if key(x) == prev), None)
            if j is not None:
                at = j + 1
                break
        out.insert(at, copy.deepcopy(dst_by[k]))
        present.add(k)
        touched.add(k)
    if set(src_by) == set(dst_by) and [key(x) for x in src] != dst_order:
        rank = {k: i for i, k in enumerate(dst_order)}
        out.sort(key=lambda x: rank.get(key(x), len(rank)))
    return out, touched


class BreakpointCommand(QUndoCommand):
    """One undoable step for a breakpoint/watch/group document change.

    Redo/undo apply the difference between the two snapshots to the live
    document, not the whole snapshot: unrelated later changes (toggles,
    watch edits, the active switch) and the live hit counters are kept.
    """

    def __init__(self, window: Any, before: dict[str, Any],
                 after: dict[str, Any], text: str) -> None:
        super().__init__(text)
        self._window = window
        self._before = before
        self._after = after

    def redo(self) -> None:
        self._window._apply_breakpoint_change(self._before, self._after)

    def undo(self) -> None:
        self._window._apply_breakpoint_change(self._after, self._before)


class BreakpointMixin(_Base):
    """Owner of the breakpoint list, scope, watch list, groups and persistence."""

    if TYPE_CHECKING:  # pragma: no cover - typing only
        _rbd: Any
        _inspector_dock: Any
        _explorer_dock: Any
        _dock_chrome: dict
        _dock_chrome_entries: dict
        _dock_stubs: dict
        _step_continue_state: Any
        _step_session: Any
        _run_in_progress: bool
        _statusbar: Any
        _diagram_dock: Any

        def _mark_dirty(self) -> None: ...
        def _refresh_commands(self, *args: Any, **kwargs: Any) -> None: ...
        def _set_dock_icon(self, dock: Any, name: str,
                           token: str = ...) -> None: ...
        def _current_experiment(self) -> dict: ...

    # -- dock construction ---------------------------------------------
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
        self._breakpoints_panel.scope_requested.connect(
            self._on_breakpoints_scope_changed)
        self._breakpoints_panel.show_requested.connect(
            self._show_breakpoint_refs)
        self._breakpoints_panel.duplicate_requested.connect(
            self._on_breakpoint_duplicate)
        self._breakpoints_panel.transport_requested.connect(
            self._on_breakpoint_transport)
        self._breakpoints_panel.chips_toggled.connect(
            self._on_breakpoint_chips_toggled)
        self._breakpoints_panel.watch_make_breakpoint.connect(
            self._on_watch_make_breakpoint)
        self._breakpoints_panel.watch_changed.connect(self._on_watch_changed)
        self._breakpoints_panel.group_new_requested.connect(
            self._on_group_new)
        self._breakpoints_panel.group_edit_requested.connect(
            self._on_group_edit)
        self._breakpoints_panel.group_toggle_requested.connect(
            self._on_group_toggle)
        self._breakpoints_panel.group_remove_requested.connect(
            self._on_group_remove)
        self._breakpoints_panel.delete_all_requested.connect(
            self._on_breakpoints_delete_all)
        self._breakpoints_panel.export_requested.connect(
            self._export_breakpoints)
        self._breakpoints_panel.import_requested.connect(
            self._import_breakpoints_clicked)
        self._breakpoints_panel.refs_dropped.connect(
            self._on_debug_refs_dropped)
        dock = QDockWidget("Breakpoints", self)
        dock.setObjectName("BreakpointsDock")
        self._set_dock_icon(dock, "breakpoint_icon")
        dock.setWidget(self._breakpoints_panel)
        dock.setMinimumSize(px(340), 1)
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, dock)
        self.tabifyDockWidget(self._explorer_dock, dock)
        dock.hide()
        self._breakpoints_dock = dock
        self._breakpoints_specs: list[BreakpointSpec] = []
        self._breakpoints_active = True
        self._breakpoints_scope = DebugScope()
        self._watch_expressions: list[str] = []
        self._breakpoint_groups: list[dict] = []
        self._breakpoint_runtime: dict[str, BreakpointRuntime] = {}
        self._breakpoints_loading = False
        self._debug_dirty = False
        self._debug_index_cache: ModelIndex | None = None
        self._breakpoint_chips_enabled = True
        self._breakpoint_chip_items: list = []

    # -- model index / scope helpers -----------------------------------
    def _debug_index(self, refresh: bool = False) -> ModelIndex:
        cached = getattr(self, "_debug_index_cache", None)
        rbd = getattr(self, "_rbd", None)
        if refresh or cached is None or cached.rbd is not rbd:
            cached = ModelIndex.from_rbd(rbd) if rbd is not None \
                else ModelIndex(rbd=None)
            self._debug_index_cache = cached
        return cached

    def _capacity_on(self) -> bool:
        idx = self._debug_index()
        if idx.rbd is not None:
            return bool(idx.capacity_analysis)
        return False

    def _current_hierarchy_id(self) -> int | None:
        view = getattr(getattr(self, "_diagram_dock", None), "view", None)
        try:
            hid = int(getattr(view, "_current_parent", 0) or 0)
        except (TypeError, ValueError):
            return None
        return hid or None

    def _block_state_policy(self) -> dict[tuple[str, int], frozenset[str]]:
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
        from raptor.core.debug.refs import state_of
        return [ref for spec in plan.specs for ref in spec.targets
                if state_of(session, ref) is None]

    def _breakpoint_preflight(self) -> str:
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

    def _debug_rule_problems(self) -> list[tuple[BreakpointSpec, str]]:  # noqa: C901, PLR0912
        """Active rules that cannot run against the current model."""
        problems: list[tuple[BreakpointSpec, str]] = []
        if not getattr(self, "_breakpoints_active", True):
            return problems
        idx = self._debug_index()
        try:
            num_runs = int(self._current_experiment()["trials"])
        except Exception:
            num_runs = idx.num_runs
        for spec in getattr(self, "_breakpoints_specs", []):
            if not spec.enabled:
                continue
            if spec.group_id and any(
                    g.get("id") == spec.group_id and not g.get("enabled", True)
                    for g in getattr(self, "_breakpoint_groups", [])):
                continue
            error = validate_spec(spec)
            if error is None and logs(spec) \
                    and spec.compiled is not None \
                    and not getattr(spec, "_log_parts", None):
                try:
                    compile_spec_log_parts(spec, idx,
                                           capacity_analysis=idx.capacity_analysis)
                except (ValueError, ExpressionError) as exc:
                    error = str(exc)
            if error is None and spec.compiled is None \
                    and not spec.expression and not spec.targets:
                error = "choose at least one element"
            if error is None and spec.run_from is not None \
                    and spec.run_from > num_runs:
                error = (f"run scope starts at run {spec.run_from}, but the "
                         f"model has {num_runs} run(s)")
            if error is None and spec.run_to is not None \
                    and spec.run_to > num_runs:
                error = (f"run scope ends at run {spec.run_to}, but the model "
                         f"has {num_runs} run(s)")
            if error:
                problems.append((spec, error))
        # Group policy validation (run bounds, ordering, numerics) is reported
        # against the first enabled member so the gate can disable it.
        gids = {g.get("id"): g for g in getattr(self, "_breakpoint_groups", [])
                if isinstance(g, dict)}
        for g in gids.values():
            if not g.get("enabled", True):
                continue
            members = [s for s in getattr(self, "_breakpoints_specs", [])
                       if s.enabled and s.group_id == g.get("id")]
            if not members:
                continue
            gerr = ""
            try:
                rf = g.get("run_from")
                rt = g.get("run_to")
                if rf is not None and (int(rf) < 1 or int(rf) > num_runs):
                    gerr = (f"group run scope starts at run {rf}, but the "
                            f"model has {num_runs} run(s)")
                elif rt is not None and (int(rt) < 1 or int(rt) > num_runs):
                    gerr = (f"group run scope ends at run {rt}, but the model "
                            f"has {num_runs} run(s)")
                elif rf is not None and rt is not None and int(rf) > int(rt):
                    gerr = "group run scope start cannot be after its end"
                elif int(g.get("every_n", 1) or 1) < 1:
                    gerr = "group every-N must be at least 1"
                elif int(g.get("ignore_first", 0) or 0) < 0:
                    gerr = "group ignore-first cannot be negative"
            except (TypeError, ValueError, OverflowError):
                gerr = "group policy contains an invalid number"
            if gerr:
                for member in members:
                    problems.append((member, gerr))
        return problems

    def _debug_validation_gate(self, action_label: str = "run") -> bool:
        """Pre-run validation for debug and Simulate runs.

        Invalid active rules stop the start and offer a one-click disable.
        Returns True when the caller may proceed.
        """
        problems = self._debug_rule_problems()
        if not problems:
            return True
        from raptor.gui.ui import msgbox
        from raptor.gui.ui.dialogs import question_box
        detail = "\n".join(
            f"• {name_label(spec)}: {reason}" for spec, reason in problems[:8])
        if len(problems) > 8:
            detail += f"\n… and {len(problems) - 8} more"
        self._show_breakpoints_dock(focus=False)
        panel = getattr(self, "_breakpoints_panel", None)
        if panel is not None:
            panel.show_stop(
                tr("Breakpoint rules need attention before the {action}"
                   ).format(action=action_label))
        disable = question_box(
            self, "Breakpoint rules need attention",
            (f"{len(problems)} breakpoint rule(s) are invalid and the "
             f"{action_label} cannot start:\n\n{detail}\n\n"
             "Disable the invalid rules now? You can fix or delete them in "
             "the Breakpoints dock."),
            yes_text="Disable invalid", no_text="Cancel")
        if not disable:
            return False
        for spec, _reason in problems:
            spec.enabled = False
            self._breakpoint_runtime.pop(spec.id, None)
        self._persist_breakpoints()
        self._sync_breakpoints_panel()
        self._refresh_commands()
        _ = msgbox
        return not self._debug_rule_problems()

    def _breakpoint_validation_gate(self) -> bool:
        return self._debug_validation_gate("debug run")

    def _simulate_validation_gate(self) -> bool:
        return self._debug_validation_gate("simulation")

    def _sync_breakpoints_panel(self) -> None:
        panel = getattr(self, "_breakpoints_panel", None)
        if panel is None:
            return
        read_only = bool(getattr(self, "_step_continue_state", None) is not None
                         or getattr(self, "_run_in_progress", False))
        idx = self._debug_index(False) if getattr(self, "_rbd", None) else None
        scopes: dict[str, bool] = {}
        if idx is not None and getattr(self, "_breakpoints_scope", None):
            cur = self._current_hierarchy_id()
            for spec in self._breakpoints_specs:
                scopes[spec.id] = idx.refs_in_scope(
                    spec.element_refs(), self._breakpoints_scope, cur)
        try:
            panel.set_state(
                self._breakpoints_specs, self._breakpoint_runtime,
                active=self._breakpoints_active, read_only=read_only,
                scope=getattr(self, "_breakpoints_scope", DebugScope()),
                index=idx, in_scope=scopes,
                current_hierarchy=idx.hierarchy_ref(
                    self._current_hierarchy_id()) if idx is not None else None,
                watch=getattr(self, "_watch_expressions", []),
                watch_values=self._watch_values(),
                groups=getattr(self, "_breakpoint_groups", []),
                can_continue=bool(self._step_continue_action.isEnabled())
                if hasattr(self, "_step_continue_action") else None,
                pause_enabled=bool(getattr(self, "_step_continue_state", None)
                                   is not None))
        except RuntimeError:
            pass
        refresh_chips = getattr(self, "_refresh_breakpoint_chips", None)
        if callable(refresh_chips):
            try:
                refresh_chips()
            except RuntimeError:
                pass

    # -- spec resolution / revalidation --------------------------------
    def _resolve_spec_targets(self, spec: BreakpointSpec, current: dict,
                              *, fresh: bool = False) -> bool:
        """Legacy ref resolution, kept for structured specs and tests."""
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

    def _revalidate_expression_spec(  # noqa: C901, PLR0912, PLR0915
            self, spec: BreakpointSpec, idx: ModelIndex) -> bool:
        """Re-resolve one expression spec against a fresh ModelIndex."""
        ast = refs = None
        if spec.compiled is not None:
            try:
                ast, refs = serialise_expression(spec.compiled)
            except Exception:
                ast = refs = None
        elif spec.stored_ast is not None and spec.stored_refs is not None:
            ast, refs = spec.stored_ast, spec.stored_refs
        if ast is None or refs is None:
            if spec.compiled is None and spec.expression.strip():
                old = spec.issue
                try:
                    healed = compile_expression(
                        spec.expression, idx,
                        capacity_analysis=idx.capacity_analysis)
                except ExpressionError as exc:
                    from raptor.core.debug.expr import format_error
                    spec.issue = format_error(spec.expression, exc)
                    return spec.issue != old
                spec.compiled = healed
                spec.expression = healed.source
                spec.targets = healed.targets()
                spec.issue = ""
                if logs(spec):
                    raw = spec.log_stored
                    if raw is not None:
                        from raptor.core.debug.store import load_log_parts
                        parts, log_issue = load_log_parts(
                            raw, idx, capacity_analysis=idx.capacity_analysis)
                        if log_issue:
                            spec.issue = log_issue
                            spec._log_parts = []
                        elif parts is not None:
                            spec._log_parts = list(parts)
                    else:
                        try:
                            compile_spec_log_parts(
                                spec, idx,
                                capacity_analysis=idx.capacity_analysis)
                        except (ValueError, ExpressionError) as exc:
                            spec.issue = str(exc)
                return True
            return False
        old_issue = spec.issue
        compiled, issue = load_stored_expression(
            ast, refs, idx, capacity_analysis=idx.capacity_analysis,
            source_hint=spec.expression)
        if compiled is None:
            if spec.compiled is not None:
                spec.stored_ast, spec.stored_refs = ast, refs
            spec.compiled = None
            spec.issue = issue or "reference changed"
            return spec.issue != old_issue or spec.compiled is None
        spec.compiled = compiled
        spec.stored_ast = spec.stored_refs = None
        new_expr = compiled.source
        changed = (spec.expression != new_expr or old_issue != ""
                   or tuple(spec.targets) != tuple(compiled.targets()))
        spec.expression = new_expr
        if spec.name and spec.name == _changes_name(spec.targets):
            # The automatic "X changes" name follows a rename too.
            spec.name = _changes_name(compiled.targets())
        spec.targets = compiled.targets()
        spec.issue = ""
        if logs(spec):
            raw = spec.log_stored
            if raw is None and getattr(spec, "_log_parts", None):
                from raptor.core.debug.breakpoints import serialise_log_parts
                raw = serialise_log_parts(spec._log_parts)
            if raw is not None:
                from raptor.core.debug.store import load_log_parts
                parts, log_issue = load_log_parts(
                    raw, idx, capacity_analysis=idx.capacity_analysis)
                if log_issue:
                    spec.issue = log_issue
                    spec._log_parts = []
                    changed = True
                elif parts is not None:
                    spec._log_parts = list(parts)
                    spec.log_stored = raw
                    from raptor.core.debug.breakpoints import (
                        refreshed_log_message,
                    )
                    message = refreshed_log_message(
                        spec.message, parts, idx,
                        capacity_analysis=idx.capacity_analysis)
                    if message != spec.message:
                        spec.message = message
                        changed = True
            else:
                try:
                    compile_spec_log_parts(
                        spec, idx, capacity_analysis=idx.capacity_analysis)
                except (ValueError, ExpressionError) as exc:
                    spec.issue = str(exc)
                    changed = True
        return changed

    def _validated_scope(self, scope: DebugScope, idx: ModelIndex) -> DebugScope:
        if scope.mode == "current" and self._current_hierarchy_id() is None:
            return DebugScope()
        if scope.mode == "subtree":
            live = idx.hierarchy_ref(scope.hierarchy_id)
            if live is None and scope.hierarchy_path:
                try:
                    live = idx.resolve_name(ElementKind.HIER,
                                            scope.hierarchy_path)
                except ValueError:
                    live = None
            if live is None:
                return DebugScope()
            return DebugScope("subtree", live.id, live.path, live.name)
        if scope.mode == "depth":
            return DebugScope("depth", depth=max(1, int(scope.depth)))
        return scope

    def _load_breakpoints_from_model(self) -> None:  # noqa: C901
        if not hasattr(self, "_breakpoints_specs"):
            return
        self._breakpoints_loading = True
        try:
            idx = self._debug_index(refresh=True)
            doc = store.load_document(
                self._rbd, index=idx,
                capacity_analysis=idx.capacity_analysis)
            scope = self._validated_scope(doc.scope, idx)
            if scope != doc.scope and hasattr(self, "_statusbar"):
                self._statusbar.showMessage(
                    tr("The saved stop scope no longer exists; using all "
                       "levels"), 6000)
            specs = [cleaned_spec(spec) for spec in doc.specs]
            current = {(r.kind, r.id): r for r in self._all_element_refs()}
            for spec in specs:
                if spec.compiled is None and not spec.expression:
                    self._resolve_spec_targets(spec, current, fresh=True)
            self._breakpoints_specs = specs
            self._breakpoints_active = doc.active
            self._breakpoints_scope = scope
            self._watch_expressions = list(doc.watch)
            self._breakpoint_groups = list(doc.groups)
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
        watch_changed = self._refresh_watch_names()
        if not getattr(self, "_breakpoints_specs", None):
            self._debug_index_cache = None
            if watch_changed:
                self._persist_breakpoints(dirty=False)
            return
        idx = self._debug_index(refresh=True)
        current = {(r.kind, r.id): r for r in self._all_element_refs()}
        changed = False
        for spec in self._breakpoints_specs:
            if spec.computed:
                if self._revalidate_expression_spec(spec, idx):
                    changed = True
            elif self._resolve_spec_targets(spec, current):
                changed = True
        # Revalidate the saved scope when its hierarchy disappears.
        current_scope = getattr(self, "_breakpoints_scope", DebugScope())
        validated = self._validated_scope(current_scope, idx)
        if validated != current_scope:
            self._breakpoints_scope = validated
            changed = True
        if changed or watch_changed:
            # Keep the saved debug record in step with renamed elements.
            self._persist_breakpoints(dirty=False, sync=False)
        self._sync_breakpoints_panel()
        self._refresh_commands(
            only={"can_continue_step", "can_continue_limits"})

    def _refresh_watch_names(self) -> bool:
        """Follow element renames in Watch expressions.

        The cached index still describes the model before this change, so
        each watch is resolved there (by element id) and re-rendered against
        the new model. Returns True when a watch text changed."""
        watch = list(getattr(self, "_watch_expressions", []) or [])
        old_idx = getattr(self, "_debug_index_cache", None)
        rbd = getattr(self, "_rbd", None)
        if not watch or old_idx is None or rbd is None \
                or old_idx.rbd is not rbd:
            return False
        from raptor.core.debug.expr import (
            compile_value_expression, load_stored_expression,
        )
        new_idx = ModelIndex.from_rbd(rbd)
        out: list[str] = []
        changed = False
        for text in watch:
            try:
                compile_value_expression(
                    text, new_idx, capacity_analysis=new_idx.capacity_analysis)
                out.append(text)
                continue
            except ExpressionError:
                pass
            try:
                before = compile_value_expression(
                    text, old_idx, capacity_analysis=old_idx.capacity_analysis)
                ast, refs = serialise_expression(before)
                moved, issue = load_stored_expression(
                    ast, refs, new_idx,
                    capacity_analysis=new_idx.capacity_analysis,
                    require_bool=False)
            except (ExpressionError, ValueError):
                moved, issue = None, "unresolved"
            if moved is not None and not issue and moved.source != text:
                out.append(moved.source)
                changed = True
            else:
                out.append(text)
        if changed:
            self._watch_expressions = out
        return changed

    def _persist_breakpoints(self, *, dirty: bool = True,
                             sync: bool = True) -> None:
        if self._rbd is None or not hasattr(self, "_breakpoints_specs"):
            return
        store.save(
            self._rbd, self._breakpoints_specs,
            active=self._breakpoints_active,
            scope=getattr(self, "_breakpoints_scope", DebugScope()),
            watch=getattr(self, "_watch_expressions", []),
            groups=getattr(self, "_breakpoint_groups", []))
        if sync:
            self._sync_breakpoints_panel()
        if dirty and not self._breakpoints_loading:
            self._debug_dirty = True
            self._mark_dirty()

    def _breakpoint_snapshot(self) -> dict[str, Any]:  # noqa: C901
        """Deep, self-contained copy of everything the debug record holds."""
        return {
            "specs": copy.deepcopy(getattr(self, "_breakpoints_specs", [])),
            "active": bool(getattr(self, "_breakpoints_active", True)),
            "scope": copy.deepcopy(
                getattr(self, "_breakpoints_scope", DebugScope())),
            "watch": copy.deepcopy(
                getattr(self, "_watch_expressions", [])),
            "groups": copy.deepcopy(
                getattr(self, "_breakpoint_groups", [])),
            "runtime": copy.deepcopy(
                getattr(self, "_breakpoint_runtime", {})),
        }

    @staticmethod
    def _breakpoint_snapshots_equal(before: dict[str, Any],
                                    after: dict[str, Any]) -> bool:
        return all(
            before.get(key) == after.get(key)
            for key in ("specs", "active", "scope", "watch", "groups"))

    def _apply_breakpoint_change(self, src: dict[str, Any],
                                 dst: dict[str, Any]) -> None:
        """Undo/redo entry point for a BreakpointCommand."""
        if getattr(self, "_breakpoint_commands_inert", False):
            # The edit-during-run guard is unwinding model edits: keep the
            # debug document as it is (breakpoints are not run inputs).
            return
        if getattr(self, "_step_continue_state", None) is not None \
                or getattr(self, "_step_finalize_state", None) is not None:
            # A background Continue/Finish owns the plan: apply afterwards.
            pending: list[tuple[dict[str, Any], dict[str, Any]]] | None = \
                getattr(self, "_pending_breakpoint_changes", None)
            if pending is None:
                pending = []
                self._pending_breakpoint_changes = pending
            pending.append((src, dst))
            statusbar = getattr(self, "_statusbar", None)
            if statusbar is not None:
                statusbar.showMessage(tr(
                    "The breakpoint change applies when the run pauses"),
                    5000)
            return
        self._apply_breakpoint_diff(src, dst)

    def _flush_pending_breakpoint_changes(self) -> None:
        pending = getattr(self, "_pending_breakpoint_changes", None)
        if not pending or self._breakpoints_locked():
            return
        self._pending_breakpoint_changes = []
        for src, dst in pending:
            self._apply_breakpoint_diff(src, dst)

    def _apply_breakpoint_diff(self, src: dict[str, Any],
                               dst: dict[str, Any]) -> None:
        if src.get("active") != dst.get("active"):
            self._breakpoints_active = bool(dst.get("active", True))
        if src.get("scope") != dst.get("scope"):
            self._breakpoints_scope = copy.deepcopy(
                dst.get("scope", DebugScope()))
        if src.get("watch") != dst.get("watch"):
            self._watch_expressions = copy.deepcopy(dst.get("watch", []))
        specs, touched = _merge_by_id(
            list(getattr(self, "_breakpoints_specs", [])),
            src.get("specs", []), dst.get("specs", []),
            lambda spec: spec.id)
        groups, gtouched = _merge_by_id(
            list(getattr(self, "_breakpoint_groups", [])),
            src.get("groups", []), dst.get("groups", []),
            lambda g: str(g.get("id") or ""))
        self._breakpoints_specs = specs
        self._breakpoint_groups = groups
        runtime = getattr(self, "_breakpoint_runtime", None)
        if runtime is not None:
            # Changed rules re-seed; untouched ones keep their counters.
            for key in touched | gtouched:
                runtime.pop(key, None)
        self._after_breakpoint_restore()

    def _restore_breakpoint_snapshot(self, snapshot: dict[str, Any]) -> None:
        self._breakpoints_specs = copy.deepcopy(snapshot.get("specs", []))
        self._breakpoints_active = bool(snapshot.get("active", True))
        self._breakpoints_scope = copy.deepcopy(
            snapshot.get("scope", DebugScope()))
        self._watch_expressions = copy.deepcopy(snapshot.get("watch", []))
        self._breakpoint_groups = copy.deepcopy(snapshot.get("groups", []))
        self._breakpoint_runtime = copy.deepcopy(snapshot.get("runtime", {}))
        self._after_breakpoint_restore()

    def _after_breakpoint_restore(self) -> None:
        if getattr(self, "_step_session", None) is None:
            panel = getattr(self, "_breakpoints_panel", None)
            if panel is not None:
                panel.clear_stop()
        self._persist_breakpoints()
        refresh = getattr(self, "_refresh_commands", None)
        if callable(refresh):
            refresh()

    def _commit_breakpoint_change(self, before: dict[str, Any],
                                  after: dict[str, Any], text: str) -> bool:
        """Push one undoable debug-document step; returns True if changed."""
        if self._breakpoint_snapshots_equal(before, after):
            return False
        stack = getattr(self, "_undo_stack", None)
        if stack is not None:
            stack.push(BreakpointCommand(self, before, after, text))
        else:
            self._apply_breakpoint_diff(before, after)
        return True

    def _reset_breakpoints(self) -> None:
        if not hasattr(self, "_breakpoints_specs"):
            return
        self._breakpoints_specs = []
        self._breakpoints_active = True
        self._breakpoints_scope = DebugScope()
        self._watch_expressions = []
        self._breakpoint_groups = []
        self._breakpoint_runtime = {}
        self._pending_breakpoint_changes = []
        self._debug_dirty = False
        if hasattr(self, "_breakpoints_panel"):
            self._breakpoints_panel.clear_stop()
        self._sync_breakpoints_panel()

    # -- references / selection ----------------------------------------
    def _all_element_refs(self) -> list[ElementRef]:
        idx = self._debug_index()
        return list(idx.elements)

    def _selected_element_refs(self) -> list[ElementRef]:
        view = getattr(getattr(self, "_diagram_dock", None), "view", None)
        if view is None:
            return []
        idx = self._debug_index()
        by_key = {(r.kind, r.id): r for r in self._all_element_refs()}
        selected: list[ElementRef] = []
        try:
            getter = getattr(view, "selected_refs", None)
            if callable(getter):
                selected = list(getter())
            else:
                blocks, nodes, events, hiers = view.selected_elements()
                ids = ([(ElementKind.BLOCK, i) for i in blocks]
                       + [(ElementKind.NODE, i) for i in nodes]
                       + [(ElementKind.EVENT, i) for i in events]
                       + [(ElementKind.HIER, i) for i in hiers])
                selected = [by_key[k] for k in ids if k in by_key]
                # Canvas connectors are not in selected_elements(); links use
                # the file id while ModelIndex keys use the engine id.
                try:
                    from raptor.gui.ui.diagram_link_items import _LinkItem
                    scene = view.scene()
                    if scene is not None:
                        seen = {r.key for r in selected}
                        for item in scene.selectedItems():
                            if not isinstance(item, _LinkItem):
                                continue
                            fid = int(getattr(item, "_link_num", 0) or 0)
                            for info in idx.links.values():
                                if info.file_id == fid and \
                                        info.ref.key not in seen:
                                    selected.append(info.ref)
                                    seen.add(info.ref.key)
                                    break
                except Exception:
                    pass
        except Exception:
            return []
        return selected

    def _breakpoint_plan(self) -> BreakpointPlan:
        idx = self._debug_index()
        if not getattr(self, "_breakpoints_active", True):
            return BreakpointPlan(allowed_ids=frozenset()).with_extra_refs(
                self._watch_refs(idx))
        scope = getattr(self, "_breakpoints_scope", DebugScope())
        cur = self._current_hierarchy_id()
        allowed = frozenset(
            spec.id for spec in getattr(self, "_breakpoints_specs", [])
            if idx.refs_in_scope(spec.element_refs(), scope, cur))
        plan = BreakpointPlan.from_specs(
            getattr(self, "_breakpoints_specs", []), allowed_ids=allowed,
            groups=getattr(self, "_breakpoint_groups", []))
        watch_refs = self._watch_refs(idx)
        return plan.with_extra_refs(watch_refs) if watch_refs else plan

    def _watch_refs(self, idx) -> list:
        """Elements the Watch list reads, recorded at every entry."""
        if idx is None or getattr(idx, "rbd", None) is None:
            return []
        from raptor.core.debug.expr import compile_value_expression
        refs: list[ElementRef] = []
        for expr in getattr(self, "_watch_expressions", []) or []:
            try:
                compiled = compile_value_expression(
                    expr, idx, capacity_analysis=idx.capacity_analysis)
            except ExpressionError:
                continue
            refs.extend(compiled.targets())
        return refs

    def _reset_breakpoint_edge(self, bid: str) -> None:
        """Clear only edge/seeding state; counters persist."""
        rt = getattr(self, "_breakpoint_runtime", {}).get(bid)
        if rt is None:
            return
        rt.last_true = False
        rt.seeded = False
        rt.initial_checked = False
        rt.instant_prev = None

    def _reset_breakpoint_edges(self, ids: list[str] | None = None) -> None:
        runtime = getattr(self, "_breakpoint_runtime", None)
        if not runtime:
            return
        targets = list(runtime) if ids is None else list(ids)
        for bid in targets:
            self._reset_breakpoint_edge(bid)

    def _reseed_breakpoint_runtime(self, session: Any) -> None:
        """Carry rising edges across runs; re-seed legacy structured specs."""
        if not getattr(self, "_breakpoint_runtime", None):
            return
        plan = self._breakpoint_plan()
        for spec in plan.specs:
            self._breakpoint_runtime.setdefault(spec.id, BreakpointRuntime())
        plan.begin_run(session, self._breakpoint_runtime)

    def _seed_breakpoint_runtime(self, plan: BreakpointPlan,
                                 session: Any) -> dict[str, BreakpointRuntime]:
        runtime = self._breakpoint_runtime
        if not runtime:
            runtime = runtime_for(plan)
            self._breakpoint_runtime = runtime
        plan.seed(session, runtime)
        if int(getattr(session, "steps_taken", 0) or 0) > 0:
            for spec in plan.specs:
                runtime.setdefault(spec.id, BreakpointRuntime()).initial_checked = True
        return runtime

    # -- navigation -----------------------------------------------------
    def _show_ref_on_canvas(self, ref: ElementRef) -> bool:  # noqa: C901, PLR0912
        """Navigate the canvas to an element reference."""
        view = getattr(getattr(self, "_diagram_dock", None), "view", None)
        if view is None:
            return False
        idx = self._debug_index()
        kind, oid = ref.kind, int(ref.id)
        ok = False
        try:
            if kind is ElementKind.LINK:
                link_info = idx.links.get(oid)
                file_id = int(link_info.file_id) if link_info is not None else oid
                parent_hid = int(getattr(link_info, "parent_id", 0) or 0)
                if parent_hid:
                    try:
                        if int(getattr(view, "_current_parent", 0) or 0) != parent_hid:
                            view.enter_level(parent_hid)
                    except Exception:
                        pass
                ok = bool(view.locate_link(file_id))
            elif kind in (ElementKind.BLOCK, ElementKind.NODE,
                          ElementKind.EVENT, ElementKind.HIER):
                # Internal hierarchy In/Out nodes are not canvas items:
                # show the hierarchy oval that owns them.
                if kind is ElementKind.NODE and idx.node_types.get(oid) in (4, 5):
                    hid = idx.element_hier.get(ref.key, 0)
                    ok = bool(view.locate_id("hier", int(hid))) if hid else False
                else:
                    ok = bool(view.locate_id(kind.value, oid))
        except Exception:
            ok = False
        if ok:
            if hasattr(self, "_statusbar"):
                self._statusbar.showMessage(
                    tr("Shown on canvas: {name}").format(name=ref.label()),
                    4000)
        else:
            if kind in (ElementKind.RESOURCE, ElementKind.SPARE_POOL,
                        ElementKind.PHASE):
                if hasattr(self, "_statusbar"):
                    self._statusbar.showMessage(
                        tr("{name} is not a canvas element").format(
                            name=ref.label()), 4000)
            elif hasattr(self, "_statusbar"):
                self._statusbar.showMessage(
                    tr("Could not show {name} on the canvas").format(
                        name=ref.label()), 4000)
        return ok

    def _exec_breakpoint_menu(self, menu: QMenu):
        """Test seam for choosing among multiple referenced elements."""
        return menu.exec(self.cursor().pos())

    def _show_breakpoint_refs(self, bid: str) -> None:  # noqa: C901
        spec = next((s for s in getattr(self, "_breakpoints_specs", [])
                     if s.id == bid), None)
        if spec is None:
            return
        idx = self._debug_index()
        refs: list[ElementRef] = []
        seen: set[tuple[str, int]] = set()
        for ref in spec.element_refs():
            if ref.kind not in ELEMENT_KINDS or ref.key in seen:
                continue
            seen.add(ref.key)
            refs.append(ref)
        # Drop hidden hierarchy In/Out node duplicates when the parent oval
        # is already in the list, except when it is the only target.
        visible: list[ElementRef] = []
        for ref in refs:
            if ref.kind is ElementKind.NODE and \
                    idx.node_types.get(int(ref.id)) in (4, 5):
                hid = idx.element_hier.get(ref.key, 0)
                if hid and (ElementKind.HIER.value, int(hid)) in seen:
                    continue
            visible.append(ref)
        refs = visible or refs
        if not refs:
            if hasattr(self, "_statusbar"):
                self._statusbar.showMessage(
                    "This condition has no canvas elements to show", 4000)
            return
        if len(refs) == 1:
            self._show_ref_on_canvas(refs[0])
            return
        menu = QMenu(self)
        for ref in refs:
            label = idx.label_for(ref)
            act = menu.addAction(label)
            act.setData(ref)
        chosen = self._exec_breakpoint_menu(menu)
        if chosen is not None:
            self._show_ref_on_canvas(chosen.data())

    # -- dialog / CRUD --------------------------------------------------
    def _on_canvas_breakpoint_requested(self, kind: str,
                                        element_id: int) -> None:
        targets = self._selected_element_refs()
        if kind:
            try:
                wanted = ElementKind(str(kind))
            except ValueError:
                wanted = None
            if wanted is not None:
                ref = self._debug_index().by_key.get(
                    (wanted.value, int(element_id)))
                if ref is not None:
                    targets = [ref]
        self._open_breakpoint_dialog(targets)

    def _breakpoints_locked(self) -> bool:
        return bool(getattr(self, "_run_in_progress", False)
                    or getattr(self, "_step_continue_state", None) is not None
                    or getattr(self, "_step_finalize_state", None) is not None)

    def _units_info(self) -> tuple[str, Any, float]:
        """(native_units, display_unit, current_native_time)."""
        from raptor.core.fileio.typed import system_config_from_row
        try:
            units = system_config_from_row(
                self._rbd.sections["SYSTEM_DATA"].rows[0]).units
        except (ValueError, KeyError, IndexError, AttributeError, TypeError):
            units = ""
        display = getattr(self._rbd, "display_unit", None) \
            if self._rbd is not None else None
        session = getattr(self, "_step_session", None)
        current = float(session.time) if session is not None else 0.0
        return units, display, current

    def _evaluate_context(self) -> DebugContext | None:
        session = getattr(self, "_step_session", None)
        if session is None:
            return None
        if getattr(self, "_step_continue_state", None) is not None \
                or getattr(self, "_run_in_progress", False) \
                or getattr(self, "_step_finalize_state", None) is not None:
            return None
        from raptor.core.debug.breakpoints import entry_previous
        previous = entry_previous(session)
        if previous is None:
            return DebugContext(session)
        # The states from before the paused entry, as the rules saw them:
        # changed()/entered()/left() read the transition that paused here.
        return DebugContext(session, previous=previous,
                            untracked_unchanged=True)

    def _paused_text(self) -> str:
        session = getattr(self, "_step_session", None)
        if session is None or self._evaluate_context() is None:
            return ""
        return tr("t = {time:.3f}, run {run} of {runs}, entry {entry}").format(
            time=float(getattr(session, "time", 0.0)),
            run=int(getattr(session, "run_index", 0)) + 1,
            runs=int(getattr(session, "num_runs", 1)),
            entry=int(getattr(session, "entry_count",
                              getattr(session, "steps_taken", 0))))

    def _configure_dialog(self, dlg: Any) -> None:
        if not hasattr(dlg, "configure"):
            return
        idx = self._debug_index()
        units, display, current = self._units_info()
        session = getattr(self, "_step_session", None)
        try:
            num_runs = int(self._current_experiment()["trials"])
        except Exception:
            num_runs = idx.num_runs
        dlg.configure(
            index=idx, capacity_analysis=idx.capacity_analysis,
            show_ref_callback=self._show_ref_on_canvas,
            context_provider=self._evaluate_context,
            paused_text=self._paused_text(),
            units=units, display_unit=display, current_time=current,
            current_run=(int(getattr(session, "run_index", 0)) + 1
                         if session is not None else 1),
            num_runs=num_runs)

    def _open_breakpoint_dialog(self, targets: list[ElementRef]) -> None:
        if self._breakpoints_locked():
            self._statusbar.showMessage(
                "Breakpoints are locked while a run is in progress", 6000)
            return
        from raptor.gui.ui.modality import exec_dialog
        dlg = BreakpointDialog(
            self, targets=targets, all_refs=self._all_element_refs(),
            state_policy=self._block_state_policy())
        self._configure_dialog(dlg)
        dlg.set_default_name(self._next_breakpoint_number())
        if exec_dialog(dlg) != dlg.DialogCode.Accepted:
            return
        spec = dlg.result_spec()
        if spec is None:
            return
        if not spec.id:
            spec.id = uuid4().hex
        if spec.compiled is not None:
            spec.targets = spec.compiled.targets()
        before = self._breakpoint_snapshot()
        self._breakpoints_specs.append(spec)
        after = self._breakpoint_snapshot()
        self._commit_breakpoint_change(before, after, "Add breakpoint")
        self._breakpoints_panel.select_breakpoint(spec.id)
        self._show_breakpoints_dock()
        self._statusbar.showMessage(
            tr("Breakpoint added: {name}").format(name=name_label(spec)),
            6000)
        self._refresh_commands()

    def _next_breakpoint_number(self) -> int:
        """1 + the number of rules, or 1 + the highest N among rules named
        "Breakpoint N" or "Logpoint N" if that is larger (so a deleted
        rule's number is not reused while a later one exists)."""
        import re
        specs = getattr(self, "_breakpoints_specs", [])
        highest = len(specs)
        for spec in specs:
            words = "|".join(re.escape(w) for w in (
                "Breakpoint", "Logpoint", tr("Breakpoint"), tr("Logpoint")))
            m = re.fullmatch(rf"(?:{words}) (\d+)", spec.name.strip())
            if m:
                highest = max(highest, int(m.group(1)))
        return highest + 1

    def _on_breakpoint_add(self) -> None:
        self._open_breakpoint_dialog(self._selected_element_refs())

    def _on_breakpoint_edit(self, bid: str) -> None:
        if self._breakpoints_locked():
            return
        spec = next((s for s in self._breakpoints_specs if s.id == bid), None)
        if spec is None:
            return
        if spec.issue and not spec.computed:
            from raptor.gui.ui import msgbox
            msgbox.warning(
                self, "Breakpoint cannot be edited",
                spec.issue + "\n\nDelete the breakpoint and create it again "
                "from the current model.")
            return
        from raptor.gui.ui.modality import exec_dialog
        dlg = BreakpointDialog(
            self, spec=spec,
            targets=list(spec.targets or spec.element_refs()),
            all_refs=self._all_element_refs(),
            state_policy=self._block_state_policy())
        self._configure_dialog(dlg)
        if exec_dialog(dlg) != dlg.DialogCode.Accepted:
            return
        new = dlg.result_spec()
        if new is None:
            return
        if not new.id:
            new.id = spec.id
        if new.compiled is not None:
            new.targets = new.compiled.targets()
        before = self._breakpoint_snapshot()
        idx = self._breakpoints_specs.index(spec)
        self._breakpoints_specs[idx] = new
        if (new.expression != spec.expression
                or int(new.ignore_first) != int(spec.ignore_first)
                or int(new.every_n) != int(spec.every_n)):
            self._breakpoint_runtime.pop(bid, None)
        elif (new.fire_on != spec.fire_on or new.timing != spec.timing
              or new.action != spec.action or new.message != spec.message):
            self._reset_breakpoint_edge(bid)
        after = self._breakpoint_snapshot()
        self._commit_breakpoint_change(before, after, "Edit breakpoint")
        self._breakpoints_panel.select_breakpoint(new.id)
        self._statusbar.showMessage(
            tr("Breakpoint updated: {name}").format(name=name_label(new)),
            6000)
        self._refresh_commands()

    def _on_breakpoint_duplicate(self, bid: str) -> None:
        if self._breakpoints_locked():
            return
        spec = next((s for s in self._breakpoints_specs if s.id == bid), None)
        if spec is None:
            return
        new = cleaned_spec(spec)
        new.id = uuid4().hex
        new.group_id = ""
        new.name = (spec.name + " copy") if spec.name.strip() else ""
        before = self._breakpoint_snapshot()
        specs = list(self._breakpoints_specs)
        specs.insert(specs.index(spec) + 1, new)
        self._breakpoints_specs = specs
        after = self._breakpoint_snapshot()
        self._commit_breakpoint_change(before, after, "Duplicate breakpoint")
        self._breakpoints_panel.select_breakpoint(new.id)
        self._refresh_commands()

    def _on_breakpoint_delete(self, bid: str) -> None:
        if self._breakpoints_locked():
            return
        spec = next((s for s in self._breakpoints_specs if s.id == bid), None)
        if spec is None:
            return
        # No question: one rule comes back with Undo (the status bar says
        # so). Delete All, which loses every rule at once, still asks.
        before = self._breakpoint_snapshot()
        self._breakpoints_specs = [
            s for s in self._breakpoints_specs if s.id != bid]
        self._breakpoint_runtime.pop(bid, None)
        after = self._breakpoint_snapshot()
        self._commit_breakpoint_change(before, after, "Delete breakpoint")
        self._statusbar.showMessage(
            tr("Breakpoint deleted: {name} — Undo (Ctrl+Z) brings it back"
               ).format(name=name_label(spec)), 6000)

    def _on_breakpoints_delete_all(self) -> None:
        """Remove every breakpoint/groups as one undoable command."""
        if self._breakpoints_locked():
            return
        if not self._breakpoints_specs and not getattr(
                self, "_breakpoint_groups", []):
            return
        from raptor.gui.ui.dialogs import question_box
        count = len(self._breakpoints_specs)
        if not question_box(
                self, "Delete all breakpoints",
                tr("Delete all {count} breakpoint(s)? You can undo this "
                   "with Undo.").format(count=count),
                yes_text="Delete all", no_text="Cancel"):
            return
        before = self._breakpoint_snapshot()
        self._breakpoints_specs = []
        self._breakpoint_groups = []
        self._breakpoint_runtime = {}
        panel = getattr(self, "_breakpoints_panel", None)
        if panel is not None and getattr(self, "_step_session", None) is None:
            panel.clear_stop()
        after = self._breakpoint_snapshot()
        self._commit_breakpoint_change(before, after,
                                       "Delete all breakpoints")
        self._statusbar.showMessage(
            tr("Deleted all breakpoints ({count})").format(count=count),
            5000)
        self._refresh_commands()

    def _on_breakpoint_toggle(self, bid: str, enabled: bool) -> None:
        if self._breakpoints_locked():
            self._sync_breakpoints_panel()
            return
        spec = next((s for s in self._breakpoints_specs if s.id == bid), None)
        if spec is None or bool(enabled) == spec.enabled:
            return
        spec.enabled = bool(enabled)
        self._reset_breakpoint_edge(bid)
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
        self._reset_breakpoint_edges()
        self._persist_breakpoints()
        if not active:
            self._breakpoints_panel.clear_stop()
        self._refresh_commands()

    def _on_breakpoints_scope_changed(self, scope: Any) -> None:
        if self._breakpoints_locked():
            self._sync_breakpoints_panel()
            return
        if not isinstance(scope, DebugScope):
            return
        idx = self._debug_index()
        # Resolve a saved subtree hierarchy by id/path; missing target falls
        # back to All levels with a status note.
        if scope.mode == "subtree":
            live = idx.hierarchy_ref(scope.hierarchy_id)
            if live is None and scope.hierarchy_path:
                try:
                    live = idx.resolve_name(ElementKind.HIER,
                                            scope.hierarchy_path)
                except ValueError:
                    live = None
            if live is None:
                self._statusbar.showMessage(
                    "The chosen hierarchy no longer exists; stop scope is "
                    "all levels", 6000)
                scope = DebugScope()
            else:
                scope = DebugScope("subtree", live.id, live.path, live.name)
        elif scope.mode == "depth":
            scope = DebugScope("depth", depth=max(1, int(scope.depth)))
        self._breakpoints_scope = scope
        self._reset_breakpoint_edges()
        self._persist_breakpoints()
        self._sync_breakpoints_panel()
        self._refresh_commands()

    # -- transport buttons in the dock ---------------------------------
    def _on_breakpoint_transport(self, command: str) -> None:
        handler = {
            "continue": "_on_step_continue",
            "pause": "_stop_bg_run",
            "step": "_on_step",
            "next_time": "_on_step_next_time",
            "finish": "_on_step_finish",
            "continue_all": "_on_step_continue_all",
            "continue_limits": "_on_step_continue_limits",
        }.get(command)
        if not handler:
            return
        fn = getattr(self, handler, None)
        if callable(fn):
            fn()

    # -- watch / groups (extended in later phases) ----------------------
    def _refresh_watch_values(self) -> None:
        panel = getattr(self, "_breakpoints_panel", None)
        if panel is not None and hasattr(panel, "update_watch_values"):
            panel.update_watch_values(self._watch_values())

    def _watch_values(self) -> list[tuple[str, str, bool]]:
        """Evaluate watch expressions at the current paused position."""
        idx = self._debug_index()
        watch = list(getattr(self, "_watch_expressions", []) or [])
        if not watch:
            return []
        ctx = self._evaluate_context()
        out: list[tuple[str, str, bool]] = []
        from raptor.core.debug.expr import (
            compile_value_expression, display_value, evaluate_value,
        )
        for expr in watch:
            if idx is None or idx.rbd is None:
                out.append((expr, WATCH_NOT_AVAILABLE, True))
                continue
            try:
                compiled = compile_value_expression(
                    expr, idx, capacity_analysis=idx.capacity_analysis)
            except ExpressionError as exc:
                out.append((expr, f"⚠ {exc.message}", False))
                continue
            if ctx is None:
                out.append((expr, WATCH_NOT_AVAILABLE, True))
                continue
            try:
                out.append((expr, display_value(evaluate_value(compiled, ctx)),
                            True))
            except Exception as exc:
                out.append((expr, f"⚠ {exc}", False))
        return out

    def _on_watch_make_breakpoint(self, expr: str) -> None:
        if self._breakpoints_locked():
            return
        from raptor.gui.ui.modality import exec_dialog
        dlg = BreakpointDialog(self, targets=[],
                               all_refs=self._all_element_refs(),
                               state_policy=self._block_state_policy())
        self._configure_dialog(dlg)
        dlg.set_default_name(self._next_breakpoint_number())
        dlg.advanced_radio.setChecked(True)
        dlg.expr_edit.setPlainText(expr)
        if exec_dialog(dlg) != dlg.DialogCode.Accepted:
            return
        spec = dlg.result_spec()
        if spec is None:
            return
        if not spec.id:
            spec.id = uuid4().hex
        if spec.compiled is not None:
            spec.targets = spec.compiled.targets()
        before = self._breakpoint_snapshot()
        self._breakpoints_specs.append(spec)
        after = self._breakpoint_snapshot()
        self._commit_breakpoint_change(before, after, "Add breakpoint")
        self._breakpoints_panel.select_breakpoint(spec.id)
        self._refresh_commands()

    def _on_watch_changed(self, watch: list[str]) -> None:
        self._watch_expressions = [str(w) for w in watch if str(w).strip()]
        self._persist_breakpoints()
        self._refresh_commands()

    def _group_member_ids(self, gid: str | None = None) -> set[str]:
        return {s.id for s in self._breakpoints_specs
                if s.group_id and (gid is None or s.group_id == gid)}

    def _open_group_dialog(self, group: dict | None = None) -> None:
        if self._breakpoints_locked():
            return
        from raptor.gui.ui.group_dialog import GroupDialog
        from raptor.gui.ui.modality import exec_dialog
        gid = str(group.get("id")) if group else None
        current_members = self._group_member_ids(gid) if gid else set()
        candidates = [
            s for s in self._breakpoints_specs
            if not s.group_id or s.id in current_members]
        dlg = GroupDialog(
            self, specs=candidates, selected_ids=current_members,
            group=group)
        if exec_dialog(dlg) != dlg.DialogCode.Accepted:
            return
        data = dlg.result_group()
        if data is None:
            return
        if group is None:
            gid = uuid4().hex
            group = {"id": gid}
            self._breakpoint_groups.append(group)
        else:
            gid = str(group.get("id"))
            group = next((g for g in self._breakpoint_groups
                          if g.get("id") == gid), group)
        before = dict(group)
        before_members = set(self._group_member_ids(gid))
        group.update({
            "name": data["name"],
            "enabled": data["enabled"],
            "match": data["match"],
            "fire_on": data.get("fire_on",
                                group.get("fire_on", "rising_edge")),
            "run_from": data.get("run_from", group.get("run_from")),
            "run_to": data.get("run_to", group.get("run_to")),
            "ignore_first": int(data.get(
                "ignore_first", group.get("ignore_first", 0)) or 0),
            "every_n": int(data.get(
                "every_n", group.get("every_n", 1)) or 1),
            "timing": data.get("timing", group.get("timing", "entry")),
        })
        chosen = set(data["member_ids"])
        affected = []
        for spec in self._breakpoints_specs:
            if spec.id in chosen:
                if spec.group_id != gid:
                    affected.append(spec.id)
                spec.group_id = gid
            elif spec.group_id == gid:
                spec.group_id = ""
                affected.append(spec.id)
        # Editing a group's name (or enabling it) must not wipe its
        # matched/paused counters. Only policy or membership changes reset
        # the edge state; counters persist as they do for individual rules.
        policy_changed = any(
            group.get(k) != before.get(k)
            for k in ("match", "fire_on", "timing", "run_from", "run_to",
                      "ignore_first", "every_n")) \
            or chosen != before_members
        if policy_changed:
            self._reset_breakpoint_edge(gid)
            self._reset_breakpoint_edges(affected)
        self._persist_breakpoints()
        self._sync_breakpoints_panel()
        self._refresh_commands()

    def _on_group_new(self) -> None:
        if not self._breakpoints_specs:
            self._statusbar.showMessage(
                "Create at least one breakpoint before grouping them", 5000)
            return
        self._open_group_dialog(None)

    def _on_group_edit(self, gid: str) -> None:
        group = next((g for g in self._breakpoint_groups
                      if g.get("id") == gid), None)
        if group is not None:
            self._open_group_dialog(group)

    def _on_group_toggle(self, gid: str, enabled: bool) -> None:
        if self._breakpoints_locked():
            self._sync_breakpoints_panel()
            return
        group = next((g for g in self._breakpoint_groups
                      if g.get("id") == gid), None)
        if group is None:
            return
        group["enabled"] = bool(enabled)
        self._reset_breakpoint_edge(gid)
        self._persist_breakpoints(sync=False)
        QTimer.singleShot(0, self._sync_breakpoints_panel)
        self._refresh_commands()

    def _on_group_remove(self, gid: str) -> None:
        if self._breakpoints_locked():
            return
        group = next((g for g in self._breakpoint_groups
                      if g.get("id") == gid), None)
        if group is None:
            return
        from raptor.gui.ui.dialogs import question_box
        if not question_box(
                self, "Remove group",
                tr("Remove the group “{name}”? Its member breakpoints "
                   "become standalone again.").format(
                       name=group.get("name") or "Group"),
                yes_text="Remove group", no_text="Cancel"):
            return
        self._breakpoint_groups = [
            g for g in self._breakpoint_groups if g.get("id") != gid]
        affected = []
        for spec in self._breakpoints_specs:
            if spec.group_id == gid:
                spec.group_id = ""
                affected.append(spec.id)
        self._breakpoint_runtime.pop(gid, None)
        self._reset_breakpoint_edges(affected)
        self._persist_breakpoints()
        self._sync_breakpoints_panel()
        self._refresh_commands()

    def _on_group_changed(self, groups: list[dict]) -> None:
        if self._breakpoints_locked():
            return
        self._breakpoint_groups = [dict(g) for g in groups]
        self._persist_breakpoints()
        self._sync_breakpoints_panel()
        self._refresh_commands()


    # -- canvas chips ---------------------------------------------------
    def _on_breakpoint_chips_toggled(self, checked: bool) -> None:
        self._breakpoint_chips_enabled = bool(checked)
        self._refresh_breakpoint_chips()

    def _clear_breakpoint_chips(self) -> None:
        view = getattr(getattr(self, "_diagram_dock", None), "view", None)
        try:
            scene = getattr(view, "scene", lambda: None)() if view is not None else None
        except RuntimeError:
            scene = None
        if scene is None:
            self._breakpoint_chip_items = []
            return
        for chip in list(getattr(self, "_breakpoint_chip_items", []) or []):
            try:
                if chip.scene() is not None:
                    scene.removeItem(chip)
            except RuntimeError:
                pass
        self._breakpoint_chip_items = []

    def _refresh_breakpoint_chips(self) -> None:  # noqa: C901, PLR0912, PLR0915
        view = getattr(getattr(self, "_diagram_dock", None), "view", None)
        if view is None:
            return
        try:
            view.breakpoint_submenu_builder = self._build_breakpoint_submenu
        except Exception:
            pass
        self._clear_breakpoint_chips()
        if not getattr(self, "_breakpoint_chips_enabled", True):
            return
        # Breakpoint chips are a Debug-tab affordance: they should not
        # clutter the canvas while the user is modelling, running or
        # reading results.
        ribbon = getattr(self, "_ribbon", None)
        debug_page = getattr(self, "_debug_page_index", None)
        if ribbon is not None and debug_page is not None:
            try:
                if ribbon.tab_bar.currentIndex() != debug_page:
                    return
            except RuntimeError:
                return
        specs = [s for s in getattr(self, "_breakpoints_specs", [])
                 if s.element_refs()]
        if not specs or not hasattr(view, "scene"):
            return
        try:
            scene = view.scene()
        except RuntimeError:
            return
        if scene is None:
            return
        idx = self._debug_index()
        scope = getattr(self, "_breakpoints_scope", DebugScope())
        cur_hier = self._current_hierarchy_id()
        # key -> aggregate info
        buckets: dict[tuple[str, int], dict[str, Any]] = {}
        for spec in specs:
            group_disabled = bool(spec.group_id and any(
                g.get("id") == spec.group_id and not g.get("enabled", True)
                for g in getattr(self, "_breakpoint_groups", [])))
            refs_in_spec: dict[tuple[str, int], ElementRef] = {}
            for ref in spec.element_refs():
                if ref.kind not in ELEMENT_KINDS:
                    continue
                key = ref.key
                target_ref = ref
                if ref.kind is ElementKind.NODE and \
                        idx.node_types.get(int(ref.id)) in (4, 5):
                    hid = idx.element_hier.get(ref.key, 0)
                    if not hid:
                        continue
                    h_ref = idx.hierarchy_ref(hid)
                    if h_ref is None:
                        continue
                    target_ref = h_ref
                    key = h_ref.key
                refs_in_spec.setdefault(key, target_ref)
            in_scope = idx.refs_in_scope(spec.element_refs(), scope, cur_hier)
            error = validate_spec(spec) is not None
            active = bool(spec.enabled and self._breakpoints_active
                          and in_scope and not error and not group_disabled)
            for ref_key, item_ref in refs_in_spec.items():
                b = buckets.setdefault(ref_key, {
                    "ref": item_ref, "names": [], "count": 0,
                    "any_active": False, "all_log": True,
                    "any_invalid": False, "first_id": spec.id,
                    "active_id": None,
                })
                if active and b["active_id"] is None:
                    b["active_id"] = spec.id
                if spec.id not in [x[0] for x in b["names"]]:
                    b["names"].append((spec.id, name_label(spec),
                                       "enabled" if active else (
                                           "invalid" if error else "off")))
                b["count"] += 1
                b["any_active"] = b["any_active"] or active
                b["all_log"] = b["all_log"] and spec.action == "log"
                b["any_invalid"] = b["any_invalid"] or (
                    error and spec.enabled and self._breakpoints_active)
        from raptor.gui.ui.breakpoint_chips import (
            BreakpointChip, anchor_link_midpoint, anchor_top_right,
        )
        def _visible_item(candidate):
            if candidate is None:
                return False
            try:
                return candidate.scene() is not None
            except RuntimeError:
                return False

        def _hierarchy_fallback(ref: ElementRef):
            """Nearest displayed hierarchy oval for an element on another level."""
            hid = int(idx.element_hier.get(ref.key, 0) or 0)
            seen: set[int] = set()
            while hid and hid not in seen:
                seen.add(hid)
                hitem = getattr(view, "_hier_items", {}).get(hid)
                if _visible_item(hitem):
                    return hitem, anchor_top_right(hitem)
                hid = int(idx.element_hier.get(("hier", hid), 0) or 0)
            return None, None

        def _locate(ref: ElementRef):
            item = None
            anchor = None
            if ref.kind is ElementKind.BLOCK:
                item = getattr(view, "_block_items", {}).get(int(ref.id))
            elif ref.kind is ElementKind.NODE:
                item = getattr(view, "_node_items", {}).get(int(ref.id))
            elif ref.kind is ElementKind.EVENT:
                item = getattr(view, "_event_items", {}).get(int(ref.id))
            elif ref.kind is ElementKind.HIER:
                item = getattr(view, "_hier_items", {}).get(int(ref.id))
            elif ref.kind is ElementKind.LINK:
                link_info = idx.links.get(int(ref.id))
                file_id = int(link_info.file_id) if link_info is not None else 0
                for li in getattr(view, "_links", []) or []:
                    if int(getattr(li, "_lnk_num", getattr(li, "_link_num", -1))) == file_id:
                        item = li
                        if _visible_item(li):
                            anchor = anchor_link_midpoint(li)
                        break
            if _visible_item(item):
                return item, anchor or anchor_top_right(item)
            # A named node/block living inside a hierarchy is not on the
            # current level's canvas: its chip still belongs on the owning
            # hierarchy oval so the rule is visible where it acts.
            return _hierarchy_fallback(ref)

        chips = []
        placed_anchors: list[Any] = []
        for info in buckets.values():
            bucket_ref: ElementRef = info["ref"]
            item, anchor = _locate(bucket_ref)
            if item is None or anchor is None:
                continue
            glyph = "✎" if info["all_log"] else "●"
            text = glyph + (str(info["count"]) if info["count"] > 1 else "")
            names = "; ".join(f"{n} ({st})" for _bid, n, st in info["names"][:4])
            tip = (f"{info['count']} breakpoint condition(s) reference "
                   f"{bucket_ref.label()}: {names}. Click to open the Breakpoints dock.")
            first_id = info["active_id"] or info["first_id"]
            chip = BreakpointChip(
                text, tip,
                lambda b=first_id: self._on_breakpoint_chip_clicked(b),  # type: ignore[misc]
                dimmed=not info["any_active"], warn=info["any_invalid"],
                log_only=info["all_log"])
            # Parallel links share an endpoint midpoint: stack overlapping
            # chips downward instead of drawing them on top of each other.
            for _ in range(32):
                collision = next(
                    (p for p in placed_anchors
                     if abs(anchor.x() - p.x()) < max(28.0, chip._w + 4)
                     and abs(anchor.y() - p.y()) < chip.HEIGHT + 2), None)
                if collision is None:
                    break
                anchor.setY(collision.y() + chip.HEIGHT + 2)
            placed_anchors.append(anchor)
            chip.setPos(anchor)
            scene.addItem(chip)
            chips.append(chip)
        self._breakpoint_chip_items = chips

    def _on_breakpoint_chip_clicked(self, bid: str) -> None:
        self._show_breakpoints_dock(focus=False)
        panel = getattr(self, "_breakpoints_panel", None)
        if panel is not None:
            panel.select_breakpoint(bid)

    # -- element context-menu Breakpoints submenu ----------------------
    def _build_breakpoint_submenu(self, menu: QMenu,  # noqa: C901, PLR0912
                                  kind: str, element_id: int) -> None:
        idx = self._debug_index()
        ref: ElementRef | None = None
        if kind and int(element_id):
            raw_kind = str(kind).lower()
            raw_kind = {"hier": "hier", "hierarchy": "hier"}.get(raw_kind, raw_kind)
            ref = None
            if raw_kind == "link":
                for info in idx.links.values():
                    if info.file_id == int(element_id):
                        ref = info.ref
                        break
            else:
                ref = idx.by_key.get((raw_kind, int(element_id)))
        is_multi = not ref
        create = menu.addAction("Breakpoint…")
        if ref is not None:
            create.triggered.connect(
                lambda _c=False, r=ref: self._open_breakpoint_dialog([r]))
        else:
            create.triggered.connect(
                lambda _c=False: self._on_canvas_breakpoint_requested("", 0))
        pause = menu.addAction("Pause when this changes…")
        if ref is not None:
            pause.triggered.connect(
                lambda _c=False, r=ref: self._on_pause_when_changes_refs([r]))
        else:
            pause.triggered.connect(
                lambda _c=False: self._on_pause_when_changes_refs(
                    self._selected_element_refs()))
        if ref is None:
            return
        matching = [
            spec for spec in getattr(self, "_breakpoints_specs", [])
            if any(r.key == ref.key for r in spec.element_refs())]
        if not matching:
            return
        menu.addSeparator()
        for spec in matching:
            sub = menu.addMenu(name_label(spec))
            if spec.expression.strip() or spec.compiled is not None:
                sub.setFont(monospace_font())
                sub.setToolTip(rich_expression_html(summary_label(spec)))
            enable = sub.addAction("Enabled")
            enable.setCheckable(True)
            enable.setChecked(bool(spec.enabled))
            enable.toggled.connect(
                lambda checked, b=spec.id: self._on_breakpoint_toggle(b, checked))
            edit = sub.addAction("Edit…")
            edit.triggered.connect(
                lambda _c=False, b=spec.id: self._on_breakpoint_edit(b))
            remove = sub.addAction("Remove…")
            remove.triggered.connect(
                lambda _c=False, b=spec.id: self._on_breakpoint_delete(b))
        menu.addSeparator()
        remove_all = menu.addAction("Remove all on this element…")
        remove_all.triggered.connect(
            lambda _c=False, r=ref: self._remove_breakpoints_on_ref(r))
        _ = is_multi

    def _on_pause_when_changes_refs(self, refs: list[ElementRef]) -> None:
        """Create changed()/changed_any() breakpoints from the context menu."""
        if self._breakpoints_locked() or not refs:
            return
        idx = self._debug_index()
        from raptor.gui.ui.expr_builder import ref_call
        calls = [ref_call(r, idx) for r in refs
                 if r.kind in ELEMENT_KINDS]
        if not calls:
            return
        expr = f"changed({calls[0]})" if len(calls) == 1 \
            else f"changed_any([{', '.join(calls)}])"
        try:
            compiled = compile_expression(
                expr, idx, capacity_analysis=idx.capacity_analysis)
        except ExpressionError as exc:
            from raptor.core.debug.expr import format_error
            self._statusbar.showMessage(
                format_error(expr, exc), 8000)
            return
        spec = BreakpointSpec(
            name=_changes_name(compiled.targets()),
            expression=compiled.source, compiled=compiled,
            source_mode="advanced", targets=compiled.targets())
        before = self._breakpoint_snapshot()
        self._breakpoints_specs.append(spec)
        after = self._breakpoint_snapshot()
        self._commit_breakpoint_change(before, after, "Add breakpoint")
        self._breakpoints_panel.select_breakpoint(spec.id)
        self._show_breakpoints_dock(focus=False)
        self._statusbar.showMessage(
            tr("Breakpoint added: {name}").format(name=name_label(spec)),
            6000)
        self._refresh_commands()

    def _remove_breakpoints_on_ref(self, ref: ElementRef) -> None:
        if self._breakpoints_locked():
            return
        matching = [spec for spec in self._breakpoints_specs
                    if any(r.key == ref.key for r in spec.element_refs())]
        if not matching:
            return
        from raptor.gui.ui.dialogs import question_box
        if not question_box(
                self, "Remove breakpoints",
                tr("Remove {count} breakpoint(s) that reference {name}? "
                   "You can undo this with Undo.").format(
                       count=len(matching), name=ref.label()),
                yes_text="Remove", no_text="Cancel"):
            return
        before = self._breakpoint_snapshot()
        ids = {s.id for s in matching}
        self._breakpoints_specs = [
            s for s in self._breakpoints_specs if s.id not in ids]
        for bid in ids:
            self._breakpoint_runtime.pop(bid, None)
        after = self._breakpoint_snapshot()
        self._commit_breakpoint_change(before, after,
                                       "Remove breakpoints")

    # -- JSON export / import and drag/drop -----------------------------
    def _export_breakpoints(self, path: str | None = None) -> bool:
        import json
        from raptor.gui.ui.export_files import write_text
        if path is None:
            from raptor.gui.ui import filedialogs
            path, _ = filedialogs.getSaveFileName(
                self, "Export breakpoints", "breakpoints.json",
                "Debug rules JSON (*.json)")
            if not path:
                return False
        try:
            doc = store.to_dict(
                self._breakpoints_specs, active=self._breakpoints_active,
                scope=getattr(self, "_breakpoints_scope", DebugScope()),
                watch=getattr(self, "_watch_expressions", []),
                groups=getattr(self, "_breakpoint_groups", []))
            write_text(
                path, json.dumps(doc, indent=2, ensure_ascii=False))
        except OSError as exc:
            from raptor.gui.ui import msgbox
            msgbox.critical(self, "Export failed",
                            f"Could not write {path}:\n{exc}")
            return False
        self._statusbar.showMessage(
            tr("Exported {count} breakpoint(s) to {path}").format(
                count=len(self._breakpoints_specs), path=path), 6000)
        return True

    def _import_breakpoints_clicked(self) -> None:
        if self._breakpoints_locked():
            return
        import json
        from pathlib import Path
        from PySide6.QtWidgets import QMessageBox
        from raptor.gui.ui import filedialogs
        path, _ = filedialogs.getOpenFileName(
            self, "Import breakpoints", "", "Debug rules JSON (*.json)")
        if not path:
            return
        try:
            raw = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            from raptor.gui.ui import msgbox
            msgbox.critical(self, "Import failed",
                            f"Could not read {path}:\n{exc}")
            return
        if not isinstance(raw, dict) or \
                not isinstance(raw.get("breakpoints"), list):
            from raptor.gui.ui import msgbox
            msgbox.critical(
                self, "Import failed",
                "This file is not a Raptor Studio debug-rules export "
                "(missing the breakpoints list). Nothing was changed.")
            return
        idx = self._debug_index()
        doc = store.document_from_dict(
            raw, index=idx, capacity_analysis=idx.capacity_analysis)
        invalid = sum(1 for s in doc.specs if validate_spec(s) is not None)
        summary = (
            f"{len(doc.specs)} breakpoint/logpoint(s), "
            f"{len(doc.watch)} watch expression(s), "
            f"{len(doc.groups)} group(s)"
            + (f"; {invalid} invalid" if invalid else ""))
        box = QMessageBox(self)
        box.setWindowTitle("Import breakpoints")
        box.setText(f"Import {summary}?")
        box.setInformativeText(
            "Replace the current debug set, or add the imported definitions "
            "to the existing ones.")
        replace_btn = box.addButton("Replace current",
                                    QMessageBox.ButtonRole.DestructiveRole)
        merge_btn = box.addButton("Add to current",
                                  QMessageBox.ButtonRole.AcceptRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.exec()
        clicked = box.clickedButton()
        if clicked is replace_btn:
            self._apply_debug_import(raw, "replace")
        elif clicked is merge_btn:
            self._apply_debug_import(raw, "merge")

    def _apply_debug_import(self, raw: Any, mode: str = "replace"  # noqa: C901, PLR0912, PLR0915
                            ) -> int:
        """Apply parsed debug JSON; returns the number of added specs."""
        if self._breakpoints_locked() or not isinstance(raw, dict) or \
                not isinstance(raw.get("breakpoints"), list):
            return 0
        idx = self._debug_index()
        doc = store.document_from_dict(
            raw, index=idx, capacity_analysis=idx.capacity_analysis,
            strict_identity=True)
        current_refs = {(r.kind, r.id): r for r in self._all_element_refs()}
        for spec in doc.specs:
            if spec.compiled is None and not spec.expression:
                self._resolve_spec_targets(spec, current_refs, fresh=True)
        before = self._breakpoint_snapshot()
        existing_ids = {s.id for s in self._breakpoints_specs}
        if mode == "replace":
            self._breakpoints_specs = list(doc.specs)
            self._breakpoints_active = doc.active
            self._breakpoints_scope = self._validated_scope(doc.scope, idx)
            self._watch_expressions = list(doc.watch)
            self._breakpoint_groups = list(doc.groups)
            self._breakpoint_runtime = {}
        else:
            # Adding to the set keeps the existing rules' counters and
            # edge state; only the new rules start fresh.
            new_specs = []
            for spec in doc.specs:
                if spec.id in existing_ids:
                    spec.id = uuid4().hex
                existing_ids.add(spec.id)
                new_specs.append(spec)
            self._breakpoints_specs = list(self._breakpoints_specs) + new_specs
            for w in doc.watch:
                if w not in self._watch_expressions:
                    self._watch_expressions.append(w)
            group_ids = {str(g.get("id")) for g in self._breakpoint_groups}
            remapped: dict[str, str] = {}
            for g in doc.groups:
                gid = str(g.get("id") or "")
                if not gid:
                    continue
                new_gid = gid
                if gid in group_ids:
                    new_gid = uuid4().hex
                    remapped[gid] = new_gid
                group_ids.add(new_gid)
                if new_gid == gid:
                    self._breakpoint_groups.append(g)
                else:
                    clone = dict(g)
                    clone["id"] = new_gid
                    self._breakpoint_groups.append(clone)
            if remapped:
                for spec in new_specs:
                    if spec.group_id in remapped:
                        spec.group_id = remapped[spec.group_id]
        if getattr(self, "_step_session", None) is None:
            panel = getattr(self, "_breakpoints_panel", None)
            if panel is not None:
                panel.clear_stop()
        after = self._breakpoint_snapshot()
        self._commit_breakpoint_change(before, after, "Import breakpoints")
        self._refresh_commands()
        invalid = sum(1 for s in doc.specs
                      if validate_spec(s) is not None)
        self._statusbar.showMessage(
            tr("Imported {count} breakpoint(s){invalid}").format(
                count=len(doc.specs),
                invalid=(tr(" ({count} invalid)").format(count=invalid)
                         if invalid else "")), 6000)
        return len(doc.specs)

    def _on_debug_refs_dropped(self, payload: list[dict]) -> None:
        if self._breakpoints_locked():
            return
        idx = self._debug_index()
        refs: list[ElementRef] = []
        seen: set[tuple[str, int]] = set()
        for item in payload:
            try:
                kind = str(item.get("kind", ""))
                oid = int(item.get("id", 0))
            except (TypeError, ValueError):
                continue
            ref = None
            if kind == "link":
                for info in idx.links.values():
                    if info.file_id == oid:
                        ref = info.ref
                        break
            else:
                ref = idx.by_key.get((kind, oid))
            if ref is None and kind == "hier":
                ref = idx.by_key.get(("hier", oid))
            if ref is not None and ref.kind in ELEMENT_KINDS \
                    and ref.key not in seen:
                seen.add(ref.key)
                refs.append(ref)
        if refs:
            self._open_breakpoint_dialog(refs)

    def _breakpoint_has_any(self) -> bool:
        """True when at least one valid definition exists (even if disabled).

        Per-row disabled flags and the global active switch are the
        "temporarily off" workflow: Continue stays enabled and runs to the
        current run's end. Only missing definitions or all-invalid rules
        disable Continue.
        """
        from raptor.core.debug.breakpoints import validate_spec
        for spec in getattr(self, "_breakpoints_specs", []):
            if validate_spec(spec) is None and (
                    spec.compiled is not None or spec.targets):
                return True
        return False
