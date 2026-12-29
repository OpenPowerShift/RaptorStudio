"""The rule cases: one small model per rule, with the answer worked out by hand.

Each `Case` holds:

* `rule`: what is being claimed, in one sentence;
* `working`: the arithmetic that gives the expected answer;
* `spec`: the smallest model that shows the rule (`build_from_spec` form);
* `expect`: for each object named, its state history as "time State, ...";
* `availability`: the fraction of the run the system is not Red;
* `figures`: numbers from the End of Run report, for rules about cost, flow
  or time in each state;
* `raptor7_wrong`: set only where the original program gives a wrong answer.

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
    #: Report row to its values, e.g. {"Grand_Total": "80.00"}. A row name that
    #: appears in several tables is written "TABLE row".
    figures: dict[str, str] = field(default_factory=dict, repr=False)
    #: What Raptor 7 says instead, and why it is wrong.
    raptor7_wrong: str = ""


def block(name: str, life: float, repair: float = 10.0, **extra: Any) -> dict[str, Any]:
    """A block with a fixed life and a fixed repair time."""
    return {"name": name, "fail_dist": FIXED, "fail_params": [life],
            "repair_dist": FIXED, "repair_params": [repair], **extra}


def model(blocks: list[dict], nodes: list[dict], links: list[Any], *,
          length: float = 100.0, system: dict[str, Any] | None = None,
          start: dict[str, Any] | None = None, **sections: Any) -> dict[str, Any]:
    """A one-run model. A link is "From>To", or a dict when it needs settings."""
    rows = [dict(zip(("from", "to"), link.split(">"))) if isinstance(link, str) else link
            for link in links]
    return {"system": {"run_length": length, "num_runs": 1, "termination": "TimeSim",
                       **(system or {})},
            "blocks": blocks,
            "nodes": [{"name": "Start", "type": 1, "n": 0, "out": 1, **(start or {})}, *nodes,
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


#: Every price a block has. A new block starts with 1 in each, so a case sets
#: all of them to nothing and then names the one it is about.
PRICES = ("initial", "running_cost", "standby_cost", "idle_cost", "rep_hold_cost",
          "rep_per_time_cost", "rep_fixed_cost", "done_per_time", "done_fixed", "pm_hold_cost",
          "pm_cost", "pm_fixed_cost", "per_spare_cost", "emer_ship_cost")
COST = {"cost": 1, "red_cost": 0.0, "lost_cost": 0.0}
WEAK = {"weak_link": 1}


def priced(**prices: float) -> dict[str, float]:
    """Block prices: the ones named, and nothing for the rest."""
    return dict.fromkeys(PRICES, 0.0) | prices


def flow(amount: int, **extra: Any) -> dict[str, Any]:
    """Capacity analysis with *amount* offered at the Start."""
    return {"capacity": 1, "flow_generated": amount, **extra}


def limited(link: str, most: int) -> dict[str, Any]:
    """A link "From>To" that can carry at most *most*."""
    start, end = link.split(">")
    return {"from": start, "to": end, "nom_flow": most, "max_flow": most}


def two_feeds(k: int, each: int, *blocks: dict, **system: Any) -> dict[str, Any]:
    """Two blocks side by side into node J, each able to pass *each* of 100."""
    links: list[Any] = [f"Start>{b['name']}" for b in blocks]
    return model(list(blocks), [node("J", k, full_flow=0)],
                 [*links, *(limited(f"{b['name']}>J", each) for b in blocks), "J>End"],
                 system=flow(100, **system))


def boxed(first: dict, second: dict, outside: dict, around: list[str],
          **options: Any) -> dict[str, Any]:
    """Two blocks side by side in a hierarchy H that needs one of them, and
    one block outside it."""
    return model([{**first, "parent": 1}, {**second, "parent": 1}, outside],
                 [{"id": 11, "name": "In", "type": 4, "parent": 1}, node("M", parent=1),
                  {"id": 12, "name": "Out", "type": 5, "parent": 1}],
                 [*around, *(f"In>{b['name']}" for b in (first, second)),
                  *(f"{b['name']}>M" for b in (first, second)), "M>Out"],
                 hierarchies=[{"id": 1, "name": "H", "in_id": 11, "out_id": 12}], **options)


def one_in_box(only: dict, by_phase: list[int]) -> dict[str, Any]:
    """Block A alone in a hierarchy, for a phase of 40 and one of 60. *by_phase* is
    what the hierarchy counts as in each: 1 as it is, 0 bypassed, -1 cut."""
    return model([{**only, "parent": 1}],
                 [{"id": 11, "name": "In", "type": 4, "parent": 1},
                  {"id": 12, "name": "Out", "type": 5, "parent": 1}],
                 ["Start>H", "In>A", "A>Out", "H>End"],
                 hierarchies=[{"id": 1, "name": "H", "in_id": 11, "out_id": 12}],
                 **phases(("One", 40), ("Two", 60)), phase_states={"Out": by_phase})


def switched(name: str, preference: int, *, takes: float = 0.0, works: float = 1.0) -> dict[str, Any]:
    """The link from a block to cold-standby node J, and how it switches on."""
    return {"from": name, "to": "J", "cold_pri": preference, "a_prob": works, "auto_time": takes,
            "man_time": -1.0}


def by_hand(name: str, preference: int, takes: float) -> dict[str, Any]:
    """`switched`, where only a switch made by hand works."""
    return {**switched(name, preference, works=0.0), "man_time": takes}


def group(blocks: list[dict], switches: list[dict], k: int = 1, **options: Any) -> dict[str, Any]:
    """Paths into cold-standby node J (id 20), each with its own switch."""
    joined = {"k_star": 1, "pr": 0, "autos": 0}
    joined |= {name: options.pop(name) for name in joined if name in options}
    return model(blocks, [{**node("J", k, cold=1, **joined), "id": 20}],
                 [*(f"Start>{switch['from']}" for switch in switches), *switches, "J>End"], **options)


def standby_in_standby(main: tuple[float, float], backup: tuple[float, float],
                       spare: tuple[float, float] = (NEVER, 10.0), *, between: bool = False) -> dict[str, Any]:
    """Main, or failing that the group G: Backup, which has a Spare. G and J are
    both cold-standby nodes, and every switch is instant and always works.
    *between* puts a plain node between G and J, which changes nothing."""
    instant = {"cold": 1, "k_star": 1, "pr": 0, "autos": 0}
    path = ["G>Plain", switched("Plain", 20)] if between else [switched("G", 20)]
    return model([block("Main", *main), block("Backup", *backup), block("Spare", *spare)],
                 [{**node("J", **instant), "id": 20}, {**node("G", **instant), "id": 21},
                  *([node("Plain")] if between else [])],
                 ["Start>Main", "Start>Backup", "Start>Spare",
                  {**switched("Backup", 10), "to": "G"}, {**switched("Spare", 20), "to": "G"},
                  switched("Main", 10), *path, "J>End"])


#: A Start that shares its flow by priority ("Use any available path" is off).
#: Otherwise it fills its paths one after another, in the order they were drawn.
SHARES = {"div_flow": 0}


def branches(*paths: tuple[str, dict], first: str = "",
             fails: tuple[float, float] = (NEVER, 10.0)) -> dict[str, Any]:
    """Blocks side by side, each to a node of its own ("ToA"), with 100 offered.
    The first block has the life and repair in *fails*; *first* is preferred."""
    names = [name for name, _ in paths]
    links: list[Any] = [{"from": "Start", "to": n, "cap_pri": 1 if n == first or not first else 2}
                        for n in names]
    for name, limits in paths:
        links += [{"from": name, "to": f"To{name}", **limits}, f"To{name}>End"]
    return model([block(n, *(fails if n == names[0] else (NEVER, 10.0))) for n in names],
                 [node(f"To{n}", full_flow=0) for n in names], links, system=flow(100), start=SHARES)


def half_each(amount: int) -> dict[str, Any]:
    """Two equal paths, A to J and B to K, sharing *amount*."""
    return model([block("A", NEVER), block("B", NEVER)], [node("J", full_flow=0), node("K", full_flow=0)],
                 ["Start>A", "Start>B", "A>J", "B>K", "J>End", "K>End"],
                 system=flow(amount), start=SHARES)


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
    # ---- Cost ---------------------------------------------------------------
    Case("RunningCost", "cost",
         "Running cost is charged for the hours a block runs, not for its downtime.",
         "A runs 0-50 and 60-100, 90 hours at 2 an hour: 180.",
         series(block("A", 50, 10, **priced(running_cost=2.0)), system=COST),
         {}, 0.90, {"Grand_Total": "180.00"}),
    Case("RepairCost", "cost",
         "A repair costs its fixed price once and its hourly price for each hour.",
         "One repair of 10 hours: 50 + 10 x 3 = 80.",
         series(block("A", 50, 10, **priced(rep_fixed_cost=50.0, rep_per_time_cost=3.0)),
                system=COST),
         {}, 0.90, {"Grand_Total": "80.00"}),
    Case("SparePrice", "cost",
         "Each failure buys one spare.",
         "Down 30-35 and 65-70. Two spares at 20 each: 40. Down 10 of 80.",
         series(block("A", 30, 5, **priced(per_spare_cost=20.0)), length=80.0,
                system=COST),
         {}, 0.875, {"Grand_Total": "40.00"}),
    Case("PurchaseAndDisposal", "cost",
         "A block is bought once and disposed of once in a run.",
         "Purchase 100 and disposal 30: 130.",
         series(block("A", 50, 10, add_done=1, **priced(initial=100.0, done_fixed=30.0)),
                system=COST),
         {}, 0.90, {"Grand_Total": "130.00"}),
    Case("StandbyCost", "cost",
         "Standby cost is charged for the hours a block waits, not for its repair.",
         "B waits 0-50. A, repaired by 60, waits 60-100. 90 hours at 0.50: 45.",
         standby(block("A", 50, 10, **priced(standby_cost=0.5)),
                 block("B", NEVER, 10, **priced(standby_cost=0.5)), system=COST),
         {}, 1.00, {"Grand_Total": "45.00"}),
    Case("IdleCost", "cost",
         "Idle cost is charged for the hours a block is idle.",
         "B idles 50-60 while A is down: 10 hours at 4: 40.",
         series(block("A", 50, 10, **priced()),
                block("B", NEVER, 10, **priced(idle_cost=4.0), **depends("RBDBlock", 1, idle=100)),
                system=COST),
         {}, 0.90, {"Grand_Total": "40.00"}),
    Case("MaintenanceCost", "cost",
         "Maintenance costs its fixed price once and its hourly price for each hour.",
         "Maintenance 40-45 and 85-90: 2 x (7 + 5 x 4) = 54.",
         series(block("A", NEVER, 10, **pm(40, 5), **priced(pm_fixed_cost=7.0, pm_cost=4.0)),
                system=COST),
         {}, 0.90, {"Grand_Total": "54.00"}),
    Case("WaitingCost", "cost",
         "Hours spent waiting for a spare have their own price.",
         "Fails at 50, waits to 62: 12 hours at 2: 24.",
         series(block("A", 50, 5, sp_type="Custom", stock=0, rso=0, slo=0, eso=1, emer_time=12.0,
                      **priced(rep_hold_cost=2.0)), system=COST),
         {}, 0.83, {"Grand_Total": "24.00"}),
    Case("EmergencyShippingCost", "cost",
         "An emergency spare costs its own price and the shipping.",
         "One emergency order: 20 + 30 = 50.",
         series(block("A", 50, 5, sp_type="Custom", stock=0, rso=0, slo=0, eso=1, emer_time=12.0,
                      **priced(per_spare_cost=20.0, emer_ship_cost=30.0)), system=COST),
         {}, 0.83, {"Grand_Total": "50.00"}),
    Case("CrewCost", "cost",
         "A crew costs a call-out for each job and an hourly price while it works.",
         "Two repairs of 10 hours: 2 x (40 + 10 x 3) = 140.",
         parallel(1, block("A", 50, 10, **CREW, **priced()), block("B", 55, 10, **CREW, **priced()),
                  system=COST,
                  resources=[{"name": "Crew", "num_in": 1, "spare_cost": 0.0, "fixed_per_use": 40.0,
                              "per_time_unit": 3.0}]),
         {}, 0.95, {"Grand_Total": "140.00"}),
    Case("ShelfSpareCost", "cost",
         "A shelf's spares are paid for when bought: the first stock and each delivery.",
         "One in stock and one delivered at 60, at 25 each, used or not: 50.",
         series(block("A", NEVER, 5, **SHELF, **priced()), system=COST,
                **pool(1, rso=1, new_spares=1, arrive_every=60.0, spare_cost=25.0, emer_ship_cost=0.0)),
         {}, 1.00, {"Grand_Total": "50.00"}),
    Case("DowntimeCost", "cost",
         "Each hour the system is Red has its own price.",
         "Red 50-60 at 7 an hour: 70.",
         series(block("A", 50, 10, **priced()), system=COST | {"red_cost": 7.0}),
         {}, 0.90, {"Grand_Total": "70.00"}),
    Case("LostFlowCost", "cost",
         "Flow that does not get through is charged by the unit.",
         "100 an hour lost for 10 hours at 0.05: 50.",
         series(block("A", 50, 10, **priced()), system=COST | flow(100, lost_cost=0.05)),
         {}, 0.90, {"Grand_Total": "50.00"}),
    # ---- Capacity -----------------------------------------------------------
    Case("LinkLimitsFlow", "capacity",
         "A link passes no more than its limit.",
         "100 offered, 60 passes while A runs, 90 hours: 5400.",
         model([block("A", 50, 10)], [node("J", full_flow=0)],
               ["Start>A", limited("A>J", 60), "J>End"], system=flow(100)),
         {}, 0.90, {"UnitsProduced": "5400.00"}),
    Case("HalfTheFeedsHalfTheFlow", "capacity",
         "Losing one of two feeds loses the flow it carried, while the system stays up.",
         "Two feeds of 50. A down 50-60 loses 50 an hour: 10000 - 500 = 9500.",
         two_feeds(1, 50, block("A", 50, 10), block("B", NEVER)),
         {"System": "0 Green, 50 Yellow, 60 Green"}, 1.00, {"UnitsProduced": "9500.00"}),
    Case("OtherFeedTakesMore", "capacity",
         "A feed with room to spare takes over flow from a failed one, up to its limit.",
         "Two feeds of 80 share 100. A down 50-60: B passes 80, so 20 an hour is lost. "
         "10000 - 200 = 9800.",
         two_feeds(1, 80, block("A", 50, 10), block("B", NEVER)),
         {}, 1.00, {"UnitsProduced": "9800.00"}),
    Case("NoFlowWhileRed", "capacity",
         "Nothing is delivered while the system is Red, even if a path could carry flow.",
         "J needs both feeds. A down 50-60 makes the system Red though B runs: 90 x 100 = 9000.",
         two_feeds(2, 50, block("A", 50, 10), block("B", NEVER)),
         {"System": "0 Green, 50 Red, 60 Green"}, 0.90, {"UnitsProduced": "9000.00"}),
    Case("TightestLinkDecides", "capacity",
         "With limits in series, the smallest one sets the flow.",
         "80 then 60: 60 for 100 hours is 6000.",
         model([block("A", NEVER), block("B", NEVER)], [node("J", full_flow=0), node("K", full_flow=0)],
               ["Start>A", limited("A>J", 80), "J>B", limited("B>K", 60), "K>End"], system=flow(100)),
         {}, 1.00, {"UnitsProduced": "6000.00"}),
    # ---- Weak link ----------------------------------------------------------
    Case("EachBlocksAvailability", "weak link",
         "The weak-link table gives each block its own availability and reliability.",
         "A down 50-60 of 100: 0.9, and it failed, so reliability 0. B never fails: 1 and 1.",
         series(block("A", 50, 10), block("B", NEVER), system=WEAK),
         {}, 0.90, {"BLOCK_RESULTS A": "0.900000000 0.900000000 0.000000000",
                    "BLOCK_RESULTS B": "1.000000000 1.000000000 1.000000000"}),
    Case("TimeInEachState", "weak link",
         "The state table splits a block's time between running, repair and waiting.",
         "Fails at 50, waits 12, repaired in 5: 83% running, 5% repairing, 12% waiting.",
         series(block("A", 50, 5, sp_type="Custom", stock=0, rso=0, slo=0, eso=1, emer_time=12.0),
                system=WEAK),
         {}, 0.83, {"%Running A": "83.000000 0.000000 0.000000 5.000000 12.000000 0.000000 "
                                  "0.000000 0.000000"}),
    # ---- More rules ---------------------------------------------------------
    Case("TwoCrewsWorkAtOnce", "repair",
         "With two crews, two failures are repaired at the same time.",
         "A 50-60 and B 55-65: both down 55-60, 5 of 100.",
         parallel(1, block("A", 50, 10, **CREW), block("B", 55, 10, **CREW), **crew(2)),
         {"B": "0 Good, 55 Repairing, 65 Good"}, 0.95),
    Case("PmHoldsUntilCrewFree", "maintenance",
         "With defer off, a block due for maintenance stops and waits for the crew.",
         "B has the crew 20-40 and 60-80. A is due at 30 and waits to 40, back at 45. Due again "
         "at 75 and waits to 80, back at 85. Both down 30-40 and 75-80, 15 of 100.",
         parallel(1, block("A", NEVER, 10, **CREW, **pm(30, 5)),
                  block("B", 20, 20, **CREW), **crew()),
         {"A": "0 Good, 30 pmHold, 40 PM, 45 Good, 75 pmHold, 80 PM, 85 Good"}, 0.85),
    Case("PmUsesASpare", "maintenance",
         "Maintenance that needs a spare takes it from the same shelf as repairs.",
         "One spare. Maintenance 30-35 uses it. The 50 life ends at 55 with none left. "
         "Down 5 + 45 = 50 of 100.",
         series(block("A", 50, 10, **SHELF, **pm(30, 5, pm_spare=1)), **pool(1)),
         {"A": "0 Good, 30 PM, 35 Good, 55 Done"}, 0.50),
    Case("PmWaitsForMissionEnd", "maintenance",
         "Maintenance set to avoid missions waits for a phase that is not one.",
         "Due at 30 in a mission phase that ends at 40; done 40-45 in the gap. Due again at 75, "
         "in a mission that lasts to the end. Down 5 of 100.",
         series(block("A", NEVER, 10, **pm(30, 5, pm_mis_defer=1)),
                phases=[{"name": "Fly", "mission": 1, "dist": FIXED, "params": [40.0]},
                        {"name": "Ground", "mission": 0, "dist": FIXED, "params": [20.0]},
                        {"name": "FlyAgain", "mission": 1, "dist": FIXED, "params": [40.0]}]),
         {"System": "0 Green, 40 Red, 45 Green"}, 0.95),
    Case("PmSpareComesDuringAMission", "maintenance",
         "Maintenance whose spare arrives in a mission phase is put off to the next phase that is not one.",
         "Missions 0-50, 70-120 and 140-190. Due at 55 with no spare. One comes at 80, in a mission, so it is done "
         "120-122. Due again 55 later at 177, in a mission, with the spare of 160 in stock: 190-192. Down 4 of 200.",
         series(block("A", NEVER, 10, **SHELF, **pm(55, 2, pm_spare=1, pm_mis_defer=1, pm_req_defer=1)),
                **pool(0, rso=1, new_spares=1, arrive_every=80.0), length=200,
                phases=[{"name": "Fly", "mission": 1, "dist": FIXED, "params": [50.0]},
                        {"name": "Ground", "mission": 0, "dist": FIXED, "params": [20.0]}]),
         {"System": "0 Green, 120 Red, 122 Green, 190 Red, 192 Green"}, 0.98),
    Case("PmOwnSpareComesDuringAMission", "maintenance",
         "The same is true of a block that keeps its own spares.",
         "As above: 120-122 and 190-192. Down 4 of 200.",
         series(block("A", NEVER, 10, sp_type="Custom", stock=0, rso=1, new_spares=1, arrive_every=80.0, eso=0, slo=0,
                      **pm(55, 2, pm_spare=1, pm_mis_defer=1, pm_req_defer=1)), length=200,
                phases=[{"name": "Fly", "mission": 1, "dist": FIXED, "params": [50.0]},
                        {"name": "Ground", "mission": 0, "dist": FIXED, "params": [20.0]}]),
         {"System": "0 Green, 120 Red, 122 Green, 190 Red, 192 Green"}, 0.98),
    Case("PmPutOffGivesItsSpareBack", "maintenance",
         "Maintenance put off for a mission leaves its spare in stock for others.",
         "A's spare comes at 80, in a mission, and goes back. B fails at 85 and takes it, 85-95. A is due again at 120, "
         "with none left. B takes the spare of 160 when it fails at 180, 180-190. That of 240 is there when the "
         "mission ends at 260: A 260-262. One of the two is always up.",
         parallel(1, block("A", NEVER, 10, **SHELF, **pm(55, 2, pm_spare=1, pm_mis_defer=1, pm_req_defer=1)),
                  block("B", 85, 10, **SHELF), **pool(0, rso=1, new_spares=1, arrive_every=80.0), length=270,
                  phases=[{"name": "Fly", "mission": 1, "dist": FIXED, "params": [50.0]},
                          {"name": "Ground", "mission": 0, "dist": FIXED, "params": [20.0]}]),
         {"B": "0 Good, 85 Repairing, 95 Good, 180 Repairing, 190 Good",
          "System": "0 Green, 85 Yellow, 95 Green, 180 Yellow, 190 Green, 260 Yellow, 262 Green"}, 1.00),
    Case("ManualSwitch", "standby",
         "When the automatic switch cannot work, the manual one is used and takes its own time.",
         "The automatic switch never works. A fails at 50; B is on by hand at 56. Down 6 of 100.",
         standby(block("A", 50, 100), block("B", NEVER),
                 switch={"a_prob": 0.0, "auto_time": 1.0, "man_time": 6.0}, group={"autos": 1}),
         {"B": "0 Standby, 56 Good"}, 0.94),
    Case("StandbyCanFailWaiting", "standby",
         "A standby at full stress ages as if running and can fail while it waits.",
         "B fails at 45, back at 55. A fails at 50 with nothing to take over until 55. "
         "Down 5 of 100.",
         standby(block("A", 50, 100), block("B", 45, 10, standby_stress=1.0)),
         {"B": "0 Standby, 45 Repairing, 55 Good", "System": "0 Green, 45 Yellow, 50 Red, 55 Yellow"}, 0.95),
    Case("StandbyBehindANode", "standby",
         "A standby starts when a node ahead of the group goes down.",
         "The preferred path needs both A and B. A fails at 50, so C starts. Never down.",
         model([block("A", 50, 10), block("B", NEVER), block("C", NEVER)],
               [node("N", 2), node("J", 1, cold=1, k_star=1, pr=0, autos=0)],
               ["Start>A", "Start>B", "Start>C", "A>N", "B>N",
                {"from": "N", "to": "J", "cold_pri": 10, "a_prob": 1.0, "auto_time": 0.0},
                {"from": "C", "to": "J", "cold_pri": 20, "a_prob": 1.0, "auto_time": 0.0}, "J>End"]),
         {"C": "0 Standby, 50 Good"}, 1.00),
    Case("ZeroStressPhase", "phases",
         "A block does not age in a phase with no stress.",
         "A uses 40 of 50 by 40, nothing 40-70, and the last 10 by 80. Back at 90. "
         "Down 10 of 100.",
         series(block("A", 50, 10), **phases(("One", 40), ("Two", 30), ("Three", 30)),
                phase_states={"A": ["A: 1.000", "A: 0.000", "A: 1.000"]}),
         {"A": "0 Good, 80 Repairing, 90 Good"}, 0.90),
    Case("EndsAfterTwoCycles", "run control",
         "A run set to a number of cycles repeats its phases that many times.",
         "One cycle is 30 + 10 = 40, so two end at 80. A down 50-60, 10 of 80.",
         series(block("A", 50, 10), **phases(("One", 30), ("Two", 10)), length=2,
                system={"termination": "CycleSim"}),
         {"A": "0 Good, 50 Repairing, 60 Good"}, 0.875),
    Case("FailedEventLosesItsPath", "events",
         "An event that fails takes its path away for the whole run.",
         "E fails at 0, leaving only A. A down 50-60, 10 of 100.",
         model([block("A", 50, 10)], [node("J")], ["Start>A", "Start>E", "A>J", "E>J", "J>End"],
               events=[{"name": "E", "dist": FIXED, "failVal": 0.0}]),
         {"System": "0 Yellow, 50 Red, 60 Yellow"}, 0.90),
    Case("HierarchyInHierarchy", "hierarchy",
         "A failure inside a hierarchy inside a hierarchy reaches the system.",
         "A, two levels down, is down 50-60. Down 10 of 100.",
         model([block("A", 50, 10, parent=2)],
               [{"id": 11, "name": "In", "type": 4, "parent": 1},
                {"id": 12, "name": "Out", "type": 5, "parent": 1},
                {"id": 21, "name": "In2", "type": 4, "parent": 2},
                {"id": 22, "name": "Out2", "type": 5, "parent": 2}],
               ["Start>H", "In>H2", "In2>A", "A>Out2", "H2>Out", "H>End"],
               hierarchies=[{"id": 1, "name": "H", "in_id": 11, "out_id": 12},
                            {"id": 2, "name": "H2", "in_id": 21, "out_id": 22, "parent": 1,
                             "level": 2}]),
         {"System": "0 Green, 50 Red, 60 Green"}, 0.90),
    Case("IdleWhileHierarchyDown", "hierarchy",
         "A block can follow a hierarchy, and goes idle when that is down.",
         "Inside H one of A and B is needed. A down 50-70, B 60-80, so H is down 60-70 and C "
         "is idle then. Down 10 of 100.",
         boxed(block("A", 50, 20), block("B", 60, 20),
               block("C", NEVER, 10, **depends("RBDHier", 12, idle=100)),
               ["Start>H", "H>C", "C>End"]),
         {"C": "0 Good, 60 Idle, 70 Good"}, 0.90),
    Case("FailureIntoTwoBranches", "hierarchy",
         "A block feeding a hierarchy takes down every branch inside it.",
         "A feeds H, where B and C are side by side and never fail. A down 50-60, 10 of 100.",
         boxed(block("B", NEVER), block("C", NEVER), block("A", 50, 10),
               ["Start>A", "A>H", "H>End"]),
         {"System": "0 Green, 50 Red, 60 Green"}, 0.90),
    Case("FailurePastASplitHierarchy", "hierarchy",
         "A block feeding a hierarchy takes down every path that leaves it.",
         "J needs two of three paths. A feeds H, whose exit splits at S into two of them: "
         "through B, and straight on. C is the third. A down 50-60 leaves only C. "
         "Down 10 of 100.",
         model([block("A", 50, 10), block("B", NEVER), block("C", NEVER)],
               [{"id": 11, "name": "In", "type": 4, "parent": 1},
                {"id": 12, "name": "Out", "type": 5, "parent": 1}, node("F"), node("S"),
                node("J", 2)],
               ["Start>F", "F>A", "F>C", "A>H", "In>E", "E>Out", "H>S", "S>B", "B>J", "S>J",
                "C>J", "J>End"],
               events=[{"name": "E", "dist": FIXED, "failVal": 1.0, "parent": 1}],
               hierarchies=[{"id": 1, "name": "H", "in_id": 11, "out_id": 12}]),
         {"System": "0 Green, 50 Red, 60 Green"}, 0.90,
         raptor7_wrong="It passes the failure down the first path only, so the system stays up "
                       "and availability reads 1. Only C is left, so J cannot be up (issue 764)."),
    Case("BothFailAndShareACrew", "combined",
         "A failure caused by another block joins the queue for the crew behind it.",
         "A fails at 50 and takes B with it. A is repaired 50-60, then B 60-80. Both down 50-60.",
         parallel(1, block("A", 50, 10, **CREW),
                  block("B", NEVER, 20, **CREW, **depends("RBDBlock", 1, fail=100)), **crew()),
         {"A": "0 Good, 50 Repairing, 60 Good",
          "B": "0 Good, 50 RepHold, 60 Repairing, 80 Good"}, 0.90),
    Case("CannotFailInMaintenance", "combined",
         "A block already down for maintenance does not fail with another.",
         "B is in maintenance 45-55 when A fails at 50. B is back at 55. Both down 50-55.",
         parallel(1, block("A", 50, 10),
                  block("B", NEVER, 20, **pm(45, 10), **depends("RBDBlock", 1, fail=100))),
         {"B": "0 Good, 45 PM, 55 Good"}, 0.95),
    Case("RepairedIntoIdle", "combined",
         "A block repaired while the one it follows is down goes idle, not back to work.",
         "B is down 45-55. A is down 50-60, so B idles 55-60. Down 45-60, 15 of 100.",
         series(block("A", 50, 10), block("B", 45, 10, **depends("RBDBlock", 1, idle=100))),
         {"B": "0 Good, 45 Repairing, 55 Idle, 60 Good"}, 0.85),
    # ---- Cases the fault trial asked for (tools/fault_trial.py) --------------
    Case("ShelfEmergencyOrder", "spares",
         "An empty shelf with emergency ordering orders one spare when a block asks.",
         "Fails at 50; the spare arrives at 62; repaired by 67. The spare is 20 and its "
         "shipping 30: 50. It is used as it arrives, so it never rests on the shelf. "
         "Down 17 of 100.",
         series(block("A", 50, 5, **SHELF, **priced()), system=COST,
                **pool(0, eso=1, emer_time=12.0, spare_cost=20.0, emer_ship_cost=30.0)),
         {"A": "0 Good, 50 RepHold, 62 Repairing, 67 Good"}, 0.83,
         {"Grand_Total": "50.00", "SparePool_Sparing_Information Shelf": "0 1 0 0.00 0 0 1"}),
    Case("ShelfOrdersABatch", "spares",
         "A shelf down to its order level orders its set quantity at once.",
         "Stock 1, order 2 at level 0, lead time 30. A uses the spare at 40 and is back at 45. "
         "Two arrive at 70. A fails at 85, uses one, and is back at 90. Three spares bought at "
         "20: 60. Down 10 of 100.",
         series(block("A", 40, 5, **SHELF, **priced()), system=COST,
                **pool(1, slo=1, level=0, quan=2, slo_time=30.0, spare_cost=20.0,
                       emer_ship_cost=0.0)),
         {"A": "0 Good, 40 Repairing, 45 Good, 85 Repairing, 90 Good"}, 0.90,
         {"Grand_Total": "60.00"}),
    Case("RoutineBatchCost", "cost",
         "A block's own routine delivery is paid for by the number in it.",
         "One delivery of 3 at 60, at 20 each: 60.",
         series(block("A", NEVER, 5, sp_type="Custom", stock=0, rso=1, new_spares=3,
                      arrive_every=60.0, eso=0, slo=0, **priced(per_spare_cost=20.0)), system=COST),
         {}, 1.00, {"Grand_Total": "60.00"}),
    Case("ReorderBatchCost", "cost",
         "A block's own stock order is paid for by the number in it.",
         "One in stock at 20, used at 50. That orders 3, which arrive at 60: 20 + 60 = 80.",
         series(block("A", 50, 5, sp_type="Custom", stock=1, rso=0, eso=0, slo=1, level=0, quan=3,
                      slo_time=10.0, **priced(per_spare_cost=20.0)), system=COST),
         {}, 0.95, {"Grand_Total": "80.00"}),
    Case("ShelfStockOverTime", "spares",
         "The spare table gives a shelf's least, average, most and last stock.",
         "Two in stock. A takes one at 50, and a delivery adds one at 80: 2 for 50 hours, 1 for "
         "30, 2 for 20 is an average of 1.7.",
         series(block("A", 50, 5, **SHELF), **pool(2, rso=1, new_spares=1, arrive_every=80.0)),
         {}, 0.95, {"SparePool_Sparing_Information Shelf": "2 1 1 1.70 2 2 0"}),
    Case("CrewUseOverTime", "repair",
         "The resource table gives a crew pool's least, average and most free, and the waits.",
         "One crew, busy 50-70: free for 80 hours of 100. B had to wait once.",
         parallel(1, block("A", 50, 10, **CREW), block("B", 55, 10, **CREW), **crew()),
         {}, 0.95, {"Resource_Information Crew": "1 0 0.80 1 1 1"}),
    Case("NodeLinkedAndCutByPhase", "phases",
         "A node can be bypassed in one phase and break the path in another.",
         "A never fails. The node is cut 20-30 and 50-60, and linked 10-20, 30-40 and 60-70. "
         "Down 20 of 100.",
         parallel(1, block("A", NEVER),
                  **phases(("P1", 10), ("P2", 10), ("P3", 10), ("P4", 10), ("P5", 10), ("P6", 10),
                           ("P7", 10), ("P8", 30)),
                  phase_states={"J": [1, 0, -1, 0, 1, -1, 0, 1]}),
         {"System": "0 Green, 20 Red, 30 Green, 50 Red, 60 Green"}, 0.80),
    Case("LinkedNodeHidesAFailure", "phases",
         "A failure behind a linked node counts only once the node is needed again.",
         "A is down 30-70. The node is linked 20-40, needed 40-60, cut 60-80 and needed again. "
         "Down 40-80, 40 of 100.",
         parallel(1, block("A", 30, 40),
                  **phases(("One", 20), ("Two", 20), ("Three", 20), ("Four", 20), ("Five", 20)),
                  phase_states={"J": [1, 0, 1, -1, 1]}),
         {"System": "0 Green, 30 Yellow, 40 Red, 80 Green"}, 0.60),
    Case("PhaseCutsAndRestoresFlow", "phases",
         "Cutting a node for one phase takes its flow away for that phase only.",
         "Two paths of 50. One is cut 40-60: 80 hours at 100 and 20 at 50 is 9000.",
         model([block("A", NEVER), block("B", NEVER)],
               [node("J", full_flow=0), node("K", full_flow=0)],
               ["Start>A", "Start>B", limited("A>J", 50), limited("B>K", 50), "J>End", "K>End"],
               system=flow(100), **phases(("One", 40), ("Two", 20), ("Three", 40)),
               phase_states={"J": [1, -1, 1]}),
         {"System": "0 Green"}, 1.00, {"UnitsProduced": "9000.00"}),
    Case("StandbyNeedGrowsByPhase", "standby",
         "A phase that needs more paths starts a standby.",
         "One path is needed to 50 and two after it, so B starts at 50. Never down.",
         standby(block("A", NEVER), block("B", NEVER), **phases(("One", 50), ("Two", 50)),
                 phase_states={"J": [1, 2]}),
         {"B": "0 Standby, 50 Good"}, 1.00),
    Case("KeepsMoreRunningThanNeeded", "standby",
         "A group can keep more paths running than it needs.",
         "One is needed and two are kept running. A fails at 50, so C starts, though B alone "
         "would do. Never down.",
         standby(block("A", 50, 100), block("B", NEVER), block("C", NEVER), group={"k_star": 2}),
         {"B": "0 Good", "C": "0 Standby, 50 Good"}, 1.00),
    Case("ExtraPathIsReplacedAtOnce", "standby",
         "When a group loses its extra path, the next standby starts to switch on straight away.",
         "One is needed and two are kept running. A fails at 50 and C, which needs 8, is on at 58. "
         "So when B fails at 60, C carries on alone. Never down.",
         standby(block("A", 50, 100), block("B", 60, 100), block("C", NEVER),
                 switch={"auto_time": 8.0}, group={"k_star": 2}),
         {"B": "0 Good, 60 Repairing", "C": "0 Standby, 58 Good"}, 1.00),
    Case("SwitchThatCannotWork", "standby",
         "A standby that cannot be switched on is passed over for the next one.",
         "A fails at 50. B's switch never works and has no manual way round it. C's switch "
         "takes 5, so C is on at 55. Down 5 of 100.",
         model([block("A", 50, 100), block("B", NEVER), block("C", NEVER)],
               [node("J", cold=1, k_star=1, pr=0, autos=1)],
               ["Start>A", "Start>B", "Start>C", switched("A", 10), switched("B", 20, works=0.0),
                switched("C", 30, takes=5.0), "J>End"]),
         {"B": "0 Standby", "C": "0 Standby, 55 Good"}, 0.95),
    Case("RepairedBeforeSwitchEnds", "standby",
         "A switch under way is called off when the failed block is back first.",
         "A is down 30-34, 64-68 and from 98. B needs 10 to switch on, so it never starts. "
         "Down 4 + 4 + 2 = 10 of 100.",
         model([block("A", 30, 4), block("B", NEVER)], [node("J", cold=1, k_star=1, pr=0, autos=1)],
               ["Start>A", "Start>B", switched("A", 10), switched("B", 20, takes=10.0), "J>End"]),
         {"A": "0 Good, 30 Repairing, 34 Good, 64 Repairing, 68 Good, 98 Repairing",
          "B": "0 Standby"}, 0.90),
    Case("StandbyFailsWhileSwitching", "standby",
         "A standby that fails while it is being switched on must be switched again once repaired.",
         "A fails at 50 and B's switch starts. B, at full stress, fails at 55 and is back at 60. "
         "It runs from then, but a new switch of 10 must end before it counts, at 70. Down 50-70, "
         "20 of 100.",
         standby(block("A", 50, 100), block("B", 55, 5, standby_stress=1.0),
                 switch={"auto_time": 10.0}, group={"autos": 1}),
         {"B": "0 Standby, 55 Repairing, 60 Good", "System": "0 Green, 50 Red, 70 Yellow"}, 0.80),
    Case("IdleWhileSwitching", "dependency",
         "A block that follows a standby group is idle while the group switches.",
         "A fails at 50 and B is on at 54, so C idles 50-54. Down 4 of 100.",
         model([block("A", 50, 100), block("B", NEVER),
                block("C", NEVER, 10, **depends("RBDNode", 2, idle=100))],
               [{**node("J", cold=1, k_star=1, pr=0, autos=1), "id": 2}],
               ["Start>A", "Start>B", switched("A", 10, takes=4.0), switched("B", 20, takes=4.0),
                "J>C", "C>End"]),
         {"C": "0 Good, 50 Idle, 54 Good"}, 0.96),
    Case("NodeTimeInEachState", "weak link",
         "The node table splits a node's time between up, maintenance and idle.",
         "N follows B, in maintenance 30-40 and 80-90 and idle 50-60 while A is down: 70% up, "
         "20% maintenance, 10% idle. It never failed, so its dependability is 1. One path is "
         "always up.",
         model([block("A", 50, 10),
                block("B", NEVER, 10, **pm(30, 10), **depends("RBDBlock", 1, idle=100)),
                block("C", NEVER)], [node("N"), node("J")],
               ["Start>A", "Start>B", "Start>C", "B>N", "A>J", "N>J", "C>J", "J>End"], system=WEAK),
         {"N": "0 Good, 30 NodePM, 40 Good, 50 Idle, 60 Good, 80 NodePM, 90 Good"}, 1.00,
         {"NODE_RESULTS N": "0.700000000 1.000000000 0.000000000 70.000000 0.000000 0.000000 "
                            "20.000000 0.000000 10.000000"}),
    Case("HierarchyDownEvents", "weak link",
         "The hierarchy table counts maintenance and failures alike as down events.",
         "A, inside H, is in maintenance 45-55 and fails at 60, back at 70. Up 80 hours over two "
         "events is 40 between them, and 20 down over two is 10 each. Dependability leaves out "
         "the maintenance: 80 of 90.",
         model([block("A", 50, 10, **pm(45, 10), parent=1)],
               [{"id": 11, "name": "In", "type": 4, "parent": 1},
                {"id": 12, "name": "Out", "type": 5, "parent": 1}],
               ["Start>H", "In>A", "A>Out", "H>End"], system=WEAK,
               hierarchies=[{"id": 1, "name": "H", "in_id": 11, "out_id": 12}]),
         {"A": "0 Good, 45 PM, 55 Good, 60 Repairing, 70 Good"}, 0.80,
         {"HIERARCHY_RESULTS H": "0.800000000 0.888888889 0.000000000 40.00000 10.000"}),
    Case("FlowSplitsEvenly", "capacity",
         "Equal paths share the flow evenly, in whole units.",
         "100 over three: a third is 33, half of the 67 left is 33.5 and rounds up to 34, and "
         "the last path takes 33. Each could carry 100.",
         branches(("A", {}), ("B", {}), ("C", {})),
         {}, 1.00, {"NodeCapacity ToA": "33 33.00 33 0.33 100 100.00 100 1.00",
                    "NodeCapacity ToB": "34 34.00 34 0.34 100 100.00 100 1.00",
                    "NodeCapacity ToC": "33 33.00 33 0.33 100 100.00 100 1.00"}),
    Case("PreferredPathFillsFirst", "capacity",
         "Flow fills the preferred path before the next one.",
         "A's path carries 60 and B's 80. A gets 60 and B 40. While A is down, 50-60, B gets 80: "
         "9000 + 800 = 9800.",
         branches(("A", {"nom_flow": 60, "max_flow": 60}), ("B", {"nom_flow": 80, "max_flow": 80}),
                  first="A", fails=(50, 10)),
         {}, 1.00, {"UnitsProduced": "9800.00",
                    "NodeCapacity ToA": "0 54.00 60 1.00 0 54.00 60 0.90",
                    "NodeCapacity ToB": "40 44.00 80 0.55 80 80.00 80 1.00"}),
    Case("NominalBeforeMaximum", "capacity",
         "Every path is filled to its nominal flow before any goes above it.",
         "Nominal 30 and 50 take 80 of the 100. The 20 left is shared, 10 each: 40 and 60.",
         branches(("A", {"nom_flow": 30, "max_flow": 80}), ("B", {"nom_flow": 50, "max_flow": 80})),
         {}, 1.00, {"NodeCapacity ToA": "40 40.00 40 0.50 80 80.00 80 1.00",
                    "NodeCapacity ToB": "60 60.00 60 0.75 80 80.00 80 1.00"}),
    Case("RoomLeftIsUsed", "capacity",
         "What one path cannot carry of its even share goes to a path with room.",
         "Each path is offered 50. A's carries 20, so the 30 left goes to B's, 80 in all.",
         branches(("A", {"nom_flow": 20, "max_flow": 20}), ("B", {"nom_flow": 80, "max_flow": 80})),
         {}, 1.00, {"UnitsProduced": "10000.00",
                    "NodeCapacity ToA": "20 20.00 20 1.00 20 20.00 20 1.00",
                    "NodeCapacity ToB": "80 80.00 80 1.00 80 80.00 80 1.00"}),
    Case("RoomLeftIntoOneNode", "capacity",
         "Unequal feeds into one node fill up in the same way.",
         "Each feed is offered 50. The first carries 20 and the second takes the 30 left: "
         "100 for 100 hours is 10000.",
         model([block("A", NEVER), block("B", NEVER)], [node("J", full_flow=0)],
               ["Start>A", "Start>B", limited("A>J", 20), limited("B>J", 80), "J>End"],
               system=flow(100), start=SHARES),
         {}, 1.00, {"UnitsProduced": "10000.00"}),
    Case("FlowTurnedBackGoesElsewhere", "capacity",
         "Flow that a path cannot pass on is offered to the others.",
         "Each path is offered 50. After J only 30 can pass, so 20 goes back and K takes 70. "
         "While C is down, 50-60, J passes nothing and K takes all 100.",
         model([block("A", NEVER), block("B", NEVER), block("C", 50, 10)],
               [node("J", full_flow=0), node("K", full_flow=0), node("L", full_flow=0)],
               ["Start>A", "Start>B", "A>J", "B>K", "J>C", limited("C>L", 30), "L>End", "K>End"],
               system=flow(100), start=SHARES),
         {}, 1.00, {"UnitsProduced": "10000.00",
                    "NodeCapacity J": "0 27.00 30 0.27 100 100.00 100 1.00",
                    "NodeCapacity K": "70 73.00 100 0.73 100 100.00 100 1.00"}),
    Case("LimitSetToAnEvenShare", "capacity",
         "A link set to its even share carries the flow divided by the number of feeds.",
         "Two feeds of 100 / 2 = 50. A down 50-60 loses 50 an hour: 10000 - 500 = 9500.",
         two_feeds(1, -2, block("A", 50, 10), block("B", NEVER)),
         {}, 1.00, {"UnitsProduced": "9500.00"}),
    Case("NothingCanFlow", "capacity",
         "A node that never has a path up shows no flow, no capacity and no usage.",
         "The event never succeeds, so all 100 hours are down and nothing passes J.",
         model([], [node("J", full_flow=0)], ["Start>E", "E>J", "J>End"],
               events=[{"name": "E", "dist": FIXED, "failVal": 0.0}], system=flow(100)),
         {}, 0.00, {"UnitsProduced": "0.00", "NodeCapacity J": "0 0.00 0 0.00 0 0.00 0 0.00"}),
    # ---- Standby in detail ----------------------------------------------------
    Case("LostPathStaysLost", "standby",
         "A path whose switch failed stays lost, even after its block fails and is repaired.",
         "A fails at 40 and B cannot be switched on. B wears at the full rate while it waits, "
         "fails at 60 and is back at 70, but its path is lost. Down 60 of 100.",
         group([block("A", 40, 100), block("B", 60, 10, standby_stress=1.0)],
               [switched("A", 10), switched("B", 20, works=0.0)]),
         {"System": "0 Green, 40 Red"}, 0.40),
    Case("LostSwitchNotAskedAgain", "standby",
         "A switch that failed once is not tried again.",
         "A is down 30-35 and 65-70. B's switch fails at 30, so at 65 only C is asked. C needs 8, "
         "so A is always back first. Down 10 of 100.",
         group([block("A", 30, 5), block("B", NEVER), block("C", NEVER)],
               [switched("A", 10), switched("B", 20, works=0.0), switched("C", 30, takes=8.0)]),
         {"A": "0 Good, 30 Repairing, 35 Good, 65 Repairing, 70 Good", "C": "0 Standby"}, 0.90),
    Case("LostSwitchNotAskedAgainAutosFirst", "standby",
         "Trying automatic switches first does not bring back a switch that failed.",
         "As LostSwitchNotAskedAgain: down 30-35 and 65-70, 10 of 100.",
         group([block("A", 30, 5), block("B", NEVER), block("C", NEVER)],
               [switched("A", 10), switched("B", 20, works=0.0), switched("C", 30, takes=8.0)], autos=1),
         {"A": "0 Good, 30 Repairing, 35 Good, 65 Repairing, 70 Good", "C": "0 Standby"}, 0.90),
    Case("AutomaticSwitchesFirst", "standby",
         "With automatic switches first, a later block that switches by itself beats one switched by hand.",
         "A fails at 50. B needs 6 by hand; C needs 2 by itself and is up at 52. Down 2 of 100.",
         group([block("A", 50, 100), block("B", NEVER), block("C", NEVER)],
               [switched("A", 10), by_hand("B", 20, 6.0), switched("C", 30, takes=2.0)], autos=1),
         {"B": "0 Standby", "C": "0 Standby, 52 Good"}, 0.98),
    Case("OnlyTheSwitchesNeeded", "standby",
         "Only as many switches start as are needed, even when a later block would be quicker.",
         "A fails at 50. Only B starts to switch, and is up at 55. C would have taken 2. Down 5 of 100.",
         group([block("A", 50, 100), block("B", NEVER), block("C", NEVER)],
               [switched("A", 10), switched("B", 20, takes=5.0), switched("C", 30, takes=2.0)], autos=1),
         {"B": "0 Standby, 55 Good", "C": "0 Standby"}, 0.95),
    Case("OnlyTheHandSwitchesNeeded", "standby",
         "Only as many switches are made by hand as are needed.",
         "A fails at 50. Only B is switched, and is up at 55. C would have taken 2. Down 5 of 100.",
         group([block("A", 50, 100), block("B", NEVER), block("C", NEVER)],
               [switched("A", 10), by_hand("B", 20, 5.0), by_hand("C", 30, 2.0)], autos=1),
         {"B": "0 Standby, 55 Good", "C": "0 Standby"}, 0.95),
    Case("HandSwitchSkipsAFailedBlock", "standby",
         "A standby that failed while it waited is passed over.",
         "B wears at the full rate while it waits and fails at 45. A fails at 50 and C is on by "
         "hand at 55. Down 5 of 100.",
         group([block("A", 50, 100), block("B", 45, 100, standby_stress=1.0), block("C", NEVER)],
               [switched("A", 10), by_hand("B", 20, 5.0), by_hand("C", 30, 5.0)], autos=1),
         {"B": "0 Standby, 45 Repairing", "C": "0 Standby, 55 Good"}, 0.95),
    Case("SwitchTowardsTheExtraPath", "standby",
         "A switch under way carries on while the group has fewer paths than it keeps running.",
         "One is needed and two are kept running. A fails at 40, so C starts to switch. B fails at "
         "42. A is back at 45, which would be enough, but C still comes on at 48. "
         "Down 42-45, 3 of 100.",
         group([block("A", 40, 5), block("B", 42, 100), block("C", NEVER)],
               [switched("A", 10, takes=8.0), switched("B", 20, takes=8.0), switched("C", 30, takes=8.0)],
               k_star=2),
         {"C": "0 Standby, 48 Good"}, 0.97),
    Case("SwitchingBlockIgnoresItsGroup", "standby",
         "A block that is switching on does not go idle with the group it is joining.",
         "A fails at 50 and B, which idles when the group is down, needs 8 to switch on. C fails at "
         "54 while it waits. B is still up at 58. Down 8 of 100.",
         group([block("A", 50, 100), block("B", NEVER, **depends("RBDNode", 20, idle=100)),
                block("C", 54, 100, standby_stress=1.0)],
               [switched("A", 10, takes=8.0), switched("B", 20, takes=8.0), switched("C", 30, takes=8.0)]),
         {"B": "0 Standby, 58 Good"}, 0.92),
    Case("EventAsAStandbyPath", "standby",
         "A successful event can be one of the paths into a standby group.",
         "The event succeeds at the start and lasts. When A fails at 50 the event's path is there. "
         "Never down.",
         group([block("A", 50, 10)], [switched("A", 10), switched("E", 20)],
               events=[{"name": "E", "dist": FIXED, "failVal": 1.0}]),
         {"A": "0 Good, 50 Repairing, 60 Standby"}, 1.00),
    Case("FollowerWaitsOnStandby", "standby",
         "A block that follows a waiting block waits with it, and so does the node after it.",
         "The event carries the group from 40. A is back at 45 and waits, so B, back at 50, waits "
         "too. N is up 30, down 20 and on standby 50. Standby counts as available, 80 of 100, but "
         "not towards dependability, 30 of 50. The group is never down.",
         model([block("A", 40, 5), block("B", 30, 20, **depends("RBDBlock", 1, idle=100))],
               [node("N"), node("J", cold=1, k_star=1, pr=0, autos=0)],
               ["Start>A", "Start>B", "Start>E", "B>N", switched("A", 10), switched("N", 20),
                switched("E", 30), "J>End"],
               events=[{"name": "E", "dist": FIXED, "failVal": 1.0}], system=WEAK),
         {"A": "0 Good, 40 Repairing, 45 Standby", "B": "0 Good, 30 Repairing, 50 Standby",
          "N": "0 Good, 30 Bad, 50 Standby"}, 1.00,
         {"NODE_RESULTS N": "0.800000000 0.600000000 0.000000000 30.000000 0.000000 20.000000 "
                            "0.000000 50.000000 0.000000"}),
    Case("SwitchFailureInsideAHierarchy", "standby",
         "A failed switch inside a hierarchy counts as a failure there.",
         "A is down 50-60 and B cannot be switched on. A goes straight back to work, but H stays "
         "Yellow. Down 10 of 100.",
         model([block("A", 50, 10, parent=1), block("B", NEVER, parent=1)],
               [node("J", cold=1, k_star=1, pr=0, autos=0, parent=1),
                {"id": 11, "name": "In", "type": 4, "parent": 1},
                {"id": 12, "name": "Out", "type": 5, "parent": 1}],
               ["Start>H", "In>A", "In>B", switched("A", 10), switched("B", 20, works=0.0),
                "J>Out", "H>End"], system=WEAK,
               hierarchies=[{"id": 1, "name": "H", "in_id": 11, "out_id": 12}]),
         {"System": "0 Green, 50 Red, 60 Yellow"}, 0.90),
    Case("GroupInMaintenance", "standby",
         "A group that is short only because of maintenance counts as in maintenance, not failed.",
         "Both are needed. A is maintained 50-60 and B idles with the group. Down 10 of 100.",
         group([block("A", NEVER, 10, **pm(50, 10)), block("B", NEVER, **depends("RBDNode", 20, idle=100))],
               [switched("A", 10), switched("B", 20)], k=2, k_star=2),
         {"J": "0 Good, 50 NodePM, 60 Good", "B": "0 Good, 50 Idle, 60 Good"}, 0.90),
    Case("GroupIdle", "standby",
         "A group that is short only because a path is idle is itself idle.",
         "Both are needed. C, after the group, is down 50-60 and A idles with it. Down 10 of 100.",
         model([block("A", NEVER, 10, **depends("RBDBlock", 3, idle=100)), block("B", NEVER),
                block("C", 50, 10)], [node("J", 2, cold=1, k_star=2, pr=0, autos=0)],
               ["Start>A", "Start>B", switched("A", 10), switched("B", 20), "J>C", "C>End"]),
         {"J": "0 Good, 50 Idle, 60 Good", "A": "0 Good, 50 Idle, 60 Good"}, 0.90),
    Case("PhasesKeepTheExtraPath", "standby",
         "A group whose need is set by phase still keeps its extra path running.",
         "One is needed and two are kept running in both phases, so B runs from the start and is "
         "down 80-90. A is down 60-70. Never down.",
         standby(block("A", 60, 10), block("B", 80, 10), group={"k_star": 2},
                 phase_states={"J": [1, 1]}, **phases(("One", 50), ("Two", 50))),
         {"B": "0 Good, 80 Repairing, 90 Good"}, 1.00),
    Case("BackFromACutNeedsASwitch", "standby",
         "A block that a phase cut must be switched on again when its phase brings it back.",
         "Both are needed and A is cut 40-70. No switch works, so A cannot rejoin at 70 and the "
         "group stays down. Down 60 of 100.",
         standby(block("A", NEVER), block("B", NEVER), k=2, switch={"a_prob": 0.0},
                 phase_states={"A": ["A: 1.000", "C: 1.000", "A: 1.000"]},
                 **phases(("One", 40), ("Two", 30), ("Three", 30))),
         {"System": "0 Green, 40 Red"}, 0.40),
    Case("CutOutlastsIdle", "standby",
         "A block that a phase cuts stays cut when its group goes down.",
         "A, which idles when the group is down, is cut at 40. B needs 8 to switch on and is up at "
         "48. Down 8 of 100.",
         group([block("A", NEVER, 10, **depends("RBDNode", 20, idle=100)), block("B", NEVER)],
               [switched("A", 10, takes=8.0), switched("B", 20, takes=8.0)],
               phase_states={"A": ["A: 1.000", "C: 1.000"]}, **phases(("One", 40), ("Two", 60))),
         {"A": "0 Good, 40 Cut", "B": "0 Standby, 48 Good"}, 0.92),
    Case("SwitchTimesBelowOne", "standby",
         "A switch that takes less than one unit of time still takes that time.",
         "A fails at 50 and B is on by itself at 50.5. B fails at 70.5 and C is on by hand at 71. "
         "Down 0.5 + 0.5 = 1 of 100.",
         group([block("A", 50, 100), block("B", 20, 100), block("C", NEVER)],
               [switched("A", 10), switched("B", 20, takes=0.5), by_hand("C", 30, 0.5)], autos=1),
         {"B": "0 Standby, 50.5 Good, 70.5 Repairing", "C": "0 Standby, 71 Good"}, 0.99),
    Case("WearsSlowlyOnceSwitchedOff", "standby",
         "A block sent back to standby wears at its standby rate from then on.",
         "A comes first and is down 0.25-0.5 and from 0.75. B wears at half rate while it waits: "
         "0.125 by 0.25, 0.375 by 0.5, 0.5 by 0.75. Its life of 0.6 ends at 0.85. Down 0.15 of 1.",
         standby(block("A", 0.25, 0.25), block("B", 0.6, 1.0, standby_stress=0.5),
                 group={"pr": 1}, length=1.0),
         {"B": "0 Standby, 0.25 Good, 0.5 Standby, 0.75 Good, 0.85 Repairing"}, 0.85),
    # ---- Hierarchy counts -----------------------------------------------------
    Case("NodeInsideAHierarchy", "weak link",
         "A node inside a hierarchy does not add to its down events.",
         "HierarchyDownEvents with a node after A: still up 80 over two events, 40 between them, "
         "and 20 down over two, 10 each.",
         model([block("A", 50, 10, **pm(45, 10), parent=1)],
               [{"id": 11, "name": "In", "type": 4, "parent": 1}, node("M", parent=1),
                {"id": 12, "name": "Out", "type": 5, "parent": 1}],
               ["Start>H", "In>A", "A>M", "M>Out", "H>End"], system=WEAK,
               hierarchies=[{"id": 1, "name": "H", "in_id": 11, "out_id": 12}]),
         {"A": "0 Good, 45 PM, 55 Good, 60 Repairing, 70 Good"}, 0.80,
         {"HIERARCHY_RESULTS H": "0.800000000 0.888888889 0.000000000 40.00000 10.000"}),
    # ---- Flow in detail -------------------------------------------------------
    Case("PreferenceSeenPastANode", "capacity",
         "A preferred path stays preferred when its limit lies beyond a node that only passes flow on.",
         "B is preferred and can deliver 60 past N, so A gets the other 40.",
         model([block("A", NEVER), block("B", NEVER)],
               [node("J", full_flow=0), node("N"), node("K", full_flow=0)],
               [{"from": "Start", "to": "A", "cap_pri": 2}, {"from": "Start", "to": "B", "cap_pri": 1},
                limited("A>J", 80), "B>N", limited("N>K", 60), "J>End", "K>End"],
               system=flow(100), start=SHARES),
         {}, 1.00, {"NodeCapacity J": "40 40.00 40 0.50 80 80.00 80 1.00",
                    "NodeCapacity K": "60 60.00 60 1.00 60 60.00 60 1.00"}),
    Case("ForkFillsInOrder", "capacity",
         "A fork beyond a node that only passes flow on fills its branches in the order drawn.",
         "C's branch takes all it can, 60, and D's takes the other 40.",
         model([block("A", NEVER), block("C", NEVER), block("D", NEVER)],
               [node("N"), node("K", full_flow=0), node("L", full_flow=0)],
               ["Start>A", "A>N", "N>C", "N>D", limited("C>K", 60), limited("D>L", 80),
                "K>End", "L>End"], system=flow(100)),
         {}, 1.00, {"NodeCapacity K": "60 60.00 60 1.00 60 60.00 60 1.00",
                    "NodeCapacity L": "40 40.00 40 0.50 80 80.00 80 1.00"}),
    Case("OneWayOnIsEnough", "capacity",
         "A node with one of its two ways on open still passes flow.",
         "C is down 50-60 but the flow goes through D: 100 for 100 hours is 10000.",
         model([block("A", NEVER), block("C", 50, 10), block("D", NEVER)],
               [node("J", full_flow=0), node("K", full_flow=0), node("L", full_flow=0)],
               ["Start>A", "A>J", "J>C", "J>D", "C>K", "D>L", "K>End", "L>End"], system=flow(100)),
         {}, 1.00, {"UnitsProduced": "10000.00"}),
    Case("OneUnitIsNotSplit", "capacity",
         "One unit of flow goes to one path.",
         "Half a unit rounds up, so the first path takes it: 1 for 100 hours is 100.",
         half_each(1),
         {}, 1.00, {"UnitsProduced": "100.00", "NodeCapacity J": "1 1.00 1 1.00 1 1.00 1 1.00",
                    "NodeCapacity K": "0 0.00 0 0.00 1 1.00 1 1.00"}),
    Case("SixUnitsSplitInHalf", "capacity",
         "Two equal paths take half each, however small the flow.",
         "6 over two is 3 each.",
         half_each(6),
         {}, 1.00, {"NodeCapacity J": "3 3.00 3 0.50 6 6.00 6 1.00",
                    "NodeCapacity K": "3 3.00 3 0.50 6 6.00 6 1.00"}),
    Case("OneUnitTurnedBack", "capacity",
         "Even a single unit that a node cannot pass on is lost.",
         "Two feeds bring 100 and 99 can go on: 99 for 100 hours is 9900.",
         model([block("A", NEVER), block("B", NEVER), block("C", NEVER)],
               [node("J", full_flow=0), node("K", full_flow=0)],
               ["Start>A", "Start>B", "A>J", "B>J", "J>C", limited("C>K", 99), "K>End"],
               system=flow(100), start=SHARES),
         {}, 1.00, {"UnitsProduced": "9900.00"}),
    Case("RoomLeftIsShared", "capacity",
         "What one path cannot carry is shared evenly by the others.",
         "33, 34 and 33 are offered and C takes 10. The 23 left splits into 12 and 11: 45, 45 and 10.",
         branches(("A", {}), ("B", {}), ("C", {"nom_flow": 10, "max_flow": 10})),
         {}, 1.00, {"NodeCapacity ToA": "45 45.00 45 0.45 100 100.00 100 1.00",
                    "NodeCapacity ToB": "45 45.00 45 0.45 100 100.00 100 1.00",
                    "NodeCapacity ToC": "10 10.00 10 1.00 10 10.00 10 1.00"}),
    Case("NoFlowIntoADownNode", "capacity",
         "A path into a node that is down gets no flow.",
         "K also needs an event that never happens, so C gets nothing and A and B share the 100.",
         model([block("C", NEVER), block("A", NEVER), block("B", NEVER)],
               [node("K", 2, full_flow=0), node("J", full_flow=0), node("L", full_flow=0)],
               ["Start>C", "Start>E", "Start>A", "Start>B", "C>K", "E>K", "A>J", "B>L",
                "K>End", "J>End", "L>End"],
               events=[{"name": "E", "dist": FIXED, "failVal": 0.0}], system=flow(100), start=SHARES),
         {}, 1.00, {"NodeCapacity J": "50 50.00 50 0.50 100 100.00 100 1.00",
                    "NodeCapacity L": "50 50.00 50 0.50 100 100.00 100 1.00"}),
    Case("FlowStraightToTheEnd", "capacity",
         "A path that meets no limit takes whatever a limited one leaves.",
         "Each path is offered 50. A's carries 30 and B's leads straight to the End, so it takes 70: "
         "100 for 100 hours is 10000.",
         model([block("A", NEVER), block("B", NEVER)], [node("J", full_flow=0)],
               ["Start>A", "Start>B", limited("A>J", 30), "J>End", "B>End"],
               system=flow(100), start=SHARES),
         {}, 1.00, {"UnitsProduced": "10000.00",
                    "NodeCapacity J": "30 30.00 30 1.00 30 30.00 30 1.00"}),
    # ---- What a phase or an event does from the start --------------------------
    Case("PhaseChangeNearTheEnd", "phases",
         "A phase that begins just before the run ends still counts.",
         "A is cut from 99.5. Down 0.5 of 100.",
         series(block("A", NEVER), **phases(("One", 99.5), ("Two", 50)),
                phase_states={"A": ["A: 1.000", "C: 1.000"]}),
         {"System": "0 Green, 99.5 Red"}, 0.995),
    Case("HierarchyBypassedFirst", "phases",
         "A hierarchy bypassed in the first phase cannot bring the system down in it.",
         "A, alone in H, is down 20-30, 50-60 and 80-90. H is bypassed to 40, so only the last "
         "two count: 20 of 100.",
         one_in_box(block("A", 20, 10), [0, 1]),
         {"System": "0 Green, 20 Yellow, 30 Green, 50 Red, 60 Green, 80 Red, 90 Green"}, 0.80),
    Case("HierarchyCutFirst", "phases",
         "A hierarchy cut in the first phase breaks the path from the start.",
         "Nothing fails. H is cut to 40. Down 40 of 100.",
         one_in_box(block("A", NEVER), [-1, 1]),
         {"System": "0 Red, 40 Green"}, 0.60),
    Case("EventBypassedFirst", "phases",
         "An event bypassed in the first phase does its harm when it is first used.",
         "E always fails, but is bypassed to 40. Down 40-100, 60 of 100.",
         model([], [], ["Start>E", "E>End"], events=[{"name": "E", "dist": FIXED, "failVal": 0.0}],
               **phases(("One", 40), ("Two", 60)), phase_states={"E": ["L: 0.0", "A: 0.0"]}),
         {"System": "0 Green, 40 Red"}, 0.40),
    Case("FollowsAFailedEvent", "dependency",
         "A block that follows an event is idle from the start when the event fails.",
         "E fails at 0, so B is idle for the whole run. C keeps the system up.",
         model([block("B", NEVER, 10, **depends("RBDEvent", 1, idle=100)), block("C", NEVER)],
               [node("J")], ["Start>E", "Start>B", "Start>C", "E>J", "B>J", "C>J", "J>End"],
               events=[{"id": 1, "name": "E", "dist": FIXED, "failVal": 0.0}]),
         {"B": "0 Idle"}, 1.00),
    Case("TriggerPartUsed", "maintenance",
         "A trigger that starts part-used fires early once, then at its full interval.",
         "10 of the 35 is used, so it fires at 25, 60 and 95, with 5 of maintenance each time. "
         "Down 15 of 100.",
         series(block("A", NEVER, 10, **pm(20, 5, pm_triggered=1, pm_trig="T")),
                triggers=[{"name": "T", "init_used": 10.0, "dist": FIXED,
                           "params": [35.0, 0.0, 0.0], "repeats": 1}]),
         {"A": "0 Good, 25 PM, 30 Good, 60 PM, 65 Good, 95 PM"}, 0.85),
    Case("HierarchyDegraded", "weak link",
         "A hierarchy is Yellow while something in it is down that it can stand.",
         "Inside H one of A and B is needed. A down 50-60: Yellow 10%, Green 90%.",
         boxed(block("A", 50, 10), block("B", NEVER), block("C", NEVER),
               ["Start>H", "H>C", "C>End"], system=WEAK),
         {"System": "0 Green, 50 Yellow, 60 Green"}, 1.00,
         {"HIERARCHY_RESULTS %Yellow H": "90.000000 10.000000 0.000000 0.000000 0.000000 0.000000"}),
    # ---- Maintenance that has to wait, and what a run counts --------------------
    Case("SpareForMaintenanceComesLater", "maintenance",
         "A block told to keep running until its maintenance spare comes does so.",
         "Deliveries at 40 and 80. Due at 30, done 40-45; due again at 75, done 80-85. "
         "Down 10 of 100, two spares used.",
         series(block("A", NEVER, 10, **pm(30, 5, pm_spare=1, pm_req_defer=1), sp_type="Custom",
                      stock=0, rso=1, new_spares=1, arrive_every=40.0, eso=0, slo=0)),
         {"A": "0 Good, 30 pmReqDefer, 40 PM, 45 Good, 75 pmReqDefer, 80 PM, 85 Good"}, 0.90,
         {"Spare_Utilization A": "0 Custom 2"}),
    Case("MaintenanceOrdersAnEmergencySpare", "maintenance",
         "Maintenance with an empty shelf orders an emergency spare each time it is due.",
         "An emergency spare takes 10. Due at 30, held to 40, done at 45. Due again at 75, held "
         "to 85, done at 90. Down 30 of 100.",
         series(block("A", NEVER, 10, **SHELF, **pm(30, 5, pm_spare=1)),
                **pool(0, eso=1, emer_time=10.0)),
         {"A": "0 Good, 30 pmHold, 40 PM, 45 Good, 75 pmHold, 85 PM, 90 Good"}, 0.70,
         {"Spare_Utilization A": "0 Shelf 2"}),
    Case("NotMaintainedDuringAMission", "dependency",
         "Maintenance set to avoid missions is not done early when another block goes down.",
         "The whole run is a mission. B is past its threshold when A fails at 50, but carries on "
         "and fails at 80. Down 50-60 and 80-90, 20 of 100.",
         series(block("A", 50, 10),
                block("B", 80, 10, **pm(500, 5, pm_refresh=1, pm_mis_defer=1),
                      **depends("RBDBlock", 1, maintain=100, dep_pm_thresh=50.0)),
                **phases(("Fly", 200))),
         {"B": "0 Good, 80 Repairing, 90 Good"}, 0.80),
    Case("TriggerAlreadyUsedUp", "maintenance",
         "A trigger that starts with its whole interval used fires at once.",
         "40 of the 35 is used. It fires at the start, then every 35, with 5 of maintenance each "
         "time. Down 15 of 100.",
         series(block("A", NEVER, 10, **pm(20, 5, pm_triggered=1, pm_trig="T")),
                triggers=[{"name": "T", "init_used": 40.0, "dist": FIXED,
                           "params": [35.0, 0.0, 0.0], "repeats": 1}]),
         {"A": "0 Good, 1e-05 PM, 5.00001 Good, 35 PM, 40 Good, 70 PM, 75 Good"}, 0.85),
    Case("StatisticsStartAfterACycle", "run control",
         "A run that ends on cycles can leave the first ones out of its statistics.",
         "One cycle is 40. Three end at 120, and counting starts after the first. A is down 50-60 "
         "and 110-120, 20 of 80.",
         series(block("A", 50, 10), **phases(("One", 30), ("Two", 10)), length=3,
                system={"termination": "CycleSim", "start_stats": 1.0}),
         {"A": "0 Good, 50 Repairing, 60 Good, 110 Repairing"}, 0.75),
    Case("HierarchyDownAtTheEnd", "weak link",
         "A hierarchy still down when the run ends has had one down event.",
         "A, alone in H, fails at 95. One event: 95 up and 5 down.",
         model([block("A", 95, 10, parent=1)],
               [{"id": 11, "name": "In", "type": 4, "parent": 1},
                {"id": 12, "name": "Out", "type": 5, "parent": 1}],
               ["Start>H", "In>A", "A>Out", "H>End"], system=WEAK,
               hierarchies=[{"id": 1, "name": "H", "in_id": 11, "out_id": 12}]),
         {"System": "0 Green, 95 Red"}, 0.95,
         {"HIERARCHY_RESULTS H": "0.950000000 0.950000000 0.000000000 95.00000 5.0000"}),
    Case("MissionBeginsWithoutTheNode", "weak link",
         "A node that is down when a mission begins has not made that mission.",
         "Missions run 0-30 and 40-80. A is down 35-50, so N makes the first and not the second: "
         "a reliability of a half. Down 15 of 80.",
         model([block("A", 35, 15)], [node("N")], ["Start>A", "A>N", "N>End"], length=80, system=WEAK,
               phases=[{"name": "Fly", "mission": 1, "dist": FIXED, "params": [30.0]},
                       {"name": "Ground", "mission": 0, "dist": FIXED, "params": [10.0]},
                       {"name": "FlyAgain", "mission": 1, "dist": FIXED, "params": [40.0]}]),
         {"A": "0 Good, 35 Repairing, 50 Good"}, 0.8125,
         {"NODE_RESULTS N": "0.812500000 0.812500000 0.500000000 81.250000 0.000000 18.750000 "
                            "0.000000 0.000000 0.000000"}),
    # ---- More than one change, and small numbers -------------------------------
    Case("EventCutAndBypassedInTurn", "phases",
         "An event can be cut and bypassed again and again.",
         "E is cut in the first and third quarters and bypassed in the others. Down 50 of 100.",
         model([], [], ["Start>E", "E>End"], events=[{"name": "E", "dist": FIXED, "failVal": 1.0}],
               **phases(("One", 25), ("Two", 25), ("Three", 25), ("Four", 25)),
               phase_states={"E": ["C: 0.0", "L: 0.0", "C: 0.0", "L: 0.0"]}),
         {"System": "0 Red, 25 Green, 50 Red, 75 Green"}, 0.50),
    Case("BlockAndNodeReturnTogether", "phases",
         "A phase can bring back a block and the node after it at the same instant.",
         "Both are cut to 40 and in use after it. Down 40 of 100.",
         model([block("A", NEVER)], [node("J")], ["Start>A", "A>J", "J>End"],
               **phases(("One", 40), ("Two", 60)), phase_states={"A": ["C: 1.000", "A: 1.000"], "J": [-1, 1]}),
         {"A": "0 Cut, 40 Good", "System": "0 Red, 40 Green"}, 0.60),
    Case("TriggerFasterThanOne", "maintenance",
         "A trigger's interval can be shorter than one unit.",
         "It fires at 0.5, 1 and 1.5, with 0.1 of maintenance each time. Down 0.3 of 1.8.",
         series(block("A", NEVER, 10, **pm(20, 0.1, pm_triggered=1, pm_trig="T")), length=1.8,
                triggers=[{"name": "T", "init_used": 0.0, "dist": FIXED, "params": [0.5, 0.0, 0.0],
                           "repeats": 1}]),
         {"A": "0 Good, 0.5 PM, 0.6 Good, 1 PM, 1.1 Good, 1.5 PM, 1.6 Good"}, 0.833333333),
    Case("NodeStartsTheNextMissionAfresh", "weak link",
         "A node that spoils one mission can still make the next.",
         "Missions run 0-30 and 40-55. A is down 25-35, so N spoils the first and makes the second: "
         "a reliability of a half. Down 10 of 55.",
         model([block("A", 25, 10)], [node("N")], ["Start>A", "A>N", "N>End"], length=55, system=WEAK,
               phases=[{"name": "Fly", "mission": 1, "dist": FIXED, "params": [30.0]},
                       {"name": "Ground", "mission": 0, "dist": FIXED, "params": [10.0]},
                       {"name": "FlyAgain", "mission": 1, "dist": FIXED, "params": [40.0]}]),
         {"A": "0 Good, 25 Repairing, 35 Good"}, 0.818181818,
         {"NODE_RESULTS N": "0.818181818 0.818181818 0.500000000 81.818182 0.000000 18.181818 "
                            "0.000000 0.000000 0.000000"}),
    Case("DeferredMaintenanceOrderIsSettled", "spares",
         "An emergency spare ordered for deferred maintenance is off the books once it arrives.",
         "A's maintenance at 30 finds the shelf empty, so A runs on. The emergency spare comes at 42 "
         "and A is worked on 42-47. The delivery at 50 is free for B at 60, so nothing more is ordered.",
         parallel(1, block("A", NEVER, 10, **SHELF, **pm(30, 5, pm_spare=1, pm_req_defer=1)),
                  block("B", 60, 5, **SHELF), length=70,
                  **pool(0, eso=1, emer_time=12.0, rso=1, new_spares=1, arrive_every=50.0)),
         {"A": "0 Good, 30 pmReqDefer, 42 PM, 47 Good", "B": "0 Good, 60 Repairing, 65 Good"}, 1.00),
    Case("WaitingMaintenanceOrderIsSettled", "spares",
         "An emergency spare ordered for maintenance that waits is off the books once it arrives.",
         "As above, but A stops at 30 and waits for the spare: down 30-47. B is up until 60 and A is "
         "back by then, so the system never stops.",
         parallel(1, block("A", NEVER, 10, **SHELF, **pm(30, 5, pm_spare=1)),
                  block("B", 60, 5, **SHELF), length=70,
                  **pool(0, eso=1, emer_time=12.0, rso=1, new_spares=1, arrive_every=50.0)),
         {"A": "0 Good, 30 pmHold, 42 PM, 47 Good", "B": "0 Good, 60 Repairing, 65 Good"}, 1.00),
    Case("PhasesRepeatInATimedRun", "phases",
         "A timed run repeats its phases and counts the last, unfinished round by phases begun.",
         "One round is 30 + 10 = 40. At 100 two are done and the third is in the first of its two "
         "phases: 2.5 rounds. A is down from 50.",
         series(block("A", 50, 100), **phases(("One", 30), ("Two", 10))),
         {"A": "0 Good, 50 Repairing"}, 0.50),
    # ---- Several blocks changing at the same moment --------------------------
    Case("BackupFailsDuringTheSwitch", "standby",
         "A backup that fails while the switch to it is being made does not take over.",
         "A is down 20-30 and 50-60, and a switch takes 5. B waits warm and fails at 22 and, back from 32, at 54, "
         "each time before the switch is done. Down 20 of 65.",
         standby(block("A", 20), block("B", 22, standby_stress=1.0), switch={"auto_time": 5.0}, length=65),
         {"A": "0 Good, 20 Repairing, 30 Good, 50 Repairing, 60 Good",
          "B": "0 Standby, 22 Repairing, 32 Standby, 54 Repairing, 64 Standby"}, 45 / 65),
    Case("RepairBeatsTheSwitch", "standby",
         "No switch happens when the main block is back by the time the switch is made.",
         "A runs 15 and is down 5: 15-20, 35-40, 55-60. The switch to B also takes 5, so the system is down "
         "each time: 15 of 60. B waits warm and fails at 25 and, back from 30, at 55.",
         standby(block("A", 15, 5), block("B", 25, 5, standby_stress=1.0), switch={"auto_time": 5.0}, length=60),
         {"A": "0 Good, 15 Repairing, 20 Good, 35 Repairing, 40 Good, 55 Repairing",
          "B": "0 Standby, 25 Repairing, 30 Standby, 55 Repairing"}, 0.75),
    Case("MaintenanceStartedFirstStands", "dependency",
         "A block already in maintenance is not failed by a block it depends on.",
         "A fails at 10, just as B and C go into maintenance. B would fail with A but has started. "
         "All are back at 15: down 5 of 20.",
         parallel(1, block("A", 10, 5), block("B", NEVER, **pm(10, 5), **depends("RBDBlock", 1, fail=100)),
                  block("C", NEVER, **pm(10, 5)), length=20),
         {"B": "0 Good, 10 PM, 15 Good", "C": "0 Good, 10 PM, 15 Good"}, 0.75),
    Case("MaintenanceDueAsAPhaseBypassesIt", "maintenance",
         "Maintenance put off during a mission is still done when it fell due just as a phase began.",
         "Due at 10, as mission Two begins and bypasses A, so it is put off. Ground time starts at 20: "
         "maintenance 20-25. Down 5 of 30.",
         series(block("A", NEVER, 5, **pm(10, 5, pm_mis_defer=1)), length=30,
                phases=[{"name": "One", "mission": 1, "dist": FIXED, "params": [10.0]},
                        {"name": "Two", "mission": 1, "dist": FIXED, "params": [10.0]},
                        {"name": "Ground", "mission": 0, "dist": FIXED, "params": [10.0]}],
                phase_states={"A": ["A: 1.000", "L: 1.000", "A: 1.000"]}),
         {"System": "0 Green, 20 Red, 25 Green"}, 0.833333333),
    Case("EarlyMaintenanceKeepsTheLife", "maintenance",
         "Maintenance brought forward by another failure does not shorten the life that is left.",
         "B fails at 10, so A is maintained 10-15 instead of at 20. A has used 10 of its life of 25 "
         "and fails 15 later, at 30, back at 35. B is still down, so the system is down 10-15 and "
         "30-35: 10 of 40.",
         parallel(1, block("B", 10, 100),
                  block("A", 25, 5, **pm(20, 5, pm_fail_reset=1),
                        **depends("RBDBlock", 1, maintain=100, dep_pm_thresh=0.0)), length=40),
         {"A": "0 Good, 10 PM, 15 Good, 30 Repairing, 35 Good"}, 0.75),
    Case("PeakStockLastsNoTime", "spares",
         "The highest stock counts a spare that is taken at the moment it arrives.",
         "A spare arrives every 10. A fails at 10 and takes it at once, so the stock goes 0, 1, 0: highest 1, "
         "mean 0. The run ends at 15 with nothing on the shelf.",
         series(block("A", 10, 3, **SHELF), length=15,
                **pool(0, new_spares=1, arrive_every=10.0, rso=1)),
         {"A": "0 Good, 10 Repairing, 13 Good"}, 0.8,
         {"SparePool_Sparing_Information Shelf": "0 1 0 0.00 1 0 0"}),
    # ---- One standby group behind another -------------------------------------
    Case("BackupFailsInUse", "standby",
         "A backup that fails while it is in use hands over to its own spare.",
         "Main is down 50-80 and Backup 60-70. Spare takes over at 60, so the system never stops.",
         standby_in_standby((50, 30), (60, 10)),
         {"Spare": "0 Standby, 60 Good", "System": "0 Green, 50 Yellow, 80 Green"}, 1.00,
         raptor7_wrong="The outer group stops the inner one from switching, and nothing starts it again. "
                       "Spare waits until Backup is repaired at 70: down 60-70, 0.90 (issue 821)."),
    Case("BackupFailsWhileWaiting", "standby",
         "A backup that fails before it is needed has its spare ready when it is.",
         "Backup is down from 30, so Spare stands in. Main is down 50-60 and Spare carries it. "
         "Raptor 7 agrees only because of the plain node between the groups.",
         standby_in_standby((50, 10), (30, 100), between=True),
         {"Spare": "0 Standby, 30 Good", "System": "0 Green, 30 Yellow"}, 1.00),
    # ---- Flow through a hierarchy --------------------------------------------
    Case("FeedLostBeforeAHierarchy", "capacity",
         "A path whose feed has failed carries nothing, also when a hierarchy is drawn round part of it.",
         "Two paths of 50. A feeds the one through the hierarchy. A down 50-60 loses 50 an hour: 10000 - 500 = 9500.",
         model([block("A", 50, 10), block("B", NEVER), block("C", NEVER, parent=1)],
               [{"id": 11, "name": "In", "type": 4, "parent": 1}, node("J", full_flow=0, parent=1),
                {"id": 12, "name": "Out", "type": 5, "parent": 1}, node("M", full_flow=0), node("K")],
               ["Start>A", "A>In", "In>C", limited("C>J", 50), "J>Out", "Out>K",
                "Start>B", limited("B>M", 50), "M>K", "K>End"],
               hierarchies=[{"id": 1, "name": "H", "in_id": 11, "out_id": 12}], system=flow(100)),
         {"A": "0 Good, 50 Repairing, 60 Good"}, 1.00, {"UnitsProduced": "9500.00"},
         raptor7_wrong="J is not told that its feed is gone, and goes on delivering its 50. "
                       "UnitsProduced is 10000 (issue 823)."),
    # ---- A block that is failing is left alone -------------------------------
    Case("ThreeFailTogether", "dependency",
         "Blocks that fail at the same moment are all repaired, though one would idle when another is down.",
         "All fail at 10 and take 5. C depends on B, but it has failed itself, so its repair starts at 10 too. "
         "Down 10-15 of 20.",
         parallel(2, block("A", 10, 5, **CREW), block("B", 10, 5),
                  block("C", 10, 5, **depends("RBDBlock", 2, idle=100)), length=20, **crew(1)),
         {"B": "0 Good, 10 Repairing, 15 Good", "C": "0 Good, 10 Repairing, 15 Good"}, 0.75),
    Case("RepairStartsAsTheRunEnds", "dependency",
         "A repair that starts as the run ends counts, also for a block that would idle when another is down.",
         "Both fail at 20, where the run ends, and both repairs start, so each has used one spare. "
         "The system was never down for any time.",
         parallel(1, block("A", 20, 5), block("B", 20, 5, **depends("RBDBlock", 1, idle=100)), length=20),
         {"A": "0 Good", "B": "0 Good"}, 1.00, {"Spare_Utilization B": "1 Infinite 1"}),
    # ---- Two things at the same instant -------------------------------------
    Case("RepairLandsAsTheOtherFails", "same instant",
         "A repair that ends at the instant the other block fails keeps the system up.",
         "A is down 5-10 and B fails at 10. A failure takes a step to reach the node and a repair "
         "does not, so A is back first: no failure.",
         model([block("A", 5, 5), block("B", 10, 5)], [node("N")],
               ["Start>A", "Start>B", "A>N", "B>N", "N>End"], length=14),
         {"System": "0 Green, 5 Yellow"}, 1.00,
         {"NumberOfSystemFailures": "0", "Reliability": "1.000000000"}),
    Case("PhaseArrivesAsTheOtherFails", "same instant",
         "A backup that a phase brings in at the instant the other block fails is a step late.",
         "A fails at 10, when phase Two brings B in. The phase change acts last, so the system is "
         "down for no time at all: available throughout, but one failure.",
         model([block("A", 10, 50), block("B", NEVER)], [node("N")],
               ["Start>A", "Start>B", "A>N", "B>N", "N>End"], length=20,
               **phases(("One", 10), ("Two", 10)), phase_states={"B": ["C: 1.000", "A: 1.000"]}),
         {"System": "0 Green, 10 Yellow"}, 1.00,
         {"NumberOfSystemFailures": "1", "Reliability": "0.000000000"}),
    # ---- Where Raptor 7 loses track of a standby path ------------------------
    Case("BackupFailsAsItsSwitchStarts", "standby",
         "A backup that fails as the switch to it is ordered is switched in once it is repaired.",
         "A and B, which waits warm, both fail at 20. B is back at 23 and a switch takes 10, so B takes over at 33. "
         "A is down until 50. Up 0-20 and 33-40: 27 of 40.",
         standby(block("A", 20, 30, standby_stress=1.0), block("B", 20, 3, standby_stress=1.0),
                 switch={"auto_time": 10.0}, length=40),
         {"System": "0 Green, 20 Red, 33 Yellow"}, 0.675,
         raptor7_wrong="The switch ordered at 20 is lost, but B is still marked as switching, so no other is ordered. "
                       "B never takes over: 0.5 (issue 833)."),
    Case("DependentOfACutBackup", "capacity",
         "A block that depends on a backup cut from the first phase still delivers its flow.",
         "C runs all 40 and carries 50. A carries the other 50 and is down 15-20 and 35-40: 4000 - 500 = 3500. "
         "B is cut throughout, and C is set to do nothing about it.",
         model([block("A", 15, 5), block("B", NEVER), block("C", NEVER, **depends("RBDBlock", 2, nothing=100))],
               [node("J", cold=1, k_star=1, pr=0, autos=0), node("M", full_flow=0)],
               ["Start>A", "Start>B",
                {"from": "A", "to": "J", "cold_pri": 10, "a_prob": 1.0, "auto_time": 0.0, "man_time": -1.0},
                {"from": "B", "to": "J", "cold_pri": 20, "a_prob": 1.0, "auto_time": 0.0, "man_time": -1.0},
                limited("J>M", 50), "Start>C", limited("C>M", 50), "M>End"], length=40,
               **phases(("One", 20), ("Two", 20)), phase_states={"B": ["C: 1.000", "C: 1.000"]}, system=flow(100)),
         {"C": "0 Good"}, 1.00, {"UnitsProduced": "3500.00"},
         raptor7_wrong="C goes to standby for a moment at time 0, and its path stays marked so while C runs. "
                       "Its flow is never delivered: 1500 (issue 834)."),
    # ---- Two things at one instant, and standby groups -----------------------
    Case("SpareArrivesAsTheBlockFails", "spares",
         "A spare delivered at the moment the block fails is there for the repair.",
         "One spare comes every 10. A fails at 10, is back at 15, fails at 25 and is back at 30. Up 25 of 35. "
         "Three spares at 1 each make 3; no emergency spare, at 100, is ordered.",
         series(block("A", 10, 5, sp_type="Custom", stock=0, rso=1, new_spares=1, arrive_every=10.0,
                      eso=1, emer_time=5.0, slo=0, **priced(per_spare_cost=1.0, emer_ship_cost=100.0)),
                length=35, system=COST),
         {"A": "0 Good, 10 Repairing, 15 Good, 25 Repairing, 30 Good"}, 0.714285714, {"Grand_Total": "3.00"}),
    Case("PathHandedOverAtAPhaseChange", "phases",
         "A node keeps its mission when one path fails and the other is joined at the same phase change.",
         "A carries J until 20 and fails there, as B joins. J is never left down, so it completes the mission: 1. "
         "A is out 20-25 and B 0-20: both paths are up 15 of 40.",
         parallel(1, block("A", 20, 5), block("B", NEVER), length=40, system=WEAK,
                  **phases(("One", 20), ("Two", 20)), phase_states={"B": ["C: 1.000", "A: 1.000"]}),
         {"J": "0 Degraded, 25 Good"}, 1.00,
         {"***WEAK_LINK_ANALYSIS*** J": "1.000000000 1.000000000 1.000000000 37.500000 62.500000 0.000000 0.000000 0.000000 0.000000"}),
    Case("BackupKeepsItsAge", "standby",
         "A backup switched off at the moment its maintenance falls due keeps the age it had.",
         "The system needs two of three. C waits warm, so it ages all the time: it fails at 10 and is back at 20. "
         "It runs 20-25, until A is back, and has then done 15, when its maintenance falls due. It is 5 old, so it "
         "fails at 30. A is down 10-25 and from 35, C 10-20 and 30-40. Down 10-20 and 35-40: 33 of 48 is up.",
         standby(block("A", 10, 15), block("B", NEVER), block("C", 10, 10, standby_stress=1.0, **pm(15, 1)),
                 k=2, length=48),
         {"C": "0 Standby, 10 Repairing, 20 Good, 25 Standby, 30 Repairing, 40 Good",
          "System": "0 Green, 10 Red, 20 Yellow, 25 Green, 30 Yellow, 35 Red, 40 Yellow"}, 0.6875),
    Case("DependentOfABypassedBackup", "standby",
         "A block that depends on a backup waits with it, also when the backup is bypassed.",
         "A carries the system throughout, so B is not needed and C waits with it. C does not age, so it never "
         "reaches its 15.",
         model([block("A", NEVER), block("B", NEVER), block("C", 15, 5, standby_stress=0.0, **depends("RBDBlock", 2, idle=100))],
               [node("J", cold=1, k_star=1, pr=0, autos=0)],
               ["Start>A", "Start>B",
                {"from": "A", "to": "J", "cold_pri": 10, "a_prob": 1.0, "auto_time": 0.0, "man_time": -1.0},
                {"from": "B", "to": "J", "cold_pri": 20, "a_prob": 1.0, "auto_time": 0.0, "man_time": -1.0},
                "J>C", "C>End"], length=40, **phases(("One", 40)), phase_states={"B": ["L: 1.000"]}),
         {"C": "0 Standby"}, 1.00),
    Case("TimedSwitchToAStandbyGroup", "standby",
         "Switching to a group takes its switch time when the group itself was in standby.",
         "B and C make the group, and C waits when A waits. A is down 10-20 while B carries on, then A waits, and C "
         "with it. B fails at 30, which leaves only C, so the group is in standby and A takes over at once. "
         "A fails at 40 as B is back, and the switch to the group takes 5: up 45 of 50.",
         model([block("A", 10), block("B", 30), block("C", NEVER, **depends("RBDBlock", 1, idle=100))],
               [node("J", cold=1, k_star=1, pr=0, autos=1), node("M")],
               ["Start>A", "Start>B", "Start>C", "B>M", "C>M",
                {"from": "A", "to": "J", "cold_pri": 10, "a_prob": 1.0, "auto_time": 0.0, "man_time": -1.0},
                {"from": "M", "to": "J", "cold_pri": 20, "a_prob": 1.0, "auto_time": 5.0, "man_time": -1.0},
                "J>End"], length=50),
         {"A": "0 Good, 10 Repairing, 20 Standby, 30 Good, 40 Repairing", "B": "0 Good, 30 Repairing, 40 Good"}, 0.90),
    Case("DependentOfAStandbyGroup", "standby",
         "A block that depends on a group runs while the group is up, whether or not the group is needed.",
         "M is up throughout, so C is free to run. C is up 0-15 and 20-35: 30 of 40.",
         model([block("A", NEVER), block("B", NEVER), block("C", 15, 5, **depends("RBDNode", 50, idle=100))],
               [node("J", cold=1, k_star=1, pr=0, autos=0), node("M", id=50)],
               ["Start>A", "Start>B", "B>M",
                {"from": "A", "to": "J", "cold_pri": 10, "a_prob": 1.0, "auto_time": 0.0, "man_time": -1.0},
                {"from": "M", "to": "J", "cold_pri": 20, "a_prob": 1.0, "auto_time": 0.0, "man_time": -1.0},
                "J>C", "C>End"], length=40),
         {"C": "0 Good, 15 Repairing, 20 Good, 35 Repairing"}, 0.75,
         raptor7_wrong="C goes to standby at time 0, because the group is not needed, and is never called back. "
                       "It does not age or fail: 1.0 (issue 835)."),
    Case("CrewFreedAsAWaitingBlockFails", "crews",
         "A block that fails while it waits for a maintenance crew gives up that request, even if a crew is freed "
         "at the same moment.",
         "A has the crew 10-20. B asks for it at 15 and runs on. At 20 the crew is free and B's life ends, so the crew "
         "repairs B, 20-25. A is down again 30-40. One of the two is always up.",
         parallel(1, block("A", 10, **CREW), block("B", 20, 5, **CREW, **pm(15, 2, pm_req_defer=1)),
                  length=40, **crew()),
         {"A": "0 Good, 10 Repairing, 20 Good, 30 Repairing",
          "B": "0 Good, 15 pmReqDefer, 20 Repairing, 25 Good, 35 pmReqDefer"}, 1.00,
         raptor7_wrong="The crew goes to the abandoned maintenance and is never given back. B waits for it from 20 and "
                       "A from 30, to the end: 0.75 (issue 836)."),
    Case("HeldForMaintenanceBothNeeded", "standby",
         "A block that waits for a spare before its maintenance is down, and its standby group is short of it.",
         "J needs both. A stops at 10, gets a spare at 20 and is maintained 20-25. It stops again at 35. "
         "Up 0-10 and 25-35: 20 of 40.",
         standby(block("A", NEVER, **SHELF, **pm(10, 5, pm_spare=1)), block("B", NEVER), k=2,
                 length=40, **pool(0, rso=1, new_spares=1, arrive_every=20.0)),
         {"A": "0 Good, 10 pmHold, 20 PM, 25 Good, 35 pmHold"}, 0.50,
         raptor7_wrong="A counts as up while it waits, and the node is not checked when its maintenance starts: "
                       "1.0 (issue 838)."),
    Case("BackupCoversAMaintenanceWait", "standby",
         "A backup takes over as soon as the main block stops, even if its maintenance cannot start yet.",
         "A stops at 10 and waits for a spare until 20. B runs from 10, and A is the backup when it returns at 25.",
         standby(block("A", NEVER, **SHELF, **pm(10, 5, pm_spare=1)), block("B", NEVER),
                 length=40, **pool(0, rso=1, new_spares=1, arrive_every=20.0)),
         {"A": "0 Good, 10 pmHold, 20 PM, 25 Standby", "B": "0 Standby, 10 Good"}, 1.00,
         raptor7_wrong="B stays in standby until A is back at 25, so nothing runs from 10 to 25. The system is still "
                       "reported as up (issue 838)."),
    Case("ShelfSpareArrivesAsAWaitingBlockFails", "spares",
         "A block that fails while it waits for a maintenance spare uses the one that arrives then for its repair.",
         "A asks for a spare at 15 and runs on. One arrives at 20, as its life ends, so it is repaired 20-25. 35 of 40.",
         series(block("A", 20, 5, **SHELF, **pm(15, 2, pm_req_defer=1, pm_spare=1)),
                length=40, **pool(0, rso=1, new_spares=1, arrive_every=20.0)),
         {"A": "0 Good, 15 pmReqDefer, 20 Repairing, 25 Good, 35 pmReqDefer"}, 0.875,
         raptor7_wrong="The spare goes to the abandoned maintenance, and A waits from 20 for the next one, at 40: "
                       "0.5 (issue 836)."),
    Case("OwnSpareArrivesAsAWaitingBlockFails", "spares",
         "The same is true of a block that keeps its own spares.",
         "A asks for a spare at 15 and runs on. One arrives at 20, as its life ends, so it is repaired 20-25. 35 of 40.",
         series(block("A", 20, 5, sp_type="Custom", stock=0, rso=1, new_spares=1, arrive_every=20.0, eso=0, slo=0,
                      **pm(15, 2, pm_req_defer=1, pm_spare=1)), length=40),
         {"A": "0 Good, 15 pmReqDefer, 20 Repairing, 25 Good, 35 pmReqDefer"}, 0.875,
         raptor7_wrong="The spare goes to the abandoned maintenance, and A waits from 20 for the next one, at 40: "
                       "0.5 (issue 836)."),
    Case("RefusedCrewGoesToTheNextInTheQueue", "crews",
         "A crew that a failed block no longer wants for maintenance goes to whoever is next in the queue.",
         "A has the crew 10-20. B asks at 12, for maintenance, and C at 16, for repair. B fails at 20, so C is next: "
         "20-26. Then B, 26-31, then A, which failed again at 30. One of the three is always up.",
         parallel(1, block("A", 10, **CREW), block("B", 20, 5, **CREW, **pm(12, 2, pm_req_defer=1)),
                  block("C", 16, 6, **CREW), length=40, **crew()),
         {"A": "0 Good, 10 Repairing, 20 Good, 30 RepHold, 31 Repairing",
          "B": "0 Good, 12 pmReqDefer, 20 RepHold, 26 Repairing, 31 Good, 35 pmReqDefer",
          "C": "0 Good, 16 RepHold, 20 Repairing, 26 Good"}, 1.00,
         raptor7_wrong="The crew is lost at 20. C and B wait to the end, and A joins them at 30: 0.75 (issue 836)."),
]
