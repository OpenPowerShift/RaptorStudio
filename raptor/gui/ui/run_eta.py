"""How much longer a running batch has left, in words.

A batch can be thousands of replications on a large model, so the only
question a user has while waiting is "how long?".  After a couple of
runs the average time per completed replication is a good enough
estimate: runs vary, but the average absorbs the variation and cannot
oscillate the way a "last run" projection does.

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
    if now is None:
        now = datetime.now()
    remaining = _remaining(done, total, elapsed)
    if remaining is None:
        return None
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
        text = format_eta(done, total * (1 + self.extra_batches),
                          self.active_seconds(), now=now)
        if text and self.extra_batches:
            text += " (including importance measures)"
        return text

    def short(self, done: int, total: int) -> str | None:
        """The short form of `text` for the status bar's run clock."""
        return format_eta_short(done, total * (1 + self.extra_batches),
                                self.active_seconds())
