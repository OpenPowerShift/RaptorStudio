"""The results story: the charts, one at a time, drawing themselves.

Shows `raptor.api.insight.playback` scenes in a window of its own, so the
story can be watched large or presented while the model stays in view. The
same scenes save as a web page (`raptor.render.story_html`) for people who
do not have the application.
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QPushButton, QSlider,
                               QVBoxLayout, QWidget)

from raptor.api.insight.change_story import Change, ChangeStory
from raptor.api.insight.playback import Scene
from raptor.api.insight.story import Story
from raptor.gui import i18n
from raptor.gui.resources.design_tokens import SPACING, TYPE, px
from raptor.gui.ui import chart_i18n
from raptor.gui.ui.chart_motion import RevealClock
from raptor.gui.ui.chart_widget import ChartWidget
from raptor.gui.ui.dialog_help import add_help_button
from raptor.gui.ui.export_files import replacing

#: The position slider's steps for one chart's drawing.
POSITIONS = 1000


class StoryPlayer(QDialog):
    """Plays scenes: Back, Play or Pause, Next, and a slider to scrub."""

    recommend_requested = Signal()

    def __init__(self, story: Story | ChangeStory, scenes: Sequence[Scene],
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        # a tested change's story is opened from What If or Recommend
        self._of_change = isinstance(story, ChangeStory)
        self.setWindowTitle("Before and After" if self._of_change else "Results Story")
        self.setModal(False)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)
        self._story = story
        self._scenes = list(scenes)
        self._at = 0
        self._playing = False
        self._resting = False       # the chart is finished, being read

        lay = QVBoxLayout(self)
        lay.setContentsMargins(SPACING["lg"], SPACING["md"], SPACING["lg"], SPACING["md"])
        lay.setSpacing(SPACING["sm"])
        self.title = QLabel("")
        # sizes in the style sheet: the theme's own rule wins over setFont
        self.title.setStyleSheet(f"font-size: {px(TYPE['title'] + 4)}px; font-weight: 600;")
        self.title.setWordWrap(True)
        lay.addWidget(self.title)
        self.say = QLabel("")
        self.say.setStyleSheet(f"font-size: {px(TYPE['body'] + 2)}px;")
        self.say.setWordWrap(True)
        self.say.setTextFormat(Qt.TextFormat.PlainText)
        self.say.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.say.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        lay.addWidget(self.say)
        self.chart = ChartWidget()
        self.chart.setMinimumHeight(260)
        lay.addWidget(self.chart, 1)
        self.position = QSlider(Qt.Orientation.Horizontal)
        self.position.setRange(0, POSITIONS)
        self.position.setAccessibleName("Position")
        self.position.setToolTip(i18n.tr("Drag to move through the drawing of this chart"))
        self.position.sliderMoved.connect(self._scrub)
        self.position.actionTriggered.connect(self._on_slider_action)
        lay.addWidget(self.position)
        lay.addLayout(self._build_buttons())

        self._clock = RevealClock(self.chart)
        self._clock.ticked.connect(self._on_tick)
        self._clock.finished.connect(self._on_drawn)
        self._hold = QTimer(self)
        self._hold.setSingleShot(True)
        self._hold.timeout.connect(self._advance)
        for key, slot in ((Qt.Key.Key_Left, self.back), (Qt.Key.Key_Right, self.next),
                          (Qt.Key.Key_Space, self.toggle)):
            QShortcut(QKeySequence(key), self).activated.connect(slot)
        self.resize(960, 680)
        self.play_button.setFocus()
        self.show_scene(0)

    def _build_buttons(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(SPACING["sm"])
        self.back_button = QPushButton(i18n.tr("Back"))
        self.back_button.clicked.connect(lambda _c=False: self.back())
        self.play_button = QPushButton(i18n.tr("Play"))
        self.play_button.setDefault(True)
        self.play_button.clicked.connect(lambda _c=False: self.toggle())
        self.next_button = QPushButton(i18n.tr("Next"))
        self.next_button.clicked.connect(lambda _c=False: self.next())
        self.where = QLabel("")
        self.where.setObjectName("SectionNote")
        self.recommend_button = QPushButton(i18n.tr("Recommend changes…"))
        self.recommend_button.setToolTip(i18n.tr(
            "Propose a change for each of the largest causes and test it with "
            "paired runs"))
        self.recommend_button.clicked.connect(
            lambda _c=False: self.recommend_requested.emit())
        self.recommend_button.setVisible(not self._of_change)
        self.save_button = QPushButton(i18n.tr("Save as web page…"))
        self.save_button.setToolTip(i18n.tr(
            "One HTML file that plays this story in any web browser"))
        self.save_button.clicked.connect(lambda _c=False: self._ask_save())
        close = QPushButton(i18n.tr("Close"))
        close.clicked.connect(self.close)
        for widget in (self.back_button, self.play_button, self.next_button, self.where):
            row.addWidget(widget)
        row.addStretch(1)
        for widget in (self.recommend_button, self.save_button, close):
            row.addWidget(widget)
        add_help_button(self, row)
        for button in self.findChildren(QPushButton):
            button.setAutoDefault(False)
        return row

    # -- the sequence ---------------------------------------------------

    @staticmethod
    def motion_reduced() -> bool:
        from raptor.gui.ui import settings
        return settings.get_bool("appearance/reduce_motion", False)

    def scene(self) -> Scene:
        return self._scenes[self._at]

    def index(self) -> int:
        return self._at

    def is_playing(self) -> bool:
        return self._playing

    def start(self) -> None:
        """Play from the first scene (or show it, with reduced motion)."""
        self.show_scene(0)
        if not self.motion_reduced():
            self._set_playing(True)

    def show_scene(self, index: int) -> None:
        """Scene `index`: drawn from its start when playing, else finished."""
        self._stop_clocks()
        self._at = max(0, min(len(self._scenes) - 1, index))
        scene = self.scene()
        self.title.setText(scene.title)
        self.say.setText(scene.say)
        self.chart.set_spec(chart_i18n.translate_spec(scene.chart))
        if self._playing:
            self._clock.start(scene.draw_seconds)
        else:
            self._resting = True
            self._set_position(1.0)
        self._sync()

    def back(self) -> None:
        if self._at > 0:
            self.show_scene(self._at - 1)

    def next(self) -> None:
        if self._at < len(self._scenes) - 1:
            self.show_scene(self._at + 1)

    def toggle(self) -> None:
        if self.motion_reduced():
            return
        self._set_playing(not self._playing)

    def _set_playing(self, on: bool) -> None:
        self._playing = on
        if not on:
            self._clock.pause()
            self._hold.stop()
        elif self._resting:
            # Play on a finished scene: draw it (or, at the end, start over)
            self.show_scene(0 if self._at == len(self._scenes) - 1 else self._at)
        else:
            self._clock.start(self.scene().draw_seconds, self._clock.elapsed())
        self._sync()

    def _stop_clocks(self) -> None:
        self._hold.stop()
        self._clock.pause()
        self._resting = False

    def _on_tick(self, elapsed: float) -> None:
        self._set_position(elapsed / (self.scene().draw_seconds or 1.0))

    def _on_drawn(self) -> None:
        self._resting = True
        if self._playing:
            self._hold.start(int(1000 * self.scene().hold_seconds))

    def _advance(self) -> None:
        if self._at < len(self._scenes) - 1:
            self.show_scene(self._at + 1)
        else:
            self._playing = False
            self._sync()

    def _set_position(self, share: float) -> None:
        self.position.blockSignals(True)
        self.position.setValue(round(POSITIONS * min(1.0, max(0.0, share))))
        self.position.blockSignals(False)

    def _on_slider_action(self, _action: int) -> None:
        self._scrub(self.position.sliderPosition())

    def _scrub(self, value: int) -> None:
        """The reader takes over: pause, and show that moment."""
        self._playing = False
        self._stop_clocks()
        share = value / POSITIONS
        self._resting = share >= 1.0
        # set where Play carries on from, without running the clock
        self._clock.start(self.scene().draw_seconds, share * self.scene().draw_seconds)
        self._clock.pause()
        self._sync()

    def _sync(self) -> None:
        last = self._at == len(self._scenes) - 1
        reduced = self.motion_reduced()
        self.play_button.setText(
            i18n.tr("Pause") if self._playing else
            i18n.tr("Replay") if last and self._resting else i18n.tr("Play"))
        self.play_button.setEnabled(not reduced)
        self.play_button.setToolTip(
            i18n.tr("Reduce motion is on (Preferences > Appearance): use Back and "
                    "Next to go through the finished charts.") if reduced else "")
        self.position.setEnabled(not reduced and self.scene().draw_seconds > 0)
        self.back_button.setEnabled(self._at > 0)
        self.next_button.setEnabled(not last)
        self.where.setText(i18n.tr("{at} of {count}").format(
            at=self._at + 1, count=len(self._scenes)))

    # -- saving ---------------------------------------------------------

    def save_web_page(self, path: str) -> str:
        from raptor.render import story_html
        with replacing(path) as part:
            story_html.write(self._story, self._scenes, part)
        return str(path)

    def _ask_save(self) -> None:
        from raptor.gui.ui import msgbox
        from raptor.gui.ui.filedialogs import getSaveFileName
        if self._playing:
            self._set_playing(False)
        path, _filter = getSaveFileName(
            self, i18n.tr("Save as web page"),
            "before-and-after.html" if self._of_change else "results-story.html",
            "Web page (*.html)")
        if not path:
            return
        if not path.lower().endswith((".html", ".htm")):
            path += ".html"
        try:
            self.save_web_page(path)
        except OSError as exc:
            msgbox.warning(self, i18n.tr("Save as web page"),
                           i18n.tr("Could not save the web page: {error}").format(error=exc))

    def hideEvent(self, event) -> None:  # noqa: N802 - Qt override
        self._playing = False
        self._stop_clocks()
        super().hideEvent(event)


def play_button(owner: QWidget, slot: Callable[[], object]) -> QPushButton:
    """The "Play before and after" button What If and Recommend share."""
    button = QPushButton(i18n.tr("Play before and after"))
    button.setToolTip(i18n.tr(
        "Show the selected change as a short story: today's runs, the runs with "
        "the change, and whether the gain is real"))
    button.setEnabled(False)
    button.clicked.connect(lambda _c=False: slot())
    return button


def play_change(owner: QWidget, change: Change, win: object) -> StoryPlayer:
    """Open the player on one tested change of the model open in `win`."""
    from raptor.api.insight import change_story
    from raptor.api.insight.axes import currency
    from raptor.api.money import model_currency
    path = str(getattr(win, "_current_file", None) or "")
    with currency(model_currency(getattr(win, "_rbd", None))):
        found = change_story.scenes([change])
        story = change_story.story_for([change], Path(path).name)
    old = getattr(owner, "_change_player", None)
    if old is not None:
        old.close()
        old.deleteLater()
    player = StoryPlayer(story, found, owner)
    owner._change_player = player       # type: ignore[attr-defined]
    player.show()
    player.start()
    return player
