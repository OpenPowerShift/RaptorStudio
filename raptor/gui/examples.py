"""The example models offered on the File view's Home and New pages.

Each is a model from `new_docs/models/`, with the idea it shows. Its thumbnail is pre-rendered
(`tools/make_example_thumbnails.py`) into
`resources/examples/<stem>_<theme>.png`: rendering every diagram at
launch would take seconds. The File view's New page separates the
first-lesson examples (`EXAMPLES`) from the User Guide's other guided
exercises (`TUTORIALS`).
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Example:
    file: str          # in new_docs/models/
    title: str
    idea: str          # what it shows, one line
    advanced: bool = False


#: Basics: one idea each, from the User Guide's first chapters, in teaching order.
#: Advanced: bigger, realistic systems with several features at once and a
#: Rates library behind the numbers (`new_docs/tools/gen_advanced_models.py`
#: builds the hospital, water and airliner models). The data centre is a
#: further example: no chapter of the guide builds it.
EXAMPLES: tuple[Example, ...] = (
    Example("Gauge1.rbds", "River gauge",
            "Your first model: parts in series"),
    Example("Gauge2.rbds", "River gauge — two links home",
            "Redundancy: a satellite modem beside the cellular one"),
    Example("Hexa1.rbds", "Survey hexacopter",
            "Voting: fly on with five motors of six"),
    Example("Turbine1.rbds", "Wind turbine",
            "Repair: availability, MTBDE and MDT"),
    Example("Hospital1.rbds", "Hospital generators",
            "Cold standby: generators that start when the mains fails"),
    Example("HospitalPower.rbds", "Hospital emergency power",
            "Generators, UPS and PM; every figure from Expressions", True),
    Example("WaterTreatment.rbds", "Water treatment works",
            "Four stages, voting pumps, shared spare motors", True),
    Example("DC2.rbds", "Data centre",
            "Power, cooling and IT halls with pooled CRAC spares", True),
    Example("AirlinerMission.rbds", "Airliner flight",
            "Phases change what is needed: both engines for take-off", True),
)

#: The User Guide's other exercises, in book order: the model each chapter
#: has the reader open (`opsmodel:` in `new_docs/chapters/`).
#: These open only from the New page's "Tutorial Examples" section.
TUTORIALS: tuple[Example, ...] = (
    Example("Gauge3.rbds", "River gauge — shared converter",
            "Dependencies: one converter feeds both modems"),
    Example("GaugeNet1.rbds", "Network of gauges",
            "Hierarchies: three stations on one river"),
    Example("Gauge4.rbds", "River gauge — battery, logger, radio",
            "Distributions: the same mean, a different spread"),
    Example("WindFarm1.rbds", "Wind farm — first year",
            "Repair: twelve turbines and the export line"),
    Example("WindFarm2.rbds", "Wind farm — gearbox spares",
            "Spares: lead times, stock-outs and emergency orders"),
    Example("WindFarm3.rbds", "Wind farm — one crane",
            "Resources: turbines wait for the crane and the weather"),
    Example("Hospital2.rbds", "Hospital generators — switchover",
            "Cold standby: start failures and manual switchover"),
    Example("Turbine2.rbds", "Wind turbine — bearing PM",
            "Preventive maintenance: replace a wearing bearing in time"),
    Example("WindFarm4.rbds", "Wind farm — megawatts",
            "Capacity: lost output, not only up or down"),
    Example("WindFarm7.rbds", "Wind farm — what an outage costs",
            "Cost: lost revenue against O&M spending"),
    Example("WindFarm8.rbds", "Wind farm — the O&M contract",
            "Capstone: crane, spares and a guarantee"),
    Example("WindFarm9.rbds", "Wind farm — three upgrades",
            "What If: prove a fix before you pay for it"),
    Example("Hospital3.rbds", "Hospital model — five mistakes",
            "The Advisor: find what is wrong with a model"),
    Example("Hospital3Fixed.rbds", "Hospital model — fixed",
            "The debugger: watch an outage step by step"),
    Example("Hospital4.rbds", "Hospital theatres",
            "Capstone: what does an operating theatre see?"),
    Example("Hospital5Lead.rbds", "Hospital — failure on demand",
            "Events: a start that works or fails once a demand"),
    Example("Hospital5.rbds", "Hospital — transfer switch",
            "Dependencies: a failure drawn when the mains fails"),
    Example("Airliner1.rbds", "Airliner hydraulics",
            "Phases: dispatch and mission reliability"),
    Example("Airliner2.rbds", "Airliner fleet — held departures",
            "Capstone: why was the flight held?"),
    Example("SolarFarm1.rbds", "Desert solar plant — central inverters",
            "Capstone: what will the desert plant deliver?"),
    Example("SolarFarmString.rbds", "Desert solar plant — string inverters",
            "Capstone: central or string inverters?"),
)

THUMB_DIR = Path(__file__).resolve().parent / "resources" / "examples"


def thumbnail(example: Example, dark: bool) -> Path:
    stem = Path(example.file).stem
    return THUMB_DIR / f"{stem}_{'dark' if dark else 'light'}.png"
