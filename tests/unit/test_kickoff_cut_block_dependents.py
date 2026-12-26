"""A block that starts the run Cut idles its dependents at t=0.

Raptor 7's StartEngine (IRunsim.mod, the second `FOREACH block IN
blockGroup` after the Run TELLs) TELLs `InitTimeZeroDeps` to every block
that is down or Cut after SetToInitValues, and that method is
`BackFlowDependencies(Down)` (IObjects.mod, `RBDBlockObj.InitTimeZeroDeps`).
The Initialize pass itself runs with `simInProgress` FALSE, so without this
TELL a block depending on a block whose phase 1 is Cut stays Good for the
whole first phase. The port had the node and event copies of
`InitTimeZeroDeps` but not the block one.
"""
from __future__ import annotations

import json
from pathlib import Path

from raptor.core.engine.runner import run_simulation
from raptor.core.fileio.model_file import load_model_file


def _block(bid: int, name: str, **extra) -> dict:
    return {"id": bid, "name": name, "parent": 0,
            "fail_params": [999999999.0, 0.0, 0.0], "repair_params": [3.0, 1.5, 0.0], **extra}


def _model(path: Path) -> Path:
    """start -> Eng -> Gen -> end. Eng is Cut in phase 1 ("Gate", 1.0) and
    Active in phase 2 ("Fly", 1.0); Gen depends on Eng. Nothing can fail."""
    model = {
        "format": "raptor-studio", "version": 4,
        "system": {"red_cost": 0.0, "lost_cost": 0.0, "flow_generated": 1},
        "experiment": {"trials": 1, "termination_type": "TimeSim", "term_condition": 3.0,
                       "start_stats": 0.0, "analyses": [], "importance": "none",
                       "recording": {"event_log": True}},
        "phases": [
            {"name": "Gate", "num": 1.0, "mission": 0.0, "duration_dist": 19.0,
             "legacy": {"Param1": "1.0", "Param2": "0", "Param3": "0"}},
            {"name": "Fly", "num": 2.0, "duration_dist": 19.0,
             "legacy": {"Param1": "1.0", "Param2": "0", "Param3": "0"}},
        ],
        "elements": {
            "blocks": [
                _block(1, "Eng", uses_phasing=True, legacy={"P 001": "C: 0.000", "P 002": "A: 1.000"}),
                _block(2, "Gen", dep_type="RBDBlock", dep_num=1),
            ],
            "nodes": [{"id": 1, "name": "start", "type": 1, "parent": 0},
                      {"id": 2, "name": "end", "type": 3, "parent": 0}],
            "events": [], "hierarchies": [],
        },
        "links": [{"id": 1, "from": ["Node", 1], "to": ["Block", 1]},
                  {"id": 2, "from": ["Block", 1], "to": ["Block", 2]},
                  {"id": 3, "from": ["Block", 2], "to": ["Node", 2]}],
        "spare_pools": [], "resources": [], "triggers": [], "comments": [],
    }
    path.write_text(json.dumps(model), encoding="utf-8")
    return path


def _rows(path: Path) -> list[tuple[str, ...]]:
    lines = [line for run in run_simulation(load_model_file(str(path))) for line in run if "\t" in line]
    return [tuple(c.strip() for c in line.split("\t")[:5]) for line in lines]


def test_dependent_of_a_block_cut_in_phase_1_is_idle_from_t0(tmp_path: Path) -> None:
    rows = _rows(_model(tmp_path / "cut_start.rbds"))
    t0 = [r for r in rows if float(r[0]) == 0.0]
    assert ("0.000000", "Block", "Eng", "Cut", "Initialize") in t0
    # Gen logs its Initialize Good, then goes Idle through the dependency,
    # still at t=0 (before this fix it stayed Good until the phase change).
    gen_t0 = [r[3:] for r in t0 if r[2] == "Gen"]
    assert gen_t0 == [("Good", "InitializeStress=1.000000"), ("Idle", "Dependence")]
    # It comes back with Eng at the phase change, and nothing earlier
    # touches it.
    gen_rows = [r for r in rows if r[2] == "Gen"]
    assert gen_rows[2][:1] == ("1.000000",) and gen_rows[2][3:] == ("Good", "DependenceStress=1.000000")
