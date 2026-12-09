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

EXP, LOGN, WEIB = 4, 7, 15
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


def gauge2() -> dict:
    def part(name: str, mean: float) -> dict:
        return {"name": name, "fail_dist": EXP, "fail_params": [mean],
                "repair_dist": "None", "repair_params": [1.0]}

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


MODELS = {"Gauge2": gauge2, "Turbine1": turbine1, "WindFarm1": windfarm1}

def main(names: list[str]) -> None:
    for name in names or list(MODELS):
        spec = MODELS[name]()
        rbd = build_from_spec(spec)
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
