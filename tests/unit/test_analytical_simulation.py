"""The exact solver against the simulator, two independent answers.

The solver (`raptor.core.analytical`) shares no status logic with the
simulation engine, so where both apply, agreement is evidence for both. This
is the check the golden comparison cannot give: Raptor 7 captures say what
Raptor 7 did, not what is right.

Three sets of models:

* every model in the repository that the solver accepts (`RELIABILITY`,
  `AVAILABILITY`; `NOT_COMPARED` says why a model is left out). A new model
  has to be put in one of them (`test_every_model_is_listed`);
* the repaired ones again with their repairs taken out, for R(t);
* random diagrams (`solver_networks`), for the structures and distributions
  the repository's models do not have.

How a difference is judged. Seeds are fixed, so a result only changes when
the code or a model does. About 300 comparisons are made. The limits below
are set so that sampling error alone would fail one of them less than once in
a thousand such suites, so a failure is a real difference. Each availability
comparison must also be sharp: its standard error may be at most `SHARPNESS`
of the unavailability, or it fails whatever the answer.

Marked `long`, except the inventory: CI's long-check job runs them.
"""
from __future__ import annotations

import copy
import math
from dataclasses import dataclass
from functools import cache
from pathlib import Path

import pytest

from raptor.api.analytical import analyse
from raptor.api.build import build_from_spec
from raptor.api.run import run
from raptor.api.workspace import Workspace
from raptor.core.analytical import AnalyticalError, build, evaluate
from raptor.core.engine.load import load_model
from raptor.core.engine.runner import run_simulation_with_reports
from raptor.core.fileio.model_file import load_model_file
from raptor.core.rng import Distribution

from .solver_networks import network

REPO = Path(__file__).resolve().parents[2]
MODELS = REPO / "new_docs" / "models"

#: Smallest two-sided probability accepted for a binomial count.
P_LIMIT = 1e-6
#: Largest |mean - exact| / standard error for `BATCHES` run averages
#: (Student's t with 49 degrees of freedom: 1.4 in a million beyond 5.5).
T_LIMIT = 5.5
BATCHES = 50
#: Largest standard error accepted, as a share of the unavailability.
SHARPNESS = 0.05
#: Block failures to simulate for an availability, in all, at first. A system
#: that is seldom down gets four times as many, up to twice, until its
#: standard error reaches `SHARPNESS`.
CYCLES = 20_000.0
#: Models that would take minutes to reach `SHARPNESS`. NodeStandbyProbe: its
#: lives are 30 give or take 1, so two blocks stay nearly in step for about a
#: hundred failures. Water2: the diagram of Water1, which is held to the full
#: standard. WindFarm1: 88 blocks, some lasting 15 years.
LESS_SHARP = {"NodeStandbyProbe": 0.10, "Water2": 0.10, "WindFarm1": 0.10}
#: Cycles of a block to run before measuring, for a wear-out or other
#: non-constant failure law.
WARM_UP_CYCLES = 6.0
#: The engine never ends a life longer than 1e9 units.
LONGEST_TIME = 1e8

RELIABILITY = (
    *(f"new_docs/models/{name}.rbds" for name in (
        "Drone1", "Espresso1", "FinaleShow1", "Gauge1", "Gauge2", "Gauge3",
        "Gauge3Mast", "Gauge3TwoCell", "Gauge3Wrong", "Gauge4", "Gauge4Old",
        "Gauge4Sealed", "GaugeNet1", "GaugeUpper", "Hexa1", "Lantern1",
        "Octo1", "Quad1", "Toaster_Expo", "Toaster_Fixed",
        "Toaster_Weibull")),
    "tests/data/models/Ch14_Problem5.rbd",
    "tests/golden/Events/input.rbd",
    "tests/golden/Hierarchy1-7/input.rbd",
    "tests/unit/data/annotation_stack_two_pumps.rbds",
    "tests/unit/data/hierarchy_ids_three_levels.rbds",
    "tests/unit/data/hierarchy_six_levels.rbds",
)

AVAILABILITY = (
    *(f"new_docs/models/{name}.rbds" for name in (
        "CarCare0", "Laundromat1", "Turbine1", "Turbine2", "Van1", "VanFlat",
        "Vendo1", "Water1", "Water2", "WindFarm1")),
    "tests/fixtures/ReleaseProbe48/input.rbd",
    *(f"tests/golden/{name}/input.rbd" for name in (
        "Cascade", "DeferTrigProbe", "LadL1Parallel", "LadL7Cap", "LadL7Hier",
        "NegDrawProbe", "NodeStandbyProbe", "PrePostLDT", "SharedStreamTie",
        "SingleHierarchy", "SpfEventUnphasedProbe", "TwoBlockRedundancy",
        "UniformProbe")),
)

#: Blocks with only Fixed times keep in step, so they are not independent and
#: the solver's answer does not apply. It must say so.
LOCKSTEP = tuple(f"tests/golden/{name}/input.rbd" for name in (
    "SPFProbe", "SimStartLdtProbe", "SimStartProbe", "TieOrderProbe"))

NOT_COMPARED = {
    "tests/data/models/Truck1.rbd":
        "wired only in part: three blocks have no link into them, which "
        "the solver reads as failed and the engine as working",
    "tests/fixtures/ReleaseProbe37/input.rbd":
        "a Weibull life with shape 0.01 has a mean of about 1e159",
}

#: Blocks linked straight into a hierarchy beside others. The diagram reads
#: "any one of them", which is what the solver answers; Raptor 7 and the
#: engine need them all (tests/golden/LadL7Hier/legacy). The solver warns,
#: and `_exact` works out the engine's reading.
ALL_NEEDED = {"tests/golden/LadL7Hier/input.rbd": (4, 5, 6, 7)}


# ---------------------------------------------------------------- machinery

def _set_run(rbd, length: float, warm_up: float = 0.0) -> None:
    rbd.sections["SYSTEM_DATA"].rows[0].update(
        TerminationType="TimeSim", TermCondition=f"{length:.6f}",
        StartStats=f"{warm_up:.6f}")


def _simulate(rbd, runs: int, seed: int | None) -> list:
    reports: list = []
    run_simulation_with_reports(rbd, runs, date="x", report_sink=reports,
                                collect_logs=False, seed=seed)
    assert len(reports) == runs
    return reports


def _exact(built, t: float, all_needed: tuple[int, ...] = ()) -> float:
    """The solver's answer at ``t``, with the blocks in ``all_needed`` put
    in series (see `ALL_NEEDED`)."""
    p = built.probabilities(t)
    factor = 1.0
    for ident in all_needed:
        variable = built.by_key["block", ident].variable
        factor *= p[variable]
        p[variable] = 1.0
    return factor * built.bdd.probability(built.root, p)


def binomial_p_value(count: int, n: int, p: float) -> float:
    """Exact two-sided probability of a count at least this far out."""
    if p <= 0.0 or p >= 1.0:
        return 1.0 if count == round(n * p) else 0.0
    logs = [math.lgamma(n + 1) - math.lgamma(k + 1) - math.lgamma(n - k + 1)
            + k * math.log(p) + (n - k) * math.log1p(-p)
            for k in range(n + 1)]
    lower = math.fsum(math.exp(v) for v in logs[:count + 1])
    upper = math.fsum(math.exp(v) for v in logs[count:])
    return min(1.0, 2.0 * min(lower, upper))


def _check_reliability(rbd, built, *, mission: float | None,
                       seed: int | None = None,
                       all_needed: tuple[int, ...] = ()) -> None:
    """R(t) at the mission time and where it is about 0.9, 0.5 and 0.1."""
    times = {evaluate.bx_life(built, percent) for percent in (10, 50, 90)}
    # A Fixed life drops R(t) in one step; ask on either side of it.
    times = {t * side for t in times if t for side in (
        (0.999, 1.001) if evaluate.pdf(built, t) is None else (1.0,))}
    if mission:
        times.add(mission)
    times = {t for t in times if t <= LONGEST_TIME} or {1.0}
    runs = max(500, min(4000, 40_000 // max(1, len(built.variables))))
    _set_run(rbd, 1.001 * max(times))
    reports = _simulate(rbd, runs, seed)
    for t in sorted(times):
        exact = _exact(built, t, all_needed)
        alive = sum(1 for r in reports if r.mttff_censored or r.mttff > t)
        p_value = binomial_p_value(alive, runs, exact)
        assert p_value >= P_LIMIT, (
            f"R({t:.6g}): exact {exact:.6f}, simulated {alive / runs:.6f} "
            f"from {runs} runs, p = {p_value:.2g}")


def _long_run(rbd, built, cycles: float, seed: int | None,
              ) -> tuple[float, float]:
    """Simulated mean availability after a warm-up, and its standard error."""
    repaired = [info for info in built.variables
                if info.repairable and info.mean_fail]
    lengths = [info.mean_fail + info.mean_down for info in repaired]
    # An event is drawn once a run, so only more runs average it.
    runs = 1000 if any(i.kind == "event" for i in built.variables) else BATCHES
    length = max(*lengths, cycles / runs / sum(1.0 / one for one in lengths))
    # A constant failure rate forgets the start within a few repairs; any
    # other law takes a few whole cycles.
    warm_up = math.ceil(max(
        10.0 * info.mean_down if info.fail_code == Distribution.EXPONENTIAL
        else WARM_UP_CYCLES * one for info, one in zip(repaired, lengths)))
    _set_run(rbd, warm_up + length, warm_up)
    values = [r.availability for r in _simulate(rbd, runs, seed)]
    mean = math.fsum(values) / runs
    return mean, math.sqrt(math.fsum((v - mean) ** 2 for v in values)
                           / (runs - 1) / runs)


def _check_availability(rbd, built, *, seed: int | None = None,
                        all_needed: tuple[int, ...] = (),
                        sharpness: float = SHARPNESS) -> None:
    exact = _exact(built, 0.0, all_needed)
    for cycles in (CYCLES, 4.0 * CYCLES, 16.0 * CYCLES):
        mean, error = _long_run(rbd, built, cycles, seed)
        if error <= sharpness * (1.0 - exact):
            break
    else:
        pytest.fail(f"too few failures to judge: standard error {error:.2g} "
                    f"against an unavailability of {1.0 - exact:.2g}")
    assert abs(mean - exact) <= T_LIMIT * error, (
        f"availability: exact {exact:.6f}, simulated {mean:.6f} "
        f"(standard error {error:.2g}, {abs(mean - exact) / error:.1f} of "
        "them apart)")


# ------------------------------------------------- the repository's models

@dataclass(frozen=True)
class _Accepted:
    reliability: bool
    availability: bool


@cache
def _load(path: str):
    return load_model_file(REPO / path)


def _model(path: str):
    """A private copy of a repository model, safe to change."""
    return copy.deepcopy(_load(path))


def _accepts(rbd) -> _Accepted:
    model = load_model(rbd)

    def ok(mode: str) -> bool:
        try:
            build(model, mode=mode, max_bdd_nodes=100_000)
        except AnalyticalError:
            return False
        return True

    return _Accepted(ok("reliability"), ok("availability"))


def test_every_model_is_listed():
    """A model the solver starts or stops accepting changes the lists here,
    so the comparison cannot shrink, or miss a new model, unnoticed."""
    accepted = {}
    for folder in ("new_docs/models", "tests/data/models", "tests/fixtures",
                   "tests/golden", "tests/unit/data"):
        for path in sorted((REPO / folder).rglob("*.rbd*")):
            name = path.relative_to(REPO).as_posix()
            if path.suffix not in (".rbd", ".rbds"):
                continue
            try:
                got = _accepts(load_model_file(path))
            except Exception:  # noqa: BLE001 - fixtures of broken files
                continue
            if got.reliability or got.availability:
                accepted[name] = got
    assert set(accepted) == {*RELIABILITY, *AVAILABILITY, *LOCKSTEP,
                             *NOT_COMPARED}
    assert {name for name, got in accepted.items() if got.reliability} == set(
        RELIABILITY)


def _ids(path: str) -> str:
    parts = Path(path)
    return parts.parent.name if parts.stem == "input" else parts.stem


@pytest.mark.long
@pytest.mark.parametrize("path", RELIABILITY, ids=_ids)
def test_reliability_matches_simulation(path):
    rbd = _model(path)
    model = load_model(rbd)
    built = build(model, mode="reliability")
    mission = (model.run_length if model.termination_type == "TimeSim"
               else None)
    _check_reliability(rbd, built, mission=mission)


@pytest.mark.long
@pytest.mark.parametrize("path", AVAILABILITY, ids=_ids)
def test_availability_matches_simulation(path):
    rbd = _model(path)
    built = build(load_model(rbd), mode="availability")
    _check_availability(rbd, built, all_needed=ALL_NEEDED.get(path, ()),
                        sharpness=LESS_SHARP.get(_ids(path), SHARPNESS))


#: Repaired models with their repairs taken out. `SimStart*` and
#: `NodeStandbyProbe` start a block down, which the solver refuses.
UNREPAIRED = tuple(
    path for path in (*AVAILABILITY, *LOCKSTEP)
    if _ids(path) not in ("SimStartProbe", "SimStartLdtProbe",
                          "NodeStandbyProbe"))


@pytest.mark.long
@pytest.mark.parametrize("path", UNREPAIRED, ids=_ids)
def test_first_failure_matches_simulation_without_repairs(path):
    rbd = _model(path)
    built = build(load_model(rbd), mode="reliability", ignore=("repairs",))
    for row in rbd.sections["BLOCK_DATA"].rows:
        row["RDist"] = str(int(Distribution.NONE))
    _check_reliability(rbd, built, mission=None,
                       all_needed=ALL_NEEDED.get(path, ()))


@pytest.mark.parametrize("path", LOCKSTEP, ids=_ids)
def test_solver_warns_that_fixed_cycles_stay_in_step(path):
    built = build(load_model(_model(path)), mode="availability")
    assert any("stay in step" in text for text in built.warnings)


@pytest.mark.parametrize("path", [p for p in AVAILABILITY
                                  if p not in ALL_NEEDED], ids=_ids)
def test_solver_does_not_warn_about_a_model_it_agrees_on(path):
    built = build(load_model(_model(path)), mode="availability")
    assert not any("in step" in text or "linked straight" in text
                   for text in built.warnings)


@pytest.mark.parametrize("path", ALL_NEEDED, ids=_ids)
def test_solver_warns_about_links_straight_into_a_hierarchy(path):
    built = build(load_model(_model(path)), mode="availability")
    assert any("straight into hierarchy 'H2a'" in text
               for text in built.warnings)


def _feed_into_hierarchy(node_between: bool) -> dict:
    """Start feeds a 2-of-3 vote twice through Feed and a hierarchy, and
    once through D. Feed down means one path of three, so the system is down;
    Feed is up 10 and down 5, and nothing else fails in the run."""
    fixed = int(Distribution.FIXED)
    never = {"fdist": fixed, "fparams": (1e7, 0.0, 0.0),
             "rdist": fixed, "rparams": (1.0, 0.0, 0.0)}
    inlet = [("Feed", "J"), ("J", "H")] if node_between else [("Feed", "H")]
    links = [("Start", "S"), ("S", "Feed"), *inlet, ("in", "C"), ("C", "out"),
             ("H", "Split"), ("Split", "A"), ("Split", "B"), ("S", "D"),
             ("A", "Vote"), ("B", "Vote"), ("D", "Vote"), ("Vote", "End")]
    return {
        "blocks": [{"name": "Feed", "fdist": fixed, "fparams": (10.0, 0, 0),
                    "rdist": fixed, "rparams": (5.0, 0, 0)},
                   {"name": "C", "parent": 21, **never},
                   *({"name": name, **never} for name in "ABD")],
        "hierarchies": [{"id": 21, "name": "H", "in_id": 31, "out_id": 32}],
        "nodes": [{"name": "Start", "type": 1}, {"name": "S", "type": 2},
                  {"name": "Split", "type": 2}, {"name": "End", "type": 3},
                  {"name": "Vote", "type": 2, "k": 2},
                  {"id": 31, "name": "in", "type": 4, "parent": 21},
                  {"id": 32, "name": "out", "type": 5, "parent": 21},
                  *([{"name": "J", "type": 2}] if node_between else [])],
        "links": [{"from": a, "to": b} for a, b in links],
        "system": {"run_length": 1500.0, "num_runs": 1},
    }


@pytest.mark.parametrize("node_between", [
    True,
    pytest.param(False, marks=pytest.mark.xfail(
        strict=True, raises=AssertionError, reason=(
        "the engine copies Raptor 7 (RunEFPA uses EFPAConnectTo[1] only): it "
        "passes Feed's failure to the first exit of the hierarchy and "
        "reports an availability of 1"))),
])
def test_block_straight_into_a_hierarchy_with_two_exits(node_between):
    rbd = build_from_spec(_feed_into_hierarchy(node_between))
    built = build(load_model(rbd), mode="availability")
    assert evaluate.availability(built) == pytest.approx(2 / 3, abs=1e-6)
    [report] = _simulate(rbd, 1, None)
    assert report.availability == pytest.approx(2 / 3)


@pytest.mark.parametrize("node_between", [True, False])
def test_solver_warns_when_the_engine_misreads_a_hierarchy(node_between):
    model = load_model(build_from_spec(_feed_into_hierarchy(node_between)))
    built = build(model, mode="availability")
    assert node_between != any("straight into hierarchy 'H'" in text
                               for text in built.warnings)


# --------------------------------------------------------- random diagrams

@pytest.mark.long
@pytest.mark.parametrize("seed", range(40))
def test_random_diagram_reliability(seed):
    rbd = build_from_spec(network(seed, repaired=False))
    built = build(load_model(rbd), mode="reliability")
    _check_reliability(rbd, built, mission=None, seed=1000 + seed)


@pytest.mark.long
@pytest.mark.parametrize("seed", range(40))
def test_random_diagram_availability(seed):
    rbd = build_from_spec(network(seed, repaired=True))
    built = build(load_model(rbd), mode="availability")
    _check_availability(rbd, built, seed=2000 + seed)


def test_random_diagrams_cover_what_they_claim():
    """Fast guard: the generator still makes every structure and law."""
    laws, shapes = set(), set()
    for seed in range(40):
        for repaired in (False, True):
            spec = network(seed, repaired=repaired)
            for block in spec["blocks"]:
                laws |= {block["fdist"], block["rdist"]}
                shapes |= {key for key in ("duty_cycle", "start_age",
                                           "pre_dist") if key in block}
            if spec["events"]:
                shapes.add("event")
            if any(h["level"] == 2 for h in spec["hierarchies"]):
                shapes.add("nested")
            fed: dict[str, int] = {}
            for link in spec["links"]:
                fed[link["to"]] = fed.get(link["to"], 0) + 1
            for node in spec["nodes"]:
                if node["type"] == 2 and 1 < node["k"] < fed[node["name"]]:
                    shapes.add("k-of-n")
    assert shapes == {"duty_cycle", "start_age", "pre_dist", "event",
                      "nested", "k-of-n"}
    assert laws >= {int(code) for code in (
        Distribution.EXPONENTIAL, Distribution.WEIBULL, Distribution.NORMAL,
        Distribution.LOGNORMAL, Distribution.GAMMA, Distribution.ERLANG,
        Distribution.CHI_SQUARE, Distribution.UNIFORM_REAL,
        Distribution.TRIANGULAR, Distribution.PEARSON5,
        Distribution.PEARSON6, Distribution.EXTREME_VALUE,
        Distribution.LAPLACE)}


# ----------------------------------------------- through the public API

def _metric(result, name: str):
    for metric in result.metrics:
        if metric.name == name:
            return metric
    raise AssertionError(f"metric {name!r} absent")


@pytest.mark.long
def test_lantern_reliability_through_the_api(tmp_path):
    workspace = Workspace(tmp_path)
    model_id = workspace.open_model(MODELS / "Lantern1.rbds")["model_id"]
    result = run(workspace, model_id, num_runs=2000, confirm_long_run=True)
    simulated = _metric(result, "Reliability")
    assert simulated.mean is not None and simulated.sem is not None

    analytic = analyse(workspace, model_id, mode="reliability",
                       at=48.0)["reliability"]
    assert abs(simulated.mean - analytic) <= 4.0 * simulated.sem + 1e-9


@pytest.mark.long
def test_vendo_availability_through_the_api(tmp_path):
    workspace = Workspace(tmp_path)
    model_id = workspace.open_model(MODELS / "Vendo1.rbds")["model_id"]
    result = run(workspace, model_id, num_runs=300, confirm_long_run=True)
    simulated = _metric(result, "Availability")
    assert simulated.mean is not None and simulated.sem is not None

    analytic = analyse(workspace, model_id, mode="availability")["availability"]
    assert analytic is not None
    assert abs(simulated.mean - analytic) <= 4.0 * simulated.sem + 1e-9
