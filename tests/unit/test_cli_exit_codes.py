"""A bad metric or model file is exit 2 and an output that cannot be written
is exit 6, whichever command meets it (#743); an output file is replaced in
one step (#739)."""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from raptor.cli import common, exitcodes as X
from raptor.cli.main import main

REPO = Path(__file__).resolve().parents[2]
MOTOR = str(REPO / "tests" / "golden" / "MotorDemo" / "input.rbd")
SOLVABLE = str(REPO / "tests" / "golden" / "Hierarchy1-7" / "input.rbd")

#: Commands that read MODEL, with the least they need to start.
READERS = {
    "run": ["run", "MODEL"], "validate": ["validate", "MODEL"],
    "info": ["info", "MODEL"], "sweep": ["sweep", "MODEL", "--vary", "system.runs=1,2"],
    "compare": ["compare", "MODEL", "MODEL"], "diff": ["diff", "MODEL", "MODEL"],
    "estimate": ["estimate", "MODEL"], "tables": ["tables", "MODEL", "--list"],
    "render-png": ["render", "MODEL", "-o", "OUT/a.png"],
    "render-svg": ["render", "MODEL", "-o", "OUT/a.svg"],
    "spf": ["spf", "MODEL"], "fev": ["fev", "MODEL"], "step": ["step", "MODEL"],
    "advise": ["advise", "MODEL"], "explain": ["explain", "MODEL"],
    "whatif": ["whatif", "MODEL", "--change", "system.runs=2"],
    "sensitivity": ["sensitivity", "MODEL"], "recommend": ["recommend", "MODEL"],
    "convert": ["convert", "MODEL", "OUT/a.rbds"], "health": ["health", "MODEL"],
    "declassify": ["declassify", "MODEL", "OUT/a.rbds"],
    "analytic": ["analytic", "MODEL"], "history": ["history", "MODEL"],
    "history-snapshot": ["history", "MODEL", "--snapshot"],
}


@pytest.mark.parametrize("command", sorted(READERS))
def test_a_missing_or_corrupt_model_is_a_usage_error(tmp_path, capsys, command):
    corrupt = tmp_path / "corrupt.rbds"
    corrupt.write_text("{not json")
    for model in (tmp_path / "missing.rbds", corrupt):
        argv = [a.replace("MODEL", str(model)).replace("OUT", str(tmp_path))
                for a in READERS[command]]
        assert main(argv) == X.USAGE, capsys.readouterr().err


#: Commands that write OUT, a path whose folder cannot be made.
WRITERS = {
    "render-png": ["render", MOTOR, "-o", "OUT.png"],
    "render-svg": ["render", MOTOR, "-o", "OUT.svg"],
    "report": ["explain", MOTOR, "-n", "2", "--report", "OUT.html"],
    "play": ["explain", MOTOR, "-n", "2", "--play", "OUT.html"],
    "chart": ["explain", MOTOR, "-n", "2", "--chart-svg", "OUT.svg"],
    "whatif-save": ["whatif", MOTOR, "--change", "system.runs=2", "--save", "OUT.json"],
    "json": ["run", MOTOR, "-n", "2", "--json", "OUT.json"],
    "save-model": ["run", MOTOR, "-n", "2", "--save-model", "OUT.rbds"],
    "set": ["set", MOTOR, "system.runs=3", "-o", "OUT.rbds"],
    "convert": ["convert", MOTOR, "OUT.rbds"], "tables": ["tables", MOTOR, "-o", "OUT"],
    "spf": ["spf", MOTOR, "-o", "OUT.txt"], "fev": ["fev", MOTOR, "--log", "OUT.txt"],
    "analytic": ["analytic", SOLVABLE, "--xlsx", "OUT.xlsx"],
    "library": ["library", "add", "OUT.rbdlib", MOTOR, "--block", "1"],
}


@pytest.mark.parametrize("command", sorted(WRITERS))
def test_an_output_that_cannot_be_written_is_exit_6(tmp_path, capsys, command):
    if command == "render-png":
        pytest.importorskip("PySide6")
    (tmp_path / "file").write_text("a file, not a folder")
    out = str(tmp_path / "file" / "out")
    code = main([a.replace("OUT", out) for a in WRITERS[command]])
    assert code == X.OUTPUT, capsys.readouterr().err


@pytest.mark.parametrize("argv", [
    ["run", MOTOR, "-n", "2", "--metrics"],
    ["sweep", MOTOR, "-n", "2", "--vary", "system.runs=1,2", "--metric"],
    ["compare", MOTOR, MOTOR, "-n", "2", "--metric"]], ids=lambda a: a[0])
def test_an_unknown_metric_is_a_usage_error(capsys, argv):
    assert main([*argv, "Nope"]) == X.USAGE
    err = capsys.readouterr().err
    assert "no metric named Nope; this run has: " in err and "Availability" in err
    assert main([*argv, "availability"]) == X.OK
    assert "Availability" in capsys.readouterr().out


def test_a_failed_write_leaves_the_old_file(tmp_path, monkeypatch):
    path = tmp_path / "out.json"
    path.write_text("old")

    def full(_source, _target):
        raise OSError("No space left on device")
    monkeypatch.setattr(os, "replace", full)
    with pytest.raises(common.CliError) as failed:
        common.write_text(path, "new")
    assert failed.value.code == X.OUTPUT
    assert path.read_text() == "old" and os.listdir(tmp_path) == ["out.json"]


@pytest.mark.skipif(os.name != "posix", reason="POSIX device files")
def test_a_device_is_written_to_and_not_replaced():
    common.write_text(Path("/dev/null"), "text")
    assert not Path("/dev/null").is_file()
