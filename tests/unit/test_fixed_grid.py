"""The fixed drawing grid and the `.rbds` migration to it."""
from __future__ import annotations

from pathlib import Path

import pytest

from raptor.api import build
from raptor.core.fileio import view_transform as vt
from raptor.api.fixed_grid import (
    MIGRATION_KEY, MIGRATION_VALUE, is_migrated, migrate_rbd,
)
from raptor.core.fileio.rbd import load_rbd

ROOT = Path(__file__).resolve().parents[2]
GOLD = ROOT / "tests" / "golden"


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _chain(n: int = 10):
    """A ten-block chain, unmigrated, with every element at the origin."""
    rbd = build.build_from_spec({
        "name": "Chain",
        "blocks": [{"name": f"B{i}"} for i in range(n)],
        "nodes": [{"id": 1, "name": "Start", "type": "start"},
                  {"id": 2, "name": "End", "type": "end"}],
        "links": ([{"from": "Start", "to": "B0"}]
                  + [{"from": f"B{i}", "to": f"B{i + 1}"}
                     for i in range(n - 1)]
                  + [{"from": f"B{n - 1}", "to": "End"}]),
        "system": {"term_condition": 100, "num_runs": 1},
    }, auto_layout=False)
    # Stand in for a file that predates the fixed grid.
    rbd.rbds_extra.pop(MIGRATION_KEY, None)
    return rbd


def test_a_fixed_grid_model_uses_the_fixed_transform():
    rbd = load_rbd(str(GOLD / "TwoBlockRedundancy" / "input.rbd"))
    vt.mark_fixed_grid(rbd)
    t = vt.ensure(rbd)
    assert t == vt.fixed()
    assert t.scale == vt.FIXED_SCALE
    assert (t.origin_x, t.flip_base) == (0.0, vt.FIXED_FLIP_BASE)
    assert (t.dx_min, t.dy_min) == (vt.FIXED_GRID, vt.FIXED_GRID)
    # A stale transform saved in the file is replaced.
    rbd.view_transform = {"scale": 3.5, "origin_x": 1.25,
                          "flip_base": 9.0, "dx_min": 2.0, "dy_min": 4.0}
    assert vt.ensure(rbd) == vt.fixed()
    assert rbd.view_transform == vt.fixed().as_dict()


def _scene(rbd, transform):
    out = {}
    for name in ("BLOCK_DATA", "NODE_DATA", "HIERARCHY_DATA", "EVENT_DATA"):
        sec = rbd.sections.get(name)
        for r in (sec.rows if sec else ()):
            if str(r.get("ID")) in ("0", ""):
                continue
            out[(name, str(r["ID"]))] = transform.to_scene(
                float(r["xPos"]), float(r["yPos"]))
    return out


#: The most a snap to the 1.25 grid moves an element, in canvas px.
HALF_STEP_PX = vt.FIXED_GRID * vt.FIXED_SCALE / 2


def _assert_same_arrangement(before, after, k=1.0):
    """Every element where it was, drawn `k` times larger, give or take
    the snap to the grid."""
    assert before.keys() == after.keys()
    for key, (x, y) in before.items():
        ax, ay = after[key]
        assert abs(ax - x * k) <= HALF_STEP_PX + 1e-6, key
        assert abs(ay - y * k) <= HALF_STEP_PX + 1e-6, key


def _on_grid(rbd):
    for _key, (x, y) in _scene(rbd, vt.fixed()).items():
        mx, my = vt.fixed().to_model(x, y)
        assert mx / vt.FIXED_GRID == pytest.approx(round(mx / vt.FIXED_GRID))
        assert my / vt.FIXED_GRID == pytest.approx(round(my / vt.FIXED_GRID))


def test_opening_a_wide_old_model_keeps_every_element_in_place():
    """Drawn at more than 72 px/unit: the canvas does not change size."""
    rbd = load_rbd(str(GOLD / "TwoBlockRedundancy" / "input.rbd"))
    saved = {"scale": 90.0, "origin_x": 1.25, "flip_base": 91.25,
             "dx_min": 1.25, "dy_min": 1.25}
    rbd.view_transform = dict(saved)
    before = _scene(rbd, vt.ViewTransform.from_dict(saved))
    assert vt.ensure(rbd) == vt.fixed()
    assert is_migrated(rbd)
    assert rbd.view_transform == vt.fixed().as_dict()
    _assert_same_arrangement(before, _scene(rbd, vt.fixed()))
    _on_grid(rbd)


def test_opening_a_tight_old_model_draws_it_larger():
    """Drawn at less than 72 px/unit: shrinking its units would put
    neighbours closer than one grid step (a .rbd viewer draws them
    overlapping), so its units are kept and it is drawn larger."""
    from raptor.api.validate import layout_warning
    rbd = load_rbd(str(GOLD / "TwoBlockRedundancy" / "input.rbd"))
    saved = {"scale": 30.0, "origin_x": 1.25, "flip_base": 91.25,
             "dx_min": 1.25, "dy_min": 1.25}
    rbd.view_transform = dict(saved)
    before = _scene(rbd, vt.ViewTransform.from_dict(saved))
    assert layout_warning(rbd) is None
    vt.ensure(rbd)
    _assert_same_arrangement(before, _scene(rbd, vt.fixed()), k=72 / 30)
    _on_grid(rbd)
    assert layout_warning(rbd) is None


def test_an_old_model_without_a_saved_scale_keeps_its_derived_drawing():
    rbd = load_rbd(str(GOLD / "TwoBlockRedundancy" / "input.rbd"))
    rbd.view_transform = None
    # Off the grid, so it is converted (on it, the model stays as it is).
    for section in ("BLOCK_DATA", "NODE_DATA"):
        for row in rbd.sections[section].rows:
            row["xPos"] = str(float(row["xPos"]) + 0.5)
    derived = vt._derive_dynamic(rbd)
    before = _scene(rbd, derived)
    assert vt.ensure(rbd) == vt.fixed()
    k = max(derived.scale, vt.FIXED_SCALE) / derived.scale
    _assert_same_arrangement(before, _scene(rbd, vt.fixed()), k=k)


def test_routing_points_and_notes_scale_with_the_drawing():
    """Both are stored in canvas pixels, so they grow with the drawing."""
    rbd = load_rbd(str(GOLD / "TwoBlockRedundancy" / "input.rbd"))
    rbd.view_transform = {"scale": 36.0, "origin_x": 0.0, "flip_base": 90.0,
                          "dx_min": 1.25, "dy_min": 1.25}
    rbd.link_grips = [{"id": 1, "link": 1, "x": 121.0, "y": 47.0}]
    rbd.annotations = [{"id": 1, "kind": "text", "text": "n",
                        "x": 301.0, "y": 61.0, "w": 80, "h": 20}]
    vt.ensure(rbd)
    assert (rbd.link_grips[0]["x"], rbd.link_grips[0]["y"]) == (242.0, 94.0)
    note = rbd.annotations[0]
    assert (note["x"], note["y"], note["w"], note["h"]) == (602.0, 122.0, 80, 20)


def test_a_routing_point_lined_up_with_an_element_stays_lined_up():
    rbd = load_rbd(str(GOLD / "TwoBlockRedundancy" / "input.rbd"))
    saved = {"scale": 100.0, "origin_x": 0.3, "flip_base": 91.0,
             "dx_min": 1.25, "dy_min": 1.25}
    rbd.view_transform = dict(saved)
    row = next(r for r in rbd.sections["BLOCK_DATA"].rows
               if str(r.get("ID")) != "0")
    old = vt.ViewTransform.from_dict(saved)
    bx, by = old.to_scene(float(row["xPos"]), float(row["yPos"]))
    parent = int(float(row.get("ParentId", 0) or 0))
    rbd.link_grips = [{"id": 1, "link": 1, "parent": parent,
                       "x": bx, "y": by + 200.0}]
    vt.ensure(rbd)
    nx, _ny = vt.fixed().to_scene(float(row["xPos"]), float(row["yPos"]))
    assert rbd.link_grips[0]["x"] == pytest.approx(nx, abs=0.01)


def test_conversion_happens_once():
    rbd = load_rbd(str(GOLD / "TwoBlockRedundancy" / "input.rbd"))
    vt.ensure(rbd)
    first = _scene(rbd, vt.fixed())
    vt.ensure(rbd)
    assert _scene(rbd, vt.fixed()) == first


def test_auto_layout_keeps_a_fixed_grid_model_fixed():
    rbd = _chain()
    vt.mark_fixed_grid(rbd)
    assert vt.refreeze_after_layout(rbd, spacing=2.0) == vt.fixed()


def test_a_new_model_starts_on_the_fixed_grid():
    from raptor.core.edit.new_model import build_new_model
    rbd = build_new_model()
    assert is_migrated(rbd)
    assert vt.ensure(rbd) == vt.fixed()


def test_a_saved_fixed_grid_model_reopens_on_the_fixed_grid(tmp_path):
    from raptor.core.fileio.model_file import load_model_file
    from raptor.core.fileio.rbds import save_rbds
    rbd = _chain()
    migrate_rbd(rbd, relayout=True)
    path = tmp_path / "fixed.rbds"
    save_rbds(rbd, str(path))
    again = load_model_file(path)
    assert is_migrated(again)
    assert vt.ensure(again) == vt.fixed()


def test_relayout_starts_from_the_saved_scale():
    """Notes placed by coordinate move relative to the scale the model was
    drawn at, so a re-layout must read the saved transform."""
    from unittest import mock
    rbd = _chain()
    saved = {"scale": 30.0, "origin_x": 0.0, "flip_base": 50.0,
             "dx_min": 1.25, "dy_min": 1.25}
    rbd.view_transform = dict(saved)
    with mock.patch("raptor.api.annotations.follow_layout") as follow:
        migrate_rbd(rbd, relayout=True)
    assert follow.call_args.args[1] == saved
    assert vt.ensure(rbd) == vt.fixed()


def test_migration_keeps_the_arrangement_by_default():
    rbd = load_rbd(str(GOLD / "TwoBlockRedundancy" / "input.rbd"))
    saved = {"scale": 90.0, "origin_x": 1.25, "flip_base": 91.25,
             "dx_min": 1.25, "dy_min": 1.25}
    rbd.view_transform = dict(saved)
    rbd.link_grips = [{"id": 1, "link": 1, "x": 120.0, "y": 45.0}]
    before = _scene(rbd, vt.ViewTransform.from_dict(saved))
    counts = migrate_rbd(rbd)
    assert counts["elements"] > 0
    assert is_migrated(rbd)
    assert rbd.link_grips              # kept: the arrangement did not change
    _assert_same_arrangement(before, _scene(rbd, vt.fixed()))


def test_block_label_envelope_is_160_pixels():
    from raptor.gui.ui.diagram_item_core import BLOCK_MAX_W
    assert BLOCK_MAX_W == 160


def test_relayout_puts_positions_on_the_storage_grid():
    rbd = _chain()
    migrate_rbd(rbd, relayout=True)
    rows = [r for r in rbd.sections["BLOCK_DATA"].rows
            if str(r.get("ID")) != "0"]
    for row in rows:
        for key in ("xPos", "yPos"):
            value = float(row[key])
            assert value / vt.FIXED_GRID == pytest.approx(
                round(value / vt.FIXED_GRID), abs=1e-6)


def test_relayout_is_idempotent():
    rbd = _chain()
    migrate_rbd(rbd, relayout=True)
    first = [(str(r["ID"]), r["xPos"], r["yPos"])
             for r in rbd.sections["BLOCK_DATA"].rows]
    assert migrate_rbd(rbd, relayout=True)["elements"] == 0   # marker
    second = [(str(r["ID"]), r["xPos"], r["yPos"])
              for r in rbd.sections["BLOCK_DATA"].rows]
    assert second == first
    assert is_migrated(rbd)
    migrate_rbd(rbd, relayout=True, force=True)
    assert [(str(r["ID"]), r["xPos"], r["yPos"])
            for r in rbd.sections["BLOCK_DATA"].rows] == first


def test_the_migration_tool_keeps_saved_results(tmp_path):
    import importlib.util
    from raptor.core.fileio.rbds import (
        read_saved_results, render_for_save, with_results,
    )
    spec = importlib.util.spec_from_file_location(
        "migrate_fixed_grid", ROOT / "tools" / "migrate_fixed_grid.py")
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    rbd = _chain()
    path = tmp_path / "with_results.rbds"
    path.write_text(with_results(render_for_save(rbd),
                                 {"run-1": "result text"},
                                 save_results=True), encoding="utf-8")
    assert tool.main([str(path), "--write"]) == 0
    assert read_saved_results(str(path))[1] == {"run-1": "result text"}
    from raptor.core.fileio.model_file import load_model_file
    assert is_migrated(load_model_file(path))


def test_relayout_marks_the_file_and_drops_the_old_transform():
    rbd = _chain()
    rbd.view_transform = {"scale": 12.0, "origin_x": 2.0,
                          "flip_base": 90.0, "dx_min": 1.0, "dy_min": 1.0}
    migrate_rbd(rbd, relayout=True)
    assert rbd.rbds_extra[MIGRATION_KEY] == MIGRATION_VALUE
    assert rbd.view_transform in (None, vt.fixed().as_dict())


def test_a_model_on_the_grid_keeps_its_positions_through_a_rbd(tmp_path):
    """A .rbd has no fixed-grid mark: reading one back moved every element
    by the empty margin at its left and top (#815)."""
    from raptor.core.fileio.builder import save as save_rbd
    from raptor.core.fileio.rbds import load_rbds
    rbd = load_rbds("new_docs/models/WindFarm9.rbds")
    vt.ensure(rbd)
    before = vt.collect_positions(rbd)
    save_rbd(rbd, str(tmp_path / "w.rbd"))
    back = load_rbd(str(tmp_path / "w.rbd"))
    vt.ensure(back)
    assert vt.collect_positions(back) == before
