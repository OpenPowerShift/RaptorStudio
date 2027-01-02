"""Capture tutorial screenshots from RAPTOR Studio (offscreen Qt).

Writes PNGs into new_docs/images/. Run from repo root:
    .venv/bin/python new_docs/tools/capture_screens.py
    .venv/bin/python new_docs/tools/capture_screens.py --check

`--check` captures into a temporary directory and compares every PNG with
the committed one instead of overwriting the tree. It still runs the same
simulations and GUI, so it is a long/manual gate, not part of the default
test suite.
"""
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)

import shutil
import tempfile

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QMessageBox

# Settings in a throwaway folder: the capture must not read or write the
# user's own (recent files, theme, layout), and must look the same on any
# machine.
_SETTINGS = tempfile.mkdtemp(prefix="raptor-capture-")
QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, _SETTINGS)
QSettings.setDefaultFormat(QSettings.Format.IniFormat)

QDialog.exec = lambda self: QDialog.Accepted
QFileDialog.exec = lambda self: QDialog.Accepted
QMessageBox.question = lambda *a, **k: QMessageBox.Discard
QMessageBox.critical = lambda *a, **k: None
QMessageBox.warning = lambda *a, **k: None
QMessageBox.information = lambda *a, **k: None

COMMITTED_IMG = os.path.join(ROOT, "new_docs", "images")
IMG = COMMITTED_IMG
MODELS = os.path.join(ROOT, "new_docs", "models")
CHECK = "--check" in sys.argv[1:]
if CHECK:
    IMG = os.environ.get("RAPTOR_CAPTURE_OUT") or tempfile.mkdtemp(prefix="raptor-capture-check-")

app = QApplication(sys.argv)

from raptor.core.fileio.rbd import load_rbd
from raptor.core.fileio.rbds import load_rbds
from raptor.gui.ui.main_window import MainWindow
from raptor.gui import cores as _cores

# The Cores box reads "N of M" for this machine; pin M so the shots are
# the same on any computer.
_cores.available = lambda: 8

w = MainWindow()
# The "Long simulation" question (a batch over 50,000 run-hours, which a
# 20-trial year already is) comes back as Cancel under the patched exec
# above, so the run never started and every "-results" shot said "No
# results yet". The capture always runs.
w._confirm_long_batch = lambda num_runs: True
w.resize(1600, 1000)
w.show()
app.processEvents()


def load(name):
    # Every tutorial model is native .rbds (JSON) content -- gen_models.py's
    # write() always emits it regardless of the filename passed in. Try
    # .rbds first and fall back to .rbd by filename.
    rbds_path = os.path.join(MODELS, name + ".rbds")
    rbd_path = os.path.join(MODELS, name + ".rbd")
    if os.path.isfile(rbds_path):
        w._load_into_app(load_rbds(rbds_path), rbds_path)
    else:
        w._load_into_app(load_rbd(rbd_path), rbd_path)
    # Every capture should start clean, not carrying over the previous
    # model's Results panel/ribbon-tab state.
    try:
        w._clear_results_action.trigger()
    except Exception:
        pass
    try:
        w._ribbon.tab_bar.setCurrentIndex(w._model_page_index)
    except Exception:
        pass
    # The bottom strip keeps whichever tab an earlier shot raised (Data
    # Tables, the Run panel); every "-loaded" shot shows the Results tab.
    w._results_dock.raise_()
    app.processEvents()      # the strip's active-dock record follows the raise
    # A run grows the Results dock (to ~450 px here) and the app keeps that
    # height for later opens, so every "-loaded" shot after the first run
    # was half "No results yet". Put the docks back to the app's designed
    # first-load sizes -- the Reset Panels path -- before fitting; a later
    # run() grows the dock again for the "-results" shots.
    w._give_canvas_room(force=True)
    app.processEvents()
    try:
        w._fit_action.trigger()
    except Exception:
        pass
    app.processEvents()


def shot(name):
    # The minimap redraws on a 200 ms poll (plus an 80 ms settle) rather
    # than synchronously with the canvas. Let those timers fire before
    # grabbing, or the same shot alternates between before/after the
    # overview is painted and a freshness check reports false stale files.
    import time
    deadline = time.monotonic() + 0.35
    while time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.02)
    w.grab().save(os.path.join(IMG, name + ".png"), "PNG")
    print("shot", name)


def trials(n):
    """The run's trial count (the ribbon's Trials box is a read-out)."""
    w._set_exp_field("trials", n)


def run(timeout=300):
    """Simulate and wait for the results. A run goes to the background and
    returns at once, so the "-results" shots used to be taken before any
    result arrived ("No results yet"). One worker: this script has no
    __main__ guard, and spawned workers would re-run it."""
    import time
    chosen = _cores.chosen
    _cores.chosen = lambda: 1
    try:
        w._run_simulation()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and (
                getattr(w, "_run_in_progress", False)
                or getattr(w, "_results_populating", False)):
            app.processEvents()
            time.sleep(0.01)
        for _ in range(5):
            app.processEvents()
        # The run's first preview brings Charts forward; the "-results"
        # shots are of the Overview, as the reader sees it when they select it.
        w._results._tabs.setCurrentIndex(0)
    finally:
        _cores.chosen = chosen


def tab(attr):
    w._ribbon.tab_bar.setCurrentIndex(getattr(w, attr))
    app.processEvents()


def descend(name):
    v = w._diagram_dock.view
    hid = next(h for h, o in v.hiers.items() if o.name == name)
    v._set_level(hid)
    app.processEvents()
    w._fit_action.trigger()
    app.processEvents()


# 0. the start page, as a first launch shows it. The recent files are
# copies under a stand-in home folder, so the page shows "~/Models/..."
# rather than this machine's paths.
home = tempfile.mkdtemp(prefix="raptor-home-")
os.makedirs(os.path.join(home, "Models"))
recent = []
for name in ("WindFarm1", "Hospital1", "Gauge2", "Turbine1"):
    dst = os.path.join(home, "Models", name + ".rbds")
    shutil.copy(os.path.join(MODELS, name + ".rbds"), dst)
    recent.append(dst)
from raptor.gui.ui import settings as _settings  # noqa: E402
_settings.set_value("files/recent", recent)
_real_home = os.environ.get("HOME")
os.environ["HOME"] = home
w.show_start_page()
app.processEvents()
shot("start-page")
w._backstage.go_to("New")
app.processEvents()
shot("start-new")
w._backstage.close_view()
if _real_home is not None:
    os.environ["HOME"] = _real_home
app.processEvents()

# 1. empty app, first launch look (after closing the start page). The
# docks come back from the File page before the window lays them out
# again (the Inspector came out about 120 px wide): give them the app's
# designed first-load sizes first, as load() does.
w._give_canvas_room(force=True)
app.processEvents()
shot("app-first-look")

# 2. river-gauge station loaded (ch-first-model)
load("Gauge1")
shot("gauge-loaded")

# 3. run it, results dock
trials(1000)
run()
shot("gauge-results")

# 4. ch-redundancy: the gauge with a satellite modem beside the cellular
# one (a 1-of-2 node), loaded and then run
load("Gauge2")
shot("gauge2-loaded")
trials(1000)
run()
shot("gauge2-results")

# 6. ch-repair: one turbine with repairs, then the wind farm
load("Turbine1")
trials(1000)
run()
shot("turbine-results")

# 7. data tables dock (Turbine1 still loaded): failure and repair laws
try:
    w._data_tables_dock.show()
    w._data_tables_dock.raise_()
    app.processEvents()
    shot("turbine-data-tables")
except Exception as e:
    print("data tables skip:", e)

load("WindFarm1")
# The whole farm at a readable size: a canvas shot of 12 hierarchies is too
# small to read. `raptor render` draws the saved diagram headless.
import subprocess
subprocess.run([sys.executable, "-m", "raptor.cli", "render",
                os.path.join(MODELS, "WindFarm1.rbds"),
                "-o", os.path.join(IMG, "windfarm-diagram.png")], check=True)
trials(1000)
run()
shot("windfarm-results")

# 28-31. ch-trials: Gauge4. The Simulate tab with the Cores box; Final
# Results after 1,000 trials on one core (Reliability 0.849, SEM 0.0113);
# the Run panel with More options open and Seed set to New each run (put
# back to Fixed afterwards); Trials to Precision watching Reliability
# within 4 %, on one worker (about 16,000 trials, as `raptor run
# --precision 4% --precision-metric system.r -j 1`).
import time as _time  # noqa: E402


def _wait(sec):
    deadline = _time.monotonic() + sec
    while _time.monotonic() < deadline:
        app.processEvents()
        _time.sleep(0.02)


load("Gauge4")
w._live_sim_action.setChecked(False)
tab("_simulate_page_index")
shot("simulate-cores")
trials(1000)
run()
w._results._tabs.setCurrentIndex(2)        # Tables
_wait(0.3)
# The Summary table is taller than the dock: scroll its Reliability row
# into view, so the shot shows the Mean and SEM the chapter quotes.
from PySide6.QtWidgets import QTableWidget  # noqa: E402
for _t in w._results.findChildren(QTableWidget):
    if not _t.isVisible():
        continue
    for _r in range(_t.rowCount()):
        _it = _t.item(_r, 0)
        if _it is not None and _it.text().startswith("Reliability"):
            _t.scrollToItem(_it)
            _t.selectRow(_r)
            _t.window().ensurePolished()
            _area = _t.parent()
            while _area is not None and not hasattr(_area, "ensureWidgetVisible"):
                _area = _area.parent()
            if _area is not None:
                _rect = _t.visualItemRect(_it)
                _area.ensureVisible(0, _t.mapTo(_area.widget(), _rect.center()).y(), 0, 60)
            break
_wait(0.3)
shot("gauge4-final-results")
w._results._tabs.setCurrentIndex(0)
w._show_run_panel()
_panel = w._run_panel
_panel._more_button.setChecked(True)
_panel._seed_mode.setCurrentIndex(_panel._seed_mode.findData("new"))
_wait(0.3)
shot("gauge4-run-options")
_panel._seed_mode.setCurrentIndex(_panel._seed_mode.findData("fixed"))
_panel._more_button.setChecked(False)
w._results_dock.raise_()
app.processEvents()
from raptor.gui.ui.precision_dialog import open_precision  # noqa: E402
_chosen = _cores.chosen
_cores.chosen = lambda: 1       # one worker: no __main__ guard here
_prec = open_precision(w)
_prec._metric.setCurrentIndex(_prec._metric.findData("system.r"))
_prec._target.setValue(4.0)
_prec.start()
_prec.finish()
_cores.chosen = _chosen
_wait(0.3)
_prec.grab().save(os.path.join(IMG, "gauge4-precision.png"), "PNG")
print("shot gauge4-precision")
_prec.close()

# 30-32. ch-exact: the analytical solver on Gauge4 (Summary with the
# Equation ticked, Elements sorted by criticality) and its refusal of
# Gauge3Dep, whose satellite modem depends on the converter.
from raptor.gui.ui.analytic_dialog import open_analytic_dialog  # noqa: E402


def analytic_shot(name, dialog, page=None):
    if page is not None:
        dialog.show_tab(page)
    app.processEvents()
    dialog.grab().save(os.path.join(IMG, name + ".png"), "PNG")
    print("shot", name)


load("Gauge4")
exact = open_analytic_dialog(w)
exact.resize(960, 760)
exact._equation.setChecked(True)
exact.compute()
exact.wait_for_result()
analytic_shot("gauge4-exact-summary", exact, exact._tab_summary)
analytic_shot("gauge4-exact-elements", exact, exact._tab_elements)
exact.close()
load("Gauge3Dep")
exact = open_analytic_dialog(w)
exact.resize(960, 760)
exact.compute()
exact.wait_for_result()
analytic_shot("gauge3dep-exact-refused", exact)
exact.close()

# 34-36. ch-dependency: the river gauge whose two modems share one DC-DC
# converter. Kept last: the Advisor shot opens the Advisor dock, which
# must not change the shots above.
def _settle(sec):
    import time
    deadline = time.monotonic() + sec
    while time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.02)


def _zoom_on(view, names, factor=1.8):
    """Zoom the canvas on the named blocks, with the minimap hidden (it
    would cover them)."""
    from PySide6.QtCore import QPointF
    items = [it for bid, it in view._block_items.items()
             if view.blocks[bid].name in names]
    view.scale(factor, factor)
    view.centerOn(QPointF(sum(i.pos().x() for i in items) / len(items),
                          sum(i.pos().y() for i in items) / len(items)))
    mm = w._diagram_dock._minimap
    mm._timer.stop()
    mm.setVisible(False)
    app.processEvents()
    return mm


# 34. The colleague's drawing in Failure Effects View: DC_DC_Converter
# failed, the gauge only Yellow (the satellite modem seems to carry on).
# The shots above leave the docks rearranged (the Advisor, which an
# earlier run opened, and the Failure Effects panel split the right-hand
# column): put back the first-launch layout and close the Advisor, so the
# Inspector and the Failure Effects panel have the full height.
w.reset_layout()
_settle(0.3)
w._advisor_dock.hide()
app.processEvents()
load("Gauge3Wrong")
tab("_debug_page_index")
w._enter_fev()
app.processEvents()
_conv = next(bid for bid, b in w._fev.model.blocks_by_id.items()
             if b.name == "DC_DC_Converter")
w._fev_apply("fail", "block", _conv, "DC_DC_Converter")
app.processEvents()
_mm = _zoom_on(w._diagram_dock.view, {"DC_DC_Converter", "Cell_Modem", "Sat_Modem"})
shot("gauge3wrong-fev")
_mm._timer.start()
w._leave_fev()
app.processEvents()

# 35. Gauge3Dep: Sat_Modem selected, its Deps tab, and the dashed
# connector from its dependency badge to DC_DC_Converter.
load("Gauge3Dep")
v = w._diagram_dock.view
_sat = next(it for bid, it in v._block_items.items()
            if v.blocks[bid].name == "Sat_Modem")
v.scene().clearSelection()
_sat.setSelected(True)
_settle(1.0)        # the Inspector follows the selection on a timer
_tabs = w._inspector._tabs
_tabs.setCurrentIndex(next(i for i in range(_tabs.count())
                           if "Deps" in _tabs.tabText(i)))
_settle(0.5)
v._on_dep_hover(_sat, True)
_mm = _zoom_on(v, {"DC_DC_Converter", "Cell_Modem", "Sat_Modem"})
shot("gauge3dep-deps")
_mm._timer.start()
v._on_dep_hover(_sat, False)
v.scene().clearSelection()

# 36. Going further: a copy of Gauge3 with Sat_Modem made dependent on
# Cell_Modem (block 7 on block 6), and the Advisor's static warning.
load("Gauge3")
w._inspector.block_dep_master_changed.emit(7, 6, "RBDBlock")
_settle(1.0)
w._show_advisor()
w._refresh_advisor()
w._inspector_dock.hide()        # the Advisor gets the right-hand column
_settle(0.5)
shot("gauge3-advisor-warning")
w._inspector_dock.show()

# 37-39. ch-voting: the survey hexacopter. Kept after the ch-dependency
# shots, with the first-launch layout and the Advisor closed again.
w._inspector_dock.show()
w.reset_layout()
_settle(0.3)
w._advisor_dock.hide()
app.processEvents()
load("Hexa1")
v = w._diagram_dock.view
_vote = next(it for nid, it in v._node_items.items()
             if v.nodes[nid].node_name == "Enough_Arms")
v.scene().clearSelection()
_vote.setSelected(True)
_settle(1.0)        # the Inspector follows the selection on a timer
_tabs = w._inspector._tabs   # the Gauge3Dep shot left it on Deps
_tabs.setCurrentIndex(next(i for i in range(_tabs.count())
                           if "General" in _tabs.tabText(i)))
_settle(0.5)
shot("hexa1-loaded")
v.scene().clearSelection()

# One arm failed in Failure Effects View: the hexacopter Yellow, the node
# Enough_Arms Degraded (5 of 6 up, no margin left).
tab("_debug_page_index")
w._enter_fev()
app.processEvents()
_arm = next(bid for bid, b in w._fev.model.blocks_by_id.items()
            if b.name == "Arm_3")
w._fev_apply("fail", "block", _arm, "Arm_3")
app.processEvents()
_settle(0.3)
shot("hexa1-fev")
w._leave_fev()
app.processEvents()

# 10,000 flights on one core, Overview tab.
load("Hexa1")
trials(10000)
run()
w._results._tabs.setCurrentIndex(0)    # Overview (an earlier shot left Charts)
_settle(0.3)
shot("hexa1-results")

# 40-42. ch-hierarchy: three river gauges, each a hierarchy, and a 2-of-3
# flood warning. The home level; inside Upper with the Part Library (it
# holds the River_Gauge assembly) raised beside the Model Explorer; then
# 1,000 trials on one core, Overview tab, at the home level.
load("GaugeNet1")
shot("gaugenet1-home")
descend("Upper")
w._library_dock.show()
w._library_dock.raise_()
_settle(0.5)
shot("gaugenet1-upper")
w._diagram_dock.view.go_home()
app.processEvents()
w._fit_action.trigger()
w._library_dock.hide()
load("GaugeNet1")
trials(1000)
run()
w._results._tabs.setCurrentIndex(0)
_settle(0.3)
shot("gaugenet1-results")

# 43-44. ch-distributions: Gauge4 with Battery selected and the Failure
# tab (Weibull, shape 4, scale 44,000 h, Mean 39,880); then Estimate from
# experience for the battery, with the technicians' two answers typed into
# the 10 % and 50 % rows (the 90 % row left empty, as the steps say).
w.reset_layout()
_settle(0.3)
w._advisor_dock.hide()
app.processEvents()
load("Gauge4")
v = w._diagram_dock.view
_bat = next(it for bid, it in v._block_items.items()
            if v.blocks[bid].name == "Battery")
v.scene().clearSelection()
_bat.setSelected(True)
_settle(1.0)        # the Inspector follows the selection on a timer
_tabs = w._inspector._tabs
_tabs.setCurrentIndex(next(i for i in range(_tabs.count())
                           if "Failure" in _tabs.tabText(i)))
_settle(0.5)
shot("gauge4-battery")
from raptor.gui.ui.experience_dialog import open_experience  # noqa: E402
from PySide6.QtWidgets import QTableWidgetItem  # noqa: E402
_bid = next(bid for bid in v.blocks if v.blocks[bid].name == "Battery")
_exp = open_experience(w, _bid, "fail")
for _row, _age in ((0, "26280"), (1, "39420")):
    _exp.table.setItem(_row, 1, QTableWidgetItem(_age))
_settle(0.5)
_exp.grab().save(os.path.join(IMG, "gauge4-experience.png"), "PNG")
print("shot gauge4-experience")
_exp.close()
v.scene().clearSelection()

# 45-47. ch-transients: Turbine1 over a 20-year life (175,200 h) with the
# availability plot sampled every 8,760 h and the detailed event log off, 1,000 trials on one core
# (Availability 0.9904). The Charts tab's "Availability across all runs";
# then the Run panel with Statistics from 10 years (87,600 h), as the
# chapter sets it next; then Gearbox selected with Start age 70,080 h on
# its General tab. Kept last: it changes run settings in memory only.
load("Turbine1")
trials(1000)
w._set_exp_field("term_condition", 175200.0)
w._show_run_panel()
_panel = w._run_panel
_panel._recording_checks["event_log"].setChecked(False)
_panel._recording_checks["ao_plot"].setChecked(True)
_panel._ao_interval.setValue(8760.0)
_panel._on_ao_interval()
run()
_tabs = w._results._tabs
_tabs.setCurrentIndex(next(i for i in range(_tabs.count())
                           if _tabs.tabText(i) == "Charts"))
w._results_dock.raise_()
w._results._charts_page.select("availability-band")
# A chart in the first-load dock height is too flat to read: give the
# Results most of the window, as dragging the splitter up would.
from PySide6.QtCore import Qt as _Qt  # noqa: E402
w.resizeDocks([w._results_dock], [720], _Qt.Orientation.Vertical)
_settle(0.5)
shot("turbine-life-band")
w._give_canvas_room(force=True)
w._clear_results_action.trigger()
w._set_exp_field("start_stats", 87600.0)
w._show_run_panel()
_settle(0.5)
shot("turbine-run-settings")
load("Turbine1")
v = w._diagram_dock.view
_gb = next(bid for bid in v.blocks if v.blocks[bid].name == "Gearbox")
v.set_block_start_age(_gb, 70080.0)
v.scene().clearSelection()
v._block_items[_gb].setSelected(True)
_settle(1.0)        # the Inspector follows the selection on a timer
_tabs = w._inspector._tabs
_tabs.setCurrentIndex(next(i for i in range(_tabs.count())
                           if "General" in _tabs.tabText(i)))
_settle(0.5)
shot("turbine-start-age")
v.scene().clearSelection()

# 48-49. ch-sparing: WindFarm2, the 12 gearboxes on one shared spare pool.
# The Spare Pools window as the file ships it (no stock; an order placed
# when a failure finds the pool empty, 16 weeks); then the 20-year run
# (Statistics from 10 years, 1,000 trials on one core: several minutes)
# and the Report Text tab's Final Results at the per-turbine availability
# table (Weak Link analysis is on in the file).
w.reset_layout()
_settle(0.3)
w._advisor_dock.hide()
app.processEvents()
load("WindFarm2")
from raptor.gui.ui.pool_dialogs import _EntityDialog  # noqa: E402
_pool = _EntityDialog(w, "SPARE_POOL_DATA")
_pool.resize(900, _pool.wanted_height())
_pool.show()
_settle(0.8)
_pool.grab().save(os.path.join(IMG, "windfarm2-pool.png"), "PNG")
print("shot windfarm2-pool")
_pool.close()
trials(1000)
run(timeout=1800)
_tabs = w._results._tabs
_tabs.setCurrentIndex(next(i for i in range(_tabs.count())
                           if _tabs.tabText(i) == "Report Text"))
w._results_dock.raise_()
w.resizeDocks([w._results_dock], [720], _Qt.Orientation.Vertical)
_settle(0.5)
_raw = w._results._raw_views["Final Results"]
w._results._raw_tabs.setCurrentWidget(_raw)
_text = _raw.toPlainText()
_block = _raw.document().findBlockByNumber(
    _text[:_text.index("Availability_Data\nHierarchy")].count("\n"))
from PySide6.QtGui import QTextCursor  # noqa: E402
_cur = QTextCursor(_block)
_raw.moveCursor(QTextCursor.MoveOperation.End)
_raw.setTextCursor(_cur)
_raw.ensureCursorVisible()
_settle(0.5)
shot("windfarm2-turbines")
w._give_canvas_room(force=True)

# 50-51. ch-crews: WindFarm3, the farm with one crane, two crews and the
# logistics delays. Gearbox_01 in T01 with the Inspector's Spares tab
# scrolled to Logistical Constraints and Resources (the delay's Location
# linked to the rate Crane_mobilisation); then the 20-year run (1,000
# trials on one core, several minutes) and the Tables tab's
# Resources table (the crane's Avg available and Delays).
w.reset_layout()
_settle(0.3)
w._advisor_dock.hide()
app.processEvents()
load("WindFarm3")
descend("T01")
v = w._diagram_dock.view
_gb = next(bid for bid in v.blocks if v.blocks[bid].name == "Gearbox_01")
v.scene().clearSelection()
v._block_items[_gb].setSelected(True)
_settle(1.0)        # the Inspector follows the selection on a timer
_tabs = w._inspector._tabs
_tabs.setCurrentIndex(next(i for i in range(_tabs.count())
                           if "Spares" in _tabs.tabText(i)))
_settle(0.5)
_sb = w._inspector._scroll_spares.verticalScrollBar()
_sb.setValue(_sb.maximum())
_settle(0.5)
# Only the two groups the chapter reads: the Inspector itself, from the
# block's name to the bottom of Resources, with the Spare Ordering group
# above them left out (for a pooled block it shows the block's own,
# unused ordering fields, not the pool's).
from PySide6.QtCore import QPoint  # noqa: E402
from PySide6.QtWidgets import QGroupBox  # noqa: E402
_page = w._inspector._scroll_spares.widget()
_groups = {g.title(): g for g in _page.findChildren(QGroupBox)}
_top = _groups["Logistical Constraints"].mapTo(w, QPoint(0, 0)).y() - 4
_res = _groups["Resources"]
_bottom = _res.mapTo(w, QPoint(0, _res.height())).y() + 8
_left = w._inspector.mapTo(w, QPoint(0, 0)).x()
_head = w._inspector._header.mapTo(w, QPoint(0, 0)).y()
_hh = w._inspector._header.height()
_width = w._inspector.width()
from PySide6.QtGui import QImage, QPainter  # noqa: E402
_full = w.grab()
_img = QImage(_width, _hh + _bottom - _top, QImage.Format.Format_ARGB32)
_p = QPainter(_img)
_p.drawPixmap(0, 0, _full, _left, _head, _width, _hh)
_p.drawPixmap(0, _hh, _full, _left, _top, _width, _bottom - _top)
_p.end()
_img.save(os.path.join(IMG, "windfarm3-gearbox.png"), "PNG")
print("shot windfarm3-gearbox")
v.scene().clearSelection()
v.go_home()
app.processEvents()
trials(1000)
run(timeout=1800)
_tabs = w._results._tabs
_tabs.setCurrentIndex(next(i for i in range(_tabs.count())
                           if _tabs.tabText(i) == "Tables"))
w._results_dock.raise_()
_det = w._results._details_tabs
_det.setCurrentIndex(next(i for i in range(_det.count())
                          if _det.tabText(i) == "Resources"))
_settle(0.5)
shot("windfarm3-resources")
w._give_canvas_room(force=True)

# 52-54. ch-standby: Hospital1, the mains and two cold-standby generators
# behind the node Source_Select and the ATS. The canvas; then the node
# selected with the Inspector's Standby tab (its switchover settings and
# the incoming-link table), cropped to the Inspector; then the 20-year run
# (1,000 trials on one core, about 25 s) and the Report Text tab's Final
# Results at the blocks' State_Data table (Weak Link analysis is on).
w.reset_layout()
_settle(0.3)
w._advisor_dock.hide()
app.processEvents()
load("Hospital1")
shot("hospital1-loaded")
v = w._diagram_dock.view
_sel = next(nid for nid in v.nodes if v.nodes[nid].node_name == "Source_Select")
v.scene().clearSelection()
v._node_items[_sel].setSelected(True)
_settle(1.0)        # the Inspector follows the selection on a timer
_tabs = w._inspector._tabs
_tabs.setCurrentIndex(next(i for i in range(_tabs.count())
                           if "Standby" in _tabs.tabText(i)))
# Wide enough for every column of the switchover table, so it needs no
# horizontal scroll bar (which hid the Gen_B row); put it back after.
_insp_width = w._inspector_dock.width()
w.resizeDocks([w._inspector_dock], [620], _Qt.Orientation.Horizontal)
_settle(0.5)
_full = w.grab()
_left = w._inspector.mapTo(w, QPoint(0, 0)).x()
_top = w._inspector.mapTo(w, QPoint(0, 0)).y()
_insp = _full.copy(_left, _top, w._inspector.width(), w._inspector.height())
_insp.save(os.path.join(IMG, "hospital1-standby.png"), "PNG")
print("shot hospital1-standby")
w.resizeDocks([w._inspector_dock], [_insp_width], _Qt.Orientation.Horizontal)
v.scene().clearSelection()
trials(1000)
run(timeout=900)
_tabs = w._results._tabs
_tabs.setCurrentIndex(next(i for i in range(_tabs.count())
                           if _tabs.tabText(i) == "Report Text"))
w._results_dock.raise_()
w.resizeDocks([w._results_dock], [720], _Qt.Orientation.Vertical)
_settle(0.5)
_raw = w._results._raw_views["Final Results"]
w._results._raw_tabs.setCurrentWidget(_raw)
_text = _raw.toPlainText()
_block = _raw.document().findBlockByNumber(
    _text[:_text.index("State_Data\nBlock")].count("\n"))
_cur = QTextCursor(_block)
_raw.moveCursor(QTextCursor.MoveOperation.End)
_raw.setTextCursor(_cur)
_raw.ensureCursorVisible()
_settle(0.5)
shot("hospital1-states")
w._give_canvas_room(force=True)

# 55-57. ch-pm: Turbine2 (Turbine1 with ch-crews' delays). The reader's
# steps, made through the same view setters the Inspector uses: the
# Gearbox's PM tab after the half-yearly service is set (every 4,380 h,
# Fixed 12 h, no spare); the Triggers window with Annual_service, which
# sends the Control_System for its yearly 6 h service; then the Gearbox's
# Failure tab, Advanced group, with PM refresh off and restoration Type II,
# factor 0.5. Each is cropped to the Inspector (or the window). No run.
w.reset_layout()
_settle(0.3)
w._advisor_dock.hide()
app.processEvents()
load("Turbine2")
v = w._diagram_dock.view
_by_name = {v.blocks[bid].name: bid for bid in v.blocks}
_gb = _by_name["Gearbox"]
v.set_block_pm_enabled(_gb, True)
v.set_block_pm_freq(_gb, 4380.0)
v.set_block_pm_dist(_gb, 19)
v.set_block_pm_params(_gb, [12.0, 0.0, 0.0])
v.set_block_pm_option(_gb, "spare_needed", False)
v.scene().clearSelection()
v._block_items[_gb].setSelected(True)
_settle(1.0)        # the Inspector follows the selection on a timer
w._inspector.show_block(_gb, v.blocks)
_tabs = w._inspector._tabs
_tabs.setCurrentIndex(next(i for i in range(_tabs.count())
                           if "PM" in _tabs.tabText(i)))
_settle(0.5)


def _inspector_crop(name, group_titles=None):
    """The Inspector, or its header plus the named groups of the shown tab."""
    _full = w.grab()
    _left = w._inspector.mapTo(w, QPoint(0, 0)).x()
    _width = w._inspector.width()
    if not group_titles:
        _top = w._inspector.mapTo(w, QPoint(0, 0)).y()
        _full.copy(_left, _top, _width, w._inspector.height()).save(
            os.path.join(IMG, name + ".png"), "PNG")
    else:
        _page = w._inspector._tabs.currentWidget()
        _found = {g.title(): g for g in _page.findChildren(QGroupBox)}
        _first, _last = _found[group_titles[0]], _found[group_titles[-1]]
        _top = _first.mapTo(w, QPoint(0, 0)).y() - 4
        _bottom = _last.mapTo(w, QPoint(0, _last.height())).y() + 8
        _head = w._inspector._header.mapTo(w, QPoint(0, 0)).y()
        _hh = w._inspector._header.height()
        _img = QImage(_width, _hh + _bottom - _top, QImage.Format.Format_ARGB32)
        _p = QPainter(_img)
        _p.drawPixmap(0, 0, _full, _left, _head, _width, _hh)
        _p.drawPixmap(0, _hh, _full, _left, _top, _width, _bottom - _top)
        _p.end()
        _img.save(os.path.join(IMG, name + ".png"), "PNG")
    print("shot", name)


_inspector_crop("turbine2-gearbox-pm")
_ctrl = _by_name["Control_System"]
from raptor.core.fileio.rbdlib import make_trigger_row  # noqa: E402
w._rbd.sections["TRIGGERS"].rows.append(
    make_trigger_row(name="Annual_service", dist=19, params=(8760.0, 0.0, 0.0)))
v.set_block_pm_enabled(_ctrl, True)
v.set_block_pm_trigger(_ctrl, True, "Annual_service")
v.set_block_pm_params(_ctrl, [6.0, 0.0, 0.0])
v.set_block_pm_option(_ctrl, "spare_needed", False)
_trig = _EntityDialog(w, "TRIGGERS")
_trig.resize(900, _trig.wanted_height())
_trig.show()
_settle(0.8)
_trig.grab().save(os.path.join(IMG, "turbine2-triggers.png"), "PNG")
print("shot turbine2-triggers")
_trig.close()
v.set_block_pm_option(_gb, "refresh", False)
v.set_block_restoration_type(_gb, 2)
v.set_block_restoration_factor(_gb, 0.5)
w._inspector.show_block(_gb, v.blocks)
_tabs.setCurrentIndex(next(i for i in range(_tabs.count())
                           if "Failure" in _tabs.tabText(i)))
_settle(0.5)
_sb = w._inspector._scroll_failure.verticalScrollBar()
_sb.setValue(_sb.maximum())
_settle(0.5)
_inspector_crop("turbine2-restoration", ["Advanced"])
v.scene().clearSelection()
w._give_canvas_room(force=True)

# 58-60. ch-big-models: WindFarm4, the finished model (the contractor's
# data pack applied to all 12 turbines). The Data Tables' Blocks tab with
# Whole model and Edit all levels ticked and the Name filter Converter*
# (12 of 88 rows, Failure Param 1 17600); Gearbox_01's Failure tab with
# the scale linked to @Gearbox_scale, cropped to the Inspector; the Rates
# window with Gearbox_scale selected (Used by: 12 links). No run.
w.reset_layout()
_settle(0.3)
w._advisor_dock.hide()
app.processEvents()
load("WindFarm4")
_dt = w._data_tables
w._data_tables_dock.show()
w._data_tables_dock.raise_()
w.resizeDocks([w._data_tables_dock], [560], _Qt.Orientation.Vertical)
_dt._tabs.setCurrentWidget(_dt._blocks_table)
_dt._whole_box.setChecked(True)
_dt._edit_all_box.setChecked(True)
_settle(0.5)
_bar = _dt._filter_bars[_dt._blocks_table]
_bar.set_shown(True)
_bar._editors[0].setText("Converter*")
_bar.apply()
_settle(0.6)
_dt.grab().save(os.path.join(IMG, "windfarm4-data-tables.png"), "PNG")
print("shot windfarm4-data-tables")
_bar.clear()
_bar.set_shown(False)
_dt._edit_all_box.setChecked(False)
_dt._whole_box.setChecked(False)
w._results_dock.raise_()
w._give_canvas_room(force=True)
_settle(0.3)
descend("T01")
v = w._diagram_dock.view
_gb = next(bid for bid in v.blocks if v.blocks[bid].name == "Gearbox_01")
v.scene().clearSelection()
v._block_items[_gb].setSelected(True)
_settle(1.0)        # the Inspector follows the selection on a timer
_tabs = w._inspector._tabs
_tabs.setCurrentIndex(next(i for i in range(_tabs.count())
                           if "Failure" in _tabs.tabText(i)))
_settle(0.5)
_inspector_crop("windfarm4-gearbox", ["Failure Distribution"])
v.scene().clearSelection()
v.go_home()
app.processEvents()
from raptor.gui.ui.rates_dialog import RatesDialog  # noqa: E402
_rates = RatesDialog(w, w._rbd, w._mark_dirty, view=v)
_rates.resize(680, 470)
_rates.show()
_rates.listw.setCurrentRow(next(i for i in range(_rates.listw.count())
                                if _rates.listw.item(i).text()
                                == "Gearbox_scale"))
_settle(0.8)
_rates.grab().save(os.path.join(IMG, "windfarm4-rates.png"), "PNG")
print("shot windfarm4-rates")
_rates.close()
w._give_canvas_room(force=True)

# 61-64. ch-capacity: WindFarm5 (WindFarm4 with capacity analysis on, flow
# in kW, the farm node Farm_Export with k = 1). Farm_Export's Capacity tab
# (Unrestricted flow off; the 12 incoming links with Max Flow 3600),
# cropped to the Inspector; the 1,000-trial run (one core, about 11 min)
# and the Tables Capacity tab; the Charts tab's Lost capacity by
# hierarchy and cause, as the run leaves it (every trial's drivers, worked
# out during the batch; asking for the drivers again would replay the one
# event log the model keeps, trial 1). WindFarm6 (the ring) as a diagram,
# by `raptor render`.
w.reset_layout()
_settle(0.3)
w._advisor_dock.hide()
app.processEvents()
load("WindFarm5")
v = w._diagram_dock.view
_fe = next(nid for nid in v.nodes if v.nodes[nid].node_name == "Farm_Export")
v.scene().clearSelection()
v._node_items[_fe].setSelected(True)
_settle(1.0)        # the Inspector follows the selection on a timer
_tabs = w._inspector._tabs
_tabs.setCurrentIndex(next(i for i in range(_tabs.count())
                           if "Capacity" in _tabs.tabText(i)))
# Tall and wide enough for the 12-row table without a scroll bar; the
# window and the Results dock give the room back afterwards.
_insp_width = w._inspector_dock.width()
w._results_dock.hide()
w.resize(1600, 1400)
w.resizeDocks([w._inspector_dock], [520], _Qt.Orientation.Horizontal)
_settle(0.8)
# The Inspector from its header down to the "Flow generated" note.
from PySide6.QtWidgets import QLabel  # noqa: E402
_note = next(lbl for lbl in w._inspector._tabs.currentWidget().findChildren(QLabel)
             if lbl.text().startswith("Flow generated"))
_full = w.grab()
_left = w._inspector.mapTo(w, QPoint(0, 0)).x()
_top = w._inspector.mapTo(w, QPoint(0, 0)).y()
_bottom = _note.mapTo(w, QPoint(0, _note.height())).y() + 10
_full.copy(_left, _top, w._inspector.width(), _bottom - _top).save(
    os.path.join(IMG, "windfarm5-farm-capacity.png"), "PNG")
print("shot windfarm5-farm-capacity")
w.resize(1600, 1000)
w.resizeDocks([w._inspector_dock], [_insp_width], _Qt.Orientation.Horizontal)
w._results_dock.show()
v.scene().clearSelection()
w._give_canvas_room(force=True)
trials(1000)
run(timeout=1800)
_tabs = w._results._tabs
_tabs.setCurrentIndex(next(i for i in range(_tabs.count())
                           if _tabs.tabText(i) == "Tables"))
w._results_dock.raise_()
_det = w._results._details_tabs
_det.setCurrentIndex(next(i for i in range(_det.count())
                          if _det.tabText(i) == "Capacity"))
w.resizeDocks([w._results_dock], [420], _Qt.Orientation.Vertical)
_settle(0.5)
shot("windfarm5-capacity")
from PySide6.QtWidgets import QTreeWidget  # noqa: E402
from raptor.gui.ui.charts_page import ChartsPage  # noqa: E402
_cp = w._results.findChildren(ChartsPage)[0]
_tabs.setCurrentIndex(next(i for i in range(_tabs.count())
                           if _tabs.tabText(i) == "Charts"))
w.resizeDocks([w._results_dock], [620], _Qt.Orientation.Vertical)
_settle(1)
_nav = _cp.findChildren(QTreeWidget)[0]


def _chart_item(title):
    # finds the list itself, not through `_nav`: capture_blocks.py runs a
    # later chapter's block without this one
    from PySide6.QtWidgets import QTreeWidget
    from raptor.gui.ui.charts_page import ChartsPage
    nav = w._results.findChildren(ChartsPage)[0].findChildren(QTreeWidget)[0]
    stack = [nav.topLevelItem(j) for j in range(nav.topLevelItemCount())]
    while stack:
        item = stack.pop()
        if item.text(0) == title:
            return item
        stack += [item.child(j) for j in range(item.childCount())]
    raise KeyError(title)


_nav.setCurrentItem(_chart_item("Lost capacity by hierarchy and cause"))
_settle(4)
shot("windfarm5-sankey")
w._give_canvas_room(force=True)
subprocess.run([sys.executable, "-m", "raptor.cli", "render",
                os.path.join(MODELS, "WindFarm6.rbds"),
                "-o", os.path.join(IMG, "windfarm6-diagram.png")], check=True)
print("shot windfarm6-diagram")
# The first three of FeederRadial's six cable sections: the whole row is
# too wide to read on a page. `raptor render` has no link style, so this
# calls its worker.
subprocess.run([sys.executable, "-m", "raptor.render.worker",
                os.path.join(MODELS, "FeederRadial.rbds"),
                os.path.join(IMG, "feeder-radial-diagram.png"),
                "--routing", "orthogonal", "--margin", "40", "--zoom-to",
                "start,Switching,Cable_1,Tower_1,Cable_2,Tower_2,Cable_3,Tower_3"],
               check=True)
print("shot feeder-radial-diagram")

# 65-70. ch-cost: WindFarm7 (WindFarm5 with the owner's price list, Cost
# on, the interim cost report once a year). Generator_01's Costs tab,
# cropped to the Inspector; the Resource Pools window (the crane's
# prices); the Run panel's Results to calculate and Recording with the
# cost values; the 1,000-trial run (one core, about 10 min), the Final
# Results Cost tab, and the Charts tab's Cost by category and Cost
# treemap; then a second 1,000-trial run from year 0 for Yearly costs by
# category.
w.reset_layout()
_settle(0.3)
w._advisor_dock.hide()
app.processEvents()
load("WindFarm7")
descend("T01")
v = w._diagram_dock.view
_gen = next(bid for bid in v.blocks if v.blocks[bid].name == "Generator_01")
v.scene().clearSelection()
v._block_items[_gen].setSelected(True)
_settle(1.0)        # the Inspector follows the selection on a timer
_tabs = w._inspector._tabs
_tabs.setCurrentIndex(next(i for i in range(_tabs.count())
                           if "Costs" in _tabs.tabText(i)))
_settle(0.5)
_inspector_crop("windfarm7-generator-costs", ["Costs (edit all, then Apply)"])
v.scene().clearSelection()
v.go_home()
app.processEvents()
_res = _EntityDialog(w, "RESOURCE_DATA")
_res.resize(900, _res.wanted_height())
_res.show()
_settle(0.8)
_res.grab().save(os.path.join(IMG, "windfarm7-resources.png"), "PNG")
print("shot windfarm7-resources")
_res.close()
w._show_run_panel()
_settle(0.5)
_panel = w._run_panel
_full = w.grab()
_boxes = {g.title(): g for g in _panel.findChildren(QGroupBox)}
_first, _last = _boxes["Results to calculate"], _boxes["Recording"]
_left = min(_first.mapTo(w, QPoint(0, 0)).x(), _last.mapTo(w, QPoint(0, 0)).x()) - 4
_right = max(_first.mapTo(w, QPoint(_first.width(), 0)).x(),
             _last.mapTo(w, QPoint(_last.width(), 0)).x()) + 4
_top = min(_first.mapTo(w, QPoint(0, 0)).y(), _last.mapTo(w, QPoint(0, 0)).y()) - 4
_bottom = max(_first.mapTo(w, QPoint(0, _first.height())).y(),
              _last.mapTo(w, QPoint(0, _last.height())).y()) + 4
_full.copy(_left, _top, _right - _left, _bottom - _top).save(
    os.path.join(IMG, "windfarm7-run-costs.png"), "PNG")
print("shot windfarm7-run-costs")
w._results_dock.raise_()
w._give_canvas_room(force=True)
trials(1000)
run(timeout=2400)
_tabs = w._results._tabs
_tabs.setCurrentIndex(next(i for i in range(_tabs.count())
                           if _tabs.tabText(i) == "Tables"))
w._results_dock.raise_()
_det = w._results._details_tabs
_det.setCurrentIndex(next(i for i in range(_det.count())
                          if _det.tabText(i) == "Cost"))
w.resizeDocks([w._results_dock], [560], _Qt.Orientation.Vertical)
_settle(0.5)
shot("windfarm7-cost")
_tabs.setCurrentIndex(next(i for i in range(_tabs.count())
                           if _tabs.tabText(i) == "Charts"))
w.resizeDocks([w._results_dock], [620], _Qt.Orientation.Vertical)
_settle(1)
w._results._charts_page.select("cost-categories")
_settle(3)
shot("windfarm7-cost-category")
w._results._charts_page.select("cost-treemap")
_settle(2)
# One cell a turbine: the depth box's "Top level" rolls each hierarchy up.
_cpage = w._results._charts_page
_cpage.depth_box.setCurrentIndex(_cpage.depth_box.findData(1))
_settle(3)
shot("windfarm7-cost-treemap")
w._give_canvas_room(force=True)
# The same farm from new, with its cost sampled at each year end: Yearly
# costs by category ("Going further"). Loaded again, so that no results on
# screen lock the settings.
load("WindFarm7")
w._set_exp_field("start_stats", 0.0)
w._show_run_panel()
_settle(0.5)
w._run_panel._cost_yearly.click()
trials(1000)
run(timeout=2400)
_tabs = w._results._tabs
_tabs.setCurrentIndex(next(i for i in range(_tabs.count())
                           if _tabs.tabText(i) == "Charts"))
w._results_dock.raise_()
w.resizeDocks([w._results_dock], [620], _Qt.Orientation.Vertical)
_settle(1)
w._results._charts_page.select("cost-yearly")
_settle(3)
shot("windfarm7-cost-yearly")
w._give_canvas_room(force=True)

# 71. ch-capstone-windfarm: WindFarm8 (WindFarm7 with the tender's 97 %
# energy guarantee saved as the capacity target). The 1,000-trial run
# (one core, about 25 min), Overview tab: the story under the cards
# compares the delivered energy with the target and counts the trials
# (ten-year windows) that met it.
w.reset_layout()
_settle(0.3)
w._advisor_dock.hide()
app.processEvents()
load("WindFarm8")
trials(1000)
run(timeout=3600)
w._advisor_dock.hide()
w._results._tabs.setCurrentIndex(0)    # Overview
w._results_dock.raise_()
w.resizeDocks([w._results_dock], [620], _Qt.Orientation.Vertical)
_settle(1)
# The story sits under the cards: scroll the Overview down to its
# capacity verdict.
from PySide6.QtWidgets import QScrollArea  # noqa: E402
_sp = w._results._story_page
_sa = _sp.parentWidget()
while _sa is not None and not isinstance(_sa, QScrollArea):
    _sa = _sa.parentWidget()
if _sa is not None:
    _sa.ensureWidgetVisible(_sp.capacity_verdict, 0, 120)
_settle(1)
shot("windfarm8-overview")
w._give_canvas_room(force=True)

# 72-76. ch-weaklink: WindFarm8 as the capstone left it. The Domain Diagram
# window (structural, no run); the Run panel's Results to calculate with
# Cost off and Importance measures (Improvement) on; then 200 trials with
# importance on several cores (88 added batches, about 17,600 runs: about
# 2 h on 4 cores of a busy computer, 40 min on 8; one core would take
# most of a day): the component-failure Pareto, the Importance tab
# measured on the delivered capacity fraction, and the Importance
# overlay at the top level. Several cores, not one: the chapter quotes the
# multi-core numbers, which any count above one reproduces exactly
# (`raptor run -j N`, and check_numbers' "jobs" rows).
from PySide6.QtCore import QPoint  # noqa: E402
from PySide6.QtWidgets import QGroupBox, QTreeWidget  # noqa: E402
w.reset_layout()
_settle(0.3)
w._advisor_dock.hide()
app.processEvents()
load("WindFarm8")
w._show_domains_dialog()
_settle(0.5)
_dom = w._domains_dialog
_tree = _dom.findChildren(QTreeWidget)[0]
for _i in range(_tree.topLevelItemCount()):
    _item = _tree.topLevelItem(_i)
    # the three small domains open; Farm_Export and End list all 88 blocks
    _item.setExpanded(_item.childCount() < 10)
_dom.resize(620, 420)
_settle(0.5)
_dom.grab().save(os.path.join(IMG, "windfarm8-domains.png"), "PNG")
print("shot windfarm8-domains")
_dom.close()
trials(200)
w._show_run_panel()
_settle(0.5)
_panel = w._run_panel
_panel._analysis_checks["cost"].setChecked(False)
_panel._importance_check.setChecked(True)
_panel._importance_mode.setCurrentIndex(
    _panel._importance_mode.findData("improvement"))
_settle(0.5)
_box = next(g for g in _panel.findChildren(QGroupBox)
            if g.title() == "Results to calculate")
_tl = _box.mapTo(w, QPoint(0, 0))
w.grab().copy(_tl.x() - 4, _tl.y() - 4, _box.width() + 8,
              _box.height() + 8).save(
    os.path.join(IMG, "windfarm8-run-importance.png"), "PNG")
print("shot windfarm8-run-importance")
w._results_dock.raise_()
w._give_canvas_room(force=True)


def run_cores(n, timeout):
    """F5 on `n` cores, waiting for the importance batches too. Spawned
    workers would re-run this script (it has no __main__ guard), so the
    main module's file is hidden from them while the batch runs."""
    import time
    import __main__
    main_file = __main__.__dict__.pop("__file__", None)
    chosen = _cores.chosen
    _cores.chosen = lambda: n
    try:
        w._on_run()
        _settle(1)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and (
                getattr(w, "_run_in_progress", False)
                or getattr(w, "_results_populating", False)
                or getattr(w, "_importance_running", False)):
            app.processEvents()
            time.sleep(0.05)
        _settle(1)
    finally:
        _cores.chosen = chosen
        if main_file is not None:
            __main__.__file__ = main_file


run_cores(4, timeout=4 * 3600)
w._advisor_dock.hide()
_tabs = w._results._tabs
_tabs.setCurrentIndex(next(i for i in range(_tabs.count())
                           if _tabs.tabText(i) == "Charts"))
w._results_dock.raise_()
w.resizeDocks([w._results_dock], [620], _Qt.Orientation.Vertical)
_settle(1)
_cpage = w._results._charts_page
_cpage.select("component-failures")
_settle(2)
_cpage._jobs.wait()
_settle(2)
shot("windfarm8-failures")
_tabs.setCurrentIndex(next(i for i in range(_tabs.count())
                           if _tabs.tabText(i) == "Tables"))
_det = w._results._details_tabs
_det.setCurrentIndex(next(i for i in range(_det.count())
                          if _det.tabText(i) == "Importance"))
_settle(0.5)
# The reader's steps: Measured on Availability once, then back to the
# delivered capacity fraction (a capacity run opens on it, #682).
w._results._set_importance_metric("Availability")
_settle(0.5)
w._results._set_importance_metric("Capacity-weighted availability")
_settle(0.5)
_det = w._results._details_tabs
_det.setCurrentIndex(next(i for i in range(_det.count())
                          if _det.tabText(i) == "Importance"))
_settle(1)
shot("windfarm8-importance")
w._overlay_combo.setCurrentIndex(
    w._overlay_combo.findText("Importance"))
_settle(1)
w.resizeDocks([w._results_dock], [300], _Qt.Orientation.Vertical)
w._fit_action.trigger()
_settle(1)
shot("windfarm8-importance-overlay")
w._overlay_combo.setCurrentIndex(0)
w._give_canvas_room(force=True)

# 77-82. ch-drivers: WindFarm8 as shipped, the model's 1,000 trials on 8
# cores (about 3 min; any count above one gives the chapter's numbers,
# = `raptor explain -j 8`). The Story on the Overview; the Drivers tab at
# the top (system downtime) and at its section Lost capacity; the
# Charts tab's All charts page, Lost capacity by cause and Capacity
# delivered year by year. Each is the Results panel alone, made tall.
from PySide6.QtWidgets import QScrollArea  # noqa: E402
w.reset_layout()
_settle(0.3)
w._advisor_dock.hide()
app.processEvents()
load("WindFarm8")
trials(1000)
run_cores(8, timeout=3600)
w._advisor_dock.hide()
_res = w._results
_tabs = _res._tabs
w._results_dock.raise_()
w.resizeDocks([w._results_dock], [780], _Qt.Orientation.Vertical)
_settle(1)


def _results_shot(name):
    _settle(0.5)
    w._results_dock.grab().save(os.path.join(IMG, name + ".png"), "PNG")
    print("shot", name)


_tabs.setCurrentIndex(0)    # Overview
_settle(1)
_sp = _res._story_page
_sa = _sp.parentWidget()
while _sa is not None and not isinstance(_sa, QScrollArea):
    _sa = _sa.parentWidget()
if _sa is not None:
    _sa.ensureWidgetVisible(_sp.findings, 0, 40)
_results_shot("windfarm8-story")
_tabs.setCurrentIndex(next(i for i in range(_tabs.count())
                           if _tabs.tabText(i) == "Drivers"))
_settle(1)
_results_shot("windfarm8-drivers")
# Lost capacity, chosen in the page's list of sections, as the reader does
_res._drivers_page._show_section("capacity")
_settle(1)
_results_shot("windfarm8-drivers-capacity")
_res._drivers_page._show_section(_res._drivers_page.chart.sections()[0][0])
_tabs.setCurrentIndex(next(i for i in range(_tabs.count())
                           if _tabs.tabText(i) == "Charts"))
_settle(1)
_cpage = _res._charts_page
from raptor.gui.ui.charts_page import ALL_CHARTS  # noqa: E402
_cpage.nav.setCurrentItem(_cpage._heading(ALL_CHARTS))
_settle(8)          # the small pictures are drawn on a worker
_results_shot("windfarm8-all-charts")
for _key, _name in (("capacity-waterfall", "windfarm8-capacity-waterfall"),
                    ("annual-capacity-fan", "windfarm8-capacity-years")):
    _cpage.select(_key)
    _settle(2)
    _cpage._jobs.wait()
    _settle(2)
    _results_shot(_name)
w._give_canvas_room(force=True)

# 83-86. ch-testing-fixes: WindFarm9 (WindFarm8 with the transformer-sharing
# scheme and the rate Crew_response), the model's 1,000 trials on 8 cores
# (= `raptor run -j 8`; any count above one gives the chapter's numbers).
# The Stop early row set to the delivered capacity fraction, target
# ± 1 %, in the Run panel before the run, as the chapter's steps say;
# Recommend (top 3 drivers, 1,000 paired trials); What If with the board's
# three proposals (1,000 paired trials); Sensitivity on the delivered
# capacity fraction (10 inputs, 200 trials), ranked by the run's
# attribution. The studies run on 8 cores too, with the main module's
# file hidden from the spawned workers as in run_cores.
w.reset_layout()
_settle(0.3)
w._advisor_dock.hide()
app.processEvents()
load("WindFarm9")
# The measure and the target are chosen in the Run panel's Stop early row,
# as the chapter says: chosen on the Overview's own row, the line under it
# kept the old measure (issue #717). Not ticked: the run does all 1,000.
w._show_run_panel()
_settle(0.5)
_sw = w._run_panel._stop_when
_sw.measure.setCurrentIndex(_sw.measure.findData("system.capacity"))
_sw.within.setValue(1.0)
_sw.within.editingFinished.emit()
_settle(1)
trials(1000)
run_cores(8, timeout=3600)
w._advisor_dock.hide()
_res = w._results
_tabs = _res._tabs
w._results_dock.raise_()
w.resizeDocks([w._results_dock], [520], _Qt.Orientation.Vertical)
_tabs.setCurrentIndex(0)    # Overview
_settle(1)
_results_shot("windfarm9-precision")


def _study(dlg, start, timeout=4 * 3600):
    """Press Run in an analysis window on 8 cores and wait for its result."""
    import time
    import __main__
    main_file = __main__.__dict__.pop("__file__", None)
    chosen = _cores.chosen
    _cores.chosen = lambda: 8
    try:
        start()
        _settle(1)
        deadline = time.monotonic() + timeout
        while (time.monotonic() < deadline and dlg._job is not None
               and not dlg._job.done):
            app.processEvents()
            time.sleep(0.1)
        _settle(1)
    finally:
        _cores.chosen = chosen
        if main_file is not None:
            __main__.__file__ = main_file


def _dialog_shot(dlg, name):
    _settle(0.5)
    dlg.grab().save(os.path.join(IMG, name + ".png"), "PNG")
    print("shot", name)


tab("_analyse_page_index")
_rec = w._open_recommend_dialog()
_rec.resize(1100, 460)
_study(_rec, _rec._start)
_dialog_shot(_rec, "windfarm9-recommend")
_rec.close()
_wif = w._open_whatif_dialog()
for _name, _change in (("Third crew", "resource:Crews.units=3"),
                       ("Priority call-out", "expression:Crew_response=9"),
                       ("Drivetrain monitoring", "expression:Crane_mobilisation=0")):
    _wif.add_scenario(_name, [_change])
_study(_wif, _wif.start)
_dialog_shot(_wif, "windfarm9-whatif")
_wif.close()
_tor = w._open_sensitivity_dialog()
_tor._metric.setCurrentIndex(
    _tor._metric.findData("capacity_weighted_availability"))
_tor._trials.setValue(200)
_study(_tor, _tor.start)
_dialog_shot(_tor, "windfarm9-sensitivity")
_tor.close()
w._give_canvas_room(force=True)


# 87-90. ch-advisor: Hospital3, the colleague's model with five mistakes.
# The Advisor before any run, with Show pressed on the first card (Gen_A
# selected on the canvas); then the reader's three hand fixes made
# through the view setters the Inspector uses (Gen_A independent, Gen_C
# given Gen_A's data, each set's test linked to its trigger) and every
# M-DAT-007 ignored with the chapter's reason, the Ignored list open;
# then the model's 200 trials on one core (= check_numbers) and the run
# findings; then the last two fixes (no call-out delay on the ATS, Auto
# Time 10 s and Manual Time 1 h on the three sets) and Project Health. The Advisor dock is
# widened (the Inspector, its tab neighbour, hidden) so that its cards
# are not cut at the right edge; the captions say "widened".
w.reset_layout()
_settle(0.3)
w._advisor_dock.hide()
app.processEvents()
load("Hospital3")
w._show_advisor()
w._refresh_advisor()
w._inspector_dock.hide()        # the Advisor gets the right-hand column
w.resizeDocks([w._advisor_dock], [560], _Qt.Orientation.Horizontal)
_settle(0.5)
_panel = w._advisor_panel
_panel.cards[1].show_button.click()     # Backup depends on the unit it backs up
_settle(0.5)
w._show_advisor()               # Show brought the Inspector to the front
w._inspector_dock.hide()
w.resizeDocks([w._advisor_dock], [560], _Qt.Orientation.Horizontal)
_settle(0.5)
w._fit_action.trigger()   # Show centred Gen_A: fit the whole diagram again
_settle(0.3)
shot("hospital3-advisor")

v = w._diagram_dock.view
_ids = {v.blocks[bid].name: bid for bid in v.blocks}
v.set_block_dep_master(_ids["Gen_A"], 0, "None")
v.set_block_fail_params(_ids["Gen_C"],
                        list(v.blocks[_ids["Gen_A"]].fail_values))
v.set_block_repair_params(_ids["Gen_C"],
                          list(v.blocks[_ids["Gen_A"]].repair_values))
for _gen in ("Gen_A", "Gen_B", "Gen_C"):
    v.set_block_pm_trigger(_ids[_gen], True, "Test_" + _gen[-1])
v.scene().clearSelection()
w._refresh_advisor()
_settle(0.5)
_reason = ("The monthly test run finds a failed starter before a mains "
           "outage does, and the 3 % failed-start chance (Auto Prob 0.97) "
           "assumes it. It is not meant to reduce running failures.")
w._ask_ignore_reason = lambda what: _reason
_dat7 = next(f for f in _panel.findings() if f.rule == "M-DAT-007")
w._advisor_ignore(_dat7, True)
w._refresh_advisor()
_settle(0.3)
_panel.ignored_button.click()
_settle(0.5)
w._fit_action.trigger()
_settle(0.3)
shot("hospital3-ignored")
_panel.ignored_button.click()   # closed again: the run findings need the room

trials(200)
run(timeout=900)
w._give_canvas_room(force=True)
w._show_advisor()
w._refresh_advisor()
w._inspector_dock.hide()
w.resizeDocks([w._advisor_dock], [560], _Qt.Orientation.Horizontal)
_settle(0.5)
w._fit_action.trigger()
_settle(0.3)
shot("hospital3-run-findings")

_ats = _ids["ATS"]
v.set_block_ldt_dist(_ats, "pre", 19)
# As the Inspector leaves it: type Fixed keeps the old sd, constant 0.
v.set_block_ldt_params(_ats, "pre", [0.0, 12.0, 0.0])
_gen_ids = {_ids[g] for g in ("Gen_A", "Gen_B", "Gen_C")}
for _row in w._rbd.sections["LINK_DATA"].rows:
    if _row.get("FromType") == "Block" and int(_row["FromID"]) in _gen_ids:
        v.set_link_standby_field(int(_row["ID"]), "AutoTime",
                                 _row["AutoTime"], "0.002778")
        v.set_link_standby_field(int(_row["ID"]), "ManTime",
                                 _row["ManTime"], "1")
v.write_back_to_rbd(w._rbd)
from raptor.api import health as _health  # noqa: E402
from raptor.gui.ui.project_health_dialog import ProjectHealthDialog  # noqa: E402
_dlg = ProjectHealthDialog(w, _health.report(w._rbd),
                           on_share=w._share_safe_copy)
_dlg.resize(760, 400)
_dlg.show()
_settle(0.5)
_dlg.grab().save(os.path.join(IMG, "hospital3-health.png"), "PNG")
print("shot hospital3-health")
_dlg.close()
w._inspector_dock.show()
w._give_canvas_room(force=True)

# 91-95. ch-debugger: Hospital3Fixed, the corrected hospital, on the Debug
# tab, driven as the reader does. Step twice (the
# kickoff, Test_C's trigger at 243 h), Run to 1321 hours (Mains fails at
# 1,321.112 h, the hour of ch-standby's Event Log), one Step: the bus dark,
# the Live Log at its foot; two Steps and
# Next Time (Mains back at 1,327.960 h). A breakpoint on Gen_B, named by
# the reader, Running only (the dialog); Continue stops at 2,444.274 h with
# Gen_A still in Standby (its next start, drawn when its test ended at
# 2,190.5 h, would fail). Continue again (2,681.142 h); Gen_B's breakpoint
# off, one on Gen_C, Continue Runs (run 10, 8,916.171 h, about 12 s);
# Finish (the 200 runs on one core, about a minute: Availability
# 0.999995277, = check_numbers). Failure Effects View: Gen_A (in standby,
# nothing happens), Mains, Gen_A, Mains, Mains, so Gen_B carries with
# Gen_A out; then Single-Point Failures.
from raptor.gui.ui import modality as _modality  # noqa: E402
from raptor.gui.ui import dialogs as _dialogs_mod  # noqa: E402
from PySide6.QtWidgets import QDialogButtonBox as _QDBB  # noqa: E402


def _live_log_to_foot():
    w._live_log_panel.tree.scrollToBottom()
    app.processEvents()


w.reset_layout()
app.processEvents()
load("Hospital3Fixed")
tab("_debug_page_index")
w._step_action.trigger()             # F6: the kickoff, t = 0
app.processEvents()
w._step_action.trigger()             # F6: Test_C's trigger fires at 243 h
app.processEvents()
w._run_to_time_spin.setValue(1321)
app.processEvents()
w._run_to_action.trigger()           # More Steps > Run to 1321 hours...
app.processEvents()
w._step_action.trigger()             # F6: the bus goes dark
app.processEvents()
_live_log_to_foot()
shot("hospital3-step-dark")
w._step_action.trigger()             # Gen_A takes the load, 10 s later
w._step_action.trigger()             # the system colour: Yellow
w._step_next_time_action.trigger()   # Shift+F6: Mains back at 1,327.96 h
app.processEvents()

_refs = {r.label(): r for r in w._all_element_refs()}


def _gen_b_running(dlg):
    dlg.show()
    dlg.name_edit.setText("Gen_B takes the load")
    for _key, _box in dlg.state_checks.items():
        _box.setChecked(_key == "Running")
    _settle(0.3)
    dlg.grab().save(os.path.join(IMG, "hospital3-breakpoint.png"), "PNG")
    print("shot hospital3-breakpoint")
    dlg.findChild(_QDBB).button(_QDBB.StandardButton.Ok).click()
    return dlg.result()


_exec_dialog = _modality.exec_dialog
_modality.exec_dialog = _gen_b_running
w._open_breakpoint_dialog([_refs["Gen_B"]])   # right-click Gen_B > Breakpoints > Breakpoint...
_modality.exec_dialog = _exec_dialog
app.processEvents()
w._step_continue_action.trigger()             # Continue
for _ in range(3000):
    app.processEvents()
    if w._step_continue_state is None and not w._step_continue_presenting:
        break
    _time.sleep(0.01)
_settle(0.3)
_live_log_to_foot()
shot("hospital3-skipped")


def _continue(action):
    action.trigger()
    for _ in range(60000):
        app.processEvents()
        if w._step_continue_state is None and not w._step_continue_presenting:
            break
        _time.sleep(0.005)
    _settle(0.3)


_continue(w._step_continue_action)            # Continue: 2,681.142 h
w._on_breakpoint_toggle(w._breakpoints_specs[0].id, False)   # untick Gen_B's
app.processEvents()


def _gen_c_running(dlg):
    dlg.show()
    dlg.name_edit.setText("Gen_C takes the load")
    for _key, _box in dlg.state_checks.items():
        _box.setChecked(_key == "Running")
    dlg.findChild(_QDBB).button(_QDBB.StandardButton.Ok).click()
    return dlg.result()


_modality.exec_dialog = _gen_c_running
w._open_breakpoint_dialog([_refs["Gen_C"]])
_modality.exec_dialog = _exec_dialog
_continue(w._step_continue_all_action)        # Continue Runs: run 10
_live_log_to_foot()
_chosen = _cores.chosen
_cores.chosen = lambda: 1
w._step_finish_action.trigger()               # Finish (F8)
for _ in range(60000):
    app.processEvents()
    if w._step_session is None and not getattr(w, "_step_finalize_state", None):
        break
    _time.sleep(0.01)
_cores.chosen = _chosen
_settle(0.5)
w._results._tabs.setCurrentIndex(0)
w._reset_layout_action.trigger()              # View > Reset Panels
tab("_debug_page_index")
w._fit_action.trigger()                       # Ctrl+0
app.processEvents()

w._fev_view_action.trigger()                  # Failure Effects
app.processEvents()
_fev_ids = {b.name: bid for bid, b in w._fev.model.blocks_by_id.items()}
for _name in ("Gen_A", "Mains", "Gen_A", "Mains", "Mains"):
    w._on_fev_target_clicked(_fev_ids[_name], "click")
    app.processEvents()
w._fev_inspector_dock.raise_()
_settle(0.3)
shot("hospital3-fev")
w._fev_view_action.trigger()                  # leave the view
app.processEvents()


def _spf_shot(dlg):
    dlg.show()
    _settle(0.3)
    dlg.grab().save(os.path.join(IMG, "hospital3-spf.png"), "PNG")
    print("shot hospital3-spf")
    return 0


_dialogs_mod.exec_dialog = _spf_shot
w._spof_action.trigger()                      # Results > Single-Point Failures
_dialogs_mod.exec_dialog = _exec_dialog
app.processEvents()


# 96-99. ch-capstone: Hospital4, the theatres' supply as built (N). The
# diagram as loaded; the Debug tab, Run to 1321
# hours and one Step: the mains fails at 1,321.112 h of trial 1 and the
# battery takes the theatres (the system yellow, not red). The stepped
# session is then ended (as Terminate does, without its partial results)
# and the model's 1,000 trials run on 4 cores (any count above one gives
# the same numbers; about a minute): the Drivers tab, the Results panel
# alone, made tall; What If with the spare and the two ceilings (1,000
# paired trials on 4 cores, about 4 minutes).
w.reset_layout()
_settle(0.3)
w._advisor_dock.hide()
app.processEvents()
load("Hospital4")
shot("hospital4-loaded")
tab("_debug_page_index")
w._run_to_time_spin.setValue(1321)
app.processEvents()
w._run_to_action.trigger()           # More Steps > Run to 1321 hours...
app.processEvents()
w._step_action.trigger()             # F6: the bus dark, the battery on
app.processEvents()
w._live_log_panel.tree.scrollToBottom()
app.processEvents()
shot("hospital4-ride-through")
w._end_step_session()
w.reset_layout()
tab("_simulate_page_index")
_settle(0.5)
run_cores(4, timeout=3600)
w._advisor_dock.hide()
_tabs = w._results._tabs
w._results_dock.raise_()
w.resizeDocks([w._results_dock], [780], _Qt.Orientation.Vertical)
_tabs.setCurrentIndex(next(i for i in range(_tabs.count())
                           if _tabs.tabText(i) == "Drivers"))
_settle(1)
w._results_dock.grab().save(os.path.join(IMG, "hospital4-drivers.png"), "PNG")
print("shot hospital4-drivers")
tab("_analyse_page_index")
_wif = w._open_whatif_dialog()
for _name, _change in (
        ("Spare transformer", ["expression:IPS_delivery=0"]),
        ("N+1 ceiling: perfect UPS", ["block:UPS.fail_params=999999999"]),
        ("2N ceiling: perfect feeder and board",
         ["block:Feeder.fail_params=999999999",
          "block:Theatre_DB.fail_params=999999999"])):
    _wif.add_scenario(_name, _change)
import time as _t96  # noqa: E402
import __main__ as _m96  # noqa: E402
_main96 = _m96.__dict__.pop("__file__", None)
_chosen96 = _cores.chosen
_cores.chosen = lambda: 4
try:
    _wif.start()
    _settle(1)
    _deadline96 = _t96.monotonic() + 3600
    while (_t96.monotonic() < _deadline96 and _wif._job is not None
           and not _wif._job.done):
        app.processEvents()
        _t96.sleep(0.1)
    _settle(1)
finally:
    _cores.chosen = _chosen96
    if _main96 is not None:
        _m96.__file__ = _main96
_settle(0.5)
_wif.grab().save(os.path.join(IMG, "hospital4-whatif.png"), "PNG")
print("shot hospital4-whatif")
_wif.close()
w._give_canvas_room(force=True)

# 100-102. ch-events: Hospital5Lead, today's plant on one mains failure
# (two events, drawn at hour 0 of each trial; a timed run lasts its 1 h).
# The diagram with Start_Lead selected and the Inspector's General tab
# (Success probability); then the model's 10,000 trials on one core
# (about 6 s), the Overview; then Hospital5 (the 20-year model) with the
# ATS selected and its Deps tab (Dependent on Mains, Nothing 99.8 %,
# Failure 0.2 %), cropped to the Inspector.
w.reset_layout()
_settle(0.3)
w._advisor_dock.hide()
app.processEvents()
load("Hospital5Lead")
v = w._diagram_dock.view
_ev = next(eid for eid in v.events if v.events[eid].name == "Start_Lead")
v.scene().clearSelection()
v._event_items[_ev].setSelected(True)
_settle(1.0)        # the Inspector follows the selection on a timer
_tabs = w._inspector._tabs
_tabs.setCurrentIndex(0)
_settle(0.5)
shot("hospital5lead-event")
v.scene().clearSelection()
run(timeout=600)
_settle(0.5)
shot("hospital5lead-results")
w._give_canvas_room(force=True)
load("Hospital5")
v = w._diagram_dock.view
_ats = next(bid for bid in v.blocks if v.blocks[bid].name == "ATS")
v.scene().clearSelection()
v._block_items[_ats].setSelected(True)
_settle(1.0)
_tabs = w._inspector._tabs
_tabs.setCurrentIndex(next(i for i in range(_tabs.count())
                           if "Deps" in _tabs.tabText(i)))
_settle(0.5)
_full = w.grab()
_left = w._inspector.mapTo(w, QPoint(0, 0)).x()
_top = w._inspector.mapTo(w, QPoint(0, 0)).y()
_insp = _full.copy(_left, _top, w._inspector.width(), w._inspector.height())
_insp.save(os.path.join(IMG, "hospital5-deps.png"), "PNG")
print("shot hospital5-deps")
v.scene().clearSelection()

# 103-106. ch-phasing: Airliner1, one regional airliner flight after
# flight (a turnaround and seven flight phases; 20 trials of 1,000
# flights). The Phases window on its Nodes tab (Hyd_Need: Linked at the
# gate, k=3 in Taxi_Out, ...); the model's 20 trials on one core (about
# 10 s), Tables > Summary (Reliability, Conditional reliability); then
# Airliner1Relief (taxi out 2 of 3) with Hyd_2 out of service (Cut), run
# (about 10 s), Tables > Summary; then the exact solver on it: Ignore
# Repairs, Phase 7. Landing, Mission time 1.65 h (0.998901).
from raptor.gui.ui.phasing_dialog import PhasingDialog  # noqa: E402
from raptor.gui.ui import diagram_out_of_service as _oos103  # noqa: E402
from raptor.gui.ui.analytic_dialog import open_analytic_dialog as _exact103  # noqa: E402
w.reset_layout()
_settle(0.3)
w._advisor_dock.hide()
app.processEvents()
load("Airliner1")
_ph = PhasingDialog(w)
_ph.resize(1100, 520)
_ph.show()
_ph._tabs.setCurrentIndex(_ph._kinds.index("node"))
_nt = _ph._tables["node"]
_nt.setCurrentCell(next(r for r in range(_nt.rowCount())
                        if _nt.item(r, 0).text().startswith("Hyd_Need")), 3)
_settle(0.5)
_ph.grab().save(os.path.join(IMG, "airliner1-phases.png"), "PNG")
print("shot airliner1-phases")
_ph.reject()
_settle(0.3)
run(timeout=600)
w._advisor_dock.hide()
_tabs = w._results._tabs
_tabs.setCurrentIndex(next(i for i in range(_tabs.count())
                           if _tabs.tabText(i) == "Tables"))
_settle(0.8)
w._results_dock.grab().save(os.path.join(IMG, "airliner1-summary.png"), "PNG")
print("shot airliner1-summary")
_tabs.setCurrentIndex(0)
w._give_canvas_room(force=True)
load("Airliner1Relief")
v = w._diagram_dock.view
_h2 = next(bid for bid in v.blocks if v.blocks[bid].name == "Hyd_2")
_oos103.set_states(v, [("block", _h2)], "cut")    # Out of Service > Cut
_settle(0.3)
run(timeout=600)
w._advisor_dock.hide()
_tabs.setCurrentIndex(next(i for i in range(_tabs.count())
                           if _tabs.tabText(i) == "Tables"))
_settle(0.8)
# Room for the whole table under the out-of-service banner.
w.resizeDocks([w._results_dock], [460], _Qt.Orientation.Vertical)
_settle(0.5)
shot("airliner1relief-cut-summary")
w._give_canvas_room(force=True)
_tabs.setCurrentIndex(0)
_exact = _exact103(w)
_exact.resize(960, 760)
_exact._ignore.setChecked(True)                   # Ignore: Repairs
_exact._phase.setCurrentIndex(_exact._phase.findData(7))   # 7. Landing
_exact._at.setValue(1.65)
_exact.compute()
_exact.wait_for_result()
_exact.show_tab(_exact._tab_summary)
_settle(0.5)
_exact.grab().save(os.path.join(IMG, "airliner1relief-exact.png"), "PNG")
print("shot airliner1relief-exact")
_exact.close()
_oos103.set_states(v, [("block", _h2)], None)
w._give_canvas_room(force=True)

# 107-109. ch-capstone-flight: Airliner2, the twin airliner with its
# electrical, hydraulic and flight-computer systems (a turnaround and
# eight flight phases; 50 trials of 1,000 flights). The diagram, drawn
# by `raptor render`; the Phases window on its Nodes tab (Power_Need k=1 at the
# gate, k=3 at Pushback, k=2 in the flight, k=1 in Taxi_In); then Gen_1
# out of service (Cut) and the exact solver: Ignore Repairs, Phase 8.
# Landing, Mission time 1.7 h, Standby treated as fully in service,
# Dependencies as up (0.997893).
from raptor.gui.ui.phasing_dialog import PhasingDialog as _Ph107  # noqa: E402
from raptor.gui.ui import diagram_out_of_service as _oos107  # noqa: E402
from raptor.gui.ui.analytic_dialog import open_analytic_dialog as _exact107  # noqa: E402
w.reset_layout()
_settle(0.3)
w._advisor_dock.hide()
app.processEvents()
load("Airliner2")
# The diagram at a readable size: the canvas shot of the row is too small.
import subprocess  # noqa: E402
subprocess.run([sys.executable, "-m", "raptor.cli", "render",
                os.path.join(MODELS, "Airliner2.rbds"),
                "-o", os.path.join(IMG, "airliner2-diagram.png")], check=True)
print("shot airliner2-diagram")
_ph = _Ph107(w)
_ph.resize(1340, 560)
_ph.show()
_ph._tabs.setCurrentIndex(_ph._kinds.index("node"))
_nt = _ph._tables["node"]
_nt.setCurrentCell(next(r for r in range(_nt.rowCount())
                        if _nt.item(r, 0).text().startswith("Power_Need")), 3)
_settle(0.5)
_ph.grab().save(os.path.join(IMG, "airliner2-phases.png"), "PNG")
print("shot airliner2-phases")
_ph.reject()
_settle(0.3)
v = w._diagram_dock.view
_g1 = next(bid for bid in v.blocks if v.blocks[bid].name == "Gen_1")
_oos107.set_states(v, [("block", _g1)], "cut")    # Out of Service > Cut
_settle(0.3)
_exact = _exact107(w)
_exact.resize(960, 760)
_exact._ignore.setChecked(True)                   # Ignore: Repairs
_exact._phase.setCurrentIndex(_exact._phase.findData(8))   # 8. Landing
_exact._at.setValue(1.7)
_exact._standby.setCurrentIndex(_exact._standby.findData("active"))
_exact._dependencies.setCurrentIndex(_exact._dependencies.findData("up"))
_exact.compute()
_exact.wait_for_result()
_exact.show_tab(_exact._tab_summary)
_settle(0.5)
_exact.grab().save(os.path.join(IMG, "airliner2-gen1-exact.png"), "PNG")
print("shot airliner2-gen1-exact")
_exact.close()
_oos107.set_states(v, [("block", _g1)], None)
w._give_canvas_room(force=True)

# 110-112. ch-model-management: Hillside (WindFarm9 with the funded
# call-out, rate:Crew_response=9, as ch-cli makes it) saved as
# Hillside.rbdz in a scratch folder. 200 trials on 8 cores (= `raptor run
# -n 200 -j 2`: CWA 0.977454, check_numbers); the Save Version window for
# the board's version, label and description typed and the results
# ticked; then the 2027 Q1 data pack (the 12 Pitch_NN Failure Param 1 set
# to 3500 in the Data Tables, results cleared first), 200 trials again
# (0.976442) and a second version; Version History with the board's
# version selected (its preview lists the 12 pitch rows); the Share-safe
# Copy window with Replace element and hierarchy names cleared, as the
# chapter decides. Nothing is written outside the scratch folder.
from raptor.gui.ui import save_version_dialog as _svd110  # noqa: E402
from raptor.gui.ui import dialogs as _dlg110  # noqa: E402
from raptor.gui.ui.project_health_dialog import ShareSafeDialog as _Share110  # noqa: E402
from PySide6.QtWidgets import QLineEdit as _LineEdit110  # noqa: E402
from PySide6.QtWidgets import QTableWidgetSelectionRange as _Range110  # noqa: E402
from raptor.core.fileio import version_edits as _vedits110  # noqa: E402
import datetime as _datetime110  # noqa: E402


class _Clock110(_datetime110.datetime):
    """The versions' clock, fixed so that the pictures repeat: each call
    is one minute after the last, from 12 April 2027, 09:00 UTC."""
    _next = [_datetime110.datetime(2027, 4, 12, 9, 0, tzinfo=_datetime110.timezone.utc)]

    @classmethod
    def now(cls, tz=None):
        t = cls._next[0]
        cls._next[0] = t + _datetime110.timedelta(minutes=1)
        return t.astimezone(tz) if tz else t.replace(tzinfo=None)


_vedits110.datetime = _Clock110
# The window shows local times: UTC here, so that every machine agrees.
import time as _time110  # noqa: E402
_tz110 = os.environ.get("TZ")
os.environ["TZ"] = "UTC"
_time110.tzset()
w.reset_layout()
_settle(0.3)
w._advisor_dock.hide()
app.processEvents()
_dir110 = tempfile.mkdtemp(prefix="raptor-hillside-")
_src110 = os.path.join(_dir110, "Hillside.rbds")
_zip110 = os.path.join(_dir110, "Hillside.rbdz")
subprocess.run([sys.executable, "-m", "raptor.cli", "set",
                os.path.join(MODELS, "WindFarm9.rbds"), "rate:Crew_response=9",
                "-o", _src110], check=True)
w._load_into_app(load_rbds(_src110), _src110)
w._clear_results_action.trigger()
w._give_canvas_room(force=True)
_settle(0.5)
# File > Save As, type RAPTOR Studio Models and Results (*.rbdz).
_files110 = QFileDialog.selectedFiles
QFileDialog.selectedFiles = lambda self: [_zip110]
try:
    w._save_file_as(".rbdz")
finally:
    QFileDialog.selectedFiles = _files110
_settle(0.3)
trials(200)
_versions110 = [
    ("Board approval: 9 h call-out",
     "The model the board approved: priority call-out, mean crew wait "
     "9 h. 200 trials: delivered capacity fraction 0.97745."),
    ("2027 Q1 data pack",
     "Pitch mean life 3,500 h from 90 faults in three years. 200 trials: "
     "delivered capacity fraction 0.97644."),
]
_ask110 = _svd110.ask_save_version


def _save_version110(picture=None):
    """File > Save Version Now: type the label and description, tick the
    results, press Save Version (the dialog, shot when asked). Its lists
    hang on the function, so that a later group can run alone."""
    label, text = _save_version110.versions.pop(0)

    def ask(parent, **kw):
        dlg = _svd110.SaveVersionDialog(parent, **kw)
        dlg.label_edit.setText(label)
        dlg.description_edit.setPlainText(text)
        dlg.results_box.setChecked(True)
        if picture:
            dlg.show()
            dlg.results_box.setFocus()      # no blinking text caret
            _dialog_shot(dlg, picture)
        choice = dlg.choice()
        dlg.close()
        dlg.deleteLater()
        return choice
    _svd110.ask_save_version = ask
    try:
        hist = w._history_dialog()
        hist.show()
        _settle(0.5)
        hist._snapshot_now()
        _settle(0.5)
        print("version:", hist._note.text())   # Saved ... — with results
        hist.close()
        hist.deleteLater()
    finally:
        _svd110.ask_save_version = _save_version110.ask


_save_version110.versions = _versions110
_save_version110.ask = _ask110

w._save_file()      # Save, at the Unsaved Changes question of F5
run_cores(8, timeout=1800)
w._advisor_dock.hide()
print("dirty before the version:", w._dirty)
_save_version110("hillside-save-version")
# The data pack: Data Tables, Whole model, Edit all levels, Name filter
# Pitch*, the 12 rows selected, Failure Param 1 = 3500 (one undo step).
w._clear_results_action.trigger()
_dt110 = w._data_tables
w._data_tables_dock.show()
w._data_tables_dock.raise_()
_dt110._tabs.setCurrentWidget(_dt110._blocks_table)
_dt110._whole_box.setChecked(True)
_dt110._edit_all_box.setChecked(True)
_settle(0.5)
_bar110 = _dt110._filter_bars[_dt110._blocks_table]
_bar110.set_shown(True)
_bar110._editors[0].setText("Pitch*")
_bar110.apply()
_settle(0.5)
_t110 = _dt110._blocks_table
_rows110 = [r for r in range(_t110.rowCount()) if not _t110.isRowHidden(r)]
_t110.clearSelection()
_t110.setCurrentCell(_rows110[0], 0)
_t110.setRangeSelected(_Range110(_rows110[0], 0, _rows110[-1], 0), True)
_settle(0.3)
_rows_ask110 = _dlg110.ask_apply_to_rows
_dlg110.ask_apply_to_rows = lambda parent, n: (True, False)   # Change 12 rows
try:
    _ed110 = _t110.cellWidget(_rows110[0], 3).findChild(_LineEdit110)
    _ed110.setText("3500")
    _ed110.editingFinished.emit()
    _settle(0.8)
finally:
    _dlg110.ask_apply_to_rows = _rows_ask110
print("edit:", w._undo_stack.undoText())
_bar110.clear()
_bar110.set_shown(False)
_dt110._edit_all_box.setChecked(False)
_dt110._whole_box.setChecked(False)
w._results_dock.raise_()
w._save_file()
run_cores(8, timeout=1800)
w._advisor_dock.hide()
_save_version110()
# File > Version History, the board's version selected.
_hist110 = w._history_dialog()
_hist110.resize(1100, 600)
_hist110.show()
_settle(0.5)
_hist110._list.setCurrentRow(2)
_settle(0.8)
_dialog_shot(_hist110, "hillside-history")
_hist110.close()
_hist110.deleteLater()
# File > Print and Export > Share-safe Copy, names kept.
_share110 = _Share110(w, os.path.join(_dir110, "shared-model.rbds"),
                      source=_zip110)
_share110._names.setChecked(False)
_share110.show()
_dialog_shot(_share110, "hillside-share-safe")
_share110.reject()
_vedits110.datetime = _datetime110.datetime
if _tz110 is None:
    os.environ.pop("TZ", None)
else:
    os.environ["TZ"] = _tz110
_time110.tzset()
w._give_canvas_room(force=True)

# 113-115. ch-capstone-solar: SolarFarm1, the desert plant with central
# inverters (ten power stations, day and night phases, one year, 100
# trials). Station_01's diagram, drawn by `raptor render --level 101`;
# then Analyse > Sweep... on 8 cores (any count above 1 gives the numbers
# of `raptor run -j 2`, check_numbers): Rate @Inverter_response from 12
# to 72 in 6 values, then Rate @Clean_interval from 168 to 672 in 4
# values, 100 trials each, the Delivered capacity fraction and Grand
# total columns ticked and Reliability, MTBDE, MDT and System failures
# unticked, so the table shows Value, Availability, Delivered capacity
# fraction and Grand total without scrolling. Plot shows the Delivered
# capacity fraction (response) and the Grand total (cleaning), as the
# chapter's steps say. About 6 and 4 runs of about 25 s each on 8 cores.
from raptor.gui.ui.batch_dialogs import SweepDialog as _Sweep113  # noqa: E402
from PySide6.QtWidgets import QSplitter as _Split113  # noqa: E402
w.reset_layout()
_settle(0.3)
w._advisor_dock.hide()
app.processEvents()
load("SolarFarm1")
subprocess.run([sys.executable, "-m", "raptor.cli", "render",
                os.path.join(MODELS, "SolarFarm1.rbds"), "--level", "101",
                "-o", os.path.join(IMG, "solarfarm1-station.png")], check=True)
print("shot solarfarm1-station")
for _rate113, _lo113, _hi113, _n113, _name113, _plot113 in (
        ("@Inverter_response", 12, 72, 6, "solarfarm1-response-sweep",
         "Capacity_Weighted_Availability"),
        ("@Clean_interval", 168, 672, 4, "solarfarm1-clean-sweep",
         "Grand_Total")):
    _sw113 = _Sweep113(w)
    _sw113.resize(1180, 640)
    assert _sw113.select(_rate113), _rate113
    _sw113._from.setValue(_lo113)
    _sw113._to.setValue(_hi113)
    _sw113._points.setValue(_n113)
    _sw113._trials.setValue(100)
    for _m113 in ("Reliability", "MTBDE", "MDT", "System_Failures"):
        _sw113._toggle_table_metric(_m113, False)   # Columns…, unticked
    _sw113._toggle_table_metric("Capacity_Weighted_Availability", True)
    _sw113._toggle_table_metric("Grand_Total", True)
    _at113 = _sw113._metric.findData(_plot113)
    assert _at113 >= 0, _plot113
    _sw113._metric.setCurrentIndex(_at113)            # Plot
    _sw113.findChild(_Split113).setSizes([680, 500])
    _sw113.show()
    _study(_sw113, _sw113._start, timeout=1800)
    _sw113._show_results()
    _dialog_shot(_sw113, _name113)
    _sw113.close()
w._give_canvas_room(force=True)

if CHECK:
    stale = []
    for name in sorted(os.listdir(IMG)):
        if not name.lower().endswith(".png"):
            continue
        produced = os.path.join(IMG, name)
        committed = os.path.join(COMMITTED_IMG, name)
        if (not os.path.isfile(committed)
                or open(produced, "rb").read() != open(committed, "rb").read()):
            stale.append(name)
    if stale:
        print(f"capture_screens.py: {len(stale)} stale screenshot(s): "
              + ", ".join(stale), file=sys.stderr)
        sys.exit(1)
    print("capture_screens.py: OK -- every committed screenshot matches a "
          "fresh capture.")
else:
    print("done")
