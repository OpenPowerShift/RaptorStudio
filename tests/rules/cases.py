"""The rule cases: one small model per rule, with the answer worked out by hand.

Each `Case` holds:

* `rule`: what is being claimed, in one sentence;
* `working`: the arithmetic that gives the expected answer;
* `spec`: the smallest model that shows the rule (`build_from_spec` form);
* `expect`: for each object named, its state history as "time State, ...";
* `availability`: the fraction of the run the system is not Red.

Every time is fixed, so no case uses a random number and each answer can be
checked with a pencil. Read `README.md` before adding one.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from itertools import pairwise
from typing import Any

FIXED = 19
#: A life longer than any run here: the block never fails.
NEVER = 1000.0


@dataclass(frozen=True)
class Case:
    """One rule, its smallest model and its hand-worked answer."""
    name: str
    area: str
    rule: str
    working: str
    spec: dict[str, Any] = field(repr=False)
    expect: dict[str, str] = field(repr=False)
    availability: float


def block(name: str, life: float, repair: float = 10.0, **extra: Any) -> dict[str, Any]:
    """A block with a fixed life and a fixed repair time."""
    return {"name": name, "fail_dist": FIXED, "fail_params": [life],
            "repair_dist": FIXED, "repair_params": [repair], **extra}


def model(blocks: list[dict], nodes: list[dict], links: list[Any], *,
          length: float = 100.0, system: dict[str, Any] | None = None,
          **sections: Any) -> dict[str, Any]:
    """A one-run model. A link is "From>To", or a dict when it needs settings."""
    rows = [dict(zip(("from", "to"), link.split(">"))) if isinstance(link, str) else link
            for link in links]
    return {"system": {"run_length": length, "num_runs": 1, "termination": "TimeSim",
                       **(system or {})},
            "blocks": blocks,
            "nodes": [{"name": "Start", "type": 1, "n": 0, "out": 1}, *nodes,
                      {"name": "End", "type": 3, "n": 1, "out": 0}],
            "links": rows, **sections}


def node(name: str, k: int = 1, **extra: Any) -> dict[str, Any]:
    """A k-out-of-n node."""
    return {"name": name, "type": 2, "k": k, **extra}


def series(*blocks: dict, **options: Any) -> dict[str, Any]:
    """Start, the blocks one after another, End."""
    names = ["Start", *(b["name"] for b in blocks), "End"]
    return model(list(blocks), [], [f"{a}>{b}" for a, b in pairwise(names)], **options)


def parallel(k: int, *blocks: dict, join: dict | None = None, **options: Any) -> dict[str, Any]:
    """The blocks side by side into node J, which needs *k* of them."""
    links = [f"Start>{b['name']}" for b in blocks] + [f"{b['name']}>J" for b in blocks]
    return model(list(blocks), [{**node("J", k), **(join or {})}], [*links, "J>End"], **options)


def standby(*blocks: dict, k: int = 1, switch: dict | None = None,
            group: dict | None = None, **options: Any) -> dict[str, Any]:
    """The blocks side by side into cold-standby node J, first block preferred."""
    links: list[Any] = [f"Start>{b['name']}" for b in blocks]
    links += [{"from": b["name"], "to": "J", "cold_pri": 10 * (i + 1), "a_prob": 1.0,
               "auto_time": 0.0, "man_time": -1.0, **(switch or {})}
              for i, b in enumerate(blocks)]
    join = {**node("J", k, cold=1, k_star=k, pr=0, autos=0), **(group or {})}
    return model(list(blocks), [join], [*links, "J>End"], **options)


def crew(units: int = 1) -> dict[str, Any]:
    """One repair crew pool called Crew."""
    return {"resources": [{"name": "Crew", "num_in": units}]}


def pool(stock: int, **extra: Any) -> dict[str, Any]:
    """One spare pool called Shelf, with no way to restock unless *extra* says so."""
    return {"spare_pools": [{"name": "Shelf", "stock": stock, "rso": 0, "eso": 0, "slo": 0,
                             **extra}]}


def phases(*rows: tuple[str, float]) -> dict[str, Any]:
    """Mission phases, each a name and a length."""
    return {"phases": [{"name": n, "mission": 1, "dist": FIXED, "params": [t]} for n, t in rows]}


CREW = {"num_res": 1, "resource_name": "Crew"}
SHELF = {"sp_type": "Pooled", "spare_pool": "Shelf"}
NO_RESTOCK = {"rso": 0, "eso": 0, "slo": 0}


def pm(every: float, takes: float, **extra: Any) -> dict[str, Any]:
    """Preventive maintenance after every *every* of running, taking *takes*."""
    return {"uses_pm": 1, "pm_freq": every, "pm_dist": FIXED, "pm_params": [takes],
            "pm_spare": 0, "pm_refresh": 0, "pm_fail_reset": 0, "pm_mis_defer": 0,
            "pm_req_defer": 0, "pm_stagger_time": 0.0, **extra}


def depends(kind: str, number: int, *, idle: float = 0.0, fail: float = 0.0,
            maintain: float = 0.0, nothing: float = 0.0, **extra: Any) -> dict[str, Any]:
    """What this block does, in percent, when the thing it depends on goes down."""
    return {"dep_type": kind, "dep_num": number, "dep_idle": idle, "dep_fail": fail,
            "dep_pm": maintain, "dep_nothing": nothing, **extra}


CASES: list[Case] = [
    # ---- Structure ----------------------------------------------------------
    Case("FailAndRepair", "structure",
         "A block runs for its life, is repaired, and starts a new life.",
         "Fails at 50, back at 60, next failure due at 110. Down 10 of 100.",
         series(block("A", 50, 10)),
         {"A": "0 Good, 50 Repairing, 60 Good", "System": "0 Green, 50 Red, 60 Green"}, 0.90),
    Case("SeriesNeedsBoth", "structure",
         "Blocks in series are both needed, and one keeps ageing while the other is down.",
         "A down 50-60. B, with no dependency, still fails at 55 and is back at 65. "
         "Down 50-65, 15 of 100.",
         series(block("A", 50, 10), block("B", 55, 10)),
         {"A": "0 Good, 50 Repairing, 60 Good", "B": "0 Good, 55 Repairing, 65 Good",
          "System": "0 Green, 50 Red, 65 Green"}, 0.85),
    Case("ParallelNeedsOne", "structure",
         "With one of two needed, the system is Yellow with one down and Red with both down.",
         "A down 50-60, B down 55-65: both down 55-60, 5 of 100.",
         parallel(1, block("A", 50, 10), block("B", 55, 10)),
         {"System": "0 Green, 50 Yellow, 55 Red, 60 Yellow, 65 Green",
          "J": "0 Good, 50 Degraded, 55 Bad, 60 Degraded, 65 Good"}, 0.95),
    Case("TwoOfThree", "structure",
         "A two-of-three node goes down at the second failure, not the first.",
         "A down 50-60, B down 55-65: fewer than two up only 55-60, 5 of 100.",
         parallel(2, block("A", 50, 10), block("B", 55, 10), block("C", NEVER)),
         {"System": "0 Green, 50 Yellow, 55 Red, 60 Yellow, 65 Green"}, 0.95),
    Case("SharedBlockInTwoPaths", "structure",
         "A block that feeds two paths takes both down when it fails.",
         "A feeds B and C, which never fail. A down 50-60, 10 of 100.",
         model([block("A", 50, 10), block("B", NEVER), block("C", NEVER)], [node("N"), node("J")],
               ["Start>A", "A>N", "N>B", "N>C", "B>J", "C>J", "J>End"]),
         {"System": "0 Green, 50 Red, 60 Green"}, 0.90),
    # ---- Life ---------------------------------------------------------------
    Case("StartsPartWorn", "life",
         "A block that starts with part of its life used fails that much sooner, once.",
         "Life 50 with 30 used: fails at 20, back at 30, then a full life to 80, back at 90. "
         "Down 20 of 100.",
         series(block("A", 50, 10, amt_exhausted=30.0)),
         {"A": "0 Good, 20 Repairing, 30 Good, 80 Repairing, 90 Good"}, 0.80),
    Case("GeometricDecay", "life",
         "With geometric decay each new life is the last one times the rate.",
         "Lives 40, 20, 10 (limit 5): fails at 40, 70 and 90; each repair takes 10. "
         "Down 40-50, 70-80, 90-100, 30 of 100.",
         series(block("A", 40, 10, gd_type=2, gd_rate=0.5, gd_limit=5.0)),
         {"A": "0 Good, 40 Repairing, 50 Good, 70 Repairing, 80 Good, 90 Repairing"}, 0.70),
    Case("LinearGrowth", "life",
         "With linear growth each repair adds a fixed share of the first life.",
         "Lives 20 then 20 x 1.5 = 30: fails at 20 and 60; third life of 40 ends at 110. "
         "Down 20 of 100.",
         series(block("A", 20, 10, gd_type=1, gd_rate=0.5, gd_limit=100.0)),
         {"A": "0 Good, 20 Repairing, 30 Good, 60 Repairing, 70 Good"}, 0.80),
    # ---- Repair -------------------------------------------------------------
    Case("DelaysAroundRepair", "repair",
         "A repair waits out the delay before it, then the delay after it.",
         "Fails at 50; waits to 53, repair to 63, waits to 65. Down 15 of 100.",
         series(block("A", 50, 10, pre_dist=FIXED, pre_params=[3.0],
                      post_dist=FIXED, post_params=[2.0])),
         {"A": "0 Good, 50 RepHold, 53 Repairing, 63 RepHold, 65 Good"}, 0.85),
    Case("OneCrewTwoFailures", "repair",
         "A second failure waits for the only crew.",
         "A has the crew 50-60. B fails at 55, starts at 60, back at 70. Both down 55-60.",
         parallel(1, block("A", 50, 10, **CREW), block("B", 55, 10, **CREW), **crew()),
         {"A": "0 Good, 50 Repairing, 60 Good",
          "B": "0 Good, 55 RepHold, 60 Repairing, 70 Good"}, 0.95),
    Case("CrewQueueFirstCome", "repair",
         "Blocks waiting for a crew are served in the order they failed.",
         "C fails at 51 and B at 52 while A has the crew to 60. C is repaired 60-70, "
         "then B 70-80. All three down 52-60, 8 of 100.",
         parallel(1, block("A", 50, 10, **CREW), block("B", 52, 10, **CREW),
                  block("C", 51, 10, **CREW), **crew()),
         {"B": "0 Good, 52 RepHold, 70 Repairing, 80 Good",
          "C": "0 Good, 51 RepHold, 60 Repairing, 70 Good"}, 0.92),
    # ---- Spares -------------------------------------------------------------
    Case("NoSparesNoRepair", "spares",
         "A block with no spares is finished at its first failure.",
         "Fails at 50 and never returns. Down 50 of 100.",
         series(block("A", 50, 10, sp_type="None")),
         {"A": "0 Good, 50 Done", "System": "0 Green, 50 Red"}, 0.50),
    Case("WaitsForRoutineSpare", "spares",
         "With none in stock, a failed block waits for the next routine delivery.",
         "Deliveries at 30, 60 and 90. Fails at 20, waits to 30, back at 35. Fails at 55, "
         "waits to 60, back at 65. Fails at 85, waits to 90, back at 95. Down 15 + 10 + 10 = 35.",
         series(block("A", 20, 5, sp_type="Custom", stock=0, rso=1, new_spares=1,
                      arrive_every=30.0, eso=0, slo=0)),
         {"A": "0 Good, 20 RepHold, 30 Repairing, 35 Good, 55 RepHold, 60 Repairing, 65 Good, "
               "85 RepHold, 90 Repairing, 95 Good"}, 0.65),
    Case("EmergencySpare", "spares",
         "With none in stock and emergency ordering on, the order is placed at the failure.",
         "Fails at 50, spare arrives at 62, repair to 67. Down 17 of 100.",
         series(block("A", 50, 5, sp_type="Custom", stock=0, rso=0, slo=0, eso=1, emer_time=12.0)),
         {"A": "0 Good, 50 RepHold, 62 Repairing, 67 Good"}, 0.83),
    Case("ReorderAtStockLevel", "spares",
         "Taking stock down to the order level places an order that arrives after its lead time.",
         "Stock 1, order level 0, lead time 40. Fails at 20 and uses the spare: back at 25, "
         "order due at 60. Fails at 45, waits to 60, back at 65. That order is due at 100; "
         "fails at 85 and waits. Down 5 + 20 + 15 = 40 of 100.",
         series(block("A", 20, 5, sp_type="Custom", stock=1, rso=0, eso=0, slo=1, level=0,
                      quan=1, slo_time=40.0)),
         {"A": "0 Good, 20 Repairing, 25 Good, 45 RepHold, 60 Repairing, 65 Good, 85 RepHold"},
         0.60),
    Case("SharedShelfFirstCome", "spares",
         "Two blocks share one shelf; the later failure waits for the next delivery.",
         "One spare on the shelf, next at 50. A takes it at 20 and is back at 30. B fails at 40 "
         "and waits to 50, back at 60. A fails again at 70 and waits to 100. B's life ends at "
         "100. Only one down at a time.",
         parallel(1, block("A", 40, 10, amt_exhausted=20.0, **SHELF), block("B", 40, 10, **SHELF),
                  **pool(1, rso=1, new_spares=1, arrive_every=50.0)),
         {"A": "0 Good, 20 Repairing, 30 Good, 70 RepHold",
          "B": "0 Good, 40 RepHold, 50 Repairing, 60 Good"}, 1.00),
    Case("ShelfRunsOut", "spares",
         "When a shelf that is never restocked is empty, the next failure is final.",
         "One spare. Fails at 20 and uses it, back at 25. Fails at 45 for good. "
         "Down 5 + 55 = 60 of 100.",
         series(block("A", 20, 5, **SHELF), **pool(1)),
         {"A": "0 Good, 20 Repairing, 25 Good, 45 Done"}, 0.40),
    Case("SpareThenCrew", "spares",
         "A repair first waits for its spare, and only then asks for the crew.",
         "A fails at 50; its spare arrives at 60. B fails at 55 and takes the free crew 55-65. "
         "A is repaired 65-75. Both down 55-65, 10 of 100.",
         parallel(1, block("A", 50, 10, sp_type="Custom", stock=0, rso=0, slo=0, eso=1,
                           emer_time=10.0, **CREW),
                  block("B", 55, 10, **CREW), **crew()),
         {"A": "0 Good, 50 RepHold, 65 Repairing, 75 Good",
          "B": "0 Good, 55 Repairing, 65 Good"}, 0.90),
    # ---- Preventive maintenance ---------------------------------------------
    Case("PmOnTime", "maintenance",
         "Maintenance comes after a set running time, counted from the end of the last one.",
         "Every 20, taking 5: 20-25, 45-50, 70-75, 95-100. Down 20 of 100.",
         series(block("A", NEVER, 10, **pm(20, 5))),
         {"A": "0 Good, 20 PM, 25 Good, 45 PM, 50 Good, 70 PM, 75 Good, 95 PM"}, 0.80),
    Case("PmDoesNotRenew", "maintenance",
         "Without refresh, maintenance leaves the block's used life as it was.",
         "Maintenance 40-45, then 10 more hours of the 50 life: fails at 55, back at 65. The "
         "maintenance clock had 30 left, so the next is at 95. Down 5 + 10 + 5 = 20 of 100.",
         series(block("A", 50, 10, **pm(40, 5))),
         {"A": "0 Good, 40 PM, 45 Good, 55 Repairing, 65 Good, 95 PM"}, 0.80),
    Case("PmRenews", "maintenance",
         "With refresh, maintenance gives the block a new life.",
         "Maintenance at 40 and 85 always comes before the 50 life ends. Down 10 of 100.",
         series(block("A", 50, 10, **pm(40, 5, pm_refresh=1))),
         {"A": "0 Good, 40 PM, 45 Good, 85 PM, 90 Good"}, 0.90),
    Case("PmClockResetByRepair", "maintenance",
         "With reset on failure, a repair starts the maintenance clock again.",
         "Fails at 30, back at 40. The clock restarts, so the 40 of running ends at 80, but the "
         "30 life ends first at 70. No maintenance happens. Down 20 of 100.",
         series(block("A", 30, 10, **pm(40, 5, pm_fail_reset=1))),
         {"A": "0 Good, 30 Repairing, 40 Good, 70 Repairing, 80 Good"}, 0.80),
    Case("PmClockKeptThroughRepair", "maintenance",
         "Without reset, the maintenance clock carries on after a repair.",
         "Fails at 30 with 10 left on the clock, back at 40, maintenance 50-55. 20 of life left: "
         "fails at 75, back at 85. Down 10 + 5 + 10 = 25 of 100.",
         series(block("A", 30, 10, **pm(40, 5))),
         {"A": "0 Good, 30 Repairing, 40 Good, 50 PM, 55 Good, 75 Repairing, 85 Good"}, 0.75),
    Case("PmStaggered", "maintenance",
         "A stagger time brings the first maintenance forward, and only the first.",
         "Every 30 with 10 of stagger: first at 20-25, then 55-60 and 90-95. Down 15 of 100.",
         series(block("A", NEVER, 10, **pm(30, 5, pm_stagger_time=10.0))),
         {"A": "0 Good, 20 PM, 25 Good, 55 PM, 60 Good, 90 PM, 95 Good"}, 0.85),
    Case("PmKeepsRunningUntilCrewFree", "maintenance",
         "With defer on, a block keeps running until the crew it needs is free.",
         "B has the crew 20-40. A is due at 30 and starts at 40, back at 45. Due again at 75, "
         "when B has the crew 60-80: starts at 80, back at 85. Never both down.",
         parallel(1, block("A", NEVER, 10, **CREW, **pm(30, 5, pm_req_defer=1)),
                  block("B", 20, 20, **CREW), **crew()),
         {"A": "0 Good, 30 pmReqDefer, 40 PM, 45 Good, 75 pmReqDefer, 80 PM, 85 Good"}, 1.00),
    Case("PmOnTrigger", "maintenance",
         "Triggered maintenance happens when the trigger fires, whatever the running time.",
         "The trigger fires at 35 and 70. Maintenance 35-40 and 70-75. Down 10 of 100.",
         series(block("A", NEVER, 10, **pm(20, 5, pm_triggered=1, pm_trig="T")),
                triggers=[{"name": "T", "init_used": 0.0, "dist": FIXED,
                           "params": [35.0, 0.0, 0.0], "repeats": 1}]),
         {"A": "0 Good, 35 PM, 40 Good, 70 PM, 75 Good"}, 0.90),
    # ---- Dependency ---------------------------------------------------------
    Case("IdleStopsTheClock", "dependency",
         "A block that goes idle with another stops ageing while it waits.",
         "A down 50-60. B is idle 50-60, so its 55 life ends at 65, back at 75. "
         "Down 50-60 and 65-75, 20 of 100.",
         series(block("A", 50, 10), block("B", 55, 10, **depends("RBDBlock", 1, idle=100))),
         {"B": "0 Good, 50 Idle, 60 Good, 65 Repairing, 75 Good"}, 0.80),
    Case("FailsWithAnother", "dependency",
         "A block can be set to fail whenever the block it depends on fails.",
         "A fails at 50, taking B with it. A back at 60, B at 70. In parallel, both down 50-60.",
         parallel(1, block("A", 50, 10), block("B", NEVER, 20, **depends("RBDBlock", 1, fail=100))),
         {"A": "0 Good, 50 Repairing, 60 Good", "B": "0 Good, 50 Repairing, 70 Good"}, 0.90),
    Case("IgnoresAnother", "dependency",
         "A dependency set to do nothing changes nothing.",
         "A down 50-60 while B keeps running and fails at 55, back at 65. Down 50-65.",
         series(block("A", 50, 10), block("B", 55, 10, **depends("RBDBlock", 1, nothing=100))),
         {"B": "0 Good, 55 Repairing, 65 Good"}, 0.85),
    Case("MaintainedWhileAnotherIsDown", "dependency",
         "A block past its threshold is maintained while another is down.",
         "B has used 50 of 80, over the 50% threshold, when A fails. Both down from 50; B back "
         "at 55, A at 60. Down 10 of 100.",
         series(block("A", 50, 10),
                block("B", 80, 10, **pm(500, 5, pm_refresh=1),
                      **depends("RBDBlock", 1, maintain=100, dep_pm_thresh=50.0))),
         {"B": "0 Good, 50 PM, 55 Good"}, 0.90),
    Case("BelowThresholdNotMaintained", "dependency",
         "A block below its threshold is not maintained when another goes down.",
         "B has used 50 of 80, under the 75% threshold, so it keeps running. It fails at 80, "
         "back at 90. Down 50-60 and 80-90, 20 of 100.",
         series(block("A", 50, 10),
                block("B", 80, 10, **pm(500, 5, pm_refresh=1),
                      **depends("RBDBlock", 1, maintain=100, dep_pm_thresh=75.0))),
         {"B": "0 Good, 80 Repairing, 90 Good"}, 0.80),
    Case("IdleIsNotPassedOn", "dependency",
         "An idle block is not a failed one: a block that follows it keeps running.",
         "A down 50-60 and B, which follows A, is idle. C follows B and does not stop. "
         "Down 10 of 100.",
         series(block("A", 50, 10), block("B", NEVER, 10, **depends("RBDBlock", 1, idle=100)),
                block("C", NEVER, 10, **depends("RBDBlock", 2, idle=100))),
         {"B": "0 Good, 50 Idle, 60 Good", "C": "0 Good"}, 0.90),
    Case("IdleWhenSystemDown", "dependency",
         "A block that depends on the system stops ageing whenever the system is down.",
         "A down 50-60 takes the system down. B idle 50-60, fails at 65, back at 75. "
         "Down 20 of 100.",
         series(block("A", 50, 10), block("B", 55, 10, **depends("RBDNode", -2, idle=100))),
         {"B": "0 Good, 50 Idle, 60 Good, 65 Repairing, 75 Good"}, 0.80),
    Case("IdleOnlyWhenNodeDown", "dependency",
         "A block that follows a node ignores a failure the node can stand.",
         "J needs one of A and B. A down 50-70, B down 60-80, so J is down 60-70 only. "
         "C idle 60-70. Down 10 of 100.",
         model([block("A", 50, 20), block("B", 60, 20),
                block("C", NEVER, 10, **depends("RBDNode", 2, idle=100))],
               [{**node("J"), "id": 2}],
               ["Start>A", "Start>B", "A>J", "B>J", "J>C", "C>End"]),
         {"C": "0 Good, 60 Idle, 70 Good"}, 0.90),
    # ---- Standby ------------------------------------------------------------
    Case("ColdStandbyDoesNotAge", "standby",
         "A cold standby uses no life until it is switched on.",
         "A fails at 50 and B, life 30, starts then. A is back at 60 and waits. B fails at 80, "
         "A takes over. Never down.",
         standby(block("A", 50, 10), block("B", 30, 10)),
         {"A": "0 Good, 50 Repairing, 60 Standby, 80 Good",
          "B": "0 Standby, 50 Good, 80 Repairing, 90 Standby"}, 1.00),
    Case("WarmStandbyAgesSlowly", "standby",
         "A warm standby at half stress uses half as much life while it waits.",
         "B, life 45, has used 25 by 50. It takes over at 50 and fails at 70, back at 80. "
         "A, back at 60, takes over at 70. Never down.",
         standby(block("A", 50, 10), block("B", 45, 10, standby_stress=0.5)),
         {"B": "0 Standby, 50 Good, 70 Repairing, 80 Standby"}, 1.00),
    Case("SwitchTakesTime", "standby",
         "An automatic switch takes its set time, and the group is down until it ends.",
         "A fails at 50; B is on at 54. Down 4 of 100.",
         standby(block("A", 50, 100), block("B", NEVER), switch={"auto_time": 4.0},
                 group={"autos": 1}),
         {"B": "0 Standby, 54 Good", "System": "0 Green, 50 Red, 54 Yellow"}, 0.96),
    Case("ReturnToPreferred", "standby",
         "With priority return on, the preferred block takes over again once repaired.",
         "A down 50-60; B covers 50-60 and goes back to standby at 60. Never down.",
         standby(block("A", 50, 10), block("B", NEVER), group={"pr": 1}),
         {"A": "0 Good, 50 Repairing, 60 Good", "B": "0 Standby, 50 Good, 60 Standby"}, 1.00),
    Case("TwoRunningOneWaiting", "standby",
         "With two of three needed, two run and one waits.",
         "A fails at 50 and C, which was waiting, starts. B fails at 70 and A, repaired at 60, "
         "starts. Never down.",
         standby(block("A", 50, 10), block("B", 70, 10), block("C", NEVER), k=2),
         {"A": "0 Good, 50 Repairing, 60 Standby, 70 Good", "B": "0 Good, 70 Repairing, 80 Standby",
          "C": "0 Standby, 50 Good"}, 1.00),
    # ---- Phases -------------------------------------------------------------
    Case("PhaseStress", "phases",
         "A phase with double stress uses life twice as fast.",
         "Phase 1 to 40 uses 40 of 50. In phase 2 the last 10 take 5: fails at 45, back at 55. "
         "New life of 50 at double stress ends at 80, back at 90. Down 20 of 100.",
         series(block("A", 50, 10), **phases(("One", 40), ("Two", 60)),
                phase_states={"A": ["A: 1.000", "A: 2.000"]}),
         {"A": "0 Good, 45 Repairing, 55 Good, 80 Repairing, 90 Good"}, 0.80),
    Case("LinkedPhaseNotNeeded", "phases",
         "A block linked in a phase still ages and fails, but cannot bring the system down.",
         "A is linked 40-70. It fails at 50 and is back at 60, both inside that phase, so the "
         "system only turns Yellow. Next failure due at 110. Never down.",
         series(block("A", 50, 10), **phases(("One", 40), ("Two", 30), ("Three", 30)),
                phase_states={"A": ["A: 1.000", "L: 1.000", "A: 1.000"]}),
         {"System": "0 Green, 50 Yellow, 60 Green"}, 1.00),
    Case("CutPhaseBreaksThePath", "phases",
         "A block cut out of a phase breaks its path for the whole phase.",
         "A is cut 40-70, so the system is down for that phase, 30 of 100.",
         series(block("A", NEVER), **phases(("One", 40), ("Two", 30), ("Three", 30)),
                phase_states={"A": ["A: 1.000", "C: 1.000", "A: 1.000"]}),
         {"System": "0 Green, 40 Red, 70 Green"}, 0.70),
    Case("NodeNeedChangesByPhase", "phases",
         "A node can need more paths in one phase than in another.",
         "A is down from 30. J needs one path to 60, then two. Down 60-100, 40 of 100.",
         parallel(1, block("A", 30, 10, sp_type="None"), block("B", NEVER),
                  **phases(("One", 60), ("Two", 40)), phase_states={"J": [1, 2]}),
         {"System": "0 Green, 30 Yellow, 60 Red"}, 0.60),
    # ---- Events -------------------------------------------------------------
    Case("CertainEvent", "events",
         "An event that always succeeds leaves the system up.",
         "Success probability 1. Never down.",
         model([], [], ["Start>E", "E>End"], events=[{"name": "E", "dist": FIXED, "failVal": 1.0}]),
         {"E": "0 Success"}, 1.00),
    Case("ImpossibleEvent", "events",
         "An event that never succeeds keeps the system down for the whole run.",
         "Success probability 0. Down 100 of 100.",
         model([], [], ["Start>E", "E>End"], events=[{"name": "E", "dist": FIXED, "failVal": 0.0}]),
         {"E": "0 Failed"}, 0.00),
    # ---- Hierarchy ----------------------------------------------------------
    Case("HierarchyActsAsItsInside", "hierarchy",
         "A hierarchy is up exactly when the diagram inside it is up.",
         "Inside, A and B in series: A down 50-60, B down 70-80. Down 20 of 100.",
         model([block("A", 50, 10, parent=1), block("B", 70, 10, parent=1)],
               [{"id": 11, "name": "In", "type": 4, "parent": 1},
                {"id": 12, "name": "Out", "type": 5, "parent": 1}],
               ["Start>H", "In>A", "A>B", "B>Out", "H>End"],
               hierarchies=[{"id": 1, "name": "H", "in_id": 11, "out_id": 12}]),
         {"System": "0 Green, 50 Red, 60 Green, 70 Red, 80 Green"}, 0.80),
    # ---- Run control --------------------------------------------------------
    Case("StatisticsStartLate", "run control",
         "Time before the statistics start is not counted.",
         "A down 20-30 and 50-60 and 80-90. Counting from 40, down 20 of 60.",
         series(block("A", 20, 10), system={"start_stats": 40.0}),
         {"A": "0 Good, 20 Repairing, 30 Good, 50 Repairing, 60 Good, 80 Repairing, 90 Good"},
         40 / 60),
    Case("EndsAfterSecondFailure", "run control",
         "A run set to end after two system failures ends when the second is repaired.",
         "Down 30-40 and 70-80, and the run stops at 80. Down 20 of 80.",
         series(block("A", 30, 10), length=2, system={"termination": "FailSim"}),
         {"System": "0 Green, 30 Red, 40 Green, 70 Red"}, 0.75),
    # ---- Two rules meeting --------------------------------------------------
    Case("StandbyCoversMaintenance", "combined",
         "Maintenance on the running block starts the standby.",
         "A in maintenance 30-40, B covers and keeps running to its 20 life: fails at 50, "
         "back at 60; A takes over at 50 and is due again at 80. B covers from 80. Never down.",
         standby(block("A", NEVER, 10, **pm(30, 10)), block("B", 20, 10)),
         {"A": "0 Good, 30 PM, 40 Standby, 50 Good, 80 PM, 90 Standby",
          "B": "0 Standby, 30 Good, 50 Repairing, 60 Standby, 80 Good"}, 1.00),
    Case("StandbyRunsOutWaitingForCrew", "combined",
         "A standby group is down when both blocks are waiting on one crew.",
         "A fails at 50, repair 50-90. B covers, life 20, fails at 70 and waits for the crew. "
         "Down 70-90; A back at 90. 20 of 100.",
         standby(block("A", 50, 40, **CREW), block("B", 20, 10, **CREW), **crew()),
         {"A": "0 Good, 50 Repairing, 90 Good", "B": "0 Standby, 50 Good, 70 RepHold, 90 Repairing"},
         0.80),
    Case("RepairOutlastsPhase", "combined",
         "A repair carries on through a phase in which the block is not needed.",
         "A fails at 35. It is linked 40-70, so the system is up again at 40. Repair ends at 65. "
         "Down 5 of 100. The new 35 life ends at 100.",
         series(block("A", 35, 30), **phases(("One", 40), ("Two", 30), ("Three", 30)),
                phase_states={"A": ["A: 1.000", "L: 1.000", "A: 1.000"]}),
         {"System": "0 Green, 35 Red, 40 Yellow, 65 Green"}, 0.95),
    Case("IdleFollowerSkipsMaintenance", "combined",
         "A maintenance clock stops while the block is idle.",
         "B is due after 30 of running. A is down 20-30 and B idles with it, so B's 30 ends at "
         "40: maintenance 40-45. Down 10 + 5 = 15 of 50.",
         series(block("A", 20, 10), block("B", NEVER, 10, **pm(30, 5),
                                          **depends("RBDBlock", 1, idle=100)), length=50.0),
         {"B": "0 Good, 20 Idle, 30 Good, 40 PM, 45 Good"}, 0.70),
]
