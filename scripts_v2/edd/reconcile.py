"""cpp_candidates presence + freshness check and conversion trigger.

Same behavior as v1's _check_and_reconcile_cpp_candidates: compares the
newest src/ .py / runtime .h mtime against the oldest cpp_candidates
artifact; stale output is purged and regenerated.  A missing/empty
cpp_candidates (fresh target) also self-triggers the f2c pipeline — a
mixed build must never silently consume nothing.
"""


import shutil

from git_utils import newest_mtime, oldest_mtime

from . import config
from . import f2c
from . import log


def ensure_cpp_candidates(ctx) -> bool:
    """Run the f2c pipeline when *cpp_candidates* is missing or empty.

    The staleness check below returns early when the directory is absent,
    so a flow starting from a fresh target would otherwise build every
    stem from Fortran and report a false clean.  Any flow that needs
    cpp_candidates for a mixed build must self-trigger conversion.
    """
    cpp_candidates = ctx.cpp_candidates
    if cpp_candidates.exists() and (
            any(cpp_candidates.rglob('*.cpp'))
            or (cpp_candidates / '_pipeline_done').exists()):
        return False
    log.raw(f"    {log.C['yellow']}cpp_candidates missing/empty — "
            f"running f2c pipeline{log.C['reset']}")
    f2c.run(ctx, reset=False, force=False, explicit=False)
    return True


def check_and_reconcile(ctx) -> bool:
    """Check cpp_candidates presence/freshness vs src/ .py/.h files.

    Returns True if a conversion or reconversion was triggered.
    """
    if ensure_cpp_candidates(ctx):
        return True
    cpp_candidates = ctx.cpp_candidates

    done_sentinel = cpp_candidates / '_pipeline_done'

    newest_py = newest_mtime(config.PROJECT_ROOT, 'src/**/*.py')
    newest_rt_h = newest_mtime(config.PROJECT_ROOT, 'src/runtime/*.h')
    oldest_cpp = oldest_mtime(cpp_candidates, '*.cpp', recursive=True)
    if oldest_cpp == 0.0 and done_sentinel.exists():
        oldest_cpp = done_sentinel.stat().st_mtime

    if oldest_cpp == 0.0:
        return False

    py_stale = newest_py > oldest_cpp
    rt_stale = newest_rt_h > oldest_cpp

    if py_stale:
        log.raw(f"    {log.C['yellow']}.py newer than cpp_candidates → purging & reconverting{log.C['reset']}")
        shutil.rmtree(cpp_candidates)
        f2c.run(ctx, reset=False, force=False, explicit=False)
        pass_wip = ctx.pass_wip_set()
        ctx.builder._regenerate_makefiles(ctx.build_curr, pass_wip,
                                          ctx.fflags, ctx.cxxflags)
        return True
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
        log.raw(f"    {log.C['yellow']}runtime .h newer than cpp_candidates → purging all .o{log.C['reset']}")
        for sub in ('mis', 'mds', 'bd'):
            d = ctx.build_curr / sub
            for f in d.glob('*.o'):
                f.unlink(missing_ok=True)
        marker.write_text('')
        return True
    return False
