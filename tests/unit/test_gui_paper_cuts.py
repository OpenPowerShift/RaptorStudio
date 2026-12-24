"""Editor faults found while writing the Reference Manual (#704)."""
from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication

from raptor.api.validate import issues
from raptor.core.fileio import out_of_service as oos
from raptor.core.fileio.model_file import load_model_file
from raptor.gui.ui import block_labels, diagram

pytestmark = pytest.mark.gui
MODELS = Path(__file__).resolve().parents[2] / "new_docs" / "models"


@pytest.fixture
def view():
    QApplication.instance() or QApplication([])
    v = diagram.DiagramView()
    v.load_rbd(load_model_file(str(MODELS / "EspressoDep1.rbds")))
    yield v
    v.deleteLater()


def _rows(view, section):
    return [r for r in view._rbd_ref.sections[section].rows if r["ID"] != "0"]


def _select(view, *items):
    view._scene.clearSelection()
    for item in items:
        item.setSelected(True)


# ---- Import RBD -------------------------------------------------------------

@pytest.mark.parametrize("name", ["DC1", "GaugeUpper", "WindFarm4"])
def test_a_model_with_hierarchies_imports_whole(view, name):
    path = str(MODELS / f"{name}.rbds")
    view.import_rbd_as_hierarchy(path)
    # the new oval is not wired yet, and pools stay in the other model
    expected = ("needs a link", "is not defined in the")
    errors = [i for i in issues(view._rbd_ref) if i.severity == "error"
              and not any(text in i.message for text in expected)]
    assert errors == []
    parents = {r["ID"]: r["Parent"] for r in _rows(view, "HIERARCHY_DATA")}
    for row in _rows(view, "HIERARCHY_DATA"):
        depth, at = 1, row["Parent"]
        while at != "0":
            depth, at = depth + 1, parents[at]
        assert int(row["level"]) == depth


def test_an_imported_dependency_follows_the_imported_element(view):
    view.import_rbd_as_hierarchy(str(MODELS / "EspressoDep1.rbds"))
    pumps = [r for r in _rows(view, "BLOCK_DATA") if r["blockName"] == "Pump_A"]
    copies = [r for r in _rows(view, "BLOCK_DATA") if r["blockName"] == "Pump_B"]
    assert [r["DepNum"] for r in copies] == [r["ID"] for r in pumps]


# ---- out of service ---------------------------------------------------------

def test_a_deleted_block_leaves_no_state_for_the_next(view):
    from raptor.gui.ui.diagram_out_of_service import set_states
    bid = max(view._block_items)
    set_states(view, [("block", bid)], "cut")
    _select(view, view._block_items[bid])
    view.delete_selected()
    assert oos.states(view._rbd_ref) == {}
    view._stack.undo()
    assert oos.states(view._rbd_ref) == {f"block:{bid}": "cut"}


def test_dissolving_a_hierarchy_keeps_its_contents_as_they_were(view):
    from raptor.gui.ui.diagram_out_of_service import set_states
    hid = view.import_rbd_as_hierarchy(str(MODELS / "EspressoDep1.rbds"))
    set_states(view, [("hier", hid)], "cut")
    before = oos.effective(view._rbd_ref)
    view._dissolve_hierarchies([hid])
    assert oos.effective(view._rbd_ref) == before and before[0]
    assert not any(k.startswith("hier:") for k in oos.states(view._rbd_ref))
    view._stack.undo()
    assert oos.states(view._rbd_ref) == {f"hier:{hid}": "cut"}


def test_a_state_left_in_a_file_is_dropped_on_opening(tmp_path):
    from raptor.core.fileio.rbds import load_rbds, save_rbds
    rbd = load_model_file(str(MODELS / "EspressoDep1.rbds"))
    rbd.out_of_service = {"block:999": "cut", "block:1": "linked"}
    save_rbds(rbd, str(tmp_path / "m.rbds"))
    assert load_rbds(str(tmp_path / "m.rbds")).out_of_service == {
        "block:1": "linked"}


def test_several_elements_have_an_out_of_service_menu(view):
    from PySide6.QtWidgets import QMenu
    from raptor.gui.ui.diagram_out_of_service import add_submenu, selected_targets
    _select(view, *view._block_items.values())
    menu = QMenu()
    add_submenu(view, menu, selected_targets(view))
    submenu = menu.findChildren(QMenu)[0]
    submenu.actions()[1].trigger()
    assert len(oos.states(view._rbd_ref)) == len(view._block_items) > 1


# ---- arranging --------------------------------------------------------------

def test_align_keeps_the_first_selected_item_still(view):
    from itertools import permutations
    items = list(view._block_items.values())
    for order in permutations(items):
        for n, item in enumerate(items):
            item.setPos(100.0 * n, 170.0 * n)
        _select(view, *order)
        still = order[0].pos()
        view.align_selected("left")
        assert order[0].pos() == still
        assert len({round(i.sceneBoundingRect().left(), 3) for i in order}) == 1


@pytest.mark.parametrize("direction, same", [("right", "yPos"), ("down", "xPos")])
def test_an_array_is_straight(view, direction, same):
    bid = min(view._block_items)
    source = next(r for r in _rows(view, "BLOCK_DATA") if int(r["ID"]) == bid)
    known = {r["ID"] for r in _rows(view, "BLOCK_DATA")}
    _select(view, view._block_items[bid])
    assert view.array_selection(3, direction)
    new = [r for r in _rows(view, "BLOCK_DATA") if r["ID"] not in known]
    assert len(new) == 3
    assert {float(r[same]) for r in new} == {float(source[same])}


# ---- messages ---------------------------------------------------------------

def test_a_mixed_delete_says_that_the_hierarchy_stayed(view, monkeypatch):
    hid = view.import_rbd_as_hierarchy(str(MODELS / "EspressoDep1.rbds"))
    said = []
    monkeypatch.setattr("raptor.gui.ui.diagram_clipboard_mixin._view_status",
                        lambda _v, text, *a: said.append(text))
    boiler = next(i for b, i in view._block_items.items()
                  if view.blocks[b].name == "Boiler")
    _select(view, boiler, view._hier_items[hid])
    view.delete_selected()
    assert hid in view._hier_items and "hierarchy(ies) stayed" in said[-1]
    _select(view, view._hier_items[hid])
    view.delete_selected()
    assert hid not in view._hier_items
    assert not any("stayed" in text for text in said[1:])


def test_rates_are_per_the_models_own_unit(view):
    block = next(iter(view.blocks.values()))
    assert block_labels.sublabel(block, mode="rate", units="hours")[0].endswith("/h")
    assert block_labels.sublabel(block, mode="rate", units="cycles")[0].endswith("/cycles")
    assert "/h" not in block_labels.tooltip(block, units="cycles")


def test_a_linked_phase_shows_no_mean(view):
    block = next(iter(view.blocks.values()))
    block.uses_phasing, block.phase_type, block.phase_value = True, ["L"], [1.0]
    assert block_labels.sublabel(block, mode="mean", phase=0) == [
        "linked in this phase"]


def test_the_event_gap_in_single_point_failures_is_named():
    from raptor.core.engine.spf_fev import leaves_out_events
    from raptor.core.fileio.rbd import load_rbd
    gold = MODELS.parents[1] / "tests" / "golden"
    assert leaves_out_events(load_rbd(str(gold / "EventDepProbe" / "input.rbd")))
    assert not leaves_out_events(load_model_file(str(MODELS / "EspressoDep1.rbds")))


# ---- stepping ---------------------------------------------------------------

def test_next_time_stops_when_the_moment_is_finished():
    from raptor.core.debug.context import at_instant_end
    from raptor.core.engine.step_session import StepSession
    from raptor.gui.ui.step_mixin import _advance_session
    session = StepSession(load_model_file(str(MODELS / "EspressoDep1.rbds")))
    for _ in range(12):
        before = session.time
        outcome, *_rest = _advance_session(session, until_time_changes=True)
        if outcome == "end":
            break
        assert session.time > before
        assert at_instant_end(session)


def test_run_to_time_works_during_a_stepped_run():
    from raptor.gui.command_table import COMMANDS
    spec = next(c for c in COMMANDS if c.id == "sim.run_to")
    assert spec.enabled_when == "can_simulate"


# ---- share-safe copy --------------------------------------------------------

def test_a_share_safe_copy_has_no_breakpoints():
    from raptor.core.redact import RedactOptions, declassify
    rbd = load_model_file(str(MODELS / "EspressoDep1.rbds"))
    rbd.debug = {"breakpoints": [{"name": "Pump_A down"}],
                 "watch": [{"expression": 'state(block("Pump_A"))'}]}
    copy, report = declassify(rbd)
    assert copy.debug == {} and "2 breakpoint" in report.summary()
    kept, report = declassify(rbd, RedactOptions(names=False))
    assert kept.debug and "breakpoints" in report.risk_summary()
