"""The Phases dialog's Insert / Add / Delete / Clear: one undo step, files stay consistent, and equal real's saves."""
from __future__ import annotations

import os
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from raptor.core.fileio.phase_edit import phase_problems
from raptor.core.fileio import view_transform
from raptor.core.fileio.rbd import load_rbd
from raptor.gui.ui.main_window import MainWindow
from raptor.gui.ui.phasing_dialog import PhasingDialog

DATA = Path(__file__).resolve().parents[1] / "data" / "phase_editing"
SECTIONS = ("PHASES", "BLOCK_DATA", "EVENT_DATA", "NODE_DATA")


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def win(qapp):
    w = MainWindow()
    w._load_into_app(load_rbd(str(DATA / "input.rbd")), None)
    return w


def _real(name: str):
    """Raptor 7's own save, converted to the fixed grid as opening the
    input in the window converts it, so only the phase edits differ."""
    rbd = load_rbd(str(DATA / name))
    view_transform.ensure(rbd)
    return rbd


def _snap(rbd):
    return {n: ([*rbd.sections[n].columns], [dict(r) for r in rbd.sections[n].rows]) for n in SECTIONS}


def test_insert_matches_real_and_undo_restores_everything(win):
    view = win._diagram_dock.view
    before = _snap(win._rbd)
    dlg = PhasingDialog(win)
    dlg._define.selectRow(0)
    dlg._insert_phase()
    assert phase_problems(win._rbd) == [] and win._rbd.counts["Phases"] == 6
    real = _real("real_ins1.rbd")
    for n in ("BLOCK_DATA", "EVENT_DATA", "NODE_DATA"):
        assert win._rbd.sections[n].rows == real.sections[n].rows, n
    assert dlg._define.rowCount() == 6
    view._stack.undo()
    assert _snap(win._rbd) == before and win._rbd.counts["Phases"] == 5
    view._stack.redo()
    assert win._rbd.counts["Phases"] == 6 and phase_problems(win._rbd) == []


def test_add_delete_clear_through_the_dialog(win):
    dlg = PhasingDialog(win)
    dlg._add_phase()
    real_add = _real("real_add.rbd")
    assert win._rbd.sections["NODE_DATA"].rows == real_add.sections["NODE_DATA"].rows
    dlg._define.selectRow(5)
    dlg._delete_phase()
    assert win._rbd.counts["Phases"] == 5 and phase_problems(win._rbd) == []
    dlg._clear_phases()
    assert win._rbd.counts["Phases"] == 0 and phase_problems(win._rbd) == []
    assert dlg._phases == []
    # an Apply with no phases writes no placeholder token
    dlg._apply()
    assert phase_problems(win._rbd) == []
    assert not [c for c in win._rbd.sections["BLOCK_DATA"].columns if c.startswith("P ")]


def test_hierarchy_cells_are_the_out_nodes_tokens(win):
    dlg = PhasingDialog(win)
    t = dlg._tables["hier"]
    assert [t.item(0, c).data(Qt_UserRole()) for c in range(2, 7)] == ["C", "A", "A", "A", "L"]
    # change phase 2 to Cut through the grid and Apply
    from raptor.gui.ui.phasing_dialog import _MODE_ROLE, _VALUE_ROLE
    it = t.item(0, 3)
    it.setData(_MODE_ROLE, "C")
    it.setData(_VALUE_ROLE, 0.0)
    dlg._apply()
    out = next(r for r in win._rbd.sections["NODE_DATA"].rows if r["Name"] == "out" and r["Phases"] == "1")
    assert [out[f"P{i:03d}"] for i in range(1, 6)] == ["C", "C", "1", "1", "L"]
    assert phase_problems(win._rbd) == []


def Qt_UserRole():
    from raptor.gui.ui.phasing_dialog import _MODE_ROLE
    return _MODE_ROLE


HIER_SECTIONS = (*SECTIONS, "HIERARCHY_DATA")


def _full(rbd):
    return ({n: ([*rbd.sections[n].columns], [dict(r) for r in rbd.sections[n].rows])
             for n in HIER_SECTIONS if n in rbd.sections},
            rbd.counts.get("Phases"))


def _session_edits(dlg):
    """A session that touches the phase list AND the grid: add, rename,
    delete another phase, then a grid cell."""
    from raptor.gui.ui.phasing_dialog import _MODE_ROLE, _VALUE_ROLE
    dlg._add_phase()
    last = dlg._define.rowCount() - 1
    dlg._define.item(last, 0).setText("Summer")
    dlg._define.selectRow(0)
    dlg._delete_phase()
    it = dlg._tables["block"].item(0, 3)
    it.setData(_MODE_ROLE, "C")
    it.setData(_VALUE_ROLE, 0.0)


def test_cancel_takes_back_the_whole_session_and_leaves_no_redo(win):
    view = win._diagram_dock.view
    before = _full(win._rbd)
    start = view._stack.index()
    phased_before = {i: b.uses_phasing for i, b in view.blocks.items()}
    dlg = PhasingDialog(win)
    _session_edits(dlg)
    assert _full(win._rbd) != before
    dlg.reject()
    assert _full(win._rbd) == before
    assert view._stack.index() == start and not view._stack.canRedo()
    assert {i: b.uses_phasing for i, b in view.blocks.items()} == phased_before


def test_ok_records_the_session_as_one_undo_step(win):
    view = win._diagram_dock.view
    before = _full(win._rbd)
    start = view._stack.index()
    dlg = PhasingDialog(win)
    _session_edits(dlg)
    dlg._commit_cells()   # the grid edit lands in the model, as OK does
    dlg._apply()
    after = _full(win._rbd)
    assert after != before and "Summer" in [r["PhaseName"] for r in win._rbd.sections["PHASES"].rows]
    assert view._stack.index() == start + 1
    assert view._stack.undoText() == "Phases"
    view._stack.undo()
    assert _full(win._rbd) == before
    view._stack.redo()
    assert _full(win._rbd) == after and phase_problems(win._rbd) == []


def test_cancel_with_no_edits_changes_nothing(win):
    view = win._diagram_dock.view
    start, count = view._stack.index(), view._stack.count()
    PhasingDialog(win).reject()
    assert (view._stack.index(), view._stack.count()) == (start, count)


def _missions(rbd):
    return [r["Mission"] for r in rbd.sections["PHASES"].rows]


def test_mission_can_be_ticked_in_the_phases_window(win):
    """#824: the Mission column showed Yes/No but could not be edited; it
    could be set only in the Data Tables."""
    from PySide6.QtCore import Qt
    view = win._diagram_dock.view
    start = view._stack.index()
    assert _missions(win._rbd) == ["1", "1", "1", "1", "0"]
    dlg = PhasingDialog(win)
    first, last = dlg._define.item(0, 1), dlg._define.item(4, 1)
    assert first.flags() & Qt.ItemFlag.ItemIsUserCheckable
    assert not first.flags() & Qt.ItemFlag.ItemIsEditable
    assert (first.checkState(), first.text()) == (Qt.CheckState.Checked, "Yes")
    assert (last.checkState(), last.text()) == (Qt.CheckState.Unchecked, "No")

    dlg._define.item(0, 1).setCheckState(Qt.CheckState.Unchecked)
    dlg._define.item(4, 1).setCheckState(Qt.CheckState.Checked)
    assert _missions(win._rbd) == ["0", "1", "1", "1", "1"]
    assert dlg._define.item(0, 1).text() == "No"
    assert dlg._define.item(4, 1).text() == "Yes"
    # Each tick is an undo step while the window is open, as a rename is.
    view._stack.undo()
    assert _missions(win._rbd) == ["0", "1", "1", "1", "0"]
    view._stack.redo()
    dlg._apply()
    # OK folds the session into one undo step.
    assert view._stack.index() == start + 1
    view._stack.undo()
    assert _missions(win._rbd) == ["1", "1", "1", "1", "0"]
    view._stack.redo()
    assert _missions(win._rbd) == ["0", "1", "1", "1", "1"]


def test_cancel_takes_back_a_mission_tick(win):
    from PySide6.QtCore import Qt
    dlg = PhasingDialog(win)
    dlg._define.item(2, 1).setCheckState(Qt.CheckState.Unchecked)
    assert _missions(win._rbd)[2] == "0"
    dlg.reject()
    assert _missions(win._rbd) == ["1", "1", "1", "1", "0"]


def test_space_ticks_the_mission_box(win):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    dlg = PhasingDialog(win)
    dlg.show()
    QApplication.processEvents()
    dlg._define.setFocus()
    dlg._define.setCurrentCell(4, 1)
    QTest.keyClick(dlg._define.viewport(), Qt.Key.Key_Space)
    QApplication.processEvents()
    assert _missions(win._rbd)[4] == "1"
    dlg.reject()
