"""cpp_candidates freshness check + reconversion trigger.

Same behavior as v1's _check_and_reconcile_cpp_candidates: compares the
newest src/ .py / runtime .h mtime against the oldest cpp_candidates
artifact; stale output is purged and regenerated.
"""
from __future__ import annotations

import shutil

from git_utils import newest_mtime, oldest_mtime

from . import f2c
from . import log
from .config import PROJECT_ROOT


def check_and_reconcile(ctx) -> bool:
    """Check cpp_candidates staleness vs src/ .py/.h files.

    Returns True if a reconversion was triggered.
    """
    cpp_candidates = ctx.cpp_candidates
    if not cpp_candidates.exists():
        return False

    done_sentinel = cpp_candidates / '_pipeline_done'

    newest_py = newest_mtime(PROJECT_ROOT, 'src/**/*.py')
    newest_rt_h = newest_mtime(PROJECT_ROOT, 'src/runtime/*.h')
    oldest_cpp = oldest_mtime(cpp_candidates, '*.cpp', recursive=True)
    if oldest_cpp == 0.0 and done_sentinel.exists():
        oldest_cpp = done_sentinel.stat().st_mtime

    if oldest_cpp == 0.0:
        return False

    py_stale = newest_py > oldest_cpp
    rt_stale = newest_rt_h > oldest_cpp

    if py_stale:
        print(f"    {log.C['yellow']}.py newer than cpp_candidates → purging & reconverting{log.C['reset']}")
        shutil.rmtree(cpp_candidates)
        f2c.run(ctx, reset=False, force=False, timeout=7200, explicit=False)
        pass_wip = ctx.pass_wip_set()
        ctx.builder._regenerate_makefiles(ctx.build_curr, pass_wip,
                                          ctx.fflags, ctx.cxxflags)
        return True
    if rt_stale:
        print(f"    {log.C['yellow']}runtime .h newer than cpp_candidates → purging all .o{log.C['reset']}")
        for sub in ('mis', 'mds', 'bd'):
            d = ctx.build_curr / sub
            for f in d.glob('*.o'):
                f.unlink(missing_ok=True)
        return True
    return False
