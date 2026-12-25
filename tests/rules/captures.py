"""What the original Raptor 7 printed for each case, and how to add more.

    python -m tests.rules.captures write DIR    write every case as DIR/<name>.rbd
    python -m tests.rules.captures store DIR    file DIR/<name>/{events,endofrun,final}.txt here

`README.md` says how to get those three files from Raptor 7. No test runs
Raptor 7: they read the filed text.
"""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).parent / "raptor7"
REPORTS = ("events", "endofrun", "final")


def _mark(report: str) -> str:
    return f"=== {report} ==="


def comparable(text: str) -> list[str]:
    """A report's lines without spacing, title, run marker, or the sections
    RAPTOR Studio adds after the ones Raptor 7 has."""
    lines = (" ".join(line.split()) for line in text.split("***EXTENDED_RESULTS***")[0].splitlines())
    return [line for line in lines
            if line and "Begin_Run" not in line
            and not line.startswith(("Event_Log for", "End_Of_Run Report for", "Final_Results_Report for"))]


def load(name: str) -> dict[str, list[str]]:
    """The three filed reports for one case, ready to compare."""
    rest = (HERE / f"{name}.txt").read_text(encoding="utf-8")
    reports = {}
    for report in reversed(REPORTS):
        rest, _, text = rest.partition(_mark(report) + "\n")
        reports[report] = comparable(text)
    return reports


def write(folder: Path) -> None:
    """Write every case as a file Raptor 7 can open."""
    from raptor.api.build import build_from_spec
    from raptor.core.fileio.builder import save

    from .cases import CASES
    folder.mkdir(parents=True, exist_ok=True)
    for case in CASES:
        save(build_from_spec(case.spec), str(folder / f"{case.name}.rbd"))


def store(folder: Path) -> None:
    """File the reports found in *folder*, one text file per case."""
    HERE.mkdir(exist_ok=True)
    for source in sorted(path for path in folder.iterdir() if path.is_dir()):
        parts = []
        for report in REPORTS:
            lines = (source / f"{report}.txt").read_text(encoding="latin-1").splitlines()
            # The first line is a title holding the file name and the date.
            body = "\n".join(line.rstrip() for line in lines[1:]).strip("\n")
            parts.append(f"{_mark(report)}\n{body}\n")
        (HERE / f"{source.name}.txt").write_text("\n".join(parts), encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] not in ("write", "store"):
        sys.exit(__doc__)
    {"write": write, "store": store}[sys.argv[1]](Path(sys.argv[2]))
