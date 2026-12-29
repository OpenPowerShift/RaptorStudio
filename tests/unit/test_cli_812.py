"""#812: --metrics in JSON, a partial sweep point, `config` and the TOML file."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from raptor.cli.main import main

ROOT = Path(__file__).resolve().parents[2]
GAUGE = str(ROOT / "new_docs/models/Gauge1.rbds")
RUN = ["--no-config", "run", GAUGE, "-n", "3"]


def _out(capsys, *argv: str) -> str:
    assert main(list(argv)) == 0
    return capsys.readouterr().out


def test_metrics_limits_the_json_summary_and_nothing_else(capsys):
    whole = json.loads(_out(capsys, *RUN, "-f", "json"))
    some = json.loads(_out(capsys, *RUN, "-f", "json", "--metrics", "reliability,MDT"))
    assert list(some["summary"]) == ["Reliability", "MDT"]
    assert some["summary"]["Reliability"] == whole["summary"]["Reliability"]
    assert list(some) == list(whole)
    assert some["runs"] == whole["runs"] and len(some["runs"]) == 3


def test_metrics_limits_each_ndjson_line(capsys):
    text = _out(capsys, *RUN, "-f", "ndjson", "--metrics", "System_Failures,MTBDE")
    lines = [json.loads(line) for line in text.splitlines()]
    assert [r["run"] for r in lines] == [1, 2, 3]
    assert all(set(r) == {"run", "num_system_failures", "mtbde", "mtbde_censored"}
               for r in lines)


def test_every_summary_measure_has_a_field_in_a_trial(capsys):
    from raptor.cli.cmd_run import _trial_fields
    doc = json.loads(_out(capsys, *RUN, "-f", "json", "--analysis", "cost,capacity"))
    for name in doc["summary"]:
        assert _trial_fields(doc["runs"][0], [name]), name


def test_the_json_file_keeps_every_measure(capsys, tmp_path):
    path = tmp_path / "r.json"
    _out(capsys, *RUN, "--metrics", "Reliability", "--json", str(path))
    assert len(json.loads(path.read_text(encoding="utf-8"))["summary"]) > 20


def test_no_runs_empties_the_list_of_trials(capsys):
    doc = json.loads(_out(capsys, *RUN, "-f", "json", "--no-runs"))
    assert doc["runs"] == [] and doc["options"]["runs"] == 3
    assert main([*RUN, "-f", "ndjson", "--no-runs"]) == 2


def test_a_sweep_row_says_how_many_trials_it_has(capsys, monkeypatch):
    from raptor.api import batch

    def cut(ws, mid, variants, **_kw):
        done = {"summary": {"Availability": {"mean": 0.5}}, "requested_runs": 9}
        return [{**variants[0], **done, "num_runs": 9},
                {**variants[1], **done, "num_runs": 4, "truncated": True},
                {**variants[2], "skipped": "time", "error": "out of time"}]
    monkeypatch.setattr(batch, "run_variants", cut)
    assert main(["--no-config", "sweep", GAUGE, "--vary", "system.length=1,2,3",
                 "-f", "csv"]) == 5
    assert capsys.readouterr().out.splitlines() == [
        "system.length,Availability,trials", "1,0.5,9", "2,0.5,4", "3,ERROR,0"]


@pytest.mark.parametrize("command, says", [
    ("sweep", "the whole of a 'raptor sweep'"),
    ("compare", "each model of a 'raptor compare'")])
def test_timeout_help_says_what_it_covers(capsys, command, says):
    with pytest.raises(SystemExit):
        main([command, "--help"])
    assert says in " ".join(capsys.readouterr().out.split())


def test_config_shows_the_command_lines_file(capsys, tmp_path, monkeypatch):
    toml = tmp_path / "cfg.toml"
    monkeypatch.setenv("RAPTOR_CONFIG", str(toml))
    assert main(["config", "path"]) == 2          # named, but not there
    capsys.readouterr()
    toml.write_text("[defaults]\njobs = 2\n[run]\nstrict = true\n", encoding="utf-8")
    # $(raptor config path) must stay one bare path.
    assert main(["config", "path"]) == 0
    shown = capsys.readouterr()
    (window,) = shown.out.splitlines()
    assert Path(window).is_absolute()
    assert shown.err.splitlines() == [f"command line: {toml}"]
    listed = _out(capsys, "config", "list").splitlines()
    at = listed.index(f"# command line: {toml}")
    assert listed[at + 1:] == ["[defaults] jobs=2", "[run] strict=true"]
    assert main(["--no-config", "config", "path"]) == 0
    assert "(--no-config)" in capsys.readouterr().err
    monkeypatch.delenv("RAPTOR_CONFIG")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "none"))
    assert main(["config", "path"]) == 0
    assert "does not exist" in capsys.readouterr().err


def test_exit_codes_explain_diff(capsys):
    assert "diff --exit-code" in _out(capsys, "help", "exit-codes")
