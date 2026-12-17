"""Active phase chip beside the system status swatch (all live paths)."""
from __future__ import annotations

import time
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QApplication

from raptor.core.engine.system_status import MissionStatus
from raptor.core.fileio.rbd import load_rbd
from raptor.gui.ui.main_window import MainWindow

pytestmark = pytest.mark.gui

PHASING1 = "tests/golden/Phasing1/input.rbd"
PHASING3 = "tests/golden/FevPhasing3/input.rbd"


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def win(qapp):
    w = MainWindow()
    w.resize(1500, 900)
    w.show()
    w._load_into_app(load_rbd(PHASING1), PHASING1)
    qapp.processEvents()
    w._dirty = False
    yield w
    if w._step_continue_state is not None:
        w._discard_step_continue()
        w._wait_step_continue(10.0)
    w._run_in_progress = False
    w._dirty = False
    w.close()


def _wait_for_continue(w, qapp, seconds=20.0):
    deadline = time.monotonic() + seconds
    while w._step_continue_state is not None and time.monotonic() < deadline:
        qapp.processEvents()
        time.sleep(0.01)
    qapp.processEvents()
    assert w._step_continue_state is None


def test_the_phase_chip_sits_immediately_beside_the_system_swatch(win):
    win._update_phase_labels(SimpleNamespace(
        current_phase=2, term_counter=0,
        mission_status=MissionStatus.MISSION))
    layout = win._live_status.layout()
    assert win._system_swatch.parent() is win._live_status
    assert win._phase_label.parent() is win._live_status
    assert win._mission_label.parent() is win._live_status
    assert layout.indexOf(win._phase_label) == \
        layout.indexOf(win._system_swatch) + 1
    assert not win._phase_label.isHidden()
    assert win._phase_label.text() == "Phase 2/3 · D076-150_Orbit"
    assert win._phase_label.accessibleName() == "Active phase"
    assert win._mission_label.text() == "MISSION"
    width = win._phase_label.width()
    win._update_phase_labels(SimpleNamespace(
        current_phase=1, term_counter=0,
        mission_status=MissionStatus.NON_MISSION))
    assert win._mission_label.text() == "Nonmission"
    assert win._phase_label.width() == width, "phase cell width stays fixed"
    assert win._phase_label.text().startswith("Phase 1/3 · ")


def test_step_updates_the_phase_chip_including_mission_flag(win, qapp):
    win._on_step()
    qapp.processEvents()
    session = win._step_session
    assert session is not None
    idx = int(session.cascade.system_state.current_phase)
    assert not win._phase_label.isHidden()
    assert win._phase_label.text().startswith(f"Phase {idx}/3 · ")
    assert win._mission_label.text() in ("MISSION", "Nonmission")
    # A status message (event narration) must not hide the phase chip:
    # it lives outside the hideable summary readouts.
    assert win.step_status_text()
    win._hide_summary_while_stepping(True)
    assert not win._phase_label.isHidden()
    assert not win._system_swatch.isHidden()
    # Stepping across a phase boundary updates the chip.
    target = idx + 1
    for _ in range(2000):
        if session is None or not win._step_session:
            break
        win._on_step()
        session = win._step_session
        if session is None:
            break
        if int(session.cascade.system_state.current_phase) >= target:
            break
    if session is not None and win._step_session is session:
        idx = int(session.cascade.system_state.current_phase)
        assert win._phase_label.text().startswith(f"Phase {idx}/3 · ")
    win._invalidate_step_session()
    qapp.processEvents()
    assert win._phase_label.isHidden()


def test_continue_updates_the_phase_chip_while_running(win, qapp, monkeypatch):
    import raptor.gui.ui.step_mixin as step_mod
    from raptor.core.debug.advance import AdvanceResult

    def held(session, policy, on_step=None):
        # Move the run into phase 2 (a mission phase), report it, then
        # wait for Pause like a long run would.
        ss = session.cascade.system_state
        ss.current_phase = 2
        ss.mission_status = MissionStatus.MISSION
        if on_step is not None:
            on_step(session)
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            if policy.stop_event is not None and policy.stop_event.is_set():
                break
            time.sleep(0.005)
        return AdvanceResult(
            "cancelled", runtime=policy.runtime, time=session.time,
            run=session.run_index + 1, entries=0)

    monkeypatch.setattr(step_mod, "advance", held)
    win._on_step_continue()
    deadline = time.monotonic() + 5.0
    while win._phase_label.text() != "Phase 2/3 · D076-150_Orbit" \
            and time.monotonic() < deadline:
        qapp.processEvents()
        win._step_continue_poll_tick()
        time.sleep(0.01)
    assert not win._phase_label.isHidden()
    assert win._phase_label.text() == "Phase 2/3 · D076-150_Orbit"
    assert win._mission_label.text() == "MISSION"
    win._discard_step_continue()
    _wait_for_continue(win, qapp)
    assert win._phase_label.isHidden()


def test_fev_phase_arrows_update_the_chip_and_leaving_clears_it(qapp):
    w = MainWindow()
    w.resize(1500, 900)
    w.show()
    w._load_into_app(load_rbd(PHASING3), PHASING3)
    qapp.processEvents()
    try:
        assert w._enter_fev()
        qapp.processEvents()
        assert not w._phase_label.isHidden()
        assert w._phase_label.text().startswith("Phase 1/5 · ")
        assert w._mission_label.text() == "MISSION"
        w._on_fev_phase_next()
        qapp.processEvents()
        assert w._phase_label.text().startswith("Phase 2/5 · ")
        # Phase 5 of this fixture is non-mission.
        for _ in range(3):
            w._on_fev_phase_next()
        qapp.processEvents()
        assert w._phase_label.text().startswith("Phase 5/5 · ")
        assert w._mission_label.text() == "Nonmission"
        w._leave_fev()
        qapp.processEvents()
        assert w._phase_label.isHidden()
        assert w._mission_label.isHidden()
    finally:
        w._dirty = False
        w.close()


def test_a_model_without_phases_never_shows_the_chip(qapp):
    w = MainWindow()
    w.show()
    w._load_into_app(load_rbd("tests/golden/TwoBlockRedundancy/input.rbd"),
                     "tests/golden/TwoBlockRedundancy/input.rbd")
    qapp.processEvents()
    try:
        w._update_phase_labels(SimpleNamespace(
            current_phase=1, term_counter=0,
            mission_status=MissionStatus.MISSION))
        assert w._phase_label.isHidden()
        assert w._mission_label.isHidden()
    finally:
        w._dirty = False
        w.close()
