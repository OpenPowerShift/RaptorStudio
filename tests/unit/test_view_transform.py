"""The fixed model-to-canvas transform, with no Qt."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

from raptor.core.fileio import view_transform as vt
from raptor.core.fileio.rbd import load_rbd

GOLD = Path(__file__).resolve().parents[1] / "golden"


def _rbd(points, extra_sections=None):
    rows = [{"ID": str(i + 1), "xPos": str(x), "yPos": str(y)}
            for i, (x, y) in enumerate(points)]
    secs = {"BLOCK_DATA": SimpleNamespace(rows=rows)}
    secs.update(extra_sections or {})
    return SimpleNamespace(sections=secs, view_transform=None)


def test_module_needs_no_qt():
    code = ("import sys, raptor.core.fileio.view_transform;"
            "sys.exit(any(m.startswith('PySide') for m in sys.modules))")
    assert subprocess.run([sys.executable, "-c", code]).returncode == 0


def test_every_model_uses_the_one_fixed_scale():
    assert vt.derive(_rbd([(0, 0), (10, 10)])).scale == vt.FIXED_SCALE
    assert vt.derive(_rbd([(0, 0), (2, 0)])).scale == vt.FIXED_SCALE
    assert vt.derive(_rbd([])).scale == vt.FIXED_SCALE


def test_the_grid_is_the_storage_grid():
    t = vt.derive(_rbd([(0, 0), (10, 5)]))
    assert (t.dx_min, t.dy_min) == (vt.FIXED_GRID, vt.FIXED_GRID)


def test_a_frozen_transform_is_ignored():
    """A stale per-model scale from an old file must not survive."""
    r = _rbd([(0, 0), (10, 10)])
    r.view_transform = {"scale": 3.5, "origin_x": 1.25, "flip_base": 9.0,
                        "dx_min": 2.0, "dy_min": 4.0}
    assert vt.ensure(r).scale == vt.FIXED_SCALE
    assert vt.ensure(r) == vt.derive(r)


def test_moving_an_element_does_not_change_the_transform():
    r = _rbd([(0, 0), (10, 5)])
    first = vt.ensure(r)
    r.sections["BLOCK_DATA"].rows[0]["xPos"] = "3"
    assert vt.ensure(r) == first


def test_an_empty_model_still_has_a_usable_transform():
    t = vt.derive(_rbd([]))
    assert t.scale == vt.FIXED_SCALE and t.origin_x == 0.0


def test_the_template_row_does_not_position_anything():
    r = _rbd([(500, 500), (0, 0), (2, 0)])
    r.sections["BLOCK_DATA"].rows[0]["ID"] = "0"
    assert vt.derive(r).origin_x == 0.0


def test_the_api_and_the_gui_derive_the_same_transform():
    """They used to be two hand-synchronised copies, and had drifted."""
    from raptor.api.annotations import derive_view_transform
    for p in sorted(GOLD.glob("*/input.rbd"))[:15]:
        r = load_rbd(str(p))
        assert derive_view_transform(r) == vt.derive(r).as_dict(), p.parent.name


def test_auto_layout_puts_neighbouring_node_columns_a_grid_step_apart():
    """Start -> split node -> two blocks -> join -> End: Start and the split
    are both nodes, so they are NODE_PITCH apart; node-to-block columns
    keep the full LAYER_PITCH."""
    from raptor.core.fileio.legacy_layout import (
        LAYER_PITCH, NODE_PITCH, layout_container_positions)
    S, sp, a, b, j, E = (("node", 1), ("node", 2), ("block", 1),
                         ("block", 2), ("node", 3), ("node", 4))
    edges = [(S, sp), (sp, a), (sp, b), (a, j), (b, j), (j, E)]
    pos = layout_container_positions([S, sp, a, b, j, E], edges, [S],
                                     pins={E})
    assert pos[sp][0] - pos[S][0] == NODE_PITCH
    assert pos[a][0] - pos[sp][0] == LAYER_PITCH
    assert pos[E][0] - pos[j][0] == NODE_PITCH
