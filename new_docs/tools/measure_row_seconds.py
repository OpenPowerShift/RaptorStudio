"""Measure how long each simulation behind `check_numbers.py` takes on one core.

    .venv/bin/python new_docs/tools/measure_row_seconds.py [-j 6]

Writes `row_seconds.json`, which CI uses to share the rows evenly between its
`long-checks` jobs. Run it when those jobs stop taking about the same time, for
example after a chapter with slow new models. It runs a few trials of each row
and scales up, so it takes a few minutes. No test depends on the figures.
"""
from __future__ import annotations

import argparse
import json
import multiprocessing
import os
import time
from concurrent.futures import ProcessPoolExecutor

import check_numbers

#: Stop adding trials once a sample has run this long.
SAMPLE_SECONDS = 4.0


def seconds(rows: list) -> tuple[str, float]:
    from raptor.core.engine.runner import run_simulation_with_reports
    from raptor.core.fileio.rbds import load_rbds

    name, runs, overrides = rows[0][0], rows[0][4], rows[0][6] if len(rows[0]) > 6 else None
    rbd = load_rbds(os.path.join(check_numbers.MODELS, name))
    if overrides:
        check_numbers._apply_overrides(rbd, overrides)
    runs = runs or int(float(rbd.sections["SYSTEM_DATA"].rows[0]["NumRuns"]))
    trials = min(runs, 2)
    while True:
        start = time.process_time()
        run_simulation_with_reports(rbd, trials, collect_logs=False)
        took = time.process_time() - start
        if took >= SAMPLE_SECONDS or trials >= runs:
            return check_numbers.row_key(rows), round(took * runs / trials, 1)
        trials = min(runs, trials * 3)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("-j", "--jobs", type=int, default=6, help="simulations side by side")
    groups = [rows for _label, rows in check_numbers.groups()]
    context = multiprocessing.get_context("spawn")
    with ProcessPoolExecutor(parser.parse_args().jobs, mp_context=context) as pool:
        found = dict(pool.map(seconds, groups))
    with open(check_numbers.ROW_SECONDS, "w", encoding="utf-8") as fh:
        json.dump(dict(sorted(found.items())), fh, indent=1)
        fh.write("\n")
    print(f"{len(found)} rows, {sum(found.values()):.0f} seconds in all")


if __name__ == "__main__":
    main()
