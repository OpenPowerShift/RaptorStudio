"""How `RAPTOR_TEST_SHARD` splits the tests between CI jobs (`tests/conftest.py`)."""
from __future__ import annotations

from tests.conftest import shard_slots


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
