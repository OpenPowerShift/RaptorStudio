"""Rebuild a stored run's result tables (see :mod:`raptor.api.tables`).

A completed run keeps its report texts and per-run figures on disk in the
workspace; this reads them back into a :class:`ResultsBundle`, so the MCP
tools can export or read the same tables the GUI does.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from raptor.api.run import RunNotFoundError, run_dir, section_path
from raptor.api.tables import ResultsBundle
from raptor.api.workspace import Workspace

_BEGIN_RUN = re.compile(r"Begin_Run_(\d+)")


def _read_lines(path: Path | None) -> list[str]:
    """Lines of *path*, or none if it is absent or unknown.

    *path* is ``None`` for a section name the layout does not
    declare -- possible now that the names come from `api.run`
    rather than from literals in this file.
    """
    if path is None or not path.is_file():
        return []
    return path.read_text().splitlines()


def _file_lines(path: Path | None) -> Any:
    """The lines of *path* left in the file (see `tables.LineRows`)."""
    if path is None or not path.is_file():
        return []
    from raptor.core.fileio.rbdz import ArchivedLines
    return ArchivedLines(path)


def _split_events(lines: list[str]) -> list[list[str]]:
    """The stored event log is every run's lines back to back; split it at
    the run markers (one list if there are none)."""
    runs: list[list[str]] = []
    for line in lines:
        if _BEGIN_RUN.search(line) or not runs:
            runs.append([])
        runs[-1].append(line)
    return runs


def read_summary(runs_dir: Path, run_id: str, *, model_id: str | None = None,
                 required: bool = False) -> dict:
    """The run's ``summary.json``, validated, or ``{}`` when absent.

    One reader for every door (tables, metrics, report isolation): they
    each opened the file and re-applied the same identity checks, and
    their messages had drifted. A summary naming another run, or another
    model than the caller's handle, is corrupt metadata -- not an empty
    result.
    """
    from raptor.api.workspace import RunArtefactsError

    path = Path(runs_dir) / "summary.json"
    if not path.is_file():
        if required:
            raise RunNotFoundError(f"run {run_id!r} not found")
        return {}
    try:
        summary = json.loads(path.read_text())
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RunArtefactsError(
            f"run {run_id!r} has a corrupt summary; re-run it") from exc
    if not isinstance(summary, dict):
        raise RunArtefactsError(
            f"run {run_id!r} has a corrupt summary; re-run it")
    if summary.get("run_id") not in (None, run_id):
        raise RunArtefactsError(
            f"run {run_id!r} has a summary for another run; re-run it")
    if model_id is not None and summary.get("model_id") != model_id:
        raise ValueError(
            f"run {run_id!r} belongs to model "
            f"{summary.get('model_id')!r}, not {model_id!r}")
    return summary


def read_per_run(runs_dir: Path, run_id: str) -> list[dict] | None:
    """The run's ``per_run.json`` rows, or None when the file is absent."""
    from raptor.api.workspace import RunArtefactsError

    path = Path(runs_dir) / "per_run.json"
    if not path.is_file():
        return None
    try:
        rows = json.loads(path.read_text())
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RunArtefactsError(
            f"run {run_id!r} has corrupt per-run data; re-run it") from exc
    if not isinstance(rows, list) or not all(
            isinstance(row, dict) for row in rows):
        raise RunArtefactsError(
            f"run {run_id!r} has corrupt per-run data; re-run it")
    return rows


def _tagged(runs_dir: Path, lines: list[str],
            section: str = "final_results_ids") -> list[str]:
    """`lines` (Final Results, or the event log) with their saved element
    tags put back. An older run without the tag file keeps plain lines."""
    path = section_path(runs_dir, section)
    if path is None or not path.is_file():
        return lines
    from raptor.core.engine.report_rows import apply_tags
    try:
        tags = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return lines
    return apply_tags(lines, tags if isinstance(tags, list) else [])


def bundle_from_run(workspace: Workspace, run_id: str,
                    model_id: str | None = None) -> ResultsBundle:
    """The stored run `run_id` as a results bundle. Raises
    :class:`~raptor.api.run.RunNotFoundError` for an unknown run.

    When `model_id` is given, a run belonging to another model is
    refused: result tables were otherwise readable through any model
    handle, and the output carried no model/run identity to reveal it.
    """
    runs_dir = run_dir(workspace, run_id)
    if not runs_dir.is_dir():
        raise RunNotFoundError(f"Run {run_id!r} not found")
    from raptor.api.workspace import RunArtefactsError
    summary = read_summary(runs_dir, run_id, model_id=model_id)
    per_run = read_per_run(runs_dir, run_id) or []
    try:
        num_runs = int(summary.get("num_runs", len(per_run)) or 0)
    except (TypeError, ValueError) as exc:
        raise RunArtefactsError(
            f"Run {run_id!r} has invalid run metadata; re-run it") from exc
    if num_runs < 0:
        raise RunArtefactsError(
            f"Run {run_id!r} has invalid run metadata; re-run it")
    from raptor.api.fixed_costs import fixed_costs_of
    from raptor.api.insight.cost_series import stored_runs
    attribution = None
    attr_path = runs_dir / "attribution.json"
    if attr_path.is_file():
        try:
            attribution = json.loads(attr_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            attribution = None
    # Filenames come from `api.run` (the writer), not from literals restated
    # here. The `_read_lines(None)` guard covers a run whose artefact is
    # absent -- an incomplete or older run directory.
    return ResultsBundle(
        model_name=str(summary.get("model_name", "")),
        num_runs=num_runs,
        units=str(summary.get("units", "")),
        final_lines=_tagged(runs_dir, _read_lines(
            section_path(runs_dir, "final_results"))),
        end_of_run_lines=_read_lines(section_path(runs_dir, "end_of_run")),
        per_run=per_run,
        capacity_lines=_read_lines(section_path(runs_dir, "capacity")),
        cost_lines=_file_lines(section_path(runs_dir, "cost")),
        fixed_costs=fixed_costs_of(run_model(workspace, run_id)),
        cost_runs=stored_runs(workspace, run_id) or (),
        start_stats=float(summary.get("start_stats") or 0.0),
        event_logs=_split_events(
            _tagged(runs_dir, _read_lines(section_path(runs_dir, "events")),
                    "events_ids")),
        attribution=attribution,
        periods=_periods(workspace, run_id, attribution),
    )


def _periods(workspace: Workspace, run_id: str,
             attribution: dict | None) -> dict | None:
    """The yearly results for the export, when the run kept its outage
    record and the model counts in hours (a year needs a known unit)."""
    if not attribution or not str(attribution.get("units") or "").lower().startswith("hour"):
        return None
    from raptor.api.insight import drivers
    try:
        return drivers.periods(workspace, run_id, rows=True)
    except (drivers.NoAttribution, ValueError, OSError):
        return None


def partial_note(summary: dict) -> str | None:
    """A sentence for a stored run that was cut short (`summary.json`'s
    `truncated`), or None for a complete one."""
    why = summary.get("truncated")
    if not why:
        return None
    return (f"Partial run: it was stopped ({why}) after "
            f"{summary.get('num_runs')} of {summary.get('requested_runs')} "
            "requested replications. The numbers are from those alone.")


def run_units(workspace: Any, run_id: str) -> str:
    """The time unit of a stored run ("hours", "minutes"), or "" when the
    run does not say. Raises RunNotFoundError for a run that does not
    exist: a chart of one drew an empty "No runs." figure."""
    from raptor.api.run import RunNotFoundError, run_dir
    folder = run_dir(workspace, run_id)
    if not folder.is_dir():
        raise RunNotFoundError(f"Run {run_id!r} not found")
    return str(read_summary(folder, run_id).get("units") or "")


def run_model(workspace: Any, run_id: str) -> Any:
    """The open model a stored run was made from, or None when it is no
    longer open in the workspace (or the run names none)."""
    from raptor.api.run import run_dir
    try:
        model_id = read_summary(run_dir(workspace, run_id), run_id).get("model_id")
        return workspace.get(str(model_id)).rbd if model_id else None
    except Exception:  # noqa: BLE001 - a closed model just is not there
        return None


def yearly_cost_inputs(workspace: Any, run_id: str) -> dict[str, Any]:
    """What the chart `cost-yearly` needs beside the cost runs: where the
    statistics start and the model's fixed yearly costs."""
    from raptor.api.fixed_costs import fixed_costs_of
    from raptor.api.run import run_dir
    summary = read_summary(run_dir(workspace, run_id), run_id)
    return {"stats_start": float(summary.get("start_stats") or 0.0),
            "fixed_costs": fixed_costs_of(run_model(workspace, run_id))}


def run_targets(workspace: Any, run_id: str) -> dict[str, float]:
    """The result targets saved in the model a stored run was made from.

    `{"availability": 0.995, "capacity": 0.98}` (either may be missing), or
    `{}` when the model is no longer open in the workspace or has none.
    Targets are left out of the model hash, so a target set after the run
    still belongs to it.  The MCP tools and the command line fall back to
    these when the caller names no target, as the Charts tab does.
    """
    from raptor.core.fileio.rbds import clean_targets
    rbd = run_model(workspace, run_id)
    return clean_targets(getattr(rbd, "targets", None)) if rbd is not None else {}


def run_label(workspace: Any, run_id: str) -> str:
    """A stored run as a reader names it: its model's name with the run id
    in brackets ("UT_Water (r_9786164f)"), or the bare id when the summary
    has no name."""
    from raptor.api.run import run_dir
    try:
        name = str(read_summary(run_dir(workspace, run_id), run_id)
                   .get("model_name") or "")
    except Exception:  # noqa: BLE001 - a label falls back to the id
        name = ""
    return f"{name} ({run_id})" if name else run_id


def resolve_targets(workspace: Any, run_id: str, target: float | None = None,
                    capacity_target: float | None = None
                    ) -> tuple[float | None, float | None]:
    """The availability and capacity targets for one stored run: each the
    explicit argument when given, else the target saved in the run's model
    (`run_targets`; none once the model is closed).

    The one rule every consumer uses: the charts (MCP, command line), the
    Story and the exported report applied three different rules (S5)."""
    if target is None or capacity_target is None:
        saved = run_targets(workspace, run_id)
        if target is None:
            target = saved.get("availability")
        if capacity_target is None:
            capacity_target = saved.get("capacity")
    return target, capacity_target


def run_currency(workspace: Any, run_id: str) -> str:
    """The currency of the model a stored run was made from ("$" when the
    model is closed or names none).  Like the targets it is left out of the
    model hash, so it can be changed after a run."""
    from raptor.core.fileio.rbds import clean_currency
    return clean_currency(getattr(run_model(workspace, run_id), "currency", None))
