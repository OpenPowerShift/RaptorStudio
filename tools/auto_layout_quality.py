#!/usr/bin/env python3
"""Record how good Auto Layout's drawings are (tests/data/auto_layout_quality.json).

`tests/unit/test_auto_layout_corpus.py` lays out every model of the repository
and some larger made-up ones, and fails when a drawing has more faults or
crossings than recorded here. After a change that makes drawings better, or
one whose effect you have looked at and accept, record the new counts:

    QT_QPA_PLATFORM=offscreen python tools/auto_layout_quality.py --write

Without --write it prints what changed and exits 1 if anything did.
"""
from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests.unit.layout_drawings import GENERATED, QUALITY, drawings, models


def _measured(name: str) -> dict[str, dict[str, int]]:
    from PySide6.QtWidgets import QApplication
    _app = QApplication.instance() or QApplication([])
    return {key: dict(sorted(counts.items()))
            for key, counts in drawings(name) if counts}


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--write", action="store_true", help="record the counts")
    parser.add_argument("-j", "--jobs", type=int, default=4)
    args = parser.parse_args()
    now: dict[str, dict[str, int]] = {}
    with ProcessPoolExecutor(args.jobs) as pool:
        for found in pool.map(_measured, [*GENERATED, *models()]):
            now.update(found)
    before = json.loads(QUALITY.read_text()) if QUALITY.exists() else {}
    changed = sorted(k for k in {*now, *before} if now.get(k) != before.get(k))
    for key in changed:
        print(f"{key}: {before.get(key, {})} -> {now.get(key, {})}")
    print(f"{len(changed)} drawing(s) changed, {len(now)} with a count")
    if args.write:
        lines = (f"{json.dumps(k)}: {json.dumps(now[k])}" for k in sorted(now))
        QUALITY.write_text("{\n" + ",\n".join(lines) + "\n}\n")
        return 0
    return 1 if changed else 0


if __name__ == "__main__":
    raise SystemExit(main())
