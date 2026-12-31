"""What the Overview and the Drivers say over the mission or the non-mission
phases alone.

Their own words are written about the whole run. Under the Phases control's
other two choices they take theirs from here, so that no figure of some
phases reads as one of the run. Kept free of Qt so `raptor.gui.i18n` can
read it.
"""
from __future__ import annotations

from raptor.api import phase_scope

#: The Overview, per scope: what stands under each card ("Availability" to
#: "System_Failures"), then the health bar, the summary and the run list
OVERVIEW: dict[str, dict[str, str]] = {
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
        "none_started": "No outage started in these phases in any run: the "
                        "downtime here is in outages that began in a "
                        "non-mission phase.",
        "not_reached": "No run reached the mission phases, so they have no "
                       "figures.",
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
        "none_started": "No outage started in these phases in any run: the "
                        "downtime here is in outages that began in a mission "
                        "phase.",
        "not_reached": "No run reached the non-mission phases, so they have "
                       "no figures.",
        "time": "Each run spent {time}{unit} in the non-mission phases.",
    },
}

#: The Drivers page, per scope, where it says what a share is a share of.
DRIVERS: dict[str, dict[str, str]] = {
    phase_scope.MISSION: {
        "not_reached": OVERVIEW[phase_scope.MISSION]["not_reached"],
        "none": "The system was never down in the mission phases, in "
                "{runs:,} runs, so there is no downtime to explain.",
        "none_capacity": "The system was never down in the mission phases, in "
                         "{runs:,} runs, but some demand was still not "
                         "delivered: the capacity loss is below.",
        "causes": "All the downtime in the mission phases, by what the time "
                  "went on.",
        "starters": "Share of the downtime in the mission phases, in outages "
                    "each one started. The line is ± 2 standard errors.",
        "footer": "{runs} runs · down {time} {unit} a run in the mission "
                  "phases · outages started there: {outages} · error bars are "
                  "± 2 standard errors",
    },
    phase_scope.NON_MISSION: {
        "not_reached": OVERVIEW[phase_scope.NON_MISSION]["not_reached"],
        "none": "The system was never down in the non-mission phases, in "
                "{runs:,} runs, so there is no downtime to explain.",
        "none_capacity": "The system was never down in the non-mission phases, "
                         "in {runs:,} runs, but some demand was still not "
                         "delivered: the capacity loss is below.",
        "causes": "All the downtime in the non-mission phases, by what the "
                  "time went on.",
        "starters": "Share of the downtime in the non-mission phases, in "
                    "outages each one started. The line is ± 2 standard "
                    "errors.",
        "footer": "{runs} runs · down {time} {unit} a run in the non-mission "
                  "phases · outages started there: {outages} · error bars are "
                  "± 2 standard errors",
    },
}
#: in place of the Drivers page's period-by-period section
YEARS = ("Downtime year by year covers all phases: choose All phases "
                    "to see it.")

#: beside the control
FOLLOWS = "Overview, Drivers and Charts follow this choice."
ASIDE = "This page always covers all phases."
#: in place of the Story, whose verdict is on the whole run
STORY_ASIDE = ("The target verdict, the main cause of downtime and the "
               "Advisor's findings cover all phases: choose All phases to see "
               "them.")
#: before the precision line, which always measures the whole run
PRECISION_ALL = "Over all phases:"
#: in the status bar, whose readouts follow the run and not the control
STATUS_ALL = "All phases:"
STATUS_TIP = ("The status bar always covers all phases. The Results panel "
              "shows the phases chosen there.")


def texts() -> list[str]:
    """Every text above, for the catalogue."""
    held = [text for words in (OVERVIEW, DRIVERS) for scope in words.values()
            for text in scope.values()]
    return [*held, YEARS, FOLLOWS, ASIDE, STORY_ASIDE, PRECISION_ALL,
            STATUS_ALL, STATUS_TIP]
