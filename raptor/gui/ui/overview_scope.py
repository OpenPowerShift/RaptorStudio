"""The Overview's words over the mission or the non-mission phases alone.

The page's own words are written about the whole run. Under the Phases
control's other two choices each card, the health bar and the summary take
theirs from here, so that no figure of some phases reads as one of the run.
"""
from __future__ import annotations

from raptor.api import phase_scope

#: per scope: what stands under each card ("Availability" to
#: "System_Failures"), then the health bar, the summary and the run list
TEXT: dict[str, dict[str, str]] = {
    phase_scope.MISSION: {
        "Availability": "fraction of mission-phase time working (full precision)",
        "Delivered capacity fraction":
            "share of the flow generated in the mission phases that was delivered",
        "MTBDE": "average of each run's mission-phase working time per outage "
                 "started there",
        "MDT": "avg. mission-phase time fully down per outage started there",
        "MTBM": "avg. mission-phase working time between maintenance",
        "MMT": "avg. duration of maintenance started in the mission phases",
        "System_Failures": "full failures per run, in the mission phases",
        "health": "Mission health",
        "health_tip":
            "How the time in the mission phases was split between the system "
            "states (averaged across runs):\nGreen = fully working · "
            "Yellow = degraded, still partially working · Red = fully down.",
        "suffix": " (mission time)",
        "column": "{name} (mission)",
        "about": "{name}, mission phases",
        "split3": "In the mission phases of {runs}, the system was fully "
                  "working {green} of the time, still partially working but "
                  "degraded {yellow}, and completely down {red}.",
        "split2": "In the mission phases of {runs}, the system was working "
                  "{green} of the time and completely down {red}.",
        "failed": "It went fully down in these phases {how}{between}.",
        "between": " — roughly once every {every}{unit} of mission-phase "
                   "working time",
        "never": "It never went fully down in these phases in any run.",
        "time": "Each run spent {time}{unit} in the mission phases.",
    },
    phase_scope.NON_MISSION: {
        "Availability":
            "fraction of non-mission-phase time working (full precision)",
        "Delivered capacity fraction":
            "share of the flow generated in the non-mission phases that was "
            "delivered",
        "MTBDE": "average of each run's non-mission-phase working time per "
                 "outage started there",
        "MDT": "avg. non-mission-phase time fully down per outage started there",
        "MTBM": "avg. non-mission-phase working time between maintenance",
        "MMT": "avg. duration of maintenance started in the non-mission phases",
        "System_Failures": "full failures per run, in the non-mission phases",
        "health": "Non-mission health",
        "health_tip":
            "How the time in the non-mission phases was split between the "
            "system states (averaged across runs):\nGreen = fully working · "
            "Yellow = degraded, still partially working · Red = fully down.",
        "suffix": " (non-mission time)",
        "column": "{name} (non-mission)",
        "about": "{name}, non-mission phases",
        "split3": "In the non-mission phases of {runs}, the system was fully "
                  "working {green} of the time, still partially working but "
                  "degraded {yellow}, and completely down {red}.",
        "split2": "In the non-mission phases of {runs}, the system was working "
                  "{green} of the time and completely down {red}.",
        "failed": "It went fully down in these phases {how}{between}.",
        "between": " — roughly once every {every}{unit} of non-mission-phase "
                   "working time",
        "never": "It never went fully down in these phases in any run.",
        "time": "Each run spent {time}{unit} in the non-mission phases.",
    },
}

#: beside the control
FOLLOWS = "Overview, Drivers and Charts follow this choice."
ASIDE = "This page always covers all phases."
#: in place of the Story, whose verdict is on the whole run
STORY_ASIDE = ("The target verdict, the main cause of downtime and the "
               "Advisor's findings cover all phases: choose All phases to see "
               "them.")
#: before the precision line, which always measures the whole run
PRECISION_ALL = "Over all phases:"
