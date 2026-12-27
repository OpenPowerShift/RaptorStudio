#!/usr/bin/env python3
"""Break the engine on purpose, one small fault at a time, and see which tests notice.

    python tools/fault_trial.py nodes pool -n 60 -j 8 --json faults.json

For each fault:

1. `tests/rules` runs. If it fails, the small cases catch the fault.
2. If not, three more run: the files in `tests/unit` that import the module,
   `tests/behaviour`, and the snapshot models (`engine_snapshot.py`) that reach
   the changed line, quickest first, until one moves.

So the report shows what the small cases miss and who catches it instead. A
fault that only a snapshot model catches names a missing case. A fault that
nothing catches is either a gap or a change that makes no difference; read it.

Nothing on disk is changed. Each trial is its own process, which loads the
altered module from a temporary file. A trial that hangs or fills its memory
is stopped and counts as caught.
"""
from __future__ import annotations

import argparse
import ast
import importlib.abc
import importlib.util
import json
import os
import random
import re
import subprocess
import sys
import tempfile
import time
from collections import Counter
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parent.parent
ENGINE = REPO / "raptor" / "core" / "engine"
CACHE = Path(tempfile.gettempdir()) / "raptor-fault-trial"
#: These check the captured corpus and the imports, not what the engine does.
NOT_BEHAVIOUR = ("test_b_behaviour_coverage.py", "test_b_state_coverage.py", "test_no_legacy.py")
MEMORY = 3 * 1024 ** 3

SWAPS = {ast.Lt: "<=", ast.LtE: "<", ast.Gt: ">=", ast.GtE: ">", ast.Eq: "!=", ast.NotEq: "==",
         ast.Is: "is not", ast.IsNot: "is", ast.In: "not in", ast.NotIn: "in",
         ast.Add: "-", ast.Sub: "+", ast.Mult: "/", ast.Div: "*"}


@dataclass
class Fault:
    """One change to one line."""
    module: str
    line: int
    before: str
    after: str
    start: int = field(repr=False)
    end: int = field(repr=False)
    rules: str = ""
    unit: str = ""
    behaviour: str = ""
    snapshot: str = ""


def _change(node: ast.AST, text) -> str | None:  # noqa: PLR0911 - one return per kind of fault
    """What to put in this node's place, if this tool can break it."""
    match node:
        case ast.Compare(left=left, ops=[op], comparators=[right]) if type(op) in SWAPS:
            return f"{text(left)} {SWAPS[type(op)]} {text(right)}"
        case ast.BinOp(left=left, op=op, right=right) if type(op) in SWAPS:
            return f"({text(left)}) {SWAPS[type(op)]} ({text(right)})"
        case ast.AugAssign(target=target, op=ast.Add() | ast.Sub() as op, value=value):
            return f"{text(target)} {'-=' if isinstance(op, ast.Add) else '+='} {text(value)}"
        case ast.BoolOp(op=op, values=values):
            word = " or " if isinstance(op, ast.And) else " and "
            return "(" + word.join(f"({text(value)})" for value in values) + ")"
        case ast.UnaryOp(op=ast.Not(), operand=operand):
            return f"bool({text(operand)})"
        case ast.Constant(value=bool() as value):
            return str(not value)
        case ast.Constant(value=int() | float() as value):
            return repr(value + 1)
        case ast.Expr(value=ast.Call()):
            return "None"
        case ast.Continue() | ast.Break():
            return "pass"
    return None


def _parts(node: ast.AST) -> list[ast.AST]:
    """The code inside a node. Messages, type hints and defaults are not engine rules."""
    if isinstance(node, (ast.Raise, ast.Assert, ast.JoinedStr, ast.Import, ast.ImportFrom)):
        return []
    if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
        return list(node.body)
    if isinstance(node, ast.AnnAssign):
        return [node.value] if node.value is not None else []
    return list(ast.iter_child_nodes(node))


def find_faults(module: str) -> list[Fault]:
    """Every fault this tool can make in one engine module."""
    source = (ENGINE / f"{module}.py").read_bytes()
    starts = [0]
    for line in source.splitlines(keepends=True):
        starts.append(starts[-1] + len(line))

    def span(node: Any) -> slice:
        return slice(starts[node.lineno - 1] + node.col_offset,
                     starts[node.end_lineno - 1] + node.end_col_offset)

    def text(node: ast.AST) -> str:
        return source[span(node)].decode()

    found: list[Fault] = []
    waiting: list[Any] = [part for part in ast.parse(source).body
                              if isinstance(part, (ast.FunctionDef, ast.ClassDef))]
    while waiting:
        node = waiting.pop()
        after = _change(node, text)
        if after is not None:
            where = span(node)
            found.append(Fault(module, node.lineno, text(node), after, where.start, where.stop))
        waiting += _parts(node)
    return sorted(found, key=lambda fault: (fault.start, fault.end))


def altered(fault: Fault) -> bytes:
    source = (ENGINE / f"{fault.module}.py").read_bytes()
    return source[:fault.start] + fault.after.encode() + source[fault.end:]


# ---- The child process: one suite, with one module replaced -----------------

class _Swap(importlib.abc.MetaPathFinder):
    def __init__(self, name: str, path: str) -> None:
        self.name, self.path = name, path

    def find_spec(self, name, path=None, target=None):
        if name == self.name:
            return importlib.util.spec_from_file_location(name, self.path)
        return None


def _child(suite: str, module: str, path: str, keys: list[str]) -> int:
    """Exit 0 if the suite notices nothing, 1 if it does."""
    try:
        import resource
        resource.setrlimit(resource.RLIMIT_AS, (MEMORY, MEMORY))
    except (ImportError, ValueError):
        pass  # Windows, or a lower limit already set: the time limit remains.
    sys.path[:0] = [str(REPO), str(REPO / "tools")]
    if module:
        sys.meta_path.insert(0, _Swap(f"raptor.core.engine.{module}", path))
    if suite == "snapshot":
        import engine_snapshot
        want = engine_snapshot.read_snapshot()
        for key in keys:
            if engine_snapshot.snapshot_entry(key) != want[key]:
                print(key)
                return 1
        return 0
    import pytest
    if suite == "unit":
        return int(pytest.main(["-q", "-x", "-p", "no:cacheprovider", "-p", "no:xdist",
                                "--no-header", *unit_files(module)]) != 0)
    skipped = [f"--ignore=tests/behaviour/{name}" for name in NOT_BEHAVIOUR]
    return int(pytest.main(["-q", "-x", "-p", "no:cacheprovider", "-p", "no:xdist",
                            "--no-header", f"tests/{suite}", *skipped]) != 0)


def unit_files(module: str) -> list[str]:
    """The unit tests that import this engine module by name."""
    imports = re.compile(rf"raptor\.core\.engine\.{module}\b|raptor\.core\.engine import .*\b{module}\b")
    return [str(path.relative_to(REPO)) for path in sorted((REPO / "tests" / "unit").glob("*.py"))
            if imports.search(path.read_text(encoding="utf-8"))]


def _reach(key: str) -> dict:
    """How long one snapshot model takes and which engine lines it runs."""
    sys.path[:0] = [str(REPO), str(REPO / "tools")]
    import engine_snapshot
    lines: dict[str, set[int]] = {}
    watch = sys.monitoring

    def seen(code, line):
        where = Path(code.co_filename)
        if where.parent == ENGINE:
            lines.setdefault(where.stem, set()).add(line)
        return watch.DISABLE

    watch.use_tool_id(watch.COVERAGE_ID, "fault_trial")
    watch.register_callback(watch.COVERAGE_ID, watch.events.LINE, seen)
    watch.set_events(watch.COVERAGE_ID, watch.events.LINE)
    began = time.perf_counter()
    engine_snapshot.snapshot_entry(key)
    seconds = time.perf_counter() - began
    watch.set_events(watch.COVERAGE_ID, 0)
    watch.free_tool_id(watch.COVERAGE_ID)
    watch.restart_events()
    return {"seconds": seconds, "lines": {name: sorted(found) for name, found in lines.items()}}


def reach_map(workers: int) -> dict[str, dict]:
    """`_reach` for every snapshot model, kept until the engine changes."""
    from concurrent.futures import ProcessPoolExecutor
    from hashlib import sha256
    sys.path.insert(0, str(REPO / "tools"))
    import engine_snapshot
    stamp = sha256(b"".join(p.read_bytes() for p in sorted(ENGINE.glob("*.py")))).hexdigest()[:12]
    CACHE.mkdir(exist_ok=True)
    store = CACHE / f"reach-{stamp}.json"
    if not store.exists():
        keys = [key for key, entry in engine_snapshot.read_snapshot().items() if "error" not in entry]
        with ProcessPoolExecutor(workers) as pool:
            store.write_text(json.dumps(dict(zip(keys, pool.map(_reach, keys)))))
    return json.loads(store.read_text())


# ---- The trial ---------------------------------------------------------------

def attempt(fault: Fault, suite: str, limit: float, keys: Sequence[str] = ()) -> str:
    """"missed", or how the suite noticed."""
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / f"{fault.module}.py"
        path.write_bytes(altered(fault))
        command = [sys.executable, __file__, "--child", suite, fault.module, str(path), *keys]
        try:
            done = subprocess.run(command, cwd=REPO, capture_output=True, text=True, timeout=limit,
                                  env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
        except subprocess.TimeoutExpired:
            return "caught: did not finish"
    if done.returncode == 0:
        return "missed"
    failed = [line for line in done.stdout.splitlines() if line.startswith(("FAILED", "ERROR", "tests/"))]
    return "caught: " + (failed[0].split(" - ")[0] if failed else "stopped with an error")[:140]


def snapshot_keys(fault: Fault, reach: dict[str, dict], budget: float) -> list[str]:
    """The models that run the changed line, quickest first, up to *budget* seconds."""
    chosen: list[str] = []
    spent = 0.0
    for key, entry in sorted(reach.items(), key=lambda item: item[1]["seconds"]):
        if fault.line in entry["lines"].get(fault.module, ()):
            spent += entry["seconds"]
            if spent > budget and chosen:
                break
            chosen.append(key)
    return chosen


def trial(faults: list[Fault], workers: int, budget: float) -> None:
    with ThreadPoolExecutor(workers) as pool:
        for fault, answer in zip(faults, pool.map(lambda f: attempt(f, "rules", 60), faults)):
            fault.rules = answer
    left = [fault for fault in faults if fault.rules == "missed"]
    print(f"tests/rules caught {len(faults) - len(left)} of {len(faults)}", flush=True)
    reach = reach_map(workers)

    def rest(fault: Fault) -> None:
        keys = snapshot_keys(fault, reach, budget)
        fault.snapshot = attempt(fault, "snapshot", budget * 4 + 30, keys) if keys else "no model reaches it"
        fault.behaviour = attempt(fault, "behaviour", 300)
        fault.unit = attempt(fault, "unit", 300) if unit_files(fault.module) else "no file imports it"

    with ThreadPoolExecutor(workers) as pool:
        list(pool.map(rest, left))


def sound() -> bool:
    """Whether the rule cases pass on the engine as it is."""
    return subprocess.run([sys.executable, __file__, "--child", "rules", "", ""], cwd=REPO,
                          capture_output=True, check=False).returncode == 0


def verdict(fault: Fault) -> str:
    if fault.rules != "missed":
        return "rules"
    for suite in ("unit", "behaviour", "snapshot"):
        if getattr(fault, suite).startswith("caught"):
            return suite
    return "nothing"


def report(faults: list[Fault]) -> None:
    print("\nFirst caught by:")
    modules = sorted({fault.module for fault in faults})
    table = Counter((fault.module, verdict(fault)) for fault in faults)
    columns = ["rules", "unit", "behaviour", "snapshot", "nothing"]
    print(f"{'':15}" + "".join(f"{name:>12}" for name in columns))
    for module in modules:
        print(f"{module:15}" + "".join(f"{table[module, name]:12}" for name in columns))
    for name in reversed(columns[1:]):
        print(f"\nMissed by the rule cases, caught by {name}:")
        for fault in faults:
            if verdict(fault) == name:
                change = " ".join(f"{fault.before}  ->  {fault.after}".split())
                print(f"  {fault.module}.py:{fault.line}  {change[:150]}")


def main() -> int:
    if sys.argv[1:2] == ["--child"]:
        return _child(sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5:])
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("modules", nargs="+", help="engine modules, for example nodes or pool")
    ap.add_argument("-n", "--sample", type=int, default=60, help="faults per module (0 = all)")
    ap.add_argument("-j", "--workers", type=int, default=4)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--budget", type=float, default=20.0, help="seconds of snapshot models per fault")
    ap.add_argument("--json", type=Path)
    a = ap.parse_args()
    faults: list[Fault] = []
    for module in a.modules:
        found = find_faults(module)
        chosen = found if not a.sample else random.Random(a.seed).sample(found, min(a.sample, len(found)))
        print(f"{module}: trying {len(chosen)} of {len(found)} possible faults", flush=True)
        faults += sorted(chosen, key=lambda fault: fault.start)
    if not sound():
        print("tests/rules fails before any fault is made; fix that first")
        return 2
    trial(faults, a.workers, a.budget)
    if not sound():
        print("tests/rules now fails without a fault, so this result means nothing. "
              "Do not edit the repository during a trial; run it in a worktree.")
        return 2
    report(faults)
    if a.json:
        a.json.write_text(json.dumps([asdict(f) | {"verdict": verdict(f)} for f in faults], indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
