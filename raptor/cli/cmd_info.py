"""`raptor validate | info | get | set | convert`: look at and change models."""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path
from typing import Any

from raptor.cli import exitcodes as X
from raptor.cli.common import (
    apply_together, eprint, emit_json, load_set_file, open_model,
    refuse_archive, save_model_back, workspace_for, write_text, writing,
)
from raptor.cli.exitcodes import CliError

VALIDATE_SCHEMA = "raptor-validate/1"
INFO_SCHEMA = "raptor-info/1"


def add_parser(sub: Any) -> None:
    v = sub.add_parser(
        "validate", help="check models and report errors and warnings",
        description="Check each MODEL the way a run would, without running; "
                    "an .rbds file is also checked against the format's JSON "
                    "Schema (see `raptor schema`). Exit 3 if any model has "
                    "errors (or warnings, with --strict).")
    v.add_argument("models", nargs="+", metavar="MODEL")
    v.add_argument("-f", "--format", choices=("text", "json"), default="text")
    v.add_argument("--strict", action="store_true",
                   help="warnings are failures too")
    v.set_defaults(func=validate_command)

    sc = sub.add_parser(
        "schema", help="print the .rbds JSON Schema",
        description="Print the JSON Schema of the .rbds format (the one "
                    "`validate` and opening a file check against), for an "
                    "editor or another validator.")
    sc.add_argument("-o", "--output", metavar="FILE",
                    help="write it to FILE instead of stdout")
    sc.set_defaults(func=schema_command)

    i = sub.add_parser(
        "info", aliases=["describe"],
        help="describe a model: elements, settings, pools",
        description="Describe MODEL, or one element with --element.")
    i.add_argument("model", metavar="MODEL")
    i.add_argument("-f", "--format", choices=("text", "json", "markdown"),
                   default="text")
    i.add_argument("--element", metavar="SELECTOR",
                   help="one element, by name or Kind:N, in full")
    i.set_defaults(func=info_command)

    g = sub.add_parser(
        "get", help="print model fields",
        description="Print the current value of each PATH. 'raptor help "
                    "set-paths' lists the grammar.")
    g.add_argument("model", metavar="MODEL")
    g.add_argument("paths", nargs="+", metavar="PATH")
    g.add_argument("-f", "--format", choices=("text", "json"), default="text")
    g.set_defaults(func=get_command)

    s = sub.add_parser(
        "set", help="change model fields and save the model",
        description="Apply each PATH=VALUE to MODEL and save. Writes to -o "
                    "OUT, or with --in-place to MODEL itself (a .bak copy is "
                    "kept with --backup). Without either, nothing is "
                    "written.")
    s.add_argument("model", metavar="MODEL")
    s.add_argument("assignments", nargs="*", metavar="PATH=VALUE")
    s.add_argument("--set-file", metavar="FILE",
                   help="more PATH=VALUE lines from a file, one per line")
    out = s.add_mutually_exclusive_group()
    out.add_argument("-o", "--output", metavar="OUT", help="save to a new file")
    out.add_argument("--in-place", action="store_true", help="overwrite MODEL")
    s.add_argument("--backup", action="store_true",
                   help="with --in-place, keep MODEL.bak")
    s.set_defaults(func=set_command)

    c = sub.add_parser(
        "convert", help="convert between .rbd, .rbds and AWB .awb",
        description="Write IN as OUT in the format OUT's extension names "
                    "(or --to). AWB conversions print a summary of the "
                    "features the destination cannot represent. Refuses a "
                    "lossy .rbd conversion unless --allow-lossy.")
    c.add_argument("input", metavar="IN")
    c.add_argument("output", metavar="OUT")
    c.add_argument("--to", choices=("rbd", "rbds", "awb"),
                   help="format to write; it must match OUT's extension, which is the default")
    c.add_argument("--allow-lossy", action="store_true",
                   help=".rbds-only content (annotations, experiment "
                        "settings, expression definitions) is dropped in .rbd; "
                        "AWB conversions report their losses instead and do "
                        "not need this switch")
    c.add_argument("--strict", action="store_true",
                   help="AWB only: write nothing and exit 4 if the summary "
                        "reports any feature the destination cannot use, or "
                        "if the sidecar beside the .awb was not used")
    c.add_argument("-f", "--format", choices=("text", "json", "markdown"),
                   default="text", help="AWB summary format (default text)")
    c.add_argument("--report", metavar="FILE",
                   help="AWB only: also write the summary as Markdown to FILE")
    c.add_argument("--dry-run", action="store_true",
                   help="read the input, print any conversion summary "
                        "and write nothing")
    c.add_argument("--no-sidecar", action="store_true",
                   help="AWB only: do not write the .raptor.json sidecar, "
                        "which holds the whole RAPTOR model")
    c.add_argument("--normalize-out", metavar="FILE",
                   help="AWB only: write a RAPTOR model reduced to what AWB "
                        "can simulate, and export that")
    c.set_defaults(func=convert_command)


def schema_command(args: Any) -> int:
    from raptor.api.validate import rbds_schema
    text = json.dumps(rbds_schema(), indent=1) + "\n"
    if args.output:
        write_text(Path(args.output), text)
        eprint(f"wrote {args.output}")
    else:
        sys.stdout.write(text)
    return X.OK


def _print_validation(docs: list[dict]) -> None:
    for d in docs:
        if "error" in d:
            print(f"{d['model']}: {d['error']}")
            continue
        ne, nw = len(d["errors"]), len(d["warnings"])
        ng = len(d["ignored"])
        print(f"{d['model']}: {ne} error(s), {nw} warning(s)"
              + (f" ({ng} more ignored in the model)" if ng else ""))
        for e in d["errors"]:
            print(f"  error: {e['element']}: {e['message']}")
        for w in d["warnings"]:
            print(f"  warning: {w['element']}: {w['message']}")
        for w in d["ignored"]:
            print(f"  ignored: {w['element']}: {w['message']}")


def validate_command(args: Any) -> int:
    worst = X.OK
    docs: list[dict] = []
    with workspace_for() as ws:
        for path in args.models:
            try:
                mid = open_model(ws, path)
            except CliError as exc:
                docs.append({"model": path, "error": str(exc)})
                worst = max(worst, exc.code)
                continue
            from raptor.api.validate import issues, split_ignored
            rbd = ws.get(mid).rbd
            found, ignored = split_ignored(issues(rbd), rbd)
            errs = [i for i in found if i.severity == "error"]
            warns = [i for i in found if i.severity == "warning"]
            docs.append({
                "model": path,
                "errors": [{"element": i.element, "message": i.message}
                           for i in errs],
                "warnings": [{"element": i.element, "message": i.message}
                             for i in warns],
                "ignored": [{"element": i.element, "message": i.message}
                            for i in ignored],
            })
            if errs:
                worst = max(worst, X.INVALID)
            elif warns and args.strict:
                worst = max(worst, X.INVALID)
    if args.format == "json":
        emit_json({"schema": VALIDATE_SCHEMA, "results": docs}, None)
    else:
        _print_validation(docs)
    return worst


def info_command(args: Any) -> int:
    from raptor.api import build, inspect as api_inspect
    with workspace_for() as ws:
        mid = open_model(ws, args.model)
        if args.element:
            try:
                data = api_inspect.get_element(ws, mid, args.element, "full")
            except Exception as exc:
                raise CliError(f"{args.element}: {exc}", X.USAGE) from exc
        else:
            data = build.describe(ws, mid, detail="full")
            data.pop("model_id", None)
    if args.format == "json":
        emit_json({"schema": INFO_SCHEMA, **data}, None)
    else:
        _print_info(data, args.format == "markdown")
    return X.OK


def _print_info(data: dict, markdown: bool) -> None:
    def show(k: str, v: Any, indent: int = 0) -> None:
        pad = "  " * indent
        if isinstance(v, dict):
            print(f"{pad}{k}:")
            for kk, vv in v.items():
                show(kk, vv, indent + 1)
        elif isinstance(v, list) and v and isinstance(v[0], dict):
            print(f"{pad}{k}: ({len(v)})")
            for item in v:
                print(pad + "  - " + ", ".join(
                    f"{a}={b}" for a, b in item.items()))
        else:
            print(f"{pad}{k}: {v}")
    if markdown:
        print(f"# {data.get('name', 'model')}\n")
    for k, v in _for_reading(data).items():
        show(k, v)


#: Node kinds by their stored code.
_NODE_KINDS = {1: "start", 2: "regular", 3: "end", 4: "hierarchy in",
               5: "hierarchy out"}
#: Fields that only mean something with capacity analysis on.
_CAPACITY_FIELDS = ("nom_flow", "max_flow", "cap_pri", "full_flow", "div_flow")


def _for_reading(data: dict) -> dict:
    """The description as text output shows it (`--format json` is the
    whole record, unchanged): the node list once rather than twice, node
    kinds by name, and the capacity fields only when capacity analysis is
    on, since otherwise they are defaults nothing reads."""
    out = dict(data)
    if out.get("nodes_detail") == out.get("node_names"):
        out.pop("nodes_detail", None)
    capacity = bool((out.get("system") or {}).get("capacity_analysis"))

    def tidy(item: Any) -> Any:
        if not isinstance(item, dict):
            return item
        row = {k: v for k, v in item.items()
               if capacity or k not in _CAPACITY_FIELDS}
        if "type" in row and row["type"] in _NODE_KINDS:
            row["type"] = _NODE_KINDS[row["type"]]
        return row

    for key in ("links", "node_names", "nodes_detail"):
        if isinstance(out.get(key), list):
            out[key] = [tidy(item) for item in out[key]]
    return out


def _settable_text(value: Any) -> str:
    """A value as `raptor set` takes it back: a list of numbers is
    `400,0,0` (the JSON `[400.0, 0.0, 0.0]` was refused by set)."""
    if isinstance(value, list) and all(
            isinstance(v, (int, float)) and not isinstance(v, bool) for v in value):
        return ",".join(str(int(v)) if isinstance(v, float) and v.is_integer()
                        else repr(v) for v in value)
    if isinstance(value, (list, dict)):
        return json.dumps(value)
    return str(value)


def get_command(args: Any) -> int:
    from raptor.api import paths
    values: dict[str, Any] = {}
    with workspace_for() as ws:
        mid = open_model(ws, args.model)
        for p in args.paths:
            try:
                values[p] = paths.get_value(ws, mid, p)
            except paths.PathError as exc:
                raise CliError(f"{p}: {exc}", X.USAGE) from exc
            except Exception as exc:
                raise CliError(f"{p}: {exc}", X.USAGE) from exc
    if args.format == "json":
        emit_json(values, None)
    elif len(values) == 1:
        # one path: the bare value, as `git config` does, for $(...) use
        print(_settable_text(next(iter(values.values()))))
    else:
        for k, v in values.items():
            print(f"{k}={_settable_text(v)}")
    return X.OK


def set_command(args: Any) -> int:
    texts = list(args.assignments)
    if args.set_file:
        texts = load_set_file(args.set_file) + texts
    if not texts:
        raise CliError("nothing to set: give PATH=VALUE arguments or "
                       "--set-file", X.USAGE)
    if not args.output and not args.in_place:
        raise CliError("refusing to guess where to write: give -o OUT or "
                       "--in-place", X.USAGE)
    src = Path(args.model)
    if args.in_place:
        refuse_archive(args.model)
    if args.output and Path(args.output).suffix.lower() not in (".rbds", ".rbd"):
        # Checked before anything runs: the save used to fail at the end
        # with "format='rbds' needs a .rbds path; got '.raptor-tmp'",
        # naming its own temporary file (exit 1).
        raise CliError(f"-o {args.output}: the output must be a .rbds or "
                       ".rbd file", X.USAGE)
    with workspace_for() as ws:
        mid = open_model(ws, args.model)
        apply_together(ws, mid, texts)
        dest = Path(args.output) if args.output else src
        if args.in_place and args.backup:
            backup = src.with_name(src.name + ".bak")
            with writing(backup):
                shutil.copy2(src, backup)
        with writing(dest):
            dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            save_model_back(ws, mid, str(dest), in_place=True)
        except ValueError as exc:
            raise CliError(f"cannot write {dest}: {exc}", X.OUTPUT) from exc
    eprint(f"wrote {dest} ({len(texts)} change(s))")
    return X.OK


def _check_convert_output(args: Any, dest: Path) -> None:
    if args.to and dest.suffix.lower() != f".{args.to}":
        # was refused only at the write, with exit 6 and "format='rbd'
        # needs a .rbd path"
        raise CliError(f"{args.output}: --to {args.to} writes a .{args.to} "
                       f"file; name the output {dest.stem}.{args.to}", X.USAGE)
    if dest.suffix.lower() not in (".rbds", ".rbd", ".awb"):
        raise CliError(f"{args.output}: the output must be a .rbds, .rbd or "
                       ".awb file", X.USAGE)


def convert_command(args: Any) -> int:
    src, dest = Path(args.input), Path(args.output)
    try:
        same = dest.exists() and src.resolve() == dest.resolve()
    except OSError:
        same = False
    if same:
        # Converting a file onto itself rewrote (normalised) the source
        # with no word; `set --in-place` is the command for that.
        raise CliError(f"{args.output}: the output is the input file; "
                       "give a different output path", X.USAGE)
    _check_convert_output(args, dest)
    if src.suffix.lower() == ".awb":
        fmt = args.to if args.to in ("rbd", "rbds") else (
            "rbd" if dest.suffix.lower() == ".rbd" else "rbds")
        return _convert_from_awb(args, src, dest, fmt)
    fmt = args.to or _convert_format(src, dest)
    if fmt == "awb":
        return _convert_to_awb(args, src, dest)
    if fmt == "rbd" and src.suffix.lower() == ".rbds" and not args.allow_lossy:
        with workspace_for() as ws:
            mid = open_model(ws, args.input)
            rbd = ws.get(mid).rbd
            from raptor.api.workspace import rbds_only_content
            lost = rbds_only_content(rbd)
        if lost:
            raise CliError(
                "converting to .rbd would drop: " + ", ".join(lost) +
                "; use --allow-lossy to proceed", X.USAGE)
    with workspace_for() as ws:
        mid = open_model(ws, args.input)
        if args.dry_run:
            _dry_run(dest)
            return X.OK
        try:
            res = ws.save_model_as(mid, str(dest), fmt=fmt)
        except Exception as exc:
            raise CliError(f"cannot write {dest}: {exc}", X.OUTPUT) from exc
    eprint(f"wrote {dest}")
    if res.get("layout_warning"):
        eprint(f"warning: layout: {res['layout_warning']}")
    return X.OK


def _dry_run(dest: Path) -> None:
    """Every conversion that --dry-run asks about writes nothing: only the
    one to .awb honoured it."""
    eprint(f"dry run: nothing written; without --dry-run it "
           f"{'replaces' if dest.exists() else 'writes'} {dest}")


def _convert_format(src: Path, dest: Path) -> str:
    """The output format named by ``--to`` or the two extensions."""
    if dest.suffix.lower() == ".awb" or src.suffix.lower() == ".awb":
        return "awb"
    return "rbd" if dest.suffix.lower() == ".rbd" else "rbds"


def _convert_to_awb(args: Any, src: Path, dest: Path) -> int:
    from raptor.api import awb as awb_api
    if dest.suffix.lower() != ".awb":
        dest = dest.with_suffix(".awb")
    with workspace_for() as ws:
        mid = open_model(ws, args.input)
        rbd = ws.get(mid).rbd
        actions: list[str] = []
        norm: Path | None = None
        if getattr(args, "normalize_out", None):
            rbd, actions = awb_api.normalize(rbd)
            norm = Path(args.normalize_out)
            if norm.suffix.lower() not in (".rbds", ".rbd"):
                norm = norm.with_suffix(".rbds")
        report = awb_api.export(rbd, dest, source=args.input, write=False,
                                sidecar=not args.no_sidecar)
        report.notes.extend(f"normalized: {a}" for a in actions)
        # Refuse or preview BEFORE anything is written, the reduced model
        # included: "nothing was written" must be true.
        if args.strict and report.has_losses:
            _print_awb_report(report, args)
            raise CliError(
                "AWB cannot represent every feature in this model; nothing "
                "was written (drop --strict to proceed and keep the summary)",
                X.REFUSED)
        if args.dry_run:
            _print_awb_report(report, args)
            eprint("dry run: nothing written")
            return X.OK
        if norm is not None:
            nmid = ws.register_model(rbd, name=norm.stem,
                                     source=str(src))["model_id"]
            with writing(norm):
                ws.save_model_as(nmid, str(norm), fmt=(
                    "rbd" if norm.suffix.lower() == ".rbd" else "rbds"))
            eprint(f"wrote normalized model {norm}")
    try:
        written_report = awb_api.export(rbd, dest, source=args.input,
                                        sidecar=not args.no_sidecar)
    except Exception as exc:
        raise CliError(f"cannot write {dest}: {exc}", X.OUTPUT) from exc
    _print_awb_report(report, args)
    eprint(f"wrote {dest}")
    if written_report.sidecar:
        eprint(f"wrote sidecar {written_report.sidecar}")
    return X.OK


def _convert_from_awb(args: Any, src: Path, dest: Path, fmt: str) -> int:
    from raptor.api import awb as awb_api
    if dest.suffix.lower() not in (".rbds", ".rbd"):
        fmt = "rbds"
        dest = dest.with_suffix(".rbds")
    try:
        rbd, report = awb_api.import_project(src, source=args.input)
    except Exception as exc:
        raise CliError(f"cannot read {src}: {exc}", X.USAGE) from exc
    report.target = str(dest)
    if args.strict and report.sidecar_problem:
        _print_awb_report(report, args)
        raise CliError(
            f"{report.sidecar_problem}; nothing was written (drop --strict "
            "to proceed with the .awb alone)", X.REFUSED)
    if args.strict and report.has_losses:
        _print_awb_report(report, args)
        raise CliError(
            "RAPTOR cannot represent every feature in this AWB project; "
            "nothing was written (drop --strict to proceed)", X.REFUSED)
    if args.dry_run:
        _print_awb_report(report, args)
        _dry_run(dest)
        return X.OK
    try:
        with workspace_for() as ws:
            mid = ws.register_model(rbd, name=dest.stem,
                                    source=str(src))["model_id"]
            ws.save_model_as(mid, str(dest), fmt=fmt)
    except Exception as exc:
        raise CliError(f"cannot write {dest}: {exc}", X.OUTPUT) from exc
    _print_awb_report(report, args)
    eprint(f"wrote {dest}")
    return X.OK


def _print_awb_report(report: Any, args: Any) -> None:
    if getattr(args, "report", None):
        write_text(Path(args.report), report.summary_markdown())
    if getattr(args, "format", "text") == "json":
        emit_json(report.as_dict(), None)
    elif getattr(args, "format", "text") == "markdown":
        sys.stdout.write(report.summary_markdown())
    else:
        print(report.summary_text())
