"""Unit tests for the EDD log timestamp/elapsed semantics.

``log.ts()`` emits ``[HH:MM:SS +step(total)]``.  ``+step`` is the delta
since the previous output line: it re-arms on every call, so each line
shows its own interval.  ``(total)`` keeps accumulating from
``reset_ts()`` and is unaffected.  A ``step_override`` (e.g. a
benchmark's own elapsed) is used verbatim and does NOT re-arm the delta
clock — it is an independent duration, not an output interval.
"""

import re

from alcorpora.verify import log


def _parse(ts_str: str) -> tuple[float, float]:
    """Extract (step, total) from a ``[.. +s(t)]`` timestamp."""
    m = re.search(r"\+(-?\d+\.\d+)\((-?\d+\.\d+)\)\]", ts_str)
    assert m, f"unexpected ts format: {ts_str!r}"
    return float(m.group(1)), float(m.group(2))


def test_ts_rearms_step_clock_on_every_call(monkeypatch):
    """Without an override, each call's +step is the delta since the last
    call (re-armed), while (total) keeps growing."""
    clock = iter([0.0, 1.0, 2.5])  # elapsed: 1.0s then 1.5s
    monkeypatch.setattr(log.time, "monotonic", lambda: next(clock))
    log.reset_ts()  # also under the mocked clock -> total starts at 0

    s1, t1 = _parse(log.ts())
    s2, t2 = _parse(log.ts())

    assert s1 == 1.0        # first call: since reset
    assert s2 == 1.5        # second call: since the first call
    assert t1 == 1.0        # total accumulates
    assert t2 == 2.5


def test_ts_override_does_not_rearm(monkeypatch):
    """A step_override (e.g. benchmark elapsed) is used verbatim and must
    not reset the delta clock — the next plain call still measures from
    the last plain call."""
    clock = iter([0.0, 3.0, 4.0])
    monkeypatch.setattr(log.time, "monotonic", lambda: next(clock))
    log.reset_ts()  # under the mocked clock -> total starts at 0

    s_ov, _ = _parse(log.ts(step_override=7.5))
    s_next, _ = _parse(log.ts())

    assert s_ov == 7.5       # override shown verbatim
    assert s_next == 4.0     # delta clock NOT re-armed: still from reset (0 -> 4)
