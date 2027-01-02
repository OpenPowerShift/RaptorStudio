"""UI localisation: Qt Linguist (.ts -> .qm), loaded at start-up.

Qt's own translator is the best fit for a Qt application: it is already in
the runtime, understands contexts and plurals, and Qt Linguist edits the
catalogue. The alternatives are compared in docs/LOCALISATION.md.

Two kinds of source string exist:

* data-driven chrome (``CommandSpec.text``, ``Page.title``, ``Group.title``)
  which a source scan cannot see, and
* ordinary widget text written as Python literals (``QLabel("Recent")``,
  ``setToolTip("...")`` ...).

``tools/gen_locale_catalogue.py`` collects both into one ``.ts`` file.  The
first group is translated where the actions and tabs are built.  The second
is translated after a widget tree is constructed by :func:`translate_widgets`
-- walking the tree is far more robust than remembering to wrap a thousand
literal call sites, and it keeps the source English.
"""
from __future__ import annotations

import json
import re
import weakref
from functools import lru_cache
from pathlib import Path
from collections.abc import Iterable
from typing import Any, cast

from PySide6.QtCore import (
    QCoreApplication, QLibraryInfo, QLocale, QModelIndex, QTranslator, Qt,
    Signal,
)
from PySide6.QtGui import QAction, QFont, QFontInfo
from PySide6.QtWidgets import (
    QAbstractButton, QAbstractItemView, QApplication,
    QComboBox, QDoubleSpinBox, QGroupBox, QLabel, QLineEdit, QMenu,
    QPlainTextEdit, QSpinBox, QStatusBar, QTabWidget, QTextEdit, QWidget,
)

from raptor.gui import chart_strings  # noqa: E402

_LOCALE_DIR = Path(__file__).resolve().parent / "locale"
_TRANSLATOR: QTranslator | None = None
_QT_TRANSLATOR: QTranslator | None = None
_CURRENT = "en"
#: True once any non-English catalogue was installed in this process: an
#: English pass is then needed to put the English source back on screen.
_EVER_TRANSLATED = False
_SUPPORTED = {
    "en": "English",
    "de": "Deutsch",
    "es": "Español",
    "ja": "日本語",
    "pt_BR": "Português (Brasil)",
    "zh_CN": "简体中文",
}

#: The context the source scan writes widget literals to. Data-driven
#: strings keep their own contexts (Page/Group/Command) because that is how
#: they are looked up where the ribbon is built.
WIDGET_CONTEXT = "Gui"

#: Source code only: never translate the documentation or the MCP server.
#: (The generator enforces this; the constant documents the boundary.)
TRANSLATED_PACKAGES = ("raptor/gui",)

#: Windows already passed through :func:`translate_widgets`, so a focus
#: change inside the same window does not walk its whole tree again.
_TRANSLATED_WINDOWS: weakref.WeakSet = weakref.WeakSet()
#: Guards recursive translation while a widget setter emits focus events.
_TRANSLATING = False


def _catalogue(locale: str) -> Path:
    return _LOCALE_DIR / f"raptor_{locale}.qm"


#: Where a bare language falls back when no catalogue is named for it. The
#: one Portuguese catalogue is Brazilian; the one Chinese catalogue is
#: Simplified, so zh_TW still gets a readable UI rather than English. A
#: Japanese catalogue needs no regional fallback: ja_JP tries ja.
_LANGUAGE_FALLBACK = {"pt": "pt_BR", "zh": "zh_CN"}


def _catalogue_candidates(wanted: str) -> list[str]:
    """Locales to try for *wanted*, most specific first.

    ``pt_BR`` finds its own catalogue; a bare ``pt`` (or a system locale with
    no catalogue) falls back to Brazilian Portuguese, the one Portuguese
    catalogue shipped.  A bare ``zh`` (or ``zh_SG``) falls back to Simplified
    Chinese the same way, and an unknown ``fr_CA`` still tries ``fr``.
    """
    wanted = wanted.replace("-", "_")
    language = wanted.split("_", 1)[0]
    out = [wanted]
    if "_" in wanted:
        out.append(language)
    out.append(_LANGUAGE_FALLBACK.get(language, wanted))
    return list(dict.fromkeys(out))


def message_is_translated(message: Any) -> bool:
    """Whether one `<message>` of a `.ts` is finished, plurals included.

    A plural message keeps its text in `<numerusform>` children; it counts
    only when every form is filled in.
    """
    translation = message.find("translation")
    if translation is None or translation.get("type") == "unfinished":
        return False
    if message.get("numerus") == "yes":
        forms = translation.findall("numerusform")
        return bool(forms) and all((f.text or "").strip() for f in forms)
    return bool((translation.text or "").strip())


def _coverage(code: str) -> tuple[int, int]:
    """`(translated, total)` messages in the source `.ts`, or (0, 0)."""
    path = _LOCALE_DIR / f"raptor_{code}.ts"
    if not path.is_file():
        return 0, 0
    try:
        import xml.etree.ElementTree as ET
        root = ET.parse(path).getroot()
    except Exception:  # noqa: BLE001 - a damaged catalogue is just 0
        return 0, 0
    total = done = 0
    for message in root.iter("message"):
        total += 1
        if message_is_translated(message):
            done += 1
    return done, total


def coverage(code: str) -> dict[str, str | int | float | bool]:
    """Coverage of one shipped catalogue (a report, never a guess)."""
    done, total = _coverage(code)
    percent = round(100 * done / total, 1) if total else 0.0
    return {"locale": code, "translated": done, "total": total,
            "percent": percent, "complete": bool(total) and done == total}


def coverage_report() -> list[dict[str, str | int | float | bool]]:
    """`coverage()` for every non-English shipped catalogue."""
    report = []
    if _LOCALE_DIR.is_dir():
        for path in sorted(_LOCALE_DIR.glob("raptor_*.qm")):
            code = path.stem.removeprefix("raptor_")
            if code and code != "en":
                report.append(coverage(code))
    return report


def available_locales() -> list[tuple[str, str]]:
    """`(code, label)` for English and every shipped catalogue.

    A partial catalogue says so in its label; it is never presented as a
    complete translation.
    """
    out = [("en", "English")]
    for entry in coverage_report():
        code = str(entry["locale"])
        name = _SUPPORTED.get(code, code)
        if entry["total"] and not entry["complete"]:
            name = (f"{name} — {entry['translated']} of "
                    f"{entry['total']} strings ({entry['percent']}%)")
        out.append((code, name))
    return out


def current_locale() -> str:
    return _CURRENT


def _requested() -> str:
    try:
        from raptor.gui.ui import settings
        value = str(settings.get("appearance/language", "system") or "system")
    except Exception:  # noqa: BLE001 - before QSettings is usable
        value = "system"
    if value == "system":
        return QLocale.system().name()
    return value


def _qtbase_paths(code: str) -> list[Path]:
    """Where Qt may keep ``qtbase_<code>.qm`` (installed and bundled)."""
    out = [Path(QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath))
           / f"qtbase_{code}.qm"]
    # PyInstaller puts the PySide6 translations next to the bundle; also
    # accept our own translations folder for source checkouts that copy it.
    out.append(Path(__file__).resolve().parent / "translations"
               / f"qtbase_{code}.qm")
    return out


#: One character code is drawn differently in Japanese, Simplified and
#: Traditional Chinese. Left to itself, the system may pick the Traditional
#: font, whose full stop and comma sit in the middle of the line.
_FONTS: dict[str, tuple[str, ...]] = {
    "ja": ("Yu Gothic UI", "Meiryo", "Hiragino Sans", "Noto Sans CJK JP",
           "Noto Sans JP"),
    "zh_CN": ("Microsoft YaHei UI", "Microsoft YaHei", "PingFang SC",
              "Noto Sans CJK SC", "Noto Sans SC"),
}


#: The font a family name really gives, read before it had a substitute.
_RESOLVED: dict[str, str] = {}


def _prefer_fonts(app: QApplication, chosen: str) -> None:
    """Name the fonts for *chosen* behind the interface's own, so Latin text
    and figures keep their look and only the rest is drawn with these."""
    from raptor.gui.resources.design_tokens import TYPE
    # Behind the last family only: a substitute is tried before the family
    # listed next, so one behind the first would draw the Latin text too.
    families = {app.font().family(), str(TYPE["family"]).split(",")[-1].strip()}
    ours = {name for names in _FONTS.values() for name in names}
    for family in filter(None, families):
        others = [n for n in QFont.substitutes(family) if n not in ours]
        wanted = list(_FONTS.get(chosen, ()))
        # "sans-serif" is no installed family, so its first substitute draws
        # everything: that has to be the font it stood for until now.
        real = _RESOLVED.setdefault(family, QFontInfo(QFont(family)).family())
        others = [n for n in others if n != real]
        if wanted and real != family:
            others.insert(0, real)
        if others + wanted != QFont.substitutes(family):
            QFont.removeSubstitutions(family)
            QFont.insertSubstitutions(family, others + wanted)


def install(app: QApplication | None = None,  # noqa: C901, PLR0912
            locale: str | None = None) -> str:
    """Install the catalogue for *locale* (or the user's preference).

    A catalogue is looked up by full locale (`pt_BR`) and then by language
    (`pt`). A bare Portuguese locale falls back to Brazilian Portuguese, and
    a bare Chinese one to Simplified Chinese. English, or a missing
    catalogue, removes the translator.
    """
    global _TRANSLATOR, _QT_TRANSLATOR, _CURRENT, _EVER_TRANSLATED
    app = app or cast("QApplication | None", QApplication.instance())
    if app is None:
        return "en"
    wanted = (locale or _requested()).replace("-", "_")
    chosen = "en"
    path: Path | None = None
    for code in _catalogue_candidates(wanted):
        candidate = _catalogue(code)
        if candidate.is_file():
            chosen, path = code, candidate
            break
    if _TRANSLATOR is not None:
        app.removeTranslator(_TRANSLATOR)
        _TRANSLATOR = None
    if _QT_TRANSLATOR is not None:
        app.removeTranslator(_QT_TRANSLATOR)
        _QT_TRANSLATOR = None
    loaded = False
    if path is not None:
        translator = QTranslator(app)
        if translator.load(str(path)):
            app.installTranslator(translator)
            _TRANSLATOR = translator
            loaded = True
    if chosen != "en":
        # Qt's own buttons and file dialogs (qtbase_pt_BR.qm). Try the exact
        # code, then its language (`pt` ships as `pt_BR`/`pt_PT`).
        for code in _catalogue_candidates(chosen):
            qtbase = next((p for p in _qtbase_paths(code) if p.is_file()),
                          None)
            if qtbase is not None:
                translator = QTranslator(app)
                if translator.load(str(qtbase)):
                    app.installTranslator(translator)
                    _QT_TRANSLATOR = translator
                break
    if not loaded and chosen != "en":
        # A requested catalogue that cannot be read must not leave the
        # application claiming it is translated.
        chosen = "en"
    _CURRENT = chosen
    _EVER_TRANSLATED = _EVER_TRANSLATED or chosen != "en"
    _TRANSLATED_WINDOWS.clear()
    _lookup.cache_clear()
    _prefer_fonts(app, chosen)
    if chosen != "en":
        _hook_setters()
    app.setProperty("raptorLocale", chosen)
    _install_focus_hook(app)
    return chosen


def _install_focus_hook(app: QApplication) -> None:
    """Translate a window the first time one of its widgets takes focus.

    Dialogs and docks that are built lazily (the File view, a run result,
    a modal built outside `exec_dialog`) are covered without an
    application-wide event filter -- the filter that used to be here
    received QtWebEngine's internal objects and segfaulted (#142). A focus
    signal carries an already-wrapped QWidget and is safe.
    """
    if getattr(app, "_raptor_focus_hook", False):
        return
    app._raptor_focus_hook = True  # type: ignore[attr-defined]

    def on_focus_changed(_old, new) -> None:
        if new is None or _TRANSLATING:
            return
        window = new.window() if isinstance(new, QWidget) else None
        if window is not None and window not in _TRANSLATED_WINDOWS:
            translate_widgets(window)

    app.focusChanged.connect(on_focus_changed)


# ---------------------------------------------------------------------------
# Text built at run time
# ---------------------------------------------------------------------------

#: Sentences the GUI assembles from model data ("Block: Pump  (ID 3)").  A
#: catalogue holds one entry per template, with ``%1``, ``%2`` .. for the
#: pieces; the value is the pieces that are themselves UI text (translated
#: in turn, e.g. an annotation's kind) as opposed to model data, which is
#: left exactly as written -- a block called "Mean" is a name, not a word.
#: A piece listed as 1 must translate or the template is skipped (so a
#: label that merely starts with "Failure" is left alone); -1 is a unit,
#: translated when known and kept otherwise; 100 is a number, or the template
#: is skipped ("Phase 2" is the app's words, "Phase Alpha" is somebody's).
#: A widget that shows model data is marked `raptor_i18n_data` and its text
#: is never read as a template at all.
TEMPLATES: dict[str, tuple[int, ...]] = {
    "Block: %1  (ID %2)": (),
    "Node: %1  (ID %2)": (),
    "Hierarchy: %1  (ID %2)": (),
    "Event: %1  (ID %2)": (),
    "Annotation: %1  (ID %2)": (1,),
    "Block %1 \u2014 not found": (),
    "Node %1 \u2014 not found": (),
    "Select a block, node, event or hierarchy on the canvas to see and edit "
    "its properties.\n\nThis model: %1 blocks \u00b7 %2 nodes \u00b7 %3 events "
    "\u00b7 %4 hierarchies": (),
    "Select a block, node, event or hierarchy on the canvas to see and edit "
    "its properties.\n\nThis model: %1 blocks \u00b7 %2 nodes \u00b7 %3 events "
    "\u00b7 %4 hierarchies \u00b7 time in %5": (-5,),
    # A distribution's parameter, named for what it describes: "Failure Mean".
    "Failure %1": (1,),
    "Repair %1": (1,),
    "Pre-LDT %1": (1,),
    "Post-LDT %1": (1,),
    "PM %1": (1,),
    "Use a saved expression or formula for %1": (1,),
    "Unknown (%1)": (),
    "Unknown distribution code #%1 \u2014 pick one to fix it": (),
    "Phase %1": (100,),
    " of %1": (100,),
    "Flow generated = %1": (),
    "Random number stream. System A..J are shared streams; independent "
    "streams draw from seeds 1..%1.": (),
    "System stream %1": (),
    "Stream %1 antithetic": (),
    "Stream %1": (),
    "%1 block - %2": (),
    "Dependency percentages must sum to 100 (got %1)": (),
    # The title bar's buttons name their dock ("Hide Inspector"); the
    # dock is the translated piece, so a window title that the code reads
    # back already translated is never mistaken for English.
    "Hide %1": (201,),
    "Restore the default (%1)": (201,),
    "Float %1 in its own window": (201,),
    "Redock %1. Closing its window does the same.": (201,),
    "Return %1 to the dock": (201,),
    "Show %1 full screen in its own window": (201,),
    "Put %1 back in the main window": (201,),
    # The status bar after a model opens.
    "Loaded: %1 \u2014 %2 blocks, %3 nodes, %4 events, %5 links": (),
    # The cores the Run panel and the status bar report.
    "%1/%2 cores": (),
    "%1/%2 cores (Animate)": (),
    "%1 cores": (100,),
    "%1 core": (100,),
    "Full speed \u2014 %1 of %2 cores": (),
    "Full speed \u2014 %1 of %2 core": (),
    "%1. Change it in the Run panel.": (1,),
    "More options: %1": (),
    "No %1 in this model.": (1,),
    "Show %1 ignored": (100,),
    "Hide %1 ignored": (100,),
    "A full-speed run splits its trials across this many cores (this "
    "machine has %1). Sweep and Compare use them too. Any number from 2 up "
    "gives the same results; one core gives a different random sequence: "
    "statistically the same answer but not bit-identical.": (),
    # Messages for an entry the Inspector refused.  The field is named by
    # its (translated) label; a column name or an engine message stays as
    # written.
    "%1 must be greater than 0": (1,),
    "%1 must be between 0 and 999,999,999": (),
    "%1. Not applied until the other fields make it valid.": (),
    "write %1/%2 for an even share, or a number": (),
    "%1 takes %2 or %3/%4; %5 belongs to the other column": (),
    "enter a flow (0 or more), %1, or %2/%3": (),
    # the Inspector's Nominal Flow and Max Flow tooltips (#646)
    "MaxFlow: this link's Max Flow. MaxFlow/%1: this link's Max Flow "
    "divided by the node's %2 incoming paths (rounded up). Or a whole "
    "number: a fixed flow, at most the Max Flow.": (),
    "FullFlow: all of the flow generated at Start (Project Settings). "
    "FullFlow/%1: an even share of it across this node's %2 incoming paths. "
    "Or a whole number: a fixed flow.": (),
    # The undo stack writes these itself, from a command's own name.
    "Undo %1": (201,),
    "Redo %1": (201,),
    # The recordings' size (raptor.core.storage_estimate).
    "About %1 on disk": (),
    "At least %1 on disk": (),
    "%1: about %2 (about %3 failures a run)": (201,),
    "%1: no figure (depends on how long each run lasts)": (201,),
    # The downtime caption (raptor.api.insight.drivers.caption).
    "%1 element causes %2 of system downtime: %3.": (),
    "%1 elements cause %2 of system downtime: %3.": (),
    "%1 element causes %2 of mission-phase downtime: %3.": (),
    "%1 elements cause %2 of mission-phase downtime: %3.": (),
    "%1 element causes %2 of non-mission-phase downtime: %3.": (),
    "%1 elements cause %2 of non-mission-phase downtime: %3.": (),
    "All of %1's downtime is %2.": (202,),
    "%1's outages are mostly %2 (%3 of its own downtime).": (202,),
    "All of %1's downtime is %2": (202,),
    "all %1": (1,),
    "%1 of %2 runs (%3) met the target": (),
    "Each dot is 1 run in %1; filled dots met the target.": (),
    "swing %1": (),
    "missed by %1": (201,),
    "%1 points": (100,),
    "%1 points = %2 h a year": (100,),
    "Its outages: %1": (),
    "%1 step after the model as loaded": (),
    "%1 steps after the model as loaded": (),
    "%1 step after the oldest kept state": (),
    "%1 steps after the oldest kept state": (),
    "%1 source, path via: %2": (),
    "%1 sources, path via: %2": (),
    "seed %1 (%2); choose Seed \u25b8 Number %3 to repeat this run": (),
    "Random streams: sequential, as Raptor 7 draws them (repeat with %1, MCP "
    "workers=%2, or Cores %3 in the GUI).": (),
    "Random streams: parallel (any 2 or more cores give these numbers; repeat "
    "with %1, MCP workers=%2, or Cores %3 in the GUI).": (),
    # A disabled command's tool tip ends with why (raptor.gui.commands).
    "Unavailable: %1": (1,),
    # A measure's tool tip, line by line (raptor.api.insight.measures).
    "Answers: %1": (201,),
    "Formula: %1": (201,),
    "Clock: %1": (201,),
    "Counts: %1.": (201,),
    "Leaves out: %1.": (201,),
    "Other tools: %1.": (201,),
    "%1 calls it %2": (202,),
    "Use it when: %1": (201,),
    "Beware: %1": (201,),
    "Related: %1.": (),
    # The results and analysis windows name the model after a dash.
    "Results \u2014 %1": (),
}

TEMPLATES.update(chart_strings.TEMPLATES)
TEMPLATES.update(chart_strings.SCOPED_TEMPLATES)
#: "3 runs", "1 suggestion": a count and what it counts, written into the
#: sentences above. Both forms are spelt out for the translator.
COUNTED: tuple[str, ...] = (
    "run", "trial", "block", "element", "change", "comment", "annotation",
    "formula", "rate", "expression", "resource", "spare", "system failure", "problem",
    "warning", "suggestion", "note", "step", "event",
    "component failure", "failed block", "induced failure", "failed event",
    "down node", "degraded node", "down subsystem", "degraded subsystem",
)
for _word in COUNTED:
    TEMPLATES[f"%1 {_word}"] = (100,)
    TEMPLATES[f"%1 {_word}s"] = (100,)
TEMPLATES["%1 lost"] = (100,)
TEMPLATES["%1 of %2"] = (100,)
#: the Charts page's reasons that carry a figure
TEMPLATES["The year charts need a model that counts time; this model counts "
          "%1."] = (-1,)
TEMPLATES["The cost per year needs a model that counts time; this model "
          "counts %1."] = (-1,)
TEMPLATES["Needs a run at least one whole year long (%1 %2); this run is "
          "%3 %4."] = (-2, -4)
TEMPLATES["Needs a run at least one whole year long (%1 %2)."] = (-2,)
#: The early-stop note is one paragraph of up to three sentences.
_MISSED = "Note: all %1 trials ran before %2."
TEMPLATES[_MISSED + " It reached \u00b1 %3 %."] = ()
TEMPLATES[_MISSED + " It reached \u00b1 %3 %. The target needs about %4 trials."] = ()
TEMPLATES["%1 was within \u00b1 %2 % at %3 % confidence"] = (201,)

#: The laws a block carries; the Inspector labels their fields with these.
LAW_USES: tuple[str, ...] = ("Failure", "Repair", "Pre-LDT", "Post-LDT", "PM")

#: Time-unit words a model may carry (and the forms built from them).
UNIT_WORDS: tuple[str, ...] = (
    "seconds", "minutes", "hours", "kilo-hrs", "mega-hrs", "giga-hrs",
    "tera-hrs", "days", "months", "years", "cycles", "units", "miles",
    "kilometers", "PPM", "PPB", "pool-managed",
)


def run_panel_sources() -> list[str]:
    """The Run panel's words that live in `raptor.core` / `raptor.api`.

    The check boxes under *Recording* take their labels and hints from
    ``run_experiment.RECORDING_FIELDS``, and every note beside an option is
    written from ``run_needs.FEEDS``; the catalogue scan reads only
    ``raptor/gui``, so none of it was ever extracted (and the generator
    still reported the catalogue complete).  Each sentence is spelt out
    here, in full, so a translator sees exactly what the panel shows.
    """
    from raptor.api import run_needs
    out: list[str] = ["events", "nodes", "phases", "preventive maintenance",
                      "resources", "spare pools", "sparing", "triggers",
                      "Whole model", "1 core (Animate)",
                      "IEC 61078 Annex D importance factors, estimated by "
                      "re-simulation.",
                      "Statistics gathering starts here, so start-up "
                      "transients are excluded from the reported numbers.",
                      run_needs.STATS_START_TOOLTIP,
                      # the recordings' size note (raptor.core.storage_estimate)
                      "No recordings ticked: nothing extra is written.",
                      "Size on disk depends on how long each run lasts (the "
                      "run does not stop at a fixed time).",
                      "Lengthen a sample interval or untick a recording to "
                      "reduce it.",
                      "Animate \u2014 1 core, every event shown"]
    for _key, label, hint in run_needs.RECORDING_FIELDS:
        out += [label, hint]
    notes: list[str] = []
    for what in run_needs.FEEDS.values():
        notes += [f"For {what}.", f"Off: {what[0].lower() + what[1:]} will be empty."]
    out += notes
    for key, (_analysis, word) in run_needs.RECORDING_REQUIRES.items():
        label = next(lbl for k, lbl, _h in run_needs.RECORDING_FIELDS if k == key)
        out += [f"{label} (needs {word})", f"needs {word}"]
        feeds = run_needs.FEEDS[key]
        out += [f"Needs the {word} analysis, under Results to calculate. {note}"
                for note in (f"For {feeds}.",
                             f"Off: {feeds[0].lower() + feeds[1:]} will be empty.")]
    return out


#: Words and sentences written outside ``raptor/gui`` that no scan reaches.
OUTSIDE_WORDS: tuple[str, ...] = (
    # the progress window of Print and Export PDF (`report_job.step`)
    "Reading the results", "Drawing the charts", "Drawing the diagrams",
    "Reading the model", "Writing the PDF", "Printing the pages",
    "The event log figure is rough: it assumes every block runs all the time.",
    "Recordings are written to disk as the run goes, not held in memory.",
    "weeks", "k paths", "Spare Pool", "Weak Link analysis", "Cost analysis",
    "Capacity analysis", "Blocks table", "Nodes table", "Events table",
    "hands-on repair", "waiting for a spare", "waiting for a crew",
    "time still down when the run ended",
    "met", "every run met the target", "no run met the target",
    "low", "high",                     # a tornado bar's ends
    "cut", "linked", "k by\nphase",    # a node's badge, an element out of service
    "Per-phase: {phases}",
    "Advice", "Error", "Info",         # the Advisor's severities
    # how to repeat a run (raptor.core.run_experiment, raptor.api.run)
    "Raptor 7 seed table, fixed; re-running the same file replays the same "
    "draws",
)


def dynamic_sources() -> list[str]:
    """Every catalogue source that no literal in the code spells out.

    The templates above, plus the distribution vocabulary kept in the
    engine package (the catalogue scan only reads ``raptor/gui``).  Used
    by ``tools/gen_locale_catalogue.py``.
    """
    from raptor.core.distro_rules import DISTRO_NAMES, DISTRO_PARAM_LABELS
    out = list(TEMPLATES)
    out += chart_strings.SOURCES
    out += chart_strings.CAPTIONS
    out += chart_strings.SCOPED_SOURCES
    out += chart_strings.SCOPED_CAPTIONS
    from raptor.gui.ui import chart_descriptions, phase_scope_text
    out += chart_descriptions.texts()
    out += phase_scope_text.texts()
    out += UNIT_WORDS
    out += ["per %1", *OUTSIDE_WORDS]
    # what a report can hold, in Print, Export PDF and Export Tables
    from raptor.api.report_plan import SECTIONS, USE_CASES
    from raptor.api.model_record import TABLE_TITLES
    out += [text for s in SECTIONS for text in (s.title, s.holds)]
    out += [text for c in USE_CASES for text in (c.title, c.purpose)]
    out += TABLE_TITLES
    from raptor.api.insight.measures import MEASURES
    for m in MEASURES:
        out += [m.name, m.long, m.answers, m.formula, m.clock, *m.counts,
                *m.excludes, *m.also_called.values(), m.use_when, m.beware]
    from raptor.api.insight import palette
    out += palette.gui_texts()
    from raptor.api.insight.attribution import CAUSE_LABELS
    out += [word for label in CAUSE_LABELS.values() if label
            for word in (label, label.lower())]
    out += [name for name in DISTRO_NAMES.values()]
    out += sorted({lab for labs in DISTRO_PARAM_LABELS.values()
                   for lab in labs if lab})
    out += ["Rate", "Mu", "Sigma", "None (unrepairable)"]
    out += run_panel_sources()
    # Titles and labels kept in the API package, or shown only in part.
    out += ["System Settings", "Blocks (file columns)", "saved"]
    # The Start page's tips and the example cards' one-line ideas are
    # data, not widget literals: the scan cannot see them, so a language
    # would leave the most-read page half English.
    from raptor.gui.tips import TIPS
    out += [tip.text for tip in TIPS]
    from raptor.gui.examples import EXAMPLES, TUTORIALS
    out += [example.idea for example in (*EXAMPLES, *TUTORIALS)]
    # Reliability's qualifier comes from the API, but it is the caption
    # under a Results card, not model data.
    from raptor.api.insight.charts import (
        MISSION_RELIABILITY_QUALIFIER, RELIABILITY_QUALIFIER)
    out += [RELIABILITY_QUALIFIER, MISSION_RELIABILITY_QUALIFIER]
    # and so are why it has none for the non-mission phases, and the Phases
    # control's own words.
    from raptor.api import phase_scope
    out += [phase_scope.RELIABILITY_REASON, *phase_scope.LABELS.values()]
    # The five laws a block carries, named in the sentences built around
    # them ("Enter data... (Failure)").  Spelt out, not composed: each
    # reads differently in other languages.
    for use in LAW_USES:
        out += [f"{use} params:", f"Enter data\u2026 ({use})"]
    # An annotation's colour rows: what each one is called.
    for part in ("Line", "Border", "Fill", "Text"):
        low = part.lower()
        out += [f"{part} colour", f"Pick a {low} colour",
                f"Draw no {low} at all (stores null)"]
    out += ["Line width:", "Border width:"]
    # An arrow's two ends.
    for end in ("from", "to"):
        out += [f"Click, then click an element or annotation to attach the "
                f"arrow's {end} end to it (Esc cancels)",
                f"Detach the {end} end: it stays where it is and no longer "
                f"follows anything"]
    return [text for text in dict.fromkeys(out) if text]


@lru_cache(maxsize=1)
def _extracted_templates() -> dict[str, tuple[int, ...]]:
    """The f-strings `tools/locale_extract.py` found in the source.

    A missing or damaged file only loses those sentences: they stay English.
    """
    try:
        data = json.loads((_LOCALE_DIR / "templates.json").read_text(
            encoding="utf-8"))
        return {str(k): tuple(int(i) for i in v) for k, v in data.items()}
    except (OSError, ValueError, TypeError, AttributeError):
        return {}


@lru_cache(maxsize=1)
def _template_patterns() -> tuple[
        tuple[re.Pattern[str], str, tuple[int, ...], str], ...]:
    """`(regex, template, translated pieces, longest literal)`.

    Most literal text first, so the most specific sentence wins. The longest
    literal is a cheap test that rules a pattern out before its regex runs.
    """
    built = []
    for template, translated in {**_extracted_templates(),
                                 **TEMPLATES}.items():
        pieces = re.split(r"(%\d)", template)
        # "Param%1" numbers something; it is not the start of "Parameter".
        glued = re.fullmatch(r"[A-Za-z]+%1", template) is not None
        body = "".join(("(\\d+)" if glued else "(.+?)")
                       if re.fullmatch(r"%\d", piece)
                       else re.escape(piece) for piece in pieces)
        literal = sum(len(p) for p in pieces if not re.fullmatch(r"%\d", p))
        longest = max((p for p in pieces if not re.fullmatch(r"%\d", p)),
                      key=len, default="")
        built.append((literal, re.compile(f"^{body}$", re.DOTALL), template,
                      translated, longest))
    built.sort(key=lambda item: -item[0])
    return tuple((rx, tpl, tr_, key) for _n, rx, tpl, tr_, key in built)


_UNIT_SUFFIX = re.compile(r"^(?P<stem>.+?) \((?P<unit>.+)\)(?P<tail>:?)$",
                          re.DOTALL)


def _is_number(text: str) -> bool:
    try:
        float(text.replace(",", ""))
    except ValueError:
        return False
    return True


def _unit(context: str, unit: str) -> str:
    """A unit as written in a label: ``hours``, ``per hours``, ``ln(hours)``."""
    if unit.startswith(" "):              # " hours", glued to a figure
        return " " + _unit(context, unit[1:]) if unit[1:] else unit
    got = QCoreApplication.translate(context, unit)
    if got != unit:
        return got
    if unit.startswith("per "):
        return _fill(QCoreApplication.translate(context, "per %1"),
                     [_unit(context, unit[4:])])
    if unit.startswith("ln(") and unit.endswith(")"):
        return f"ln({_unit(context, unit[3:-1])})"
    return unit


def cjk() -> bool:
    """Whether the current language is written with full-width punctuation."""
    return _CURRENT in ("ja", "zh_CN")


def full_stop() -> str:
    """What ends a sentence in the current language."""
    return "\u3002" if cjk() else "."


def stop_for(text: str) -> str:
    """The full stop *text* needs: "" when it ends a sentence already, and
    otherwise the one of the script it is written in. A text the catalogue
    does not hold stays English in every language."""
    if not text or text[-1] in ".?!\u2026\u3002\uff01\uff1f":
        return ""
    return "\u3002" if re.search("[\u3040-\u30ff\u4e00-\u9fff]", text) else "."


def sentence_gap() -> str:
    """What stands between two sentences in the current language."""
    return "" if cjk() else " "


def _colon() -> str:
    return "\uff1a" if cjk() else ":"


def _words(context: str, piece: str) -> str:
    """A word or phrase, or a comma list of them, translated where known."""
    got = _lookup(context, piece, _CURRENT)
    if got != piece or ", " not in piece:
        return got
    tail = full_stop() if piece.endswith(".") else ""
    comma = "\u3001" if _CURRENT in ("ja", "zh_CN") else ", "
    return comma.join(_lookup(context, word, _CURRENT) for word in
                     piece.removesuffix(".").split(", ")) + tail


def _from_template(  # noqa: C901, PLR0912 - one rule per kind of piece
        context: str, source: str) -> str | None:
    """*source* read as one of the :data:`TEMPLATES`, or None."""
    for rx, template, translated, longest in _template_patterns():
        if longest not in source:
            continue
        match = rx.match(source)
        if match is None:
            continue
        form = QCoreApplication.translate(context, template)
        if form == template:
            continue                  # not translated: a looser one may be
        pieces = list(match.groups())
        complete = True
        for index in translated:
            if index >= 200:
                # 201 = piece 1, translated when the catalogue knows it and
                # kept as written otherwise (a dock named "Advisor" is
                # "Advisor" in Portuguese too, which is not a miss).
                at = index - 201
                if at < len(pieces):
                    pieces[at] = _words(context, pieces[at])
                continue
            if index == 100:
                if not _is_number(pieces[0]):
                    complete = False
                continue
            at = abs(index) - 1
            if at >= len(pieces):
                continue
            if index < 0:
                pieces[at] = _unit(context, pieces[at])
                continue
            got = _lookup(context, pieces[at], _CURRENT)
            complete = complete and (got != pieces[at]
                                     or _known(context, got))
            pieces[at] = got
        if not complete:
            continue
        # A value that is itself a catalogued phrase ("Unavailable: %1" with
        # its reason) reads in the same language; one word is left alone,
        # because a block may well be called "Standby".
        coded = {abs(i) - 1 if abs(i) < 100 else i - 201 for i in translated}
        for at, piece in enumerate(pieces):
            if at in coded:
                continue
            if len(piece) > 5 and " " in piece.strip():
                pieces[at] = _lookup(context, piece, _CURRENT)
            elif piece in UNIT_WORDS:
                pieces[at] = _unit(context, piece)
        return _fill(form, pieces)
    return None


def translate_template(source: str) -> str | None:
    """*source* read as one of the :data:`TEMPLATES` and translated, or None."""
    return _from_template(WIDGET_CONTEXT, source) if _CURRENT != "en" else None


def translate_unit(unit: str) -> str:
    """A unit word (``hours``, ``per hours``) in the GUI language."""
    return _unit(WIDGET_CONTEXT, unit) if _CURRENT != "en" else unit


def _fill(form: str, pieces: list[str]) -> str:
    """*form* with ``%1``, ``%2`` .. replaced by *pieces*."""
    def piece(match: re.Match[str]) -> str:
        at = int(match.group(1)) - 1
        return pieces[at] if at < len(pieces) else match.group(0)
    return re.sub(r"%(\d)", piece, form)


@lru_cache(maxsize=8192)
def _lookup(context: str, source: str, locale: str) -> str:  # noqa: C901
    """The translation of *source* (the English), or *source* itself.

    Order: an exact catalogue entry; the label without its colon; a label
    with a unit in brackets -- ``Failure Mean (hours):`` -- whose stem is
    translated and whose unit follows it; a template whose pieces are
    filled in from the text.  *locale* is only part of the cache key.
    """
    del locale
    got = QCoreApplication.translate(context, source)
    if got != source or context != WIDGET_CONTEXT:
        return got
    # A trailing colon belongs to the label, not to what it names.
    if source.endswith(":") and len(source) > 1:
        head = _lookup(context, source[:-1], _CURRENT)
        if head != source[:-1]:
            return head + _colon()
    elif not source.endswith((":", ".", "!", "?", "\u2026")):
        # ... and a screen reader's name is the label without it.
        head = QCoreApplication.translate(context, source + ":")
        if head != source + ":":
            return head.rstrip(":\uff1a ")
    # Lines and sentences that each have an entry win over one loose template
    # whose last value would swallow the rest of the text.
    parts = _from_sentences(context, source)
    if parts != source:
        return parts
    if source.endswith(".") and not source.endswith("..") and len(source) > 1:
        # "open a model first." is the reason with the full stop it is given.
        head = QCoreApplication.translate(context, source[:-1])
        if head != source[:-1]:
            return head + full_stop()
    match = _UNIT_SUFFIX.match(source)
    if match is not None and _bracket_template(source):
        match = None                # the brackets belong to a whole sentence
    if match is not None:
        stem, unit, tail = match["stem"], match["unit"], match["tail"]
        head = _lookup(context, stem, _CURRENT)
        if head != stem or _is_number(stem):
            inner = _unit(context, unit)
            if cjk() and head != stem:
                return f"{head}\uff08{inner}\uff09{_colon() if tail else ''}"
            return f"{head} ({inner}){tail}"
    filled = _from_template(context, source)
    return source if filled is None else filled


_OWN_BRACKETS = re.compile(r" \([^()]*%\d")


def _known(context: str, text: str) -> bool:
    """Whether the catalogue holds *text*, even spelt the same ("Rate")."""
    return _TRANSLATOR is not None and bool(
        _TRANSLATOR.translate(context, text))


def _bracket_template(source: str) -> bool:
    """Whether *source* reads as a template that spells its own brackets
    (``Restore the default (%1)``), not as a label with a unit after it."""
    return any(_OWN_BRACKETS.search(template) and longest in source and rx.match(source)
               for rx, template, _codes, longest in _template_patterns())


_LINE_BREAK = re.compile(r"(\n+)")
_SENTENCE_BREAK = re.compile(r"((?<=[.!?]) )")


def _from_sentences(context: str, source: str) -> str:
    """A tooltip assembled from catalogued sentences, line by line.

    The Run panel writes a note from one table and a hint from another and
    joins them (``"Off: ... will be empty. Adds one batch ..."``); no one
    entry spells the whole.  Every sentence or line must have its own entry,
    or the text is left as written: half a tooltip in each language is worse
    than none.
    """
    parts = _LINE_BREAK.split(source)
    if len(parts) < 3:
        parts = _SENTENCE_BREAK.split(source)
    if len(parts) < 3:
        return source
    out: list[str] = []
    found = False
    for index, part in enumerate(parts):
        if index % 2 or not any(ch.isalpha() for ch in part):
            out.append(part)
            continue
        got = _lookup(context, part, _CURRENT)
        if got == part and (" " in part.strip() or part.endswith(".")) \
                and not _known(context, part):
            return source
        found = found or got != part
        out.append(got)            # one word alone is a name or an acronym
    text = "".join(out)
    if _CURRENT in ("ja", "zh_CN"):       # no space after a full-width stop
        text = re.sub(r"(?<=[\u3002\uff01\uff1f]) ", "", text)
    return text if found else source


def translate_source(source: str, context: str = WIDGET_CONTEXT) -> str:
    """Translate widget text, including text built at run time."""
    if not source or _CURRENT == "en":
        return source
    return _lookup(context, source, _CURRENT)


def tr(text: str, context: str = "General") -> str:
    """Translate one source string; returns it unchanged without a catalogue.

    A missing entry in *context* falls back to the shared widget context,
    so a string wrapped by hand still finds the catalogue entry the source
    scan produced.
    """
    if not text:
        return text
    translated = QCoreApplication.translate(context, text)
    if translated == text and context != WIDGET_CONTEXT:
        translated = QCoreApplication.translate(WIDGET_CONTEXT, text)
    if translated == text and _CURRENT != "en":
        translated = _lookup(WIDGET_CONTEXT, text, _CURRENT)
    return translated


def qt_plural(context: str, singular: str, plural: str, n: int) -> str:
    # Qt chooses the numerus form from `n`; `plural` is documentation for
    # the caller. The TS entry uses <numerusform> children.
    del plural
    return QCoreApplication.translate(context, singular, None, n)


# ---------------------------------------------------------------------------
# Widget-tree translation
# ---------------------------------------------------------------------------


def _originals(obj) -> dict[str, str]:
    """The English source of each translated property of *obj*."""
    store = getattr(obj, "_raptor_i18n_originals", None)
    if store is None:
        store = {}
        obj._raptor_i18n_originals = store  # noqa: SLF001
    return store


def _written(obj) -> dict[str, str]:
    """The text this module last put on each property of *obj*."""
    store = getattr(obj, "_raptor_i18n_written", None)
    if store is None:
        store = {}
        obj._raptor_i18n_written = store  # noqa: SLF001
    return store


def _hook_setters() -> None:
    """Translate text a widget is given *after* its window was translated.

    :func:`translate_widgets` walks a window once. A label the program fills
    in later ("Insert 3 blocks", "No recent files yet") used to stay English
    until something walked the window again, which for most of them was never.
    Qt has no signal for "text changed", so the setters themselves look the
    text up. Installed only when a catalogue is loaded: an English session
    keeps Qt's own methods. A class that overrides a setter (an eliding
    label) reaches this one through ``super()``.
    """
    global _HOOKED
    if _HOOKED:
        return
    _HOOKED = True

    def hook(cls: Any, name: str, key: str) -> None:
        original = getattr(cls, name)

        def setter(self: Any, text: Any, *args: Any) -> Any:
            if (_CURRENT == "en" or _TRANSLATING or not text
                    or not isinstance(text, str)
                    or self.property("raptor_ignore_i18n")
                    or (key == "text" and self.property("raptor_i18n_data"))):
                return original(self, text, *args)
            target = _lookup(WIDGET_CONTEXT, text, _CURRENT)
            _originals(self)[key] = text
            _written(self)[key] = target
            return original(self, target, *args)

        setter.__name__ = name
        setter.__doc__ = original.__doc__
        setattr(cls, name, setter)

    for texted in (QLabel, QAbstractButton, QAction):
        hook(texted, "setText", "text")
    for tipped in (QWidget, QAction):
        hook(tipped, "setToolTip", "toolTip")
    hook(QWidget, "setWindowTitle", "windowTitle")
    hook(QWidget, "setAccessibleName", "accessibleName")
    hook(QWidget, "setAccessibleDescription", "accessibleDescription")


_HOOKED = False

#: One entry per text this pass rewrote; `translate_widgets` relays the
#: window out when it is not empty.
_CHANGES: list[int] = []


def _relayout(root: QWidget) -> None:
    """Lay *root* out again now, for the text that was just replaced.

    A translated label is usually longer than its English source. Qt only
    queues the relayout (a posted LayoutRequest), so until the event loop
    next runs the buttons still have their English widths and a grab or
    size query taken straight after a translation shows them clipped.

    Only the translated subtree and the chain of layouts above it are
    redone: the Inspector translates its rebuilt page on every selection,
    and relaying out the whole main window there cost every click.
    """
    if not root.isVisible():
        return
    # Innermost first: a panel with its own layout (a button row inside a
    # dialog) must settle before the layout that holds the panel asks it
    # how big it is; then each ancestor, up to the window.
    chain: list[QWidget] = [*reversed(root.findChildren(QWidget)), root]
    parent = root.parentWidget()
    while parent is not None:
        chain.append(parent)
        if parent.isWindow():
            break
        parent = parent.parentWidget()
    for widget in chain:
        layout = widget.layout()
        if layout is not None:
            layout.invalidate()
            layout.activate()


def _translate_property(obj, key: str, get, set_, *, context: str) -> None:
    """Translate one text property, remembering the source for a rerun."""
    try:
        current = get()
    except (RuntimeError, AttributeError):
        return
    if not isinstance(current, str) or not current:
        return
    originals = _originals(obj)
    written = _written(obj)
    source = originals.get(key)
    if source is None or (key in written and current != written[key]):
        # First sight of this property, or the code replaced the text
        # since (a floated dock names its model, a label counts runs):
        # the new text is the English source, not a translation to undo.
        source = current
        originals[key] = current
    target = (_lookup(context, source, _CURRENT)
              if _CURRENT != "en" else source)
    if target and target != current:
        try:
            set_(target)
        except (RuntimeError, AttributeError):
            return
        current = target
        _CHANGES.append(1)
    written[key] = current


def _translate_headers(view: QAbstractItemView) -> None:  # noqa: C901
    """Translate a table's or tree's header labels, in place.

    Headers are model data, not widget text, so the widget pass above never
    saw them. They are tracked on the model (one entry per section) because
    that is where the text lives and where a rebuilt model starts again.
    """
    model = view.model()
    if model is None:
        return
    # On the view, not the model: a QTableWidget hands back a fresh Python
    # wrapper for its model on every call, so attributes set there are lost
    # and the English source could never be restored.
    originals = _originals(view)
    written = _written(view)
    try:
        try:
            count = int(model.columnCount())
        except TypeError:
            # A model subclass whose override takes a parent index.
            count = int(model.columnCount(QModelIndex()))
    except (TypeError, RuntimeError):
        return
    # Horizontal only: a vertical header is a row label here (a block's
    # name, a sheet row), i.e. data, and translating it would corrupt the
    # value the page reads back.
    for section in range(count):
        try:
            text = model.headerData(section, Qt.Orientation.Horizontal)
        except (RuntimeError, AttributeError):
            return
        if not isinstance(text, str) or not text:
            continue
        key = f"col:{section}"
        source = originals.get(key)
        if source is None or (key in written and text != written[key]):
            source = text
            originals[key] = text
        target = (_lookup(WIDGET_CONTEXT, source, _CURRENT)
                  if _CURRENT != "en" else source)
        if target and target != text:
            model.setHeaderData(section, Qt.Orientation.Horizontal, target)
            text = target
        written[key] = text


def _translate_combo(box: QComboBox, only: Iterable[int] | None = None) -> None:
    """Translate combo entries, keeping their (programmatic) item data.

    *only* limits it to those entries (a combo of model names whose first
    entry is chrome).
    """
    originals = _originals(box)
    blocked = box.blockSignals(True)
    try:
        _translate_combo_items(box, originals, only)
    finally:
        box.blockSignals(blocked)


def _translate_indexed(obj, key: str, current: str, set_) -> None:
    """Translate one indexed entry (a combo item, a tab title).

    The entry is tracked like a widget property: when the code has
    replaced its text since this module last wrote it (a combo refilled
    for a new model, the Details tabs rebuilt for a new result set), the
    new text is the English source. Keying the source by position alone
    put the FIRST text ever seen back on whatever now sits at that index.
    """
    originals = _originals(obj)
    written = _written(obj)
    source = originals.get(key)
    if source is None or (key in written and current != written[key]):
        source = current
        originals[key] = current
    target = (_lookup(WIDGET_CONTEXT, source, _CURRENT)
              if _CURRENT != "en" else source)
    if target and target != current:
        set_(target)
        current = target
    written[key] = current


def _translate_combo_items(box: QComboBox, originals: dict,
                          only: Iterable[int] | None = None) -> None:
    del originals
    for index in (range(box.count()) if only is None else only):
        if not 0 <= index < box.count():
            continue
        _translate_indexed(box, f"item:{index}", box.itemText(index),
                           lambda text, i=index: box.setItemText(i, text))


def source_text(obj, key: str, current: str) -> str:
    """The English text behind *current* on an indexed entry (a tab title).

    *current* is what the widget shows now: what this module wrote there
    is a translation of the source, anything else is a new source.
    """
    written = _written(obj)
    if key in written and current == written[key]:
        return _originals(obj).get(key, current)
    return current


def needs_pass() -> bool:
    """Whether :func:`translate_widgets` can change anything right now."""
    return _CURRENT != "en" or _EVER_TRANSLATED


def translate_tab_strip(tabs: QTabWidget) -> None:
    """Translate just a tab widget's titles and tool tips, not its pages."""
    if needs_pass():
        _translate_tabs(tabs)


def _translate_tabs(tabs: QTabWidget) -> None:
    originals = _originals(tabs)
    blocked = tabs.blockSignals(True)
    try:
        _translate_tab_items(tabs, originals)
    finally:
        tabs.blockSignals(blocked)


def _translate_tab_items(tabs: QTabWidget, originals: dict) -> None:
    del originals
    for index in range(tabs.count()):
        _translate_indexed(tabs, f"tab:{index}", tabs.tabText(index),
                           lambda text, i=index: tabs.setTabText(i, text))
        tip = tabs.tabToolTip(index)
        if tip:
            _translate_indexed(
                tabs, f"tabtip:{index}", tip,
                lambda text, i=index: tabs.setTabToolTip(i, text))


def translate_widgets(root: QWidget) -> None:  # noqa: C901, PLR0912 - one flat pass
    """Translate the English text in *root*'s widget tree, in place.

    Idempotent: the English source is kept on each object, so calling it
    again with another language (or with English) restores the source
    rather than translating a translation.  Only the chrome properties are
    touched -- labels, buttons, group boxes, tab titles, combo items,
    placeholders, tooltips, window titles and QActions -- never model data
    a widget happens to display.
    """
    global _TRANSLATING
    if root is None or _TRANSLATING or not isinstance(root, QWidget):
        return
    if _CURRENT == "en" and not _EVER_TRANSLATED:
        # English is the source: a walk could only rewrite text with
        # itself. Skipping it keeps an English session free of the pass
        # entirely (it runs after every result set and on focus changes).
        _TRANSLATED_WINDOWS.add(root.window())
        return
    _TRANSLATING = True
    _CHANGES.clear()
    try:
        widgets = [root, *root.findChildren(QWidget)]
        for widget in widgets:
            if widget.property("raptor_ignore_i18n"):
                continue
            _translate_property(widget, "windowTitle", widget.windowTitle,
                                widget.setWindowTitle,
                                context=WIDGET_CONTEXT)
            if isinstance(widget, QGroupBox):
                _translate_property(widget, "title", widget.title,
                                    widget.setTitle, context=WIDGET_CONTEXT)
            shows_data = bool(widget.property("raptor_i18n_data"))
            if isinstance(widget, (QLabel, QAbstractButton)) and not shows_data:
                _translate_property(widget, "text", widget.text,
                                    widget.setText, context=WIDGET_CONTEXT)
            if isinstance(widget, (QLineEdit, QTextEdit, QPlainTextEdit)):
                _translate_property(widget, "placeholder",
                                    widget.placeholderText,
                                    widget.setPlaceholderText,
                                    context=WIDGET_CONTEXT)
            if isinstance(widget, QTabWidget):
                _translate_tabs(widget)
            if isinstance(widget, (QSpinBox, QDoubleSpinBox)) and not shows_data:
                _translate_property(widget, "suffix", widget.suffix,
                                    widget.setSuffix, context=WIDGET_CONTEXT)
            if isinstance(widget, QComboBox):
                # A combo listing model names (hierarchies, pools, groups)
                # keeps its tooltip translated but never its items: a
                # block called "Start" is a name, not the word "Start".
                # The entries listed in `raptor_i18n_ui_items` (the "(none)"
                # in front of the names) are chrome and still translate.
                if not widget.property("raptor_i18n_data_items"):
                    _translate_combo(widget)
                else:
                    _translate_combo(widget, widget.property(
                        "raptor_i18n_ui_items") or ())
            if isinstance(widget, QAbstractItemView):
                _translate_headers(widget)
            if isinstance(widget, QWidget):
                _translate_property(widget, "accessibleName",
                                    widget.accessibleName,
                                    widget.setAccessibleName,
                                    context=WIDGET_CONTEXT)
                _translate_property(widget, "accessibleDescription",
                                    widget.accessibleDescription,
                                    widget.setAccessibleDescription,
                                    context=WIDGET_CONTEXT)
                _translate_property(widget, "toolTip", widget.toolTip,
                                    widget.setToolTip,
                                    context=WIDGET_CONTEXT)
                _translate_property(widget, "statusTip", widget.statusTip,
                                    widget.setStatusTip,
                                    context=WIDGET_CONTEXT)
        actions = [*root.findChildren(QAction)]
        menus = root.findChildren(QMenu)
        for action in actions:
            _translate_property(action, "text", action.text,
                                action.setText, context=WIDGET_CONTEXT)
            _translate_property(action, "toolTip", action.toolTip,
                                action.setToolTip, context=WIDGET_CONTEXT)
            _translate_property(action, "statusTip", action.statusTip,
                                action.setStatusTip,
                                context=WIDGET_CONTEXT)
        done = set(actions)
        for menu in menus:
            # A menu's title is the text of the action that opens it, so it
            # is translated once: a second time takes the German "Links"
            # (left) for the English word "Links".
            opener = menu.menuAction()
            if opener not in done:
                _translate_property(opener, "text", opener.text,
                                    opener.setText, context=WIDGET_CONTEXT)
        _TRANSLATED_WINDOWS.add(root.window())
        if _CHANGES:
            _relayout(root)
    finally:
        _TRANSLATING = False


def name_dialog(dialog) -> None:
    """Give a dialog the accessible name a screen reader announces.

    Its title is the one translated name it already has; a stand-in passed
    by a test or an embedder (no QWidget) is left alone.
    """
    if (hasattr(dialog, "setAccessibleName")
            and not dialog.accessibleName() and dialog.windowTitle()):
        dialog.setAccessibleName(dialog.windowTitle())


def exec_translated(dialog):
    """Translate a dialog's tree, then run it modally.

    Used by the few dialogs that build and execute themselves outside
    `modality.exec_dialog` (a QMessageBox, a count form, the library save
    box). Returns the dialog's `exec()` code.
    """
    translate_widgets(dialog)
    name_dialog(dialog)
    return dialog.exec()


class TranslatingStatusBar(QStatusBar):
    """A status bar that translates the static messages it is given.

    Status messages are written where the event happens (245 call sites),
    many as f-strings that cannot be looked up. A message that matches a
    catalogue entry is translated here; a dynamic one is left as written,
    which is the honest fallback rather than a half-substituted sentence.
    """

    #: True while a message with a timeout (one that goes away by itself)
    #: is showing: the window gives it the bar's full width.
    temporaryMessageChanged = Signal(bool)  # noqa: N815
    _temporary: bool = False

    def showMessage(self, message: str, timeout: int | None = 0) -> None:  # noqa: N802
        was = self._temporary
        self._temporary = bool(timeout) and bool(message)
        super().showMessage(tr(message, WIDGET_CONTEXT), timeout or 0)
        if self._temporary != was:
            self.temporaryMessageChanged.emit(self._temporary)

    def clearMessage(self) -> None:  # noqa: N802
        super().clearMessage()
        self._clear_temporary()

    def _clear_temporary(self, text: str = "") -> None:
        if not text and self._temporary:
            self._temporary = False
            self.temporaryMessageChanged.emit(False)

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._temporary = False
        # A message that times out clears itself: say so.
        self.messageChanged.connect(self._clear_temporary)
