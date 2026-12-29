"""A PM that waits for both a spare and a non-mission phase (issue 853).

The spare can arrive in a mission phase. The PM is then postponed once more:
the spare goes back and the block runs on until the next non-mission phase
(`ObtainPMprereqs` in Raptor 7's `IObjects.mod`). Without a crew in the PM,
the block was left with no life at all: no PM, and no failure, for the rest
of the run. Every time is fixed and each answer is worked out by hand.
"""
from __future__ import annotations

import pytest

from tests.behaviour.harness import run
from tests.rules.cases import CREW, FIXED, NEVER, SHELF, block, crew, parallel, pm, pool, series

#: Mission 0-50, 70-120, 140-190; on the ground 50-70, 120-140, 190-210.
PHASES = {"phases": [{"name": "Fly", "mission": 1, "dist": FIXED, "params": [50.0]},
                     {"name": "Ground", "mission": 0, "dist": FIXED, "params": [20.0]}]}
BOTH = pm(55, 2, pm_spare=1, pm_mis_defer=1, pm_req_defer=1)
#: Nothing in stock, one spare every 80.
SHELF_80 = pool(0, rso=1, new_spares=1, arrive_every=80.0)
OWN_80 = {"sp_type": "Custom", "stock": 0, "rso": 1, "eso": 0, "slo": 0,
          "new_spares": 1, "arrive_every": 80.0}


def _model(source: str, life: float, length: float = 200.0, **extra) -> dict:
    if source == "pool":
        return series(block("A", life, 10, **SHELF, **BOTH, **extra), **PHASES, **SHELF_80, length=length)
    if source == "crew too":
        return series(block("A", life, 10, **SHELF, **CREW, **BOTH, **extra), **PHASES, **SHELF_80,
                      **crew(), length=length)
    return series(block("A", life, 10, **OWN_80, **BOTH, **extra), **PHASES, length=length)


def _down(outcome, name: str = "A") -> list[tuple[float, str]]:
    """When a block stops, and for what."""
    return [(e.time, e.new) for e in outcome.events
            if e.name == name and e.new in ("PM", "Repairing", "RepHold")]


SOURCES = pytest.mark.parametrize("source", ["pool", "own spares", "crew too"])


@SOURCES
def test_the_pm_starts_in_the_next_non_mission_phase(source):
    """Due at 55 with no spare. The spare comes at 80, in a mission, so the PM
    runs 120-122. Due again 55 later at 177, in a mission, with the spare of
    160 on the shelf: 190-192."""
    outcome = run(_model(source, NEVER))
    assert _down(outcome) == [(120.0, "PM"), (190.0, "PM")]


@SOURCES
def test_the_block_still_ages_after_the_pm_is_put_off(source):
    """A life of 100 ends at 100, in the mission that put the PM off, and the
    repair takes the spare: 100-110. The failure ends the PM's wait."""
    outcome = run(_model(source, 100.0, length=115.0))
    assert _down(outcome) == [(100.0, "Repairing")]


@SOURCES
def test_the_life_runs_on_through_the_wait(source):
    """120 of the 150 are used when the PM starts, and it does not renew the
    block: the other 30 end at 152, when the shelf is empty until 160."""
    outcome = run(_model(source, 150.0, length=165.0))
    assert _down(outcome) == [(120.0, "PM"), (152.0, "RepHold"), (160.0, "Repairing")]


@pytest.mark.parametrize("with_crew", [False, True])
def test_the_spare_is_back_on_the_shelf_while_the_pm_is_put_off(with_crew):
    """B fails at 85, five after the only spare came and A's PM was put off.
    B's repair takes that spare at once. A is due again at 120, with none. The
    next spare (160) goes the same way: put off, and B takes it at 180. The
    one of 240 is still there when the mission ends at 260."""
    needs = {**SHELF, **CREW} if with_crew else SHELF
    model = parallel(1, block("A", NEVER, 10, **needs, **BOTH), block("B", 85, 10, **SHELF),
                     **PHASES, **SHELF_80, length=270.0, **(crew() if with_crew else {}))
    outcome = run(model)
    assert _down(outcome, "B") == [(85.0, "Repairing"), (180.0, "Repairing")]
    assert _down(outcome) == [(260.0, "PM")]
