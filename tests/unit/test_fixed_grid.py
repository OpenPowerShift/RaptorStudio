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
    return build.build_from_spec({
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


def test_every_model_uses_the_fixed_transform():
    rbd = load_rbd(str(GOLD / "TwoBlockRedundancy" / "input.rbd"))
    t = vt.ensure(rbd)
    assert t.scale == vt.FIXED_SCALE
    assert (t.origin_x, t.flip_base) == (0.0, vt.FIXED_FLIP_BASE)
    assert (t.dx_min, t.dy_min) == (vt.FIXED_GRID, vt.FIXED_GRID)
    # A saved stale transform is ignored.
    rbd.view_transform = {"scale": 3.5, "origin_x": 1.25,
                          "flip_base": 9.0, "dx_min": 2.0, "dy_min": 4.0}
    assert vt.ensure(rbd).scale == vt.FIXED_SCALE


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


def test_saving_a_migrated_model_keeps_its_saved_results(tmp_path):
    from raptor.core.fileio.rbds import (
        read_saved_results, render_for_save, save_rbds, with_results,
    )
    rbd = _chain()
    path = tmp_path / "with_results.rbds"
    text = with_results(render_for_save(rbd), {"run-1": "result text"},
                        save_results=True)
    path.write_text(text, encoding="utf-8")
    assert read_saved_results(str(path))[1]
    save_rbds(rbd, str(path))
    assert read_saved_results(str(path))[1] == {"run-1": "result text"}


def test_migration_marks_the_file_and_drops_the_old_transform():
    rbd = _chain()
    rbd.view_transform = {"scale": 12.0, "origin_x": 2.0,
                          "flip_base": 90.0, "dx_min": 1.0, "dy_min": 1.0}
    migrate_rbd(rbd)
    assert rbd.rbds_extra[MIGRATION_KEY] == MIGRATION_VALUE
    assert rbd.view_transform is None
