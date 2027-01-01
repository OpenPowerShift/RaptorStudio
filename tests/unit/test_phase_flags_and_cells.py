"""Phases (#793): the Mission flag in every spelling, what a Cut or k cell carries, and what a phased model's
reliability figures count."""
from __future__ import annotations

import os

import pytest

from raptor.api.model_record import model_record
from raptor.api.build import build_from_spec, configure_phases, series
from raptor.api.insight import charts, story
from raptor.api.insight.attribution import model_phases
from raptor.api.model_diff import diff_models
from raptor.api.workspace import Workspace
from raptor.core.fileio.rbdlib import make_phase_row
from raptor.core.fileio.typed import phase_from_row

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

OFF_ON = [{"name": "Off", "dist": 19, "params": (1.0, 0.0, 0.0), "mission": 0},
          {"name": "On", "dist": 19, "params": (1.0, 0.0, 0.0), "mission": 1}]


def _spec(**extra):
    spec = series(2)
    spec["phases"] = [dict(p) for p in OFF_ON]
    return {**spec, **extra}


def _with_flags(*flags: str):
    rbd = build_from_spec(_spec())
    for row, flag in zip(rbd.sections["PHASES"].rows, flags):
        row["Mission"] = flag
    return rbd


# ---- the Mission flag --------------------------------------------------------

@pytest.mark.parametrize("given, cell", [
    (True, "1"), (False, "0"), (1, "1"), (0, "0"), ("0", "0"), ("1", "1")])
def test_a_phase_row_holds_the_flag_as_raptor_7_writes_it(given, cell):
    assert make_phase_row("P", 1, mission=given)["Mission"] == cell


def test_phases_built_in_code_hold_1_and_0(tmp_path):
    rbd = build_from_spec(_spec())
    assert [r["Mission"] for r in rbd.sections["PHASES"].rows] == ["0", "1"]
    ws = Workspace(str(tmp_path))
    mid = ws.register_model(build_from_spec(series(2)), name="m")["model_id"]
    configure_phases(ws, mid, OFF_ON)
    assert [r["Mission"] for r in ws.get(mid).rbd.sections["PHASES"].rows] == ["0", "1"]


@pytest.mark.parametrize("off, on", [("False", "True"), ("false", "TRUE"), ("0", "1")])
def test_every_reader_agrees_with_the_engine_on_an_older_file(off, on):
    rbd = _with_flags(off, on)
    engine = [phase_from_row(r).mission for r in rbd.sections["PHASES"].rows]
    assert engine == [False, True]
    assert [p["mission"] for p in model_phases(rbd) or []] == engine
    report = model_record(rbd).table("model.phases")
    mission = next(i for i, h in enumerate(report.headers) if "ission" in h)
    assert [row[mission] for row in report.rows] == ["No", "Yes"]
    # the same model with the flags as 1/0 is not a different model
    assert not diff_models(_with_flags("0", "1"), rbd).get("phases", {}).get("changed")


# ---- the Phases window -------------------------------------------------------

@pytest.fixture
def dialog():
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    from raptor.gui.ui.main_window import MainWindow
    from raptor.gui.ui.phasing_dialog import PhasingDialog
    app = QApplication.instance() or QApplication([])
    made = []

    def make(rbd):
        win = MainWindow()
        win._load_into_app(rbd, None)
        dlg = PhasingDialog(win)
        made.append((win, dlg))
        return win, dlg
    yield make
    for win, dlg in made:
        dlg.deleteLater()
        win.deleteLater()
    app.processEvents()


def _choose(monkeypatch, dlg, kind: str, row: int, col: int, code: str) -> None:
    """Right-click a cell and choose the mode `code`."""
    table = dlg._tables[kind]
    dlg._tabs.setCurrentIndex(dlg._kinds.index(kind))
    monkeypatch.setattr(dlg, "_exec_cell_menu", lambda menu, _pos: next(
        a for a in menu.actions() if a.data() == code))
    monkeypatch.setattr(table, "itemAt", lambda _pos: table.item(row, col))
    monkeypatch.setattr(table, "columnAt", lambda _x: col)
    from PySide6.QtCore import QPoint
    dlg._on_cell_menu(table, kind, QPoint(0, 0))


def test_an_old_false_flag_reads_no_in_the_window_and_the_data_tables(dialog):
    win, dlg = dialog(_with_flags("False", "True"))
    assert [dlg._define.item(r, 1).text() for r in range(2)] == ["No", "Yes"]
    grid = win._data_tables._phases_table
    win._data_tables.refresh()
    assert [grid.item(r, 2).text() for r in range(2)] == ["0", "1"]


def _phased_blocks(cell: str):
    rbd = build_from_spec(_spec())
    for row in rbd.sections["BLOCK_DATA"].rows:
        if row["ID"] != "0":
            row.update({"Phasing": "1", "P 001": cell, "P 002": "A: 1.000"})
    for col in ("P 001", "P 002"):
        rbd.sections["BLOCK_DATA"].columns.append(col)
    return rbd


def _first_block(win):
    return next(r for r in win._rbd.sections["BLOCK_DATA"].rows if r["ID"] != "0")


def test_cutting_a_block_in_the_window_stores_no_hidden_stress(dialog, monkeypatch):
    win, dlg = dialog(_phased_blocks("A: 1.000"))
    _choose(monkeypatch, dlg, "block", 0, 2, "C")
    assert dlg._tables["block"].item(0, 2).text() == "Cut"
    _choose(monkeypatch, dlg, "block", 0, 2, "A")
    assert dlg._tables["block"].item(0, 2).text() == "1.000"    # not "0.000"
    _choose(monkeypatch, dlg, "block", 0, 2, "C")
    dlg._apply()
    assert _first_block(win)["P 001"] == "C: 0.000"


def test_the_cut_stamp_stores_no_hidden_stress(dialog):
    win, dlg = dialog(_phased_blocks("A: 1.000"))
    from PySide6.QtWidgets import QToolButton
    dlg._tabs.setCurrentIndex(dlg._kinds.index("block"))
    page = dlg._tabs.currentWidget()
    next(b for b in page.findChildren(QToolButton) if b.text() == "Cut").click()
    dlg._on_cell_stamp(0, 2)
    dlg._apply()
    assert _first_block(win)["P 001"] == "C: 0.000"


def test_a_saved_cut_stress_is_shown_and_kept(dialog):
    win, dlg = dialog(_phased_blocks("C: 1.000"))
    assert dlg._tables["block"].item(0, 2).text() == "Cut:1.000"
    dlg._apply()
    assert _first_block(win)["P 001"] == "C: 1.000"     # results do not change


def _node_rbd(k: int, *cells: str):
    from raptor.api.build import parallel
    spec = parallel(3)
    spec["phases"] = [dict(p) for p in OFF_ON]
    rbd = build_from_spec(spec)
    sec = rbd.sections["NODE_DATA"]
    row = next(r for r in sec.rows if r["Name"] == "Join")
    row["k"] = str(k)
    if cells:
        row.update({"Phases": "1", "P001": cells[0], "P002": cells[1]})
        sec.columns += ["P001", "P002"]
    return rbd, int(row["ID"])


def test_linked_to_k_paths_starts_from_the_nodes_own_k(dialog, monkeypatch):
    rbd, nid = _node_rbd(2, "L", "3")
    _win, dlg = dialog(rbd)
    table = dlg._tables["node"]
    row = next(r for r in range(table.rowCount()) if dlg._row_oid(table, r) == nid)
    _choose(monkeypatch, dlg, "node", row, 2, "K")
    assert table.item(row, 2).text() == "k=2"


def test_the_k_limits_are_whole_numbers(dialog, monkeypatch):
    from PySide6.QtWidgets import QDialog, QLabel

    from raptor.gui.ui import phasing_dialog
    rbd, nid = _node_rbd(2, "1", "3")
    _win, dlg = dialog(rbd)
    dlg._tabs.setCurrentIndex(dlg._kinds.index("node"))
    table = dlg._tables["node"]
    row = next(r for r in range(table.rowCount()) if dlg._row_oid(table, r) == nid)
    said = []
    monkeypatch.setattr(phasing_dialog, "exec_dialog", lambda d: (
        said.extend(w.text() for w in d.findChildren(QLabel)),
        QDialog.DialogCode.Rejected)[1])
    dlg._on_cell_value_edit(row, 2)
    assert "Required working paths this phase (0..9999)" in said


# ---- the canvas --------------------------------------------------------------

def test_a_phased_node_does_not_show_a_k_no_phase_uses(dialog):
    rbd, nid = _node_rbd(2, "L", "3")
    win, _dlg = dialog(rbd)
    view = win._diagram_dock.view
    label = view._node_items[nid]._inner_label
    assert label.toPlainText().split() == ["k", "by", "phase"]
    assert "P1 linked, P2 k=3" in label.toolTip()
    view.set_label_phase(0)
    assert label.toPlainText() == "linked"
    view.set_label_phase(1)
    assert label.toPlainText() == "3/3"
    view.set_label_phase(-1)
    view.set_element_phasing("node", nid, False, [])
    assert label.toPlainText() == "2/3"
    view._stack.undo()
    assert label.toPlainText().split() == ["k", "by", "phase"]


# ---- what reliability counts -------------------------------------------------

def _rows(n=40):
    return [{"availability": 0.9, "reliability": 0.75, "conditional_reliability": 0.8,
             "num_system_failures": 3, "total_time": 100.0, "ending_sim_time": 100.0,
             "red_percent": 10.0, "mttff": 5.0, "mttff_censored": False}
            for _ in range(n)]


def test_a_phased_models_reliability_counts_missions():
    chip = next(c for c in story.build(_rows(), units="hours", has_phases=True).numbers
                if c.field == "reliability")
    assert chip.note == "Missions completed with no outage, of all missions attempted."
    plain = next(c for c in story.build(_rows(), units="hours", has_phases=False).numbers
                 if c.field == "reliability")
    assert plain.note.startswith("Chance of no outage of any kind")
    assert charts.reliability_note([{**r, "has_phases": True} for r in _rows()]) \
        == charts.MISSION_RELIABILITY_QUALIFIER


def test_the_badge_and_its_hover_line_are_translated(dialog, monkeypatch):
    from raptor.gui import i18n
    rbd, nid = _node_rbd(2, "L", "3")
    win, _dlg = dialog(rbd)
    view = win._diagram_dock.view
    label = view._node_items[nid]._inner_label
    words = {"linked": "ligado direto", "k by\nphase": "k por\nfase",
             "Per-phase: {phases}": "Por fase: {phases}"}
    monkeypatch.setattr(i18n, "tr", lambda text, *_a: words.get(text, text))
    view.set_label_phase(0)
    assert label.toPlainText() == "ligado\ndireto"
    # a long word stays inside the circle
    assert label.boundingRect().width() - 8 <= 2 * view._node_items[nid]._r
    view.set_label_phase(-1)
    assert label.toPlainText() == "k por\nfase"
    assert "Por fase: P1 ligado direto, P2 k=3" in label.toolTip()
