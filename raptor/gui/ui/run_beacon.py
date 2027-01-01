"""A run's progress where a minimized window still shows: its title (which a
taskbar shows on hover), its taskbar button, and a notification at the end.

It follows the status bar's own progress bar, which every kind of run
drives, so the figures always agree and no run has to report twice.
"""
from __future__ import annotations

import time
from typing import Any

from PySide6.QtCore import QEvent, QObject, QTimer
from PySide6.QtWidgets import QApplication

from raptor.gui import i18n, taskbar

#: How the window's plain title starts when a model is open.
APP = "RAPTOR Studio"
_LEAD = f"{APP} — "
#: Preference: say so when a run ends while another program is in use.
SETTING = "execution/notify_when_done"
#: A run this short needs no notification: nobody has gone anywhere.
WORTH_TELLING = 10.0


class RunBeacon(QObject):
    #: How often a run's state is looked at, for what no signal tells.
    TICK_MS = 500

    def __init__(self, window: Any, bar: Any, *, button: taskbar.Taskbar | None = None,
                 notifier: Any = None) -> None:
        super().__init__(window)
        self._window, self._bar = window, bar
        self._button = button
        self._notifier = notifier or taskbar.Notifier(window)
        self._title = window.windowTitle()
        self._prefix = ""
        self._shown: tuple[int, str] | None = None
        self._active = self._seen = self._finishing = False
        self._percent = 0
        self._started = 0.0
        self._eta = ""
        self._timer = QTimer(self)
        self._timer.setInterval(self.TICK_MS)
        self._timer.timeout.connect(self.refresh)
        bar.valueChanged.connect(self._moved)
        window.installEventFilter(self)

    # ---- told by the runs ------------------------------------------------
    def begin(self) -> None:
        """A batch is starting."""
        self._active, self._seen, self._finishing = True, False, False
        self._percent, self._eta = 0, ""
        self._started = time.monotonic()
        self._timer.start()

    def note_eta(self, text: str) -> None:
        """The status bar's short estimate ("≈ 12 min left"), or ""."""
        self._eta = text

    def needs_answer(self, question: str) -> None:
        """The run waits for the user, who may not be looking."""
        self._tell(f"{self._model()}: {question}",
                   i18n.tr("The run is waiting for your answer."), problem=True)

    def completed(self, runs: int, availability: str) -> None:
        text = i18n.tr("{model}: {runs} runs finished").format(
            model=self._model(), runs=f"{runs:,}")
        body = (i18n.tr("Availability {value}").format(value=availability)
                if availability else "")
        self._end()
        self._tell(text, body)

    def failed(self) -> None:
        """Said before the error dialog, which waits for an answer."""
        text = i18n.tr("{model}: the run failed").format(model=self._model())
        self._end()
        if self._tell(text, "", problem=True, always=True):
            self._show_button(100, taskbar.FAILED)      # until the user is back

    # ---- the title -------------------------------------------------------
    def title(self, plain: str) -> str:
        """The window title for `plain`, with the run in front of it."""
        self._title = plain
        if not self._prefix:
            return plain
        # The model before the program's name: a taskbar cuts the end off.
        if plain.startswith(_LEAD):
            plain = f"{plain[len(_LEAD):]} — {APP}"
        return f"{self._prefix} · {plain}"

    def _model(self) -> str:
        plain = self._title.removeprefix(_LEAD)
        return plain.split(" — ")[0].rstrip("*")

    # ---- what to show ----------------------------------------------------
    def _moved(self, value: int) -> None:
        if not self._active or self._importance():
            return
        # The same bar then counts the work after the last run, from 0 again.
        if value < self._percent:
            self._finishing = True
        elif not self._finishing:
            self._percent = value
        self.refresh()

    def _importance(self) -> bool:
        return bool(getattr(self._window, "_importance_running", False))

    def _state(self) -> tuple[int, str, str]:
        """(percent, taskbar state, words)."""
        window = self._window
        background = getattr(window, "_bg_state", None) or {}
        stopping = bool(background.get("stopping")
                        or getattr(window, "_sync_stop", False))
        animated = getattr(window, "_foreground_run", None)
        paused = bool(background.get("paused")
                      or (animated is not None and animated.paused)
                      ) and not stopping
        if self._importance():
            percent = self._bar.value()
            words = i18n.tr("Importance {percent}").format(percent=f"{percent}%")
        elif self._finishing or self._bar.maximum() == 0:
            return 100, taskbar.BUSY, i18n.tr("Preparing results")
        else:
            percent, words = self._percent, f"{self._percent}%"
        if stopping:
            return percent, taskbar.BUSY, i18n.tr("Stopping")
        if paused:
            return percent, taskbar.PAUSED, i18n.tr("Paused at {percent}").format(
                percent=f"{percent}%")
        return percent, taskbar.RUNNING, f"{words} · {self._eta}" if self._eta else words

    def refresh(self) -> None:
        """Bring the title and the button up to date; writes only changes."""
        if not self._active:
            return
        if not getattr(self._window, "_run_in_progress", False) \
                and getattr(self._window, "_foreground_run", None) is None:
            # `begin` comes a moment before the flag; a run that never got
            # that far, or that ended without a word, just goes.
            if self._seen or time.monotonic() - self._started > 30:
                self._end()
            return
        self._seen = True
        percent, state, words = self._state()
        self._set_prefix(words)
        self._show_button(percent, state)

    def _set_prefix(self, words: str) -> None:
        if words != self._prefix:
            self._prefix = words
            self._window.setWindowTitle(self._title)

    def _show_button(self, percent: int, state: str) -> None:
        if (percent, state) == self._shown:
            return
        if self._button is None:                # the window has its handle by now
            self._button = taskbar.taskbar_for(self._window)
        self._shown = (percent, state)
        self._button.show(percent, state)

    def _clear_button(self) -> None:
        if self._shown is not None and self._button is not None:
            self._button.clear()
        self._shown = None

    def _end(self) -> None:
        self._timer.stop()
        self._active = False
        self._set_prefix("")
        self._clear_button()

    def _tell(self, title: str, body: str, *, problem: bool = False,
              always: bool = False) -> bool:
        """Notify a user who is in another program; True if they are."""
        if QApplication.activeWindow() is not None:
            return False
        if problem or time.monotonic() - self._started >= WORTH_TELLING:
            from raptor.gui.ui import settings
            QApplication.alert(self._window)
            if settings.get_bool(SETTING, True):
                self._notifier.send(title, body, problem=problem)
        return always or problem

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802 - Qt name
        if (event.type() == QEvent.Type.WindowActivate and not self._active
                and self._shown is not None):
            self._clear_button()                # the failure has been seen
        return False
