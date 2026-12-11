"""Applying run options must not re-lay the model out (#4 item 5).

`configure_system` saves through the workspace and `save_rbds` runs the
legacy layout gate on every save, so `raptor run -n 1` moved every block of
a crammed, off-grid model (minutes on a large one) and dropped its frozen
view transform, only to apply a run count.
"""
from __future__ import annotations

import os
from argparse import Namespace

import pytest

from raptor.api import build
from raptor.api.workspace import Workspace
from raptor.cli.runopts import apply_run_options
from raptor.core.fileio.legacy_layout import (
    needs_legacy_normalization, no_layout_on_save,
)
from raptor.core.fileio.rbds import load_rbds, render_rbds

SPEC = {
    "blocks": [{"id": i, "name": f"B{i}", "x": 0.5 * i + 0.17,
                "y": 90 + 0.3 * (i % 3) + 0.07, "fail_dist": 13,
                "fail_params": [100, 0, 0], "repair_dist": 19,
                "repair_params": [5, 0, 0]} for i in range(1, 9)],
    "nodes": [{"id": 1, "type": "start", "name": "S", "x": 0.1, "y": 90.1},
              {"id": 2, "type": "end", "name": "E", "x": 9.3, "y": 90.1}],
    "links": ([{"from": "S", "to": "B1"}]
              + [{"from": f"B{i}", "to": f"B{i + 1}"} for i in range(1, 8)]
              + [{"from": "B8", "to": "E"}]),
}


def _positions(rbd):
    return {r["ID"]: (r["xPos"], r["yPos"])
            for r in rbd.sections["BLOCK_DATA"].rows if r["ID"] != "0"}


def _crammed_workspace(tmp_path):
    rbd = build.build_from_spec(SPEC, auto_layout=False)
    rbd.view_transform = {}
    path = os.path.join(tmp_path, "m.rbds")
    with open(path, "w", encoding="utf-8") as f:
        f.write(render_rbds(rbd))
    assert needs_legacy_normalization(load_rbds(path))     # the premise
    ws = Workspace(os.path.join(tmp_path, "ws"))
    return ws, ws.open_model(path)["model_id"]


def test_applying_run_options_leaves_the_positions_alone(tmp_path):
    ws, mid = _crammed_workspace(str(tmp_path))
    before = _positions(ws.get(mid).rbd)
    applied = apply_run_options(ws, mid, Namespace(runs=3))
    assert applied["num_runs"] == 3
    assert _positions(ws.get(mid).rbd) == before


def test_the_run_options_themselves_still_apply(tmp_path):
    ws, mid = _crammed_workspace(str(tmp_path))
    apply_run_options(ws, mid, Namespace(runs=7, length=500.0))
    row = ws.get(mid).rbd.sections["SYSTEM_DATA"].rows[0]
    assert float(row["NumRuns"]) == 7


def test_run_options_keep_experiment_only_settings(tmp_path):
    """#521: `raptor run -n 3` reset recording, seed, importance and
    streams because it rebuilt the experiment from the SYSTEM_DATA row."""
    from raptor.core import run_experiment
    ws, mid = _crammed_workspace(str(tmp_path))
    rbd = ws.get(mid).rbd
    row = rbd.sections["SYSTEM_DATA"].rows[0]
    custom = run_experiment.normalise({
        **run_experiment.from_system_row(row),
        "importance": "both", "seed_mode": "number", "seed": 4242,
        "streams": "separate",
        "recording": {"event_log": False, "ao_plot": True,
                      "ao_interval": 500.0},
    })
    rbd.experiment = custom

    apply_run_options(ws, mid, Namespace(runs=3, length=500.0))

    after = ws.get(mid).rbd.experiment
    assert after["trials"] == 3
    assert after["term_condition"] == 500.0
    assert after["importance"] == "both"
    assert (after["seed_mode"], after["seed"]) == ("number", 4242)
    assert after["streams"] == "separate"
    assert after["recording"]["event_log"] is False
    assert after["recording"]["ao_plot"] is True
    assert after["recording"]["ao_interval"] == 500.0


def test_analysis_option_accepts_the_same_spellings_as_a_model(tmp_path):
    """Issue #73: one owner of the analysis names, so the CLI accepts
    exactly what `build_model` and a `.rbds` read accept."""
    ws, mid = _crammed_workspace(str(tmp_path))
    apply_run_options(ws, mid, Namespace(analysis="Capacity,WeakLink"))
    assert ws.get(mid).rbd.experiment["analyses"] == ["weak", "capacity"]


def test_analysis_option_reports_an_unknown_name(tmp_path):
    from raptor.cli.exitcodes import CliError

    ws, mid = _crammed_workspace(str(tmp_path))
    with pytest.raises(CliError, match="unknown analysis"):
        apply_run_options(ws, mid, Namespace(analysis="capacity,foo"))


def test_a_deliberate_save_leaves_a_crammed_layout_alone_too(tmp_path):
    """Saving never re-lays out (#4 item 15): only Auto Layout moves things."""
    ws, mid = _crammed_workspace(str(tmp_path))
    before = _positions(ws.get(mid).rbd)
    build.configure_system(ws, mid, num_runs=2)
    with no_layout_on_save():
        build.configure_system(ws, mid, num_runs=3)
    assert _positions(ws.get(mid).rbd) == before


def test_only_an_explicit_auto_layout_moves_it(tmp_path):
    from raptor.mcp.tools_model import _apply_layout_positions
    ws, mid = _crammed_workspace(str(tmp_path))
    before = _positions(ws.get(mid).rbd)
    assert _apply_layout_positions(ws.get(mid).rbd, None) > 0
    assert _positions(ws.get(mid).rbd) != before
