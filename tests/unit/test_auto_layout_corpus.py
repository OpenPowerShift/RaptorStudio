"""Auto Layout on every model of the repository, and on larger made-up ones.

Each level is laid out in all four directions and drawn in all three link
styles, and its faults are counted from the finished drawing
(`layout_drawings.measure`). A model of the repository has none: no link
through an element or through a parallel group it has no part in, no two
links on one line, no elements on top of each other. The crossings, and what
is left in the made-up models, may not go above what
`tests/data/auto_layout_quality.json` records; `tools/auto_layout_quality.py
--write` records a new result once you have looked at it.
"""
from __future__ import annotations

import json
from collections import Counter

import pytest

from tests.unit.layout_drawings import (
    DIRECTIONS, GENERATED, QUALITY, ROOT, cuts, drawings, generated, measure,
    models, parallel_groups, shared_length,
)

RECORDED = json.loads(QUALITY.read_text())
MODELS = models()
FAULTS = ("through", "shared", "overlap", "group")


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.mark.gui
@pytest.mark.parametrize("name", [*GENERATED, *MODELS])
def test_no_drawing_is_worse_than_recorded(qapp, name):
    worse = []
    for key, counts in drawings(name):
        allowed = RECORDED.get(key, {})
        for what, n in counts.items():
            # Fonts change a block's width a little, and with it a crossing
            # or two of a tangled drawing; a fault is a fault everywhere.
            spare = allowed.get(what, 0) // 10 if what == "cross" else 0
            if n > allowed.get(what, 0) + spare:
                worse.append(f"{key}: {what} {allowed.get(what, 0)} -> {n}")
    assert not worse, "\n".join(worse)


def test_the_models_of_the_repository_are_recorded_without_faults():
    """The record is not a way to accept a fault in a real model."""
    for key, counts in RECORDED.items():
        name = key.rsplit(":", 3)[0]
        assert name in GENERATED or name in MODELS, f"{name} is gone: record again"
        if name in MODELS:
            assert not set(counts) & set(FAULTS), key


@pytest.mark.gui
@pytest.mark.parametrize("name", ["new_docs/models/Hospital4AB.rbds", "Bypass60",
                                  "Network6x5"])
def test_the_same_model_always_gets_the_same_layout(qapp, name):
    """Also when it has just been laid out another way."""
    from raptor.core.fileio.model_file import load_model_file
    from raptor.gui.ui.diagram import DiagramView

    def places(view):
        return {(kind, k): (i.scenePos().x(), i.scenePos().y())
                for kind, items in (("block", view._block_items),
                                    ("node", view._node_items),
                                    ("hier", view._hier_items))
                for k, i in items.items()}

    def fresh():
        view = DiagramView()
        view.load_rbd(generated(name) if name in GENERATED
                      else load_model_file(ROOT / name))
        return view
    first, second = fresh(), fresh()
    first.auto_layout(direction="LR")
    for direction in (*DIRECTIONS[1:], "LR"):
        second.auto_layout(direction=direction)
    assert places(first) == places(second)


@pytest.mark.gui
def test_undo_and_a_second_run_leave_no_faults(qapp):
    from raptor.gui.ui.diagram import DiagramView
    view = DiagramView()
    view.set_lod_enabled(False)
    view.load_rbd(generated("SeriesParallel25"))
    view.auto_layout(direction="LR")
    once = measure(view)
    view.auto_layout(direction="LR")
    assert measure(view) == once == Counter()


# The measuring itself: a check that sees nothing would pass everything.

def test_a_segment_through_a_box_is_seen_at_any_angle():
    box = (10.0, 10.0, 50.0, 30.0)
    assert cuts(((0, 20), (60, 20)), box)
    assert cuts(((0, 0), (60, 40)), box)
    assert cuts(((20, 0), (20, 40)), box)
    assert not cuts(((0, 5), (60, 5)), box)
    assert not cuts(((0, 11), (60, 11)), box), "grazes the outline"
    assert not cuts(((0, 20), (9, 20)), box)


def test_a_shared_line_is_measured_along_its_length():
    assert shared_length(((0, 0), (100, 0)), ((40, 0), (200, 0))) == 60
    assert shared_length(((0, 0), (100, 0)), ((40, 5), (200, 5))) == 0
    assert shared_length(((0, 0), (100, 0)), ((50, -50), (50, 50))) == 0


def test_parallel_groups_are_found():
    #   0 -> 1 -> {2, 3} -> 4 -> 5, and 0 -> 6 -> 5 beside it
    links = [(0, 1), (1, 2), (1, 3), (2, 4), (3, 4), (4, 5), (0, 6), (6, 5)]
    assert sorted((s, m, sorted(k)) for s, m, k in parallel_groups(7, links)) == [
        (0, 5, [1, 2, 3, 4, 6]), (1, 4, [2, 3])]


@pytest.mark.gui
def test_faults_in_a_drawing_are_counted(qapp):
    """Put elements in the way by hand and see them counted."""
    from raptor.core.fileio.model_file import load_model_file
    from raptor.gui.ui.diagram import DiagramView
    view = DiagramView()
    view.set_lod_enabled(False)
    view.load_rbd(load_model_file(ROOT / "new_docs/models/Hospital4.rbds"))
    view.auto_layout(direction="LR")
    assert not measure(view)
    blocks = list(view._block_items.values())
    # Drawn where they were, with one block now standing on another.
    view._placing = True
    blocks[0].setPos(blocks[1].pos())
    view._placing = False
    found = measure(view)
    assert found["overlap"] == 1
    link = next(li for li in view._links if li._from not in blocks[:3]
                and li._to not in blocks[:3])
    view._placing = True
    blocks[2].setPos(link._drawn_points()[0][0], link._drawn_points()[0][1] - 23)
    view._placing = False
    assert measure(view)["through"] >= 1
