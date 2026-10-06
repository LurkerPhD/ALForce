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

    *bc* is a :class:`alcorpora.verify.counts.BenchCounts` instance.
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
    """Mark the first ready TODO stem as WIP, delete its stale object, return key."""
    key = _eligible_key(stem_status, dep_order, deps,
                        include_wip=False, allow_fallback=False)
    if key is None:
        return None
    stem_status[key] = st.STATE_WIP
    _remove_stem_objects(build_curr, key)
    return key


def _remove_stem_objects(build_curr: Path, key: str) -> None:
    """Delete the objects a stem could have produced, wherever they are.

    The stem's own object spelling is `generic_builder`'s
    (``_stem_object_names``); this finds them by NAME under the build tree
    rather than at a path built from the corpus's directory layout.  It used
    to unlink ``build_curr/<dir>/<stem>.o`` — NASTRAN-95's old layout — which
    under the flat build is a path that does not exist, and ``missing_ok``
    swallowed it, so the step silently did nothing.
    """
    from .generic_builder import _stem_object_names
    from alcorpora.private_protocol import canonical_stem
    names = set(_stem_object_names(key)) | {f'{canonical_stem(Path(key).name)}.o'}
    for name in names:
        for f in build_curr.rglob(name):
            try:
                f.unlink()
            except OSError:
                pass


def unconvertible_producers(stem_status: dict[str, str], deps) -> list[str]:
    """Mark TODO producers that can never convert; return the keys marked.

    A MODULE producer is only replaceable once every project-internal consumer
    of every module it defines has PASSed — that is ``producer_ready``.  When
    the loop finds nothing left to do, any producer still waiting is waiting
    on consumers that will never arrive; the run is over for it.  Marking it
    ``F2C_FAIL`` (the same terminal state ``find_bad_apples`` gives a bad
    apple) records WHY the run stopped, instead of leaving a TODO that looks
    identical to "not reached yet".

    The gate on *settled* consumers is what keeps this honest.  This loop
    re-scans from the top every iteration and pre-promotes the next stem to
    WIP, so a consumer in TODO/WIP is the normal mid-flight state of a chain
    that is working.  Only when EVERY consumer is terminal
    (:meth:`StemState.is_terminal` — PASS or a failure) is the producer's fate
    decided, and only a non-PASS consumer makes it unconvertible: all-PASS
    consumers mean it is READY, not dead.

    No side effects beyond the status map: the caller owns saving and logging.
    """
    marked: list[str] = []
    for key, status in stem_status.items():
        if status != st.STATE_TODO or not deps.is_producer(key):
            continue
        consumers = deps.consumers(key)
        if not consumers:
            continue
        states = [stem_status.get(c) for c in consumers]
        if any(s is None for s in states):
            continue  # an unknown consumer cannot settle the producer
        # Every consumer must be terminal (PASS or a failure).  Anything
        # else — TODO, WIP, not-yet-recorded — is still in flight.
        if not all(st.StemState(s).is_terminal() for s in states):
            continue
        if all(s == st.STATE_PASS for s in states):
            continue  # every consumer passed: this producer is READY
        stem_status[key] = st.STATE_F2C_FAIL
        marked.append(key)
    return marked
