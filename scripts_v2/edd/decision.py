"""Decision blocks: pure functions that read state and return a decision.

These are the "judgment" blocks of the EDD loop — no side effects, so the
flow can be re-ordered or replaced without touching the rest.
"""
from __future__ import annotations

from pathlib import Path

from . import state as st


def select_next_stem(stem_status: dict[str, str]) -> str | None:
    """Pick the next stem: TODO/WIP first, BUILD_FAIL only as fallback.

    F2C_FAIL stems are never auto-retried by the loop.
    """
    build_fail_key = ''
    for s in stem_status:
        st_ = stem_status[s]
        if st_ == st.STATE_F2C_FAIL:
            continue
        if st_ in (st.STATE_TODO, st.STATE_WIP):
            return s
        if st_ == st.STATE_BUILD and not build_fail_key:
            build_fail_key = s
    return build_fail_key or None


def classify(build_ok: bool, fail_details: str, bc: dict) -> str:
    """Decide the stem status from build/benchmark results.

    *bc* is the benchmark count dict from :func:`bench.parse_bench_counts`.
    """
    if not build_ok:
        return st.STATE_BUILD
    if fail_details:
        return _parse_error_tag(fail_details, bc)
    return st.STATE_PASS


def _parse_error_tag(fail_details: str, bc: dict) -> str:
    """Map benchmark failure lines to a canonical state name."""
    if st.STATE_TIMEOUT in fail_details:
        return st.STATE_TIMEOUT
    first = fail_details.split(';')[0].strip()
    raw = first.split()[0].rstrip(':')
    if raw.startswith(st.STATE_CRASHED):
        return st.STATE_CRASHED
    if raw.startswith('FAIL'):
        return st.STATE_DIFF
    if raw in (st.STATE_DIFF, st.STATE_TIMEOUT, st.STATE_SLOW):
        return raw
    return st.STATE_DIFF


def advance_next(stem_status: dict[str, str], build_curr: Path) -> str | None:
    """Mark the first TODO stem as WIP, delete its stale .o, return key."""
    for k in stem_status:
        if stem_status[k] == st.STATE_TODO:
            stem_status[k] = st.STATE_WIP
            sd, fn = k.split('/', 1)
            (build_curr / sd / f'{Path(fn).stem}.o').unlink(missing_ok=True)
            return k
    return None
