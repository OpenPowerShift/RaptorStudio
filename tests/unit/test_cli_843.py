"""#843: Raptor 7's slash switches and RAPTOR_DEBUG."""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from raptor.cli import main as cli

ROOT = Path(__file__).resolve().parents[2]
GAUGE = str(ROOT / "new_docs/models/Gauge1.rbds")


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch):
    """`main` writes these three into the environment: put them back."""
    for name in ("RAPTOR_DEV_FEATURES", "RAPTOR_DEBUG", "RAPTOR_GUI_DEBUG"):
        monkeypatch.setenv(name, "")           # so that monkeypatch restores it
    monkeypatch.setattr(cli, "_noted", set())


@pytest.mark.parametrize("switch, option, report", [
    ("/sd", "sim_details", "sim-details"),
    ("/d", "diagnostics_log", "diagnostics"),
    ("/C130", "mission_file", "mission-file")])
def test_a_slash_switch_turns_its_option_on(capsys, tmp_path, switch, option, report):
    code = cli.main(["--no-config", switch, "run", GAUGE, "-n", "2",
                     "-r", report, "-o", str(tmp_path)])
    err = capsys.readouterr().err
    assert code == 0, err
    assert f"note: {switch} is --dev-features {option}" in err
    assert os.environ["RAPTOR_DEV_FEATURES"] == option
    assert any(p.is_file() and p.stat().st_size for p in tmp_path.rglob("*"))


def test_dev_runs_and_names_its_option(capsys):
    assert cli.main(["--no-config", "/dev", "run", GAUGE, "-n", "1"]) == 0
    assert "inspector_ids" in capsys.readouterr().err


@pytest.mark.parametrize("switch", ["/cjm", "/password-zt"])
def test_a_switch_with_nothing_to_do_says_so(capsys, switch):
    assert cli.main(["--no-config", switch, "run", GAUGE, "-n", "1"]) == 0
    assert "ignored" in capsys.readouterr().err
    assert os.environ["RAPTOR_DEV_FEATURES"] == ""


@pytest.mark.parametrize("listed, both", [
    (None, "sim_details"), ("none", "sim_details"),
    ("random_draw_count", "random_draw_count,sim_details")])
def test_a_switch_adds_to_the_list(listed, both):
    assert cli._with_features(listed, ["sim_details"]) == both


def test_a_switch_adds_to_all():
    from raptor.core.dev_options import parse_enable_list
    both = parse_enable_list(cli._with_features("all", ["sim_details"]))
    assert set(both) == {*parse_enable_list("all"), "sim_details"}


@pytest.mark.parametrize("value, raises", [("1", True), ("0", False), ("", False)])
def test_raptor_debug_is_the_same_as_debug(monkeypatch, capsys, value, raises):
    from raptor.cli import cmd_run

    def broken(args):
        raise RuntimeError("broken")
    monkeypatch.setattr(cmd_run, "run_command", broken)
    monkeypatch.setenv("RAPTOR_DEBUG", value)
    argv = ["--no-config", "run", GAUGE]
    if raises:
        with pytest.raises(RuntimeError, match="broken"):
            cli.main(argv)
    else:
        assert cli.main(argv) == 1
        assert "-vv for the traceback" in capsys.readouterr().err
