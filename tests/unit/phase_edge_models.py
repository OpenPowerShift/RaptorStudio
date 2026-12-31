"""One element, twelve hours of Day (a mission phase) and twelve of Night (not
one), fixed failure and repair times: every figure can be worked out by hand."""
from __future__ import annotations

import copy
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from raptor.core.engine.runner import run_simulation_with_reports
from raptor.core.fileio.rbds import load_rbds

ROOT = Path(__file__).resolve().parents[2]
_BASE = json.loads((ROOT / "new_docs/models/Toaster_Fixed.rbds").read_text(
    encoding="utf-8"))


def _phase(name: str, num: int, mission: bool) -> dict[str, Any]:
    return {"name": name, "num": float(num), "mission": float(mission),
            "duration_dist": 19.0,
            "legacy": {"Param1": "12", "Param2": "0", "Param3": "0"}}


def model(folder: Path, *, end: float, fail: float = 10, repair: float = 5,
          ends_by: str = "TimeSim", stock: int | None = None):
    """The model: it fails after `fail` hours up and is repaired in `repair`."""
    doc = copy.deepcopy(_BASE)
    doc["elements"]["blocks"][0].update(
        fail_dist=19, fail_params=[fail, 0, 0],
        repair_dist=19, repair_params=[repair, 0, 0])
    doc["phases"] = [_phase("Day", 1, True), _phase("Night", 2, False)]
    doc["experiment"].update(termination_type=ends_by, term_condition=float(end),
                             start_stats=0.0, analyses=[])
    path = folder / "edge.rbds"
    path.write_text(json.dumps(doc), encoding="utf-8")
    rbd = load_rbds(str(path))
    if stock is not None:
        for row in rbd.sections["BLOCK_DATA"].rows:
            row.update({"SpType": "Custom", "NewSp": "0", "Stock": str(stock),
                        "RSO": "0", "ESO": "0", "SLO": "0"})
    return rbd


def run(rbd: Any, runs: int = 2) -> SimpleNamespace:
    report: list = []
    logs, eor, final = run_simulation_with_reports(
        rbd, num_runs=runs, date="fixed", report_sink=report, seed=3)
    return SimpleNamespace(rbd=rbd, logs=logs, eor=eor, final=final, report=report)
