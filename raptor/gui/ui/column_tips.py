"""What each column of the Results tables counts, for its heading's tooltip.

A heading is one or two words, and the same word means different things on
different pages ("Initial" is a stock on Sparing and money on Cost), so the
tips are by page first. `docs/panels.adoc` describes the pages; these say how
to read one number.
"""
from __future__ import annotations

from PySide6.QtWidgets import QTableWidget

from raptor.gui import i18n

_EACH = "Average over the runs."
_PER_RUN = " " + _EACH

_ANY = {
    "Measure": "What is measured. Point at a name for its meaning.",
    "St. dev.": "Sample standard deviation: how much the per-run values "
                "spread out.",
    "Block": "The block's name in the model.",
    "Name": "The element's name in the model.",
    "Total": "The other columns added up." + _PER_RUN,
}

_SPARING = {
    "Pool": "The spare pool's name in the model.",
    "Spare source": "Where the block gets its spares: its own stock (custom), "
                    "a spare pool, or an unlimited supply.",
    "Min used": "The fewest spares the block used in any one run.",
    "Avg used": "Spares the block used in a run." + _PER_RUN,
    "Max used": "The most spares the block used in any one run.",
    "Initial": "Spares in stock when a run starts.",
    "New spares": "Spares that arrived in a run, from routine, stock-level and "
                  "emergency orders." + _PER_RUN,
    "Min stock": "The lowest stock reached in a run." + _PER_RUN,
    "Avg stock": "The stock held, averaged over the time of a run and then "
                 "over the runs.",
    "Max stock": "The highest stock reached in a run." + _PER_RUN,
    "End stock": "Spares in stock when a run ends." + _PER_RUN,
    "Delays": "How many times in a run a spare was needed and none was in "
              "stock, so the work had to wait. It is a count, not a time: 0.81 "
              "means about 0.81 waits per run, for the whole pool. The "
              "time spent waiting is on the Drivers page." + _PER_RUN,
}

_RESOURCES = {
    "Resource": "The resource's name in the model.",
    "Initial": "Units free when a run starts.",
    "Min available": "The fewest units free at once in a run." + _PER_RUN,
    "Avg available": "The units free, averaged over the time of a run and then "
                     "over the runs.",
    "Max available": "The most units free at once in a run." + _PER_RUN,
    "End available": "Units free when a run ends." + _PER_RUN,
    "Delays": "How many times in a run work needed this resource and too few "
              "units were free, so it had to wait. It is a count, not a time. "
              "A wait by planned maintenance counts twice, as in Raptor 7. The "
              "time spent waiting is on the Drivers page." + _PER_RUN,
}

_COST = {
    "Item": "What the money was spent on.",
    "Value": "Cost of a run." + _PER_RUN,
    "Level": "The hierarchy the block is in.",
    "ID": "The hierarchy's number in the model.",
    "Purchase": "Initial cost, charged once in each run. It is 0 when "
                "Statistics from is later than the start.",
    "Operating": "Every cost of the block's states: running, repair, idle, "
                 "holds, standby, planned maintenance and done." + _PER_RUN,
    "Sparing": "Initial spares, new spares and emergency shipping for the "
               "block's own stock. A block that uses a spare pool has its "
               "spares under the pool." + _PER_RUN,
    "Disposal": "The fixed cost when a block is done: failed for good, or no "
                "longer needed." + _PER_RUN,
    "Events": "Cost of the events in the hierarchy." + _PER_RUN,
    "Good": "Running cost: the time the block was running." + _PER_RUN,
    "Repair": "Repair cost: the fixed cost of each repair and the time spent "
              "on it." + _PER_RUN,
    "Idle": "Cost of the time the block was good but idle." + _PER_RUN,
    "Repair hold": "Cost of the time a repair waited, for a spare, a resource "
                   "or a logistics delay." + _PER_RUN,
    "PM": "Planned maintenance cost: the fixed cost of each one and the time "
          "spent on it." + _PER_RUN,
    "PM hold": "Cost of the time planned maintenance waited, for a spare, a "
               "resource or a logistics delay." + _PER_RUN,
    "Standby": "Cost of the time the block was on standby." + _PER_RUN,
    "Done": "Cost of the time after the block was done: failed for good, or no "
            "longer needed." + _PER_RUN,
    "Initial": "Cost at the start of a run: the initial stock, the resource's "
               "units, or the event's initial cost.",
    "Initial spares": "Cost of the spares in stock when a run starts.",
    "New spares": "Cost of the spares bought during a run." + _PER_RUN,
    "Emergency shipping": "Extra shipping paid for emergency spares in a "
                          "run." + _PER_RUN,
    "Per use": "Cost charged each time the resource was used." + _PER_RUN,
    "Cost per use": "Cost charged each time the resource was used." + _PER_RUN,
    "Per time cost": "Cost for all the time the resource was used; not a "
                     "rate." + _PER_RUN,
    "Per use cost": "Cost charged each time the resource was used." + _PER_RUN,
    "New Spares / Per-Time": "For a spare pool, the cost of spares bought "
                             "during a run. For a resource, the cost for all "
                             "the time it was used; not a rate." + _PER_RUN,
    "Emer. Shipping / Per-Use": "For a spare pool, extra shipping paid for "
                                "emergency spares. For a resource, the cost "
                                "charged each time it was used." + _PER_RUN,
    "Success": "Cost of the times the event succeeded." + _PER_RUN,
    "Failure": "Cost of the times the event failed." + _PER_RUN,
}

_CAPACITY = {
    "Node": "The node's name in the model. SystemCapacity is the whole system.",
    "Ave Flow": "Flow through the node, averaged over the time of a run and "
                "then over the runs.",
    "Ave Cap": "Flow the node could have passed, averaged over the time of a "
               "run and then over the runs.",
    "Usage": "Average flow divided by average capacity: how much of what the "
             "node could pass was used." + _PER_RUN,
    "Capability": "Average capacity divided by the highest capacity: how much "
                  "of the node's best was there to use." + _PER_RUN,
}

_EXTENDED = {
    "Failures %": "The block's share of all block failures in a run." + _PER_RUN,
    "Downtime %": "The block's share of all the blocks' time not working added "
                  "up: repair, planned maintenance, holds, idle and done. A "
                  "block can be down while the system is up." + _PER_RUN,
    "Cost %": "The block's share of the cost of all the blocks." + _PER_RUN,
}

_WEAK_LINK = {
    "Availability": "The share of the time the element was good. The lowest "
                    "are the weakest." + _PER_RUN,
}

_PAGES = {"Sparing": _SPARING, "Resources": _RESOURCES, "Cost": _COST,
          "Capacity": _CAPACITY, "Extended results": _EXTENDED,
          "Weak Link": _WEAK_LINK}


def tip(page: str, heading: str) -> str:
    """The tip for a heading on a page, both in English; "" if none."""
    return _PAGES.get(page, {}).get(heading) or _ANY.get(heading, "")


def add_tips(page: str, table: QTableWidget) -> None:
    """Give each heading of `table` without a tooltip its tip."""
    own = {**_ANY, **_PAGES.get(page, {})}
    translated = {i18n.tr(heading): heading for heading in own}
    for column in range(table.columnCount()):
        item = table.horizontalHeaderItem(column)
        if item is not None and not item.toolTip():
            words = translated.get(item.text(), item.text())
            if found := tip(page, words):
                body = found.removesuffix(_PER_RUN)
                text = i18n.tr(body)
                if body != found:
                    text += " " + i18n.tr(_EACH)
                item.setToolTip(text)


__all__ = ["add_tips", "tip"]
