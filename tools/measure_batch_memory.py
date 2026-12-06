#!/usr/bin/env python3
"""Measure a batch's retained per-run memory: list vs RunBatch.

Before #463 the engine appended every run's ``RunReportData`` to a list, so
a batch kept every run's per-element maps. ``RunBatch`` keeps a compact
system-level row and spools the detail; this script measures the difference
on a real model or a synthetic large one.

    python tools/measure_batch_memory.py --blocks 900 --runs 10
    python tools/measure_batch_memory.py --model tests/golden/Hierarchy1-7/input.rbd
"""
from __future__ import annotations

import argparse
import gc
import tracemalloc
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]


def synthetic(blocks: int, length: float = 100.0, reliable: bool = True):
    """A series chain of `blocks` blocks: enough per-element maps to see.

    `reliable` uses a Fixed, effectively infinite life, so a long horizon
    measures the batch's retained figures rather than failure processing.
    """
    from raptor.api.build import build_from_spec

    block_rows = [{"name": f"B{i}", "id": 10 + i} for i in range(blocks)]
    if reliable:
        block_rows = [{**row, "fail_dist": 19,
                       "fail_params": [1e12, 0.0, 0.0]}
                      for row in block_rows]
    nodes = [{"id": 1, "name": "Start", "type": "start"},
             {"id": 2, "name": "End", "type": "end"}]
    links = [{"from": "Start", "to": "B0"}]
    links += [{"from": f"B{i}", "to": f"B{i + 1}"} for i in range(blocks - 1)]
    links += [{"from": f"B{blocks - 1}", "to": "End"}]
    return build_from_spec({
        "name": "Large", "blocks": block_rows, "nodes": nodes, "links": links,
        "system": {"term_condition": length, "num_runs": 1,
                   "units": "hours"}}, auto_layout=False)


def _measure(kind: str, rbd: Any, runs: int) -> tuple[float, float, int, int]:
    from raptor.core.engine.run_figures import RunBatch
    from raptor.core.engine.runner import run_simulation_with_reports

    gc.collect()
    tracemalloc.start()
    if kind == "list":
        sink: Any = []
        run_simulation_with_reports(rbd, num_runs=runs, report_sink=sink,
                                    collect_logs=False, date="measure")
        spool = 0
    else:
        sink = RunBatch()
        run_simulation_with_reports(rbd, num_runs=runs, report_sink=sink,
                                    collect_logs=False, date="measure")
        spool = sink.size_bytes()
    gc.collect()
    current, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    rows = len(sink)
    if isinstance(sink, RunBatch):
        sink.close()
    return current, peak, rows, spool


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path,
                        help="a .rbd/.rbds model (default: synthetic 900 blocks)")
    parser.add_argument("--blocks", type=int, default=900,
                        help="synthetic blocks when --model is omitted")
    parser.add_argument("--runs", type=int, default=10)
    parser.add_argument("--length", type=float, default=100.0,
                        help="synthetic run length in the model's units")
    parser.add_argument("--failing", action="store_true",
                        help="let synthetic blocks fail (default: reliable)")
    args = parser.parse_args()

    if args.model is not None:
        from raptor.core.fileio.model_file import load_model_file
        rbd = load_model_file(args.model)
        label = str(args.model)
    else:
        rbd = synthetic(args.blocks, args.length, not args.failing)
        label = (f"synthetic {args.blocks}-block chain, "
                 f"{args.length:g} time units a run")

    print(f"{label}, {args.runs} runs")
    print(f"{'sink':10s} {'retained':>10s} {'per run':>10s} {'peak':>10s} {'spool':>9s}")
    for kind in ("list", "batch"):
        retained, peak, rows, spool = _measure(kind, rbd, args.runs)
        print(f"{kind:10s} {retained / 1e6:8.2f} MB "
              f"{retained / rows / 1e3:8.1f} KB {peak / 1e6:8.2f} MB "
              f"{spool / 1e6:7.2f} MB")


if __name__ == "__main__":
    main()
