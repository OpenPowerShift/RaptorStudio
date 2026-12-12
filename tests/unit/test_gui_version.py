"""The frozen GUI entry point's version switch."""
from __future__ import annotations

import pytest

pytest.importorskip("PySide6")

from raptor import __version__
from raptor.gui.app import main


def test_version_exits_before_creating_a_window(capsys):
    """Installer smoke tests run `raptor-studio --version` on every OS."""
    with pytest.raises(SystemExit) as exit_info:
        main(["raptor-studio", "--version"])
    assert exit_info.value.code == 0
    assert __version__ in capsys.readouterr().out
