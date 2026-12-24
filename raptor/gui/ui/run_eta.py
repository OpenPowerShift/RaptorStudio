"""How much longer a running batch has left, in words.

A batch can be thousands of replications on a large model, so the only
question a user has while waiting is "how long?".  The estimate follows
the speed of the last part of the batch (`RunEstimate`): the average since
the start hid a batch that slowed down, and said "< 1 min left" for minutes.
A parallel batch also has to add every finished run to the results, one at a
time; on a small model that is the slower half, so it is counted too.

Pure functions, no Qt: `format_eta` is the estimator, `RunEstimate`
carries the start time and the paused time so a Pause does not inflate
the remaining estimate.

Wording is deliberately approximate.  Under five minutes the estimate
is inside the noise of a per-run average, so no clock time is promised
(only "Approximately 4 minutes left"); at five minutes and up the
completion time is worth projecting, and "today"/"tomorrow" is spelled
out because a batch that runs overnight is a real case on a large model.
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta

#: Runs needed before the average means anything.  One completed run
#: still includes the setup/compile time before the first result, which
#: over-states every remaining run.
MIN_RUNS = 2

#: Seconds of activity needed for the same reason.
MIN_SECONDS = 1.0

#: A running batch is estimated again this often (seconds); in between, the
#: last estimate counts down.
REFRESH = 5.0

#: The speed is that of the last this many seconds, or the last quarter of
#: the batch if that is longer, and of at least this many runs.
WINDOW = 30.0
WINDOW_RUNS = 10

#: Below this the completion clock is not projected: a few minutes is
#: inside the noise of the per-run average.
NO_CLOCK_BELOW = 5 * 60


def _round_remaining(seconds: float) -> tuple[str, int]:
    """The display text and the number of seconds it stands for.

    The seconds returned are the ROUNDED value the text quotes, so the
    projected clock time advances in step with the words beside it.
    """
    if seconds < 90:
        n = max(1, round(seconds))
        return (f"{n} second{'s' if n != 1 else ''}", n)
    if seconds < 3600:
        n = max(1, round(seconds / 60))
        return (f"{n} minute{'s' if n != 1 else ''}", n * 60)
    hours = round(seconds / 3600, 1)
    # "1.5 hrs" reads better than "1.5 hours"; one hour stays singular.
    if hours >= 10:
        hours = float(round(hours))
    text = f"{hours:g} hr" + ("" if hours == 1 else "s")
    return (text, round(hours * 3600))


def _clock(when: datetime) -> str:
    """`12:30pm`, lower case and without a space, as the user wrote it."""
    return when.strftime("%I:%M%p").lstrip("0").lower()


def _day_suffix(when: datetime, now: datetime) -> str:
    """` today`, ` tomorrow`, or ` on 28 Oct` (with the year when it is
    not this one)."""
    days = (when.date() - now.date()).days
    if days == 0:
        return " today"
    if days == 1:
        return " tomorrow"
    if when.year == now.year:
        return f" on {when.day} {when:%b}"
    return f" on {when.day} {when:%b} {when.year}"


def _remaining(done: int, total: int, elapsed: float) -> float | None:
    """Seconds the batch has left, or None while there is no useful data:
    the one calculation both wordings use."""
    if total <= 0 or done <= 0 or done >= total:
        return None
    if done < MIN_RUNS or elapsed < MIN_SECONDS:
        return None
    remaining = (elapsed / done) * (total - done)
    return remaining if remaining > 0 else None


def short_words(remaining: float) -> str:
    """The status bar's short form of *remaining* seconds: "< 1 min left",
    "≈ 4 min left", "≈ 1 h 6 min left", "≈ 12 h left".

    Rounded exactly as the sentence is (`_round_remaining`), so the short
    form and the full sentence in its tooltip always agree."""
    from raptor.gui.i18n import tr
    if remaining < 60:
        return tr("< 1 min left")
    _words, seconds = _round_remaining(remaining)
    minutes = max(1, round(seconds / 60))
    if minutes < 60:
        return tr("≈ {m} min left").format(m=minutes)
    hours, minutes = divmod(minutes, 60)
    if minutes:
        return tr("≈ {h} h {m} min left").format(h=hours, m=minutes)
    return tr("≈ {h} h left").format(h=hours)


def short_samples() -> list[str]:
    """The longest short forms the status bar may show (its cell's size)."""
    from raptor.gui.i18n import tr
    return [tr("< 1 min left"), tr("≈ {m} min left").format(m=59),
            tr("≈ {h} h {m} min left").format(h=9, m=54),
            tr("≈ {h} h left").format(h=999)]


def format_eta_short(done: int, total: int, elapsed: float) -> str | None:
    """`format_eta`'s short form (see `short_words`), or None."""
    remaining = _remaining(done, total, elapsed)
    return None if remaining is None else short_words(remaining)


def format_eta(done: int, total: int, elapsed: float, *,
               now: datetime | None = None) -> str | None:
    """The status-bar sentence, or None while there is no useful data.

    `done`/`total` are completed and total replications, `elapsed` the
    ACTIVE seconds the batch has been running (paused time excluded).
    """
    remaining = _remaining(done, total, elapsed)
    return None if remaining is None else long_words(remaining, now)


def long_words(remaining: float, now: datetime | None = None) -> str:
    """The sentence for *remaining* seconds."""
    if now is None:
        now = datetime.now()
    words, seconds = _round_remaining(remaining)
    text = f"Approximately {words} left"
    if seconds >= NO_CLOCK_BELOW:
        when = now + timedelta(seconds=seconds)
        text += (f", completion expected around {_clock(when)}"
                 f"{_day_suffix(when, now)}")
    return text


class RunEstimate:
    """Wall-clock bookkeeping for one running batch.

    `text` reads the clock itself (and `datetime.now()` for the
    projected completion), so the caller only has to pass the run
    counters it already has from the engine's progress callback.
    """

    def __init__(self, *, started: float | None = None,
                 extra_batches: int = 0) -> None:
        #: Importance measures re-run the whole batch once per variant, after
        #: this one. When there are such batches the remaining time is
        #: `(1 + extra_batches) * total` runs' worth, not `total`, and the
        #: sentence says so (the variants cost about what the baseline did,
        #: so this is an approximation, not a measurement).
        self.extra_batches = max(0, int(extra_batches))
        self._started = time.monotonic() if started is None else started
        self._paused_at: float | None = None
        self._paused_total = 0.0
        #: (active seconds, runs done) at each re-estimate, oldest first.
        self._samples: list[tuple[float, int]] = []
        self._merged = 0
        self._merge_seconds = 0.0
        self._left: float | None = None
        self._left_at = 0.0

    def note_merged(self, runs: int, seconds: float) -> None:
        """How many runs are in the results so far, and the time that took."""
        self._merged, self._merge_seconds = int(runs), float(seconds)

    def _speed(self, now: float, done: int) -> float:
        """Runs a second lately (since the start while that is all there is)."""
        reach = now - max(WINDOW, now / 4)
        start = (0.0, 0)
        for sample in reversed(self._samples):
            start = sample
            if sample[0] <= reach and done - sample[1] >= WINDOW_RUNS:
                break
        if now - start[0] < REFRESH / 2 or done <= start[1]:
            start = (0.0, 0)
        return (done - start[1]) / max(now - start[0], 1e-9)

    def _estimate(self, now: float, done: int, total: int) -> float | None:
        left = _remaining(done, total, now)
        if left is not None:
            left = (total - done) / self._speed(now, done)
        if self._merged > 0 and self._merged < total:
            # Runs are merged while others are simulated, so the slower of
            # the two decides when the batch ends.
            each = self._merge_seconds / self._merged
            left = max(left or 0.0, (total - self._merged) * each)
        return left

    def remaining(self, done: int, total: int) -> float | None:
        """Seconds left: estimated every `REFRESH`, counted down between."""
        total *= 1 + self.extra_batches
        now = self.active_seconds()
        since = now - self._left_at
        if done > 0 and not self._samples:
            # From the first runs on: the start-up says nothing about speed.
            self._samples.append((now, done))
        settling = now - self._samples[0][0] if self._samples else 0.0
        if self._left is None and (now < REFRESH
                                   or 0 < settling < REFRESH / 2):
            return None
        if self._left is not None and since < REFRESH:
            if done >= total > self._merged > 0 or done < total:
                return max(self._left - since, 1.0)
            return None
        fresh = self._estimate(now, done, total)
        if done > 0:
            self._samples.append((now, done))
        if (fresh is not None and self._left is not None and now > WINDOW):
            # Half way to the new figure: it follows, but does not jump.
            fresh = (fresh + max(self._left - since, 0.0)) / 2
        self._left, self._left_at = fresh, now
        return fresh

    def pause(self) -> None:
        """A paused batch must not grow its remaining estimate."""
        if self._paused_at is None:
            self._paused_at = time.monotonic()

    def resume(self) -> None:
        if self._paused_at is not None:
            self._paused_total += time.monotonic() - self._paused_at
            self._paused_at = None

    def active_seconds(self) -> float:
        now = time.monotonic()
        return (now - self._started - self._paused_total
                - (now - self._paused_at if self._paused_at is not None
                   else 0.0))

    def text(self, done: int, total: int, *,
             now: datetime | None = None) -> str | None:
        left = self.remaining(done, total)
        text = None if left is None else long_words(left, now)
        if text and self.extra_batches:
            text += " (including importance measures)"
        return text

    def short(self, done: int, total: int) -> str | None:
        """The short form of `text` for the status bar's run clock."""
        left = self.remaining(done, total)
        return None if left is None else short_words(left)
