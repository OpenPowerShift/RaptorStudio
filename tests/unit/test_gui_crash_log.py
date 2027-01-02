"""A native crash leaves its backtrace on disk, and nothing else does (#749)."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from raptor.gui import crash_log

ROOT = Path(__file__).resolve().parents[2]

SCRIPT = """
import sys
from pathlib import Path
from raptor.gui import crash_log
crash_log.folder = lambda create=True: Path(sys.argv[1])
crash_log.start()
{then}
"""


def _session(where: Path, then: str) -> subprocess.CompletedProcess:
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    env.pop("PYTHONFAULTHANDLER", None)
    return subprocess.run(
        [sys.executable, "-c", SCRIPT.format(then=then), str(where)],
        env=env, capture_output=True, timeout=60, check=False)


def test_a_crash_leaves_a_backtrace(tmp_path):
    done = _session(tmp_path, "import faulthandler; faulthandler._sigsegv()")
    assert done.returncode != 0
    log, = tmp_path.glob("crash-*.log")
    text = log.read_text()
    assert text.startswith("RAPTOR Studio ")
    assert "most recent call first" in text
    assert crash_log.has_backtrace(log)


@pytest.mark.parametrize("then", ["pass", "raise SystemExit(3)"])
def test_a_normal_exit_leaves_nothing(tmp_path, then):
    _session(tmp_path, then)
    assert list(tmp_path.iterdir()) == []


def test_the_next_start_removes_the_file_of_a_killed_session(tmp_path):
    _session(tmp_path, "import os; os._exit(1)")
    left, = tmp_path.glob("crash-*.log")
    assert not crash_log.has_backtrace(left)
    crash_log.tidy(tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_the_file_of_a_running_session_is_kept(tmp_path):
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    running = subprocess.Popen(
        [sys.executable, "-c",
         SCRIPT.format(then="print('up', flush=True); sys.stdin.read()"),
         str(tmp_path)], env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        assert running.stdout.readline().strip() == b"up"
        crash_log.tidy(tmp_path)
        assert len(list(tmp_path.glob("crash-*.log"))) == 1
    finally:
        running.communicate(timeout=30)


def test_only_the_last_few_backtraces_are_kept(tmp_path):
    for day in range(1, crash_log.KEEP + 4):
        (tmp_path / f"crash-202701{day:02d}-120000-1.log").write_text(
            "RAPTOR Studio 1\n---\nFatal Python error: Segmentation fault\n")
    other = tmp_path / "notes.log"
    other.write_text("not ours")
    crash_log.tidy(tmp_path)
    left = sorted(p.name for p in tmp_path.glob("crash-*.log"))
    assert len(left) == crash_log.KEEP
    assert left[-1].startswith(f"crash-202701{crash_log.KEEP + 3:02d}")
    assert other.exists()


def test_a_folder_that_cannot_be_written_is_no_reason_to_not_start(
        monkeypatch, tmp_path):
    import faulthandler

    from raptor.gui import app
    blocked = tmp_path / "file"
    blocked.write_text("")
    monkeypatch.setattr(crash_log, "folder", lambda create=True: blocked)
    was_enabled = faulthandler.is_enabled()
    faulthandler.disable()
    try:
        app._enable_crash_backtrace()
    finally:
        faulthandler.disable()
        if was_enabled:
            faulthandler.enable()
