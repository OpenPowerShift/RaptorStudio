"""Auto layout keeps every level inside Raptor 7's canvas.

Raptor's canvas is 120 x 80 display units, 150 x 100 in the file's stored
units (IDisplay.mod GridObj; IFileFx.mod stores display x 1.25). OpenFile
does not clamp, so an element laid out beyond it opens off the grid. A
60-block series used to reach x = 153.75 and a 12-branch parallel y =
106.25.
"""
from __future__ import annotations

import itertools

import pytest

from raptor.core.fileio.legacy_layout import (
    X_MAX, Y_MAX, Y_MIN, FIRST_X, ROW_CENTRE, _level_zoom,
    layout_container_positions)


def _series(n):
    ks = [("node", "in")] + [("block", i) for i in range(n)] + [("node", "out")]
    return ks, list(itertools.pairwise(ks)), [ks[0]]


def _parallel(n):
    ks = [("node", "in"), ("node", "out")] + [("block", i) for i in range(n)]
    edges = ([(("node", "in"), ("block", i)) for i in range(n)]
             + [(("block", i), ("node", "out")) for i in range(n)])
    return ks, edges, [ks[0]]


def _inside(pos):
    return all(FIRST_X <= x <= X_MAX and Y_MIN <= y <= Y_MAX
               for x, y in pos.values())


@pytest.mark.parametrize("shape,n", [
    (_series, 20), (_series, 60), (_series, 100), (_series, 300),
    (_parallel, 7), (_parallel, 12), (_parallel, 24), (_parallel, 48),
])
def test_layout_stays_inside_raptors_canvas(shape, n):
    ks, edges, entries = shape(n)
    report: dict = {}
    pos = layout_container_positions(ks, edges, entries, report=report)
    assert _inside(pos), pos
    assert len(set(pos.values())) == len(pos), "two elements stacked"
    assert "outside_world" not in report


def test_a_small_parallel_lays_out_as_before():
    # Up to 6 rows fit around the usual centre line, which does not move.
    pos = layout_container_positions(*_parallel(6))
    assert pos[("node", "in")][1] == ROW_CENTRE
    assert sorted({y for _x, y in pos.values()}) == [
        86.25, 88.75, 91.25, 92.5, 93.75, 96.25, 98.75]


def test_a_parallel_group_keeps_one_column_while_the_canvas_has_room():
    # Split into chunks, half the branches stood behind the other half and
    # their links ran through them (#854).
    pos = layout_container_positions(*_parallel(24))
    assert len({pos[("block", i)][0] for i in range(24)}) == 1


def test_a_group_too_long_for_the_canvas_is_folded_with_interleaved_rows():
    pos = layout_container_positions(*_parallel(48))
    blocks = [pos[("block", i)] for i in range(48)]
    assert len({x for x, _y in blocks}) == 2
    assert pos[("node", "out")][0] > max(x for x, _y in blocks)
    # Every link of the far column passes between two of the near one's.
    assert len({y for _x, y in blocks}) == 48


def test_a_long_series_wraps_back_and_forth():
    pos = layout_container_positions(*_series(100))
    # The first band runs left to right, the second right to left, so the
    # link between them is short.
    last_of_band0 = max((p for p in pos.values() if p[1] == ROW_CENTRE),
                        key=lambda p: p[0])
    band1 = [p for p in pos.values() if p[1] < ROW_CENTRE]
    first_of_band1 = max(band1, key=lambda p: p[0])
    assert abs(first_of_band1[0] - last_of_band0[0]) <= 2.5


def test_a_level_too_big_for_the_canvas_is_reported():
    report: dict = {}
    layout_container_positions(*_series(3000), report=report)
    assert report.get("outside_world") == 1


def test_the_saved_zoom_shows_every_row():
    # The view is pinned at the canvas top-left (display 0/80) and shows
    # 12.85/20 of the zoom vertically, as Raptor's SetView does.
    pos = layout_container_positions(*_parallel(12))
    zoom = _level_zoom(list(pos.values()))
    lowest_display_y = min(y for _x, y in pos.values()) / 1.25
    assert 80.0 - zoom * 12.85 / 20.0 <= lowest_display_y


def test_a_hierarchy_level_stays_inside_the_canvas(tmp_path):
    from raptor.api.build import build_from_spec, collapse_selection
    from raptor.api.workspace import Workspace
    from raptor.core.fileio.legacy_layout import normalize_legacy_layout
    from raptor.core.fileio.view_transform import collect_levels

    n = 60
    spec = {
        "blocks": [{"name": f"B{i}", "fail_dist": 4, "fail_params": [1000, 0],
                    "repair_dist": 7, "repair_params": [8, 2]}
                   for i in range(n)],
        "nodes": [{"name": "Start", "type": "start"},
                  {"name": "End", "type": "end"}],
        "links": ([{"from": "Start", "to": "B0"}]
                  + [{"from": f"B{i}", "to": f"B{i + 1}"} for i in range(n - 1)]
                  + [{"from": f"B{n - 1}", "to": "End"}]),
        "system": {"term_condition": 8760, "num_runs": 1},
    }
    ws = Workspace(tmp_path)
    mid = ws.register_model(build_from_spec(spec), name="h")["model_id"]
    collapse_selection(ws, mid, [f"B{i}" for i in range(n)], "H")
    rbd = ws.get(mid).rbd
    normalize_legacy_layout(rbd, force=True)
    levels = collect_levels(rbd)
    assert len(levels) == 2
    for xs, ys in levels.values():
        assert all(FIRST_X <= x <= X_MAX for x in xs)
        assert all(Y_MIN <= y <= Y_MAX for y in ys)


def test_large_wrapped_layout_keeps_bands_clear_and_separated():
    """An 80-block flow wrapped into 8-column bands: every position is
    distinct and inside the canvas, adjacent bands do not overlap, and the
    band-to-band links are recognised as hand-overs from geometry alone."""
    from raptor.core.fileio.band_handover import handover_sides
    ks, edges, entries = _series(80)
    report: dict = {}
    pos = layout_container_positions(
        ks, edges, entries, report=report, direction="LR", max_columns=8)
    assert _inside(pos) and "outside_world" not in report
    assert len(set(pos.values())) == len(pos)
    block_ys = sorted({pos[("block", i)][1] for i in range(80)}, reverse=True)
    assert len(block_ys) == 10
    from raptor.core.fileio.legacy_layout import ROW_PITCH
    assert all(block_ys[i] - block_ys[i + 1] >= ROW_PITCH - 1e-9
               for i in range(len(block_ys) - 1))
    # Eight blocks per band, with no overlap between adjacent bands' rows.
    counts = [sum(1 for i in range(80) if pos[("block", i)][1] == y)
              for y in block_ys]
    assert counts == [8] * 10
    handovers = [i for i in range(79)
                 if handover_sides(pos[("block", i)],
                                   pos[("block", i + 1)], "LR") is not None]
    assert handovers == [7, 15, 23, 31, 39, 47, 55, 63, 71]


def test_explicit_max_columns_many_narrow_bands_reports_outside_world():
    """85 one-column bands still lay out uniquely; past the 150x100
    canvas the report says outside_world (the GUI canvas is unbounded)."""
    ks, edges, entries = _series(85)
    report: dict = {}
    pos = layout_container_positions(
        ks, edges, entries, report=report, direction="LR", max_columns=1)
    assert len(set(pos.values())) == len(pos)
    assert report.get("outside_world") == 1
    # A smaller count stays inside the canvas with the same parameters.
    report2: dict = {}
    ks2, edges2, entries2 = _series(40)
    pos2 = layout_container_positions(
        ks2, edges2, entries2, pins={ks2[-1]}, report=report2,
        direction="LR", max_columns=1)
    assert _inside(pos2) and "outside_world" not in report2
