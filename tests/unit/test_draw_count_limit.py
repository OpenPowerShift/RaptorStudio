"""Parameters that are loop counts of a random draw are capped (#731), and a
row's parameter count never sizes a loop (#735)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from raptor.api.validate import issues
from raptor.core.distro_rules import (
    MAX_DRAW_COUNT, param_error, params_for_mean, validate_distro_params)
from raptor.core.fileio.model_file import load_model_file
from raptor.core.fileio.rbd import load_rbd
from raptor.core.storage_estimate import cycles_per_time

ROOT = Path(__file__).resolve().parents[2]
TOASTER = ROOT / "new_docs/models/Toaster_Weibull.rbds"

#: (code, index of the count, a valid parameter set)
COUNTS = [(1, 0, [2.0, 2.0, 0.0]), (1, 1, [2.0, 2.0, 0.0]), (2, 0, [3.0, 0.0, 0.0]),
          (3, 0, [10.0, 0.5, 0.0]), (5, 0, [2.0, 1.0, 0.0]), (6, 0, [2.0, 1.0, 0.0]),
          (11, 0, [3.0, 1.0, 0.0]), (12, 0, [2.0, 3.0, 1.0]), (12, 1, [2.0, 3.0, 1.0])]


@pytest.mark.parametrize("code, idx, values", COUNTS)
def test_the_limit_is_exact_and_the_message_names_the_parameter(code, idx, values):
    values = list(values)
    values[idx] = float(MAX_DRAW_COUNT)
    assert validate_distro_params(code, values, "failure") is None
    values[idx] += 1
    message = validate_distro_params(code, values, "failure")
    assert message is not None and "must be at most 1,000,000" in message
    assert param_error(code, idx, values[idx], "failure") == message


@pytest.mark.parametrize("code, values", [
    (4, [9e8, 0.0, 0.0]), (13, [9e8, 0.0, 0.0]), (15, [9e8, 9e8, 0.0]),
    (9, [0.0, 9e8, 0.0]), (5, [2.0, 9e8, 0.0]), (6, [2.0, 9e8, 9e8])])
def test_a_large_value_that_is_not_a_count_is_still_allowed(code, values):
    assert validate_distro_params(code, values, "failure") is None


@pytest.mark.parametrize("code", [2, 3])
@pytest.mark.parametrize("mean", [8760.0, 600_000.0, 5e6])
def test_seeded_counts_stay_valid(code, mean):
    assert validate_distro_params(code, params_for_mean(code, mean), "x") is None


@pytest.mark.parametrize("fields", [
    {"fail_dist": 5, "fail_params": [9e8, 1, 0]},
    {"fail_dist": 3, "fail_params": [9e8, 0.5, 0]},
    {"repair_dist": 2, "repair_params": [9e8, 0, 0]},
    {"pre_ldt_dist": 5, "pre_ldt_params": [9e8, 1, 0]},
    {"post_ldt_dist": 6, "post_ldt_params": [9e8, 1, 0]},
    {"uses_pm": True, "pm_duration_dist": 3, "pm_params": [9e8, 0.5, 0]},
])
def test_validate_reports_it_wherever_a_block_draws(tmp_path, fields):
    doc = json.loads(TOASTER.read_text(encoding="utf-8"))
    doc["elements"]["blocks"][0].update(fields)
    path = tmp_path / "m.rbds"
    path.write_text(json.dumps(doc), encoding="utf-8")
    found = [str(i) for i in issues(load_model_file(path)) if i.severity == "error"]
    assert len(found) == 1 and "must be at most 1,000,000" in found[0]


def test_a_huge_parameter_count_does_not_size_a_loop():
    rbd = load_rbd(str(ROOT / "tests/golden/MotorDemo/input.rbd"))
    before = [str(i) for i in issues(rbd)]
    rate = cycles_per_time(rbd)
    for row in rbd.sections["BLOCK_DATA"].rows:
        row["#FParam"] = row["#RParam"] = "1e100"
    assert [str(i) for i in issues(rbd)] == before
    assert cycles_per_time(rbd) == rate


def test_a_count_column_of_zero_does_not_hide_the_limit():
    rbd = load_rbd(str(ROOT / "tests/golden/MotorDemo/input.rbd"))
    row = next(r for r in rbd.sections["BLOCK_DATA"].rows if r.get("ID") != "0")
    row.update({"FDist": "5", "#FParam": "0", "FParam1": "900000000", "FParam2": "1"})
    assert any("must be at most 1,000,000" in str(i) for i in issues(rbd))
