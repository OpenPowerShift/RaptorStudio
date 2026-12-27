"""A hierarchy is only a way of drawing: the flow is the same without it (issue 823).

Two paths of 50 run side by side. A is on the first path and is down 50-60, so
10000 - 500 = 9500 is delivered however the rest of that path is drawn.
"""
from __future__ import annotations

import pytest

from tests.behaviour.harness import run
from tests.rules.cases import NEVER, block, flow, limited, model, node
from tests.rules.check import figure


def _box(number: int) -> list[dict]:
    return [{"id": 10 * number + 1, "name": f"In{number}", "type": 4, "parent": number},
            {"id": 10 * number + 2, "name": f"Out{number}", "type": 5, "parent": number}]


def _delivered(around: list[str], boxes: int = 0) -> str:
    """*around* links A to the limited path C>J. Hierarchy 2 is inside hierarchy 1."""
    nodes = [node("J", full_flow=0, parent=boxes), node("M", full_flow=0), node("K")]
    for number in range(1, boxes + 1):
        nodes += _box(number)
    hierarchies = [{"id": n, "name": f"H{n}", "in_id": 10 * n + 1, "out_id": 10 * n + 2, "parent": n - 1}
                   for n in range(1, boxes + 1)]
    links = [*around, limited("C>J", 50), "Start>B", limited("B>M", 50), "M>K", "K>End"]
    blocks = [block("A", 50, 10), block("B", NEVER), block("C", NEVER, parent=boxes)]
    return figure(run(model(blocks, nodes, links, hierarchies=hierarchies, system=flow(100))), "UnitsProduced")


@pytest.mark.parametrize(("boxes", "around"), [
    (0, ["Start>A", "A>C", "J>K"]),
    (1, ["Start>A", "A>In1", "In1>C", "J>Out1", "Out1>K"]),
    (2, ["Start>A", "A>In1", "In1>In2", "In2>C", "J>Out2", "Out2>Out1", "Out1>K"]),
], ids=["no hierarchy", "one hierarchy", "one inside another"])
def test_a_failed_feed_stops_the_flow(boxes, around):
    assert _delivered(around, boxes) == "9500.00"


@pytest.mark.parametrize(("boxes", "around"), [
    (0, ["Start>C", "J>A", "A>K"]),
    (1, ["Start>In1", "In1>C", "J>Out1", "Out1>A", "A>K"]),
], ids=["no hierarchy", "one hierarchy"])
def test_a_failure_after_the_path_stops_the_flow(boxes, around):
    assert _delivered(around, boxes) == "9500.00"
