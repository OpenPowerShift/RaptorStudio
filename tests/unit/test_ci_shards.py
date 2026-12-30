"""How `RAPTOR_TEST_SHARD` splits the tests between CI jobs (`tests/conftest.py`)."""
from __future__ import annotations

import re
import sys
from pathlib import Path

from tests.conftest import shard_slots

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "new_docs" / "tools"))

import check_numbers  # noqa: E402


def test_slow_tests_are_dealt_longest_first_to_the_emptiest_job():
    """9 and 7 open the two jobs. 5 joins 7 (12), 4 joins 9 (13), 2 joins 12 (14)."""
    slots = shard_slots({"a": 2.0, "b": 9.0, "c": 5.0, "d": 7.0, "e": 4.0}, 2)
    assert slots == {"b": 0, "d": 1, "c": 1, "e": 0, "a": 1}


def test_every_test_gets_one_job_whatever_order_they_were_collected_in():
    costs = {f"test_{i}": (None if i % 3 else float(i % 5)) for i in range(60)}
    slots = shard_slots(costs, 6)
    assert slots.keys() == costs.keys()
    assert set(slots.values()) <= set(range(6))
    assert shard_slots(dict(reversed(costs.items())), 6) == slots


def test_a_test_with_no_cost_does_not_move_when_a_slow_one_is_added():
    quick = {f"test_{i}": None for i in range(20)}
    before = shard_slots(quick, 6)
    after = shard_slots({**quick, "slow": 600.0}, 6)
    assert {test: after[test] for test in quick} == before


def test_a_row_is_known_by_its_settings_and_a_new_one_gets_its_models_middle_value(monkeypatch):
    rows = [("Farm.rbds", "Availability", 0.9, 0.1, 200, "note", {"jobs": 2})]
    same = [("Farm.rbds", "MDT", 5.0, 0.1, 200, "another note", {"jobs": 2})]
    new = [("Farm.rbds", "Availability", 0.9, 0.1, 500, "note")]
    assert check_numbers.row_key(rows) == check_numbers.row_key(same) != check_numbers.row_key(new)
    monkeypatch.setattr(check_numbers, "_SECONDS", {
        check_numbers.row_key(rows): 90.0, "Farm.rbds a": 10.0, "Farm.rbds b": 30.0, "Other.rbds c": 1.0})
    assert check_numbers.cost(rows) == 90.0
    assert check_numbers.cost(new) == 30.0
    assert check_numbers.cost([("Unmeasured.rbds", "MDT", 5.0, 0.1, None, "note")]) is None


def _long_checks_job(workflow):
    text = (Path(__file__).resolve().parents[2] / ".github" / "workflows" / workflow).read_text(encoding="utf-8")
    return re.search(r"^  long-checks:\n(.*?)(?=^  [\w-]+:\n|\Z)", text, re.M | re.S).group(1)


def test_the_release_runs_the_long_checks_with_the_push_workflows_shards_and_limits():
    """The release once ran them with fewer jobs and a shorter limit than CI, so
    a check that passed on `main` could still have stopped a release."""
    settings = (r"^    timeout-minutes: (\d+)", r"^        shard: (.+)", r"RAPTOR_TEST_SHARD: (.+)",
                r'RAPTOR_TEST_TIMEOUT: "(\d+)"', r'RAPTOR_DOCS_MAX_JOBS: "(\d+)"')
    push, release = ([re.search(s, _long_checks_job(w), re.M).group(1) for s in settings]
                     for w in ("tests.yml", "release.yml"))
    assert push == release
    job_minutes, test_seconds = int(push[0]), int(push[3])
    assert test_seconds < job_minutes * 60, "the job would be stopped before the test that hung is named"


def test_the_release_builds_only_after_both_test_jobs():
    text = (Path(__file__).resolve().parents[2] / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    build = re.search(r"^  build:\n.*?needs: \[(.*?)\]", text, re.M | re.S).group(1)
    assert {"test", "long-checks"} <= set(build.split(", "))


def test_a_manual_release_run_fetches_the_commit_it_takes_newer_files_from():
    """A job that checks out the tag alone does not have the branch's commit, so
    `git checkout <that commit> -- files` fails. It stopped the 0.13.0 rebuild."""
    text = (Path(__file__).resolve().parents[2] / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    jobs = re.split(r"^  (?=[\w-]+:\n)", text, flags=re.M)
    takes_files = [job for job in jobs if "git checkout ${{ github.sha }} --" in job]
    assert len(takes_files) == 2
    assert all("fetch-depth: 0" in job for job in takes_files)
