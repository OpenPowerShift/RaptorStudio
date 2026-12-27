"""When a live view of a parallel batch shows its first preview."""
from __future__ import annotations


def test_the_first_preview_waits_for_every_worker_but_not_long(monkeypatch):
    from types import SimpleNamespace

    from raptor.gui.ui import partial_results

    clock = [100.0]
    monkeypatch.setattr(partial_results, "time",
                        SimpleNamespace(monotonic=lambda: clock[0]))
    shown: list = []

    def publisher():
        return partial_results.PartialPublisher(
            shown.append, total=50, workers=3, batch=[])

    def run():
        return SimpleNamespace(row=object(), trial=None, ao=[{"t": [1]}],
                               cap=[], cost=[])

    first = publisher()
    first.on_early(run())
    first.on_early(run())
    assert not shown
    first.on_early(run())                   # one from each worker
    assert [snap.done for snap in shown] == [3]
    assert shown[0].preview and len(shown[0].ao_runs) == 3

    shown.clear()
    slow = publisher()
    slow.on_early(run())
    clock[0] += partial_results.FIRST_PREVIEW + 0.1
    slow.flush()
    assert [snap.done for snap in shown] == [1]
