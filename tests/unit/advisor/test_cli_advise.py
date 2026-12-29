"""`raptor advise`: output formats, filters and exit codes."""
from __future__ import annotations

import json

from raptor.api import build
from raptor.cli import exitcodes as X
from raptor.cli.main import main
from raptor.core.fileio.rbds import save_rbds

from .helpers import block, parallel_spec, series_spec


def run_cli(capsys, *argv):
    code = main(list(argv))
    cap = capsys.readouterr()
    return code, cap.out, cap.err


def model(tmp_path, spec, name="m.rbds"):
    path = tmp_path / name
    save_rbds(build.build_from_spec(spec), str(path))
    return str(path)


def flawed(tmp_path):
    return model(tmp_path, parallel_spec(
        block("A"), block("B", dep_type="RBDBlock", dep_num=1, dep_idle=100)))


def test_text_lists_findings_most_important_first(capsys, tmp_path):
    code, out, _ = run_cli(capsys, "advise", flawed(tmp_path))
    assert code == X.OK
    lines = out.splitlines()
    assert "0 error(s), 1 warning(s)" in lines[0]
    assert "warning: M-STR-002: B backs up A" in lines[1]
    assert any("fix: Remove the dependency [block:2.dep_type=None; block:2.dep_num=0]" in line for line in lines)
    assert "why:" not in out


def test_why_adds_the_reasoning(capsys, tmp_path):
    _, out, _ = run_cli(capsys, "advise", flawed(tmp_path), "--why")
    assert "why: A dependent block reacts" in out


def test_json_is_structured(capsys, tmp_path):
    code, out, _ = run_cli(capsys, "advise", flawed(tmp_path), "-f", "json")
    doc = json.loads(out)
    assert code == X.OK and doc["schema"] == "raptor-advise/1"
    result = doc["results"][0]
    assert result["counts"]["warning"] == 1
    first = result["findings"][0]
    assert first["rule"] == "M-STR-002" and first["basis"] == "exact"
    assert first["targets"][0]["path"] == "block:2.dep_type"
    assert first["fixes"][0]["assignments"] == ["block:2.dep_type=None", "block:2.dep_num=0"]


def test_min_severity_and_only_and_skip(capsys, tmp_path):
    path = flawed(tmp_path)
    _, out, _ = run_cli(capsys, "advise", path, "--min-severity", "warning", "-f", "json")
    assert {f["severity"] for f in json.loads(out)["results"][0]["findings"]} == {"warning"}
    _, out, _ = run_cli(capsys, "advise", path, "--only", "M-SPR", "-f", "json")
    assert {f["rule"] for f in json.loads(out)["results"][0]["findings"]} == {"M-SPR-001"}
    _, out, _ = run_cli(capsys, "advise", path, "--skip", "M-STR,M-SPR", "-f", "json")
    assert json.loads(out)["results"][0]["findings"] == []


def test_exit_code_is_3_on_errors_and_on_warnings_when_strict(capsys, tmp_path):
    path = flawed(tmp_path)
    assert run_cli(capsys, "advise", path, "--strict")[0] == X.INVALID
    crew = series_spec(block("A", num_resources=1, resource_name="Crew",
                             repair_resources_needed=2),
                       resources=[{"name": "Crew", "num_in": 1}])
    code, out, _ = run_cli(capsys, "advise", model(tmp_path, crew, "crew.rbds"))
    assert code == X.INVALID and "error: M-RES-001" in out


def test_markdown_table(capsys, tmp_path):
    _, out, _ = run_cli(capsys, "advise", flawed(tmp_path), "-f", "md")
    assert "| Level | Rule | Finding | Method |" in out and "| warning | M-STR-002 |" in out


def test_list_rules(capsys):
    code, out, _ = run_cli(capsys, "advise", "--list-rules", "-f", "json")
    rules = json.loads(out)["rules"]
    assert code == X.OK and {"M-STR-002", "M-SPR-003", "M-RES-001"} <= {r["id"] for r in rules}


def test_needs_a_model(capsys):
    code, _, err = run_cli(capsys, "advise")
    assert code == X.USAGE and "MODEL" in err


def test_several_models_and_a_missing_one(capsys, tmp_path):
    code, out, _ = run_cli(capsys, "advise", flawed(tmp_path), str(tmp_path / "none.rbds"))
    assert code == X.USAGE and "no such model file" in out and "M-STR-002" in out


def test_target_runs_the_model_and_gives_a_verdict(capsys, tmp_path):
    spec = series_spec(block("A", fail_params=[500, 0, 0], repair_params=[20, 5, 0]),
                       experiment={"trials": 40, "termination_type": "TimeSim",
                                   "term_condition": 2000})
    path = model(tmp_path, spec, "run.rbds")
    code, out, _ = run_cli(capsys, "advise", path, "--target", "system.ao>=0.5", "-f", "json")
    found = {f["rule"]: f for f in json.loads(out)["results"][0]["findings"]}
    assert code == X.OK and found["R-REQ-001"]["title"] == "Target met"
    # the run is attributed, so the drivers findings the GUI gives appear too
    assert any(rule.startswith("R-DRV-") for rule in found), sorted(found)
    code, out, _ = run_cli(capsys, "advise", path, "--target", "system.ao>=0.9999")
    assert "R-REQ-001 (statistical): Target missed" in out


def test_bad_target_is_a_usage_error(capsys, tmp_path):
    code, _, err = run_cli(capsys, "advise", flawed(tmp_path), "--target", "system.ao=1")
    assert code == X.USAGE and "METRIC>=VALUE" in err


def test_a_target_on_an_unknown_metric_is_refused_and_percent_is_accepted():
    """"ao>=0.99" used to give no verdict and no word why; "99.5%" was not a
    number although the output prints percentages."""
    import pytest

    from raptor.cli.cmd_advise import _targets
    from raptor.cli.exitcodes import CliError
    assert _targets(["ao>=0.99"]) == [{"metric": "ao", "op": ">=", "value": 0.99}]
    assert _targets(["system.ao>=99.5%"])[0]["value"] == pytest.approx(0.995)
    with pytest.raises(CliError, match="unknown requirement metric 'bogus'"):
        _targets(["bogus>=1"])


def test_simulating_commands_report_progress_through_the_replay(capsys, tmp_path):
    """On an 800-block model explain took 3 minutes and advise --simulate 6
    with nothing on screen. Both now take --progress (advise also -j), the
    attribution replay is reported, and json never repeats a line."""
    spec = series_spec(block("A", fail_params=[500, 0, 0], repair_params=[20, 5, 0]),
                       experiment={"trials": 6, "termination_type": "TimeSim",
                                   "term_condition": 2000})
    path = model(tmp_path, spec, "run.rbds")
    for argv in (("explain", path, "--progress", "json"),
                 ("advise", path, "--simulate", "-j", "2", "--progress", "json")):
        code, _out, err = run_cli(capsys, *argv)
        assert code == X.OK
        events = [json.loads(line) for line in err.splitlines() if line.startswith("{")]
        assert any(e["event"] == "insight" and e["done"] == e["total"] == 6
                   for e in events), argv
        assert len(err.splitlines()) == len(set(err.splitlines()))


def test_ignore_writes_the_entry_back_and_restore_removes_it(capsys, tmp_path):
    path = flawed(tmp_path)
    code, out, _ = run_cli(capsys, "advise", path, "--ignore", "M-STR-002@block:2",
                           "--reason", "cold standby by design")
    assert code == X.OK
    assert "M-STR-002: B backs up A" not in out
    assert ("ignored: Block B: Backup depends on the unit it backs up "
            "[M-STR-002@block:2]: cold standby by design") in out
    saved = json.loads(open(path).read())
    assert saved["advisor"]["ignored"] == [
        {"rule": "M-STR-002", "target": "block:2", "reason": "cold standby by design"}]
    code, out, _ = run_cli(capsys, "advise", path, "-f", "json")
    (shown,) = json.loads(out)["results"][0]["ignored"]
    assert {k: shown[k] for k in ("rule", "target", "reason")} == saved["advisor"]["ignored"][0]
    assert shown["subject"] == "Block B"
    code, out, _ = run_cli(capsys, "advise", path, "--restore", "M-STR-002@block:2")
    assert code == X.OK and "M-STR-002: B backs up A" in out
    assert "advisor" not in json.loads(open(path).read())


def test_ignore_refuses_an_unknown_rule(capsys, tmp_path):
    code, _, err = run_cli(capsys, "advise", flawed(tmp_path), "--ignore", "NOPE-1")
    assert code == X.USAGE and "NOPE-1" in err


def test_restoring_what_was_not_ignored_warns(capsys, tmp_path):
    code, _, err = run_cli(capsys, "advise", flawed(tmp_path), "--restore", "M-STR-002")
    assert code == X.OK and "was not ignored" in err


# ---- #776: a warning the model ignores is not counted -----------------------------

IGNORE = {"rule": "M-VAL-000", "target": "block:1", "reason": "autonomy, then recharge"}


def _short_life(tmp_path, *, ignored=()):
    """One block whose life is shorter than its repair (a validation
    warning), with the given entries in the model's ignore list."""
    rbd = build.build_from_spec(series_spec(block(
        "Battery", fail_dist="Fixed", fail_params=[3, 0, 0],
        repair_dist="Fixed", repair_params=[48, 0, 0])))
    if ignored:
        rbd.advisor = {"ignored": list(ignored)}
    path = tmp_path / "battery.rbds"
    save_rbds(rbd, str(path))
    return str(path)


def test_validate_does_not_count_an_ignored_warning_but_says_so(capsys, tmp_path):
    code, out, _ = run_cli(capsys, "validate", _short_life(tmp_path), "--strict")
    assert code == X.INVALID and "1 warning(s)" in out and "ignored" not in out

    path = _short_life(tmp_path, ignored=[IGNORE])
    code, out, _ = run_cli(capsys, "validate", path, "--strict")
    assert code == X.OK
    assert "0 error(s), 0 warning(s) (1 more ignored in the model)" in out
    assert "  ignored: Block 1 'Battery': mean life" in out
    _, out, _ = run_cli(capsys, "validate", path, "-f", "json")
    result = json.loads(out)["results"][0]
    assert result["warnings"] == [] and len(result["ignored"]) == 1


def test_run_does_not_repeat_an_ignored_warning(capsys, tmp_path):
    _, out, err = run_cli(capsys, "run", _short_life(tmp_path), "-n", "2",
                          "-o", str(tmp_path / "a"))
    assert "mean life" in out + err
    code, out, err = run_cli(
        capsys, "run", _short_life(tmp_path, ignored=[IGNORE]), "-n", "2",
        "--strict", "-o", str(tmp_path / "b"))
    assert code == X.OK and "mean life" not in out + err


def test_ignoring_the_whole_rule_never_hides_an_error():
    from raptor.api.advisor import advise_model
    from raptor.api.validate import issues, split_ignored
    rbd = build.build_from_spec(series_spec(block("A")))
    rbd.sections["NODE_DATA"].rows[1]["KofN"] = "5"
    rbd.sections["LINK_DATA"].rows.pop()
    errors = [i for i in issues(rbd) if i.severity == "error"]
    assert errors
    rbd.advisor = {"ignored": [{"rule": "M-VAL-000", "target": "", "reason": "x"}]}
    counted, ignored = split_ignored(issues(rbd), rbd)
    assert [i for i in counted if i.severity == "error"] == errors
    assert all(i.severity == "warning" for i in ignored)
    assert any(f.rule == "M-VAL-000" and f.severity == "error" for f in advise_model(rbd))
