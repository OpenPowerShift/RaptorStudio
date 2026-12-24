"""The status bar's "approximately N left" estimate.

Pure estimator tests (no Qt) plus the label wiring on the real window.
The wording is a contract: hours or minutes for a long run, seconds for
a short one, no clock time under five minutes, and today/tomorrow spelled
out so an overnight batch cannot claim "12:30pm today" at 2am.
"""
from __future__ import annotations

import os
from datetime import datetime

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from raptor.gui.ui.run_eta import RunEstimate, format_eta  # noqa: E402

NOW = datetime(2026, 10, 26, 12, 0, 0)       # a Monday lunchtime


# -- not enough data ----------------------------------------------------

@pytest.mark.parametrize("done,total,elapsed", [
    (0, 10, 100.0),      # nothing finished
    (1, 10, 100.0),      # one run still includes the start-up cost
    (3, 3, 100.0),       # batch finished: nothing to estimate
    (3, 0, 100.0),       # no trials
    (3, 10, 0.5),        # not enough elapsed time
])
def test_no_estimate_until_the_average_means_something(done, total, elapsed):
    assert format_eta(done, total, elapsed, now=NOW) is None


# -- the wording --------------------------------------------------------

def test_hours_with_a_completion_clock():
    assert format_eta(10, 20, 3600.0, now=NOW) == (
        "Approximately 1 hr left, completion expected around 1:00pm today")


def test_half_hours_keep_one_decimal():
    assert format_eta(4, 16, 1800.0, now=NOW) == (
        "Approximately 1.5 hrs left, completion expected around 1:30pm today")


def test_minutes_with_a_completion_clock():
    # 10 done in 100 s, 90 to go -> 900 s = 15 minutes.
    assert format_eta(10, 100, 100.0, now=NOW) == (
        "Approximately 15 minutes left, completion expected around "
        "12:15pm today")


def test_seconds_are_seconds():
    # 10 done in 100 s, 14 of 24 to go -> 140 s = just over two minutes:
    # minutes, but still no clock time (under five minutes).
    assert format_eta(10, 24, 100.0, now=NOW) == (
        "Approximately 2 minutes left")
    # 2 s per run, 10 to go = 20 s.
    assert format_eta(10, 20, 20.0, now=NOW) == (
        "Approximately 20 seconds left")


def test_under_five_minutes_projects_no_clock():
    """Four minutes is inside the noise of a per-run average, so do not
    promise 12:04pm."""
    text = format_eta(10, 14, 100.0, now=NOW)     # 4 runs * 10 s = 40 s
    assert text == "Approximately 40 seconds left"
    assert "completion" not in text
    text = format_eta(10, 15, 100.0, now=NOW)     # 5 * 10 s -> 50 s
    assert "completion" not in text


def test_five_minutes_is_where_the_clock_starts():
    # 1 s per run, 300 to go = exactly five minutes.
    text = format_eta(10, 310, 10.0, now=NOW)
    assert text == ("Approximately 5 minutes left, completion expected "
                    "around 12:05pm today")


# -- overnight ----------------------------------------------------------

def test_an_overnight_run_says_tomorrow():
    late = datetime(2026, 10, 26, 23, 30, 0)
    # 2 s per run, 2700 to go = 1.5 hours -> 1:00am tomorrow.
    text = format_eta(10, 2710, 20.0, now=late)
    assert text == ("Approximately 1.5 hrs left, completion expected around "
                    "1:00am tomorrow")


def test_more_than_a_day_ahead_names_the_date():
    text = format_eta(1, 50, 1.0, now=NOW)      # treated as too little data
    assert text is None
    # 40 completed, 41 remaining at ~2 days per run?  Use a long batch:
    # 2 done in 2 s, 200000 to go -> ~2 days.
    text = format_eta(2, 200002, 2.0, now=NOW)
    assert "completion expected around" in text
    assert " on 28 Oct" in text


# -- pause bookkeeping --------------------------------------------------

def test_paused_time_does_not_inflate_the_estimate(monkeypatch):
    import raptor.gui.ui.run_eta as mod
    clock = [1000.0]
    monkeypatch.setattr(mod.time, "monotonic", lambda: clock[0])
    est = RunEstimate(started=1000.0)
    clock[0] = 1010.0                     # 10 s of work
    assert est.active_seconds() == 10.0
    est.pause()
    clock[0] = 1060.0                     # 50 s paused
    assert est.active_seconds() == 10.0
    est.resume()
    clock[0] = 1070.0                     # 10 s more work
    assert est.active_seconds() == 20.0


# -- the window's status message ----------------------------------------

@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_the_run_clock_carries_the_sentence_in_its_own_field(qapp):
    """The estimate has its own field at the end of the run clock, after
    the numbers, instead of riding the end of a re-set sentence."""
    from raptor.gui.ui.main_window import MainWindow

    win = MainWindow()

    class _Stub:
        def text(self, done, total):
            return ("Approximately 35 minutes left, completion expected "
                    "around 12:30pm today")

        def short(self, done, total):
            return "≈ 35 min left"

    win._run_eta = _Stub()
    win._show_run_clock("Running (1 core)", 3, 10, complete=True)
    # The cell shows the short form; the sentence is its tooltip and its
    # accessible description.
    assert win._run_clock._eta.text() == "≈ 35 min left"
    assert win._run_clock._eta.accessibleDescription().startswith(
        "Approximately 35 minutes left")
    assert win._run_clock.text() == (
        "3 of 10 runs complete · Running (1 core) · Approximately 35 "
        "minutes left, completion expected around 12:30pm today")
    assert win._run_clock._eta.toolTip().startswith("Approximately 35")

    win._run_eta = None
    win._show_run_clock("Running (1 core)", 3, 10, complete=True)
    assert win._run_clock.text() == "3 of 10 runs complete · Running (1 core)"
    win.close()


def test_the_background_poll_puts_the_estimate_in_the_status_bar(qapp):
    """The progress poll is the background run's only writer; the estimate
    must be in the same run clock, not a second place the user has to
    find."""
    import threading
    import time

    from raptor.gui.ui.main_window import MainWindow

    win = MainWindow()
    win._run_eta = RunEstimate(started=time.monotonic() - 100)
    resume = threading.Event()
    resume.set()
    win._bg_state = {
        "resume_ev": resume, "stop_ev": threading.Event(),
        "progress": (10, 20), "done": False, "workers": 1,
    }
    win._bg_poll_tick()
    message = win._run_clock.text()
    # Depending on whether a worker tick landed between arming the state
    # and the poll, the progress half reads "10 of 20 runs complete" or
    # the in-flight "Run 11 of 20". Both are the same 10/20 point; the
    # estimate must be in the same run clock.
    assert "of 20" in message, message
    assert "Approximately 2 minutes left" in message
    win._clear_run_eta()
    win.close()


# -- importance measures (#3) ---------------------------------------------

def test_the_estimate_covers_the_importance_batches_too():
    """The baseline's average per run, times every batch still to come."""
    est = RunEstimate(started=__import__("time").monotonic() - 100, extra_batches=9)
    text = est.text(10, 100, now=datetime(2026, 1, 1, 9, 0))
    plain = RunEstimate(started=__import__("time").monotonic() - 100).text(
        10, 100, now=datetime(2026, 1, 1, 9, 0))
    assert text.endswith("(including importance measures)")
    # 10 s a run: 90 runs left alone, 990 with nine more batches of 100
    assert plain.startswith("Approximately 15 minutes left")
    assert text.startswith("Approximately 2.8 hrs left")


def test_no_importance_batches_leaves_the_sentence_unchanged():
    est = RunEstimate(started=__import__("time").monotonic() - 100)
    assert "importance" not in est.text(10, 100)


def test_the_baseline_estimate_stays_until_the_importance_phase(qapp):
    import time
    from raptor.gui.ui.main_window import MainWindow

    win = MainWindow()
    win._run_eta = RunEstimate(started=time.monotonic() - 100, extra_batches=4)
    assert "including importance measures" in win._run_eta_text(10, 20)
    win._clear_run_eta()
    win.close()


def test_the_importance_phase_keeps_a_time_estimate(qapp):
    """The estimate used to be cleared here and never came back."""
    import time
    from raptor.gui.ui.main_window import MainWindow

    win = MainWindow()
    win._imp_eta = RunEstimate(started=time.monotonic() - 60)
    win._update_importance_progress(11, 101, "perfect:Pump")   # 10 of 100 variants
    message = win._statusbar.currentMessage()
    assert "variant 10 of 100" in message
    assert "Approximately" in message and "left" in message, message
    win._end_importance_progress("done")
    assert win._imp_eta is None
    win.close()


def test_the_importance_estimate_waits_for_two_variants(qapp):
    from raptor.gui.ui.main_window import MainWindow

    win = MainWindow()
    win._update_importance_progress(1, 101, "starting")
    assert "Approximately" not in win._statusbar.currentMessage()
    win._end_importance_progress("done")
    win.close()


# -- the short form (the status bar's run clock) ----------------------------

@pytest.mark.parametrize("remaining, short", [
    (5, "< 1 min left"),
    (59, "< 1 min left"),
    (75, "≈ 1 min left"),
    (4 * 60 + 10, "≈ 4 min left"),
    (3599, "≈ 1 h left"),
    (66 * 60, "≈ 1 h 6 min left"),
    (9.9 * 3600, "≈ 9 h 54 min left"),
    (12.3 * 3600, "≈ 12 h left"),
])
def test_the_short_form_rounds_as_the_sentence_does(qapp, remaining, short):
    from raptor.gui.ui.run_eta import short_words
    assert short_words(remaining) == short


def test_the_short_form_and_the_sentence_come_from_one_calculation(qapp):
    """Same runs, same elapsed time: the two wordings agree (1.1 hrs is
    1 h 6 min)."""
    from raptor.gui.ui.run_eta import format_eta_short
    # 10 runs in 440 s, 90 to go: 3960 s
    assert format_eta(10, 100, 440.0,
                      now=datetime(2026, 1, 1, 9, 0)).startswith(
        "Approximately 1.1 hrs left")
    assert format_eta_short(10, 100, 440.0) == "≈ 1 h 6 min left"
    assert format_eta_short(1, 100, 440.0) is None      # too early
    est = RunEstimate(started=__import__("time").monotonic() - 440)
    assert est.short(10, 100) == "≈ 1 h 6 min left"


# -- estimated again as the batch goes -------------------------------------

def _batch(monkeypatch, steps, total, *, merges=None):
    """What `RunEstimate` says at each (seconds, runs done) of `steps`."""
    import raptor.gui.ui.run_eta as mod
    clock = [0.0]
    monkeypatch.setattr(mod.time, "monotonic", lambda: clock[0])
    est = RunEstimate(started=0.0)
    said = {}
    for now, done in steps:
        clock[0] = now
        if merges and now in merges:
            est.note_merged(*merges[now])
        said[now] = est.remaining(done, total)
    return said


def test_a_batch_that_slows_down_is_estimated_again(monkeypatch):
    """It said "< 1 min left" for minutes: 10 runs a second for the first
    minute, then one, still read as about ten."""
    steps = [(t, 10 * t) for t in range(1, 61)]
    steps += [(t, 600 + t - 60) for t in range(61, 181)]
    said = _batch(monkeypatch, steps, 900)
    assert said[60] == pytest.approx(30, abs=3)
    assert said[180] == pytest.approx(180, rel=0.1)     # 180 runs, 1 a second


def test_the_estimate_counts_down_between_two_looks(monkeypatch):
    said = _batch(monkeypatch, [(t, t) for t in range(1, 101)], 200)
    for t in range(12, 100):
        assert said[t] == pytest.approx(200 - t, abs=1.5), t


def test_the_start_up_is_not_taken_for_the_speed(monkeypatch):
    # 4 s to start, then 10 runs a second
    steps = [(4.0 + i / 10, i) for i in range(1, 200)]
    said = _batch(monkeypatch, steps, 1000)
    first = next(v for v in said.values() if v is not None)
    assert first < 200, first


def test_adding_the_runs_to_the_results_counts(monkeypatch):
    """Every run is simulated, but 400 are not in the results yet."""
    said = _batch(monkeypatch, [(t, min(t * 20, 1000)) for t in range(1, 61)],
                  1000, merges={t: (10 * t, t * 1.0) for t in range(1, 61)})
    assert said[60] == pytest.approx(40, abs=6)


def test_a_finished_batch_has_no_time_left(monkeypatch):
    said = _batch(monkeypatch, [(t, t) for t in range(1, 101)], 100)
    assert said[100] is None
