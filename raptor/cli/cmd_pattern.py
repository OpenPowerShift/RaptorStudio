"""`raptor pattern`: place and edit patterns of ordinary blocks (#759)."""
from __future__ import annotations

from typing import Any

from raptor.cli import exitcodes as X
from raptor.cli.common import (emit_json, open_model, positive_int,
                               save_model_back, seed_arg, workspace_for)
from raptor.cli.exitcodes import CliError

_DESCRIPTION = (
    "A pattern is an arrangement of ordinary blocks that is built in one step. "
    "fault-isolation: a fault stops a whole line until it is isolated, then only "
    "the loads beyond it wait. common-cause: units that back each other up can "
    "all be stopped at once. Times are in the model's own time unit and flows in "
    "its own flow unit. A value can be a number, a saved expression (@Name) or a "
    "formula. The model file changes only with --in-place.")


def add_parser(sub: Any) -> None:
    g = sub.add_parser("pattern", help="place, edit and list patterns "
                                       "(fault isolation, common cause)",
                       description=_DESCRIPTION)
    g.add_argument("model", metavar="MODEL")
    g.set_defaults(func=_missing)
    s = g.add_subparsers(dest="pattern_command", metavar="ACTION")

    p = s.add_parser("fault-isolation", help="place a fault isolation pattern")
    _blocks(p)
    _fault(p)
    _shared(p, new=True)
    p.set_defaults(func=place_command, kind="fault_isolation")

    p = s.add_parser("common-cause", help="place a common cause pattern")
    _blocks(p)
    _cause(p)
    _shared(p, new=True)
    p.set_defaults(func=place_command, kind="common_cause")

    p = s.add_parser("edit", help="change the answers of a pattern in the model")
    p.add_argument("pattern", metavar="PATTERN",
                   help="its hierarchy's name, or its reference from 'list' "
                        "(hier:12)")
    _fault(p)
    _cause(p)
    _shared(p, new=False)
    p.add_argument("--overwrite", action="store_true",
                   help="replace values that were changed by hand since")
    p.set_defaults(func=edit_command)

    p = s.add_parser("list", help="list the patterns in the model")
    p.add_argument("-f", "--format", choices=("text", "json"), default="text")
    p.set_defaults(func=list_command)


def _blocks(p: Any) -> None:
    p.add_argument("blocks", nargs="*", metavar="BLOCK",
                   help="blocks the model already has; none makes new blocks")


def _fault(p: Any) -> None:
    g = p.add_argument_group("fault isolation")
    g.add_argument("--isolate", metavar="T", help="time to isolate a fault")
    g.add_argument("--isolate-sd", metavar="T", help="its standard deviation")
    g.add_argument("--second-feed", action="store_const", const=True,
                   help="the far end can be fed another way")
    g.add_argument("--no-second-feed", dest="second_feed", action="store_const",
                   const=False, help="it cannot")
    g.add_argument("--extra", metavar="T",
                   help="time from the isolation until the second feed is on "
                        "(0: at once)")
    g.add_argument("--extra-sd", metavar="T", help="its standard deviation")


def _cause(p: Any) -> None:
    g = p.add_argument_group("common cause")
    g.add_argument("--needed", metavar="K", help="units needed")
    g.add_argument("--between", metavar="T",
                   help="mean time between events that stop all units")
    g.add_argument("--beta", metavar="PERCENT",
                   help="beta factor, instead of --between: the share of a unit's "
                        "failures that stop all units")
    g.add_argument("--restore", metavar="T", help="time until units run again")
    g.add_argument("--restore-sd", metavar="T", help="its standard deviation")


def _shared(p: Any, *, new: bool) -> None:
    g = p.add_argument_group("blocks and flow")
    g.add_argument("--count", type=positive_int, metavar="N",
                   help="how many blocks; more or fewer are added or taken out "
                        "at the end")
    g.add_argument("--name", metavar="TEXT", help="name for new blocks, before "
                   "their number (default Section or Unit)")
    g.add_argument("--node-name", metavar="TEXT", help="fault isolation: name for "
                   "the node after each new section (default Load)")
    if new:
        g.add_argument("--level", type=int, default=0, metavar="HIER_ID",
                       help="the hierarchy to put new blocks in (default: top level)")
        g.add_argument("--no-hierarchy", dest="own_hierarchy",
                       action="store_const", const=False,
                       help="do not put the pattern in a hierarchy of its own")
    g.add_argument("--upstream", metavar="FLOW", help="flow that reaches the pattern")
    g.add_argument("--flows", metavar="LIST",
                   help="comma list: each block's flow, or one for all")
    g.add_argument("--flow-as", choices=("flow", "share"),
                   help="--flows are amounts, or per cent of --upstream")
    g.add_argument("--failure-mean", metavar="T",
                   help="mean life of every block (exponential)")
    g.add_argument("--failure-rate", metavar="R", help="or its failure rate")
    g.add_argument("--repair-mean", metavar="T", help="mean repair time of every block")
    g.add_argument("--repair-rate", metavar="R", help="or its repair rate")
    g.add_argument("--repair-sd", metavar="T", help="standard deviation of the repair time")
    g = p.add_argument_group("quick simulation")
    g.add_argument("--simulate", type=positive_int, metavar="N", dest="runs",
                   help="run the pattern on its own N times, with and without "
                        "its effect")
    g.add_argument("--span", metavar="T", help="length of each of those runs")
    g.add_argument("--seed", type=seed_arg, default=1, metavar="N",
                   help="random seed, or 'new' (default 1)")
    p.add_argument("--in-place", action="store_true",
                   help="write the result back to MODEL")
    p.add_argument("-f", "--format", choices=("text", "json"), default="text")


def _missing(args: Any) -> int:
    raise CliError("use 'raptor pattern MODEL fault-isolation|common-cause|edit|list'",
                   X.USAGE)


def _settings(args: Any) -> dict[str, Any]:
    from raptor.api.patterns.commands import SETTINGS
    out = {key: getattr(args, key, None) for key in SETTINGS}
    if out["flows"] is not None:
        out["flows"] = [f.strip() for f in out["flows"].split(",") if f.strip()]
    return out


def _run(args: Any, call: Any) -> int:
    from pathlib import Path

    from raptor.api.patterns import commands
    if args.in_place and Path(args.model).suffix.lower() == ".rbd":
        raise CliError("a .rbd cannot keep a pattern's answers; save the model as "
                       ".rbds first", X.USAGE)
    try:
        with workspace_for() as ws:
            mid = open_model(ws, args.model)
            result = call(commands, ws, mid)
            save_model_back(ws, mid, args.model, in_place=args.in_place)
    except ValueError as exc:
        raise CliError(str(exc), X.USAGE) from exc
    if args.format == "json":
        emit_json(result, None)
        return X.OK
    print("\n".join(commands.text(result)))
    print(f"{result['name']} ({result['pattern']})"
          + ("" if args.in_place else ": preview only; pass --in-place to write"))
    return X.OK


def place_command(args: Any) -> int:
    return _run(args, lambda commands, ws, mid: commands.place(
        ws, mid, args.kind, args.blocks, _settings(args), parent=args.level,
        preview=not args.in_place, runs=args.runs or 0, seed=args.seed))


def edit_command(args: Any) -> int:
    return _run(args, lambda commands, ws, mid: commands.edit(
        ws, mid, args.pattern, _settings(args), overwrite=args.overwrite,
        preview=not args.in_place, runs=args.runs or 0, seed=args.seed))


def list_command(args: Any) -> int:
    from raptor.api.patterns import commands
    with workspace_for() as ws:
        data = commands.list_patterns(ws, open_model(ws, args.model))
    if args.format == "json":
        emit_json(data, None)
        return X.OK
    if not data["patterns"]:
        print("no patterns")
    for row in data["patterns"]:
        print(f"{row['name']} ({row['pattern']}): {row['kind'].replace('_', ' ')}, "
              f"{len(row['blocks'])} blocks")
        for edit in row["hand_edits"]:
            print(f"  changed by hand: {edit}")
        if row["problem"]:
            print(f"  {row['problem']}")
    return X.OK
