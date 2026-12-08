#!/usr/bin/env python3
"""Migrate `.rbds` models to the fixed drawing grid.

    python tools/migrate_fixed_grid.py new_docs/models --write
    python tools/migrate_fixed_grid.py one.rbds --dry-run
    python tools/migrate_fixed_grid.py one.rbds --write --relayout

Opening a model in RAPTOR Studio already converts it; this tool does the
same for files or folders without opening them. By default each position
is converted to the fixed scale so the drawing looks exactly as it did.
`--relayout` instead re-lays every hierarchy level on the fixed 2.5-unit
pitch and removes routing points. A migration marker is written so a file
is migrated once.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from raptor.api.fixed_grid import (  # noqa: E402
    is_migrated, migrate_rbd,
)
from raptor.core.fileio.model_file import load_model_file  # noqa: E402
from raptor.core.fileio.rbds import (  # noqa: E402
    read_saved_results, render_for_save, with_results, write_saved_text,
)


def _models(targets: list[str]) -> list[Path]:
    out: list[Path] = []
    for raw in targets:
        path = Path(raw)
        if path.is_dir():
            out.extend(sorted(path.rglob("*.rbds")))
        elif path.suffix.lower() in (".rbds", ".rbd"):
            out.append(path)
        else:
            print(f"skip (not .rbds/.rbd): {path}", file=sys.stderr)
    return out


def _save_keeping_results(rbd, path: Path) -> None:
    """Write the migrated model, keeping the results the file carries.

    Positions are not simulation data, so results saved with the model are
    still its results after the migration; a plain `save_rbds` would drop
    them."""
    text = render_for_save(rbd)
    save_results, texts = read_saved_results(str(path))
    if texts or save_results:
        text = with_results(text, texts,
                            save_results=save_results or bool(texts))
    write_saved_text(str(path), text)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("targets", nargs="+", help=".rbds files or folders")
    parser.add_argument("--write", action="store_true",
                        help="write the migrated file (default: report only)")
    parser.add_argument("--dry-run", action="store_true",
                        help="count elements without changing positions")
    parser.add_argument("--relayout", action="store_true",
                        help="re-lay every level instead of keeping the "
                             "drawing")
    parser.add_argument("--force", action="store_true",
                        help="re-migrate files that already carry the marker")
    args = parser.parse_args(argv)

    failed = 0
    for path in _models(args.targets):
        try:
            rbd = load_model_file(path)
            if is_migrated(rbd) and not args.force:
                print(f"{path}: already migrated")
                continue
            counts = migrate_rbd(rbd, relayout=args.relayout,
                                 dry_run=args.dry_run, force=args.force)
            total = sum(counts.values())
            action = "would migrate" if (args.dry_run or not args.write) \
                else "migrated"
            print(f"{path}: {action} {total} element(s) "
                  f"({', '.join(f'{k.lower()}={v}' for k, v in counts.items())})")
            if args.write and not args.dry_run:
                if path.suffix.lower() == ".rbd":
                    from raptor.core.fileio.rbd import save_rbd
                    save_rbd(rbd, str(path))
                else:
                    _save_keeping_results(rbd, path)
        except Exception as exc:      # noqa: BLE001 - one bad file, keep going
            failed += 1
            print(f"{path}: FAILED {exc}", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
