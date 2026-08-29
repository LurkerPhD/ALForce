"""Decision blocks: pure functions that read state and return a decision.

These are the "judgment" blocks of the EDD loop — no side effects, so the
flow can be re-ordered or replaced without touching the rest.
"""


from pathlib import Path

from . import state as st


def _eligible_key(stem_status: dict[str, str], dep_order, deps,
                  include_wip: bool, allow_fallback: bool) -> str | None:
    """Core dependency-aware stem selection."""
    ordered = list(dep_order) if dep_order is not None else list(stem_status)
    build_fail_key = ''
    for s in ordered:
        st_ = stem_status.get(s)
        # F2C_FAIL stems are never auto-retried by the loop.
        if st_ and st_ is st.StemState.F2C_FAIL:
            continue
        if st_ == st.STATE_TODO or (include_wip and st_ == st.STATE_WIP):
            if deps is None or deps.producer_ready(s, stem_status):
                return s
            continue
        if allow_fallback and st_ == st.STATE_BUILD and not build_fail_key:
            if deps is None or deps.producer_ready(s, stem_status):
                build_fail_key = s
    return build_fail_key or None


def select_next_stem(stem_status: dict[str, str], dep_order=None,
                     deps=None) -> str | None:
    """Pick the next stem: TODO/WIP first, BUILD_FAIL only as fallback.

    F2C_FAIL stems are never auto-retried by the loop.  When *deps* is
    supplied, a MODULE producer is skipped until all of its consumers are
    PASS.
    """
    return _eligible_key(stem_status, dep_order, deps,
                         include_wip=True, allow_fallback=True)


def classify(build_ok: bool, fail_details: str, bc) -> str:
    """Decide the stem status from build/benchmark results.

    *bc* is a :class:`edd.count.BenchCounts` instance.
    """
    if not build_ok:
        return st.STATE_BUILD
    if fail_details:
        return _parse_error_tag(fail_details, bc)
    return st.STATE_PASS


def _parse_error_tag(fail_details: str, bc) -> str:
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


def advance_next(stem_status: dict[str, str], build_curr: Path,
                 dep_order=None, deps=None) -> str | None:
    """Mark the first ready TODO stem as WIP, delete stale .o, return key."""
    key = _eligible_key(stem_status, dep_order, deps,
                        include_wip=False, allow_fallback=False)
    if key is None:
        return None
    stem_status[key] = st.STATE_WIP
    sd, fn = key.split('/', 1)
    (build_curr / sd / f'{Path(fn).stem}.o').unlink(missing_ok=True)
    return key
