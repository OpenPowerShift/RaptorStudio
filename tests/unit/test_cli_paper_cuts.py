"""Command line faults found while writing the Reference Manual (#703)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from raptor.api import build, history
from raptor.cli import common
from raptor.cli import exitcodes as X
from raptor.cli.main import main
from raptor.core.fileio.rbds import load_rbds, save_rbds

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
from gen_mcp_output_schemas import OPT_SPEC  # noqa: E402

FAST = ["-n", "2", "--seed", "2"]


@pytest.fixture(autouse=True)
def _no_user_settings(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    for name in ("RAPTOR_CONFIG", "RAPTOR_SEED", "RAPTOR_WORKSPACE",
                 "NO_COLOR"):
        monkeypatch.delenv(name, raising=False)
    yield
    common.set_color("auto")


@pytest.fixture
def model(tmp_path):
    path = tmp_path / "opt.rbds"
    save_rbds(build.build_from_spec(OPT_SPEC), str(path))
    return str(path)


def run_cli(capsys, *argv):
    code = main(list(argv))
    cap = capsys.readouterr()
    return code, cap.out, cap.err


def _block(path):
    return next(r["blockName"] for r in load_rbds(path).sections["BLOCK_DATA"].rows
                if r["ID"] != "0")


# ---- versions kept inside the file ------------------------------------------

def _writers(model, tmp_path):
    lib, name = str(tmp_path / "parts.rbdlib"), _block(model)
    return {
        "set": ["set", model, "system.runs=7", "--in-place"],
        "set -o": ["set", model, "system.runs=7", "-o", model],
        "tables": ["tables", model, "--table", "inputs.blocks_all", "--column",
                   "blockName", "--find", name, "--replace", "Renamed",
                   "--whole", "--in-place"],
        "optimise": ["optimise", "spares", model, "--target", "system.ao>=0.45",
                     "--budget", "4", "-n", "30", "--apply"],
        "advise": ["advise", model, "--ignore", "disconnected"],
        "library apply": ["library", "apply", model, "--library", lib,
                          "--part", name, "--blocks", name, "--in-place"],
        "library detach": ["library", "detach", model, "--block", name,
                           "--in-place"],
    }


@pytest.mark.parametrize("which", ["set", "set -o", "tables", "optimise",
                                   "advise", "library apply",
                                   "library detach"])
def test_a_command_that_writes_a_model_keeps_its_versions(
        capsys, model, tmp_path, which):
    argv = _writers(model, tmp_path)[which]
    if which == "advise":
        from raptor.api.advisor import list_rules
        argv[-1] = next(iter(list_rules())).id
    if which == "library apply":
        assert run_cli(capsys, "library", "add", argv[4], model, "--block",
                       argv[6])[0] == X.OK
    assert run_cli(capsys, "history", model, "--snapshot", "--label", "before")[0] == X.OK
    before = Path(model).read_bytes()
    code, _, err = run_cli(capsys, *argv)
    assert code == X.OK, err
    if which not in ("library detach",):
        assert Path(model).read_bytes() != before
    assert [s.label for s in history.snapshots(model)] == ["before"]


def test_an_archive_is_refused_before_the_study(capsys, tmp_path, monkeypatch):
    archive = tmp_path / "m.rbdz"
    archive.write_bytes(b"")
    monkeypatch.setattr("raptor.cli.cmd_optimise.open_model",
                        lambda *_a: pytest.fail("the study started"))
    for what in ("spares", "pm", "resources"):
        code, _, err = run_cli(capsys, "optimise", what, str(archive), "--apply")
        assert code == X.USAGE and "raptor convert" in err


# ---- optimise ---------------------------------------------------------------

def test_a_stock_that_misses_the_target_is_not_written(capsys, model):
    before = Path(model).read_bytes()
    code, _, err = run_cli(capsys, "optimise", "spares", model, "--target",
                           "system.ao>=1", "--budget", "2", *FAST, "--apply")
    assert code == X.OK and "was not changed" in err
    assert Path(model).read_bytes() == before


@pytest.mark.parametrize("target, words", [
    ("system.nonsense>=1", "no figure"),
    ("system.ao<=0.9", "needs >= here"),
    ("system.mdt>=5", "needs <= here"),
])
def test_a_target_the_search_cannot_use_is_refused(capsys, model, target, words):
    for what in ("spares", "resources"):
        code, _, err = run_cli(capsys, "optimise", what, model, "--target", target)
        assert code == X.USAGE and words in err


def test_a_target_may_name_the_mean_down_time(capsys, model):
    code, out, err = run_cli(capsys, "optimise", "spares", model, "--target",
                             "system.mdt<=100000", "--budget", "2", *FAST,
                             "-f", "json")
    assert code in (X.OK, X.REFUSED) and "NoneType" not in err
    if code == X.OK:
        assert json.loads(out)["metric"] == "mdt"


# ---- convert, library -------------------------------------------------------

def test_dry_run_writes_nothing_for_any_format(capsys, model, tmp_path):
    awb = tmp_path / "p.awb"
    assert run_cli(capsys, "convert", model, str(awb))[0] == X.OK
    for source, target in ((model, "a.rbd"), (model, "b.rbds"),
                           (str(awb), "c.rbds")):
        out = tmp_path / target
        code, _, err = run_cli(capsys, "convert", source, str(out),
                               "--dry-run", "--allow-lossy")
        assert code == X.OK and "nothing written" in err and not out.exists()


def test_converting_to_rbd_names_the_out_of_service_elements(
        capsys, model, tmp_path):
    from raptor.core.fileio import out_of_service
    rbd = load_rbds(model)
    out_of_service.set_state(rbd, "block", 1, "cut")
    save_rbds(rbd, model)
    code, _, err = run_cli(capsys, "convert", model, str(tmp_path / "a.rbd"))
    assert code == X.USAGE and "out of service" in err


def test_replacing_a_library_part_is_said(capsys, model, tmp_path):
    argv = ["library", "add", str(tmp_path / "p.rbdlib"), model, "--block",
            _block(model)]
    assert "added" in run_cli(capsys, *argv)[2]
    assert "replaced" in run_cli(capsys, *argv)[2]


# ---- run options that were ignored ------------------------------------------

def test_precision_is_refused_where_it_does_nothing(capsys, model):
    for argv in (["sweep", model, "--vary", "system.runs=1,2"],
                 ["compare", model, model], ["tables", model, "--run"]):
        code, _, err = run_cli(capsys, *argv, "--precision", "10%")
        assert code == X.USAGE and "raptor run" in err


@pytest.mark.parametrize("command", ["sweep", "compare", "tables"])
def test_results_cut_short_say_so(capsys, model, monkeypatch, tmp_path, command):
    import raptor.api.run as run_api
    real = run_api.run

    def short(ws, mid, **kw):
        result = real(ws, mid, **{**kw, "num_runs": 2})
        return result
    monkeypatch.setattr(run_api, "run", short)
    monkeypatch.setattr("raptor.api.batch.api_run", short)
    from raptor.api import batch
    real_one = batch._run_one

    def one(ws, source, i, entry, base, **kw):
        stopped = real_one(ws, source, i, entry, base, **kw)
        entry.update(truncated=True, requested_runs=9)
        return stopped
    monkeypatch.setattr(batch, "_run_one", one)
    argv = {"sweep": ["sweep", model, "--vary", "system.length=100,200"],
            "compare": ["compare", model, model],
            "tables": ["tables", model, "--run", "-o", str(tmp_path / "t"),
                       "-n", "9"]}[command]
    code, _, err = run_cli(capsys, *argv)
    assert code == X.TIMEOUT and "partial results" in err


def test_step_uses_the_seed_a_run_would(capsys, model):
    def first(*extra):
        return run_cli(capsys, "step", model, "--events", "40", *extra)[1]
    plain, seeded = first(), first("--seed", "5")
    assert plain != seeded
    rbd = load_rbds(model)
    rbd.experiment = {**(rbd.experiment or {}), "seed_mode": "number", "seed": 5}
    save_rbds(rbd, model)
    assert first() == seeded and first("--seed", "0") == plain


def test_whatif_names_the_saved_seed(capsys, model):
    rbd = load_rbds(model)
    rbd.experiment = {**(rbd.experiment or {}), "seed_mode": "number", "seed": 5}
    save_rbds(rbd, model)
    _, out, _ = run_cli(capsys, "whatif", model, "-n", "2", "--change",
                        "system.length=100")
    assert "seed 5" in out and "default seed" not in out


# ---- stored runs ------------------------------------------------------------

def test_stored_runs_are_found_through_the_workspace(capsys, model, tmp_path):
    ws = str(tmp_path / "ws")
    code, _, err = run_cli(capsys, "explain", model, "-n", "5", "--workspace", ws)
    assert code == X.OK, err
    run_id = next(line.split()[-1] for line in err.splitlines()
                  if line.startswith("run id:"))
    code, _, err = run_cli(capsys, "recommend", model, "-n", "2", "--top", "1",
                           "--run", run_id, "--workspace", ws)
    assert code == X.OK, err
    for argv in (["recommend", model, "--run", run_id],
                 ["explain", model, "--compare-to", run_id]):
        code, _, err = run_cli(capsys, *argv)
        assert code == X.USAGE and "--workspace" in err


# ---- the settings file, the environment and colour --------------------------

def _runs(capsys, model, *before, after=()):
    code, out, err = run_cli(capsys, *before, "run", model, "--json", "-",
                             "-f", "none", *after)
    assert code == X.OK, err
    return json.loads(out)


def _config(tmp_path, text):
    path = tmp_path / "xdg" / "raptor-studio" / "config.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _num_runs(doc):
    return doc["run"]["num_runs"] if "run" in doc else doc["num_runs"]


def test_the_settings_file_gives_defaults(capsys, model, tmp_path):
    _config(tmp_path, "[defaults]\nseed = 9\n\n[run]\nruns = 3\n")
    text = json.dumps(_runs(capsys, model))
    assert '"num_runs": 3' in text and '"seed": 9' in text
    text = json.dumps(_runs(capsys, model, after=("-n", "2", "--seed", "4")))
    assert '"num_runs": 2' in text and '"seed": 4' in text
    assert '"num_runs": 3' not in json.dumps(
        _runs(capsys, model, "--no-config", after=()))


def test_the_environment_wins_over_the_file(capsys, model, tmp_path, monkeypatch):
    _config(tmp_path, "[run]\nruns = 2\nseed = 9\n")
    monkeypatch.setenv("RAPTOR_SEED", "6")
    monkeypatch.setenv("RAPTOR_WORKSPACE", str(tmp_path / "kept"))
    assert '"seed": 6' in json.dumps(_runs(capsys, model))
    assert any((tmp_path / "kept" / "runs").iterdir())


@pytest.mark.parametrize("text, words", [
    ("[run]\nrnus = 3\n", "no option --rnus"),
    ("[rum]\nruns = 3\n", "no command 'rum'"),
    ("[run]\nruns = 'many'\n", "runs"),
    ("runs = 3\n", "inside a table"),
    ("[run\n", "cannot read"),
    ("[set]\nin-place = true\n", "cannot be set here"),
    ("[defaults]\nnonsense = 1\n", "no command has an option"),
])
def test_a_wrong_settings_file_is_refused(capsys, model, tmp_path, text, words):
    path = _config(tmp_path, text)
    command = ["set", model, "system.runs=2", "-o", str(tmp_path / "o.rbds")] \
        if "[set]" in text else ["run", model]
    code, _, err = run_cli(capsys, *command)
    assert code == X.USAGE and words in err and str(path) in err


def test_a_named_settings_file_must_exist(capsys, model, tmp_path):
    code, _, err = run_cli(capsys, "--config", str(tmp_path / "no.toml"),
                           "run", model)
    assert code == X.USAGE and "no such settings file" in err


def test_mcp_options_come_from_the_file(capsys, tmp_path, monkeypatch):
    _config(tmp_path, "[mcp]\nport = 8765\n")
    seen = []
    monkeypatch.setattr("raptor.mcp.launch.main", lambda argv: seen.append(argv))
    assert main(["mcp", "--check"]) == X.OK
    assert seen == [["--port", "8765", "--check"]]


def test_colour_is_for_messages_and_can_be_turned_off(capsys, model, monkeypatch):
    bad = ["run", model + ".missing"]
    assert "\x1b[" not in run_cli(capsys, *bad)[2]           # not a terminal
    assert "\x1b[31m" in run_cli(capsys, "--color", "always", *bad)[2]
    monkeypatch.setattr("sys.stderr.isatty", lambda: True, raising=False)
    assert "\x1b[" not in run_cli(capsys, "--color", "never", *bad)[2]
    monkeypatch.setenv("NO_COLOR", "1")
    common.set_color("auto")
    assert common.painted("error: x") == "error: x"


def test_single_point_failures_say_that_events_are_left_out(capsys):
    probe = Path(__file__).resolve().parents[1] / "golden" / "EventDepProbe"
    code, _, err = run_cli(capsys, "spf", str(probe / "input.rbd"))
    assert code == X.OK and "events are not listed" in err
