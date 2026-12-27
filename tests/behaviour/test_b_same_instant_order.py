"""The order in which things due at the same instant are taken.

Each model is the smallest one that shows its rule, with fixed times. Only the
log shows the order here; where the order changes a result there is a case in
`tests/rules/cases.py` instead.
"""
from __future__ import annotations

from tests.behaviour.harness import run

FIXED = 19


def _block(name: str, life: float, repair: float, **extra: object) -> dict:
    return {"name": name, "fail_dist": FIXED, "fail_params": [life],
            "repair_dist": FIXED, "repair_params": [repair], **extra}


def _model(blocks: list[dict], k: int, *, length: float, **sections: object) -> dict:
    """The blocks side by side into node J, which needs *k*."""
    names = [b["name"] for b in blocks]
    links = [("Start", n) for n in names] + [(n, "J") for n in names] + [("J", "End")]
    return {"system": {"run_length": length, "num_runs": 1, "termination": "TimeSim"},
            "blocks": blocks,
            "nodes": [{"name": "Start", "type": 1, "n": 0, "out": 1}, {"name": "J", "type": 2, "k": k},
                      {"name": "End", "type": 3, "n": 1, "out": 0}],
            "links": [{"from": a, "to": b} for a, b in links], **sections}


def _rows(spec: dict, time: float) -> list[str]:
    """The log lines at one instant, as "name word"."""
    lines = [line.split() for line in run(spec).log]
    return [f"{w[2]} {w[3]}" for w in lines if len(w) > 3 and w[0] == f"{time:.6f}"]


def test_a_block_fails_before_a_trigger_due_at_the_same_instant() -> None:
    """Why: triggers are started after the blocks, so at the first firing the
    blocks' own events come first. A block whose life ends then has failed, and
    is not sent for the maintenance that the trigger asks for.

    Setup: one block with a life of 5, and a trigger that fires at 5.

    Expected: the failure, then the trigger, then the repair.

    Source: raptor/core/engine/triggers.py (`trigger_process`); Raptor 7
    `PullRapTrigger`, told after every block's `Run`.
    """
    trigger = {"name": "T", "init_used": 0.0, "dist": FIXED, "params": [5.0, 0.0, 0.0], "repeats": 0}
    rows = _rows(_model([_block("A", 5, 10)], 1, length=10, triggers=[trigger]), 5.0)

    assert rows[:3] == ["A Failed", "T Fired", "A Repairing"]


def test_a_freed_crew_goes_to_the_block_first_in_the_queue() -> None:
    """Why: a block that fails as the crew is freed must ask for it in its own
    turn. It must not wait to see whether one is coming.

    Setup: one crew. A holds it from 10 to 20. B and C both last 20.

    Expected: B's turn is first, so B is given the crew and C is held. The
    crew's grant is a turn of its own, so C's wait is logged before B's repair.

    Source: raptor/core/engine/block_lifecycle.py (`_obtain_repair_resource`);
    Raptor 7 `Repair`, `WAIT FOR PooledSpares[resPoolNum] TO Give`.
    """
    crew = {"num_res": 1, "resource_name": "Crew"}
    rows = _rows(_model([_block("A", 10, 10, **crew), _block("B", 20, 5, **crew), _block("C", 20, 15, **crew)],
                        1, length=24, resources=[{"name": "Crew", "num_in": 1}]), 20.0)

    assert [r for r in rows if r.split()[1] in ("RepHold", "Repairing")] == ["C RepHold", "B Repairing"]


def test_a_failure_at_a_phase_boundary_is_reported_when_the_system_is_already_down() -> None:
    """Why: a change made while a phase changes still counts as a change of the
    system, also when the phase itself changes nothing.

    Setup: J needs both blocks. B fails at 5 and stays down, so the system is
    down when A fails at 10, as the first phase ends.

    Expected: a `Red_change` line at 10, as for a failure at any other time.

    Source: raptor/core/engine/cascade_status.py (`_changed_during_phase_change`);
    Raptor 7 `SystemStateChange`, read by the next `TimeAdvance`.
    """
    phases = [{"name": n, "mission": 1, "dist": FIXED, "params": [10]} for n in ("One", "Two")]
    rows = _rows(_model([_block("A", 10, 15), _block("B", 5, 100)], 2, length=20, phases=phases), 10.0)

    assert "Red_change Red" in rows


def test_a_block_that_has_already_failed_keeps_its_place() -> None:
    """Why: once a block has failed, another block's failure cannot fail it
    again, so it must not lose its turn to a block that became ready later.

    Setup: C lasts 20 and fails with A, which also lasts 20. B fails at 10 and
    its spare arrives at 20.

    Expected: C's repair starts before B's.

    Source: raptor/core/engine/cascade_dependency.py (`_induce_dependency`);
    Raptor 7 `BackFlowDependencies`, `IF tempBlock.FailWait`.
    """
    spare = {"sp_type": "Custom", "stock": 0, "rso": 0, "eso": 1, "emer_time": 10.0, "slo": 0}
    depends = {"dep_type": "RBDBlock", "dep_num": 1, "dep_idle": 0.0, "dep_fail": 100, "dep_pm": 0.0,
               "dep_nothing": 0.0}
    rows = _rows(_model([_block("A", 20, 5), _block("B", 10, 5, **spare), _block("C", 20, 5, **depends)],
                        1, length=24), 20.0)

    assert [r for r in rows if r.endswith("Repairing")] == ["A Repairing", "C Repairing", "B Repairing"]
