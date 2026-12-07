"""cpp_candidates presence + freshness check and conversion trigger.

Same behavior as v1's _check_and_reconcile_cpp_candidates: compares the
newest src/ .py / runtime .h mtime against the oldest cpp_candidates
artifact; stale output is purged and regenerated.  A missing/empty
cpp_candidates (fresh target) also self-triggers the f2c pipeline — a
mixed build must never silently consume nothing.

Every reconvert decision funnels through :func:`ensure_current` — the one
place that runs the pipeline and the one place that prints it — so any
flow that actually triggers a conversion always prints the ``[F2C]``
line, no matter which entry point reached it (edd_loop, find_bad_apples,
full_cpp_sweep, the EDD fix flow's ``edd_reconvert``).  Before this
unification the same event was printed three ways (missing / stale / fix)
and the stale path used a no-timestamp ``log.raw`` line, so a reconvert
that really happened could be invisible on screen (observed 2026-08-29).
"""


import shutil

from git_utils import newest_mtime, oldest_mtime

from . import config
from . import f2c
from alcorpora.verify import log
from alcorpora.verify.log import Action


def ensure_current(ctx, *, reset: bool = False) -> bool:
    """Ensure cpp_candidates is present AND fresh; convert if not.

    The single choke point for every f2c (re)conversion triggered by the
    EDD/find_bad_apples/full_cpp_sweep flows.  Converts when *cpp_candidates*
    is missing/empty, or when src/ .py is newer than it (a runtime .h edit
    only needs an object rebuild — handled here too).  Every branch that
    runs the pipeline prints a timestamped ``[F2C]`` line, so a real
    conversion is always visible on screen.

    Returns True if a conversion or reconversion was triggered.
    """
    if _cpp_candidates_missing(ctx):
        return _reconvert(ctx, "cpp_candidates missing/empty — running f2c pipeline ...",
                          reset=reset, regenerate=True)
    return _reconcile_stale(ctx, reset=reset)


def _cpp_candidates_missing(ctx) -> bool:
    cpp_candidates = ctx.cpp_candidates
    return not (cpp_candidates.exists() and (
        any(cpp_candidates.rglob('*.cpp'))
        or (cpp_candidates / '_pipeline_done').exists()))


def _reconcile_stale(ctx, *, reset: bool) -> bool:
    """Check cpp_candidates freshness vs src/ .py/.h files and reconvert."""
    cpp_candidates = ctx.cpp_candidates
    done_sentinel = cpp_candidates / '_pipeline_done'

    newest_py = newest_mtime(config.PROJECT_ROOT, 'src/**/*.py')
    newest_rt_h = newest_mtime(config.PROJECT_ROOT, 'src/alforce/runtime/*.h')
    oldest_cpp = oldest_mtime(cpp_candidates, '*.cpp', recursive=True)
    if oldest_cpp == 0.0 and done_sentinel.exists():
        oldest_cpp = done_sentinel.stat().st_mtime

    if oldest_cpp == 0.0:
        return False

    py_stale = newest_py > oldest_cpp
    rt_stale = newest_rt_h > oldest_cpp

    if py_stale:
        return _reconvert(ctx, ".py newer than cpp_candidates → purging & reconverting ...",
                          reset=reset, regenerate=True)
    if rt_stale:
        # A runtime .h edit needs a recompile, not a reconvert: the
        # generated .cpp #include the headers, so the objects must be
        # rebuilt against the new headers, but the candidate sources stay
        # valid.  Record the handled generation, else the check re-fires on
        # every call — cpp_candidates mtime is untouched by a .h edit, so
        # ``newest_rt_h > oldest_cpp`` stays true forever and every
        # build_and_bench (prepare + each build) purges all .o again (the
        # repeat-message / always-full-rebuild bug).
        marker = cpp_candidates / '_runtime_rebuild_done'
        if marker.exists() and marker.stat().st_mtime >= newest_rt_h:
            return False
        log.action("runtime .h newer than cpp_candidates → purging all .o ...",
                   action=Action.PURGE)
        n_purged = _purge_stale_objects(ctx.build_curr)
        log.action(f"purged {n_purged} .o files", action=Action.PURGE)
        marker.write_text('')
        return True
    return False


def _purge_stale_objects(build_curr) -> int:
    """Remove every object under the build so the next build recompiles.

    The walk is over the WHOLE tree, not a corpus's directory names.  It used
    to be an explicit ``('mis', 'mds', 'bd')`` loop — NASTRAN-95's old
    hand-written-Makefile layout — and the flat build puts objects under
    ``build/CMakeFiles/...`` instead, so the loop globbed three directories
    that do not exist: it removed nothing, reported success, and wrote the
    handled-marker, permanently suppressing the retry it exists to perform.
    Asking the tree `rglob` finds the objects wherever the layout put them.
    """
    n = 0
    for f in sorted(build_curr.rglob('*.o')):
        try:
            f.unlink()
            n += 1
        except OSError:
            pass
    return n


def _reconvert(ctx, message: str, *, reset: bool, regenerate: bool) -> bool:
    """Purge cpp_candidates, re-run the f2c pipeline, refresh the overlay
    build files.  The one place that converts and prints."""
    log.action(message, action=Action.F2C)
    if ctx.cpp_candidates.exists():
        shutil.rmtree(ctx.cpp_candidates)
        log.action(f"purged {ctx.cpp_candidates}", action=Action.PURGE)
    f2c.run(ctx, reset=reset, force=False, explicit=False)
    if regenerate:
        pass_wip = ctx.pass_wip_set()
        # builder is only present on real build flows (edd/find_bad_apples/
        # sweep); unit-test contexts that only check the convert trigger do
        # not carry one and must not require it.
        builder = getattr(ctx, 'builder', None)
        if builder is not None:
            builder._regenerate_makefiles(ctx.build_curr, pass_wip,
                                          ctx.fflags, ctx.cxxflags)
    return True


def check_and_reconcile(ctx) -> bool:
    """Backward-compatible alias for :func:`ensure_current`.

    Kept so existing callers (build_and_bench, bl_setup,
    stem_reconcile_setup, full_cpp_sweep) need no change; new code should
    call :func:`ensure_current` directly.
    """
    return ensure_current(ctx)
