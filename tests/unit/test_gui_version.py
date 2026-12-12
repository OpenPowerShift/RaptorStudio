"""The frozen GUI entry point's version switch."""
from __future__ import annotations

import pytest

pytest.importorskip("PySide6")

import raptor.gui.app as app
from raptor import __version__


def _fail_if_called(*args, **kwargs):
    raise AssertionError("--version must exit before any Qt object is built")


def test_version_exits_before_creating_a_window(monkeypatch, capsys):
    """Installer smoke tests run `raptor-studio --version` on every OS."""
    monkeypatch.setattr(app, "RaptorApplication", _fail_if_called)
    monkeypatch.setattr(app, "MainWindow", _fail_if_called)
    import raptor.gui.ui.splash as splash
    monkeypatch.setattr(splash, "show_splash", _fail_if_called)

    with pytest.raises(SystemExit) as exit_info:
        app.main(["raptor-studio", "--version"])
    assert exit_info.value.code == 0
    assert capsys.readouterr().out == f"RAPTOR Studio {__version__}\n"


def test_version_can_be_written_to_a_file(monkeypatch, tmp_path):
    """The windowed Windows build has no stdout; CI reads this file."""
    target = tmp_path / "version.txt"
    monkeypatch.setenv("RAPTOR_VERSION_FILE", str(target))

    with pytest.raises(SystemExit) as exit_info:
        app.main(["raptor-studio", "--version"])
    assert exit_info.value.code == 0
    assert target.read_text(encoding="utf-8") == f"RAPTOR Studio {__version__}\n"
