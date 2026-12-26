"""Build the second-edition tutorial models (the river gauge from Gauge2
on, the wind farm, and later the hospital, airliner and solar farm
threads). Gauge1 is still written by gen_models.py.

    .venv/bin/python new_docs/tools/gen_tutorial_models.py [NAME ...]

With no names, every model is written. With names, only those are written,
so regenerating one chapter's model does not touch the others.

Data and the reason for every value: devdocs/user-guide-models.md. The
figures are typical of published field experience, rounded for teaching;
they are not data for any real site or product.

`build_from_spec` applies the fixed-grid layout to every level; each file
then gets the example layout pass from `tools/relayout_examples.py` (with
its *Max band* list) and is re-saved with the current writer.
"""
from __future__ import annotations

import os
import sys
from itertools import pairwise
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)

from raptor.api.build import build_from_spec  # noqa: E402
from raptor.core.fileio.rbds import load_rbds, save_rbds  # noqa: E402
from tools.relayout_examples import relayout  # noqa: E402

OUT = os.path.join(ROOT, "new_docs", "models")

EXP, LOGN, WEIB, FIXED = 4, 7, 15, 19
YEAR = 8760


def _rep(mean: float, sd: float) -> dict:
    """Lognormal hands-on repair, mean and standard deviation in hours."""
    return {"repair_dist": LOGN, "repair_params": [mean, sd]}


def _system(runs: int, length: float = YEAR) -> dict:
    return {"units": "hours", "termination_type": "TimeSim",
            "term_condition": length, "num_runs": runs}


# -------------------------------------------------------------- Gauge2
# ch-redundancy: Gauge1 (gen_models.py) with a satellite modem beside the
# cellular one. The two radios are a 1-of-2 node: the gauge reports while
# either modem works. A different technology with its own antenna and
# cable, so the two fail independently (the model's assumption; the next
# chapter, ch-dependency, breaks it with a shared DC-DC converter).
# Still no repair between the 90-day visits. Hand check:
# R = 0.866 (the other four parts) * (1 - 0.134 * 0.083) = 0.856 at 2,160 h.
GAUGE_CHAIN = [
    ("Solar_Panel", 200000),
    ("Charge_Controller", 60000),
    ("Battery", 40000),
    ("Level_Logger", 50000),
]


def _gauge_part(name: str, mean: float, **extra) -> dict:
    """An exponential gauge part with no repair between visits."""
    return {"name": name, "fail_dist": EXP, "fail_params": [mean],
            "repair_dist": "None", "repair_params": [1.0], **extra}


def gauge2() -> dict:
    part = _gauge_part
    chain = [n for n, _ in GAUGE_CHAIN]
    return {
        "name": "Gauge2",
        "system": _system(1000, 2160),
        "blocks": [*(part(n, m) for n, m in GAUGE_CHAIN),
                   part("Cell_Modem", 15000), part("Sat_Modem", 25000)],
        "nodes": [{"id": 1, "name": "start", "type": "start"},
                  {"id": 2, "name": "Radio_Split", "type": "regular"},
                  {"id": 3, "name": "Either_Radio", "type": "regular",
                   "k": 1, "n": 2},
                  {"id": 4, "name": "end", "type": "end"}],
        "links": [
            *({"from": a, "to": b}
              for a, b in pairwise(["start", *chain, "Radio_Split"])),
            {"from": "Radio_Split", "to": "Cell_Modem"},
            {"from": "Radio_Split", "to": "Sat_Modem"},
            {"from": "Cell_Modem", "to": "Either_Radio"},
            {"from": "Sat_Modem", "to": "Either_Radio"},
            {"from": "Either_Radio", "to": "end"},
        ],
    }


# -------------------------------------------------------------- Gauge3
# ch-dependency: both modems take 12 V from one DC-DC converter
# (exponential, 50,000 h: a small DIN-rail converter in a hot cabinet,
# about 6 years; R(2,160 h) = 0.958). Five drawings of the same gauge:
#
# * Gauge3Wrong: the converter drawn inside the cellular branch only,
#   where it sits in the wiring. The satellite modem looks independent of
#   it. R = 0.866 * (1 - (1 - 0.866 * 0.958) * 0.083) = 0.854. This is
#   also the honest model of option B (satellite modem fed straight from
#   the battery).
# * Gauge3: the honest drawing, the converter in series before the radio
#   pair. R = 0.866 * 0.958 * 0.989 = 0.820.
# * Gauge3Dep: Gauge3Wrong plus a dependency: Sat_Modem is dependent on
#   DC_DC_Converter, 100 % Idle. Same answer as Gauge3 (simulated; the
#   exact solver does not follow dependencies).
# * Gauge3Mast, Gauge3TwoCell: the exercise that prices common cause.
#   Valley_Mast stands for the shared mobile mast in the valley being off
#   the air for more than 6 hours (power cut longer than its batteries,
#   storm damage, a cut backhaul link): about once in 2 years, exponential
#   17,520 h. No repair, on purpose: for reliability only the first gap
#   counts, so a mast that comes back after a day gives the same answer
#   for two cellular modems (and a slightly pessimistic one for the
#   satellite design). Gauge3Mast: the mast in the cellular branch,
#   R = 0.813. Gauge3TwoCell: a second cellular modem (15,000 h) in place
#   of Sat_Modem; the mast stops both, so it is in series: R = 0.720.
CONVERTER = ("DC_DC_Converter", 50000)
MAST = ("Valley_Mast", 17520)
RADIO_NODES = [{"id": 1, "name": "start", "type": "start"},
               {"id": 2, "name": "Radio_Split", "type": "regular"},
               {"id": 3, "name": "Either_Radio", "type": "regular",
                "k": 1, "n": 2},
               {"id": 4, "name": "end", "type": "end"}]


def _gauge3(name: str, before_split: list[tuple[str, float]],
            branches: list[list[tuple[str, float]]],
            deps: dict[str, dict] | None = None) -> dict:
    """The gauge chain, then *before_split* in series, then one branch per
    radio between Radio_Split and Either_Radio (need 1 of 2). *deps* maps
    a block name to extra block fields: a dependency, or (Gauge4) a life
    law and a start age."""
    deps = deps or {}
    parts = [*GAUGE_CHAIN, *before_split, *(p for b in branches for p in b)]
    blocks = [_gauge_part(n, m, **deps.get(n, {})) for n, m in parts]
    series = ["start", *(n for n, _ in GAUGE_CHAIN),
              *(n for n, _ in before_split), "Radio_Split"]
    links = [{"from": a, "to": b} for a, b in pairwise(series)]
    for branch in branches:
        path = ["Radio_Split", *(n for n, _ in branch), "Either_Radio"]
        links += [{"from": a, "to": b} for a, b in pairwise(path)]
    links.append({"from": "Either_Radio", "to": "end"})
    return {"name": name, "system": _system(1000, 2160), "blocks": blocks,
            "nodes": [dict(n) for n in RADIO_NODES], "links": links}


CELL, SAT = ("Cell_Modem", 15000), ("Sat_Modem", 25000)


def gauge3() -> dict:
    return _gauge3("Gauge3", [CONVERTER], [[CELL], [SAT]])


def gauge3_wrong() -> dict:
    return _gauge3("Gauge3Wrong", [], [[CONVERTER, CELL], [SAT]])


def gauge3_dep() -> dict:
    # Block ids follow the order of the parts: the four chain parts are
    # 1-4, so DC_DC_Converter is block 5.
    follow = {"dep_type": "Block", "dep_num": 5, "dep_nothing": 0,
              "dep_idle": 100, "dep_pm": 0, "dep_fail": 0}
    return _gauge3("Gauge3Dep", [], [[CONVERTER, CELL], [SAT]],
                   deps={"Sat_Modem": follow})


def gauge3_mast() -> dict:
    return _gauge3("Gauge3Mast", [CONVERTER], [[MAST, CELL], [SAT]])


def gauge3_two_cell() -> dict:
    return _gauge3("Gauge3TwoCell", [CONVERTER, MAST],
                   [[CELL], [("Cell_Modem_2", 15000)]])


# -------------------------------------------------------------- Gauge4
# ch-distributions: Gauge3 with the life laws that six years of field
# records give (devdocs/user-guide-models.md). The mean lives do not
# change; the shapes do:
#
# * Battery: Weibull, shape 4, scale 44,000 h (mean 39,900 h, about the
#   40,000 h of Gauge1). A sealed lead-acid battery in a hot cabinet wears
#   out: few fail before year 2, most between years 3 and 6.
# * Cell_Modem: Weibull, shape 0.7, scale 12,000 h (mean 15,200 h, about
#   the 15,000 h of Gauge1). Early failures: badly sealed antenna
#   connectors, weak boards and first-week firmware faults show up in the
#   first months after fitting; a modem that survives them lasts.
# * Everything else stays exponential: the records show its failures
#   spread evenly over age (the logger's sensor in the river, the panel,
#   the controller, the converter, the satellite modem).
#
# Gauge4 is a new gauge (every part new). Gauge4Old is the same gauge at a
# visit in year 4: the Battery is the original one, 4 years old (start age
# 35,040 h), and the Cell_Modem was fitted a year ago (start age 8,760 h).
# Hand checks (exact, `raptor analytic` for Gauge4): Gauge4 0.856,
# Gauge4Old 0.778; Gauge3 (all exponential) 0.820 at any age.
BATTERY_WEAR = {"fail_dist": WEIB, "fail_params": [4.0, 44000.0]}
MODEM_EARLY = {"fail_dist": WEIB, "fail_params": [0.7, 12000.0]}


def gauge4() -> dict:
    return _gauge3("Gauge4", [CONVERTER], [[CELL], [SAT]],
                   deps={"Battery": BATTERY_WEAR, "Cell_Modem": MODEM_EARLY})


# Gauge4Sealed (ch-trials): Gauge4 after the installation fix that
# ch-distributions recommends (seal and check the antenna connector, burn
# in each new modem board), modelled as in its question 6: the modem has
# no early failures left, Weibull shape 1 (the exponential law) with the
# records' mean of 15,000 h. Exact 0.866 (`raptor analytic`), against
# Gauge4's 0.856: the gap that 1,000 trials cannot see.
MODEM_SEALED = {"fail_dist": WEIB, "fail_params": [1.0, 15000.0]}


def gauge4_sealed() -> dict:
    return _gauge3("Gauge4Sealed", [CONVERTER], [[CELL], [SAT]],
                   deps={"Battery": BATTERY_WEAR, "Cell_Modem": MODEM_SEALED})


def gauge4_old() -> dict:
    return _gauge3("Gauge4Old", [CONVERTER], [[CELL], [SAT]],
                   deps={"Battery": {**BATTERY_WEAR, "start_age": 4 * YEAR},
                         "Cell_Modem": {**MODEM_EARLY, "start_age": YEAR}})


# ------------------------------------------------- Quad1, Hexa1, Octo1
# ch-voting: a survey multirotor on one 30-minute flight (0.5 h, no
# repair in flight). Three parts in series (power, flight controller,
# navigation), then the arms between Arm_Split and the k-of-n node
# Enough_Arms. One arm is the voting unit: its ESC, motor and propeller.
# Success is a controlled landing, not a finished survey: a hexacopter
# whose controller supports motor-out lands on 5 of 6 arms; an octocopter
# on 7 of 8; a quadcopter needs 4 of 4. Generic engineering-judgement
# data (devdocs/user-guide-models.md), exponential, flight hours:
# arm 2,000 h, power 10,000 h, flight controller 20,000 h, navigation
# 10,000 h. Hand check (per flight): q_arm = 1 - e^(-0.5/2000) = 0.00025;
# series R = e^(-0.5/4000) = 0.999875. Losses per 1,000 flights: quad
# 1.124, hexa 0.126, octo 0.125 (exact: raptor analytic). 10,000 trials,
# because a loss is rare: one flight in about 8,000 for the hexa.
FLIGHT = 0.5
AIRCRAFT_SERIES = [("Power", 10000), ("Flight_Controller", 20000),
                   ("Navigation", 10000)]
ARM_MEAN = 2000


def _multirotor(name: str, arms: int, k: int) -> dict:
    part = _gauge_part          # exponential, no repair in flight
    arm_names = [f"Arm_{i}" for i in range(1, arms + 1)]
    chain = ["start", *(n for n, _ in AIRCRAFT_SERIES), "Arm_Split"]
    links = [{"from": a, "to": b} for a, b in pairwise(chain)]
    for arm in arm_names:
        links += [{"from": "Arm_Split", "to": arm},
                  {"from": arm, "to": "Enough_Arms"}]
    links.append({"from": "Enough_Arms", "to": "end"})
    return {
        "name": name,
        "system": _system(10000, FLIGHT),
        "blocks": [*(part(n, m) for n, m in AIRCRAFT_SERIES),
                   *(part(a, ARM_MEAN) for a in arm_names)],
        "nodes": [{"id": 1, "name": "start", "type": "start"},
                  {"id": 2, "name": "Arm_Split", "type": "regular"},
                  {"id": 3, "name": "Enough_Arms", "type": "regular",
                   "k": k, "n": arms},
                  {"id": 4, "name": "end", "type": "end"}],
        "links": links,
    }


def quad1() -> dict:
    return _multirotor("Quad1", 4, 4)


def hexa1() -> dict:
    return _multirotor("Hexa1", 6, 5)


def octo1() -> dict:
    return _multirotor("Octo1", 8, 7)


# ------------------------------------------------------------ Turbine1
# ch-repair, part 1: one 3.6 MW turbine as seven parts in series, each
# repaired by a technician on site. Hands-on repair only: no waiting for
# spares, cranes or weather yet (Part II adds them one at a time).
TURBINE_PARTS = [
    # name, failure law, params, repair mean, repair sd
    ("Pitch_System", EXP, [4400], 6, 3),
    ("Converter", EXP, [8800], 12, 6),
    ("Control_System", EXP, [6000], 3, 2),
    ("Yaw_System", EXP, [22000], 16, 8),
    ("Generator", WEIB, [1.3, 90000, 0], 120, 48),
    ("Gearbox", WEIB, [2.5, 70000, 0], 240, 72),
    ("Main_Bearing", WEIB, [2.0, 150000, 0], 200, 60),
]


def turbine1() -> dict:
    names = [p[0] for p in TURBINE_PARTS]
    return {
        "name": "Turbine1",
        "system": _system(1000),
        "blocks": [
            {"name": n, "fail_dist": d, "fail_params": p, **_rep(m, s)}
            for n, d, p, m, s in TURBINE_PARTS
        ],
        "nodes": [{"id": 1, "name": "start", "type": "start"},
                  {"id": 2, "name": "end", "type": "end"}],
        "links": [{"from": a, "to": b}
                  for a, b in zip(["start", *names], [*names, "end"])],
    }


# ------------------------------------------------------------ WindFarm1
# ch-repair, part 2: the farm. Each turbine is a hierarchy holding the
# same seven parts as Turbine1 (ch-hierarchy, earlier in Part I, teaches
# hierarchies). Two feeders of six turbines; the farm counts as available
# while 9 of the 12 turbines can export, so a feeder fault (6 turbines cut
# off) takes the farm down. The substation transformer is rare but long.
TURBINE_SHORT = {"Pitch_System": "Pitch", "Converter": "Converter",
                 "Control_System": "Control", "Yaw_System": "Yaw",
                 "Generator": "Generator", "Gearbox": "Gearbox",
                 "Main_Bearing": "Bearing"}


def windfarm1() -> dict:
    turbines = [f"T{i:02d}" for i in range(1, 13)]
    blocks = [
        {"name": "Grid_Connection", "fail_dist": EXP, "fail_params": [4400],
         **_rep(4, 3)},
        {"name": "Substation_TX", "fail_dist": EXP, "fail_params": [260000],
         **_rep(1000, 300)},
        {"name": "Feeder_A", "fail_dist": EXP, "fail_params": [35000],
         **_rep(48, 24)},
        {"name": "Feeder_B", "fail_dist": EXP, "fail_params": [35000],
         **_rep(48, 24)},
    ]
    nodes = [
        {"id": 1, "name": "start", "type": "start"},
        {"id": 2, "name": "Busbar", "type": "regular"},
        {"id": 3, "name": "Turbines_A", "type": "regular"},
        {"id": 4, "name": "Turbines_B", "type": "regular"},
        {"id": 5, "name": "Farm_9_of_12", "type": "regular", "k": 9, "n": 12},
        {"id": 6, "name": "end", "type": "end"},
    ]
    hiers, links = [], []
    for i, t in enumerate(turbines, 1):
        hid, in_id, out_id = 100 + i, 1000 + 2 * i, 1001 + 2 * i
        hiers.append({"id": hid, "name": t, "in_id": in_id, "out_id": out_id})
        nodes += [{"id": in_id, "name": f"{t}_In", "type": "in", "parent": hid},
                  {"id": out_id, "name": f"{t}_Out", "type": "out", "parent": hid}]
        names = []
        for part, d, prm, m, sd in TURBINE_PARTS:
            nm = f"{TURBINE_SHORT[part]}_{i:02d}"
            names.append(nm)
            blocks.append({"name": nm, "fail_dist": d, "fail_params": prm,
                           **_rep(m, sd), "parent": hid})
        chain = [f"{t}_In", *names, f"{t}_Out"]
        links += [{"from": x, "to": y} for x, y in pairwise(chain)]
    links += [
        {"from": "start", "to": "Grid_Connection"},
        {"from": "Grid_Connection", "to": "Substation_TX"},
        {"from": "Substation_TX", "to": "Busbar"},
        {"from": "Busbar", "to": "Feeder_A"},
        {"from": "Busbar", "to": "Feeder_B"},
        {"from": "Feeder_A", "to": "Turbines_A"},
        {"from": "Feeder_B", "to": "Turbines_B"},
        *({"from": "Turbines_A", "to": t} for t in turbines[:6]),
        *({"from": "Turbines_B", "to": t} for t in turbines[6:]),
        *({"from": t, "to": "Farm_9_of_12"} for t in turbines),
        {"from": "Farm_9_of_12", "to": "end"},
    ]
    return {"name": "WindFarm1", "system": _system(1000), "blocks": blocks,
            "nodes": nodes, "hierarchies": hiers, "links": links}


# ------------------------------------------------------------ WindFarm2
# ch-sparing: WindFarm1 with the wait for a gearbox. The 12 gearboxes draw
# on one spare pool, Gearboxes, shared by the farm. Today the farm holds no
# spare gearbox: a failure orders one (RAPTOR's emergency order, placed
# when a failure finds the pool empty) at the supplier's normal 16 weeks
# (2,688 h) and no surcharge. The stock-level order (one-for-one
# replacement, 16 weeks) is filled in but off: the chapter's reader ticks
# it when the farm holds spares. A gearbox costs $500,000.
#
# Run: 20 years with Statistics from 10 years (ch-transients), so the
# answer is the long run, after the first gearbox wave. Weak Link analysis
# is on for the Hierarchy table (each turbine's availability); the event
# log is kept for the first run only (a 20-year farm log is large).
# Hand check: 1.7 gearbox failures a year x 2,688 h = 4,570 turbine-hours
# waiting a year, 381 h a turbine: 0.989 - 0.043 = 0.946.
GEARBOX_LEAD = 2688        # 16 weeks


def windfarm2() -> dict:
    spec = windfarm1()
    spec["name"] = "WindFarm2"
    spec["system"] = {**_system(1000, 20 * YEAR), "start_stats": 10 * YEAR,
                      "currency": "$"}
    spec["experiment"] = {"analyses": ["weak"],
                          "recording": {"event_log": True,
                                        "event_log_all_runs": False,
                                        "event_log_runs": 1}}
    for block in spec["blocks"]:
        if block["name"].startswith("Gearbox_"):
            block["sparing_type"] = "Pooled"
            block["spare_pool"] = "Gearboxes"
    spec["spare_pools"] = [{
        "name": "Gearboxes", "stock": 0,
        "eso": 1, "emer_time": GEARBOX_LEAD, "emer_ship_cost": 0,
        "slo": 0, "level": 1, "quantity": 1, "slo_time": GEARBOX_LEAD,
        "rso": 0, "new_spares": 1, "arrive_every": YEAR,
        "spare_cost": 500000,
    }]
    return spec


# ------------------------------------------------------------ WindFarm3
# ch-crews: WindFarm2 after ch-sparing's decision (two spare gearboxes,
# reordered one for one), with the waiting for people, the crane and the
# weather. Two resource pools, borrowed for the hands-on repair only:
#
# * Crane (1): the large mobile crane that a gearbox, main-bearing or
#   generator change needs. Each such repair first waits a pre-repair
#   delay: the crane firm's mobilisation (the rate Crane_mobilisation,
#   336 h = 2 weeks on the spot market: find a free crane, truck it in,
#   rig it at the turbine) plus a lift window (exponential, mean 48 h:
#   a big crane may lift only in light wind). Then the job queues for the
#   crane, first come, first served. After the change, a post-repair
#   delay of 24 h: the turbine is recommissioned (bolt torque checks, a
#   test run, the maker's sign-off) after the crane has gone.
# * Crews (2): the farm's two technician crews, for the pitch, converter,
#   control and yaw faults. Each waits a pre-repair delay, lognormal mean
#   18 h, sd 24: the next shift, the drive out, and wind low enough to
#   climb. Most waits are short; a storm makes a few very long.
#
# Balance of plant (grid, transformer, feeders) is repaired by the
# network operator and cable contractors, so it keeps WindFarm2's data.
# All 36 crane blocks link their delay's Location to one rate, so a
# different crane contract is one edit (Data > Rates).
# Hand check (long run, per turbine a year): hands-on 94 h, spares 13 h,
# crews 4.84 x 18 = 87 h, crane jobs 0.31 x (336 + 48 + 24) = 128 h,
# crane queue about 3 h: about 325 h, A = 0.963. Crane utilisation
# rho = 12 x 59.6 h / 8,760 h = 0.082.
CRANE_PARTS = ("Gearbox", "Bearing", "Generator")
CREW_PARTS = ("Pitch", "Converter", "Control", "Yaw")
CRANE_MOBILISATION = 336   # 2 weeks, spot hire
CRANE_WEATHER = 48         # mean wait for a lift window after rigging


def windfarm3() -> dict:
    spec = windfarm2()
    spec["name"] = "WindFarm3"
    spec["spare_pools"][0].update(stock=2, eso=0, slo=1, level=1,
                                  quantity=1)
    spec["rates"] = [{
        "name": "Crane_mobilisation", "expr": str(CRANE_MOBILISATION),
        "description": "Call to crane rigged at the turbine, hours "
                       "(spot hire: about 2 weeks)"}]
    spec["resources"] = [
        {"name": "Crane", "num_in": 1, "spare_cost": 0,
         "fixed_per_use": 0, "per_time_unit": 0},
        {"name": "Crews", "num_in": 2, "spare_cost": 0,
         "fixed_per_use": 0, "per_time_unit": 0},
    ]
    for block in spec["blocks"]:
        part = block["name"].rsplit("_", 1)[0]
        if part in CRANE_PARTS:
            block.update(resource_name="Crane", num_resources=1,
                         repair_resources_needed=1,
                         pre_ldt_dist=EXP,
                         pre_ldt_params=[CRANE_WEATHER, "@Crane_mobilisation"],
                         post_ldt_dist=19, post_ldt_params=[24])
        elif part in CREW_PARTS:
            block.update(resource_name="Crews", num_resources=1,
                         repair_resources_needed=1,
                         pre_ldt_dist=LOGN, pre_ldt_params=[18, 24])
    return spec


# ------------------------------------------------------------ Turbine2
# ch-pm: Turbine1 with the waiting of ch-crews, after that chapter's
# decision (the framework crane contract): a gearbox, main-bearing or
# generator change waits 72 h for the crane plus a lift window
# (exponential, mean 48 h), then 24 h of recommissioning after the
# repair; a crew job waits lognormal 18 h, sd 24 h. One turbine, so no
# crane queue and no spare wait (together about 14 h a turbine a year in
# WindFarm3): infinite spares, no resource pools. No PM: the reader adds
# it. Run the turbine's whole 20-year life (PM costs from day one, the
# gearbox wears out later), 1,000 trials, Weak Link analysis on (block
# tables), no event log (20 years of one turbine is hundreds of MB).
# Hand check, per year: a gearbox failure costs 72 + 48 + 240 + 24 =
# 384 h; Weibull 2.5 / 70,000 h fails about 0.12 times a year over the
# first 20 years, about 47 h a year.
FRAMEWORK_MOBILISATION = 72   # ch-crews' decision: crane rigged in 3 days


def turbine2() -> dict:
    spec = turbine1()
    spec["name"] = "Turbine2"
    spec["system"] = _system(1000, 20 * YEAR)
    spec["experiment"] = {"analyses": ["weak"],
                          "recording": {"event_log": False}}
    for block in spec["blocks"]:
        part = TURBINE_SHORT[block["name"]]
        if part in CRANE_PARTS:
            block.update(pre_ldt_dist=EXP,
                         pre_ldt_params=[CRANE_WEATHER,
                                         FRAMEWORK_MOBILISATION],
                         post_ldt_dist=19, post_ldt_params=[24])
        else:
            block.update(pre_ldt_dist=LOGN, pre_ldt_params=[18, 24])
    return spec


# ------------------------------------------------------------ WindFarm4
# ch-big-models: WindFarm3 after the reader has applied the contractor's
# data pack to all 12 turbines. The reader starts from WindFarm3; this
# file is the finished model, to check the work against and for the
# chapters after it.
#
# * Crane_mobilisation = 72 h: ch-crews' decision (the framework contract,
#   crane rigged in 3 days). One rate, 36 linked fields.
# * The 12 converters got new power modules under the maker's service
#   bulletin: failure mean 17,600 h (was 8,800 h). The reader changes the
#   12 rows at once in the Data Tables (Whole model, Edit all levels).
# * The contractor's fleet records for this gearbox type, fitted as in
#   ch-distributions: Weibull shape 2.5, scale 85,000 h (mean 8.6 years;
#   the generic figure of ch-repair is 70,000 h, mean 7.1 years). The
#   reader makes the scale a rate, Gearbox_scale, and links the 12 gearboxes to it, so the
#   lender's case with 70,000 h is one edit.
# * Tags: "crane" on the 36 parts a crane changes, "crews" on the 48 the
#   crews fix (Data > Tags), for scoping results later (ch-drivers).
#
# Same run as WindFarm3 (20 years, Statistics from 10, 1,000 trials, Weak
# Link on); no event log (the chapter compares turbines, not events).
# Hand check per turbine a year: converter faults 0.995 -> 0.498, each
# about 18 h response + 12 h repair: 15 h; gearbox failures (long run)
# 0.141 -> 0.116, each about 72 + 48 + 240 + 24 = 384 h: 10 h.
CONVERTER_RETROFIT = 17600
GEARBOX_SCALE_RECORDS = 85000
CRANE_TAG, CREW_TAG = "crane", "crews"


def _tag_turbine_parts(rbd) -> None:
    """Tag every turbine part by who changes it: crane or crews."""
    from raptor.core import tags as tag_model
    from raptor.core.fileio.typed import row_int
    for row in rbd.sections["BLOCK_DATA"].rows:
        part = str(row.get("blockName", "")).rsplit("_", 1)[0]
        tag = (CRANE_TAG if part in CRANE_PARTS
               else CREW_TAG if part in CREW_PARTS else "")
        if tag:
            tag_model.add_tag(
                rbd, tag_model.element_ref("block", row_int(row.get("ID"), 0)),
                tag)
    tag_model.set_tag_info(rbd, CRANE_TAG, description=(
        "Gearbox, main bearing, generator: a change needs the crane"))
    tag_model.set_tag_info(rbd, CREW_TAG, description=(
        "Pitch, converter, control, yaw: the technician crews fix them"))


def windfarm4() -> dict:
    spec = windfarm3()
    spec["name"] = "WindFarm4"
    # WindFarm3's experiment (Weak Link on, event log for run 1) is kept,
    # so a model diff against WindFarm3 shows only the data pack.
    spec["rates"] = [
        {"name": "Crane_mobilisation", "expr": str(FRAMEWORK_MOBILISATION),
         "description": "Call to crane rigged at the turbine, hours "
                        "(framework contract: 3 days)"},
        {"name": "Gearbox_scale", "expr": str(GEARBOX_SCALE_RECORDS),
         "description": "Gearbox life, Weibull scale in hours (shape 2.5). "
                        "Contractor's fleet records; generic figure 70000"},
    ]
    for block in spec["blocks"]:
        part = block["name"].rsplit("_", 1)[0]
        if part == "Gearbox":
            block["fail_params"] = [2.5, "@Gearbox_scale", 0]
        elif part == "Converter":
            block["fail_params"] = [CONVERTER_RETROFIT]
    spec["_post"] = _tag_turbine_parts
    return spec


# ------------------------------------------------------- WindFarm5, WindFarm6
# ch-capacity: energy, not only up or down. WindFarm5 is WindFarm4 after
# the reader's edits: capacity analysis on, with flow in kW.
#
# * Flow generated 43,200 kW at Start: the farm's full output (12 x 3.6 MW)
#   offered every hour, as if the wind always blew at rated speed. The
#   wind is put back with the capacity factor, 0.35 (ch-transients):
#   lost MWh = lost kW x hours x 0.35 / 1,000, at $60 a MWh.
# * The 12 links into the farm node carry at most 3,600 kW each (Max Flow;
#   the node's *Unrestricted flow* is off). Nominal Flow stays at its
#   default (MaxFlow/12): with 12 equal links it does not change the flow.
# * The farm node is now Farm_Export, k = 1: the farm exports while any
#   turbine can. With k = 9 a red farm delivers nothing, so the energy
#   would count half a farm as lost in every feeder fault.
# * Run as WindFarm4 (20 years, Statistics from 10, 1,000 trials, Weak
#   Link on, event log for run 1).
#
# Hand check, energy-based availability = turbines x feeder x grid x
# transformer = 0.9762 x (1 - 48/35,048) x (1 - 4/4,404) x
# (1 - 1,000/261,000) = 0.970.
#
# WindFarm6 is the cable contractor's ring proposal: a tie cable joins the
# far ends of the two strings, so the turbines of a failed feeder export
# through the other feeder. Nodes Cable_A and Cable_B sit after the
# feeders; each takes the feeder's link with Nominal Flow 21,600 kW (its
# six turbines) and Max Flow 25,200 kW (the cable's rating, about 440 A at
# 33 kV: room for one more turbine). Each cable node feeds its own string
# first (its first link) and, through the tie, the other string second.
# The tie and its switches never fail and switch at once (no block), so
# every other block keeps its random numbers and the comparison with
# WindFarm5 is paired.
FARM_FLOW = 43200         # kW, 12 turbines x 3,600 kW
TURBINE_FLOW = 3600       # kW
FEEDER_NOMINAL = 21600    # kW, six turbines
FEEDER_RATING = 25200     # kW, the cable's rating


def windfarm5() -> dict:
    spec = windfarm4()
    spec["name"] = "WindFarm5"
    spec["system"]["flow_generated"] = FARM_FLOW
    spec["experiment"]["analyses"] = ["weak", "capacity"]
    for node in spec["nodes"]:
        if node["name"] == "Farm_9_of_12":
            node.update(name="Farm_Export", k=1, full_flow=0)
    for link in spec["links"]:
        for end in ("from", "to"):
            if link[end] == "Farm_9_of_12":
                link[end] = "Farm_Export"
        if link["to"] == "Farm_Export":
            link["max_flow"] = TURBINE_FLOW
    return spec


def windfarm6() -> dict:
    spec = windfarm5()
    spec["name"] = "WindFarm6"
    spec["nodes"] += [
        {"id": 7, "name": "Cable_A", "type": "regular", "full_flow": 0},
        {"id": 8, "name": "Cable_B", "type": "regular", "full_flow": 0},
    ]
    links = []
    for link in spec["links"]:
        side = {("Feeder_A", "Turbines_A"): ("A", "B"),
                ("Feeder_B", "Turbines_B"): ("B", "A")}.get(
                    (link["from"], link["to"]))
        if side is None:
            links.append(link)
            continue
        own, other = side
        links += [
            {"from": f"Feeder_{own}", "to": f"Cable_{own}",
             "nom_flow": FEEDER_NOMINAL, "max_flow": FEEDER_RATING},
            {"from": f"Cable_{own}", "to": f"Turbines_{own}"},
            {"from": f"Cable_{own}", "to": f"Turbines_{other}"},
        ]
    spec["links"] = links
    return spec


# ------------------------------------------------- FeederRadial, FeederRing
# ch-capacity, Going further: switching time. Feeder_A of the farm by
# itself, drawn as its six cable sections, Substation -> Tower 1 -> ... ->
# Tower 6. Six turbines that never fail, so that only the cable shows.
#
# * Cable_1..6: exponential, mean 210,000 h each, so the six together fail
#   as often as Feeder_A does (35,000 h, one fault in 4 years).
# * FeederRadial: a section is back after its repair, lognormal 48/24 h
#   (Feeder_A's). Until then the towers beyond it are off.
# * FeederRing: a tie from the far end feeds the towers beyond the fault
#   once it is closed, lognormal 8/2 h after the fault. That is the time
#   on the Cable blocks; the 48 h repair no longer stops a turbine. The
#   other feeder's cable is assumed to carry the extra load.
# * Switching_1..6: the whole feeder is off while section i is found and
#   isolated, lognormal 4/1 h. Their own life is Fixed, 1,000,000 h, longer
#   than the run, so they never fail by themselves: each depends on its
#   Cable, Failure % 100 (an induced failure). They sit in the hierarchy
#   Switching, in series, to keep the top level on one row.
# * 10 years, 1,000 trials. k = 1 at Export: Red means no output.
#
# Hand check, turbine-hours lost per fault (4 h x 6 turbines, then the
# towers beyond the fault, 3.5 on average): radial 24 + 3.5 x 44 = 178,
# ring 24 + 3.5 x 4 = 38, against 6 x 48 = 288 with no switching.
def _right_angle_links(rbd) -> None:
    """View > Link style > Right-angle, saved in the file."""
    rbd.view = {**rbd.view, "link_routing": "orthogonal"}


def _feeder(name: str, back: dict) -> dict:
    n = 6
    blocks = [{"id": i, "name": f"Cable_{i}", "fail_dist": EXP,
               "fail_params": [210000], **back} for i in range(1, n + 1)]
    blocks += [{"id": n + i, "name": f"Switching_{i}", "fail_dist": FIXED,
                "fail_params": [1000000], **_rep(4, 1),
                "dep_type": "Block", "dep_num": i, "dep_nothing": 0.0,
                "dep_idle": 0.0, "dep_pm": 0.0, "dep_fail": 100.0,
                "parent": 100}
               for i in range(1, n + 1)]
    nodes = [{"id": 1, "name": "start", "type": "start"},
             *({"id": 1 + i, "name": f"Tower_{i}", "type": "regular"}
               for i in range(1, n + 1)),
             {"id": n + 2, "name": "Export", "type": "regular", "k": 1,
              "n": n, "full_flow": 0},
             {"id": n + 3, "name": "end", "type": "end"},
             {"id": 101, "name": "Switching_In", "type": "in", "parent": 100},
             {"id": 102, "name": "Switching_Out", "type": "out", "parent": 100}]
    hiers = [{"id": 100, "name": "Switching", "in_id": 101, "out_id": 102}]
    chain = ["Switching_In", *(f"Switching_{i}" for i in range(1, n + 1)),
             "Switching_Out"]
    links = [{"from": "start", "to": "Switching"},
             {"from": "Switching", "to": "Cable_1"}]
    links += [{"from": x, "to": y} for x, y in pairwise(chain)]
    for i in range(1, n + 1):
        links += [{"from": f"Cable_{i}", "to": f"Tower_{i}"},
                  {"from": f"Tower_{i}", "to": "Export",
                   "max_flow": TURBINE_FLOW}]
        if i < n:
            links.append({"from": f"Tower_{i}", "to": f"Cable_{i + 1}"})
    links.append({"from": "Export", "to": "end"})
    system = _system(1000, 10 * YEAR)
    system["flow_generated"] = n * TURBINE_FLOW
    return {"name": name, "system": system,
            "experiment": {"analyses": ["capacity"]},
            "blocks": blocks, "nodes": nodes, "hierarchies": hiers,
            "links": links, "_post": _right_angle_links}


def feeder_radial() -> dict:
    return _feeder("FeederRadial", _rep(48, 24))


def feeder_ring() -> dict:
    return _feeder("FeederRing", _rep(8, 2))


# ------------------------------------------------------------ WindFarm7
# ch-cost: WindFarm5 with the owner's price list, and Cost analysis on.
# Illustrative prices in $, typical in size for a 3.6 MW onshore turbine,
# not quotes for any real product:
#
# * Lost energy: Cost of lost flow 0.021 $ per kWh of rated flow lost.
#   The model offers rated output (43,200 kW) every hour; the real farm
#   makes 35 % of it, at $60 a MWh: 0.35 x 60 / 1,000 = 0.021 (ch-capacity).
# * System red cost 0: with k = 1 a red farm delivers nothing, so the
#   lost flow already prices every red hour. A red cost too would count
#   those hours twice.
# * Parts and materials per repair (block *Hands-on maintenance, fixed
#   cost*): pitch $4,000 (motor, battery pack or slip ring), converter
#   $15,000 (a power module), control $1,500 (a board or sensor), yaw
#   $8,000 (a yaw drive), generator $150,000 (an exchange unit), main
#   bearing $120,000, gearbox 0 (the gearbox itself is the pool's spare,
#   $500,000 since WindFarm2); Substation_TX $600,000 (repair in place or a
#   loan unit, with transport and tests); each feeder fault $40,000 (find,
#   dig, joint, test); Grid_Connection 0 (the network operator's cost).
# * Resources: the crane $80,000 a use (mobilise, rig, demobilise) plus
#   $300 an hour while it is held for the hands-on repair; the crews $150
#   an hour while they work (two contract technicians and a van).
# * Every other cost field is 0. A block in a new model has 1 in all 14
#   cost fields (Raptor 7's default), which would add $1 an hour for every
#   running block.
#
# Run as WindFarm5 (20 years, Statistics from 10, 1,000 trials, Weak Link
# on, event log for run 1), with the interim cost report (Recording:
# Interim cost, every 87,600 h): the costs count years 10 to 20, the remaining
# life of the farm. The purchase is before the window, so it is not
# counted. Costs do not change the random numbers: availability and flow
# are those of WindFarm5.
#
# Hand check of the chapter's decision (a refurbished gearbox, $300,000,
# Weibull 2.5 / 55,000 h, against a new one, $500,000, 85,000 h): each
# exchange also costs the crane, $80,000 + 240 h x $300 = $152,000, and
# about 384 h of one turbine's energy, $29,000. New: 12 x 8,760 / 75,400 h
# = 1.39 exchanges a year x $681,000 = $949,000; refurbished: 2.15 x
# $481,000 = $1,036,000. Break-even life 85,000 x 481 / 681 = 60,000 h.
PRICE_LOST_KWH = 0.021        # $ per kWh of rated flow lost
PART_PRICES = {"Pitch": 4000, "Converter": 15000, "Control": 1500,
               "Yaw": 8000, "Generator": 150000, "Bearing": 120000,
               "Gearbox": 0, "Substation_TX": 600000, "Feeder_A": 40000,
               "Feeder_B": 40000, "Grid_Connection": 0}
BLOCK_COST_KEYS = ("initial", "running_cost", "standby_cost", "idle_cost",
                   "rep_hold", "rep_per_time", "rep_fixed", "done_per_time",
                   "done_fixed", "pm_hold_cost", "pm_cost", "pm_fixed_cost",
                   "per_spare", "emer_shipping")


def windfarm7() -> dict:
    spec = windfarm5()
    spec["name"] = "WindFarm7"
    spec["system"].update(cost=1, red_cost=0, lost_cost=PRICE_LOST_KWH)
    spec["experiment"]["analyses"] = ["weak", "capacity", "cost"]
    # The interim cost report, every 10 years: the chapter shows the
    # Recording setting (the charts over time need it; Cost by category,
    # since #651, reads the end-of-run tables). Once a year would write
    # about 500 MB for 1,000 trials; every 10 years about 50 MB. Every 20
    # years (the run length) records nothing.
    spec["experiment"]["recording"].update(cost_plot=True,
                                           cost_interval=10 * YEAR)
    for block in spec["blocks"]:
        name = block["name"]
        part = name if name in PART_PRICES else name.rsplit("_", 1)[0]
        block.update(dict.fromkeys(BLOCK_COST_KEYS, 0))
        block["rep_fixed"] = PART_PRICES[part]
    for pool in spec["resources"]:
        if pool["name"] == "Crane":
            pool.update(fixed_per_use=80000, per_time_unit=300)
        else:
            pool.update(per_time_unit=150)
    return spec


# ------------------------------------------------------------ WindFarm8
# ch-capstone-windfarm (Part II capstone, "The O&M Contract"): WindFarm7,
# the farm as ch-cost left it (framework crane contract, two spare
# gearboxes reordered one for one, the illustrative price list), with the
# tender's guarantee saved as the capacity target (97 % of the energy),
# so the Overview story counts the trials (ten-year windows) that meet
# it. No interim cost record: the capstone reads end-of-run totals only,
# and the record is about 50 MB for 1,000 trials. Neither change touches
# the random numbers, so every result equals WindFarm7's.
#
# The reader's options are edits of this file: own a crane
# (Crane_mobilisation 24 h, the crane's per-use and per-hour costs 0, a
# fixed cost a year added by hand), one or three spares (Initial stock 1
# / Order level 0, or 3 / 2). Hand checks are in the chapter.
GUARANTEE = 0.97


def _guarantee_target(rbd) -> None:
    _tag_turbine_parts(rbd)      # WindFarm4's tags, carried by WindFarm7
    rbd.targets = {**(getattr(rbd, "targets", None) or {}),
                   "capacity": GUARANTEE}


def windfarm8() -> dict:
    spec = windfarm7()
    spec["name"] = "WindFarm8"
    spec["experiment"]["recording"].update(cost_plot=False)
    spec["experiment"]["recording"].pop("cost_interval", None)
    spec["_post"] = _guarantee_target
    return spec


# ------------------------------------------------------------ WindFarm9
# ch-testing-fixes ("Prove the Fix Before You Pay"): WindFarm8 after the
# board approved the transformer-sharing scheme of ch-weaklink (a mobile
# transformer: Substation_TX repair mean 240 h, SD 72 h, $12,000 a year,
# not in the model), with one more rate so that a crew-response proposal
# is one edit: Crew_response = 18 h, linked to the mean of the pre-repair
# delay of the 48 crew blocks (pitch, converter, control, yaw). The SD
# stays 24 h: a faster call-out shortens the routine wait, not the storms.
# Everything else is WindFarm8's (1,000 trials, 20 years, statistics from
# year 10, the 97 % capacity target, event log for run 1).
#
# The board's three proposals are edits the reader tests with What If:
# a third crew (resource:Crews.units=3, $180,000 a year), a priority
# call-out contract (rate:Crew_response=9, $500 extra a crew job, about
# 50 jobs a year), drivetrain condition monitoring on the 36 crane parts
# (rate:Crane_mobilisation=0: the crane is booked before the part fails;
# $3,000 a turbine a year). Hand checks are in the chapter.
SCHEME_REPAIR = (240, 72)     # mobile transformer: connect and commission
CREW_RESPONSE = 18            # mean wait for a crew at the turbine, hours


def windfarm9() -> dict:
    spec = windfarm8()
    spec["name"] = "WindFarm9"
    spec["rates"] = [*spec["rates"], {
        "name": "Crew_response", "expr": str(CREW_RESPONSE),
        "description": "Mean wait from a fault to a crew at the turbine, "
                       "hours (day shifts; lognormal, SD 24 h)"}]
    for block in spec["blocks"]:
        part = block["name"].rsplit("_", 1)[0]
        if block["name"] == "Substation_TX":
            block.update(**_rep(*SCHEME_REPAIR))
        elif part in CREW_PARTS:
            block["pre_ldt_params"] = ["@Crew_response",
                                       block["pre_ldt_params"][1]]
    return spec


# ---------------------------------------------- GaugeUpper, GaugeNet1
# ch-hierarchy: the honest Gauge3 (R = 0.820 at 2,160 h) drawn as a
# hierarchy. Inside each gauge: the sub-hierarchy Power (panel, charge
# controller, battery), then Level_Logger, then the sub-hierarchy Comms
# (the DC-DC converter, which feeds only the modems, and the radio pair).
# That is Gauge3's own order, so the reader can collapse it in place.
#
# * GaugeUpper: one gauge, the hierarchy Upper, between Start and End.
#   Same blocks, data and order as Gauge3, so the same answer: the
#   hierarchy changes the drawing, not the result.
# * GaugeNet1: three gauges on one river. The flood warning works while
#   at least 2 of the 3 gauges report (node Flood_Warning, k = 2). Middle
#   and Lower carry the names the Part Library gives an inserted copy of
#   Upper (Solar_Panel_2, Power_2, ...; the reader renames only the two
#   gauge ovals). Gauges fail independently (the model's assumption; the
#   chapter's Limits box says why that is optimistic). Hand check:
#   R = 3 * 0.820^2 - 2 * 0.820^3 = 0.914 (raptor analytic: 0.9145).
GAUGE_SITES = ("Upper", "Middle", "Lower")


def _upper_gauge() -> tuple[list, list, list, list]:
    """The gauge hierarchy Upper: its hierarchies, blocks, nodes, links."""
    gid, pid, cid = 10, 11, 12
    hiers = [
        {"id": gid, "name": "Upper", "in_id": 100, "out_id": 101},
        {"id": pid, "name": "Power", "in_id": 102, "out_id": 103,
         "parent": gid},
        {"id": cid, "name": "Comms", "in_id": 104, "out_id": 105,
         "parent": gid},
    ]
    nodes = [
        {"id": 100, "name": "Upper_In", "type": "in", "parent": gid},
        {"id": 101, "name": "Upper_Out", "type": "out", "parent": gid},
        {"id": 102, "name": "Power_In", "type": "in", "parent": pid},
        {"id": 103, "name": "Power_Out", "type": "out", "parent": pid},
        {"id": 104, "name": "Comms_In", "type": "in", "parent": cid},
        {"id": 105, "name": "Comms_Out", "type": "out", "parent": cid},
        {"id": 106, "name": "Radio_Split", "type": "regular", "parent": cid},
        {"id": 107, "name": "Either_Radio", "type": "regular",
         "k": 1, "n": 2, "parent": cid},
    ]
    power = [n for n, _ in GAUGE_CHAIN[:3]]
    blocks = ([_gauge_part(n, m, parent=pid) for n, m in GAUGE_CHAIN[:3]]
              + [_gauge_part(*GAUGE_CHAIN[3], parent=gid)]
              + [_gauge_part(n, m, parent=cid)
                 for n, m in (CONVERTER, CELL, SAT)])
    chain = lambda names: [{"from": a, "to": b}  # noqa: E731
                           for a, b in pairwise(names)]
    links = [
        *chain(["Upper_In", "Power", "Level_Logger", "Comms", "Upper_Out"]),
        *chain(["Power_In", *power, "Power_Out"]),
        *chain(["Comms_In", CONVERTER[0], "Radio_Split"]),
        {"from": "Radio_Split", "to": CELL[0]},
        {"from": "Radio_Split", "to": SAT[0]},
        {"from": CELL[0], "to": "Either_Radio"},
        {"from": SAT[0], "to": "Either_Radio"},
        {"from": "Either_Radio", "to": "Comms_Out"},
    ]
    return hiers, blocks, nodes, links


def _gauge_spec(name: str, home_links: list[dict],
                home_nodes: list[dict]) -> dict:
    hiers, blocks, nodes, links = _upper_gauge()
    return {"name": name, "system": _system(1000, 2160), "blocks": blocks,
            "nodes": [{"id": 1, "name": "start", "type": "start"},
                      {"id": 2, "name": "end", "type": "end"},
                      *home_nodes, *nodes],
            "hierarchies": hiers, "links": [*links, *home_links]}


def gauge_upper() -> dict:
    return _gauge_spec("GaugeUpper", [{"from": "start", "to": "Upper"},
                                      {"from": "Upper", "to": "end"}], [])


def _add_two_gauges(rbd) -> None:
    """Do what the chapter's reader does: save Upper as an assembly,
    insert it twice, rename the copies Middle and Lower, and link them
    from Gauge_Split (Start may have only one link out) to Flood_Warning."""
    from raptor.api.build import _fix_link_counts, next_id, sync_counts, validate
    from raptor.api.library.assembly import (
        add_local_part, assembly_from_elements, insert_assembly,
    )
    from raptor.core.fileio.rbdlib import make_link_row

    gauge = assembly_from_elements(rbd, ["Hier:10"], name="River_Gauge")
    add_local_part(rbd, gauge)          # listed in the Part Library
    hier_rows = rbd.section("HIERARCHY_DATA").rows
    for site in GAUGE_SITES[1:]:
        made = insert_assembly(rbd, gauge)
        top = next(r for r in hier_rows
                   if str(r["ID"]) in map(str, made["elements"]["hier"])
                   and r.get("Parent") in ("0", 0))
        top["hierarchyName"] = site
        hid = int(top["ID"])
        for ftype, fid, ttype, tid in (("Node", 4, "Hier", hid),
                                       ("Hier", hid, "Node", 3)):
            rbd.section("LINK_DATA").rows.append(make_link_row(
                next_id(rbd, "LINK_DATA"), ftype, fid, ttype, tid))
    _fix_link_counts(rbd)
    sync_counts(rbd)
    errors = [i for i in validate(rbd) if i.startswith("ERROR")]
    if errors:
        raise RuntimeError("GaugeNet1: " + "; ".join(errors))


def gauge_net1() -> dict:
    spec = _gauge_spec(
        "GaugeNet1",
        [{"from": "start", "to": "Gauge_Split"},
         {"from": "Gauge_Split", "to": "Upper"},
         {"from": "Upper", "to": "Flood_Warning"},
         {"from": "Flood_Warning", "to": "end"}],
        [{"id": 3, "name": "Flood_Warning", "type": "regular",
          "k": 2, "n": 3},
         {"id": 4, "name": "Gauge_Split", "type": "regular"}])
    spec["_post"] = _add_two_gauges
    return spec


# ----------------------------------------------- Hospital1, Hospital2
# ch-standby: Northvale Hospital's emergency power (thread T2 starts).
# The mains feeds the essential bus through an automatic transfer switch
# (ATS). Two 1 MW diesel generators wait in the basement in cold
# standby; either one carries the essential load (about 750 kW). The
# node Source_Select is the standby logic: k = 1, k* = 1, cold standby,
# priority return (the ATS goes back to the mains when it returns) and
# "try automatic switchover before manual" (the controller starts the
# lag set when the lead set will not start).
#
# * Mains: exponential 2,190 h, about 4 interruptions a year; repair
#   lognormal mean 2 h, sd 3 (most are short, a storm makes a few long).
# * Gen_A, Gen_B: the running failure (fail to run), exponential
#   1,000 h of running; repair lognormal 24 h, sd 12 (the service firm's
#   call-out and parts). A cold set does not age while it waits.
# * Link switch data: Mains priority 10, Auto Prob 1, no switch time.
#   Gen_A priority 20, Gen_B 30: Auto Prob 0.97 (fail to start 3 % a
#   demand, typical of monthly-tested commercial sets), Auto Time 10 s
#   (start, reach speed, transfer: the usual code limit), Manual Time
#   1 h (the duty engineer starts the set by hand at its panel).
# * ATS: the switch hardware, in series: exponential 150,000 h (about
#   once in 17 years: controller, sensing or contactor faults); repair
#   lognormal 8 h, sd 4, with the essential bus dark meanwhile. A
#   bypass-isolation ATS (the chapter's option) lets the engineer put
#   the load on the bypass in about 0.5 h (repair lognormal 0.5, 0.25).
#
# Run: 20 years, 1,000 trials, Weak Link analysis on (block states).
# Hand check, minutes a year: ATS 8,760/150,000 x 8 h = 28.0; switching
# gaps 4 x 10 s = 0.7; start failures with one set 4 x 0.03 x 60 = 7.2,
# with two (independent) 4 x 0.03^2 x 60 = 0.2. The simulation's start
# failures cost more (about 3.5 min with two sets): RAPTOR draws a set's
# next switch (automatic or manual) when it goes to standby, so a set
# whose start would fail is skipped and stays so until both are needed.
# Hospital2: the same with a third set Gen_C (priority 40).
HOSPITAL_GEN = {"fail_dist": EXP, "fail_params": [1000], **_rep(24, 12)}
GEN_START = {"a_prob": 0.97, "auto_time": 10 / 3600, "man_time": 1}


def _hospital(name: str, sets: int) -> dict:
    gens = [f"Gen_{c}" for c in "ABC"[:sets]]
    links = [{"from": "start", "to": "Supply_Split"},
             {"from": "Supply_Split", "to": "Mains"},
             {"from": "Mains", "to": "Source_Select", "cold_pri": 10,
              "a_prob": 1, "auto_time": 0, "man_time": 0}]
    for i, gen in enumerate(gens):
        links += [{"from": "Supply_Split", "to": gen},
                  {"from": gen, "to": "Source_Select",
                   "cold_pri": 20 + 10 * i, **GEN_START}]
    links += [{"from": "Source_Select", "to": "ATS"},
              {"from": "ATS", "to": "end"}]
    return {
        "name": name,
        "system": _system(1000, 20 * YEAR),
        "experiment": {"analyses": ["weak"],
                       "recording": {"event_log": True,
                                     "event_log_all_runs": False,
                                     "event_log_runs": 1}},
        "blocks": [
            {"name": "Mains", "fail_dist": EXP, "fail_params": [2190],
             **_rep(2, 3)},
            *({"name": g, **HOSPITAL_GEN} for g in gens),
            {"name": "ATS", "fail_dist": EXP, "fail_params": [150000],
             **_rep(8, 4)},
        ],
        "nodes": [{"id": 1, "name": "start", "type": "start"},
                  {"id": 2, "name": "Supply_Split", "type": "regular"},
                  {"id": 3, "name": "Source_Select", "type": "regular",
                   "k": 1, "n": 1 + sets, "k_star": 1, "cold": 1,
                   "pr": 1, "autos": 1},
                  {"id": 4, "name": "end", "type": "end"}],
        "links": links,
    }


def hospital1() -> dict:
    return _hospital("Hospital1", 2)


def hospital2() -> dict:
    return _hospital("Hospital2", 3)


# ------------------------------------------------------------ Hospital3
# ch-advisor ("Is My Model Right?"): a colleague's version of the
# hospital, sent for a check before it goes to the board. It is Hospital2
# (three sets) with the decisions of ch-standby and ch-pm put in (the
# bypass-isolation ATS, repair 0.5 h, sd 0.25; a monthly test run of
# 0.5 h on each set, from the calendar triggers Test_A, Test_B and
# Test_C, about ten days apart), 200 trials, and five mistakes:
#
# 1. Gen_A depends on Mains (forced idle every time Mains goes down):
#    the colleague meant "Gen_A waits while the mains is up", which the
#    standby logic already does. Advisor M-STR-002 (exact, warning).
# 2. Gen_C was drawn new from the palette and its failure and repair data
#    were never entered: the default exponential 100 h, lognormal 10 h,
#    sd 2. Advisor M-DAT-001 (exact, warning).
# 3. The three tests are frequency PM (every 730 h of operation), not
#    "Triggered by a PM trigger": the triggers exist but no block uses
#    them. A cold set at standby stress 0 never counts operating time, so
#    the test never happens. Advisor M-PM-005 (exact, warning, one per
#    set) and M-PM-003 (heuristic, advice: all three on one schedule).
# 4. The ATS has the service firm's call-out (lognormal 24 h, sd 12) as a
#    pre-repair delay. With the bypass-isolation ATS the electrician puts
#    the load on the bypass in about 0.5 h, so the bus is not dark while
#    the firm travels. Found after a run: R-LOG-101 (statistical).
# 5. Auto Time 10 and Manual Time 60 on the three generator links: 10
#    seconds and 60 minutes typed into fields in hours (the model's time
#    unit), so each start takes 10 hours. M-STR-004 (automatic slower
#    than manual) is silent, because both have the same mistake; the
#    reader finds it by comparing the dark time and the MDT with a hand
#    estimate. With Manual Time put right (1 h) the rule fires.
#
# M-DAT-007 (constant failure rate under PM) fires on every set and is
# correct in general but not here: the test finds a failed starter, it is
# not meant to reduce running failures. The chapter ignores it with that
# reason. Hospital3Fixed is the model after all five fixes (the M-DAT-007
# dismissal saved in it), for the reader to compare.
HOSPITAL_TESTS = [{"name": f"Test_{c}", "dist": 19, "params": [730, 0, 0],
                   "init_used": off}
                  for c, off in zip("ABC", (0, 243, 487))]
BYPASS_ATS = _rep(0.5, 0.25)
CALL_OUT = {"pre_ldt_dist": LOGN, "pre_ldt_params": [24, 12]}
# pm_freq 730 in both: the reader ticks "Triggered by a PM trigger" and
# the frequency stays in the file, so the shipped fix matches their copy.
TEST_PM = {"uses_pm": 1, "pm_dist": 19, "pm_params": [0.5, 0, 0],
           "pm_spare": 0, "pm_freq": 730}
TEST_REASON = ("The monthly test run finds a failed starter before a "
               "mains outage does, and the 3 % failed-start chance (Auto "
               "Prob 0.97) assumes it. It is not meant to reduce running "
               "failures.")


def _hospital3(name: str, fixed: bool) -> dict:
    spec = _hospital(name, 3)
    spec["system"]["num_runs"] = 200
    spec["triggers"] = HOSPITAL_TESTS
    for block in spec["blocks"]:
        gen = block["name"].startswith("Gen_")
        if block["name"] == "ATS":
            block.update(**BYPASS_ATS)
            if not fixed:
                block.update(**CALL_OUT)
        elif gen:
            block.update(**TEST_PM)
            if fixed:
                block.update(pm_triggered=1,
                             pm_trig="Test_" + block["name"][-1])
            else:
                block.update(pm_triggered=0)
            if block["name"] == "Gen_A" and not fixed:
                block.update(dep_type="RBDBlock", dep_num=1, dep_idle=100)
            if block["name"] == "Gen_C" and not fixed:
                for key in ("fail_dist", "fail_params", "repair_dist",
                            "repair_params"):
                    block.pop(key, None)
    if not fixed:
        for link in spec["links"]:
            if str(link["from"]).startswith("Gen_"):
                link.update(auto_time=10, man_time=60)
    else:
        spec["_post"] = _ignore_test_advice
    return spec


def _ignore_test_advice(rbd) -> None:
    from raptor.api.advisor import ignore
    ignore.ignore(rbd, "M-DAT-007", "", TEST_REASON)


def hospital3() -> dict:
    return _hospital3("Hospital3", fixed=False)


def hospital3_fixed() -> dict:
    return _hospital3("Hospital3Fixed", fixed=True)


# ---------------------------------------------- Hospital4, Hospital4AB
# ch-capstone ("What Does a Theatre See?"): Hospital3Fixed (the
# essential bus as ch-advisor and ch-debugger left it, 2.5 min dark a
# year) carried on downstream to the six operating theatres. The board's
# target is 99.995 % for the theatre supply: the minutes in which any
# theatre is without its critical supply, about 26 a year.
#
# Hospital4 is the plant as built ("N": one of each):
# * Ess_Board: the essential switchboard's theatre section (busbar and
#   main breaker). Exponential 4,000,000 h (once in about 460 years);
#   repair lognormal 24 h, sd 12 (isolate, repair, test: about a day).
# * Feeder: the outgoing breaker and about 200 m of cable in the riser to
#   the theatre plant room. Exponential 1,460,000 h (once in about 170
#   years); repair lognormal 16 h, sd 12 (find the fault, then a joint or
#   a temporary cable).
# * The theatre UPS, online double conversion, in three parts:
#   - Battery: its life is its autonomy, fixed 3 h of running at the
#     theatre load; it runs only while its input is dark (cold standby
#     in the node Ride_Through, behind Feeder, priority return, Auto
#     Prob 1, Auto Time 0: the inverter never sees the gap). Its repair
#     is the time until it is full again, counted from when it ran out:
#     the rest of the outage that emptied it, then the charge. Fixed
#     48 h, longer than nearly every outage, so the battery never
#     recharges in the dark. RAPTOR keeps a block's age between runs,
#     so the monthly UPS check (trigger UPS_Check, PM 0.25 h) puts it
#     back to a full 3 h; between checks the short gaps add up (a few
#     minutes a month at most).
#   - UPS: rectifier, inverter, controls, fans and capacitors. Exponential
#     70,000 h (once in 8 years); the maker's engineer, pre-repair
#     delay lognormal 24 h, sd 12 (the call-out of ch-advisor's firm);
#     repair lognormal 4 h, sd 2. The load goes to the static bypass.
#   - Bypass: the static bypass switch, cold standby in the node UPS_Out
#     (priority 20). Auto Prob 0.95: about 1 UPS failure in 20 drops
#     the load before the switch closes; then the electrician closes the
#     maintenance bypass, Manual Time 0.5 h (as with the ATS bypass).
#     Exponential 500,000 h; repair lognormal 4 h, sd 2.
# * Theatre_DB: the UPS-backed theatre distribution board. Exponential
#   2,200,000 h (once in about 250 years); repair lognormal 24 h, sd 12.
# * IPS_1 to IPS_6: each theatre's isolated power supply panel (the
#   isolating transformer, its breakers and the insulation monitor), the
#   IT supply of a group 2 medical location. Exponential 1,750,000 h
#   each (once in 200 years a panel; six of them: once in 33 years);
#   repair lognormal 6 h, sd 3, after a pre-repair delay fixed at the
#   rate IPS_delivery, 24 h: the hospital holds no spare transformer and
#   the maker delivers next day. The option "a spare on the shelf" is
#   rate:IPS_delivery=0 (one spare, re-ordered after use; a second
#   failure within the four-week re-order is about 1 in 400, left out).
# * All_Theatres: 6 of 6, as the board counts a minute in which any
#   theatre is dark (the Advisor's M-STR-003 is ignored with that
#   reason). The board's 99.995 % is saved as the availability target.
# The values are typical of published survey data for power equipment,
# rounded for teaching; not data for any product.
#
# Hospital4AB is the "2N" design: Ess_Board feeds two paths, A and B,
# each with its own Feeder, Battery, UPS, Bypass and Theatre_DB (the
# same data). Each theatre's IPS panel takes either path through an
# automatic changeover (Changeover_1..6: exponential 4,400,000 h, repair
# lognormal 4 h, sd 2). Both paths are live, so a node Either_n (1 of 2,
# not cold) stands for the changeover's switching; its transfer time
# (under 0.5 s) is left out. Ess_Board stays common to both.
# Run: 20 years, 1,000 trials (the downstream failures are rare).
THEATRES = 6
THEATRE_TARGET = 0.99995
IPS_DELIVERY = 24
UPS_BATTERY = {"fail_dist": 19, "fail_params": [3.0],
               "repair_dist": 19, "repair_params": [48.0],
               **{k: v for k, v in TEST_PM.items()},
               "pm_params": [0.25, 0, 0], "pm_triggered": 1,
               "pm_trig": "UPS_Check", "pm_refresh": 1}
BATTERY_REASON = ("The battery's life is its autonomy: 3 h of running at "
                  "the theatre load. Its repair is the time until it is "
                  "full again, counted from when it ran out: the rest of "
                  "the outage that emptied it, then the charge.")
ALL_THEATRES_REASON = ("The board counts a minute in which any of the six "
                       "theatres is without its critical supply, so all 6 "
                       "are needed.")


def _theatre_path(sfx: str, feed: str) -> tuple[list, list, list]:
    """Feeder, battery, UPS, bypass and theatre board from `feed`; names
    end in `sfx` ("" for the one path of Hospital4, "_A"/"_B")."""
    def n(base: str) -> str:
        return base + sfx
    blocks = [
        {"name": n("Feeder"), "fail_dist": EXP, "fail_params": [1_460_000],
         **_rep(16, 12)},
        {"name": n("Battery"), **UPS_BATTERY},
        {"name": n("UPS"), "fail_dist": EXP, "fail_params": [70_000],
         **_rep(4, 2), "pre_ldt_dist": LOGN, "pre_ldt_params": [24, 12]},
        {"name": n("Bypass"), "fail_dist": EXP, "fail_params": [500_000],
         **_rep(4, 2)},
        {"name": n("Theatre_DB"), "fail_dist": EXP,
         "fail_params": [2_200_000], **_rep(24, 12)},
    ]
    cold = {"type": "regular", "k": 1, "n": 2, "k_star": 1, "cold": 1,
            "pr": 1, "autos": 1}
    nodes = [{"name": n("Ride_Through"), **cold},
             {"name": n("UPS_Split"), "type": "regular"},
             {"name": n("UPS_Out"), **cold}]
    instant = {"a_prob": 1, "auto_time": 0, "man_time": 0}
    links = [
        {"from": feed, "to": n("Feeder")},
        {"from": n("Feeder"), "to": n("Ride_Through"), "cold_pri": 10,
         **instant},
        {"from": "Supply_Split", "to": n("Battery")},
        {"from": n("Battery"), "to": n("Ride_Through"), "cold_pri": 20,
         **instant},
        {"from": n("Ride_Through"), "to": n("UPS_Split")},
        {"from": n("UPS_Split"), "to": n("UPS")},
        {"from": n("UPS_Split"), "to": n("Bypass")},
        {"from": n("UPS"), "to": n("UPS_Out"), "cold_pri": 10, **instant},
        {"from": n("Bypass"), "to": n("UPS_Out"), "cold_pri": 20,
         "a_prob": 0.95, "auto_time": 0, "man_time": 0.5},
        {"from": n("UPS_Out"), "to": n("Theatre_DB")},
    ]
    return blocks, nodes, links


def _hospital4(name: str, two_n: bool) -> dict:
    spec = _hospital3(name, fixed=True)
    spec["system"]["num_runs"] = 1000
    spec["triggers"] = [*HOSPITAL_TESTS,
                        {"name": "UPS_Check", "dist": 19,
                         "params": [730, 0, 0], "init_used": 100}]
    spec["rates"] = [{"name": "IPS_delivery", "expr": str(IPS_DELIVERY),
                      "description": "Wait for a new isolating transformer, "
                                     "hours (no spare held: the maker's "
                                     "next-day delivery; 0 with a spare "
                                     "on the shelf)"}]
    spec["blocks"].append({"name": "Ess_Board", "fail_dist": EXP,
                           "fail_params": [4_000_000], **_rep(24, 12)})
    nodes = [n for n in spec["nodes"] if n["type"] != "end"]
    links = [lk for lk in spec["links"] if lk["to"] != "end"]
    links.append({"from": "ATS", "to": "Ess_Board"})
    if two_n:
        nodes.append({"name": "Board_Split", "type": "regular"})
        links.append({"from": "Ess_Board", "to": "Board_Split"})
        for sfx in ("_A", "_B"):
            b, n, lk = _theatre_path(sfx, "Board_Split")
            spec["blocks"] += b
            nodes += [*n, {"name": "DB_Split" + sfx, "type": "regular"}]
            links += [*lk, {"from": "Theatre_DB" + sfx,
                            "to": "DB_Split" + sfx}]
    else:
        b, n, lk = _theatre_path("", "Ess_Board")
        spec["blocks"] += b
        nodes += [*n, {"name": "IPS_Split", "type": "regular"}]
        links += [*lk, {"from": "Theatre_DB", "to": "IPS_Split"}]
    for i in range(1, THEATRES + 1):
        ips = f"IPS_{i}"
        spec["blocks"].append(
            {"name": ips, "fail_dist": EXP, "fail_params": [1_750_000],
             **_rep(6, 3), "pre_ldt_dist": 19,
             "pre_ldt_params": ["@IPS_delivery"]})
        if two_n:
            either, change = f"Either_{i}", f"Changeover_{i}"
            nodes.append({"name": either, "type": "regular", "k": 1, "n": 2})
            spec["blocks"].append(
                {"name": change, "fail_dist": EXP,
                 "fail_params": [4_400_000], **_rep(4, 2)})
            links += [{"from": "DB_Split_A", "to": either},
                      {"from": "DB_Split_B", "to": either},
                      {"from": either, "to": change},
                      {"from": change, "to": ips}]
        else:
            links.append({"from": "IPS_Split", "to": ips})
        links.append({"from": ips, "to": "All_Theatres"})
    nodes += [{"name": "All_Theatres", "type": "regular", "k": THEATRES,
               "n": THEATRES},
              {"name": "end", "type": "end"}]
    for i, node in enumerate(nodes, 1):
        node["id"] = i
    spec["nodes"] = nodes
    spec["links"] = [*links, {"from": "All_Theatres", "to": "end"}]
    spec["_post"] = _theatre_post
    return spec


def _theatre_post(rbd) -> None:
    """The board's 99.995 % as the availability target (it draws the
    target line and the Story's verdict; it never changes the run), and
    the three findings ignored with their reasons."""
    from raptor.api.advisor import ignore
    rbd.targets = {**(getattr(rbd, "targets", None) or {}),
                   "availability": THEATRE_TARGET}
    _ignore_test_advice(rbd)
    for row in rbd.sections["BLOCK_DATA"].rows:
        if row["blockName"].startswith("Battery"):
            for rule in ("M-DAT-002", "M-VAL-000"):
                ignore.ignore(rbd, rule, f"block:{row['ID']}", BATTERY_REASON)
    for row in rbd.sections["NODE_DATA"].rows:
        if row["Name"] == "All_Theatres":
            ignore.ignore(rbd, "M-STR-003", f"node:{row['ID']}",
                          ALL_THEATRES_REASON)


def hospital4() -> dict:
    return _hospital4("Hospital4", two_n=False)


def hospital4_ab() -> dict:
    return _hospital4("Hospital4AB", two_n=True)


# ------------------------------- Hospital5Lead, Hospital5Demand, Hospital5
# ch-events ("When the Lights Go Out"): the board's risk register asks for
# a chance per demand: when the mains fails, is the essential bus back
# within 10 seconds (the probability of failure on demand)? And
# ch-standby's Limits left out the ATS's failure to transfer, about 1
# demand in 500, which keeps all three sets off the bus at once.
#
# One demand, with no time: Bernoulli events, each drawn once at hour 0
# of a trial. A timed run of an events-only diagram lasts its run length
# (1 h here, as Raptor 7), so a failed trial is down for its whole hour
# and Availability equals Reliability; MDT is the run length.
#
# Hospital5Lead is today's plant: the ATS starts the lead set, and tries
# the next only after the lead set's crank attempts fail (longer than
# 10 s, ch-standby, ch-debugger). So within 10 s only the lead set counts:
# Start_Lead 0.97 (a set tested monthly fails to start on about 3 % of
# demands: 1 % at the start itself, 2 % hidden faults found by the
# monthly test, ch-standby) in series with ATS_Transfer 0.998
# (controller, sensing or contactor faults: about 1 in 500, typical of
# published survey figures). Hand R = 0.998 x 0.97 = 0.96806 (1 in 31).
#
# Hospital5Demand is the option "start all three at once and close the
# first set that is ready" (a simultaneous-start controller): Start_A,
# Start_B, Start_C 0.97 into Any_Set (1 of 3: either set carries the
# 750 kW), then ATS_Transfer. Hand R = 0.998 x (1 - 0.03^3) = 0.997973
# (1 in 490), the exact solver the same. It holds only if the starts fail
# independently; a common cause (beta factor) is the chapter's
# Common_Start event, added by the reader (0.9994 for beta 2 %).
# Hospital5Common is Hospital5Demand with that event, Common_Start 0.9994
# in series after Any_Set (the reader's model at the end of the step):
# a common cause fails all three starts on beta x 3 % = 0.06 % of
# demands. Exact 0.997374 (1 in 381); with ATS_Transfer 0.9995, 0.998873
# (1 in 888): the line is met only if beta <= about 1.6 %.
# Options: the dual-controller ATS is ATS_Transfer 0.9995; weekly tests
# are the starts at 0.985 (ch-standby's hand estimate). 10,000 trials.
#
# Hospital5 is Hospital3Fixed (20 years) with the failure to transfer at
# each mains failure: the ATS depends on Mains with the Effects Nothing
# 99.8 %, Failure 0.2 %. Each time the mains fails, the ATS draws once:
# 1 in 500 it fails, and the electrician closes the bypass (the bypass-
# isolation ATS's repair, lognormal 0.5 h, sd 0.25). The ATS keeps its
# own failures. Auto Prob stays on each set's link (its failure to
# start); the transfer, common to all sets, cannot go there. Hand: 4
# outages a year x 0.002 x 30 min = 0.24 min a year on top of
# Hospital3Fixed's 2.5.
DEMAND_EVENTS = (("Start_A", 0.97), ("Start_B", 0.97), ("Start_C", 0.97),
                 ("ATS_Transfer", 0.998))
ATS_TRANSFER_FAIL = 0.2   # % of mains failures


def hospital5_lead() -> dict:
    return {
        "name": "Hospital5Lead",
        "system": _system(10000, 1),
        "events": [{"name": "Start_Lead", "prob": 0.97},
                   {"name": "ATS_Transfer", "prob": 0.998}],
        "nodes": [{"id": 1, "name": "start", "type": "start"},
                  {"id": 2, "name": "end", "type": "end"}],
        "links": [{"from": "start", "to": "Start_Lead"},
                  {"from": "Start_Lead", "to": "ATS_Transfer"},
                  {"from": "ATS_Transfer", "to": "end"}],
    }


def hospital5_demand() -> dict:
    links = [{"from": "start", "to": "Set_Split"}]
    for name, _p in DEMAND_EVENTS[:3]:
        links += [{"from": "Set_Split", "to": name},
                  {"from": name, "to": "Any_Set"}]
    links += [{"from": "Any_Set", "to": "ATS_Transfer"},
              {"from": "ATS_Transfer", "to": "end"}]
    return {
        "name": "Hospital5Demand",
        "system": _system(10000, 1),
        "events": [{"name": n, "prob": p} for n, p in DEMAND_EVENTS],
        "nodes": [{"id": 1, "name": "start", "type": "start"},
                  {"id": 2, "name": "Set_Split", "type": "regular"},
                  {"id": 3, "name": "Any_Set", "type": "regular",
                   "k": 1, "n": 3},
                  {"id": 4, "name": "end", "type": "end"}],
        "links": links,
    }


COMMON_START = 0.9994   # beta 2 % of a 3 % failure to start


def hospital5_common() -> dict:
    spec = hospital5_demand()
    spec["name"] = "Hospital5Common"
    spec["events"].insert(3, {"name": "Common_Start", "prob": COMMON_START})
    spec["links"] = [lk for lk in spec["links"] if lk["from"] != "Any_Set"]
    spec["links"] += [{"from": "Any_Set", "to": "Common_Start"},
                      {"from": "Common_Start", "to": "ATS_Transfer"}]
    return spec


def hospital5() -> dict:
    spec = _hospital3("Hospital5", fixed=True)
    mains = next(i for i, b in enumerate(spec["blocks"], 1)
                 if b["name"] == "Mains")
    for block in spec["blocks"]:
        if block["name"] == "ATS":
            block.update(dep_type="RBDBlock", dep_num=mains,
                         dep_nothing=100 - ATS_TRANSFER_FAIL, dep_idle=0,
                         dep_pm=0, dep_fail=ATS_TRANSFER_FAIL)
    return spec


# ------------------------------------------------------------ Airliner1
# ch-phasing: one regional airliner, flight after flight. Each cycle is a
# turnaround at the gate (non-mission) and one sector of 1.75 h block time
# in seven mission phases. Three independent hydraulic systems (Hyd_1,
# Hyd_2: engine-driven pumps; Hyd_3: electric pump), each a fault that
# makes the system inoperative (pump, leak, low quantity, overheat) about
# once every 3,000 flight hours: assumed, a typical order for a regional
# aircraft, rounded. The pumps run only with the engines (stress 0 at the
# gate, 1 from taxi out to taxi in). Time to restore at the line: the
# engineer and the part reach the aircraft (fixed 2 h, so a system never
# comes back in the flight it failed in) and a repair, lognormal mean 3 h,
# sd 1.5 h. The node Hyd_Need is the need of each phase: the gate Linked
# (nothing needed); taxi out 3 of 3, the dispatch rule with no MEL relief
# (a failure before take-off is a return to the gate); take-off and
# landing 2 of 3 (gear, flaps, brakes, spoilers, steering normal); climb,
# cruise and descent 1 of 3 (flight controls); taxi in 1 of 3. A trial is
# 1,000 flights (cycle-terminated); 20 trials.
#
# Airliner1Relief: the same with the MEL relief, taxi out 2 of 3 (dispatch
# with one system inoperative). The chapter's reader makes it in the
# Phases window.
#
# Hand checks (one flight, from pushback): with Hyd_2 inoperative both
# others must last to the end of the landing, 1.65 h: R = exp(-2 x 1.65 /
# 3000) = 0.998901 (1 in 910). Per phase alone (2 of 2): take-off 0.05 h
# 1 in 30,000, landing 0.1 h 1 in 15,000; together 1 in 10,000. All three
# working: P(2 of 3 lost by 1.65 h) = 3p^2 - 2p^3, p = 1 - exp(-1.65/3000):
# 9.1e-7, 1 in 1.1 million.
AIRLINER_PHASES = (("Turnaround", 0, 0.75), ("Taxi_Out", 1, 0.2),
                   ("Take_Off", 1, 0.05), ("Climb", 1, 0.3),
                   ("Cruise", 1, 0.7), ("Descent", 1, 0.3),
                   ("Landing", 1, 0.1), ("Taxi_In", 1, 0.1))
AIRLINER_NEED = {"Turnaround": "L", "Take_Off": "2", "Climb": "1",
                 "Cruise": "1", "Descent": "1", "Landing": "2",
                 "Taxi_In": "1"}
HYD_SYSTEMS = ("Hyd_1", "Hyd_2", "Hyd_3")
HYD_MTBF = 3000            # flight hours between faults, each system
AIRLINER_FLIGHTS = 1000    # flights in one trial


def _airliner(name: str, dispatch_k: int) -> dict:
    need = {**AIRLINER_NEED, "Taxi_Out": str(dispatch_k)}
    links = [{"from": "start", "to": "Hyd_Split"}]
    for hyd in HYD_SYSTEMS:
        links += [{"from": "Hyd_Split", "to": hyd},
                  {"from": hyd, "to": "Hyd_Need"}]
    links.append({"from": "Hyd_Need", "to": "end"})
    stress = ["A: 0.000" if p == "Turnaround" else "A: 1.000"
              for p, _m, _d in AIRLINER_PHASES]
    return {
        "name": name,
        "system": {"units": "hours", "termination_type": "CycleSim",
                   "term_condition": AIRLINER_FLIGHTS, "num_runs": 20},
        "blocks": [{"name": hyd, "fail_dist": EXP, "fail_params": [HYD_MTBF],
                    **_rep(3, 1.5), "pre_ldt_dist": FIXED,
                    "pre_ldt_params": [2, 0, 0]} for hyd in HYD_SYSTEMS],
        "nodes": [{"id": 1, "name": "start", "type": "start"},
                  {"id": 2, "name": "Hyd_Split", "type": "regular"},
                  {"id": 3, "name": "Hyd_Need", "type": "regular",
                   "k": 2, "n": 3},
                  {"id": 4, "name": "end", "type": "end"}],
        "links": links,
        "phases": [{"name": p, "mission": m, "dist": FIXED,
                    "params": [d, 0, 0]} for p, m, d in AIRLINER_PHASES],
        "phase_states": {"Hyd_Need": [need[p] for p, _m, _d in AIRLINER_PHASES],
                         **{hyd: stress for hyd in HYD_SYSTEMS}},
        "_post": _mission_flags,
    }


def _mission_flags(rbd) -> None:
    """Store each phase's Mission flag as 1 or 0, as Raptor 7 does.
    `build_from_spec` writes "True"/"False", and the Phases window shows
    "False" as Mission Yes (reported; the engine reads it right)."""
    for row in rbd.sections["PHASES"].rows:
        row["Mission"] = "1" if str(row["Mission"]) in ("True", "1") else "0"


def airliner1() -> dict:
    return _airliner("Airliner1", 3)


def airliner1_relief() -> dict:
    return _airliner("Airliner1Relief", 2)


# ------------------------------------------------- Airliner2, Airliner2FC3
# ch-capstone-flight ("The Flight"): the aircraft of ch-phasing with the
# rest of the systems that decide a dispatch: the two engines, the
# electrical sources (two engine generators and the APU), the three
# hydraulic systems with ch-phasing's decision (dispatch 2 of 3) and two
# flight computers. The question: will a third flight computer bring the
# technical dispatch reliability to the partner contract's 99.75 %?
#
# Phases: ch-phasing's flight, with the 45-minute turnaround split into
# Turnaround (42 min, not mission time) and Pushback (3 min, the start of
# the mission: the engines start on APU air, and the dispatch check is
# the system state at its first instant). From Taxi_Out on, each need is
# what the flight needs.
#
# Engines Eng_1, Eng_2: an in-flight shutdown or a failed start about once
# in 50,000 engine hours (assumed, a typical order for a regional
# turbofan, rounded); repair: 4 h to reach the aircraft and find the
# fault, then lognormal mean 8 h, sd 4. Cut in Turnaround (engines off):
# no wear, and their dependents stop. The cell is "C: 0.000": the engine
# ages a Cut block at the value that the cell carries, and the Phases
# window keeps the old stress (1.000) hidden when a cell is set to Cut,
# so "C: 1.000" would wear the engines at the gate (reported; the
# results differ by noise only). Eng_Need 2 of 2 from Pushback to
# Landing (an engine shutdown ends a flight early: a return, a diversion
# or a landing on one engine), 1 of 2 in Taxi_In.
#
# Gen_1, Gen_2 (engine-driven generator and its control unit): about once
# in 5,000 h; Hyd_1, Hyd_2 (engine-driven pumps): ch-phasing's 3,000 h.
# Each depends on its engine (Idle 100 %): with the engine off at the gate
# or shut down, it stops. Hyd_3 has an electric pump (stress 0 at the
# gate, as in ch-phasing; Hyd_1 and Hyd_2 keep their 0 too, which the
# dependency makes moot).
#
# APU: about once in 1,000 APU running hours (pessimistic: it includes
# faults found at the start). Power_Need is a cold standby node, k* 2:
# Gen_1 (priority 10), Gen_2 (20), APU (30). At the gate (k 1) the
# generators are idle, so the APU carries the aircraft and wears (0.7 h a
# cycle; plus Pushback when the dispatch rule needs all three). From the
# taxi it waits in standby (SB stress 0) and starts when a generator stops:
# Auto Prob 0.9 (an in-flight start of a cold-soaked APU, assumed), Auto
# Time 0, Manual Time 0.25 h (a second try, too late for the rule). The
# flight needs 2 sources (company rule: with one source left, land at the
# nearest suitable airport); Taxi_In 1.
#
# Dispatch (the Pushback cell): today's MEL needs all three sources
# (Power_Need 3); the MMEL relief (the APU, or one generator with the APU
# running for the whole flight) is 2 of 3. Hyd_Need 2 (ch-phasing).
# FC_Need 2 of 2 (no MMEL relief; RNP approaches need both); 1 in flight.
# FC_1, FC_2: about once in 15,000 h each; both run whenever the aircraft
# has power, the gate included (no phase cells). Airliner2FC3 adds FC_3,
# with dispatch 2 of 3 and 1 of 3 in flight.
#
# Repair of every LRU: ch-phasing's 2 h plus lognormal mean 3 h, sd 1.5.
# 50 trials of 1,000 flights.
#
# Hand checks (per cycle; departures held per fault from a fault time
# uniform over the running time and the repair law: a fault at the gate
# 2.37, in flight 1.87, a flight computer 2.00, an engine 4.67): APU 0.75 /
# 1000 x 2.31 = 1.73e-3 (2.37 for the 0.70 h at the gate; a fault in the
# 0.05 h of Pushback loses that flight); generators 2 x 1.8 / 5000 x 1.87
# = 1.35e-3; flight computers 2 x 2.5 / 15000 x 2.00 = 0.67e-3; engines
# 2 x 1.8 / 50000 x 4.67 = 0.34e-3; two hydraulic systems about 0.005e-3;
# the first Pushback of each run 0.1 / 1000 = 0.1e-3 (at t=0 the cold
# standby check parks the APU, so only the first Pushback of a run draws
# its Auto Prob; Raptor 7 does the same; only where Pushback needs 3).
# Total 4.2e-3, 1 in 240. Power_Need has Return alternates (PR) ticked:
# without it the APU keeps running after Pushback (1 in 236). Flight with the APU inoperative: exp(-2 x 1.7 / 5000)
# for the generators, exp(-2 x 1.7 / 50000) for the engines. With Gen_1
# inoperative (the APU running): Gen_2, the APU and the engines over 1.7 h.
AIRLINER2_PHASES = (("Turnaround", 0, 0.7), ("Pushback", 1, 0.05),
                    ("Taxi_Out", 1, 0.2), ("Take_Off", 1, 0.05),
                    ("Climb", 1, 0.3), ("Cruise", 1, 0.7),
                    ("Descent", 1, 0.3), ("Landing", 1, 0.1),
                    ("Taxi_In", 1, 0.1))
AIRLINER2_NEED = {
    "Eng_Need":   ("L", "2", "2", "2", "2", "2", "2", "2", "1"),
    "Power_Need": ("1", "3", "2", "2", "2", "2", "2", "2", "1"),
    "Hyd_Need":   ("L", "2", "2", "2", "1", "1", "1", "2", "1"),
    "FC_Need":    ("L", "2", "1", "1", "1", "1", "1", "1", "1"),
}
LINE_REPAIR = {**_rep(3, 1.5), "pre_ldt_dist": FIXED,
               "pre_ldt_params": [2, 0, 0]}
ENGINE_REPAIR = {**_rep(8, 4), "pre_ldt_dist": FIXED,
                 "pre_ldt_params": [4, 0, 0]}
APU_START = {"a_prob": 0.9, "auto_time": 0, "man_time": 0.25}


def _airliner2(name: str, computers: int) -> dict:
    fcs = [f"FC_{i}" for i in range(1, computers + 1)]
    blocks = [
        *({"name": f"Eng_{i}", "fail_dist": EXP, "fail_params": [50000],
           **ENGINE_REPAIR} for i in (1, 2)),
        *({"name": f"Gen_{i}", "fail_dist": EXP, "fail_params": [5000],
           **LINE_REPAIR} for i in (1, 2)),
        {"name": "APU", "fail_dist": EXP, "fail_params": [1000],
         **LINE_REPAIR, "sb_stress": 0},
        *({"name": hyd, "fail_dist": EXP, "fail_params": [HYD_MTBF],
           **LINE_REPAIR} for hyd in HYD_SYSTEMS),
        *({"name": fc, "fail_dist": EXP, "fail_params": [15000],
           **LINE_REPAIR} for fc in fcs),
    ]
    ids = {b["name"]: i for i, b in enumerate(blocks, 1)}
    for i in (1, 2):
        for dep in (f"Gen_{i}", f"Hyd_{i}"):
            blocks[ids[dep] - 1].update(
                dep_type="RBDBlock", dep_num=ids[f"Eng_{i}"], dep_nothing=0,
                dep_idle=100, dep_pm=0, dep_fail=0)
    groups = (("Eng_Split", ["Eng_1", "Eng_2"], "Eng_Need"),
              ("Power_Split", ["Gen_1", "Gen_2", "APU"], "Power_Need"),
              ("Hyd_Split", list(HYD_SYSTEMS), "Hyd_Need"),
              ("FC_Split", fcs, "FC_Need"))
    nodes = [{"name": "start", "type": "start"}]
    links = []
    prev = "start"
    for split, members, need in groups:
        nodes.append({"name": split, "type": "regular"})
        node = {"name": need, "type": "regular", "k": 2, "n": len(members)}
        if need == "Power_Need":
            node.update(k_star=2, cold=1, pr=1, autos=1)
        if need == "FC_Need":
            node["k"] = 1
        nodes.append(node)
        links.append({"from": prev, "to": split})
        for pri, member in enumerate(members, 1):
            links.append({"from": split, "to": member})
            out = {"from": member, "to": need}
            if need == "Power_Need":
                out.update(cold_pri=10 * pri,
                           **(APU_START if member == "APU" else
                              {"a_prob": 1, "auto_time": 0, "man_time": 0}))
            links.append(out)
        prev = need
    nodes.append({"name": "end", "type": "end"})
    links.append({"from": prev, "to": "end"})
    for i, node in enumerate(nodes, 1):
        node["id"] = i
    need = {k: list(v) for k, v in AIRLINER2_NEED.items()}
    if computers == 3:
        need["FC_Need"][1] = "2"
    off_at_gate = ["A: 0.000"] + ["A: 1.000"] * (len(AIRLINER2_PHASES) - 1)
    states = {**need,
              **{eng: ["C: 0.000"] + ["A: 1.000"] * (len(AIRLINER2_PHASES) - 1)
                 for eng in ("Eng_1", "Eng_2")},
              **{hyd: off_at_gate for hyd in HYD_SYSTEMS}}
    return {
        "name": name,
        "system": {"units": "hours", "termination_type": "CycleSim",
                   "term_condition": AIRLINER_FLIGHTS, "num_runs": 50},
        "blocks": blocks, "nodes": nodes, "links": links,
        "phases": [{"name": p, "mission": m, "dist": FIXED,
                    "params": [d, 0, 0]} for p, m, d in AIRLINER2_PHASES],
        "phase_states": states,
        "_post": _mission_flags,
    }


def airliner2() -> dict:
    return _airliner2("Airliner2", 2)


def airliner2_fc3() -> dict:
    return _airliner2("Airliner2FC3", 3)


# ------------------------------------------- SolarFarm1, SolarFarmString
# ch-capstone-solar ("The Solar Farm", the Part V capstone): Mirage Flats,
# a desert plant of 50 MWac (about 65 MWdc, DC/AC 1.3) on single-axis
# trackers, as ten power stations of 5,000 kWac on two 33 kV collector
# feeders. The board's questions: the energy it can expect and how sure
# that is; central or string inverters; how often to clean; the one change
# worth paying for.
#
# Flow: kW of AC output in full sun (50,000 kW at Start). Each station's
# own links cap its flow (10 x 500 kW or 20 x 250 kW into DC_Bus_NN, then the shares
# below), so Export keeps unrestricted flow and k = 1.
#
# Day and night (ch-phasing): Day 12 h (Mission Yes) and Night 12 h
# (Mission No), the year-round mean day length at any latitude. Export is
# Cut at night, so the plant is down and every kW is lost then: exactly
# half the flow-hours of the run. Daylight energy availability = 2 x the
# delivered capacity fraction. Failures and repairs run on the clock, day
# and night. The night is when the cleaning crews work: the Soil blocks'
# PM is deferred until a non-mission phase.
#
# Partial losses as shares: a station's DC_Bus feeds its node Array_NN
# three ways: straight (3,750 kW), through Tracker_NN (1,000 kW) and
# through Soil_NN (250 kW). A failed block loses its share only.
# * Tracker_NN: the station's tracker network controller. Down, the rows
#   stay at their night stow (flat); a flat row makes about 20 % less over
#   a day than a tracking one. Exponential 26,280 h (3 years), repair
#   lognormal 24 / 12 h.
# * Soil_NN: dust on the station. It "fails" when the station's soiling
#   loss passes the O&M alarm, 4 % against the clean reference cells: at
#   a mean 0.2 % a day, about 20 days (Weibull 2.5, scale 540 h, mean
#   479 h; storms make it sooner, calm weeks later). Soiled, the station
#   loses its 5 % share until a call-out wash (lognormal 48 / 24 h: crew,
#   water bowser, the wash). PM: the scheduled cleaning, every
#   @Clean_interval hours (336 = 14 days), 8 h, deferred to the night,
#   refresh as new. The dust below the alarm (on average about 0.2 % a
#   day x half the cycle) is not in the model: the chapter adds it by hand.
#
# Central (SolarFarm1): Comb_NN_01..05, DC combiner boxes of 80 strings
# (1,000 kWac, about 1,300 kWdc, each): exponential 87,600 h (10 years;
# fuse, switch, surge arrester, monitoring), repair lognormal 24 / 12 h by
# the site technician. Five, not ten or twenty smaller boxes, so that the
# fan from Strings_NN draws no link through a block; the lost energy is
# the same (half as many faults, each twice the share). Inverter_NN, a 5 MVA central inverter: exponential 8,760 h
# (a trip that needs the maker's technician about once a year), a wait
# for him of @Inverter_response (lognormal mean 48 h, SD 24) and a repair
# of lognormal 24 / 12 h. MV_TX_NN, the station's 33 kV transformer:
# exponential 1,752,000 h (0.5 % a year), repair lognormal 720 / 240 h
# (a regional spare, a month).
#
# String (SolarFarmString): the combiners and the central inverter are
# replaced by SInv_NN_01..20, string inverters of 250 kW (their column
# folds in two on the canvas), and AC_Panel_NN,
# the station's LV switchboard. A string inverter fails about once in 20
# years (175,200 h); the site technician swaps it from the pool
# String_spares in lognormal 8 / 4 h. The pool: stock 2, a stock-level
# order at level 1 (the maker's 6 weeks, 1,008 h) and an emergency order
# (the same 6 weeks) for a failure that finds the shelf empty, so stock 0
# still gets units back. It is not one for one: the stock-level order
# fires again at the next handover after an emergency order (Raptor 7's
# rule), so the stock averages about 3.3. The chapter decides the spares
# with a one-for-one Poisson count by hand. AC_Panel_NN: exponential 175,200 h, repair 48 / 24 h.
#
# Plant: Grid_Connection (the utility's 132 kV line: 2 trips a year,
# exponential 4,380 h, lognormal 3 / 2 h); Feeder_A, Feeder_B (33 kV
# collector cables: exponential 43,800 h, a fault in 5 years each,
# lognormal 48 / 24 h; each rated 25,000 kW, its link capped there and its
# bus with Unrestricted flow off, so that a feeder fault cuts its five
# stations whichever way the engine treats a failure upstream of a
# hierarchy, #823). The main 132 kV transformer is NOT in the model:
# about once in 100 years and 9 months to replace, one-year trials see
# it too rarely to measure (the chapter does it by hand).
#
# Run: one year (8,760 h), 100 trials. Hand checks are in the chapter.
SOLAR_STATIONS = 10
SOLAR_STATION_KW = 5000
COMBINERS = 5                    # a station's combiner boxes, 1,000 kW each
STRING_INVERTERS = 20            # or its string inverters, 250 kW each
TRACKER_SHARE = 1000             # 20 % of a station: a flat row's loss
SOIL_SHARE = 250                 # 5 % of a station: soiled past the alarm
FEEDER_KW = 25000                # a 33 kV feeder's rating, half the plant
CLEAN_INTERVAL = 336             # h, a scheduled cleaning every 14 days
INVERTER_RESPONSE = 48           # h, the maker's technician on site
SOLAR_PHASES = (("Day", 1, 12), ("Night", 0, 12))
CLEAN_COST = 800                 # $ a station, a scheduled night cleaning
WASH_COST = 1500                 # $ a station, a call-out wash


def _solar(name: str, strings: bool) -> dict:
    units = STRING_INVERTERS if strings else COMBINERS
    blocks = [
        {"name": "Grid_Connection", "fail_dist": EXP, "fail_params": [4380],
         **_rep(3, 2)},
        {"name": "Feeder_A", "fail_dist": EXP, "fail_params": [43800],
         **_rep(48, 24)},
        {"name": "Feeder_B", "fail_dist": EXP, "fail_params": [43800],
         **_rep(48, 24)},
    ]
    nodes = [{"name": "start", "type": "start"},
             {"name": "MV_Bus", "type": "regular"},
             {"name": "Feeder_A_Bus", "type": "regular", "full_flow": 0},
             {"name": "Feeder_B_Bus", "type": "regular", "full_flow": 0},
             {"name": "Export", "type": "regular", "k": 1,
              "n": SOLAR_STATIONS},
             {"name": "end", "type": "end"}]
    # Each 33 kV feeder is rated 25,000 kW, half the plant. The cap (and
    # Unrestricted flow off on its bus) is also what makes a feeder fault
    # cost its five stations: a failure upstream of a hierarchy does not
    # cut the flow of the capacity nodes inside it (Raptor 7, #823).
    links = [{"from": "start", "to": "Grid_Connection"},
             {"from": "Grid_Connection", "to": "MV_Bus"},
             {"from": "MV_Bus", "to": "Feeder_A"},
             {"from": "MV_Bus", "to": "Feeder_B"},
             {"from": "Feeder_A", "to": "Feeder_A_Bus",
              "max_flow": FEEDER_KW},
             {"from": "Feeder_B", "to": "Feeder_B_Bus",
              "max_flow": FEEDER_KW}]
    hiers = []
    for s in range(1, SOLAR_STATIONS + 1):
        k = f"{s:02d}"
        hid, in_id, out_id = 100 + s, 1000 + 2 * s, 1001 + 2 * s
        station = f"Station_{k}"
        hiers.append({"id": hid, "name": station, "in_id": in_id,
                      "out_id": out_id})
        nodes += [
            {"id": in_id, "name": f"{station}_In", "type": "in", "parent": hid},
            {"id": out_id, "name": f"{station}_Out", "type": "out",
             "parent": hid},
            {"name": f"Strings_{k}", "type": "regular", "parent": hid},
            {"name": f"DC_Bus_{k}", "type": "regular", "k": 1,
             "n": units, "full_flow": 0, "parent": hid},
            {"name": f"Array_{k}", "type": "regular", "k": 1, "n": 3,
             "full_flow": 0, "parent": hid},
        ]
        links.append({"from": f"{station}_In", "to": f"Strings_{k}"})
        for u in range(1, units + 1):
            if strings:
                unit = {"name": f"SInv_{k}_{u:02d}", "fail_dist": EXP,
                        "fail_params": [175200], **_rep(8, 4),
                        "sparing_type": "Pooled",
                        "spare_pool": "String_spares"}
            else:
                unit = {"name": f"Comb_{k}_{u:02d}", "fail_dist": EXP,
                        "fail_params": [87600], **_rep(24, 12)}
            blocks.append({**unit, "parent": hid})
            links += [{"from": f"Strings_{k}", "to": unit["name"]},
                      {"from": unit["name"], "to": f"DC_Bus_{k}",
                       "max_flow": SOLAR_STATION_KW // units}]
        blocks += [
            {"name": f"Tracker_{k}", "fail_dist": EXP, "fail_params": [26280],
             **_rep(24, 12), "parent": hid},
            {"name": f"Soil_{k}", "fail_dist": WEIB,
             "fail_params": [2.5, 540, 0], **_rep(48, 24), "parent": hid,
             "uses_pm": 1, "pm_freq": "@Clean_interval", "pm_dist": FIXED,
             "pm_params": [8, 0, 0], "pm_refresh": 1, "pm_mis_defer": 1},
        ]
        if strings:
            blocks.append({"name": f"AC_Panel_{k}", "fail_dist": EXP,
                           "fail_params": [175200], **_rep(48, 24),
                           "parent": hid})
            conv = f"AC_Panel_{k}"
        else:
            blocks.append({"name": f"Inverter_{k}", "fail_dist": EXP,
                           "fail_params": [8760], **_rep(24, 12),
                           "pre_ldt_dist": LOGN,
                           "pre_ldt_params": ["@Inverter_response", 24],
                           "parent": hid})
            conv = f"Inverter_{k}"
        blocks.append({"name": f"MV_TX_{k}", "fail_dist": EXP,
                       "fail_params": [1752000], **_rep(720, 240),
                       "parent": hid})
        direct = SOLAR_STATION_KW - TRACKER_SHARE - SOIL_SHARE
        links += [
            {"from": f"DC_Bus_{k}", "to": f"Array_{k}", "max_flow": direct},
            {"from": f"DC_Bus_{k}", "to": f"Tracker_{k}"},
            {"from": f"Tracker_{k}", "to": f"Array_{k}",
             "max_flow": TRACKER_SHARE},
            {"from": f"DC_Bus_{k}", "to": f"Soil_{k}"},
            {"from": f"Soil_{k}", "to": f"Array_{k}", "max_flow": SOIL_SHARE},
            {"from": f"Array_{k}", "to": conv},
            {"from": conv, "to": f"MV_TX_{k}"},
            {"from": f"MV_TX_{k}", "to": f"{station}_Out"},
        ]
        feeder = "Feeder_A_Bus" if s <= SOLAR_STATIONS // 2 else "Feeder_B_Bus"
        links += [{"from": feeder, "to": station},
                  {"from": station, "to": "Export"}]
    links.append({"from": "Export", "to": "end"})
    next_id = 1
    for node in nodes:
        if "id" not in node:
            while next_id in {n.get("id") for n in nodes}:
                next_id += 1
            node["id"] = next_id
            next_id += 1
    rates = [{"name": "Clean_interval", "expr": str(CLEAN_INTERVAL),
              "description": "Hours between scheduled cleanings of a "
                             "station (336 = 14 days)"}]
    if not strings:
        rates.append({"name": "Inverter_response", "expr": str(INVERTER_RESPONSE),
                      "description": "Mean wait for the inverter maker's "
                                     "technician, hours (lognormal, SD 24 h)"})
    for block in blocks:
        block.update(dict.fromkeys(BLOCK_COST_KEYS, 0))
        if block["name"].startswith("Soil_"):
            block.update(pm_fixed_cost=CLEAN_COST, rep_fixed=WASH_COST)
    spec = {
        "name": name,
        "system": {**_system(100), "flow_generated":
                   SOLAR_STATIONS * SOLAR_STATION_KW,
                   "currency": "$", "cost": 1, "red_cost": 0,
                   "lost_cost": 0},
        "experiment": {"analyses": ["capacity", "cost"],
                       "recording": {"event_log": False}},
        "rates": rates,
        "blocks": blocks, "nodes": nodes, "hierarchies": hiers,
        "links": links,
        "phases": [{"name": p, "mission": m, "dist": FIXED,
                    "params": [d, 0, 0]} for p, m, d in SOLAR_PHASES],
        "phase_states": {"Export": ["1", "C"]},
        "_post": _mission_flags,
    }
    if strings:
        spec["spare_pools"] = [{
            "name": "String_spares", "stock": 2,
            "eso": 1, "emer_time": 1008, "emer_ship_cost": 0,
            "slo": 1, "level": 1, "quantity": 1, "slo_time": 1008,
            "rso": 0, "new_spares": 1, "arrive_every": YEAR,
            "spare_cost": 0,           # the maker replaces it (warranty)
        }]
    return spec


def solar_farm1() -> dict:
    return _solar("SolarFarm1", strings=False)


def solar_farm_string() -> dict:
    return _solar("SolarFarmString", strings=True)


MODELS = {"Gauge2": gauge2, "Gauge3": gauge3, "Gauge3Wrong": gauge3_wrong,
          "Gauge3Dep": gauge3_dep, "Gauge3Mast": gauge3_mast,
          "Gauge3TwoCell": gauge3_two_cell,
          "Gauge4": gauge4, "Gauge4Old": gauge4_old,
          "Gauge4Sealed": gauge4_sealed,
          "GaugeUpper": gauge_upper, "GaugeNet1": gauge_net1,
          "Quad1": quad1, "Hexa1": hexa1, "Octo1": octo1,
          "Turbine1": turbine1, "WindFarm1": windfarm1,
          "WindFarm2": windfarm2, "WindFarm3": windfarm3,
          "Turbine2": turbine2, "WindFarm4": windfarm4,
          "WindFarm5": windfarm5, "WindFarm6": windfarm6,
          "FeederRadial": feeder_radial, "FeederRing": feeder_ring,
          "WindFarm7": windfarm7, "WindFarm8": windfarm8,
          "WindFarm9": windfarm9,
          "Hospital1": hospital1, "Hospital2": hospital2,
          "Hospital3": hospital3, "Hospital3Fixed": hospital3_fixed,
          "Hospital4": hospital4, "Hospital4AB": hospital4_ab,
          "Hospital5Lead": hospital5_lead,
          "Hospital5Demand": hospital5_demand,
          "Hospital5Common": hospital5_common, "Hospital5": hospital5,
          "Airliner1": airliner1, "Airliner1Relief": airliner1_relief,
          "Airliner2": airliner2, "Airliner2FC3": airliner2_fc3,
          "SolarFarm1": solar_farm1, "SolarFarmString": solar_farm_string}

def main(names: list[str]) -> None:
    for name in names or list(MODELS):
        spec = MODELS[name]()
        post = spec.pop("_post", None)
        rbd = build_from_spec(spec)
        if post is not None:
            post(rbd)
        path = os.path.join(OUT, spec["name"] + ".rbds")
        save_rbds(rbd, path, meta={"file_name": spec["name"] + ".rbds"})
        # Finish with the example layout pass (and its Max band list), then
        # re-save with the current writer, so the file passes both gates:
        # relayout_examples --check and test_rbds' current-writer test.
        relayout(Path(path))
        save_rbds(load_rbds(path), path,
                  meta={"file_name": spec["name"] + ".rbds"})
        print("wrote", path)


if __name__ == "__main__":
    main(sys.argv[1:])
