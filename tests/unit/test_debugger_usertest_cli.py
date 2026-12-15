"""CLI stepping regressions from the advanced debugger user pass."""
from __future__ import annotations

import copy
from pathlib import Path

import pytest

from raptor.api import stepping
from raptor.core.fileio.rbd import load_rbd

MODEL = Path("tests/golden/TwoBlockRedundancy/input.rbd")


def test_cli_expression_runs_context_and_cross_run_edge():
    rbd = load_rbd(str(MODEL))
    # `runs` is the configured trial count (20), not --run (1).
    recs = list(stepping.trace(
        rbd, break_on="time > 0.4 and runs == 20", events=200))
    assert recs and not recs[-1].get("done")
    assert recs[-1]["time"] > 0.4
    # --run 2 seeds `run == 2` false in run 1, so jumping gives a real edge.
    recs2 = list(stepping.trace(
        load_rbd(str(MODEL)), run=2, break_on="run == 2", events=50))
    assert recs2 and not recs2[-1].get("done")
    assert recs2[-1]["run"] == 2


def test_cli_break_heuristic_handles_punctuated_names_and_expressions():
    rbd = load_rbd(str(MODEL))
    recs = list(stepping.trace(
        rbd, break_on="not False", granularity="change", events=5))
    assert recs and recs[0]["step"] == 1
    recs_true = list(stepping.trace(
        load_rbd(str(MODEL)), break_on="True", events=5))
    assert recs_true and recs_true[0]["step"] == 1
    with pytest.raises(stepping.StepError) as exc:
        list(stepping.trace(load_rbd(str(MODEL)), break_on="time + 1"))
    assert "Line 1, column 1" in str(exc.value)
    with pytest.raises(stepping.StepError) as exc2:
        list(stepping.trace(load_rbd(str(MODEL)), break_on="NoSuchBlock"))
    assert "NoSuchBlock" in str(exc2.value)
    # A block whose own name contains punctuation still selects the block.
    renamed = copy.deepcopy(rbd)
    section = renamed.section("BLOCK_DATA")
    name_key = next(k for k in section.columns
                    if k.lower() in ("blockname", "name"))
    for row in section.rows:
        if row.get("ID") == "4":
            row[name_key] = "Pump(A)"
    recs_paren = list(stepping.trace(
        renamed, break_on="Pump(A)", granularity="change", events=200))
    assert recs_paren
    assert any(c["name"] == "Pump(A)" for c in recs_paren[-1]["changes"])
