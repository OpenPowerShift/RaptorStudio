"""A cold-standby path whose switch can never be made (#776 item 2).

Raptor 7, IObjects.mod: `SetSwitchTime` finds neither an automatic nor a
manual switch, so `RunColdLogic` marks the link LinkDone and counts the path
as failed for good. The block behind it is not told: it stays Standby until a
maintenance job ends, and `DetermineNewState` ("Maintenance Completed") always
sets it Running. Only the enough-paths branch of `RunColdLogic` sends a
surplus block back to Standby, and only over a link that is LinkUp, which this
one never is. So the block runs from then on, and the node never counts it."""
from __future__ import annotations

import pytest

from tests.behaviour.harness import run
from tests.rules.cases import FIXED, NEVER, block, model, node, pm, switched
from tests.rules.check import availability, history


@pytest.mark.parametrize("priority_return", [0, 1])
def test_the_block_runs_after_its_maintenance_and_never_carries_the_load(priority_return):
    result = run(model(
        [block("A", 10, 5),
         block("B", NEVER, 10, **pm(20, 5, pm_triggered=1, pm_trig="T"))],
        [node("J", cold=1, k_star=1, pr=priority_return, autos=1)],
        ["Start>A", "Start>B", switched("A", 10), switched("B", 20, works=0.0), "J>End"],
        length=60,
        triggers=[{"name": "T", "init_used": 0.0, "dist": FIXED,
                   "params": [20.0, 0, 0], "repeats": 1}]))
    assert "Switch_Failed" in "\n".join(str(line) for line in result.log)
    # Standby, then Running (not Standby) after every maintenance job
    assert history(result.events, "B") == "0 Standby, 20 PM, 25 Good, 40 PM, 45 Good"
    # A alone decides: up 10, down 5, although B runs from time 25
    assert availability(result) == pytest.approx(40.0 / 60.0)
