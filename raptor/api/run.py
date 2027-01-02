"""Run simulation and return structured results.

Provides :func:`run` (execute a simulation, persist artefacts, return a
:class:`RunResult`), :func:`get_report` (paginated access to stored report
text) and :func:`get_timeseries` (decimated series for the client to
plot).
"""
from __future__ import annotations

import copy
import hashlib
import secrets
import json
import os
import re
import shutil
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal
from collections.abc import Callable, Iterable, Sequence

from raptor.api.limits import DEFAULT_RUN_TIMEOUT_S
from raptor.api.phase_scope import split_dict
from raptor.api.results import (aggregate_metrics, analysis_flags,
                                capacity_values, cost_values,
                                metrics_to_dict, Metric)
from raptor.api.workspace import Workspace
from raptor.core.fileio.rbd import RbdFile
from raptor.core.engine.report_rows import tags_of
from raptor.core.engine.reporting import RunReportData
from raptor.core.engine.run_figures import RunBatch


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------

class RunError(Exception):
    """Base error for run operations."""


class RunCancelledError(RunError):
    """The caller aborted the operation before it finished."""


class RunTimeoutError(RunError):
    """Simulation exceeded its timeout budget."""


class StudyTimeoutError(RunTimeoutError):
    """A study (many runs) reached its time limit before it had measured
    anything worth showing."""


class RunNotFoundError(RunError):
    """Referenced run_id does not exist in the workspace."""


#: Explicit horizons at or below this many hours skip the pre-run pilot.
#: The pilot is a REAL replication, so on a large model it can cost as much
#: as the short run it is gating; the run's own `timeout_s` still protects
#: the caller if the model turns out to be pathological.
_SHORT_RUN_SKIP_ESTIMATE_S = 8_760.0

#: Bumped when ``summary.json`` gains fields readers must understand. v2
#: records the optional analyses so a comparison can tell a capacity-off
#: Grand Total from a capacity-on one.
SUMMARY_VERSION = 2


# ---------------------------------------------------------------------------
# RunResult
# ---------------------------------------------------------------------------

#: Offsets into `per_run.json` for `PerRunRows`.
class PerRunRows(Sequence[dict[str, Any]]):
    """A run's `per_run.json` rows, parsed one at a time.

    The file stays the run's own record (and is what `get_results` pages);
    this is the live API's view of it. Indexing and iteration read only the
    row asked for, so a result set does not hold every run's per-element
    maps in memory. `starts/ends` are byte offsets recorded by the writer.
    """

    def __init__(self, path: Path, starts: Sequence[int],
                 ends: Sequence[int]) -> None:
        self.path = Path(path)
        self._starts = list(starts)
        self._ends = list(ends)

    def __len__(self) -> int:
        return len(self._starts)

    def _read(self, i: int) -> dict[str, Any]:
        try:
            with open(self.path, "rb") as src:
                src.seek(self._starts[i])
                raw = src.read(self._ends[i] - self._starts[i])
            row = json.loads(raw.decode("utf-8"))
        except (OSError, ValueError):
            return {}
        return row if isinstance(row, dict) else {}

    def __getitem__(self, i):
        if isinstance(i, slice):
            return [self[k] for k in range(*i.indices(len(self)))]
        if i < 0:
            i += len(self)
        if not 0 <= i < len(self):
            raise IndexError("per-run row index out of range")
        return self._read(i)

    def __iter__(self):
        for i in range(len(self)):
            yield self.__getitem__(i)

    def __eq__(self, other: object) -> bool:
        if isinstance(other, Sequence) and not isinstance(other, (str, bytes)):
            return list(self) == list(other)
        return NotImplemented

    def __ne__(self, other: object) -> bool:
        result = self.__eq__(other)
        return NotImplemented if result is NotImplemented else not result


class RunRows(Sequence[dict[str, Any]]):
    """`_rd_to_dict` rows for a batch, built one run at a time.

    The mapping is a sequence, not a list: iterating it reads one run's
    spooled detail and lets it go, so a chart that walks every run does not
    retain every run's per-element maps.
    """

    def __init__(self, batch: Any) -> None:
        self.batch = batch

    def __len__(self) -> int:
        return len(self.batch)

    def __getitem__(self, i):
        if isinstance(i, slice):
            return [_rd_to_dict(self.batch[k])
                    for k in range(*i.indices(len(self.batch)))]
        return _rd_to_dict(self.batch[i])

    def __iter__(self):
        for i in range(len(self)):
            yield self[i]

    def ending_times(self) -> list[float | None]:
        """When each run stopped, without reading any run's detail."""
        compact = getattr(self.batch, "compact_rows", None)
        rows = compact() if compact is not None else self.batch
        return [None if rd.ending_sim_time is None
                else float(rd.ending_sim_time) for rd in rows]


@dataclass
class RunResult:
    """Structured output of a completed simulation."""
    run_id: str
    model_id: str
    num_runs: int
    model_name: str = ""
    metrics: list[Metric] = field(default_factory=list)
    #: One row per run, read from the run folder's `per_run.json` as asked
    #: for (`PerRunRows`): a 20,000-run batch does not hold every row's
    #: per-element maps in memory for the result object's lifetime.
    per_run: Any = field(default_factory=list)
    #: The End-of-Run report's file in the run folder: it grows with runs x
    #: elements, so it is read from disk when asked for (`end_of_run`).
    end_of_run_path: str = ""
    final_results: str = ""
    wall_seconds: float = 0.0
    warnings: list[str] = field(default_factory=list)
    model_hash: str = ""
    #: Set for an isolated-hierarchy run (a port extension): the
    #: `raptor.api.isolate.IsolationRecord` as a dict. Every output of such a run
    #: carries it.
    isolation: dict[str, Any] | None = None
    #: Set when the experiment asked for importance measures: the
    #: `raptor.api.importance.analyse` result, so the GUI, CLI and MCP all read
    #: one object rather than re-deriving it from the report text.
    importance: dict[str, Any] | None = None
    #: Wall time the pre-run pilot cost (0 when `confirm_long_run` skipped
    #: it, or when the estimate came from cache). Kept out of
    #: `wall_seconds`, which is the simulation batch itself; callers that
    #: time the whole tool call need both.
    estimate_seconds: float = 0.0
    #: "parallel" or "sequential": which random streams the numbers came
    #: from (see `streams_note`); with `seed`, what reproduces them
    streams: str = "sequential"
    seed: int = 0
    #: The pre-run predicted batch wall time, when one was computed.
    estimated_wall_seconds: float | None = None
    #: Which optional analyses ran: ``{"capacity": bool, "cost": bool}``.
    analyses: dict[str, bool] = field(default_factory=dict)
    #: Set when the batch was stopped by `raptor.api.scenarios.stopping`:
    #: the reached interval, target, trial count and pass history.
    precision: dict[str, Any] | None = None

    @property
    def end_of_run(self) -> str:
        """The End-of-Run report text ("" when the run kept none)."""
        if not self.end_of_run_path:
            return ""
        try:
            return Path(self.end_of_run_path).read_text()
        except OSError:
            return ""

    def to_dict(self) -> dict[str, Any]:
        d = self._base_dict()
        if self.isolation is not None:
            d["isolation"] = self.isolation
        if self.importance is not None:
            d["importance"] = self.importance
        if self.precision is not None:
            d["precision"] = self.precision
        return d

    def _base_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "model_id": self.model_id,
            "model_name": self.model_name,
            "num_runs": self.num_runs,
            "model_hash": self.model_hash,
            "metrics": metrics_to_dict(self.metrics),
            "analyses": self.analyses,
            # `to_dict` is the JSON-safe public shape: an explicit copy,
            # not the lazy `PerRunRows` the result object holds.
            "per_run": list(self.per_run),
            "wall_seconds": round(self.wall_seconds, 3),
            "estimate_seconds": round(self.estimate_seconds, 3),
            "estimated_wall_seconds": (None
                                       if self.estimated_wall_seconds is None
                                       else round(self.estimated_wall_seconds, 3)),
            "warnings": self.warnings,
        }


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

_SAFE_RUN_ID = re.compile(r"[A-Za-z0-9_\-]+")


def resolve_seed(experiment: dict | None) -> int:
    """The seed a run of `experiment` uses (Run panel ▸ Seed, #292): 0 for
    Raptor 7's fixed table, its Number, or a fresh one for New."""
    from raptor.core import run_experiment as _rx
    return int(_rx.resolve_seed(experiment or {}))


def check_seed(seed: int | None) -> int | None:
    """`seed` as a whole number, or None when it is None. Raises `ValueError`
    outside 0 to `raptor.core.run_experiment.SEED_MAX`, the range the engine's
    random streams have: the one limit for the API, the CLI and MCP."""
    if seed is None:
        return None
    from raptor.core.run_experiment import SEED_MAX
    value = int(seed)
    if not 0 <= value <= SEED_MAX:
        # caller-input error -> MCP "invalid_argument"
        raise ValueError(
            f"seed must be a non-negative integer, at most {SEED_MAX}, "
            f"got {seed}")
    return value


def seed_for_run(rbd: RbdFile, seed: int | None = None) -> int | None:
    """The seed to pass to `run` for one run a person asked for: `seed` when
    given, a fresh one when the model's saved Seed is "New each run", else
    None (`run` then uses the saved Number, or Raptor 7's table).

    `run` itself never draws one, because a study calls it once per variant
    and a fresh seed each time would unpair them."""
    if seed is not None:
        return check_seed(seed)
    from raptor.core import run_experiment as _rx
    experiment = _rx.normalise(getattr(rbd, "experiment", None) or {})
    return resolve_seed(experiment) if experiment["seed_mode"] == "new" else None


def run_dir(workspace: Workspace, run_id: str) -> Path:
    """The run's directory, refusing ids that escape ``runs/``.

    Run ids are server-generated identifiers.  Treating one as a path
    allowed ``get_report(run_id="../outside")`` to read known artefact
    filenames outside the workspace.
    """
    if not _SAFE_RUN_ID.fullmatch(str(run_id)):
        raise RunNotFoundError(f"Run {run_id!r} not found")
    return workspace.root / "runs" / run_id


def _new_run_id() -> str:
    h = hashlib.sha256(
        f"{time.time_ns()}-run-{os.getpid()}-{secrets.token_hex(8)}".encode()
    ).hexdigest()[:8]
    return f"r_{h}"


def _new_run_dir(root: Path) -> tuple[str, Path]:
    """A fresh run id and its folder, made exclusively: eight hex digits
    can clash, and a clash used to merge two runs' files in one folder."""
    while True:
        run_id = _new_run_id()
        runs_dir = root / "runs" / run_id
        try:
            runs_dir.mkdir(parents=True, exist_ok=False)
        except FileExistsError:
            continue
        return run_id, runs_dir


def model_hash(rbd: RbdFile) -> str:
    """Deterministic content hash of a model's engineering content.

    Result targets, fixed yearly costs and the currency are display/report
    settings (dashed lines, a Story verdict, a line beside the Grand total, a
    symbol in front of money), not model inputs,
    so changing one must not make an existing result set look stale.
    """
    from dataclasses import replace

    from raptor.core.fileio.rbds import render_rbds
    # these are reporting settings, not model inputs
    # (a picture is named in its annotation by the hash of its bytes)
    content = replace(rbd, targets={}, fixed_costs={}, currency="$", debug={}, images={})
    return hashlib.sha256(render_rbds(content).encode("utf-8")).hexdigest()[:16]


def model_results_hash(rbd: RbdFile) -> str:
    """The hash that says whether a run still describes `rbd`: the GUI's
    results guard (`raptor.core.run_manifest.model_results_hash`), which
    leaves out positions and run settings (trial count, run length)."""
    from raptor.core.run_manifest import model_results_hash as _hash
    return _hash(rbd)


#: The one line every surface shows over a run drawn on a changed model.
STALE_WARNING = ("The model has changed since this run: these results "
                 "describe the model as it was when it ran, not as it is "
                 "now. Run it again for current results.")


def run_staleness(workspace: Workspace, summary: dict[str, Any],
                  rbd: RbdFile | None = None) -> dict[str, Any] | None:
    """Whether the model has changed since the run `summary` describes.

    Compares the run's stored `results_hash` with the current model's
    (`rbd`, or else the run's own model when it is still open). Returns
    ``{"stale": bool, "warning": str | None}``, or None when it cannot be
    told: a run from before the hash was stored, or a model no longer open.
    Only engineering content counts; moving a block or changing the trial
    count does not make a run stale.
    """
    stored = summary.get("results_hash")
    if not stored:
        return None
    if rbd is None:
        model_id = summary.get("model_id")
        if not model_id:
            return None
        try:
            rbd = workspace.get(str(model_id)).rbd
        except Exception:  # noqa: BLE001 - closed or unknown: cannot tell
            return None
    stale = model_results_hash(rbd) != stored
    return {"stale": stale, "warning": STALE_WARNING if stale else None}


def mark_stale(workspace: Workspace, summary: dict[str, Any],
               data: dict[str, Any], markdown: str,
               rbd: RbdFile | None = None) -> str:
    """Put `run_staleness` on a tool's answer: `stale` (when it can be
    told) and `stale_warning` in `data`, the warning first in `markdown`.
    Returns the markdown."""
    staleness = run_staleness(workspace, summary, rbd=rbd)
    if staleness is None:
        return markdown
    data["stale"] = staleness["stale"]
    if not staleness["warning"]:
        return markdown
    data["stale_warning"] = staleness["warning"]
    return f"**{staleness['warning']}**\n\n" + markdown


def _rd_to_dict(rd: RunReportData) -> dict[str, object]:
    """Single RunReportData → flat dict (one per run), with the capacity
    and cost figures when the model has those analyses."""
    row = _rd_base_dict(rd)
    caps = capacity_values(rd)
    if caps is not None:
        row.update(caps)
    costs = cost_values(rd)
    if costs is not None:
        row.update(costs)
    split = split_dict(rd)
    if split is not None:
        row["phase_split"] = split
    row["criticality"] = rd.criticality
    row["color_timeline"] = [[float(t), color] for t, color in rd.color_timeline]
    # where the run stopped: the capacity plot records changes only, so a
    # chart of it needs this to draw the last value to the end of the run
    if rd.ending_sim_time is not None:
        row["ending_sim_time"] = float(rd.ending_sim_time)
    return row


def _rd_base_dict(rd: RunReportData) -> dict[str, object]:
    return {
        "availability": rd.availability,
        "reliability": rd.reliability,
        "conditional_reliability": rd.conditional_reliability,
        "dependability": rd.dependability,
        "mtbde": rd.mtbde,
        "mdt": rd.mdt,
        "mtbm": rd.mtbm,
        "mtbmu": rd.mtbmu,
        "mtbms": rd.mtbms,
        "mmt": rd.mmt,
        "mmtu": rd.mmtu,
        "mmts": rd.mmts,
        "mtbde_censored": rd.num_system_failures == 0,
        "mtbm_censored": bool(
            rd.mtbm is not None and rd.ending_sim_time
            and abs(rd.mtbm - rd.ending_sim_time) < 1e-9),
        "mtbmu_censored": bool(
            rd.mtbmu is not None and rd.ending_sim_time
            and abs(rd.mtbmu - rd.ending_sim_time) < 1e-9),
        "num_system_failures": rd.num_system_failures,
        "num_component_failures": rd.num_component_failures,
        "green_percent": rd.green_percent,
        "yellow_percent": rd.yellow_percent,
        "red_percent": rd.red_percent,
        "mttff": rd.mttff,
        "mttff_censored": rd.mttff_censored,
        "inherent_availability": rd.inherent_availability,
        "achieved_availability": rd.achieved_availability,
        "operational_availability": rd.operational_availability,
        "mtbf_total": rd.mtbf_total,
        "mtbe_total": rd.mtbe_total,
        "num_component_cms": rd.num_component_cms,
        "num_component_pms": rd.num_component_pms,
        "total_time": rd.total_time,
        "uptime": rd.uptime,
        "downtime": rd.downtime,
        "red_corrective_time": rd.red_corrective_time,
        "red_pm_time": rd.red_pm_time,
        "red_logistics_time": rd.red_logistics_time,
        "red_done_time": rd.red_done_time,
        "red_other_time": rd.red_other_time,
    }


def _jsonable(value: Any) -> Any:
    """Dataclass/dict/list to plain JSON types (int keys become strings)."""
    import dataclasses
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return _jsonable(dataclasses.asdict(value))
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if hasattr(value, "__dict__") and not isinstance(value, type):
        # A reopened archive's rows are SimpleNamespaces; re-saving them
        # must not fail on the way back to JSON.
        return _jsonable(vars(value))
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    return value


def archive_detail(rd: RunReportData) -> dict[str, Any]:
    """The structured per-run detail an `.rbdz` result set carries.

    The Capacity, Cost and Weak Link pages read objects, not the report
    text: per-node means, cost rows and per-block state times. The flat
    per-run row (`_rd_to_dict`) keeps the headline figures, so this is the
    extra that lets reopening an archive show those pages as the run did.
    Everything is plain JSON; keys of per-element maps are strings.
    """
    out: dict[str, Any] = {}
    cap = rd.capacity
    if cap is not None:
        out["capacity"] = {
            "units_produced": float(cap.units_produced),
            "ave_lost_flow": float(cap.ave_lost_flow),
            "flow_generated": int(cap.flow_generated),
            "system_node_id": int(cap.system_node_id),
            "nodes": _jsonable(cap.nodes),
        }
    if rd.cost is not None:
        out["cost"] = _jsonable(rd.cost)
    for key in ("weak_stats", "weak_nodes", "weak_events", "weak_hiers",
                "hier_dsi"):
        value = getattr(rd, key, None)
        if value:
            out[key] = _jsonable(value)
    return out


def restore_archive_detail(row: dict[str, Any]) -> dict[str, Any]:
    """`archive_detail` back into the attribute objects the pages read.

    Returns a dict of the run fields that were stored (`capacity`, `cost`,
    the weak-link maps). Their nested dicts become attribute objects, and
    element-keyed maps get their integer ids back (JSON only has string
    keys). Absent detail yields an empty dict, so an archive written by an
    older build keeps working.
    """
    from types import SimpleNamespace

    def ns(value: Any) -> Any:
        if isinstance(value, dict):
            return SimpleNamespace(**{k: ns(v) for k, v in value.items()})
        if isinstance(value, list):
            return [ns(item) for item in value]
        return value

    def by_int(mapping: Any) -> dict[int, Any]:
        if not isinstance(mapping, dict):
            return {}
        out: dict[int, Any] = {}
        for key, value in mapping.items():
            try:
                out[int(key)] = ns(value)
            except (TypeError, ValueError):
                continue            # a hand-edited or corrupt archive
        return out

    out: dict[str, Any] = {}
    cap = row.get("capacity")
    if isinstance(cap, dict):
        out["capacity"] = SimpleNamespace(
            units_produced=cap.get("units_produced"),
            ave_lost_flow=cap.get("ave_lost_flow"),
            flow_generated=cap.get("flow_generated"),
            system_node_id=cap.get("system_node_id"),
            nodes=by_int(cap.get("nodes")))
    cost = row.get("cost")
    if isinstance(cost, dict):
        # Rebuild every stored field, not a hand-written subset: a field
        # added to `CostRunReport` is archived by the writer above and must
        # come back without a second edit here.
        fields = dict(cost)
        for key in ("blocks", "events", "hiers"):
            if key in fields:
                fields[key] = by_int(fields[key])
        for key in ("spare_pools", "resources"):
            if isinstance(fields.get(key), dict):
                fields[key] = {k: ns(v) for k, v in fields[key].items()}
        out["cost"] = SimpleNamespace(**fields)
    for key in ("weak_stats", "weak_nodes", "weak_events", "weak_hiers",
                "hier_dsi"):
        # The weak-link maps are read with `.get(...)`; they stay dicts,
        # only their integer element keys come back.
        if isinstance(row.get(key), dict):
            restored: dict[int, Any] = {}
            for k, v in row[key].items():
                try:
                    restored[int(k)] = dict(v) if isinstance(v, dict) else v
                except (TypeError, ValueError):
                    continue        # a hand-edited or corrupt archive
            out[key] = restored
    return out


def model_units(rbd: RbdFile) -> str:
    """The model's time units ('hours', 'miles', ...), or ''.

    One owner for the SYSTEM_DATA accessor: the API run writer, the MCP
    run/timeseries tools and the GUI all show the model's native units,
    so a missing or whitespace-padded column must read the same at every
    door.
    """
    sec = rbd.sections.get("SYSTEM_DATA")
    return str(sec.rows[0].get("units", "")).strip() if sec and sec.rows \
        else ""


def _set_run_length(rbd: RbdFile, run_length: float) -> None:
    """Set SYSTEM_DATA's TermCondition on *rbd* (already a private copy)."""
    sec = rbd.sections.get("SYSTEM_DATA")
    if sec and sec.rows:
        sec.rows[0]["TermCondition"] = f"{float(run_length):.6f}"


def model_num_runs(rbd: RbdFile, *, strict: bool = False) -> int | None:
    """The model's own SYSTEM_DATA.NumRuns, or None if unset.

    ``strict`` is for the MCP boundary: there an unparsable value is the
    caller's problem and gets a message naming the setting, rather than
    silently falling back to a default count. The API keeps the lenient
    form because a run may pass ``num_runs`` explicitly.
    """
    sec = rbd.sections.get("SYSTEM_DATA")
    if not (sec and sec.rows):
        return None
    raw = sec.rows[0].get("NumRuns")
    if raw is None or str(raw).strip() == "":
        return None
    try:
        return int(float(raw))
    except (TypeError, ValueError):
        if strict:
            raise ValueError(
                "SYSTEM_DATA.NumRuns is not a valid run count; set num_runs "
                "explicitly or fix Project Settings") from None
        return None


# ---------------------------------------------------------------------------
# Public API — run
# ---------------------------------------------------------------------------

def run(
    workspace: Workspace,
    model_id: str,
    *,
    num_runs: int | None = None,
    run_length: float | None = None,
    workers: int = 1,
    timeout_s: float = DEFAULT_RUN_TIMEOUT_S,
    collect_events: bool = False,
    event_log_runs: int | None = None,
    confirm_long_run: bool = False,
    date: str | None = None,
    abort: threading.Event | None = None,
    progress: Callable[[int, int | None], None] | None = None,
    seed: int | None = None,
    developer: Any = None,
    importance_progress: Callable[[int, int, str], None] | None = None,
    setup_progress: Callable[[str, int, int], None] | None = None,
    worker_limit: Callable[[], int] | None = None,
    availability_plot: bool | None = None,
    interim_cost: bool | Literal["yearly"] | None = None,
    attribution: bool = False,
    capacity_rule: str = "proportional",
    insight_progress: Any = None,
    block_streams: str | None = None,
    importance: str | None = None,
    validated: bool = False,
) -> RunResult:
    """Execute a simulation and persist artefacts to ``runs/<run_id>/``.

    ``insight_progress`` (a `raptor.api.progress.ProgressFn`) hears the
    attribution replay after the last replication: on a large model it is
    minutes with no other sign of life.

    ``attribution`` also works out which element caused each system outage
    and what kind of waiting it was (`raptor.api.insight.attribution`), and
    stores it as ``attribution.json``. It replays the event log the engine
    writes anyway, so it cannot change a result. Each run's log is replayed
    as the run ends and then dropped, unless ``collect_events`` stores it
    (on disk, see `raptor.core.event_log_store`).

    ``event_log_runs`` limits the stored event log to the first N runs.
    When omitted, the model's Recording setting decides: all runs by
    default, or its `event_log_runs` cap when ``event_log_all_runs`` is
    off. Every run still feeds the downtime fold; the logs are compressed
    to disk as they finish, so keeping all runs grows the file, not RAM.

    ``capacity_rule`` shares the lost flow of a capacity-analysis run among
    the elements that were down: ``proportional`` (default, sums to the
    engine's own lost flow), ``marginal`` ("what would fixing this one buy?",
    shares need not add up) or ``first_failed``. It needs ``attribution``.

    ``availability_plot`` and ``interim_cost`` say whether this run records
    the availability plot and the interim cost report. ``None`` (default)
    takes the model's own Recording settings, exactly as a run in the GUI
    does; ``True``/``False`` overrides them for this run only. They are not
    just outputs: each is a timer inside the simulation, so a run that
    records one is not event-for-event the run that does not (see
    `raptor.core.engine.orchestrator`). Recording them unasked made the same
    model give different same-instant orderings from the command line and
    from the GUI, and cost every run the sampling time.

    ``developer`` (a `raptor.core.dev_options.DeveloperOptions`; default: from
    ``RAPTOR_DEV_FEATURES``, which is what ``--dev-features`` sets) switches on the
    original's hidden options: today the event-log category filter and the one-component
    detail (the Avant-garde tab's A-D boxes and "detailed events for this component").

    ``abort`` lets the caller cancel a run in flight (partial results are
    kept, as for a timeout); ``progress(done, total)`` is called as
    replications complete (best-effort: the parallel path reports less
    often). ``setup_progress(stage, done, total)`` is called while a large
    model is being set up, before the first replication starts.

    ``run_length`` is applied to a private copy of the model, so the live
    model is never mutated.  Unless ``confirm_long_run`` is set, the call
    estimates first and refuses work predicted to exceed ``timeout_s``.

    ``block_streams`` ("model" or "separate") overrides the model's saved
    Run panel ▸ Streams choice for this run: "separate" gives every block
    that shares a random stream a pair of its own on the run's copy
    (`raptor.core.edit.own_streams.separated_for_run`), the same numbers as
    the GUI. ``None`` (default) follows the model.

    ``importance`` ("none", "improvement", "risk" or "both") overrides the
    model's saved importance setting for this run, on the run's copy.
    ``None`` (default) follows the model.

    A model with validation errors is refused
    (`raptor.api.preflight.InvalidModelError`). ``validated`` says the caller
    has already checked it: a study checks its base model once and not each
    variant, since the check is seconds on a large model.

    ``timeout_s`` covers the pre-run estimate as well as the run.

    ``seed`` (see `check_seed` for its range) salts every random stream so a
    batch can be re-rolled reproducibly. ``None`` (default) uses the seed
    number saved in the model, else the engine's fixed RAPTOR seed table;
    either way the same model and run count return the same numbers. A model
    saved with "New each run" uses the table here: `seed_for_run` draws one.
    """
    seed = check_seed(seed)
    if num_runs is not None and int(num_runs) < 1:
        raise ValueError(f"num_runs must be at least 1, got {num_runs}")
    from raptor.api.insight.capacity_attribution import RULES
    if capacity_rule not in RULES:
        raise ValueError(f"capacity_rule must be one of {', '.join(RULES)}, "
                         f"got {capacity_rule!r}")
    if run_length is not None and not (
            1e-6 <= float(run_length) <= 999_999_999.999999):
        raise ValueError(
            "The run length must be between 0.000001 and "
            "999,999,999.999999.")
    handle = workspace.get(model_id)
    if not validated:
        from raptor.api.preflight import require_valid
        require_valid(handle.rbd)
    # Before the estimate: its pilot is a real replication, and a slow one
    # would otherwise run on past the time limit.
    deadline = time.monotonic() + timeout_s
    if seed is None:
        # A seed saved with the model (Run panel ▸ Seed ▸ Number, #292).
        # "New each run" is not honoured here: a study calls this once per
        # variant, and a fresh seed each time would unpair them.
        from raptor.core import run_experiment as _rx
        saved = _rx.normalise(getattr(handle.rbd, "experiment", None) or {})
        if saved["seed_mode"] == "number" and saved["seed"]:
            seed = int(saved["seed"])

    # Work on a copy only when overriding, so the live model is untouched.
    sim_rbd = copy.deepcopy(handle.rbd) if run_length is not None else handle.rbd
    if run_length is not None:
        _set_run_length(sim_rbd, run_length)
    if block_streams is not None:
        from raptor.core import run_experiment as _rx
        mode = str(block_streams).strip().lower()
        if mode not in _rx.STREAM_MODES:
            raise ValueError(
                f"block_streams must be one of {', '.join(_rx.STREAM_MODES)}, "
                f"got {block_streams!r}")
        if sim_rbd is handle.rbd:
            sim_rbd = copy.copy(sim_rbd)   # the experiment only; rows shared
        sim_rbd.experiment = {**(getattr(sim_rbd, "experiment", None) or {}),
                              "streams": mode}
    if importance is not None:
        from raptor.core import run_experiment as _rx
        wanted = str(importance).strip().lower()
        if wanted not in _rx.IMPORTANCE_MODES:
            raise ValueError(
                f"importance must be one of {', '.join(_rx.IMPORTANCE_MODES)}, "
                f"got {importance!r}")
        if sim_rbd is handle.rbd:
            sim_rbd = copy.copy(sim_rbd)   # the experiment only; rows shared
        sim_rbd.experiment = {**(getattr(sim_rbd, "experiment", None) or {}),
                              "importance": wanted}

    # The model's own Experiment recording intervals govern sampling, as
    # they do in the GUI. Ignoring them wrote availability at 10 and cost
    # at 720 regardless of what the model asked for (and made a short run
    # look as if cost was never enabled).
    record: dict[str, Any] = {}
    experiment = getattr(sim_rbd, "experiment", None)
    if isinstance(experiment, dict):
        record = experiment.get("recording") or {}

    def _interval(key: str, default: float) -> float:
        try:
            return max(1e-6, float(record.get(key, default)))
        except (TypeError, ValueError):
            return default

    ao_interval = _interval("ao_interval", 10.0)
    cost_interval = _interval("cost_interval", 720.0)
    want_ao = (bool(record.get("ao_plot")) if availability_plot is None
               else bool(availability_plot))
    want_cost = (bool(record.get("cost_plot")) if interim_cost is None
                 else bool(interim_cost))
    if interim_cost == "yearly":
        cost_interval = _yearly_interval(sim_rbd)

    effective_runs = num_runs if num_runs is not None else model_num_runs(sim_rbd)
    importance_mode = (str(experiment.get("importance", "none"))
                       if isinstance(experiment, dict) else "none")

    # --- estimate: long-run gate + post-run sanity warning ---
    # Computed for the gate (i.e. unless the caller has already opted into
    # a long run) and kept so the actual wall time can be compared against
    # the pre-run prediction afterwards.  Best-effort: a failed pilot
    # never blocks the run.
    est_wall: float | None = None
    estimate_seconds = 0.0
    # A short explicit horizon does not need a pilot to know the batch is
    # affordable: the run's own timeout still aborts it if the model is
    # pathological. This is the common "try 1,000 h" case, where the pilot
    # (a real replication) cost as much as the run it was gating.
    short_explicit = (run_length is not None
                      and float(run_length) <= _SHORT_RUN_SKIP_ESTIMATE_S
                      and importance_mode in ("", "none"))
    if not confirm_long_run and effective_runs and not short_explicit:
        def _pilot_stop() -> bool:
            return (time.monotonic() >= deadline
                    or (abort is not None and abort.is_set()))

        try:
            from raptor.api.estimate import estimate as est_fn
            est = est_fn(workspace, model_id, num_runs=effective_runs,
                         run_length=run_length, workers=workers,
                         importance=importance_mode, stop_check=_pilot_stop,
                         validated=True)
            est_wall = est.wall_seconds_est
            estimate_seconds = float(
                getattr(est, "estimate_seconds", 0.0) or 0.0)
        except Exception:  # noqa: BLE001 - estimate is best-effort
            est_wall = None
        if est_wall is not None and est_wall > timeout_s:
            raise RunTimeoutError(
                f"Estimated {est_wall:.0f}s for "
                f"{effective_runs} runs exceeds timeout_s={timeout_s:.0f}s. "
                "Use fewer runs, a shorter run_length, or "
                "confirm_long_run=True."
            )
        if abort is not None and abort.is_set():
            raise RunCancelledError("Simulation was cancelled")
        if time.monotonic() >= deadline:
            raise RunTimeoutError(
                f"Simulation did not complete within {timeout_s}s")

    # --- run the simulation ---
    # The availability plot is one row per sample interval per run. Held in
    # a list it reached hundreds of megabytes on a long horizon (100 runs of
    # 20 years at the default interval of 10 is 1.75 million rows), so it is
    # spooled to disk as the engine writes it and becomes the run's artefact
    # file by a rename. Parallel workers spool beside it.
    from raptor.core.result_streams import ResultStream
    spool_dir = Path(tempfile.mkdtemp(prefix=".spool-", dir=workspace.root))
    # The per-run detail spool is separate: it must outlive `spool_dir`
    # (per_run.json is written after the report streams move into place).
    report_data = RunBatch(str(workspace.root))
    ao_lines = (ResultStream("ao", directory=str(spool_dir))
                if want_ao else None)
    # The other per-run outputs are spooled the same way: the End-of-Run
    # report and the capacity file grow with runs x elements, and the event
    # log with every event. Each becomes its run-folder file by a move.
    cap_lines = ResultStream("capacity", directory=str(spool_dir))
    cost_lines = (ResultStream("cost", directory=str(spool_dir))
                  if want_cost else None)
    eor_stream = ResultStream("end_of_run", directory=str(spool_dir))
    from raptor.core.event_log_store import DroppedLogs, EventLogStore
    # The attribution replays each run's log as the run ends; a run that
    # does not also store the log keeps none of them. The archive keeps
    # every run by default (`event_log_all_runs`); the explicit
    # `event_log_runs` argument, or the stored cap when all-runs is off,
    # stores the first N only. The logs are compressed to disk as they
    # finish (EventLogStore), so "all runs" grows the file, not RAM: the
    # store caches one run at a time.
    event_log_keep: int | None
    if event_log_runs is not None:
        event_log_keep = max(0, int(event_log_runs))
    elif record.get("event_log_all_runs", True):
        event_log_keep = None
    else:
        try:
            event_log_keep = max(0, int(record.get("event_log_runs", 100)))
        except (TypeError, ValueError):
            event_log_keep = 100
    logs_store: Any = (EventLogStore(str(spool_dir), keep=event_log_keep)
                       if collect_events
                       else DroppedLogs() if attribution else None)
    t0 = time.monotonic()
    run_started = time.ctime()
    from raptor.core.dev_options import from_environment
    if developer is None:
        developer = from_environment()

    cancelled_by_caller = abort is not None
    if abort is None:
        abort = threading.Event()
    # Mark OUR timeout separately: the caller also supplies an abort
    # event, so `abort.is_set()` alone cannot say which one fired.
    timed_out = threading.Event()

    def _on_timeout() -> None:
        timed_out.set()
        abort.set()

    # what the estimate left of the time limit
    timer = threading.Timer(max(0.0, deadline - time.monotonic()), _on_timeout)
    timer.daemon = True
    timer.start()

    caller_setup_progress = setup_progress

    def _checked_setup_progress(stage: str, done: int, total: int) -> None:
        """Set-up can take minutes on a large model and used to be
        uninterruptible: abort and the timeout were only looked at between
        replications. The engine reports a hundred or so times during it, so
        raising here is what stops it."""
        if abort.is_set():
            if timed_out.is_set():
                raise RunTimeoutError(
                    f"Simulation did not complete within {timeout_s}s "
                    f"(it was still setting up the model)")
            raise RunCancelledError("Simulation was cancelled during set-up")
        if caller_setup_progress is not None:
            caller_setup_progress(stage, done, total)

    # The draw log is written as the batch runs; it moves into the run directory once that exists.
    sd_tmp = (workspace.root / f".simDetails-{os.getpid()}-{time.monotonic_ns()}"
              if developer.sim_details else None)
    mission_tmp = (workspace.root / f".mission-{os.getpid()}-{time.monotonic_ns()}"
                   if developer.mission_file else None)
    cumtrial_tmp = (workspace.root / f".cumtrial-{os.getpid()}-{time.monotonic_ns()}"
                    if developer.cumulative_by_trial > 0 else None)
    cumtime_tmp = (workspace.root / f".cumtime-{os.getpid()}-{time.monotonic_ns()}"
                   if developer.cumulative_by_time > 0 else None)
    run_metadata: dict = {}
    # The downtime attribution replays each run's log as the run finishes,
    # so only the reduction across runs is left after the batch.
    fold = None
    if attribution:
        from raptor.api.insight.attribution import batch_fold
        from raptor.core import run_experiment as _rx_fold
        _exp = _rx_fold.normalise(getattr(sim_rbd, "experiment", None) or {})
        fold = batch_fold(sim_rbd, start_stats=float(_exp.get("start_stats") or 0.0),
                          capacity=True, capacity_rule=capacity_rule, abort=abort)
    try:
        event_logs, _eor_lines, final_lines = _run_simulation(
            sim_rbd, num_runs, report_data, workers, collect_events or attribution,
            abort, ao_lines, cap_lines, cost_lines, date=date,
            ao_plot_interval=ao_interval,
            cost_plot_interval=cost_interval,
            progress=progress, total=effective_runs, seed=seed,
            setup_progress=_checked_setup_progress, worker_limit=worker_limit,
            count_draws=developer.random_draw_count,
            sim_details_path=str(sd_tmp) if sd_tmp is not None else None,
            mission_path=str(mission_tmp) if mission_tmp is not None else None,
            cumulative_trial_path=str(cumtrial_tmp) if cumtrial_tmp is not None else None,
            cumulative_trial_interval=developer.cumulative_by_trial,
            cumulative_time_path=str(cumtime_tmp) if cumtime_tmp is not None else None,
            cumulative_time_mesh=developer.cumulative_by_time,
            defer_trigger=developer.defer_trigger,
            metadata_sink=run_metadata,
            on_run=fold.add if fold is not None else None,
            end_of_run_sink=eor_stream, logs_store=logs_store,
        )
    except BaseException:
        for tmp in (sd_tmp, mission_tmp, cumtrial_tmp, cumtime_tmp):
            if tmp is not None:
                tmp.unlink(missing_ok=True)
        _close_streams(ao_lines, cap_lines, cost_lines, eor_stream, logs_store)
        report_data.close()
        shutil.rmtree(spool_dir, ignore_errors=True)
        raise
    finally:
        timer.cancel()

    wall = time.monotonic() - t0

    def _discard_scratch() -> None:
        for tmp in (sd_tmp, mission_tmp, cumtrial_tmp, cumtime_tmp):
            if tmp is not None:
                tmp.unlink(missing_ok=True)
        _close_streams(ao_lines, cap_lines, cost_lines, eor_stream, logs_store)
        report_data.close()
        shutil.rmtree(spool_dir, ignore_errors=True)

    # Everything from here to the end of persisting can still fail (an
    # importance batch, a full disk); without this the spool folder, the
    # draw-log scratch files and a half-written run folder stayed behind.
    runs_dir: Path | None = None
    try:
        # --- importance measures (opt-in) -----------------------------------
        # Runs AFTER the ordinary batch, which is its baseline: the user sees
        # their own results first, and the variants then cost the extra batches
        # the panel warned about. `importance_progress` reports those batches
        # separately so the run's own counter is not disturbed.
        importance_data: dict[str, Any] | None = None
        if importance_mode not in ("none", "") and report_data:
            from raptor.api import importance as _importance
            importance_data = _importance.analyse(
                sim_rbd, report_data.compact_rows(), mode=importance_mode,
                runs=len(report_data), workers=max(1, int(workers)), seed=seed,
                progress=importance_progress, stop_check=abort.is_set)
            wall = time.monotonic() - t0

        if abort.is_set() and not report_data:
            if timed_out.is_set():
                raise RunTimeoutError(
                    f"Simulation did not complete within {timeout_s}s")
            if cancelled_by_caller:
                raise RunCancelledError("Simulation was cancelled")
            raise RunTimeoutError(
                f"Simulation did not complete within {timeout_s}s")

        # --- persist artefacts ---
        run_id, runs_dir = _new_run_dir(workspace.root)
        if sd_tmp is not None and sd_tmp.exists():
            os.replace(sd_tmp, runs_dir / SECTION_FILES["sim_details"])
        if mission_tmp is not None and mission_tmp.exists():
            os.replace(mission_tmp, runs_dir / SECTION_FILES["mission_file"])
        if cumtrial_tmp is not None and cumtrial_tmp.exists():
            os.replace(cumtrial_tmp, runs_dir / SECTION_FILES["cumulative_by_trial"])
        if cumtime_tmp is not None and cumtime_tmp.exists():
            os.replace(cumtime_tmp, runs_dir / SECTION_FILES["cumulative_by_time"])

        final_text = "\n".join(final_lines)
        # Each value is the file's text, a spooled stream moved into place, or
        # a writer that streams the file (None: written by another's writer).
        # Nothing that grows with runs x elements is joined into one string.
        artefacts: dict[str, Any] = {
            "end_of_run": eor_stream,
            "final_results": final_text,
            "final_results_ids": json.dumps(tags_of(final_lines)),
            "capacity": cap_lines,
        }
        if cost_lines is not None:
            artefacts["cost"] = cost_lines
        from raptor.core.engine.data_files import DATA_FILES
        for kind, build in DATA_FILES.items():
            artefacts[kind] = (lambda path, b=build: _write_lines(path, b(report_data)))
        if collect_events:
            from raptor.core.engine.eventlog import iter_event_log_file
            cats = developer.event_log_filter
            event_lines = iter_event_log_file(
                event_logs, sim_rbd.file_name, time.ctime(),
                blocks="block" in cats, nodes="node" in cats, system="system" in cats,
                phases="phase" in cats,
                component=developer.event_log_component)
            ids_path = section_path(runs_dir, "events_ids")
            assert ids_path is not None
            artefacts["events"] = (lambda path: _write_lines(
                path, event_lines, ids_path=ids_path))
            artefacts["events_ids"] = None
        if importance_data is not None:
            artefacts["importance"] = "\n".join(
                _importance.table_lines(importance_data))

        # Written through `section_path`, from the same map the readers use, so
        # the writer cannot spell a filename the reader will not look for.
        #
        # The guard is in the direction that matters: every artefact produced
        # must be a DECLARED section (otherwise the reader has no name for it),
        # and every declared section must be written unless it is one of the
        # conditionally-collected ones. A section added to SECTION_FILES without
        # a writer here would otherwise be readable-but-never-written, which is
        # how the copies drifted in the first place.
        optional = {"events", "events_ids"} if not collect_events else set()
        # Written by the engine itself, as it draws, when the `sim_details` option is on.
        optional.add("sim_details")
        # Only when the experiment asked for importance measures.
        optional.add("importance")
        optional.add("mission_file")
        optional.add("cumulative_by_trial")
        optional.add("cumulative_by_time")
        if developer.diagnostics_log:
            from raptor.core import diagnostics as _diag
            artefacts["diagnostics_log"] = "\n".join(
                [*_diag.startup_lines(time.ctime(), file_to_open=sim_rbd.file_name),
                 *_diag.pre_sim_lines(), _diag.start_simulation_line(run_started), _diag.end_simulation_line()])
        optional.add("diagnostics_log")
        if developer.domain_tree or developer.core_file:
            from raptor.core.engine.domain_tree import domain_tree_lines
            today = time.ctime()
            if developer.domain_tree:
                artefacts["domain_tree"] = "\n".join(
                    domain_tree_lines(sim_rbd, sim_rbd.file_name, today))
            if developer.core_file:
                artefacts["core_file"] = "\n".join(
                    domain_tree_lines(sim_rbd, sim_rbd.file_name, today, core=True))
        optional |= {"domain_tree", "core_file"} - set(artefacts)
        undeclared = set(artefacts) - set(SECTION_FILES)
        # Moved into place from its spool file below, never held as text; and
        # both of these only when this run recorded them.
        optional.add("availability_plot")
        optional.add("cost")
        unwritten = set(SECTION_FILES) - set(artefacts) - optional
        assert not undeclared and not unwritten, (
            f"the artefact layout and its writer disagree: undeclared="
            f"{sorted(undeclared)} never-written={sorted(unwritten)} "
            f"optional={sorted(optional)}"
        )
        for section, value in artefacts.items():
            path = section_path(runs_dir, section)
            assert path is not None      # guaranteed by the assertion above
            if value is None:
                continue
            if isinstance(value, str):
                path.write_text(value)
            elif hasattr(value, "move_to"):
                _move_stream(value, path)
            else:
                value(path)
        if logs_store is not None:
            logs_store.close()
        if ao_lines is not None:
            ao_path = section_path(runs_dir, "availability_plot")
            assert ao_path is not None
            ao_lines.move_to(str(ao_path))
        shutil.rmtree(spool_dir, ignore_errors=True)
    except BaseException:
        _discard_scratch()
        if runs_dir is not None and not (runs_dir / "summary.json").exists():
            shutil.rmtree(runs_dir, ignore_errors=True)
        raise

    metrics = aggregate_metrics(report_data.compact_rows())
    analyses = analysis_flags(report_data.compact_rows())
    mhash = model_hash(sim_rbd)

    # The per-run figures and the time units travel with the run so its
    # result tables can be rebuilt later (`raptor.api.run_tables`). Written
    # as each run's detail is read, never as one joined string or list; the
    # row offsets let `PerRunRows` read one back later.
    per_run_path = runs_dir / "per_run.json"
    starts: list[int] = []
    ends: list[int] = []
    with open(per_run_path, "wb") as out:
        out.write(b"[")
        for i, rd in enumerate(report_data):
            if i:
                out.write(b",")
            starts.append(out.tell())
            out.write(json.dumps(_rd_to_dict(rd)).encode("utf-8"))
            ends.append(out.tell())
        out.write(b"]")
    per_run = PerRunRows(per_run_path, starts, ends)
    from raptor.api.results import node_flows
    flows = node_flows(report_data)
    if flows is not None:
        # per-node mean flow: the diagram's lost-capacity layer reads it
        (runs_dir / "node_flow.json").write_text(json.dumps(flows))
    report_data.close()
    skipped_attribution = ""
    attributed: dict[str, Any] | None = None
    if attribution and abort.is_set():
        # The batch already stopped, and the replay checks the same stop
        # flag: it raised Cancelled and the finished runs were thrown away,
        # though partial results are promised to be kept.
        skipped_attribution = (
            "Downtime attribution was skipped: the batch stopped before the "
            "end, and replaying its event log would go past the time limit. "
            "The finished runs are kept; run again with fewer runs to see "
            "what drives the downtime.")
        attribution = False
    if attribution:
        from raptor.api.insight.attribution import attribute_batch
        from raptor.core import run_experiment
        experiment = run_experiment.normalise(getattr(sim_rbd, "experiment", None) or {})
        from raptor.api.progress import Cancelled
        try:
            # The same pass the GUI's worker and its synchronous path use,
            # so the capacity split, phases, hierarchies and unit label
            # cannot differ between the surfaces. Each run was replayed as
            # it finished (`fold`); only the reduction is left.
            attributed = attribute_batch(
                sim_rbd, None,
                start_stats=float(experiment.get("start_stats") or 0.0),
                units=model_units(sim_rbd),
                abort=abort, progress=insight_progress, folded=fold,
                with_outages=False)
        except Cancelled:
            # stopped during the replay: the simulated runs are still kept
            attributed = None
            skipped_attribution = (
                "Downtime attribution was stopped by the time limit or a "
                "cancel before it finished. The simulated runs are kept; run "
                "again with fewer runs, or a longer limit, to see what drives "
                "the downtime.")
    if attribution and attributed is not None:
        # The outage intervals go in their own file, streamed from the
        # replay spool: they are large, only the period (yearly) view reads
        # them, and a 20,000-run batch must not build the whole dict.
        if fold is not None:
            fold.write_outages(runs_dir / "outages.json")
        (runs_dir / "attribution.json").write_text(json.dumps(attributed))
    summary = {
        "summary_version": SUMMARY_VERSION,
        "run_id": run_id,
        "model_id": model_id,
        "model_name": handle.name,
        "model_hash": mhash,
        # what `run_staleness` compares: the GUI's "do these results still
        # describe this model?" hash (layout and run settings left out)
        "results_hash": model_results_hash(sim_rbd),
        "num_runs": len(report_data),
        "requested_runs": effective_runs,
        "units": model_units(sim_rbd),
        "analyses": analyses,
        "metrics": metrics_to_dict(metrics),
        "wall_seconds": round(wall, 3),
        "negative_draws": sum(run_metadata.get("negative_draws", [])),
        "streams": run_metadata.get("streams", "sequential"),
        "seed": int(seed or 0),
        # the charts over time judge the capacity delivered over the same
        # statistics window as Capacity_Weighted_Availability (#646)
        "start_stats": _summary_start_stats(sim_rbd),
    }
    if collect_events:
        # The Event Log tab and the storage estimate say what was kept; a
        # later run's log is not on disk at all.
        summary["event_log_runs"] = int(getattr(logs_store, "kept_runs", 0))
        summary["event_log_runs_dropped"] = int(
            getattr(logs_store, "dropped_runs", 0))
    if effective_runs and len(report_data) < effective_runs:
        # a cancelled or timed-out batch keeps what it completed; a client
        # holding only the run id must still be able to tell it is partial
        summary["truncated"] = ("time limit" if timed_out.is_set()
                                else "cancelled")
    if importance_data is not None:
        summary["importance"] = importance_data
    if attribution and not skipped_attribution:
        summary["attribution"] = True
    if skipped_attribution:
        summary["attribution_skipped"] = skipped_attribution
    from raptor.core.fileio.out_of_service import note as _oos_note
    if (_oos := _oos_note(sim_rbd)):
        summary["out_of_service"] = _oos
    (runs_dir / "summary.json").write_text(
        json.dumps(summary, indent=2, default=str)
    )

    warnings: list[str] = []
    from raptor.core.engine import negative_draws as _neg
    _negative = list(run_metadata.get("negative_draws", []))
    _negative_note = _neg.note(_negative)
    if _negative and not _neg.ignoring(sim_rbd) and _negative_note:
        warnings.append(_negative_note)
    if _oos:
        warnings.append(_oos)
    if skipped_attribution:
        warnings.append(skipped_attribution)
    # Against the count the run was asked for, whether the caller passed it
    # or the model holds it: `raptor run -n` sets the model's, so testing
    # `num_runs` alone let a timed-out CLI run report success (exit 0).
    if effective_runs is not None and len(report_data) < effective_runs:
        warnings.append(
            f"Completed {len(report_data)}/{effective_runs} runs "
            "(timeout or abort)"
        )
    # Sanity-check the pre-run estimate against reality.  Models with
    # non-uniform per-run cost (capacity/events/growth) can beat a short
    # pilot badly; a silent 40x miss is worse than an explicit warning.
    # Below ~50ms the two-decimal diagnosis would read "0.00s" and the
    # ratio is dominated by process noise; don't warn on it.
    if est_wall is not None and est_wall >= 0.05 and wall > 3.0 * est_wall:
        warnings.append(
            f"Actual run took {wall:.1f}s, over 3x the pre-run estimate of "
            f"{est_wall:.2f}s. Per-run cost may be non-uniform "
            f"(capacity/events/growth), so treat timing estimates as a "
            f"lower bound."
        )

    try:
        workspace.enforce_size_cap()
    except OSError:
        pass

    return RunResult(
        run_id=run_id,
        model_id=model_id,
        num_runs=len(report_data),
        model_name=handle.name,
        metrics=metrics,
        per_run=per_run,
        end_of_run_path=str(section_path(runs_dir, "end_of_run")),
        final_results=final_text,
        wall_seconds=wall,
        warnings=warnings,
        model_hash=mhash,
        importance=importance_data,
        estimate_seconds=estimate_seconds,
        estimated_wall_seconds=est_wall,
        streams=summary["streams"],
        seed=summary["seed"],
        analyses=analyses,
    )


def _close_streams(*streams: Any) -> None:
    """Delete the spool files of a run that is not kept."""
    for stream in streams:
        if stream is not None and hasattr(stream, "close"):
            try:
                stream.close()
            except OSError:
                pass


def _move_stream(stream: Any, path: Path) -> None:
    """Move a spooled `ResultStream` to its run-folder file, as the text
    `"\n".join(rows)` would have written it: the stream ends every row with
    a newline, the joined text has none after the last row."""
    stream.move_to(str(path))
    size = path.stat().st_size
    if size:
        with open(path, "rb+") as f:
            f.seek(size - 1)
            if f.read(1) == b"\n":
                f.truncate(size - 1)


def _write_lines(path: Path, lines: Iterable[Any], *,
                 ids_path: Path | None = None) -> None:
    """Write `"\n".join(lines)` to `path` one line at a time, never holding
    the text. With `ids_path`, also write the lines' element tags there (the
    JSON `tags_of` gives), streamed the same way."""
    from raptor.core.engine.report_rows import element_of
    ids = open(ids_path, "w") if ids_path is not None else None  # noqa: SIM115
    try:
        if ids is not None:
            ids.write("[")
        first_id = True
        with open(path, "w") as out:
            for i, line in enumerate(lines):
                if i:
                    out.write("\n")
                out.write(str(line))
                if ids is not None and (e := element_of(line)) is not None:
                    ids.write(("" if first_id else ", ") + json.dumps([i, *e]))
                    first_id = False
        if ids is not None:
            ids.write("]")
    finally:
        if ids is not None:
            ids.close()


def _run_simulation(
    rbd: RbdFile,
    num_runs: int | None,
    report_data: Any,
    workers: int,
    collect_events: bool,
    abort: threading.Event,
    ao_lines: Any,       # list[str] or a disk-backed ResultStream
    cap_lines: Any,      # the same
    cost_lines: Any,     # the same, or None when not recorded
    date: str | None = None,
    ao_plot_interval: float = 10.0,
    cost_plot_interval: float = 720.0,
    progress: Callable[[int, int | None], None] | None = None,
    total: int | None = None,
    seed: int | None = None,
    count_draws: bool = False,
    sim_details_path: str | None = None,
    mission_path: str | None = None,
    defer_trigger: str = "",
    cumulative_trial_path: str | None = None,
    cumulative_trial_interval: int = 0,
    cumulative_time_path: str | None = None,
    cumulative_time_mesh: float = 0.0,
    metadata_sink: dict | None = None,
    setup_progress: Callable[[str, int, int], None] | None = None,
    worker_limit: Callable[[], int] | None = None,
    on_run: Callable[[Any], None] | None = None,
    end_of_run_sink: Any = None,
    logs_store: Any = None,
) -> tuple[Any, list[str], list[str]]:
    """Thin wrapper around the engine that honours an abort flag."""
    from raptor.core.engine.runner import run_simulation_with_reports as _run

    def _stop_check() -> bool:
        return abort.is_set()

    all_logs, eor_lines, final_lines = _run(
        rbd,
        num_runs=num_runs,
        report_sink=report_data,
        num_workers=workers,
        stop_check=_stop_check,
        # The engine counts runs as workers finish them. Reading
        # `len(report_data)` instead only moved when a chunk was merged (in
        # chunk order), so a slow model sat at 0 for most of a run.
        progress=progress,
        collect_logs=collect_events,
        ao_sink=ao_lines,
        capacity_sink=cap_lines,
        # Requested only when the run records interim cost. Asking for it,
        # for a phased CycleSim/FailSim model with stream-sharing triggers,
        # CHANGES THE SIMULATION ITSELF, matching Raptor 7 with its Interim
        # Costs output ticked (see raptor.core.engine.orchestrator's module
        # docstring, "SURPRISING REAL-RAPTOR BEHAVIOUR").
        cost_sink=cost_lines,
        date=date,
        ao_plot_interval=ao_plot_interval,
        cost_plot_interval=cost_plot_interval,
        seed=seed,
        count_draws=count_draws,
        sim_details_path=sim_details_path,
        mission_path=mission_path,
        defer_trigger=defer_trigger,
        cumulative_trial_path=cumulative_trial_path,
        cumulative_trial_interval=cumulative_trial_interval,
        cumulative_time_path=cumulative_time_path,
        cumulative_time_mesh=cumulative_time_mesh,
        metadata_sink=metadata_sink,
        setup_progress=setup_progress,
        worker_limit=worker_limit,
        on_run=on_run,
        end_of_run_sink=end_of_run_sink,
        logs_store=logs_store,
    )
    return all_logs, eor_lines, final_lines


def run_isolated(
    workspace: Workspace,
    model_id: str,
    hierarchy: str | int,
    *,
    treatments: dict[str, Any] | None = None,
    **run_kwargs: Any,
) -> RunResult:
    """Run one hierarchy of a model on its own (a port extension; see
    `raptor.api.isolate`). Extracts the hierarchy as a standalone model, runs
    that with the ordinary engine, and attaches the isolation record to the
    result, to `summary.json` and to the run directory (`isolation.json`,
    `isolation.txt`). The source model is not modified."""
    from raptor.api import isolate
    handle = workspace.get(model_id)
    extracted, record = isolate.extract(handle.rbd, hierarchy, treatments)
    # Validate the extract, not the source model: this is the model that
    # will run, and the source may be deliberately incomplete elsewhere.
    from raptor.api.validate import issues
    found = issues(extracted)
    errors = [e for e in found if e.severity == "error"]
    if errors:
        raise ValueError(
            "isolated hierarchy failed validation; fix these before "
            "running:\n" + "\n".join(str(e) for e in errors[:10]))
    info = workspace.register_model(
        extracted, name=f"{handle.name}__{record.hierarchy}",
        source=f"isolated hierarchy {record.hierarchy} of {handle.name}")
    try:
        result = run(workspace, info["model_id"],
                     **{**run_kwargs, "validated": True})
    finally:
        workspace.close(info["model_id"], delete=True)
    result.model_id = model_id
    result.model_name = f"{handle.name} / {record.hierarchy} (isolated)"
    result.isolation = record.to_dict()
    result.warnings = [record.banner] + [
        f"{h.kind}: {', '.join(h.elements)}: {h.detail}"
        + (f" -> {h.treatment} ({h.effect})" if h.treatment else "")
        for h in record.hazards if h.effect != "information"] + result.warnings
    runs_dir = workspace.root / "runs" / result.run_id
    # Keep the model that actually ran. Without it, input tables for an
    # isolated run described the source model, so one exported run
    # package mixed two different models.
    from raptor.core.fileio.rbds import save_rbds
    save_rbds(extracted, str(runs_dir / "isolated_model.rbds"))
    (runs_dir / "isolation.json").write_text(json.dumps(record.to_dict(), indent=2))
    (runs_dir / "isolation.txt").write_text(record.text())
    summary_path = runs_dir / "summary.json"
    if summary_path.is_file():
        summary = json.loads(summary_path.read_text())
        summary["isolation"] = record.to_dict()
        summary["model_name"] = result.model_name
        summary["model_id"] = model_id
        # staleness is judged against the source model, which is the one
        # the run is drawn on and reported against
        summary["results_hash"] = model_results_hash(handle.rbd)
        summary_path.write_text(json.dumps(summary, indent=2, default=str))
    return result


def isolation_metadata(workspace: Workspace, run_id: str) -> dict | None:
    """The isolation record stored with an isolated run, if any.

    Every reader (the run tools, the table tools, resources) used to open
    ``runs/<id>/summary.json`` itself and re-apply the same identity
    checks. A missing, unreadable or foreign summary simply has no
    metadata rather than raising: callers are reporting an optional
    property of the run, not validating it.
    """
    from raptor.api.run_tables import read_summary

    try:
        summary = read_summary(run_dir(workspace, run_id), run_id)
    except Exception:  # noqa: BLE001 - an unsafe/absent id has no metadata
        return None
    isolation = summary.get("isolation")
    return isolation if isinstance(isolation, dict) else None


# ---------------------------------------------------------------------------
# Public API — reports
# ---------------------------------------------------------------------------

#: The on-disk run-artefact layout. THIS MODULE IS THE WRITER, so it owns
#: the map. It used to be spelled out four times -- here as the writer's
#: inline literals, here again as `_SECTION_FILES` for the reader, a third
#: time inline in `api/run_tables.bundle_from_run`, and a fourth time in
#: `mcp/resources.py` -- and the copies had already drifted (see
#: DERIVED_SECTIONS). Every reader resolves names through
#: :func:`section_path` instead of restating a filename.
SECTION_FILES = {
    "end_of_run": "end_of_run.txt",
    "final_results": "final_results.txt",
    # Which element each Final Results row is about (`report_rows`): the
    # text names elements, and names are not unique.
    "final_results_ids": "final_results_ids.json",
    "availability_plot": "availability_plot.txt",
    "events": "events.txt",
    # Which block, node or event each event-log line is about.
    "events_ids": "events_ids.json",
    # Only when the `sim_details` developer option is on (Raptor 7's `/sd`).
    "sim_details": "simDetails.TXT",
    # Only with the `domain_tree` / `core_file` developer options (Avant-garde F and G).
    "mission_file": "mission_file.txt",
    "cumulative_by_trial": "cumulative_by_trial.txt",
    "cumulative_by_time": "cumulative_by_time.txt",
    "diagnostics_log": "diagnostics.txt",
    "domain_tree": "DomainTree.TXT",
    "core_file": "CoreFile.TXT",
    "capacity": "capacity.txt",
    "cost": "cost.txt",
    # Only when the experiment asked for importance measures (a port
    # extension; Raptor 7 has no such analysis).
    "importance": "importance.txt",
    # The four Files & Reports data files (`raptor.core.engine.data_files`),
    # stored with LF like every other artefact; exported with Raptor 7's CRLF.
    "key_parameters": "key_parameters.txt",
    "failure_times": "failure_times.txt",
    "down_times": "down_times.txt",
    "end_times": "end_times.txt",
}

#: Sections the reader SYNTHESISES rather than opening an artefact.
#: `weak_link` is computed from the run's block statistics, so there is no
#: file for it. It was handled as an inline special case in `get_report`
#: only, which meant `get_report(section="weak_link")` worked over MCP while
#: the `raptor://runs/{run_id}/weak_link` resource 404'd with "no section
#: 'weak_link'" -- the exact "added it to the tool, forgot the resource"
#: shape. Naming the set here is what lets both doors agree.
DERIVED_SECTIONS = frozenset({"weak_link"})

#: Every section name either door accepts, for error messages and docs.
ALL_SECTIONS: tuple[str, ...] = (
    *sorted(SECTION_FILES), *sorted(DERIVED_SECTIONS),
)


def section_path(runs_dir: Path, section: str) -> Path | None:
    """Path of *section*'s artefact within *runs_dir*, or ``None``.

    ``None`` means "there is no file to open" -- either an unknown section
    name or a member of :data:`DERIVED_SECTIONS`. A caller that wants a
    path must handle that rather than silently opening ``runs_dir/None``.
    """
    filename = SECTION_FILES.get(section)
    return None if filename is None else Path(runs_dir) / filename

_RUN_MARKER = re.compile(
    r"(?:Begin_Run_|End_of_Run_|End_Of_Run_|\*\*\*Run_)(\d+)")


def get_report(
    workspace: Workspace,
    run_id: str,
    *,
    section: str = "final_results",
    offset: int = 0,
    limit: int = 100,
    run_number: int | None = None,
) -> dict[str, Any]:
    """Paginated access to stored report text.

    ``section`` is any name in :data:`ALL_SECTIONS` (see the docstring of
    that module attribute for the two kinds).  ``run_number`` slices a
    per-run section when the report carries run markers.
    """
    runs_dir = run_dir(workspace, run_id)
    if not runs_dir.is_dir():
        raise RunNotFoundError(f"Run {run_id!r} not found")

    if section in DERIVED_SECTIONS:
        return _weak_link_section(runs_dir, offset=offset, limit=limit)

    path = section_path(runs_dir, section)
    if path is None:
        raise ValueError(
            f"Unknown section {section!r}; expected one of "
            f"{', '.join(ALL_SECTIONS)}"
        )

    if not path.is_file():
        from raptor.api.workspace import RunArtefactsError
        raise RunArtefactsError(
            f"Report section {section!r} was not recorded for run "
            f"{run_id!r}; re-run with that analysis/recording enabled")

    all_lines = path.read_text().splitlines()
    if not all_lines and section in ("capacity", "availability_plot", "cost"):
        from raptor.api.workspace import RunArtefactsError
        what, analyser = {
            "capacity": ("capacity", "Capacity"),
            "availability_plot": ("availability", "Availability plot"),
            "cost": ("interim cost", "Cost"),
        }[section]
        raise RunArtefactsError(
            f"no {what} samples were recorded for this run; enable "
            f"{analyser} and run again")
    if section == "cost" and not _parse_cost_runs("\n".join(all_lines)):
        from raptor.api.workspace import RunArtefactsError
        raise RunArtefactsError(
            "no interim cost samples were recorded for this run; enable "
            "Cost analysis and use a cost interval shorter than the run "
            "length")
    if run_number is not None:
        if section in ("capacity", "availability_plot", "cost"):
            all_lines = _slice_end_marker(all_lines, run_number)
        elif section == "final_results":
            raise ValueError(
                "final_results is an aggregate report; run_number does not "
                "apply (use end_of_run, events or capacity)")
        else:
            all_lines = _slice_run(all_lines, run_number)

    offset = max(0, int(offset))
    limit = max(1, int(limit))
    page = all_lines[offset: offset + limit]
    next_offset = offset + limit if offset + limit < len(all_lines) else None

    result: dict[str, Any] = {
        "section": section,
        "lines": page,
        "total": len(all_lines),
        "next_offset": next_offset,
    }
    if section == "capacity":
        # Structured view of the sink's change-point rows; `lines` stays
        # raw so format="raw" callers are unaffected.
        result["columns"] = ["time", "flow", "capacity"]
        result["rows"] = _capacity_rows(page)
    return result


def _capacity_rows(lines: list[str]) -> list[dict[str, float]]:
    """Flatten capacity-sink lines into ``{time, flow, capacity}`` rows.

    Run-boundary markers and any header are dropped; only data rows
    survive.  Order is preserved (run by run, then time).
    """
    from raptor.api import series as series_mod

    rows: list[dict[str, float]] = []
    for run in series_mod.parse_capacity_runs("\n".join(lines)):
        for t, flow, capacity in zip(
            run["t"], run["flow"], run["capacity"],
        ):
            rows.append({"time": t, "flow": flow, "capacity": capacity})
    return rows


def _slice_end_marker(lines: list[str], run_number: int) -> list[str]:
    """Slice a sink whose markers are run ENDs (capacity/Ao/cost).

    Treating the marker as a start returned the next run's samples under
    the requested run.
    """
    start = 0
    for i, line in enumerate(lines):
        m = _RUN_MARKER.search(line)
        if not m:
            continue
        if int(m.group(1)) == run_number:
            return lines[start:i + 1]
        start = i + 1
    raise ValueError(f"run_number {run_number} is out of range")


def _slice_run(lines: list[str], run_number: int) -> list[str]:
    """Return the block for one replication, or the whole list if the
    report has no run markers."""
    starts = [i for i, l in enumerate(lines)
              if (m := _RUN_MARKER.search(l)) and int(m.group(1)) == run_number]
    if not starts:
        # Do not return a whole multi-run file under a one-run label.
        raise ValueError(f"run_number {run_number} is out of range")
    start = starts[0]
    end = len(lines)
    for i in range(start + 1, len(lines)):
        if _RUN_MARKER.search(lines[i]):
            end = i
            break
    return lines[start:end]


def _weak_link_section(runs_dir: Path, *, offset: int, limit: int) -> dict[str, Any]:
    """Extract the ``***WEAK_LINK_ANALYSIS***`` block from final results."""
    path = runs_dir / "final_results.txt"
    if not path.is_file():
        raise RunNotFoundError("final_results.txt missing; cannot extract weak link")
    lines = path.read_text().splitlines()
    banner = next((i for i, l in enumerate(lines)
                   if "WEAK_LINK_ANALYSIS" in l), None)
    if banner is None:
        from raptor.api.workspace import RunArtefactsError
        raise RunArtefactsError(
            "weak-link analysis was not recorded for this run; enable "
            "Weak Link and run again")
    end = len(lines)
    for i in range(banner + 1, len(lines)):
        stripped = lines[i].strip()
        if stripped.startswith("***") and "WEAK_LINK_ANALYSIS" not in stripped:
            end = i
            break
    block = lines[banner:end]
    page = block[offset: offset + limit]
    next_offset = offset + limit if offset + limit < len(block) else None
    return {"section": "weak_link", "lines": page, "total": len(block),
            "next_offset": next_offset}


# ---------------------------------------------------------------------------
# Public API — timeseries
# ---------------------------------------------------------------------------

def _need_series(path: Path, key: str) -> None:
    """A plain "not recorded" for a series the run did not keep: a raw
    "[Errno 2] No such file or directory: .../cost.txt" came back."""
    if not path.is_file():
        from raptor.api.run_needs import message
        from raptor.api.workspace import RunArtefactsError
        raise RunArtefactsError(message(f"{key}_plot" if key == "capacity" else key,
                                        subject=f"the {key} series"))


def _parse_cost_runs(text: str) -> list[dict[str, list]]:
    """Interim cost report -> one ``{t, values}`` per run.

    The sink is a sequence of ``SimTime=`` stamps followed by their
    ``Grand_Total`` row, not a numeric table; the old generic parser saw
    block names in column 1 and returned nothing.
    """
    runs: list[dict[str, list]] = []
    current: dict[str, list] = {"t": [], "values": []}
    pending_t: float | None = None
    for line in text.splitlines():
        stripped = line.strip()
        if "End_of_Run_" in stripped:
            if current["t"]:
                runs.append(current)
            current = {"t": [], "values": []}
            pending_t = None
            continue
        if stripped.startswith("SimTime="):
            try:
                pending_t = float(stripped.split("=", 1)[1].strip())
            except (ValueError, IndexError):
                pending_t = None
            continue
        if stripped.startswith("Grand_Total") and pending_t is not None:
            parts = stripped.split()
            try:
                current["t"].append(pending_t)
                current["values"].append(float(parts[1]))
            except (ValueError, IndexError):
                pass
            pending_t = None
    if current["t"]:
        runs.append(current)
    return runs


def _parse_runs_generic(text: str, *, value_col: int = 1) -> list[dict[str, list]]:
    """Parse a run-separated numeric report into one ``{t, values}`` per run.

    A line that is not numeric (a header, banner or blank) starts a new
    run when it follows data.  Used for capacity/cost series whose exact
    column layout is less stable than the Ao plot's.
    """
    runs: list[dict[str, list]] = []
    current: dict[str, list] = {"t": [], "values": []}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) <= value_col:
            if current["t"]:
                runs.append(current)
                current = {"t": [], "values": []}
            continue
        try:
            t = float(parts[0])
            v = float(parts[value_col])
        except ValueError:
            if current["t"]:
                runs.append(current)
                current = {"t": [], "values": []}
            continue
        current["t"].append(t)
        current["values"].append(v)
    if current["t"]:
        runs.append(current)
    return runs


def get_timeseries(
    workspace: Workspace,
    run_id: str,
    *,
    series: str = "availability",
    runs: str = "mean",
    points: int = 100,
) -> dict[str, Any]:
    """Return a decimated time series for the client to plot."""
    from raptor.api import series as series_mod

    runs_dir = run_dir(workspace, run_id)
    if not runs_dir.is_dir():
        raise RunNotFoundError(f"Run {run_id!r} not found")
    from raptor.api.limits import MAX_TIMESERIES_POINTS
    points = max(1, min(int(points), MAX_TIMESERIES_POINTS))

    if series == "availability":
        path = runs_dir / "availability_plot.txt"
        if not path.is_file():
            from raptor.api.workspace import RunArtefactsError
            raise RunArtefactsError(
                "availability plot was not recorded for this run; re-run "
                "with it on: availability_plot=true (MCP simulate), "
                "-r ao-plot (raptor run), or Availability plot ticked in "
                "the model's Recording settings")
        parser = getattr(series_mod, "parse_ao_runs", None)
        if parser is None:
            raise ValueError("availability series parser unavailable")
        per_run = parser(path.read_text())
        label = "Ao"
        envelope_fn = series_mod.mean_envelope
    elif series == "capacity":
        path = runs_dir / "capacity.txt"
        _need_series(path, "capacity")
        raw_runs = series_mod.parse_capacity_runs(path.read_text())
        # `values` stays the flow column; the capacity column is returned
        # alongside it.
        per_run = [
            {"t": r["t"], "values": r["flow"], "capacity": r["capacity"]}
            for r in raw_runs
        ]
        label = "Capacity"
        envelope_fn = series_mod.capacity_envelope
    elif series == "cost":
        path = runs_dir / "cost.txt"
        _need_series(path, "cost")
        per_run = _parse_cost_runs(path.read_text())
        label = "Cost"
        envelope_fn = series_mod.mean_envelope
    else:
        raise ValueError(f"Unknown series {series!r}; use availability/capacity/cost")

    per_run = [s for s in per_run if s.get("t")]
    if not per_run:
        # The run exists and was recorded, it just has no samples for
        # this series: that is a precondition, not a missing run (the
        # generic RunNotFound hint wrongly suggested retention purged it).
        from raptor.api.workspace import RunArtefactsError
        analyser = {"capacity": "Capacity", "cost": "Cost",
                    "availability": "Availability plot"}.get(series, series)
        raise RunArtefactsError(
            f"No {series} samples were recorded for run {run_id!r}; "
            f"enable {analyser} and run again")

    n_runs = len(per_run)
    values: Any
    envelope = None
    capacity_values: Any = None
    if runs == "all":
        # Runs have different change-point grids. Resample every run onto
        # the longest run's grid first, then decimate ONCE with shared
        # indices: `t`, each run's `values` and capacity must stay the
        # same length and refer to the same instants.
        base = max(per_run, key=lambda s: len(s["t"]))
        grid = list(base["t"])
        aligned = {
            f"run_{i + 1}": [series_mod._interp(s["t"], s["values"], x)
                             for x in grid]
            for i, s in enumerate(per_run)
        }
        aligned_cap = None
        if series == "capacity":
            aligned_cap = {
                f"run_{i + 1}": [series_mod._interp(
                    s["t"], s["capacity"], x) for x in grid]
                for i, s in enumerate(per_run)
            }
        keep = series_mod.decimate_indices(
            grid, aligned["run_1"], points)
        t = [grid[i] for i in keep]
        values = {k: [v[i] for i in keep] for k, v in aligned.items()}
        if aligned_cap is not None:
            capacity_values = {
                k: [v[i] for i in keep] for k, v in aligned_cap.items()}
        decimated_from = len(grid)
    elif runs in ("mean", ""):
        env = envelope_fn(per_run)
        t = env["t"]
        values = env["mean"]
        envelope = {"min": env["min"], "max": env["max"]}
        # Capacity's envelope is the union of every run's change-points;
        # the other series count the first run's raw samples.
        decimated_from = len(t) if series == "capacity" \
            else len(per_run[0]["t"])
        if series == "capacity":
            capacity_values = envelope_fn(
                _series_view(per_run, "capacity"))["mean"]
    else:
        try:
            idx = int(runs)
        except ValueError:
            raise ValueError(f"runs must be 'mean', 'all' or a run number, got {runs!r}") from None
        if not (1 <= idx <= n_runs):
            raise ValueError(f"run {idx} out of range (1..{n_runs})")
        picked = per_run[idx - 1]
        decimated = series_mod.decimate(picked, points)
        t = decimated["t"]
        values = decimated["values"]
        decimated_from = len(picked["t"])
        if series == "capacity":
            capacity_values = series_mod.decimate(
                {"t": picked["t"], "values": picked["capacity"]}, points,
            )["values"]

    # Cap the returned samples, keeping flow, capacity and the envelope
    # aligned.
    if runs != "all" and len(t) > points:
        keep = series_mod.decimate_indices(t, values, points)
        t = [t[i] for i in keep]
        values = [values[i] for i in keep]
        if capacity_values is not None:
            capacity_values = [capacity_values[i] for i in keep]
        if envelope is not None:
            envelope = {
                "min": [envelope["min"][i] for i in keep],
                "max": [envelope["max"][i] for i in keep],
            }

    preview = list(zip(t[:15], values[:15])) if runs != "all" else []
    if preview:
        from raptor.api.markdown import markdown_table
        markdown = markdown_table(["t", label], [list(p) for p in preview])
    else:
        markdown = f"{n_runs} run(s) included; {len(t)} sample(s)."

    result = {
        "t": t,
        "values": values,
        "series": series,
        "runs_included": n_runs,
        "decimated_from": decimated_from,
        "envelope": envelope,
        "markdown": markdown,
    }
    if capacity_values is not None:
        result["capacity"], unlimited = _without_no_limit(
            capacity_values, n_runs if runs in ("mean", "") else 1)
        if unlimited:
            result["capacity_note"] = (
                "null capacity: nothing limits the flow then (Raptor records "
                "999,999,999 for 'no limit'"
                + (", and a mean over runs that includes it means nothing"
                   if runs in ("mean", "") and n_runs > 1 else "") + ").")
    return result


#: Raptor's capacity for "no limit".
_NO_LIMIT = 999_999_999.0


def _without_no_limit(values: Any, runs_averaged: int) -> tuple[Any, bool]:
    """`values` (a list, or {run: list}) with every point that holds
    Raptor's "no limit" capacity -- or, in a mean over `runs_averaged` runs,
    any share of it -- set to None; and whether there was one."""
    floor = _NO_LIMIT * 0.999 / max(1, runs_averaged)
    found = False

    def clean(series: list) -> list:
        nonlocal found
        out: list[Any] = []
        for value in series:
            if isinstance(value, (int, float)) and value >= floor:
                found = True
                out.append(None)
            else:
                out.append(value)
        return out
    if isinstance(values, dict):
        return {key: clean(list(series)) for key, series in values.items()}, found
    return clean(list(values)), found


def _series_view(runs: list[dict], key: str) -> list[dict]:
    """Copy *runs* with ``values`` taken from *key* (for a second column)."""
    return [
        {"t": r["t"], "values": r.get(key, r["values"])}
        for r in runs
    ]


def streams_note(summary: dict) -> str:
    """One line saying which random streams a run used and how to get the
    same numbers again.

    A run on one core and a run on several give different (equally valid)
    numbers, and the GUI, CLI and MCP do not all default to the same, so a
    result that does not say which it was cannot be reproduced."""
    seed = int(summary.get("seed") or 0)
    salt = f" --seed {seed}" if seed else ""
    mcp_salt = f", seed={seed}" if seed else ""
    gui_salt = f", Seed ▸ Number {seed}" if seed else ""
    if summary.get("streams") == "parallel":
        return ("Random streams: parallel (any 2 or more cores give these "
                f"numbers; repeat with `raptor run -j 2{salt}`, MCP "
                f"workers=2{mcp_salt}, or Cores 2+{gui_salt} in the GUI).")
    return ("Random streams: sequential, as Raptor 7 draws them (repeat with "
            f"`raptor run -j 1{salt}`, MCP workers=1{mcp_salt}, or Cores "
            f"1{gui_salt} in the GUI).")


def _yearly_interval(rbd: Any) -> float:
    """The sampling interval that gives exact yearly costs, or ValueError
    when this model cannot have them."""
    from raptor.api.insight.cash_flow import interval
    from raptor.api.insight.periods import year_length
    from raptor.core import run_experiment as _rx
    units = str(model_units(rbd))
    year = year_length(units)
    if year is None:
        raise ValueError("yearly costs need a model that counts time; this "
                         f"model counts {units or 'something else'}")
    if "cost" not in _rx.normalise(getattr(rbd, "experiment", None) or {})["analyses"]:
        raise ValueError("yearly costs need cost analysis, which is off in "
                         "this model")
    return interval(year, _summary_start_stats(rbd))


def _summary_start_stats(rbd: Any) -> float:
    """The model's statistics start time (0 when it has none)."""
    from raptor.core import run_experiment as _rx
    try:
        return float(_rx.normalise(getattr(rbd, "experiment", None) or {})
                     .get("start_stats") or 0.0)
    except (TypeError, ValueError):
        return 0.0
