"""Read a run's answer in the form the cases state it."""
from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

#: Log words that are remarks rather than states ("StessLevel" is Raptor's spelling).
NOTICES = ("Sparing", "StessLevel")


def history(events: Iterable[Any], name: str) -> str:
    """The states one object settled in, as "time State, time State".

    Only the last state logged at an instant counts. Left out, because they are
    not states or cannot change the answer: anything at the instant the run
    ends, stock notices and stress changes. The system starts Green and a node
    starts Good; the log only mentions them when that changes.
    """
    events = list(events)
    end = max(event.time for event in events)
    settled: dict[float, str] = {}
    if name == "System":
        settled[0.0] = "Green"
    elif any(event.kind == "Node" and event.name.lower() == name.lower() for event in events):
        settled[0.0] = "Good"
    for event in events:
        if name == "System":
            if event.name != "State_change" or event.new == "Mission":
                continue
        elif event.name.lower() != name.lower():
            continue
        if event.new in NOTICES or event.time == end > 0:
            continue
        settled[event.time] = event.new
    steps: list[str] = []
    last = None
    for time, state in settled.items():
        if state != last:
            steps.append(f"{time:g} {state}")
        last = state
    return ", ".join(steps)


def availability(result: Any) -> float:
    """The availability the End of Run report prints."""
    line = next(line for line in result.eor if line.startswith("Availability"))
    return float(re.split(r"\s+", line.strip())[1])


def figure(result: Any, row: str) -> str:
    """The values on one row of the End of Run report.

    *row* is the row's first word, or "TABLE row": the first such row after a
    line that holds the word TABLE. Several words are looked for in turn.
    """
    *waiting, name = row.split()
    for line in "\n".join(result.eor).splitlines():
        words = line.split()
        if not waiting and words[:1] == [name]:
            return " ".join(words[1:])
        if waiting and waiting[0] in words:
            waiting.pop(0)
    raise KeyError(row)
