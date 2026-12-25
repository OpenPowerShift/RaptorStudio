"""Run seed and per-block random streams (#292)."""
from __future__ import annotations

import json
import time

import pytest
from PySide6.QtWidgets import QApplication

from raptor.core import run_experiment as rx
from raptor.core.edit import own_streams as osx

MODEL = "new_docs/models/Espresso1.rbds"


# -- the seed in the run settings -------------------------------------------------

def test_the_default_is_raptor_7s_fixed_table():
    exp = rx.defaults()
    assert exp["seed_mode"] == "fixed" and rx.resolve_seed(exp) == 0
    assert rx.seed_words(exp) == "Raptor 7 seeds"


def test_a_number_is_used_and_a_new_seed_is_drawn_each_time():
    assert rx.resolve_seed({"seed_mode": "number", "seed": 1234}) == 1234
    new = {"seed_mode": "new"}
    draws = {rx.resolve_seed(new) for _ in range(5)}
    assert len(draws) > 1 and all(0 < d <= rx.SEED_MAX for d in draws)


def test_hand_edited_seeds_are_tidied():
    exp = rx.normalise({"seed_mode": " NUMBER ", "seed": "-5"})
    assert exp["seed_mode"] == "number" and exp["seed"] == 0
    assert rx.normalise({"seed_mode": "dice"})["seed_mode"] == "fixed"
    assert rx.normalise({"seed": 2**40})["seed"] == rx.SEED_MAX


def test_a_fixed_seed_is_not_written_to_the_file(tmp_path):
    from raptor.core.fileio.rbds import load_rbds, save_rbds
    rbd = load_rbds(MODEL)
    save_rbds(rbd, str(tmp_path / "plain.rbds"))
    doc = json.loads((tmp_path / "plain.rbds").read_text())
    assert "seed_mode" not in doc["experiment"]
    assert "seed" not in doc["experiment"]
    rbd.experiment = rx.normalise({**rbd.experiment, "seed_mode": "number",
                                   "seed": 99})
    save_rbds(rbd, str(tmp_path / "seeded.rbds"))
    back = load_rbds(str(tmp_path / "seeded.rbds"))
    assert (back.experiment["seed_mode"], back.experiment["seed"]) == (
        "number", 99)


def test_the_manifest_records_the_seed_used():
    m = rx.manifest({"seed_mode": "new"}, model_hash="h", model_name="m",
                    seed=4321)
    assert m["seed"] == 4321 and "Number 4321" in m["seed_strategy"]
    fixed = rx.manifest({}, model_hash="h", model_name="m")
    assert fixed["seed"] == 0 and "Raptor 7" in fixed["seed_strategy"]


def test_the_api_uses_a_saved_number_seed(tmp_path):
    from raptor.api.run import run as run_model
    from raptor.api.workspace import Workspace
    from raptor.core.fileio.rbds import load_rbds
    ws = Workspace(str(tmp_path))
    rbd = load_rbds(MODEL)
    rbd.experiment = rx.normalise({**rbd.experiment, "seed_mode": "number",
                                   "seed": 42})
    mid = ws.register_model(rbd, name="seeded")["model_id"]
    assert run_model(ws, mid, num_runs=3).seed == 42
    rbd2 = load_rbds(MODEL)
    rbd2.experiment = rx.normalise({**rbd2.experiment, "seed_mode": "new"})
    mid2 = ws.register_model(rbd2, name="new")["model_id"]
    assert run_model(ws, mid2, num_runs=3).seed == 0, (
        "New is a GUI setting: a study's variants must stay paired")


# -- own streams ------------------------------------------------------------------

def test_there_is_room_for_49_blocks():
    """110 seed-table entries, 11 used by System streams A..K, two a block."""
    assert osx.capacity(osx.DEFAULT_SYS_STREAMS) == 49


def test_free_streams_avoid_the_system_streams_and_ones_in_use():
    free = osx.free_streams([1, -2, 203], osx.DEFAULT_SYS_STREAMS)
    # 1 and 2 are used (an antithetic stream is its twin's mirror); 203 is
    # System stream C, seed entry 9, already a System entry.
    assert 1 not in free and 2 not in free
    assert not set(free) & set(osx.DEFAULT_SYS_STREAMS)
    assert free[0] == 3


def test_plan_keeps_unique_streams_and_reassigns_shared_ones():
    blocks = [(1, 203, 203), (2, 3, 4), (3, 3, 5), (4, 11, 12)]
    plan, unserved = osx.plan_all(blocks, [], osx.DEFAULT_SYS_STREAMS)
    assert unserved == 0
    assert 4 not in plan                      # 11/12: its own already
    assert set(plan) == {1, 2, 3}             # 2 and 3 share stream 3
    streams = [s for pair in plan.values() for s in pair] + [11, 12]
    assert len(streams) == len(set(streams))


def test_after_49_blocks_the_rest_use_the_common_stream():
    blocks = [(i, 203, 203) for i in range(1, 61)]
    plan, shared = osx.plan_all(blocks, [], osx.DEFAULT_SYS_STREAMS)
    assert len(plan) == 60 and shared == 11
    pairs = osx.stream_pairs(osx.DEFAULT_SYS_STREAMS)
    assert [plan[i] for i in range(1, 50)] == pairs
    assert {plan[i] for i in range(50, 61)} == {(203, 203)}


def test_a_pair_in_use_is_never_handed_out():
    """#719: two blocks on one independent stream draw the same numbers."""
    pairs = osx.stream_pairs(osx.DEFAULT_SYS_STREAMS)
    in_use = [pairs[0][0], -pairs[1][1]]        # one stream of each is enough
    chosen, shared = osx.assign(1, in_use, osx.DEFAULT_SYS_STREAMS)
    assert chosen == [pairs[2]] and shared == 0
    everything = [s for pair in pairs for s in pair]
    assert osx.assign(2, everything, osx.DEFAULT_SYS_STREAMS) == (
        [(203, 203)] * 2, 2)


def test_a_model_already_doubled_up_is_put_right():
    """A model separated before #719 was fixed has blocks on one pair."""
    blocks = [(i, *osx.stream_pairs(osx.DEFAULT_SYS_STREAMS)[i % 49])
              for i in range(60)]
    plan, _shared = osx.plan_all(blocks, [], osx.DEFAULT_SYS_STREAMS)
    final = [plan.get(bid, (f, r)) for bid, f, r in blocks]
    own = [pair for pair in final if pair != (203, 203)]
    assert len(own) == len(set(own)) == 49


def _sixty_equal_blocks():
    from raptor.api.build import build_from_spec, parallel
    spec = parallel(60)
    for block in spec["blocks"]:
        block.update(fdist=4, fparams=(100.0, 0.0, 0.0),
                     rdist=4, rparams=(10.0, 0.0, 0.0))
    spec["system"] = {"run_length": 1000.0, "num_runs": 1,
                      "termination": "TimeSim"}
    rbd = build_from_spec(spec, auto_layout=False)
    rbd.experiment = rx.normalise({"streams": "separate"})
    return rbd


def test_no_two_blocks_live_the_same_life_past_49_blocks():
    """The engine's own answer, not the planner's: with 60 equal blocks, two
    that failed at one moment would be drawing the same numbers (#719)."""
    from raptor.core.engine.runner import run_simulation
    [log] = run_simulation(_sixty_equal_blocks(), num_runs=1)
    first: dict[str, str] = {}
    for line in log:
        cells = line.split("\t")
        if len(cells) > 3 and cells[1].strip() == "Block" \
                and cells[3].strip() == "Failed":
            first.setdefault(cells[2].strip(), cells[0].strip())
    assert len(first) == 60
    assert len(set(first.values())) == 60


def test_separate_streams_for_a_run_work_on_a_copy():
    from raptor.core.fileio.rbds import load_rbds
    rbd = load_rbds(MODEL)
    assert osx.separated_for_run(rbd) is rbd, "the model's streams: as is"
    rows = rbd.sections["BLOCK_DATA"].rows
    before = [(r.get("FStream"), r.get("RStream")) for r in rows]
    rbd.experiment = {**(rbd.experiment or {}), "streams": "separate"}
    out = osx.separated_for_run(rbd)
    assert out is not rbd
    assert [(r.get("FStream"), r.get("RStream")) for r in rows] == before
    streams = [int(r[c]) for r in out.sections["BLOCK_DATA"].rows
               if int(r["ID"]) != 0 for c in ("FStream", "RStream")]
    assert len(streams) == len(set(streams))
    assert all(0 < s <= osx.MAX_INDEPENDENT for s in streams)
    assert osx.separated_for_run(out) is out, "twice changes nothing"


def test_the_streams_choice_is_tidied_and_saved_only_when_separate(tmp_path):
    from raptor.core.fileio.rbds import load_rbds, save_rbds
    assert rx.normalise({"streams": " Separate "})["streams"] == "separate"
    assert rx.normalise({"streams": "odd"})["streams"] == "model"
    rbd = load_rbds(MODEL)
    rbd.experiment = rx.normalise(rbd.experiment or {})
    path = tmp_path / "m.rbds"
    save_rbds(rbd, str(path))
    assert "streams" not in json.loads(path.read_text())["experiment"]
    rbd.experiment["streams"] = "separate"
    save_rbds(rbd, str(path))
    assert json.loads(path.read_text())["experiment"]["streams"] == "separate"
    assert load_rbds(str(path)).experiment["streams"] == "separate"


def test_the_cli_separates_block_streams_for_the_run(capsys):
    from raptor.cli.main import main
    args = ["run", MODEL, "-n", "3", "-f", "json"]
    assert main(args) == 0
    plain = json.loads(capsys.readouterr().out)
    assert main(args + ["--block-streams", "separate"]) == 0
    separate = json.loads(capsys.readouterr().out)
    assert separate["options"]["block_streams"] == "separate"
    assert plain["summary"] != separate["summary"]


def test_cli_seed_takes_a_number_or_new():
    import argparse

    from raptor.cli.common import seed_arg
    assert seed_arg("1234") == 1234
    assert 0 < seed_arg("new") <= rx.SEED_MAX
    with pytest.raises(argparse.ArgumentTypeError):
        seed_arg("-1")
    with pytest.raises(argparse.ArgumentTypeError):
        seed_arg("dice")


def test_the_cli_reports_the_seed_it_used(capsys):
    from raptor.cli.main import main
    assert main(["run", MODEL, "-n", "3", "--seed", "77"]) == 0
    assert "sequential streams, seed 77" in capsys.readouterr().out


def test_the_reproduce_hint_names_the_seed_everywhere():
    from raptor.api.run import streams_note
    note = streams_note({"streams": "parallel", "seed": 99})
    assert "--seed 99" in note and "seed=99" in note
    assert "Number 99" in note


# -- the window -------------------------------------------------------------------

def _wait(pred, seconds=90):
    app = QApplication.instance()
    end = time.monotonic() + seconds
    while not pred() and time.monotonic() < end:
        app.processEvents()
        time.sleep(0.02)
    app.processEvents()
    assert pred()


@pytest.fixture
def win(monkeypatch):
    from raptor.core.fileio.rbds import load_rbds
    from raptor.gui import cores
    from raptor.gui.ui import settings
    from raptor.gui.ui.main_window import MainWindow
    from raptor.gui.ui.own_streams_mixin import NEW_BLOCKS_KEY
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(cores, "chosen", lambda: 1)
    settings.set_value(NEW_BLOCKS_KEY, False)
    w = MainWindow()
    w._load_into_app(load_rbds(MODEL), MODEL)
    w._live_sim_action.setChecked(False)
    w._set_exp_field("trials", 4)
    yield w
    settings.set_value(NEW_BLOCKS_KEY, False)
    w._dirty = False
    w.close()


def _run(w):
    w._dirty = False
    w._on_run()
    _wait(lambda: not w._run_in_progress)
    # Snapshot the lines: the logs are an on-disk store now, replaced by the
    # next batch, and repr() would compare object identities, not draws.
    logs = w._results._event_logs
    return (w._results._manifest,
            [[str(line) for line in run] for run in logs])


@pytest.mark.gui
def test_the_seed_reaches_the_run_and_is_recorded(win):
    fixed_manifest, fixed_logs = _run(win)
    assert fixed_manifest["seed"] == 0
    win._set_exp_fields({"seed_mode": "number", "seed": 1234})
    seeded_manifest, seeded_logs = _run(win)
    assert seeded_manifest["seed"] == 1234
    assert seeded_logs != fixed_logs, "a different seed, different draws"
    _again, again_logs = _run(win)
    assert again_logs == seeded_logs, "the same seed repeats the run"


@pytest.mark.gui
@pytest.mark.parametrize("cores", [1, 4])
def test_a_gui_run_is_repeated_exactly_by_the_api(win, monkeypatch, cores,
                                                  tmp_path):
    """Seed N on C cores in the GUI == seed=N, workers=min(C, 2) in the
    API (CLI `--seed N -j ...`, MCP seed/workers): the same numbers."""
    from raptor.api.run import run as api_run
    from raptor.api.workspace import Workspace
    from raptor.core.fileio.rbds import load_rbds
    from raptor.gui import cores as gui_cores
    monkeypatch.setattr(gui_cores, "chosen", lambda: cores)
    win._set_exp_fields({"trials": 20, "seed_mode": "number", "seed": 1234})
    _run(win)
    gui = [ln for ln in win._results._final_lines if "Availability " in ln]
    ws = Workspace(str(tmp_path))
    mid = ws.register_model(load_rbds(MODEL), name="m")["model_id"]
    result = api_run(ws, mid, num_runs=20, workers=min(cores, 2), seed=1234)
    api = [ln for ln in result.final_results.splitlines()
           if "Availability " in ln]
    assert gui and gui == api


@pytest.mark.gui
def test_a_new_seed_is_shown_so_the_run_can_be_repeated(win):
    win._set_exp_field("seed_mode", "new")
    manifest, _logs = _run(win)
    seed = manifest["seed"]
    assert seed > 0 and win._run_panel.last_seed == seed
    panel = win._run_panel
    panel._seed_mode.setCurrentIndex(panel._seed_mode.findData("number"))
    exp = win._current_experiment()
    assert (exp["seed_mode"], exp["seed"]) == ("number", seed)


@pytest.mark.gui
def test_the_seed_is_named_when_it_is_not_fixed(win):
    panel = win._run_panel
    assert "seed" not in panel.more_options_summary()
    win._set_exp_fields({"seed_mode": "number", "seed": 77})
    assert panel.more_options_summary().endswith("· seed 77")
    win._update_readiness()
    assert "seed 77" in panel._readiness.text()


@pytest.mark.gui
def test_studies_follow_the_seed(win):
    from raptor.gui.ui.analysis_dialog import study_seed
    assert study_seed(win) is None
    win._set_exp_fields({"seed_mode": "number", "seed": 5})
    assert study_seed(win) == 5


@pytest.mark.gui
def test_all_blocks_gives_every_block_a_pair_in_one_undo_step(
        win, monkeypatch):
    from raptor.gui.ui import dialogs
    asked = []

    def ask(_parent, _title, text, **kwargs):
        asked.append(text)
        return True

    monkeypatch.setattr(dialogs, "question_box", ask)
    view = win._diagram_dock.view
    before = {bid: (b.fail_stream, b.repair_stream)
              for bid, b in view.blocks.items()}
    win._give_blocks_own_streams()
    after = [(b.fail_stream, b.repair_stream) for b in view.blocks.values()]
    flat = [s for pair in after for s in pair]
    assert all(0 < s <= osx.MAX_INDEPENDENT for s in flat)
    assert len(flat) == len(set(flat))
    # #460: the confirmation states the work and the pair count.
    assert "3 block(s) will change" in asked[0]
    assert "49 stream pairs" in asked[0]
    assert "every changing block to have its own" in asked[0]
    assert "previous numbers" in asked[0]
    assert "Raptor 7 reproduces it" in asked[0]

    # A second run has nothing to do: no question, no undo step.
    monkeypatch.setattr(dialogs, "question_box", lambda *a, **k: pytest.fail(
        "asked although every block already has separate streams"))
    stack_count = view._stack.count()
    win._give_blocks_own_streams()
    assert win._statusbar.currentMessage() == (
        "Every block already has separate random streams")
    assert view._stack.count() == stack_count

    view._stack.undo()
    assert {bid: (b.fail_stream, b.repair_stream)
            for bid, b in view.blocks.items()} == before


@pytest.mark.gui
def test_all_hierarchies_separates_every_block_in_one_undo_step(
        monkeypatch):
    """#382: a model with hierarchies can separate every level at once,
    planning once so pairs are not handed out again per level."""
    from pathlib import Path
    from raptor.core.fileio.rbd import load_rbd
    from raptor.gui.ui import dialogs
    from raptor.gui.ui.main_window import MainWindow

    QApplication.instance() or QApplication([])
    path = (Path(__file__).resolve().parents[1]
            / "golden" / "HierarchyExample" / "input.rbd")
    w = MainWindow()
    w._load_into_app(load_rbd(str(path)), "hier.rbd")
    asked = []

    def ask(_parent, _title, text, **kwargs):
        asked.append(text)
        return True, True

    monkeypatch.setattr(dialogs, "question_box_with_check", ask)
    rows = w._rbd.sections["BLOCK_DATA"].rows
    before = {int(float(r["ID"])): (r.get("FStream"), r.get("RStream"))
              for r in rows if int(float(r.get("ID") or 0))}
    # More than one hierarchy level has a block: the test is about
    # off-level rows, not just the open canvas.
    assert len({r.get("ParentId") for r in rows
                if int(float(r.get("ID") or 0))}) > 1
    stack_before = w._diagram_dock.view._stack.count()
    w._give_blocks_own_streams()
    after = {int(float(r["ID"])): (r["FStream"], r["RStream"])
             for r in rows if int(float(r.get("ID") or 0))}
    assert after != before
    assert all(int(float(f)) > 0 and int(float(r)) > 0
               for f, r in after.values())
    # One user action, one undo step, covers every level.
    assert w._diagram_dock.view._stack.count() == stack_before + 1
    # #460: the confirmation states both scopes and the sharing count.
    assert "13 block(s) change" in asked[0]
    assert "3 hierarchy level(s)" in asked[0]
    assert "49 stream pairs" in asked[0]
    assert "On this level only:" in asked[0]

    # Nothing left to do anywhere: no question, no extra undo step.
    monkeypatch.setattr(dialogs, "question_box_with_check",
                        lambda *a, **k: pytest.fail(
                            "asked although every block already has streams"))
    w._give_blocks_own_streams()
    assert w._statusbar.currentMessage() == (
        "Every block already has separate random streams")
    assert w._diagram_dock.view._stack.count() == stack_before + 1

    w._diagram_dock.view._stack.undo()
    assert {int(float(r["ID"])): (r["FStream"], r["RStream"])
            for r in rows if int(float(r.get("ID") or 0))} == before
    w._dirty = False
    w.close()


@pytest.mark.gui
def test_pairs_used_on_another_level_are_not_handed_out(monkeypatch):
    """Two blocks on one pair draw the same numbers wherever they sit, so
    a pair used on a level that is not open is taken, both for *On this
    level only* and for a new block."""
    from pathlib import Path
    from raptor.core.fileio.rbd import load_rbd
    from raptor.gui.ui import dialogs
    from raptor.gui.ui.diagram_commands import _give_own_streams
    from raptor.gui.ui.main_window import MainWindow

    QApplication.instance() or QApplication([])
    path = (Path(__file__).resolve().parents[1]
            / "golden" / "HierarchyExample" / "input.rbd")
    w = MainWindow()
    w._load_into_app(load_rbd(str(path)), "hier.rbd")
    view = w._diagram_dock.view
    rows = [r for r in w._rbd.sections["BLOCK_DATA"].rows
            if int(float(r.get("ID") or 0))]
    off_level = [r for r in rows if int(float(r["ID"])) not in view.blocks]
    assert off_level and view.blocks
    # The other levels hold the pairs that would be handed out first.
    taken = set()
    for row, (fail, repair) in zip(
            off_level, osx.stream_pairs(
                osx.parse_sys_streams(None)), strict=False):
        row["FStream"], row["RStream"] = fail, repair
        taken |= {fail, repair}

    new = [{}]
    _give_own_streams(view, new)
    assert not taken & {int(v) for v in new[0].values()}, new

    monkeypatch.setattr(dialogs, "question_box_with_check",
                        lambda *a, **k: (True, False))
    w._give_blocks_own_streams()
    here = [s for b in view.blocks.values()
            for s in (int(b.fail_stream), int(b.repair_stream))]
    assert len(set(here)) == len(here)
    assert not taken & set(here)
    w._dirty = False
    w.close()


@pytest.mark.gui
def test_the_confirmation_counts_blocks_left_on_the_common_stream(monkeypatch):
    """#460: past the 49 pairs the dialog must say how many are left."""
    from pathlib import Path
    from raptor.core.fileio.rbd import load_rbd
    from raptor.gui.ui import dialogs
    from raptor.gui.ui.main_window import MainWindow

    QApplication.instance() or QApplication([])
    path = (Path(__file__).resolve().parents[1]
            / "golden" / "LadL8CEvents" / "input.rbd")
    w = MainWindow()
    w._load_into_app(load_rbd(str(path)), "large.rbd")
    asked = []

    def ask(_parent, _title, text, **kwargs):
        asked.append(text)
        return True, True

    monkeypatch.setattr(dialogs, "question_box_with_check", ask)
    w._give_blocks_own_streams()
    assert "7 on the common stream" in asked[0], asked[0]
    assert "49 stream pairs" in asked[0]
    assert "7 block(s) use the common stream" in w._statusbar.currentMessage()

    # A repeated run cannot separate further; say so rather than claim
    # every block has its own pair.
    monkeypatch.setattr(dialogs, "question_box_with_check",
                        lambda *a, **k: pytest.fail("asked with no work"))
    w._give_blocks_own_streams()
    assert "No further separation is possible" in w._statusbar.currentMessage()
    assert "7 block(s) still use" in w._statusbar.currentMessage()
    w._dirty = False
    w.close()


@pytest.mark.gui
def test_new_blocks_get_their_own_streams_while_the_preference_is_on(win):
    from raptor.gui.ui import settings
    from raptor.gui.ui.own_streams_mixin import NEW_BLOCKS_KEY
    view = win._diagram_dock.view
    win._set_own_streams_for_new_blocks(True)
    assert settings.get_bool(NEW_BLOCKS_KEY, False) is True
    bid = view.add_block("Fresh", 400.0, 400.0)
    block = view.blocks[bid]
    assert osx.has_own_streams(block.fail_stream, block.repair_stream)
    win._set_own_streams_for_new_blocks(False)
    bid2 = view.add_block("Plain", 500.0, 400.0)
    assert view.blocks[bid2].fail_stream == 203


@pytest.mark.gui
def test_separate_streams_is_on_data_bulk_edit_not_the_simulate_tab(win):
    from raptor.gui.command_table import COMMANDS
    ids = {spec.id for spec in COMMANDS}
    assert "data.own_streams" in ids
    assert not {"model.own_streams", "model.own_streams_new"} & ids
    assert not hasattr(win, "_streams_menu_action")
    assert win._own_streams_action.text() == "Separate Streams"


@pytest.mark.gui
def test_the_run_panel_streams_choice_is_saved_and_named(win):
    panel = win._run_panel
    assert "streams" not in panel.more_options_summary()
    panel._streams_mode.setCurrentIndex(
        panel._streams_mode.findData("separate"))
    assert win._current_experiment()["streams"] == "separate"
    assert panel.more_options_summary().endswith("separate block streams")
    # It has no SYSTEM_DATA column: a row -> experiment resync keeps it.
    win._set_exp_field("trials", 5)
    win._sync_settings_from_model()
    assert win._current_experiment()["streams"] == "separate"
    assert panel._streams_mode.currentData() == "separate"


@pytest.mark.gui
def test_separate_streams_for_the_run_leave_the_model_alone(win, tmp_path,
                                                           monkeypatch):
    """The run-time choice == the Bulk Edit command's numbers, without
    editing a block, and == the API's block_streams="separate"."""
    from raptor.api.run import run as api_run
    from raptor.api.workspace import Workspace
    from raptor.core.fileio.rbds import load_rbds
    from raptor.gui.ui import dialogs
    view = win._diagram_dock.view
    before = {bid: (b.fail_stream, b.repair_stream)
              for bid, b in view.blocks.items()}
    _m, model_logs = _run(win)
    win._set_exp_field("streams", "separate")
    _m, run_logs = _run(win)
    assert run_logs != model_logs
    assert {bid: (b.fail_stream, b.repair_stream)
            for bid, b in view.blocks.items()} == before
    gui = [ln for ln in win._results._final_lines if "Availability " in ln]
    ws = Workspace(str(tmp_path))
    mid = ws.register_model(load_rbds(MODEL), name="m")["model_id"]
    result = api_run(ws, mid, num_runs=4, workers=1, block_streams="separate")
    assert gui == [ln for ln in result.final_results.splitlines()
                   if "Availability " in ln]
    win._set_exp_field("streams", "model")
    monkeypatch.setattr(dialogs, "question_box", lambda *a, **k: True)
    win._give_blocks_own_streams()
    _m, edited_logs = _run(win)
    assert edited_logs == run_logs
