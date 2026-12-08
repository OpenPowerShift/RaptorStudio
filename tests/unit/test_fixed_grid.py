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


def test_an_unmigrated_model_keeps_its_saved_scale():
    """Drawing an old model at 72 px/unit put its blocks on top of each
    other, and Save then lost the scale its migration needs."""
    rbd = load_rbd(str(GOLD / "TwoBlockRedundancy" / "input.rbd"))
    saved = {"scale": 30.0, "origin_x": 1.25, "flip_base": 91.25,
             "dx_min": 1.25, "dy_min": 1.25}
    rbd.view_transform = dict(saved)
    assert vt.ensure(rbd) == vt.ViewTransform.from_dict(saved)
    assert rbd.view_transform == saved
    assert not is_migrated(rbd)


def test_an_unmigrated_model_without_a_saved_scale_derives_one():
    rbd = load_rbd(str(GOLD / "TwoBlockRedundancy" / "input.rbd"))
    rbd.view_transform = None
    t = vt.ensure(rbd)
    assert t == vt._derive_dynamic(rbd)
    assert rbd.view_transform == t.as_dict()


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
    migrate_rbd(rbd)
    path = tmp_path / "fixed.rbds"
    save_rbds(rbd, str(path))
    again = load_model_file(path)
    assert is_migrated(again)
    assert vt.ensure(again) == vt.fixed()


def test_migration_starts_from_the_saved_scale():
    """Notes placed by coordinate move relative to the scale the model was
    drawn at, so the migration must read the saved transform."""
    from unittest import mock
    rbd = _chain()
    saved = {"scale": 30.0, "origin_x": 0.0, "flip_base": 50.0,
             "dx_min": 1.25, "dy_min": 1.25}
    rbd.view_transform = dict(saved)
    vt.ensure(rbd)                       # opening the model keeps it
    with mock.patch("raptor.api.annotations.follow_layout") as follow:
        migrate_rbd(rbd)
    assert follow.call_args.args[1] == saved
    assert vt.ensure(rbd) == vt.fixed()


def test_block_label_envelope_is_160_pixels():
    from raptor.gui.ui.diagram_item_core import BLOCK_MAX_W
    assert BLOCK_MAX_W == 160


def test_migration_puts_positions_on_the_storage_grid():
    rbd = _chain()
    migrate_rbd(rbd)
    rows = [r for r in rbd.sections["BLOCK_DATA"].rows
            if str(r.get("ID")) != "0"]
    for row in rows:
        for key in ("xPos", "yPos"):
            value = float(row[key])
            assert value / vt.FIXED_GRID == pytest.approx(
                round(value / vt.FIXED_GRID), abs=1e-6)


def test_migration_is_idempotent():
    rbd = _chain()
    migrate_rbd(rbd)
    first = [(str(r["ID"]), r["xPos"], r["yPos"])
             for r in rbd.sections["BLOCK_DATA"].rows]
    assert migrate_rbd(rbd)["elements"] == 0     # marker: leave it alone
    second = [(str(r["ID"]), r["xPos"], r["yPos"])
              for r in rbd.sections["BLOCK_DATA"].rows]
    assert second == first
    assert is_migrated(rbd)
    migrate_rbd(rbd, force=True)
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


def test_migration_marks_the_file_and_drops_the_old_transform():
    rbd = _chain()
    rbd.view_transform = {"scale": 12.0, "origin_x": 2.0,
                          "flip_base": 90.0, "dx_min": 1.0, "dy_min": 1.0}
    migrate_rbd(rbd)
    assert rbd.rbds_extra[MIGRATION_KEY] == MIGRATION_VALUE
    assert rbd.view_transform is None
