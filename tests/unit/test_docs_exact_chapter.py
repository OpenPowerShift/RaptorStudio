"""The exact numbers new_docs/chapters/ch-exact.adoc quotes are what the
solver gives. The chapter's simulation numbers are registered in
new_docs/tools/check_numbers.py; the quoted exact values are checked here,
because a reader is told to reproduce them to the digit and to check them
by hand. The steady-state availability check now lives in ch-repair
(ch05-repair.adoc) and is checked here too."""
from __future__ import annotations

from pathlib import Path

import pytest

from raptor.api.analytical import analyse_rbd
from raptor.core.fileio.rbds import load_rbds

ROOT = Path(__file__).resolve().parents[2]
MODELS = ROOT / "new_docs" / "models"
CHAPTERS = ROOT / "new_docs" / "chapters"
CHAPTER = (CHAPTERS / "ch-exact.adoc").read_text()
REPAIR = (CHAPTERS / "ch05-repair.adoc").read_text()


def _solve(name: str, edits: dict | None = None, **options):
    rbd = load_rbds(MODELS / f"{name}.rbds")
    for row in rbd.sections["BLOCK_DATA"].rows:
        row.update((edits or {}).get(row["blockName"], {}))
    return analyse_rbd(rbd, name, **options)


def _importance(result) -> dict:
    return {row["name"]: row for row in result["importance"]}


def test_gauge4_summary_cards():
    result = _solve("Gauge4")
    from raptor.gui.ui.analytic_dialog import card_number
    shown = (card_number(result["reliability"], "probability"),
             card_number(result["mttf"]) + " hours",
             card_number(result["bx"]["10"]) + " hours")
    assert shown == ("0.856449", "11,040 hours", "1,509 hours")
    for text in shown:
        assert text in CHAPTER
    assert result["bdd_nodes"] == 16 and "16 nodes" in CHAPTER


def test_gauge4_hand_check_and_equation():
    result = _solve("Gauge4", equation=True)
    r = {c["name"]: c["reliability"] for c in result["components"]}
    series = (r["Solar_Panel"] * r["Charge_Controller"] * r["Battery"]
              * r["Level_Logger"] * r["DC_DC_Converter"])
    assert f"{series:.3f}" == "0.875"
    assert (f"{r['Cell_Modem']:.4f}", f"{r['Sat_Modem']:.4f}") == ("0.7400",
                                                                  "0.9172")
    by_routes = series * r["Cell_Modem"] + series * (1 - r["Cell_Modem"]) \
        * r["Sat_Modem"]
    assert abs(by_routes - result["reliability"]) < 1e-12
    # Two disjoint terms, as the chapter prints them.
    assert result["equation"].count(" + ") == 1
    assert "(1 - R_Cell_Modem) * R_Sat_Modem" in result["equation"]


def test_gauge4_importance_table():
    imp = _importance(_solve("Gauge4"))
    expected = {  # name: (Birnbaum, criticality) as the chapter rounds them
        "DC_DC_Converter": ("0.894", "0.263"),
        "Level_Logger": ("0.894", "0.263"),
        "Charge_Controller": ("0.888", "0.219"),
        "Cell_Modem": ("0.072", "0.131"),
        "Sat_Modem": ("0.228", "0.131"),
        "Solar_Panel": ("0.866", "0.065"),
        "Battery": ("0.856", "0.00003"),
    }
    for name, (birnbaum, criticality) in expected.items():
        assert f"{imp[name]['birnbaum']:.3f}" == birnbaum
        digits = 5 if name == "Battery" else 3
        assert f"{imp[name]['criticality']:.{digits}f}" == criticality


@pytest.mark.parametrize("name,edits,expected", [
    ("Gauge4", {"DC_DC_Converter": {"FParam1": "200000"}}, "0.8847"),
    ("Gauge4Sealed", None, "0.8656"),
    ("Gauge4Sealed", {"DC_DC_Converter": {"FParam1": "200000"}}, "0.8941"),
    ("Gauge4", {"Battery": {"FParam2": "88000"}}, "0.8565"),
    ("Gauge4", {"Sat_Modem": {"FParam1": "50000"}}, "0.8657"),
])
def test_upgrades(name, edits, expected):
    assert f"{_solve(name, edits)['reliability']:.4f}" == expected


def test_b15_lives():
    today = _solve("Gauge4", bx=[15])["bx"]["15"]
    better = _solve("Gauge4", {"DC_DC_Converter": {"FParam1": "200000"}},
                    bx=[15])["bx"]["15"]
    assert (round(today), round(better)) == (2257, 2788)
    assert (round(today / 24), round(better / 24)) == (94, 116)
    assert "about 94 days now and\n116" in CHAPTER


def test_gauge4old_battery_leads():
    result = _solve("Gauge4Old")
    assert result["importance"][0]["name"] == "Battery"
    assert f"{result['importance'][0]['criticality']:.2f}" == "0.40"


def test_gauge3dep_refused_then_bracketed():
    from raptor.core.analytical.errors import NotApplicable
    with pytest.raises(NotApplicable, match="Sat_Modem"):
        _solve("Gauge3Dep")
    up = _solve("Gauge3Dep", dependencies="up")["reliability"]
    down = _solve("Gauge3Dep", dependencies="down")["reliability"]
    truth = _solve("Gauge3")["reliability"]
    assert (f"{up:.3f}", f"{down:.3f}", f"{truth:.3f}") == ("0.854", "0.718",
                                                            "0.820")
    assert down < truth < up


def test_gauge_net_battery_importance():
    net = _importance(_solve("GaugeNet1"))
    upper = _importance(_solve("GaugeNet1", hierarchy="Upper"))
    assert f"{net['Battery']['birnbaum']:.3f}" == "0.255"
    assert f"{upper['Battery']['birnbaum']:.3f}" == "0.866"


def test_repair_chapter_steady_state():
    farm = _solve("WindFarm1", mode="availability")["availability"]
    turbine = _solve("Turbine1", mode="availability")
    assert f"{farm:.4f}" == "0.9925" and "0.9925" in REPAIR
    assert f"{turbine['availability']:.4f}" == "0.9893" and "0.9893" in REPAIR
    gearbox = {c["name"]: c for c in turbine["components"]}["Gearbox"]
    assert f"{gearbox['availability']:.5f}" == "0.99615"


def test_converter_options_and_other_gains():
    base = _solve("Gauge4")
    r = {c["name"]: c["reliability"] for c in base["components"]}
    four = r["Solar_Panel"] * r["Charge_Controller"] * r["Battery"] \
        * r["Level_Logger"]
    # Option B: the converter feeds the cellular modem only.
    option_b = four * (1 - (1 - r["DC_DC_Converter"] * r["Cell_Modem"])
                       * (1 - r["Sat_Modem"]))
    no_converter = base["reliability"] / r["DC_DC_Converter"]
    assert (f"{option_b:.3f}", f"{no_converter:.3f}") == ("0.892", "0.894")
    assert "0.892" in CHAPTER and "0.035–0.044" in CHAPTER
    logger = _solve("Gauge4", {"Level_Logger": {"FParam1": "200000"}})
    assert f"{logger['reliability']:.4f}" == "0.8847"
    imp = _importance(base)
    gain = imp["Charge_Controller"]["birnbaum"] * (0.985 - r["Charge_Controller"])
    assert f"{gain:.3f}" == "0.018"
    # Burn-in alone: a modem that has survived three weeks (504 h).
    burned = _solve("Gauge4", {"Cell_Modem": {"_StartAge": "504"}})
    modem = {c["name"]: c for c in burned["components"]}["Cell_Modem"]
    assert f"{modem['reliability']:.3f}" == "0.787"
