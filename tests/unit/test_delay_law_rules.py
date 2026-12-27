"""A block's delays and PM duration are checked as its failure and repair
laws are, on every way into a run (#812)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from raptor.api import batch, paths, rates
from raptor.api.build import BuildError
from raptor.api.preflight import InvalidModelError
from raptor.api.run import run
from raptor.api.validate import issues
from raptor.api.workspace import Workspace
from raptor.cli.main import main
from raptor.core.distro_rules import delay_error, validate_distro_params
from raptor.core.fileio.model_file import load_model_file
from raptor.core.input_rules import InputRuleViolation

ROOT = Path(__file__).resolve().parents[2]
TOASTER = ROOT / "new_docs/models/Toaster_Weibull.rbds"

LAWS = ["fail", "repair", "pre_ldt", "post_ldt", "pm"]


def _model(tmp_path, law: str, params, *, dist: int = 7, rate: float | None = None) -> str:
    """The toaster with one law of its first block replaced; with `rate`, the
    law's first parameter is linked to a rate W of that value."""
    doc = json.loads(TOASTER.read_text(encoding="utf-8"))
    block = doc["elements"]["blocks"][0]
    block["pm_duration_dist" if law == "pm" else f"{law}_dist"] = dist
    block[f"{law}_params"] = list(params)
    if law == "pm":
        block["uses_pm"] = True
    if rate is not None:
        doc["rates"] = [{"name": "W", "expr": str(rate), "value": rate, "description": ""}]
    path = tmp_path / "m.rbds"
    path.write_text(json.dumps(doc), encoding="utf-8")
    if rate is not None:
        name = json.loads(TOASTER.read_text(encoding="utf-8"))["elements"]["blocks"][0]["name"]
        assert main(["--no-config", "set", str(path), "--in-place",
                     f"block:{name}.{law}_params[0]=@W"]) == 0
    return str(path)


def _errors(path: str) -> list[str]:
    return [str(i) for i in issues(load_model_file(path)) if i.severity == "error"]


def _open(tmp_path, path: str):
    ws = Workspace(tmp_path / "ws")
    return ws, ws.open_model(path)["model_id"]


@pytest.mark.parametrize("law", LAWS)
def test_a_negative_mean_is_an_error_and_does_not_run(tmp_path, law):
    path = _model(tmp_path, law, [-3, 24, 0])
    found = _errors(path)
    assert len(found) == 1 and "Mean must be greater" in found[0]
    ws, mid = _open(tmp_path, path)
    with pytest.raises(InvalidModelError):
        run(ws, mid, num_runs=1)
    assert main(["--no-config", "validate", path]) == 3
    assert main(["--no-config", "run", path, "-n", "1"]) == 3


@pytest.mark.parametrize("law", LAWS)
def test_no_edit_can_put_a_negative_mean_in(tmp_path, capsys, law):
    path = _model(tmp_path, law, [9, 24, 0], rate=9)
    assert _errors(path) == []
    out = tmp_path / "out.rbds"
    name = json.loads(Path(path).read_text(encoding="utf-8"))["elements"]["blocks"][0]["name"]
    for change in ("rate:W=-3", f"block:{name}.{law}_params[0]=-3",
                   f"block:{name}.{law}_params[0]=@W*-1"):
        assert main(["--no-config", "set", path, change, "-o", str(out)]) == 2, change
        assert not out.exists()
        assert main(["--no-config", "run", path, "-n", "1", "--set", change]) == 2, change
    assert "negative" in capsys.readouterr().err

    ws, mid = _open(tmp_path, path)
    with pytest.raises(BuildError, match="negative"):
        rates.update_rate(ws, mid, "W", "-3")
    rbd = ws.get(mid).rbd                  # left as it was
    assert rbd.rates[0]["value"] == 9
    assert float(paths.get_value(ws, mid, f"block:{name}.{law}_params[0]")) == 9
    with pytest.raises((BuildError, InputRuleViolation)):
        paths.apply_assignment(ws, mid, f"block:{name}.{law}_params[0]=-3")
    assert float(paths.get_value(ws, mid, f"block:{name}.{law}_params[0]")) == 9

    row = batch.run_variants(ws, mid, [{"label": "bad", "assignments": ["rate:W=-3"]}],
                             num_runs=1)[0]
    assert "negative" in row["error"] and "summary" not in row


def test_a_variant_whose_rates_cross_does_not_run(tmp_path):
    """Two rates, each a fair value, that leave a minimum above its maximum."""
    path = _model(tmp_path, "repair", [1, 5, 0], dist=10, rate=1)
    ws, mid = _open(tmp_path, path)
    row = batch.run_variants(ws, mid, [{"label": "x", "assignments": ["rate:W=9"]}],
                             num_runs=1)[0]
    assert "Min must be less than or equal to Max" in row["error"]


def test_a_bad_delay_already_there_does_not_block_other_edits(tmp_path):
    path = _model(tmp_path, "pre_ldt", [-3, 24, 0])
    out = tmp_path / "out.rbds"
    assert main(["--no-config", "set", path, "system.runs=5", "-o", str(out)]) == 0


def test_a_new_delay_law_and_its_parameters_are_one_edit(tmp_path):
    ws, mid = _open(tmp_path, str(TOASTER))
    name = ws.get(mid).rbd.section("BLOCK_DATA").rows[-1]["blockName"]
    paths.apply_assignments(ws, mid, [f"block:{name}.pre_ldt_dist=triangular",
                                      f"block:{name}.pre_ldt_params=1,2,3"])
    assert paths.get_value(ws, mid, f"block:{name}.pre_ldt_params") == [1, 2, 3]


@pytest.mark.parametrize("dist, params", [
    (4, [5, -1, 0]), (9, [3, 1, 0]), (10, [-1, 1, 0]), (14, [1, 5, 3]), (15, [2, 5, -1]),
    (19, [-1, 0, 0]), (3, [4, 1.5, 0]), (5, [1.5, 2, 0]), (21, [1, -1, 0]), (8, [-1, 1, 0])])
def test_what_a_delay_may_not_be(dist, params):
    assert validate_distro_params(dist, params, "delay") is not None
    assert delay_error(dist, params, "delay") is not None


@pytest.mark.parametrize("dist, params", [
    (19, [0, 0, 0]), (4, [0, 0, 0]), (10, [0, 0, 0]), (8, [0, 1, 0]), (8, [5, 0, 0]),
    (4, [1e12, 0, 0]), (15, [2, 5, 1]), (4, [5, 0, -7])])
def test_a_delay_that_only_changes_nothing_or_is_long_still_runs(dist, params):
    assert delay_error(dist, params, "delay") is None


def test_a_normal_mean_may_be_zero_as_in_raptor_7():
    assert validate_distro_params(8, [0.0, 1.0, 0.0], "failure") is None
    assert validate_distro_params(8, [-0.1, 1.0, 0.0], "failure") == (
        "failure Mean must be greater than or equal to 0")


@pytest.mark.gui
def test_a_new_delay_law_from_the_inspector_has_valid_parameters():
    """Fixed 0 changed to Triangular left 0, 0, 0, which has no shape."""
    from PySide6.QtWidgets import QApplication

    from raptor.core.distro_rules import OFFERED
    from raptor.gui.ui.diagram import DiagramView
    app = QApplication.instance() or QApplication([])
    view = DiagramView()
    view.load_rbd(load_model_file(str(TOASTER)))
    bid = next(iter(view.blocks))
    for which, change in (("pre", lambda c: view.set_block_ldt_dist(bid, "pre", c)),
                          ("post", lambda c: view.set_block_ldt_dist(bid, "post", c)),
                          ("pm", lambda c: view.set_block_pm_dist(bid, c))):
        first = getattr(view.blocks[bid], f"{which}_dist")
        for code in OFFERED["delay"]:
            change(code)
            block = view.blocks[bid]
            assert getattr(block, f"{which}_dist") == code
            params = getattr(block, f"{which}_params")
            assert validate_distro_params(code, params, "x") is None, (which, code)
            if code != first:
                view._stack.undo()                 # one step
                assert getattr(view.blocks[bid], f"{which}_dist") == first
    assert app is not None
