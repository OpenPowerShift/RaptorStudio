"""Every way of ordering spares: what arrives, when it is paid for and what is logged.

A shared pool and a block's own stock each have routine deliveries, emergency
orders and stock-level orders. All six are kept apart in `pool.py`, as in the
source, so each is checked against the same rules.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from raptor.core.engine import pool
from raptor.core.engine.pool import ResourceQueue
from raptor.core.scheduler import Scheduler

#: Name: the process, how many it brings, whether it is paid for when ordered
#: (a routine delivery is paid for when it arrives), and whether it is shipped
#: as an emergency.
ORDERS = {
    "pool routine": (pool.generate_spares_process, 3, False, False),
    "pool emergency": (pool.order_a_spare_process, 1, True, True),
    "pool stock level": (pool.order_stock_process, 4, True, False),
    "own routine": (pool.generate_custom_spares_process, 3, False, False),
    "own emergency": (pool.order_a_custom_spare_process, 1, True, True),
    "own stock level": (pool.order_custom_stock_process, 4, True, False),
}
PRICE, SHIPPING, WAIT = 10.0, 7.0, 5.0


def _order(name: str, *, costs: bool, log: bool, until: float):
    process, quantity, *_ = ORDERS[name]
    owner = SimpleNamespace(
        id=1, name="Pump", pool_name="Shelf", new_spares=3, new_spares_arrival=WAIT, emergency_time=WAIT,
        emer_time=WAIT, slo_time=WAIT, spare_cost=PRICE, emergency_shipping_cost=SHIPPING)
    paid = SimpleNamespace(add_cost=0.0, sp_cost=0.0, es_cost=0.0)
    stock, scheduler = ResourceQueue(resources=0), Scheduler()
    logs: list[str] = []
    woken: list[tuple[float, int]] = []
    assert not stock.request(7, 1), "a block is waiting for the first spare"
    own = name.startswith("own")
    shelf = (lambda: stock) if process is pool.generate_custom_spares_process else stock
    scheduler.schedule_process(process(
        owner, shelf, scheduler, lambda block, _reason, _kind=None: woken.append((scheduler.time, block)), logs,
        *([quantity] if "level" in name else []), events_file=log,
        **{"block_stats" if own else "pool_stats": paid if costs else None}))
    scheduler.run_until(until)
    return stock, paid, logs, woken


@pytest.mark.parametrize("costs", [False, True])
@pytest.mark.parametrize("log", [False, True])
@pytest.mark.parametrize("name", ORDERS)
def test_an_order_arrives_once_whether_or_not_it_is_costed_or_logged(name: str, log: bool, costs: bool) -> None:
    quantity = ORDERS[name][1]
    stock, _paid, logs, woken = _order(name, costs=costs, log=log, until=WAIT + 1)
    assert woken == [(WAIT, 7)]
    assert (stock.arrivals, stock.resources) == (quantity, quantity - 1)
    assert bool(logs) == log


@pytest.mark.parametrize("name", ORDERS)
def test_an_order_is_paid_for_when_it_is_placed_and_a_routine_delivery_when_it_arrives(name: str) -> None:
    _, quantity, on_order, emergency = ORDERS[name]
    price = quantity * PRICE
    before = _order(name, costs=True, log=False, until=WAIT - 1)[1]
    after = _order(name, costs=True, log=False, until=WAIT + 1)[1]
    assert before.add_cost + before.sp_cost == (price if on_order else 0.0)
    assert after.add_cost + after.sp_cost == price
    assert after.es_cost == (SHIPPING if emergency else 0.0)
