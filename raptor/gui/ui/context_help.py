"""One registry for every context-sensitive Help target.

F1, a dialog's *Help* button and the Help viewer all read this module.
Keeping the mapping here means a moved section or a renamed dialog is one
edit, and the coverage test can compare it with the GUI rather than trusting
two hand-written lists to stay in step.

A target is ``(document, anchor)``, where ``document`` is a path from
`raptor.gui.ui.help_targets` and ``anchor`` is an explicit ``[[anchor]]`` in
that page. ``anchor`` is ``None`` for the top of a page.
"""
from __future__ import annotations

import re
from typing import Any

from raptor.gui import i18n
from raptor.gui.ui import help_targets

Target = tuple[str, str | None]

#: Dialog title -> target. Checked first, because a title can distinguish two
#: dialogs built by the same class (the three pool dialogs) and because most
#: dialogs are built as a plain ``QDialog``.
DIALOG_TITLES: dict[str, Target] = {
    "Preferences": (help_targets.DIALOG_SETTINGS, "dialog-preferences"),
    "Project Settings": (help_targets.DIALOG_SETTINGS, "dialog-project-settings"),
    "New block: failure, repair and sparing": (help_targets.DIALOG_SETTINGS, "dialog-new-block"),
    "Mass Edit": (help_targets.DIALOG_SETTINGS, "dialog-mass-edit"),
    "Empirical Data": (help_targets.DIALOG_DISTRIBUTIONS, "dialog-empirical"),
    "Import Block Library": (help_targets.DIALOG_DISTRIBUTIONS, "dialog-import-library"),
    "Import Data Table": (help_targets.DIALOG_DISTRIBUTIONS, "dialog-import-table"),
    "Spare Pools": (help_targets.DIALOG_POOLS, "dialog-spare-pools"),
    "Resource Pools": (help_targets.DIALOG_POOLS, "dialog-resource-pools"),
    "Triggers": (help_targets.DIALOG_POOLS, "dialog-triggers"),
    "Phases": (help_targets.DIALOG_POOLS, "dialog-phases"),
    "Phase value": (help_targets.DIALOG_POOLS, "dialog-phase-value"),
    "Expressions": (help_targets.DIALOG_DISTRIBUTIONS, "dialog-rates"),
    "Project Health": (help_targets.DIALOG_FILES, "dialog-project-health"),
    "Share-safe Copy": (help_targets.DIALOG_FILES, "dialog-share-safe"),
    "Differences": (help_targets.DIALOG_FILES, "dialog-differences"),
    "Version History": (help_targets.DIALOG_FILES, "dialog-version-history"),
    "Save Version": (help_targets.DIALOG_FILES, "dialog-save-version"),
    "Undo History": (help_targets.DIALOG_FILES, "dialog-undo-history"),
    "Export Tables": (help_targets.DIALOG_EXPORT, "dialog-export-tables"),
    "What If": (help_targets.DIALOG_STUDIES, "dialog-what-if"),
    "Sensitivity": (help_targets.DIALOG_STUDIES, "dialog-sensitivity"),
    "Optimise spares": (help_targets.DIALOG_STUDIES, "dialog-optimise-spares"),
    "Optimise maintenance": (help_targets.DIALOG_STUDIES, "dialog-optimise-maintenance"),
    "Optimise crews": (help_targets.DIALOG_STUDIES, "dialog-optimise-crews"),
    "Recommend changes": (help_targets.DIALOG_STUDIES, "dialog-recommend"),
    "Trials to Precision": (help_targets.DIALOG_PRECISION, "dialog-precision"),
    "Results Story": (help_targets.DIALOG_PRECISION, "dialog-results-story"),
    "Before and After": (help_targets.DIALOG_STUDIES, "dialog-before-and-after"),
    "Analytical Analysis": (help_targets.DIALOG_PRECISION, "dialog-analytical"),
    "Sweep": (help_targets.DIALOG_PRECISION, "dialog-sweep"),
    "Compare": (help_targets.DIALOG_PRECISION, "dialog-compare"),
    "Paste Special": (help_targets.DIALOG_EDITING, "dialog-paste-special"),
    "Edit Image": (help_targets.DIALOG_EDITING, "dialog-edit-image"),
    "Select Elements": (help_targets.DIALOG_EDITING, "dialog-select-elements"),
    "Save Options": (help_targets.DIALOG_FILES, "dialog-save-options"),
    "Save to Part Library": (help_targets.DIALOG_EDITING, "dialog-save-to-library"),
    "Run a command": (help_targets.DIALOG_EDITING, "dialog-command-search"),
    "New breakpoint": (help_targets.DIALOG_DEBUGGER, "dialog-breakpoint"),
    "Edit breakpoint": (help_targets.DIALOG_DEBUGGER, "dialog-breakpoint"),
    "Continue with limits": (help_targets.DIALOG_DEBUGGER, "dialog-continue-limits"),
    "Expression help": (help_targets.DIALOG_DEBUGGER, "dialog-expression-help"),
    "New group": (help_targets.DIALOG_DEBUGGER, "dialog-breakpoint-group"),
    "Edit group": (help_targets.DIALOG_DEBUGGER, "dialog-breakpoint-group"),
    "Watch expression": (help_targets.PANEL_DEBUG, "panel-breakpoints"),
    "Import breakpoints": (help_targets.DIALOG_DEBUGGER, "dialog-import-breakpoints"),
    "failure distribution": (help_targets.DIALOG_DISTRIBUTIONS, "dialog-distribution"),
    "repair distribution": (help_targets.DIALOG_DISTRIBUTIONS, "dialog-distribution"),
    "Failure distribution": (help_targets.DIALOG_DISTRIBUTIONS, "dialog-distribution"),
    "Repair distribution": (help_targets.DIALOG_DISTRIBUTIONS, "dialog-distribution"),
    "Phase length distribution": (help_targets.DIALOG_DISTRIBUTIONS, "dialog-distribution"),
    "Extract Hierarchy": (help_targets.DIALOG_EDITING, "dialog-extract-hierarchy"),
    "Patterns": (help_targets.DIALOG_EDITING, "dialog-patterns"),
    "Edit Pattern": (help_targets.DIALOG_EDITING, "dialog-patterns"),
    "Isolated hierarchy run": (help_targets.DIALOG_EDITING, "dialog-extract-hierarchy"),
    "Export Data Files": (help_targets.DIALOG_EXPORT, "dialog-export-data-files"),
    "All items": (help_targets.DIALOG_PRECISION, "dialog-all-items"),
    "Domain Diagram": (help_targets.DIALOG_EXPORT, "dialog-domain-diagram"),
    "Zoom Percent": (help_targets.DIALOG_EDITING, "dialog-zoom"),
    "Find and Replace": (help_targets.DIALOG_EDITING, "dialog-find-replace"),
    "Single Point Failure File": (help_targets.DIALOG_EXPORT, "dialog-single-point-failures"),
    "Fixed Yearly Costs": (help_targets.PANEL_RUN, "fixed-costs"),
    "Issues": (help_targets.DIALOG_EDITING, "dialog-issues"),
    "Print": (help_targets.DIALOG_EXPORT, "dialog-print"),
    "Details": (help_targets.DIALOG_PRECISION, "dialog-chart-details"),
    "Duplicate in Parallel": (help_targets.DIALOG_EDITING, "dialog-count"),
    "Array": (help_targets.DIALOG_EDITING, "dialog-count"),
    "Keyboard Shortcuts": (help_targets.HELP, "help-shortcuts"),
    "PDF manual not found": (help_targets.HELP, "help-layers"),
    "Export PDF": (help_targets.DIALOG_EXPORT, "dialog-print"),
    "Failure Effects Report": (help_targets.PANEL_DEBUG, "panel-failure-effects"),
    "Failure Effects View": (help_targets.PANEL_DEBUG, "panel-failure-effects"),
    "Estimate failure law from experience": (help_targets.DIALOG_DISTRIBUTIONS, "dialog-experience"),
    "Estimate repair law from experience": (help_targets.DIALOG_DISTRIBUTIONS, "dialog-experience"),
}

#: Dialog class name -> target, for titles that vary or are translated.
DIALOG_CLASSES: dict[str, Target] = {
    "ImportTableDialog": (help_targets.DIALOG_DISTRIBUTIONS, "dialog-import-table"),
    "ExperienceDialog": (help_targets.DIALOG_DISTRIBUTIONS, "dialog-experience"),
    "PhasingDialog": (help_targets.DIALOG_POOLS, "dialog-phases"),
    "RatesDialog": (help_targets.DIALOG_DISTRIBUTIONS, "dialog-rates"),
    "ProjectHealthDialog": (help_targets.DIALOG_FILES, "dialog-project-health"),
    "ShareSafeDialog": (help_targets.DIALOG_FILES, "dialog-share-safe"),
    "DiffDialog": (help_targets.DIALOG_FILES, "dialog-differences"),
    "HistoryDialog": (help_targets.DIALOG_FILES, "dialog-version-history"),
    "FixedCostsDialog": (help_targets.PANEL_RUN, "fixed-costs"),
    "SaveVersionDialog": (help_targets.DIALOG_FILES, "dialog-save-version"),
    "UndoHistoryDialog": (help_targets.DIALOG_FILES, "dialog-undo-history"),
    "ExportTablesDialog": (help_targets.DIALOG_EXPORT, "dialog-export-tables"),
    "WhatIfDialog": (help_targets.DIALOG_STUDIES, "dialog-what-if"),
    "TornadoDialog": (help_targets.DIALOG_STUDIES, "dialog-sensitivity"),
    "SparesDialog": (help_targets.DIALOG_STUDIES, "dialog-optimise-spares"),
    "PmDialog": (help_targets.DIALOG_STUDIES, "dialog-optimise-maintenance"),
    "CrewsDialog": (help_targets.DIALOG_STUDIES, "dialog-optimise-crews"),
    "RecommendDialog": (help_targets.DIALOG_STUDIES, "dialog-recommend"),
    "PrecisionDialog": (help_targets.DIALOG_PRECISION, "dialog-precision"),
    "StoryPlayer": (help_targets.DIALOG_PRECISION, "dialog-results-story"),
    "AnalyticDialog": (help_targets.DIALOG_PRECISION, "dialog-analytical"),
    "SweepDialog": (help_targets.DIALOG_PRECISION, "dialog-sweep"),
    "CompareDialog": (help_targets.DIALOG_PRECISION, "dialog-compare"),
    "PasteSpecialDialog": (help_targets.DIALOG_EDITING, "dialog-paste-special"),
    "EditImageDialog": (help_targets.DIALOG_EDITING, "dialog-edit-image"),
    "SelectElementsDialog": (help_targets.DIALOG_EDITING, "dialog-select-elements"),
    "SaveOptionsDialog": (help_targets.DIALOG_FILES, "dialog-save-options"),
    "CountForm": (help_targets.DIALOG_EDITING, "dialog-count"),
    "CommandSearch": (help_targets.DIALOG_EDITING, "dialog-command-search"),
    "PatternDialog": (help_targets.DIALOG_EDITING, "dialog-patterns"),
    "IsolateDialog": (help_targets.DIALOG_EDITING, "dialog-extract-hierarchy"),
    "_SaveDialog": (help_targets.DIALOG_EDITING, "dialog-save-to-library"),
    "_EntityDialog": (help_targets.DIALOGS, "dialog-index"),
    "RankedItemsDialog": (help_targets.DIALOG_PRECISION, "dialog-all-items"),
    # The help window documents itself in the getting-help page.
    "HelpViewer": (help_targets.HELP, "help-viewer"),
    "BreakpointDialog": (help_targets.DIALOG_DEBUGGER, "dialog-breakpoint"),
    "ContinueLimitsDialog": (help_targets.DIALOG_DEBUGGER, "dialog-continue-limits"),
    "ExpressionHelpDialog": (help_targets.DIALOG_DEBUGGER, "dialog-expression-help"),
    "GroupDialog": (help_targets.DIALOG_DEBUGGER, "dialog-breakpoint-group"),
    "_RefPickDialog": (help_targets.DIALOG_DEBUGGER, "dialog-breakpoint"),
}

#: Dock title -> target, for docks whose class is a base Qt class or whose
#: title is the only stable name.
PANEL_TITLES: dict[str, Target] = {
    "Model Explorer": (help_targets.PANEL_MODEL_EXPLORER, "panel-model-explorer"),
    "Part Library": (help_targets.PANEL_PART_LIBRARY, "panel-part-library"),
    "Inspector": (help_targets.PANEL_INSPECTOR, "panel-inspector"),
    "Failure Effects": (help_targets.PANEL_DEBUG, "panel-failure-effects"),
    "Live Log": (help_targets.PANEL_DEBUG, "panel-live-log"),
    "Results": (help_targets.PANEL_RESULTS, "panel-results"),
    "Data Tables": (help_targets.PANEL_DATA_TABLES, "panel-data-tables"),
    "Run": (help_targets.PANEL_RUN, "panel-run"),
    "Advisor": (help_targets.PANEL_ADVISOR, "panel-advisor"),
    "Tags": (help_targets.PANEL_ADVISOR, "panel-tags"),
    "Breakpoints": (help_targets.PANEL_DEBUG, "panel-breakpoints"),
}

#: Dock, panel and central-widget class name -> target.
PANEL_CLASSES: dict[str, Target] = {
    "Backstage": (help_targets.PANEL_MAIN_WINDOW, "panel-file-view"),
    "ExplorerDock": (help_targets.PANEL_MODEL_EXPLORER, "panel-model-explorer"),
    "InspectorDock": (help_targets.PANEL_INSPECTOR, "panel-inspector"),
    "LibraryDock": (help_targets.PANEL_PART_LIBRARY, "panel-part-library"),
    "DataTablesDock": (help_targets.PANEL_DATA_TABLES, "panel-data-tables"),
    "ResultsDock": (help_targets.PANEL_RESULTS, "panel-results"),
    "ChartsPage": (help_targets.PANEL_RESULTS, "panel-charts"),
    "DriversPage": (help_targets.PANEL_RESULTS, "panel-drivers"),
    "StoryPage": (help_targets.PANEL_RESULTS, "panel-results"),
    "RunPanelDock": (help_targets.PANEL_RUN, "panel-run"),
    "RunPanel": (help_targets.PANEL_RUN, "panel-run"),
    "AdvisorDock": (help_targets.PANEL_ADVISOR, "panel-advisor"),
    "AdvisorPanel": (help_targets.PANEL_ADVISOR, "panel-advisor"),
    "TagsPanel": (help_targets.PANEL_ADVISOR, "panel-tags"),
    "LiveLogPanel": (help_targets.PANEL_DEBUG, "panel-live-log"),
    "BreakpointsPanel": (help_targets.PANEL_DEBUG, "panel-breakpoints"),
    "FevInspectorDock": (help_targets.PANEL_DEBUG, "panel-failure-effects"),
    "DiagramDock": (help_targets.PANEL_MAIN_WINDOW, "panel-canvas"),
    "QStatusBar": (help_targets.PANEL_MAIN_WINDOW, "panel-status-bar"),
}

#: Ribbon tab -> the chapter that describes its commands.
RIBBON_TABS: dict[str, Target] = {
    "Model": (help_targets.CMD_MODEL, None),
    "Arrange": (help_targets.CMD_ARRANGE, None),
    "Data": (help_targets.CMD_DATA, None),
    "Simulate": (help_targets.CMD_SIMULATE, None),
    "Analyse": (help_targets.CMD_ANALYSE, None),
    "Debug": (help_targets.CMD_DEBUG, None),
    "Results": (help_targets.CMD_RESULTS, None),
    "View": (help_targets.CMD_VIEW, None),
    "Help": (help_targets.CMD_HELP_TAB, None),
}

#: Fallback when a surface has no entry. Not the manual front page: the Help
#: overview explains the layers and where to go next.
FALLBACK: Target = (help_targets.HELP, "help-layers")


def _title(title: str) -> str:
    return (title or "").strip()


def _source_title(widget: Any) -> str:
    """The widget's title in English, which the tables above use, whatever
    language it is shown in."""
    title = widget.windowTitle() or ""
    return i18n.source_text(widget, "windowTitle", title) if title else ""


def resolve_title(title: str) -> Target | None:
    """Target for a dialog or dock title, exact or before a " — " detail."""
    title = _title(title)
    if not title:
        return None
    # "Advisor (3)" is the Advisor with three findings, not a new window.
    title = re.sub(r"\s*\(\d+\)$", "", title)
    head = title.split(" — ", 1)[0].strip()
    for candidate in (title, head):
        for table in (DIALOG_TITLES, PANEL_TITLES):
            if candidate in table:
                return table[candidate]
        folded = candidate.casefold()
        for table in (DIALOG_TITLES, PANEL_TITLES):
            for key, target in table.items():
                if key.casefold() == folded:
                    return target
    return None


def resolve_class(cls: type | str) -> Target | None:
    """Target for a dialog or panel class name."""
    name = cls if isinstance(cls, str) else cls.__name__
    return DIALOG_CLASSES.get(name) or PANEL_CLASSES.get(name)


def resolve_widget(widget: Any) -> Target | None:
    """Walk a focused widget's parents for the nearest mapped surface."""
    seen: set[int] = set()
    current = widget
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        try:
            title = _source_title(current)
        except (AttributeError, RuntimeError):
            title = ""
        target = resolve_title(title) or resolve_class(type(current))
        if target is not None:
            return target
        try:
            current = current.parentWidget()
        except (AttributeError, RuntimeError):
            current = None
    return None


def resolve_dialog(dialog: Any) -> Target | None:
    """Target for a dialog, by title then by its class."""
    try:
        target = resolve_title(_source_title(dialog))
    except (AttributeError, RuntimeError):
        target = None
    return target or resolve_class(type(dialog))
