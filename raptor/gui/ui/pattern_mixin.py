"""The Patterns… command, *Edit Pattern…* and the undo step they push (#759).

Expects on `self`: `_rbd`, `_diagram_dock.view`, `_undo_stack`, `_statusbar`.
"""
from __future__ import annotations

import copy
from typing import TYPE_CHECKING, Any

from raptor.core import patterns as records
from raptor.gui import i18n
from raptor.gui.ui.diagram_commands import _ViewCmd

if TYPE_CHECKING:
    import PySide6.QtGui
    import PySide6.QtWidgets
    import raptor.gui.ui.diagram
    from raptor.gui.ui.pattern_dialog import PatternDialog

_SECTIONS = ("BLOCK_DATA", "NODE_DATA", "LINK_DATA", "HIERARCHY_DATA", "SYSTEM_DATA")
_EXTRAS = ("counts", "formulas", "patterns", "tags", "experiment")


class PatternCmd(_ViewCmd):
    """Everything one *Place* or *Apply* changed, as one undo step."""

    def __init__(self, view: Any, after: Any, text: str) -> None:
        super().__init__(view, text)
        self._before = self._state(view._rbd_ref)
        self._after = self._state(after)

    @staticmethod
    def _state(rbd: Any) -> tuple[dict[str, Any], dict[str, Any]]:
        return (copy.deepcopy({n: rbd.sections[n] for n in _SECTIONS if n in rbd.sections}),
                {n: copy.deepcopy(getattr(rbd, n, None)) for n in _EXTRAS})

    def _apply(self, state: tuple[dict[str, Any], dict[str, Any]]) -> None:
        sections, extras = state
        rbd = self._v._rbd_ref
        for name in _SECTIONS:
            if name not in sections:
                rbd.sections.pop(name, None)
            elif name not in rbd.sections:
                rbd.sections[name] = copy.deepcopy(sections[name])
            else:       # other holders keep their section objects
                rbd.sections[name].columns[:] = sections[name].columns
                rbd.sections[name].rows[:] = copy.deepcopy(sections[name].rows)
        for name, value in extras.items():
            setattr(rbd, name, copy.deepcopy(value))
        level = self._v._current_parent
        self._v.load_rbd(rbd, keep_history=True)
        if level and self._v._current_parent != level:
            self._v.enter_level(level)
        self._done()

    def redo(self) -> None:
        self._apply(self._after)

    def undo(self) -> None:
        self._apply(self._before)


class PatternMixin:
    """Opens the Patterns dialog and puts its plan in the model."""

    if TYPE_CHECKING:      # pragma: no cover - typing only
        _diagram_dock: raptor.gui.ui.diagram.DiagramDock
        _pattern_dialog: PatternDialog | None
        _rbd: Any  # really raptor.core.fileio.rbd.RbdFile | None
        def _mark_dirty(self) -> None: ...
        _statusbar: PySide6.QtWidgets.QStatusBar
        _undo_stack: PySide6.QtGui.QUndoStack

    def _selected_pattern(self) -> str | None:
        """The pattern that the one selected block or hierarchy belongs to."""
        blocks, _nodes, _events, hiers, *_ = self._diagram_dock.view.selected_elements()
        chosen = [("block", b) for b in blocks] + [("hier", h) for h in hiers]
        if self._rbd is None or len(chosen) != 1:
            return None
        return records.of_element(self._rbd, *chosen[0])

    def _on_patterns(self) -> None:
        """Patterns…: change the selected pattern, or place a new one."""
        if self._rbd is not None:
            self._open_pattern_dialog(self._selected_pattern())

    def _edit_pattern_of(self, kind: str, oid: int) -> None:
        anchor = records.of_element(self._rbd, kind, oid)
        if anchor:
            self._open_pattern_dialog(anchor)

    def _open_pattern_dialog(self, anchor: str | None) -> None:
        from raptor.gui.ui.modality import exec_dialog
        from raptor.gui.ui.pattern_dialog import PatternDialog
        view = self._diagram_dock.view
        view.level_about_to_change.emit()          # takes an unfinished edit
        dlg = PatternDialog(self, self._rbd, blocks=view.selected_elements()[0],  # type: ignore[arg-type]
                            level=view._current_parent, anchor=anchor)
        dlg.rates_changed.connect(self._mark_dirty)
        self._pattern_dialog = dlg
        try:
            if exec_dialog(dlg) and dlg.result_plan is not None:
                self._place_plan(dlg.result_plan, new=dlg.anchor is None)
        finally:
            self._pattern_dialog = None

    def _place_plan(self, plan: Any, *, new: bool) -> None:
        view = self._diagram_dock.view
        self._undo_stack.push(PatternCmd(
            view, plan.model, i18n.tr("Place pattern") if new else i18n.tr("Edit pattern")))
        if plan.anchor not in (self._rbd.patterns or {}):
            return                        # an input rule refused it, and said so
        kind, oid = records.parse_anchor(plan.anchor) or ("hier", 0)
        item = (view._hier_items if kind == "hier" else view._block_items).get(oid)
        if item is not None:
            item.setSelected(True)
        self._statusbar.showMessage(
            i18n.tr("Pattern placed. Undo takes all of it out. To change it, "
                    "select it and choose Patterns…") if plan.connected else
            i18n.tr("Pattern placed. Connect it into the diagram."), 10000)


__all__ = ["PatternCmd", "PatternMixin"]
