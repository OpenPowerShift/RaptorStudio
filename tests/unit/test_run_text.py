"""`run_outcome_text`: the status line for how a batch ended."""
from raptor.gui.run_text import run_outcome_text


def test_a_finished_batch_says_it_succeeded():
    assert run_outcome_text(stopped=False, completed=3, logs=3, event_log_lines=40) \
        == ("Completed 3 runs successfully, 40 event-log lines", 0)


def test_one_run_is_singular_and_the_count_is_never_written_run_s():
    """G9: "1 run", "1,000 runs" -- never "run(s)"."""
    one, _ = run_outcome_text(stopped=False, completed=1, logs=1, event_log_lines=4)
    assert one == "Completed 1 run successfully, 4 event-log lines"
    many, _ = run_outcome_text(stopped=True, completed=1000, logs=1000, event_log_lines=4)
    assert many == "Stopped after 1,000 runs, 4 event-log lines"
    from raptor.gui.plural import plural
    assert plural(0, "spare") == "0 spares"
    assert plural(1, "hierarchy", "hierarchies") == "1 hierarchy"
    assert plural(2, "hierarchy", "hierarchies") == "2 hierarchies"


def test_a_stop_between_runs_reports_how_many_finished():
    assert run_outcome_text(stopped=True, completed=2, logs=2, event_log_lines=9) \
        == ("Stopped after 2 runs, 9 event-log lines", 0)


def test_a_stop_mid_run_says_the_partial_log_was_kept_and_lingers():
    text, timeout = run_outcome_text(stopped=True, completed=2, logs=3, event_log_lines=9)
    assert text.startswith("Stopped — partial event log kept") and timeout == 10000


def test_a_stop_before_any_run_says_there_are_no_results():
    text, timeout = run_outcome_text(stopped=True, completed=0, logs=0,
                                     event_log_lines=0)
    assert text == "Stopped before any run completed — no results"
    assert timeout == 10000


def test_a_full_disk_or_quota_is_explained_not_dumped(tmp_path):
    import errno
    from raptor.gui.run_text import disk_full_text
    quota = OSError(122, "Disk quota exceeded")
    text = disk_full_text(quota)
    assert text is not None and "disk quota is used up" in text
    assert "Errno" not in text and "Traceback" not in text
    full = OSError(errno.ENOSPC, "No space left on device",
                   str(tmp_path / "raptor_cost.txt"))
    text = disk_full_text(full)
    assert text is not None and "disk is full" in text
    assert str(tmp_path) in text
    # Wrapped by the engine's own error, the cause is still found.
    try:
        try:
            raise full
        except OSError as inner:
            raise RuntimeError("merge failed") from inner
    except RuntimeError as outer:
        assert disk_full_text(outer) is not None
    assert disk_full_text(ValueError("bad model")) is None
    assert disk_full_text(OSError(errno.EACCES, "denied")) is None
