"""Helpers shared by the subcommands: workspaces, output, option groups."""
from __future__ import annotations

import contextlib
import json
import math
import os
import sys
import tempfile
from collections.abc import Iterable, Iterator, Sequence
from pathlib import Path
from typing import Any, TextIO

from raptor.api.limits import DEFAULT_CLI_RUN_TIMEOUT_S
from raptor.cli.exitcodes import INVALID, OUTPUT, REFUSED, USAGE, CliError
from raptor.core.run_experiment import IMPORTANCE_MODES

#: Formats a command can write its summary in.
FORMATS = ("text", "json", "ndjson", "csv", "markdown", "none")



def seed_arg(text: str) -> int:
    """`--seed N` or `--seed new` (#292): a fresh seed, drawn now so the
    result can report it and be repeated with `--seed <that number>`."""
    import argparse

    from raptor.api.run import check_seed, resolve_seed
    if str(text).strip().lower() == "new":
        return resolve_seed({"seed_mode": "new"})
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"expected a whole number or 'new', got {text!r}") from None
    try:
        check_seed(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from None
    return value


def positive_int(text: str) -> int:
    """An argparse type for a count of at least 1 (`-j`): `-j 0` and
    `-j -3` used to run with one worker and no word."""
    import argparse
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"expected a whole number, got {text!r}") from None
    if value < 1:
        raise argparse.ArgumentTypeError(f"must be at least 1, got {value}")
    return value


def finite_float(text: str) -> float:
    """An argparse type for a time: `-t nan` reached the model and was
    refused as "TermCondition must be a finite number"."""
    import argparse
    import math
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"expected a number, got {text!r}") from None
    if not math.isfinite(value):
        raise argparse.ArgumentTypeError(f"expected a finite number, got {text!r}")
    return value


def job_count(text: str) -> int:
    """`-j N`: at least 1, and no more than this machine's cores. More
    workers than cores only made a run slower (`-j 64` took longer than
    `-j 1`), and `-j 9999` was taken without a word."""
    value = positive_int(text)
    cores = os.cpu_count() or 1
    if value > cores:
        print(f"note: -j {value} is more than this machine's {cores} cores; "
              f"using {cores}", file=sys.stderr)
        return cores
    return value


def eprint(*parts: object) -> None:
    """Status, progress and warnings go to stderr, never stdout."""
    print(painted(" ".join(str(p) for p in parts)), file=sys.stderr)


@contextlib.contextmanager
def workspace_for(path: str | None = None) -> Iterator[Any]:
    """A `Workspace`: the one named by `--workspace`, else a throwaway
    directory deleted on exit. The CLI never writes into the user's model
    folder unless asked to."""
    from raptor.api.workspace import Workspace
    if path:
        yield Workspace(Path(path).expanduser())
        return
    with tempfile.TemporaryDirectory(prefix="raptor-cli-") as tmp:
        yield Workspace(tmp)


def open_model(ws: Any, model_path: str) -> str:
    """Register `model_path` in `ws`; return the model id."""
    from raptor.api.workspace import WorkspaceError
    p = Path(model_path).expanduser()
    if p.is_dir():
        raise CliError(f"{model_path} is a folder, not a model file", USAGE)
    if not p.is_file():
        raise CliError(f"no such model file: {model_path}", USAGE)
    try:
        return ws.open_model(p)["model_id"]
    except WorkspaceError as exc:
        raise CliError(str(exc), USAGE) from exc
    except Exception as exc:  # unreadable / corrupt file
        raise CliError(f"cannot read {model_path}: {exc}", USAGE) from exc


def issues_for(ws: Any, model_id: str) -> list[Any]:
    """The model's errors and warnings, without the warnings it ignores."""
    from raptor.api.validate import issues, split_ignored
    rbd = ws.get(model_id).rbd
    return split_ignored(issues(rbd), rbd)[0]


def require_runnable(ws: Any, model_id: str, strict: bool = False) -> list[str]:
    """Raise CliError if the model has errors; return warning texts.

    A shape the engine refuses on purpose (`UnrunnableModel`) is exit 4;
    ordinary validation errors are exit 3."""
    # One validation, read twice: it loads the model into the engine, which
    # is seconds on a large model.
    found = issues_for(ws, model_id)
    errors = [i for i in found if i.severity == "error"]
    warns = [str(i) for i in found if i.severity == "warning"]
    if errors:
        raise invalid_model(errors)
    if strict and warns:
        raise CliError(
            f"the model has {len(warns)} warning(s) (--strict):\n"
            + "\n".join(warns), INVALID)
    return warns


def invalid_model(errors: list[Any]) -> CliError:
    """The error that names a model's validation errors, with its exit code
    (see `require_runnable`)."""
    text = "\n".join(str(e) for e in errors)
    return CliError(f"the model has {len(errors)} error(s):\n{text}",
                    REFUSED if all(_is_refusal(e) for e in errors) else INVALID)


def _is_refusal(issue: Any) -> bool:
    msg = getattr(issue, "message", "")
    return "cannot be run" in msg or "is refused" in msg


def emit_json(obj: Any, dest: str | None, *, indent: int | None = 2) -> None:
    """Write JSON to `dest` ("-" or None = stdout)."""
    # `_scrub` also expands a lazy per-run sequence one row at a time, so a
    # long run's result is never held as one list of full rows.
    text = json.dumps(_scrub(obj), indent=indent, default=str,
                      allow_nan=False)
    if dest in (None, "-"):
        sys.stdout.write(text + "\n")
        return
    write_text(Path(dest), text + "\n")


def _scrub(obj: Any) -> Any:
    """NaN/Infinity are not JSON; they become null."""
    if isinstance(obj, float) and (obj != obj or obj in (float("inf"), float("-inf"))):
        return None
    if isinstance(obj, dict):
        return {k: _scrub(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_scrub(v) for v in obj]
    if isinstance(obj, Sequence) and not isinstance(obj, (str, bytes)):
        return [_scrub(v) for v in obj]
    return obj


@contextlib.contextmanager
def writing(path: str | Path) -> Iterator[None]:
    """Around code that writes `path`: a failure to write is exit 6."""
    try:
        yield
    except OSError as exc:
        raise CliError(f"cannot write {path}: {exc}", OUTPUT) from exc


def write_text(path: Path, text: str) -> None:
    write_bytes(path, text.encode("utf-8"))


def write_bytes(path: Path, data: bytes) -> None:
    """Write an output file in one step, so a full disk or a crash leaves the
    previous file whole. Exit 6 when it cannot be written."""
    from raptor.core.atomic_io import atomic_write
    path = Path(path).expanduser()
    with writing(path):
        path.parent.mkdir(parents=True, exist_ok=True)
        if (str(path).startswith(("/dev/", "/proc/"))
                or (path.exists() and not path.is_file())):
            # /dev/stdout, a named pipe: there is nothing to replace
            with path.open("wb") as handle:
                handle.write(data)
        else:
            atomic_write(path, data)


@contextlib.contextmanager
def staged_output(path: str | Path) -> Iterator[Path]:
    """For a writer that opens its own file: yields a temporary path with the
    same name, and puts what was written there at `path` with `write_bytes`
    (in one step; exit 6 when it cannot)."""
    with tempfile.TemporaryDirectory(prefix="raptor-cli-") as tmp:
        staged = Path(tmp) / Path(path).name
        with writing(path):
            yield staged
        write_bytes(Path(path), staged.read_bytes())


def duration_text(seconds: float) -> str:
    """A default time limit as `--timeout` takes it: `10m`."""
    return f"{seconds / 60:g}m"


#: `--timeout` of run, sweep, compare, tables and explain when not given.
RUN_TIMEOUT = duration_text(DEFAULT_CLI_RUN_TIMEOUT_S)


def resolve_metrics(metrics: list[str] | None, known_names: Iterable[str],
                    option: str) -> list[str] | None:
    """The metric names given to `option`, matched to the run's own and
    ignoring case. A run that has none of them is exit 2; one it lacks among
    others is a warning."""
    if not metrics:
        return metrics
    names = list(known_names)
    known = {name.lower(): name for name in names}
    found = [known[m.lower()] for m in metrics if m.lower() in known]
    unknown = [m for m in metrics if m.lower() not in known]
    if unknown:
        listing = ", ".join(names)
        if not found:
            raise CliError(f"{option}: no metric named {', '.join(unknown)}; "
                           f"this run has: {listing}", USAGE)
        eprint(f"warning: {option}: no metric named {', '.join(unknown)} "
               f"(this run has: {listing})")
    return found


def add_cost_lines(ws: Any, entries: list[dict[str, Any]],
                   metrics: list[str] | None, option: str) -> None:
    """Add the cost lines named in `metrics` (`Cost:Crane`) to the summaries
    of `entries`; exit 2 for one that no run has."""
    from raptor.api import cost_lines
    try:
        problems = cost_lines.add_to_summaries(ws, entries, metrics)
    except ValueError as exc:
        raise CliError(f"{option}: {exc}", USAGE) from exc
    if problems and any("summary" in entry for entry in entries):
        raise CliError(f"{option}: {problems[0]}", USAGE)


def out(stream: TextIO | None = None) -> TextIO:
    return stream or sys.stdout


#: `--color`, set once by `main`.
_color_mode = "auto"

#: The word a message opens with -> its terminal colour.
_COLOURS = {"error": "31", "warning": "33", "note": "36"}


def set_color(when: str) -> None:
    global _color_mode                              # noqa: PLW0603
    _color_mode = when


def color_enabled(when: str, stream: TextIO | None = None) -> bool:
    if when == "always":
        return True
    if when == "never" or os.environ.get("NO_COLOR"):
        return False
    return (stream or sys.stderr).isatty()


def painted(message: str, kind: str | None = None) -> str:
    """`message` with its opening "error", "warning" or "note" coloured, or
    all of it as `kind`; unchanged when colour is off. Messages only: the
    results on stdout stay plain, so a script reads the same text."""
    word = kind or message.partition(":")[0].partition(" ")[0]
    colour = _COLOURS.get(word)
    if colour is None or not color_enabled(_color_mode):
        return message
    length = len(message) if kind else len(word)
    return f"\x1b[{colour}m{message[:length]}\x1b[0m{message[length:]}"


def add_run_options(p: Any) -> None:
    """The run-control options shared by run, sweep, compare and estimate."""
    g = p.add_argument_group("run control")
    g.add_argument("-n", "--runs", type=int, metavar="N",
                   help="number of runs (default: the model's)")
    g.add_argument("-t", "--length", type=finite_float, metavar="T",
                   help="run length for a time-terminated run")
    g.add_argument("--stop", metavar="KIND[=VALUE]",
                   help="time | failures=N | cycles=N (default: the model's)")
    g.add_argument("--stats-start", type=finite_float, metavar="T",
                   help="start statistics at T")
    g.add_argument("--seed", type=seed_arg, metavar="N|new",
                   help="salt every random stream: a number repeats a run "
                        "(a GUI run's seed with -j 1 for Cores 1, -j 2 for "
                        "more); 'new' draws one and reports it (default: "
                        "the model's saved seed, else Raptor's fixed table; "
                        "a model saved with a new seed each run gets one from "
                        "'raptor run', and the other commands keep the fixed "
                        "table so that they can be repeated)")
    g.add_argument("--block-streams", choices=("model", "separate"),
                   dest="block_streams",
                   help="separate: every block that shares a random stream "
                        "gets its own for this run, as the GUI's Run panel "
                        "Streams option (the model file is not changed); "
                        "model: the blocks' own (default: the model's "
                        "saved choice)")
    g.add_argument("-j", "--jobs", type=job_count, default=1, metavar="N",
                   help="parallel workers (default 1; N>1 is reproducible "
                        "but not draw-identical to 1)")
    g.add_argument("--timeout", metavar="DURATION", default=RUN_TIMEOUT,
                   help="give up after DURATION, e.g. 90s, 10m "
                        f"(default {RUN_TIMEOUT}); "
                        "partial results are kept. The limit is for the whole "
                        "of a 'raptor sweep', and for each model of a "
                        "'raptor compare'")
    g.add_argument("--analysis", metavar="LIST",
                   help="weak,cost,capacity (replaces the model's setting); "
                        "'none' clears all")
    g.add_argument("--precision", metavar="P",
                   help="run until the watched metric's relative half-width "
                        "is P, e.g. 10%% or 0.1 (implies growing batches; "
                        "ignores --runs). Only 'raptor run' has it; the other "
                        "commands refuse it")
    g.add_argument("--precision-metric", default="system.ao", metavar="NAME",
                   help="metric watched by --precision (default system.ao; a "
                        "probability is watched as 1 - value, a time as itself)")
    g.add_argument("--min-trials", type=int, default=50, metavar="N",
                   help="first --precision batch (default 50)")
    g.add_argument("--max-trials", type=int, default=20000, metavar="N",
                   help="most --precision may run (default 20000)")
    g.add_argument("--precision-batch", type=int, default=50, metavar="N",
                   help="smallest --precision step (default 50)")
    g.add_argument("--precision-confidence", type=float, default=0.95, metavar="C",
                   help="confidence of the --precision interval (default 0.95)")
    g.add_argument("--importance", metavar="MODE",
                   choices=IMPORTANCE_MODES,
                   help="IEC 61078 Annex D importance measures estimated by "
                        "re-simulation: improvement (RRW, Vesely-Fussell), "
                        "risk (RAW), both (adds Birnbaum). Costs one extra "
                        "batch per block, two for 'both'")
    g.add_argument("--weak-type", metavar="TYPE",
                   choices=("availability", "dependability", "reliability"),
                   help="weak-link analysis type")
    add_set_options(p)


def add_set_options(p: Any) -> None:
    """--set, --set-file and --save-model, which `apply_run_options` reads."""
    s = p.add_argument_group("changing parameters (a copy; the model file is "
                             "untouched unless --save-model)")
    s.add_argument("-s", "--set", action="append", default=[],
                   metavar="PATH=VALUE", dest="sets",
                   help="change one field, repeatable; see 'raptor help "
                        "set-paths'")
    s.add_argument("--set-file", metavar="FILE",
                   help="many PATH=VALUE lines (or a TOML/JSON table)")
    s.add_argument("--save-model", metavar="PATH",
                   help="also write the changed model to PATH")


def parse_duration(text: str) -> float:
    """`90`, `90s`, `10m`, `2h` -> seconds."""
    t = text.strip().lower()
    mult = {"s": 1, "m": 60, "h": 3600}
    try:
        seconds = (float(t[:-1]) * mult[t[-1]] if t and t[-1] in mult
                   else float(t))
    except ValueError:
        raise CliError(f"bad duration {text!r}; use e.g. 90s, 10m, 2h",
                       USAGE) from None
    if not math.isfinite(seconds) or seconds <= 0:
        raise CliError(f"bad duration {text!r}: give a time above 0, "
                       "e.g. 90s, 10m, 2h", USAGE)
    return seconds


def load_set_file(path: str) -> list[str]:
    """PATH=VALUE lines, or a TOML/JSON mapping of path -> value."""
    p = Path(path).expanduser()
    if not p.is_file():
        raise CliError(f"no such file: {path}", USAGE)
    text = p.read_text(encoding="utf-8")
    suffix = p.suffix.lower()
    try:
        if suffix == ".json":
            data = json.loads(text)
        elif suffix == ".toml":
            import tomllib
            data = tomllib.loads(text)
        else:
            return [ln.strip() for ln in text.splitlines()
                    if ln.strip() and not ln.strip().startswith("#")]
    except Exception as exc:
        raise CliError(f"cannot parse {path}: {exc}", USAGE) from exc
    if not isinstance(data, dict):
        raise CliError(f"{path} must be a table of PATH = VALUE", USAGE)
    # Top-level keys are paths ("block:Pump_A.fail_dist" = "weibull"); a
    # table such as [system] contributes "system.<key>".
    flat: list[str] = []
    for key, val in data.items():
        if isinstance(val, dict):
            flat.extend(f"{key}.{k}={_toml_value(v)}" for k, v in val.items())
        else:
            flat.append(f"{key}={_toml_value(val)}")
    return flat


def _toml_value(v: Any) -> str:
    if isinstance(v, list):
        return ",".join(str(x) for x in v)
    if isinstance(v, bool):
        return "true" if v else "false"
    return str(v)


def apply_together(ws: Any, model_id: str, texts: list[str], *,
                   label: str = "") -> list[dict]:
    """Apply PATH=VALUE texts as one edit; CliError (exit 2) if refused.

    One batch: the input rules are checked once, when every value is in, so
    a dependency mix (dep_nothing + dep_fail + ...) that adds up to 100 only
    together is accepted. Checked field by field, the first value on its own
    never adds up. A mistake in one assignment (an unknown name, a value out
    of range) is still reported against that assignment."""
    from raptor.api import paths
    changes: list[dict] = []
    if not texts:
        return changes
    try:
        with ws.batch(model_id):
            # A distribution and its parameters stay one group
            # (`fail_dist=weibull fail_params=1.5,500`): one at a time, the
            # new law was checked against the old law's parameters.
            for group in paths.assignment_groups(texts):
                try:
                    changes.extend(paths.apply_group(ws, model_id, group))
                except Exception as exc:  # PathError / BuildError / ...
                    raise CliError(f"{label}{' '.join(group)!r}: {exc}",
                                   USAGE) from exc
    except CliError:
        raise
    except Exception as exc:              # refused at the batch's one save
        from raptor.core.input_rules import InputRuleViolation, refusal_text
        why = (refusal_text(exc.violations, limit=5)     # not every block
               if isinstance(exc, InputRuleViolation) else exc)
        named = (", ".join(repr(t) for t in texts) if len(texts) <= 4
                 else f"{len(texts)} changes together")
        raise CliError(f"{label}{named}: {why}", USAGE) from exc
    return changes


def refuse_archive(path: str) -> None:
    """An `.rbdz` holds saved results that belong to the model as it was, so
    the commands that change a model do not write one. Call this before any
    work: `optimise --apply` found out only after the whole study."""
    if Path(path).suffix.lower() == ".rbdz":
        raise CliError(
            f"cannot write {path}: an .rbdz cannot be changed here; convert "
            "it first (raptor convert MODEL.rbdz MODEL.rbds)", USAGE)


def warn_cut_short(results: list[dict[str, Any]], timeout: str) -> bool:
    """Say on stderr that `--timeout` cut a batch short; True when it did."""
    short = [r for r in results if r.get("truncated")]
    skipped = [r for r in results if r.get("skipped")]
    if not short and not skipped:
        return False
    parts = [f"{r['label'] or 'the model'} ran {r.get('num_runs')} of "
             f"{r.get('requested_runs')} trials" for r in short]
    if skipped:
        parts.append(f"{len(skipped)} of {len(results)} did not run")
    eprint(f"warning: partial results: --timeout {timeout} ran out; "
           + ", ".join(parts))
    return True


def refuse_precision(args: Any, command: str) -> None:
    """`--precision` sizes one batch, so only `raptor run` has it. The other
    commands that share the run options took it and ignored it."""
    if getattr(args, "precision", None):
        raise CliError(
            f"--precision works with 'raptor run' only; give 'raptor "
            f"{command}' a number of trials with --runs", USAGE)


def save_model_back(ws: Any, model_id: str, path: str, *,
                    in_place: bool) -> None:
    """Write an edited model back to the file the user named.

    The one way a command writes over a model, so the temp-then-replace rule,
    the archive refusal and the versions kept inside an .rbds cannot drift
    between commands: five of them had their own copy, and each deleted the
    versions. The target is resolved first: replacing a symlink's path would
    leave its real target stale.
    """
    if not in_place:
        return
    refuse_archive(path)
    source = Path(path).expanduser()
    fmt = "rbd" if source.suffix.lower() == ".rbd" else "rbds"
    target = source.resolve()
    temp = target.with_name(target.stem + ".raptor-tmp" + target.suffix)
    try:
        _replace_model(ws, model_id, target, temp, fmt)
    except OSError as exc:
        temp.unlink(missing_ok=True)
        raise CliError(f"cannot write {path}: {exc}", OUTPUT) from exc


def _replace_model(ws: Any, model_id: str, target: Path, temp: Path,
                   fmt: str) -> None:
    result = ws.save_model_as(model_id, str(temp), fmt=fmt,
                              file_name=target.name)
    if fmt == "rbds":
        # An ordinary save keeps the versions inside the file. The export
        # above deliberately writes a fresh document to the temp path, so
        # carry the original file's versions across before replacing it.
        from raptor.api import history
        history.copy_history(str(target), str(result["path"]))
    Path(result["path"]).replace(target)
    if fmt == "rbds":
        # Complete a legacy migration now that the real file holds the
        # copies; an unreadable old entry stays where it is.
        try:
            from raptor.api import history
            history.migrate_legacy(str(target))
        except Exception:  # noqa: BLE001 - the edit itself succeeded
            pass


def check_play_path(path: str | None) -> None:
    """Refuse a wrong name before the simulation, not after it."""
    if path and not path.lower().endswith((".html", ".htm")):
        raise CliError("--play writes a web page: give a PATH ending in .html",
                       USAGE)
