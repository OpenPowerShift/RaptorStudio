"""`raptor whatif`, `sensitivity` and `recommend`: changes compared with Base."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from raptor.cli import exitcodes as X
from raptor.cli.common import (
    check_play_path, emit_json, eprint, job_count, open_model, seed_arg,
    staged_output, workspace_for, write_text)
from raptor.cli.cmd_run import add_study_progress, study_timeout, study_progress
from raptor.cli.exitcodes import CliError

WHATIF_SCHEMA = "raptor-whatif/1"



def add_parser(sub: Any) -> None:
    w = sub.add_parser(
        "whatif", help="compare one or more changes with the open model",
        description="Run the model and each scenario with the same seed and "
                    "compare them by paired trials. The error of each change "
                    "is from the paired differences; the pairing itself often "
                    "removes little of the noise, and the result says how "
                    "much. A scenario is "
                    "the model plus a short list of PATH=VALUE changes; the "
                    "model file is never modified.")
    w.add_argument("model", metavar="MODEL")
    w.add_argument("--change", action="append", default=[], metavar="PATH=VALUE",
                   help="one change for the scenario, repeatable")
    w.add_argument("--name", default="Scenario", metavar="N",
                   help="name of the scenario the --change options make (default Scenario)")
    w.add_argument("--note", default="", metavar="TEXT",
                   help="why the scenario is tried, shown with its row")
    w.add_argument("--change-file", metavar="FILE",
                   help="JSON list of {name, changes, note} scenarios")
    w.add_argument("-n", "--trials", type=int, metavar="N",
                   help="runs per scenario (default: the model's own)")
    w.add_argument("--precision", metavar="P",
                   help="size the batch first with run-to-precision, e.g. 10%%")
    w.add_argument("--requirement", action="append", default=[],
                   metavar="EXPR", help="e.g. system.ao>=0.995 (repeatable)")
    w.add_argument("--seed", type=seed_arg, default=None, metavar="N|new")
    w.add_argument("-j", "--jobs", type=job_count, default=1, metavar="N")
    add_study_progress(w)
    w.add_argument("--save", metavar="FILE",
                   help="write the scenario definition(s) as JSON; with "
                        "--change, stop there without running")
    w.add_argument("--play", metavar="PATH.html",
                   help="also write a web page that plays the model before and "
                        "after each change, and whether the gain is real")
    w.add_argument("-f", "--format", choices=("text", "json"), default="text")
    w.set_defaults(func=whatif_command)

    s = sub.add_parser(
        "sensitivity", help="which inputs the answer is most sensitive to",
        description="One-at-a-time tornado: vary each candidate input at a "
                    "low and a high value, run every variant with Base's "
                    "seed, and rank the paired swings. This screens inputs; "
                    "it cannot show interactions.")
    s.add_argument("model", metavar="MODEL")
    s.add_argument("--top", type=int, default=10, metavar="N",
                   help="how many inputs to screen (default 10)")
    s.add_argument("-n", "--trials", type=int, metavar="N",
                   help="runs per variant (default: the model's own)")
    s.add_argument("--metric", default="availability", metavar="FIELD",
                   help="per-run result to watch, in lower case, e.g. "
                        "availability, mtbde, mdt (default availability)")
    s.add_argument("--seed", type=seed_arg, default=None, metavar="N|new")
    s.add_argument("-j", "--jobs", type=job_count, default=1, metavar="N")
    add_study_progress(s)
    s.add_argument("-f", "--format", choices=("text", "json"), default="text")
    s.set_defaults(func=sensitivity_command)

    r = sub.add_parser(
        "recommend", help="test a change for each top downtime driver",
        description="Find the blocks that cause the most system downtime "
                    "(start the most outages in the mission phases, when the "
                    "model has them; with capacity analysis on, lose the most "
                    "capacity), "
                    "propose one change for each from the cause that "
                    "dominates its outages (halve the repair time, one more "
                    "spare, one more crew, ...), and test every change "
                    "against the open model with paired runs. Each result "
                    "states the change, the measured gain and the cost. The "
                    "verdict says what was measured, never whether a change is "
                    "worth its price. The model file is never modified.")
    r.add_argument("model", metavar="MODEL")
    r.add_argument("--run", metavar="RUN_ID",
                   help="a stored run made with attribution to take the "
                        "drivers from (needs --workspace; default: run the "
                        "model first to find what causes its downtime)")
    r.add_argument("--workspace", metavar="DIR",
                   help="the folder that holds --run, as raptor run "
                        "--workspace and raptor explain --workspace keep it")
    r.add_argument("--top", type=int, default=3, metavar="N",
                   help="how many top drivers get a change (default 3)")
    r.add_argument("-n", "--trials", type=int, metavar="N",
                   help="runs per change (default: the model's own)")
    r.add_argument("--min-gain", type=float, metavar="POINTS",
                   help="smallest gain, in points of the measure judged "
                        "(availability, reliability or the delivered capacity "
                        "fraction), called 'clearly helps' (default: removing "
                        "5 %% of the downtime, the failed missions, or the "
                        "lost capacity that a change could win back)")
    r.add_argument("--seed", type=seed_arg, default=None, metavar="N|new")
    r.add_argument("-j", "--jobs", type=job_count, default=1, metavar="N")
    add_study_progress(r)
    r.add_argument("--play", metavar="PATH.html",
                   help="also write a web page that plays the model before and "
                        "after the best change, and whether the gain is real")
    r.add_argument("-f", "--format", choices=("text", "json"), default="text")
    r.set_defaults(func=recommend_command)


def _write_play(ws: Any, mid: str, result: Any, args: Any, *,
                best_only: bool = False) -> None:
    """The --play page; the study's own answer is still printed without it."""
    from raptor.api.insight import change_story
    from raptor.api.insight.axes import currency
    from raptor.api.money import model_currency
    from raptor.render import story_html
    changes = [c for c in change_story.read_changes(ws, result) if c is not None]
    if best_only:
        changes = changes[:1]           # the rows are ranked, best first
    if not changes:
        eprint("no story written: no change made a difference to play")
        return
    with currency(model_currency(ws.get(mid).rbd)):
        scenes = change_story.scenes(changes)
        story = change_story.story_for(changes, Path(args.model).name)
    with staged_output(args.play) as staged:
        story_html.write(story, scenes, staged)
    eprint(f"story: {args.play}")


def recommend_command(args: Any) -> int:
    from raptor.api.insight.drivers import NoAttribution
    from raptor.api.scenarios.recommend import recommend, text_lines

    check_play_path(args.play)
    if args.top < 1:
        raise CliError("--top must be at least 1", X.USAGE)
    if args.min_gain is not None and not 0 <= args.min_gain <= 100:
        raise CliError("--min-gain is percentage points, 0 to 100", X.USAGE)
    if args.run and not args.workspace:
        raise CliError("--run needs --workspace DIR, the folder that holds "
                       "the run", X.USAGE)
    with workspace_for(args.workspace) as ws:
        mid = open_model(ws, args.model)
        try:
            result = recommend(
                ws, mid, run_id=args.run, top=args.top, trials=args.trials,
                seed=args.seed, workers=max(1, args.jobs),
                min_gain=None if args.min_gain is None else args.min_gain / 100,
                progress=study_progress(args),
            timeout_s=study_timeout(args))
        except NoAttribution as exc:
            raise CliError(str(exc), X.REFUSED) from exc
        if args.play:
            _write_play(ws, mid, result, args, best_only=True)
    if args.format == "json":
        emit_json(result.to_dict(), None)
        return X.OK
    print("\n".join(text_lines(result)))
    return X.OK


def sensitivity_command(args: Any) -> int:
    from raptor.api.scenarios.sensitivity import default_inputs, screening, tornado

    with workspace_for() as ws:
        mid = open_model(ws, args.model)
        inputs = default_inputs(ws.get(mid).rbd, limit=args.top)
        screened = screening(ws.get(mid).rbd, inputs)
        if not inputs:
            raise CliError("no input could be varied in this model", X.REFUSED)
        result = tornado(
            ws, mid, inputs, trials=args.trials, metric=args.metric,
            seed=args.seed, workers=max(1, args.jobs),
            progress=study_progress(args),
            timeout_s=study_timeout(args), asked=args.top, screened=screened)
    if args.format == "json":
        emit_json({**result, "schema": "raptor-sensitivity/1"}, None)
        return X.OK
    _print_sensitivity(result)
    return X.OK


def _print_sensitivity(result: dict[str, Any]) -> None:
    from raptor.api.scenarios.sensitivity import sensitivity_lines
    print("\n".join(sensitivity_lines(result)))


def _parse_requirement(text: str) -> dict[str, Any]:
    for op in (">=", "<=", "!=", "==", ">", "<"):
        if op in text:
            metric, value = text.split(op, 1)
            try:
                target = float(value)
            except ValueError:
                raise CliError(f"--requirement {text!r}: {value!r} is not a "
                               "number", X.USAGE) from None
            return {"metric": metric.strip(), "op": op, "value": target,
                    "label": text.strip()}
    raise CliError(f"--requirement {text!r}: use a comparison, e.g. "
                   "system.ao>=0.995", X.USAGE)


def _scenario(args: Any) -> dict[str, Any]:
    if args.change_file and args.change:
        # the --change options were dropped without a word
        raise CliError("give --change or --change-file, not both", X.USAGE)
    if args.trials is not None and args.trials < 1:
        # -n 0 ran nothing and blamed the time limit
        raise CliError("-n/--trials must be at least 1", X.USAGE)
    if args.change_file:
        try:
            data = json.loads(Path(args.change_file).read_text(
                encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise CliError(f"cannot read {args.change_file}: {exc}",
                           X.USAGE) from exc
        if isinstance(data, dict) and isinstance(data.get("scenarios"), list):
            data = data["scenarios"]        # the file `whatif --save` writes
        if not isinstance(data, list):
            raise CliError("--change-file must hold a JSON list of scenarios "
                           "(or the {\"scenarios\": [...]} --save writes)",
                           X.USAGE)
        for i, row in enumerate(data, 1):
            what = (row.get("name") if isinstance(row, dict) else None) or f"#{i}"
            changes = row.get("changes") if isinstance(row, dict) else None
            # a dict of changes was read key by key ("... is not
            # PATH=VALUE"), and a scenario with none ran as "(no changes)"
            if not isinstance(changes, list) or not changes or not all(
                    isinstance(c, str) for c in changes):
                raise CliError(
                    f"--change-file: scenario {what} needs \"changes\": a "
                    "non-empty list of \"PATH=VALUE\" strings, e.g. "
                    "[\"block:Pump.fail_params[1]=3000\"]", X.USAGE)
        return {"scenarios": data}
    if not args.change:
        # it ran a "Scenario (no changes)" and said it does not change
        # availability
        raise CliError("nothing to compare: give --change PATH=VALUE "
                       "(repeatable) or --change-file FILE", X.USAGE)
    return {"scenarios": [{"name": args.name, "changes": list(args.change),
                           "note": args.note}]}


def whatif_command(args: Any) -> int:
    from raptor.api.scenarios import Scenario, compare
    from raptor.api.scenarios.stopping import Precision

    check_play_path(args.play)
    doc = _scenario(args)
    if args.save:
        write_text(Path(args.save), json.dumps(doc, indent=2) + "\n")
        eprint(f"wrote {len(doc['scenarios'])} scenario(s) to {args.save}")
        if not args.change_file:
            return X.OK
    precision = None
    if args.precision:
        text = args.precision
        try:
            relative = (float(text.rstrip("%")) / 100 if text.endswith("%")
                        else float(text))
            precision = Precision(relative=relative,
                                  min_trials=args.trials or 50,
                                  max_trials=max(args.trials or 50, 20000))
        except ValueError as exc:
            raise CliError(str(exc), X.USAGE) from exc
    try:
        scenarios = [Scenario.from_dict(row) for row in doc["scenarios"]]
    except (TypeError, AttributeError) as exc:
        raise CliError(f"bad scenario: {exc}", X.USAGE) from exc
    requirements = [_parse_requirement(text) for text in args.requirement]
    with workspace_for() as ws:
        mid = open_model(ws, args.model)
        comparison = compare(
            ws, mid, scenarios, trials=args.trials, precision=precision,
            workers=max(1, args.jobs), seed=args.seed,
            requirements=requirements,
            progress=study_progress(args),
            timeout_s=study_timeout(args))
        if args.play:
            _write_play(ws, mid, comparison, args)
    failed = [row for row in comparison.rows if row.get("error")]
    if args.format == "json":
        emit_json({**comparison.to_dict(), "schema": WHATIF_SCHEMA}, None)
    else:
        _print_comparison(comparison)
    # on stderr too, for a script that keeps only stdout; the caption no
    # longer repeats it (it was printed three times)
    if failed:
        for row in failed:
            eprint(f"error: scenario {row.get('name') or row.get('label') or '?'} "
                   f"did not run: {row['error']}")
    # a pipeline checking the status took a bad change for a finished comparison
    return X.RUNTIME if failed else X.OK


def _print_comparison(comparison: Any) -> None:
    from raptor.api.scenarios.runner import comparison_lines
    print("\n".join(comparison_lines(comparison)))
