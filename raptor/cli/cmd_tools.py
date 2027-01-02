"""Analysis commands: sweep, compare, diff, estimate, report, tables, render, spf, fev."""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path
from typing import Any

from raptor.cli import exitcodes as X
from raptor.cli.common import (
    add_run_options, eprint, emit_json, open_model, parse_duration,
    job_count, positive_int, refuse_precision, require_runnable,
    resolve_metrics, save_model_back, seed_arg, staged_output, warn_cut_short,
    workspace_for, write_bytes, write_text,
)
from raptor.cli.exitcodes import CliError
from raptor.cli.runopts import apply_run_options

SWEEP_SCHEMA = "raptor-sweep/1"
COMPARE_SCHEMA = "raptor-compare/1"
ESTIMATE_SCHEMA = "raptor-estimate/1"
SPF_SCHEMA = "raptor-spf/1"
FEV_SCHEMA = "raptor-fev/1"


def add_parser(sub: Any) -> None:
    s = sub.add_parser(
        "sweep", help="run a parameter sweep",
        description="Run MODEL once per combination of the --vary values "
                    "(a cartesian product), on copies, and tabulate the "
                    "metrics.")
    s.add_argument("model", metavar="MODEL")
    s.add_argument("--vary", action="append", required=True, metavar="SPEC",
                   help="PATH=START:STOP:STEP or PATH=v1,v2,...; repeat for "
                        "a grid")
    s.add_argument("--metric", action="append", metavar="NAME",
                   help="metric(s) to tabulate (default Availability); "
                        "repeatable")
    s.add_argument("-f", "--format", choices=("text", "json", "csv"),
                   default="text")
    add_run_options(s)
    s.set_defaults(func=sweep_command)

    c = sub.add_parser(
        "compare", help="run two or more models and compare the results",
        description="Run each MODEL with the same options and compare "
                    "metric by metric.")
    c.add_argument("models", nargs="+", metavar="MODEL")
    c.add_argument("--metric", action="append", metavar="NAME",
                   help="compare this metric (repeatable; default Availability)")
    c.add_argument("--by-hierarchy", action="store_true",
                   help="also compare each top-level hierarchy's share of "
                        "downtime (runs attribution, so it is slower)")
    c.add_argument("-f", "--format", choices=("text", "json", "csv"),
                   default="text")
    add_run_options(c)
    c.set_defaults(func=compare_command)

    df = sub.add_parser(
        "diff", help="show what is different between two models",
        description="Compare two model files (.rbd, .rbds or .rbdz, in "
                    "any combination) and list the differences: elements "
                    "added, removed, renamed or changed, connections, "
                    "hierarchy moves, system settings, expressions, spare pools, "
                    "tags, targets and the rest. Nothing is run; this compares the models, "
                    "not their results (see raptor compare). Elements are "
                    "matched by name, then by id.")
    df.add_argument("a", metavar="A", help="the reference model")
    df.add_argument("b", metavar="B", help="the model to compare with it")
    df.add_argument("-f", "--format", choices=("text", "json", "md", "csv"),
                    default="text")
    df.add_argument("--ignore", default="layout,derived", metavar="CATS",
                    help="comma-separated categories to leave out "
                         "(default layout,derived; categories: "
                         "layout, derived, identity, failure, repair, "
                         "streams, sparing, maintenance, logistics, "
                         "dependency, cost, phasing, capacity, structure, "
                         "system, project, other)")
    df.add_argument("--all", action="store_true", dest="show_all",
                    help="ignore nothing (same as --ignore '')")
    df.add_argument("--match", choices=("auto", "name", "id"), default="auto",
                    help="how elements are paired: name then id (auto), name "
                         "only, or id only (default auto)")
    df.add_argument("--only", metavar="GROUPS",
                    help="print only these comma-separated groups: elements, "
                         "links, structure, system, expressions, spare_pools, "
                         "resources, triggers, phases, project")
    df.add_argument("--exit-code", action="store_true", dest="exit_code",
                    help="exit 1 when the models differ and 0 when they do "
                         "not (like git diff --exit-code)")
    df.set_defaults(func=diff_command)

    e = sub.add_parser(
        "estimate", help="estimate run time before running",
        description="Time a short pilot and predict the wall-clock time for "
                    "N runs.")
    e.add_argument("model", metavar="MODEL")
    e.add_argument("-n", "--runs", type=positive_int, metavar="N",
                   help="how many runs to estimate the time for (default: "
                        "the model's)")
    e.add_argument("-t", "--length", type=float, metavar="T",
                   help="run length (default: the model's own)")
    e.add_argument("--events", action="store_true",
                   help="include the event log in the pilot, as "
                        "'raptor run -r events' will")
    e.add_argument("-f", "--format", choices=("text", "json"), default="text")
    e.set_defaults(func=estimate_command)

    rp = sub.add_parser(
        "report", help="print a stored run's report",
        description="Print a report of an earlier run kept with 'raptor run "
                    "--workspace DIR' (the run id is in the JSON output and "
                    "on stderr).")
    rp.add_argument("run_id", metavar="RUN-ID")
    rp.add_argument("--workspace", required=True, metavar="DIR",
                    help="the workspace the run was kept in (raptor run --workspace)")
    rp.add_argument("-r", "--report", default="final",
                    metavar="NAME", help="final, end-of-run, events, ao-plot, "
                                         "capacity-plot, interim-cost "
                                         "(default final)")
    rp.add_argument("-f", "--format", choices=("text", "json"),
                    default="text")
    rp.set_defaults(func=report_command)

    r = sub.add_parser(
        "tables", help="export input and result tables",
        description="Write the model's input tables (and, with --run, the "
                    "result tables of a fresh run) as CSV, text or a "
                    "spreadsheet.")
    r.add_argument("model", metavar="MODEL")
    r.add_argument("--run", action="store_true",
                   help="run the model first and include result tables")
    r.add_argument("--drivers", action="store_true",
                   help="with --run: also work out what caused each outage and "
                        "who lost the capacity, adding the downtime-driver, "
                        "lost-capacity and year-by-year tables (needs the "
                        "model's event log recording)")
    r.add_argument("--capacity-rule", default="proportional",
                   choices=("proportional", "marginal", "first_failed"),
                   help="with --drivers: how lost flow is shared among the "
                        "elements down at once (default proportional, which "
                        "sums to the engine's own lost flow)")
    r.add_argument("--yearly-costs", action="store_true",
                   help="with --run: also record the cost of each year, adding "
                        "the yearly cost tables (a cash flow, for a net "
                        "present value; needs cost analysis)")
    r.add_argument("--table", action="append", metavar="KEY",
                   help="a table key (see --list); repeatable")
    r.add_argument("--include", metavar="LIST",
                   help="the tables of a report's sections, comma separated: "
                        "a use case (study, decision, data, describe, record) "
                        "or sections (basis, results, inputs, "
                        "element_results, per_run, event_log, raw)")
    r.add_argument("--list", action="store_true", dest="list_tables",
                   help="list the available tables and exit")
    r.add_argument("--format", action="append",
                   choices=("csv", "txt", "report", "xlsx", "ods"),
                   dest="fmts",
                   help="output format(s); default csv")
    r.add_argument("-o", "--output", metavar="DIR",
                   help="folder (default ./Tables beside the model)")
    r.add_argument("--find", metavar="TEXT",
                   help="with --column/--replace: change matching cells "
                        "instead of exporting")
    r.add_argument("--replace", metavar="TEXT", default="",
                   help="replacement text for --find")
    r.add_argument("--column", metavar="COLUMN",
                   help="file column name or index for --find")
    r.add_argument("--whole", action="store_true",
                   help="match the whole cell, not a substring")
    r.add_argument("--case-sensitive", action="store_true",
                   help="match case (default insensitive)")
    r.add_argument("--in-place", action="store_true",
                   help="write replacements back to MODEL")
    add_run_options(r)
    r.set_defaults(func=tables_command)

    d = sub.add_parser(
        "render", help="draw the diagram to PNG or SVG",
        description="Render the diagram of MODEL to a PNG file (needs Qt) "
                    "or, when FILE ends in .svg, to a plain SVG drawing "
                    "(no Qt needed).")
    d.add_argument("model", metavar="MODEL")
    d.add_argument("-o", "--output", required=True, metavar="FILE.png|FILE.svg",
                   help="the image to write; the extension picks the format")
    d.add_argument("--level", type=int, default=0,
                   help="hierarchy id to draw (0 = top level)")
    d.add_argument("--highlight", action="append", default=[],
                   metavar="SELECTOR",
                   help="draw this element highlighted: a name, an id or Kind:id (repeatable)")
    d.add_argument("--zoom-to", action="append", default=[],
                   metavar="SELECTOR",
                   help="frame a close-up on these elements of the drawn level (repeatable)")
    d.add_argument("--theme", choices=("light", "dark"), default="light",
                   help="colours (default light)")
    d.add_argument("--max-px", type=int, default=1600,
                   help="longest side of a PNG in pixels (default 1600)")
    d.add_argument("--no-annotations", action="store_true",
                   help="leave out text boxes and other annotations")
    d.add_argument("--layer", choices=("downtime-share", "lost-capacity", "advisor"),
                   help="SVG only: run the model with attribution and draw "
                        "each element's share of downtime (or of lost flow) "
                        "on the diagram, as the application's Show on "
                        "canvas layers do; 'advisor' marks what `raptor "
                        "advise` finds, without a run unless -n is given")
    d.add_argument("-n", "--trials", type=int, metavar="N",
                   help="with --layer: runs to simulate (default: the model's own); "
                        "with --layer advisor, also run and add the run's findings")
    d.add_argument("-j", "--jobs", type=job_count, default=1, metavar="N",
                   help="with --layer: cores to run on")
    d.add_argument("--seed", type=seed_arg, metavar="N|new",
                   help="with --layer: salt every random stream, as raptor "
                        "explain --seed, so the layer matches its numbers")
    d.add_argument("--capacity-rule", default="proportional",
                   choices=("proportional", "marginal", "first_failed"),
                   help="with --layer lost-capacity: how lost flow is shared "
                        "among the elements down at once (default proportional)")
    d.set_defaults(func=render_command)

    sp = sub.add_parser(
        "spf", help="write the Single Point Failure file",
        description="List the elements whose failure alone takes the "
                    "system down.")
    sp.add_argument("model", metavar="MODEL")
    sp.add_argument("-o", "--output", metavar="FILE",
                    help="write the legacy-format text file to FILE")
    sp.add_argument("-f", "--format", choices=("text", "json"),
                    default="text")
    sp.add_argument("--criticality", action="store_true", default=None,
                    help="add the criticality column to the file (a "
                         "developer option)")
    sp.set_defaults(func=spf_command)

    ex = sub.add_parser(
        "extract", help="save one hierarchy as a standalone model",
        description="Build a standalone model from one hierarchy (its In node "
                    "becomes Start, its Out node End) and save it, or list "
                    "what crosses its boundary. The saved .rbd is an ordinary "
                    "model file.")
    ex.add_argument("model", metavar="MODEL")
    ex.add_argument("--hierarchy", required=True, metavar="NAME|ID",
                    help="the hierarchy to save on its own")
    ex.add_argument("-o", "--output", metavar="FILE",
                    help="write the extract here (.rbd or .rbds)")
    ex.add_argument("--report-hazards", action="store_true",
                    help="list what crosses the boundary and the treatment "
                         "each would get; write nothing")
    ex.add_argument("-f", "--format", choices=("text", "json"), default="text")
    from raptor.cli.cmd_run import add_isolation_options
    add_isolation_options(ex, hierarchy=False)
    ex.set_defaults(func=extract_command)

    fv = sub.add_parser(
        "fev", help="Failure Effects View: fail things, read the effects",
        description="Fail things and read the effects (Failure Effects View).\n"
                    "Start from the all-operating state (phase 1 of a phased "
                    "model), apply the actions, and print the Failure Effects "
                    "text. Nothing is simulated and no random number is "
                    "drawn. Actions run in this order: --phase, --fail, "
                    "--repair, --cycle; use --script for any other order "
                    "(see the script actions in raptor-fev(1)).")
    fv.add_argument("model", metavar="MODEL")
    fv.add_argument("--phase", type=int, metavar="N",
                    help="go to phase N first (phased models)")
    fv.add_argument("--fail", action="append", default=[], metavar="SEL",
                    help="fail a block or event (repeatable)")
    fv.add_argument("--repair", action="append", default=[], metavar="SEL",
                    help="repair a failed block or event, also a block that a "
                         "dependency forced down (repeatable)")
    fv.add_argument("--cycle", action="append", default=[], metavar="SEL",
                    help="click an element, as the mouse does: cycles a "
                         "hatched (induced) block (repeatable)")
    fv.add_argument("--script", metavar="FILE",
                    help="read actions from FILE, one per line (- for stdin); "
                         "each `write` line records the text at that point")
    fv.add_argument("--log", metavar="FILE",
                    help="write the legacy-format Failure Effects log (CRLF, "
                         "the file Write To Failure Effects Log appends to)")
    fv.add_argument("-f", "--format", choices=("text", "json"), default="text")
    fv.add_argument("--criticality", action="store_true", default=None,
                    help="add the Criticality line (a developer "
                         "option)")
    fv.add_argument("--capacity", action="store_true",
                    help="also show the flow delivered, and the flow and "
                         "capacity of each capacity node (models with "
                         "capacity analysis)")
    fv.set_defaults(func=fev_command)

    st = sub.add_parser(
        "step", help="step through a run, printing what each step changed",
        description="Run one replication (--run, default the first) one state change at a time (the window's Step button) and print, for "
                    "every stop, the time, the system state, the event-log lines written and the blocks whose "
                    "status changed. Stops after --events stops, at the first stop at or past --until, when the "
                    "--break block changes status, or at the end of the run (the last record has done=true).")
    st.add_argument("model", metavar="MODEL")
    st.add_argument("--run", type=int, default=1, metavar="N",
                    help="step run N (default 1); runs 1 to N-1 are jumped over, as the window's Jump does")
    st.add_argument("--until", type=float, metavar="T", help="stop at the first stop at or past time T")
    st.add_argument("--events", type=int, metavar="N", help="stop after N stops")
    st.add_argument("--break", dest="break_on", metavar="SEL_OR_EXPR",
                    help="stop when this block (name or number) changes status, "
                         "or evaluate a debugger condition expression after each "
                         "entry, e.g. 'entered(block(\"Pump_A\"), \"Repairing\")'")
    st.add_argument("--seed", type=seed_arg, metavar="N|new",
                    help="salt every random stream, as raptor run --seed on one core "
                         "(default: the model's saved seed, else Raptor's fixed table)")
    st.add_argument("--fine", action="store_true",
                    help="advance one calendar entry per stop instead of one state change")
    st.add_argument("-f", "--format", choices=("ndjson", "text"), default="ndjson")
    st.set_defaults(func=step_command)


# ---------------------------------------------------------------------------

def _progress(label: str):
    if not sys.stderr.isatty():
        return None

    def cb(i: int, n: int, what: str) -> None:
        sys.stderr.write(f"\r{label} {i}/{n} {what[:40]:<40}")
        sys.stderr.flush()
        if i == n:
            sys.stderr.write("\n")
    return cb


def _metric_names(args: Any) -> list[str]:
    return args.metric or ["Availability"]


def _known_metrics(metrics: list[str], entries: list[dict]) -> list[str]:
    """`--metric` names checked as `raptor run --metrics` checks them,
    against every run that finished (nothing to check when none did)."""
    have = dict.fromkeys(name for e in entries for name in e.get("summary", {}))
    return resolve_metrics(metrics, have, "--metric") or [] if have else metrics


def _value(entry: dict, metric: str) -> float | None:
    s = entry.get("summary", {}).get(metric)
    return None if s is None else s.get("mean")


def _table_text(header: list[str], rows: list[list[str]]) -> str:
    w = [max(len(header[i]), *(len(r[i]) for r in rows)) if rows
         else len(header[i]) for i in range(len(header))]
    line = lambda r: "  ".join(c.ljust(w[i]) for i, c in enumerate(r))  # noqa: E731
    return "\n".join([line(header), *(line(r) for r in rows)])


def _fmt(v: float | None) -> str:
    return "N/A" if v is None else f"{v:.6g}"


def sweep_command(args: Any) -> int:
    from raptor.api import batch, paths
    try:
        varies = [batch.expand_vary(v) for v in args.vary]
    except paths.PathError as exc:
        raise CliError(str(exc), X.USAGE) from exc
    refuse_precision(args, "sweep")
    combos = batch.grid(varies)
    metrics = _metric_names(args)
    with workspace_for() as ws:
        mid = open_model(ws, args.model)
        applied = apply_run_options(ws, mid, args)
        require_runnable(ws, mid)
        variants = [{"label": " ".join(c), "assignments": c} for c in combos]
        res = batch.run_variants(
            ws, mid, variants, num_runs=None, workers=args.jobs,
            timeout_s=parse_duration(args.timeout), seed=args.seed,
            progress=_progress("sweep"), validated=True)
    metrics = _known_metrics(metrics, res)
    names = [p for p, _ in varies]
    rows: list[dict[str, Any]] = []
    for combo, r in zip(combos, res):
        vals = [c.split("=", 1)[1] for c in combo]
        rows.append({"values": dict(zip(names, vals)),
                     "metrics": {m: _value(r, m) for m in metrics},
                     "run_id": r.get("run_id"), "error": r.get("error"),
                     "num_runs": r.get("num_runs"),
                     "partial": bool(r.get("truncated") or r.get("skipped"))})
    if args.format == "json":
        emit_json({"schema": SWEEP_SCHEMA, "model": args.model,
                   "vary": names, "metrics": metrics, "rows": rows,
                   "options": applied}, None)
    else:
        header = names + metrics
        body: list[list[str]] = [[str(r["values"][n]) for n in names] +
                [(_fmt(r["metrics"][m]) if not r["error"] else "ERROR")
                 for m in metrics] for r in rows]
        if args.format == "csv":
            # the trials behind each row: a point --timeout cut short is
            # otherwise the same as a finished one
            print(",".join([*header, "trials"]))
            for b, r in zip(body, rows, strict=True):
                print(",".join([*b, str(r["num_runs"] or 0)]))
        else:
            for b, r in zip(body, rows, strict=True):
                if r["partial"] and not r["error"]:
                    b[-1] += f"  (partial: {r['num_runs']} trials)"
            print(_table_text(header, body))
    _report_sweep_errors(rows)
    note = _no_effect_note(names, metrics, rows)
    if note:
        eprint(note)
    partial = warn_cut_short(res, args.timeout)
    if any(r.get("error") and not r.get("skipped") for r in res):
        return X.INVALID
    return X.TIMEOUT if partial else X.OK


def _report_sweep_errors(rows: list[dict[str, Any]]) -> None:
    """One line per distinct error, not one per value: a mistyped field
    fails every value the same way."""
    by_error: dict[str, list[dict]] = {}
    for r in rows:
        if r["error"]:
            by_error.setdefault(str(r["error"]), []).append(r["values"])
    for error, where in by_error.items():
        if len(where) == len(rows) and len(rows) > 1:
            eprint(f"error in every row: {error}")
        elif len(where) == 1:
            eprint(f"error in {where[0]}: {error}")
        else:
            eprint(f"error in {len(where)} rows (first: {where[0]}): {error}")


def _no_effect_note(names: list[str], metrics: list[str],
                    rows: list[dict[str, Any]]) -> str | None:
    """Say so when a sweep changed nothing: every row has the same metrics.

    With the default fixed seed that means the swept field never reached the
    simulation (a parameter of a distribution the element does not use, for
    instance), which otherwise reads as "this setting does not matter"."""
    good = [r for r in rows if not r["error"]]
    if len(good) < 2 or len({str(r["values"]) for r in good}) < 2:
        return None
    first = good[0]["metrics"]
    if any(r["metrics"] != first for r in good[1:]):
        return None
    return (f"note: every row has the same results, so {', '.join(names)} "
            f"had no effect on this model. Check that the element uses the "
            f"field (raptor get shows its distributions): a parameter of a "
            f"distribution that is set to None, or an index past the "
            f"distribution's parameters, changes nothing.")


def compare_command(args: Any) -> int:  # noqa: PLR0912
    if len(args.models) < 2:
        raise CliError("compare needs at least two models", X.USAGE)
    from raptor.api import batch
    refuse_precision(args, "compare")
    metrics = _metric_names(args)
    entries: list[dict[str, Any]] = []
    hierarchy_rows: list[dict[str, Any]] = []
    with workspace_for() as ws:
        for path in args.models:
            mid = open_model(ws, path)
            apply_run_options(ws, mid, args)
            require_runnable(ws, mid)
            r = batch.run_variants(
                ws, mid, [{"label": path, "assignments": []}],
                workers=args.jobs, timeout_s=parse_duration(args.timeout),
                seed=args.seed, attribution=args.by_hierarchy,
                validated=True)[0]
            entries.append(r)
        if args.by_hierarchy:
            from raptor.api.insight import drivers, hierarchy as hier
            tables = []
            for entry in entries:
                try:
                    tables.append(drivers.read(ws, str(entry.get("run_id") or "")))
                except Exception:  # noqa: BLE001 - an empty comparison is still valid
                    tables.append({})
            paths = sorted({hier.path_text(row) for table in tables
                            for row in hier.top_rows(table)})
            for path in paths:
                values = []
                for table in tables:
                    row = next((item for item in hier.top_rows(table)
                                if hier.path_text(item) == path), None)
                    values.append(float((row or {}).get("dtci", {}).get("mean") or 0.0))
                hierarchy_rows.append({"hierarchy": path, "values": values,
                                       "delta": [v - values[0] for v in values]})
    metrics = _known_metrics(metrics, entries)
    base = entries[0]
    rows: list[dict[str, Any]] = []
    for metric in metrics:
        first = _value(base, metric)
        rows.append({"metric": metric, "values": [_value(e, metric) for e in entries],
                     "delta": [None if (v := _value(e, metric)) is None or first is None
                               else v - first for e in entries]})
    if args.format == "json":
        emit_json({"schema": COMPARE_SCHEMA, "models": args.models,
                   "rows": rows, "hierarchies": hierarchy_rows,
                   "partial": [bool(e.get("truncated") or e.get("skipped"))
                               for e in entries],
                   "errors": [e.get("error") for e in entries]}, None)
    elif args.format == "csv":
        print(",".join(["metric", *args.models]))
        for row in rows:
            print(",".join([row["metric"], *[_fmt(v) for v in row["values"]]]))
        if hierarchy_rows:
            print("")
            print(",".join(["hierarchy", *args.models]))
            for row in hierarchy_rows:
                print(",".join([row["hierarchy"],
                                *[_fmt(v) for v in row["values"]]]))
    else:
        print(_table_text(["metric", *args.models],
                          [[row["metric"], *[_fmt(v) for v in row["values"]]]
                           for row in rows]))
        if hierarchy_rows:
            print("\nBy hierarchy (share of system downtime):")
            print(_table_text(["hierarchy", *args.models],
                              [[row["hierarchy"],
                                *[_fmt(v) for v in row["values"]]]
                               for row in hierarchy_rows]))
    partial = warn_cut_short(entries, args.timeout)
    if any(e.get("error") and not e.get("skipped") for e in entries):
        return X.INVALID
    return X.TIMEOUT if partial else X.OK

def _diff_text(result: dict[str, Any]) -> str:
    """The plain-text rendering of a model diff: a header, then one aligned
    table per non-empty group."""
    from raptor.api.markdown import _DIFF_TITLES
    from raptor.api.model_diff import GROUPS, flatten
    rows = flatten(result)
    a, b = result["a"], result["b"]
    lines = [f"A: {a['path'] or a['name']}", f"B: {b['path'] or b['name']}",
             f"ignoring: {', '.join(result['ignored']) or 'nothing'}"]
    if result["identical"]:
        lines.append("no differences")
    else:
        lines.append(f"connectivity: {result['summary']['connectivity']}")
    for group in GROUPS:
        mine = [r for r in rows if r["group"] == group]
        if mine:
            body = [[f"{r['kind']} {r['path']}".strip(), r["field"], r["a"],
                     r["b"]] for r in mine]
            lines += ["", f"{_DIFF_TITLES[group]}:",
                      _table_text(["element", "field", "A", "B"], body)]
    if result["warnings"]:
        lines += ["", *(f"warning: {w}" for w in result["warnings"])]
    return "\n".join(lines)


def _diff_csv(result: dict[str, Any]) -> str:
    import csv
    import io
    from raptor.api.model_diff import flatten
    cols = ("group", "kind", "path", "field", "category", "a", "b")
    buffer = io.StringIO()
    w = csv.DictWriter(buffer, fieldnames=cols, lineterminator="\n")
    w.writeheader()
    w.writerows(flatten(result))
    return buffer.getvalue()


def _diff_options(args: Any) -> tuple[list[str], list[str] | None]:
    ignore = [] if args.show_all else [
        c.strip() for c in args.ignore.split(",") if c.strip()]
    only = (["rates" if g.strip() == "expressions" else g.strip()
             for g in args.only.split(",") if g.strip()]
            if args.only else None)
    return ignore, only


def diff_command(args: Any) -> int:
    from raptor.api import model_diff
    from raptor.api.markdown import diff_markdown
    ignore, only = _diff_options(args)
    with workspace_for() as ws:
        ida, idb = open_model(ws, args.a), open_model(ws, args.b)
        try:
            result = model_diff.diff(ws, ida, idb, match=args.match,
                                     ignore=ignore)
            if only is not None:
                result = model_diff.restrict(result, only)
        except ValueError as exc:
            raise CliError(str(exc), X.USAGE) from exc
    result["a"]["path"], result["b"]["path"] = args.a, args.b
    if args.format == "json":
        emit_json(result, None)
    elif args.format == "md":
        print(diff_markdown(result))
    elif args.format == "csv":
        sys.stdout.write(_diff_csv(result))
    else:
        print(_diff_text(result))
    return 1 if args.exit_code and not result["identical"] else X.OK


def estimate_command(args: Any) -> int:
    from raptor.api.estimate import estimate
    with workspace_for() as ws:
        mid = open_model(ws, args.model)
        require_runnable(ws, mid)
        est = estimate(ws, mid, num_runs=args.runs, run_length=args.length,
                       collect_events=bool(getattr(args, "events", False)),
                       validated=True)
    data = est.to_dict() if hasattr(est, "to_dict") else dict(vars(est))
    if args.format == "json":
        emit_json({"schema": ESTIMATE_SCHEMA, **data}, None)
    else:
        print(_estimate_text(est))
    return X.OK


def _seconds(value: float) -> str:
    """`0.4 s`, `12 s`, `3.5 min`, `2.1 h`: a duration a person reads."""
    if value < 10:
        return f"{value:.1f} s"
    if value < 120:
        return f"{value:.0f} s"
    if value < 7200:
        return f"{value / 60:.1f} min"
    return f"{value / 3600:.1f} h"


def _estimate_text(est: Any) -> str:
    lines = [f"Estimated run time: {_seconds(est.wall_seconds_est)} for "
             f"{est.num_runs} runs (likely {_seconds(est.low)} to "
             f"{_seconds(est.high)})"]
    lines.append(f"  set-up {_seconds(est.setup)}, then "
                 f"{est.per_run * 1000:.1f} ms a run"
                 + (" (rough: one pilot run)" if est.rough else ""))
    if est.importance_batches:
        lines.append(f"  importance measures: {_seconds(est.importance_wall_seconds)} "
                     f"of that ({est.importance_blocks} blocks, "
                     f"{est.importance_batches} extra batches)")
    if getattr(est, "slow_factors", None):
        lines.append("  slower because:")
        lines.extend(f"    - {factor}" for factor in est.slow_factors)
    if est.storage_note:
        lines.append(est.storage_note)
    if est.advice:
        import re
        # the advice opens by repeating the estimate the first line gave
        advice = re.sub(r"^Estimated \S+ for \d+ runs\.\s*", "", est.advice)
        if advice:
            lines.append(advice)
    return "\n".join(lines)


def report_command(args: Any) -> int:
    from raptor.api.run import section_path
    from raptor.cli.cmd_run import REPORTS
    key = args.report.strip().lower()
    if key not in REPORTS:
        raise CliError(f"unknown report {args.report!r}; use one of "
                       f"{', '.join(sorted(set(REPORTS)))}", X.USAGE)
    runs_dir = Path(args.workspace).expanduser() / "runs" / args.run_id
    if not runs_dir.is_dir():
        raise CliError(f"no run {args.run_id!r} in {args.workspace}", X.USAGE)
    src = section_path(runs_dir, REPORTS[key][0])
    if src is None or not src.is_file() or not src.read_text().strip():
        raise CliError(f"run {args.run_id} has no {key} report", X.USAGE)
    text = src.read_text()
    if args.format == "json":
        emit_json({"schema": "raptor-report/1", "run_id": args.run_id,
                   "report": key, "lines": text.splitlines()}, None)
    else:
        sys.stdout.write(text if text.endswith("\n") else text + "\n")
    return X.OK


def tables_command(args: Any) -> int:
    from raptor.api import run_tables, table_export, tables
    from raptor.api.run import model_num_runs, run as api_run
    refuse_precision(args, "tables")
    partial = False
    with workspace_for() as ws:
        mid = open_model(ws, args.model)
        rbd = ws.get(mid).rbd
        if args.find is not None:
            return _replace_command(ws, mid, args)
        bundle = None
        if args.yearly_costs and not args.run:
            raise CliError("--yearly-costs needs --run", X.USAGE)
        if args.run:
            apply_run_options(ws, mid, args)
            require_runnable(ws, mid)
            try:
                res = api_run(ws, mid, workers=args.jobs,
                              timeout_s=parse_duration(args.timeout),
                              confirm_long_run=True, validated=True,
                              seed=args.seed,
                              interim_cost="yearly" if args.yearly_costs
                              else None,
                              attribution=bool(getattr(args, "drivers", False)),
                              capacity_rule=getattr(args, "capacity_rule",
                                                    "proportional"))
            except ValueError as exc:
                if not args.yearly_costs:
                    raise
                raise CliError(str(exc), X.USAGE) from exc
            bundle = run_tables.bundle_from_run(ws, res.run_id)
            asked = int(model_num_runs(rbd) or 0)
            partial = warn_cut_short(
                [{"label": args.model, "num_runs": res.num_runs,
                  "requested_runs": asked,
                  "truncated": res.num_runs < asked}], args.timeout)
        if args.list_tables:
            for info in tables.catalogue(rbd, bundle):
                print(f"{info.key}\t{info.title}\t{info.rows} row(s)"
                      + ("" if info.available else f"\t({info.reason})"))
            return X.TIMEOUT if partial else X.OK
        try:
            chosen = (tables.collect_sections(rbd, bundle,
                                              args.include.split(","))
                      if args.include else
                      tables.collect(rbd, bundle, args.table))
        except (tables.UnknownTable, ValueError) as exc:
            raise CliError(str(exc), X.USAGE) from exc
        fmts = set(args.fmts or ["csv"])
        opts = table_export.ExportOptions(
            csv="csv" in fmts, txt_files="txt" in fmts,
            txt_report="report" in fmts, xlsx="xlsx" in fmts,
            ods="ods" in fmts)
        folder = Path(args.output) if args.output else (
            Path(args.model).resolve().parent / table_export.TABLES_DIRNAME)
        try:
            from raptor.api.presentation import run_info
            run = (run_info(rbd, model=ws.get(mid).name, file=args.model,
                            runs=bundle.num_runs, units=bundle.units)
                   if bundle is not None else None)
            with tempfile.TemporaryDirectory(prefix="raptor-cli-") as tmp:
                result = table_export.export_tables(
                    chosen, tmp, opts, model_name=ws.get(mid).name, info=run)
                files = [folder / f.name for f in result.files]
                for source, dest in zip(result.files, files, strict=True):
                    write_bytes(dest, source.read_bytes())
        except (ValueError, OSError) as exc:
            raise CliError(str(exc), X.OUTPUT) from exc
    for f in files:
        print(f)
    return X.TIMEOUT if partial else X.OK


def _render_layer(args: Any) -> tuple[dict, dict | None]:
    """Run MODEL with attribution in a throwaway workspace; its layer."""
    from raptor.api.insight.canvas import run_layer
    from raptor.api.run import run
    from raptor.cli.common import workspace_for
    with workspace_for() as ws:
        mid = open_model(ws, args.model)
        if args.layer == "advisor":
            from raptor.api.advisor.canvas import workspace_advisor_layer
            run_id = None
            if args.trials:
                run_id = run(ws, mid, num_runs=args.trials, workers=max(1, args.jobs),
                             attribution=True, confirm_long_run=True, seed=args.seed,
                             capacity_rule=args.capacity_rule,
                             progress=lambda done, total:
                             eprint(f"[{done}/{total or '?'}] runs")).run_id
            return workspace_advisor_layer(ws, mid, run_id), None
        result = run(ws, mid, num_runs=args.trials, workers=max(1, args.jobs),
                     attribution=True, confirm_long_run=True, seed=args.seed,
                     capacity_rule=args.capacity_rule,
                     progress=lambda done, total:
                     eprint(f"[{done}/{total or '?'}] runs"))
        try:
            return run_layer(ws, result.run_id, args.layer)
        except ValueError as exc:
            raise CliError(str(exc), X.REFUSED) from exc


def render_command(args: Any) -> int:
    from raptor.api import render as api_render
    if args.layer and not str(args.output).lower().endswith(".svg"):
        raise CliError("--layer draws an SVG: give an output FILE.svg", X.USAGE)
    with workspace_for() as ws:
        open_model(ws, args.model)      # a missing or corrupt file is exit 2
    if str(args.output).lower().endswith(".svg"):
        layer, flow = (_render_layer(args) if args.layer else (None, None))
        try:
            with staged_output(args.output) as staged:
                api_render.render_svg_file(
                    args.model, staged, level=args.level,
                    highlight=args.highlight or None,
                    zoom_to=args.zoom_to or None, theme=args.theme,
                    include_annotations=not args.no_annotations,
                    layer=layer, flow=flow)
        except (api_render.RenderError, ValueError, OSError) as exc:
            raise CliError(str(exc), X.RUNTIME) from exc
        eprint(f"wrote {args.output}")
        return X.OK
    try:
        with staged_output(args.output) as staged:
            api_render.render_diagram(
                args.model, staged, level=args.level,
                highlight=args.highlight or None, zoom_to=args.zoom_to or None,
                theme=args.theme, max_px=args.max_px,
                include_annotations=not args.no_annotations)
    except api_render.RenderUnavailable as exc:
        raise CliError(f"rendering needs Qt: {exc}", X.RUNTIME) from exc
    except api_render.RenderError as exc:
        raise CliError(str(exc), X.RUNTIME) from exc
    eprint(f"wrote {args.output}")
    return X.OK


def spf_command(args: Any) -> int:
    from raptor.api import analyse
    text = None
    with workspace_for() as ws:
        mid = open_model(ws, args.model)
        require_runnable(ws, mid)
        rows = analyse.single_point_failures(ws, mid, validated=True)
        if analyse.spf_leaves_out_events(ws, mid):
            eprint("note: events are not listed for a model without phases, "
                   "as in Raptor 7; test each with raptor fev --fail EVENT")
        if args.output:
            text = analyse.spf_listing(ws, mid, Path(args.output).name,
                                       criticality=args.criticality)
    if args.format == "json":
        emit_json({"schema": SPF_SCHEMA, "model": args.model, "rows": rows},
                  None)
    else:
        if not rows:
            print("No single point failures")
        for r in rows:
            print((f"{r['phase']}\t" if r.get("phase") else "")
                  + f"{r['kind']}\t{r['name']}")
    if text is not None:
        write_text(Path(args.output), text)
        eprint(f"wrote {args.output}")
    return X.OK


def fev_command(args: Any) -> int:
    from raptor.api import analyse
    from raptor.api.analyse import AnalysisError
    actions: list[tuple[str, str]] = []
    if args.phase is not None:
        actions.append(("phase", str(args.phase)))
    actions += [("fail", s) for s in args.fail]
    actions += [("repair", s) for s in args.repair]
    actions += [("click", s) for s in args.cycle]
    try:
        if args.script:
            text = (sys.stdin.read() if args.script == "-"
                    else Path(args.script).read_text(encoding="utf-8"))
            actions += analyse.parse_fev_script(text)
        with workspace_for() as ws:
            mid = open_model(ws, args.model)
            writes = analyse.fev_script(ws, mid, actions,
                                        criticality=args.criticality,
                                        capacity=args.capacity)
    except (AnalysisError, OSError) as exc:
        raise CliError(str(exc), X.INVALID) from exc
    if args.format == "json":
        emit_json({"schema": FEV_SCHEMA, "model": args.model,
                   "writes": writes}, None)
    else:
        for i, w in enumerate(writes):
            if i:
                print("*" * 65)
            print("\n".join(w["lines"]))
            if "capacity" in w:
                print("\n".join(analyse.capacity_lines(w["capacity"])))
    if args.capacity and writes and "capacity" not in writes[0]:
        eprint("warning: --capacity ignored: the model has no capacity analysis")
    if args.log:
        block = "".join("\r\n" + "".join(f"{ln}\r\n" for ln in w["lines"])
                        + "\r\n" + "*" * 65 + "\r\n\r\n" for w in writes)
        write_bytes(Path(args.log), block.encode("utf-8"))
        eprint(f"wrote {args.log}")
    return X.OK


def extract_command(args: Any) -> int:
    from raptor.api import isolate
    from raptor.cli.cmd_run import isolation_treatments
    if not args.report_hazards and not args.output:
        raise CliError("give -o FILE to save the extract, or --report-hazards", X.USAGE)
    treat = isolation_treatments(args)
    with workspace_for() as ws:
        mid = open_model(ws, args.model)
        rbd = ws.get(mid).rbd
        try:
            if args.report_hazards:
                hazards = isolate.scan(rbd, args.hierarchy, treat)
                if args.format == "json":
                    emit_json({"schema": "raptor-hazards/1", "model": args.model,
                               "hierarchy": args.hierarchy,
                               "hazards": [h.to_dict() for h in hazards]}, None)
                else:
                    if not hazards:
                        print("No hazards: nothing crosses the hierarchy's boundary")
                    for h in hazards:
                        line = f"[{h.kind}] {', '.join(h.elements)}: {h.detail}"
                        if h.treatment:
                            line += f" -> {h.treatment} ({h.effect})"
                        print(line)
                return X.OK
            extracted, record = isolate.extract(rbd, args.hierarchy, treat)
        except isolate.IsolationRefused as exc:
            raise CliError(str(exc), X.REFUSED) from exc
        except isolate.IsolationError as exc:
            raise CliError(str(exc), X.USAGE) from exc
        info = ws.register_model(extracted, name=f"{record.hierarchy}_isolated")
        dest = Path(args.output)
        fmt = "rbd" if dest.suffix.lower() == ".rbd" else "rbds"
        try:
            ws.save_model_as(info["model_id"], str(dest), fmt=fmt)
        except Exception as exc:
            raise CliError(f"cannot write {dest}: {exc}", X.OUTPUT) from exc
    if args.format == "json":
        emit_json({"schema": "raptor-extract/1", "output": str(dest),
                   "isolation": record.to_dict()}, None)
    else:
        sys.stdout.write(record.text())
    eprint(f"wrote {dest}")
    return X.OK


def step_command(args: Any) -> int:
    import json
    from raptor.api import stepping
    if args.events is not None and args.events < 1:
        raise CliError("--events must be at least 1", X.USAGE)
    with workspace_for() as ws:
        mid = open_model(ws, args.model)
        require_runnable(ws, mid)
        rbd = ws.get(mid).rbd
        try:
            for record in stepping.trace(rbd, until=args.until, events=args.events, break_on=args.break_on,
                                      granularity="entry" if args.fine else "change", run=args.run,
                                      seed=args.seed):
                for err in record.get("errors", ()):
                    print(f"raptor: warning: --break could not be evaluated: {err}",
                          file=sys.stderr, flush=True)
                if args.format == "ndjson":
                    print(json.dumps(record, separators=(",", ":")), flush=True)
                    continue
                print(f"[{record['step']}] "
                      + (f"run {record['run']} " if args.run > 1 else "") + f"t={record['time']:.6g} system {record['system']} ({record['color']}), "
                      f"{record['failed']} down" + ("  -- run complete" if record.get("done") else "")
                      + (f"  -- breakpoint: {record['breakpoint']}" if record.get("breakpoint") else ""))
                for c in record["changes"]:
                    print(f"    {c['name']} (#{c['id']}): {c['from']} -> {c['to']}")
                for ln in record["log"]:
                    print("    | " + " ".join(ln.split()))
        except stepping.StepError as exc:
            raise CliError(str(exc), X.USAGE) from exc
    return X.OK


def _replace_command(ws: Any, model_id: str, args: Any) -> int:
    """`raptor tables ... --find/--replace`: replace in a model table."""
    from raptor.api import tables
    if not args.column:
        raise CliError("--find needs --column", X.USAGE)
    if not args.table:
        raise CliError("--find needs --table (e.g. inputs.blocks_all)",
                       X.USAGE)
    try:
        changes = tables.replace_in_table(
            ws.get(model_id).rbd, args.table[0], args.column, args.find,
            args.replace, whole=args.whole, case=args.case_sensitive)
    except ValueError as exc:
        raise CliError(str(exc), X.USAGE) from exc
    for change in changes:
        change["row"][change["column"]] = change["new"]
    if changes:
        from raptor.api import build
        build.sync_counts(ws.get(model_id).rbd)
        if args.in_place:
            save_model_back(ws, model_id, args.model, in_place=True)
    print(f"{len(changes)} cell(s) changed"
          + ("" if args.in_place else " in the workspace; pass --in-place"))
    return X.OK
