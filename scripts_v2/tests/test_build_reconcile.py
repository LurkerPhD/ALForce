"""Tests for cpp_candidates staleness reconciliation before mixed builds.

Every mixed C++/Fortran build funnels through ``build.build_and_bench``
(edd_loop and find_bad_apples both call it), so the cpp_candidates
freshness check must live there — otherwise a flow that does not remember
to call ``reconcile`` itself would build stale .cpp output.
"""

import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd import build  # noqa: E402
from edd import reconcile  # noqa: E402


def test_build_and_bench_reconciles_before_build(tmp_path, monkeypatch):
    """build_and_bench reconciles cpp_candidates staleness BEFORE the build
    consumes it, so every flow (edd_loop, find_bad_apples) gets the check
    even when the flow itself does not call reconcile."""
    calls = []

    class Builder:
        def _build_mixed(self, *a, **k):
            calls.append('build')
            return False, 'fail'  # stop before the benchmark stage

        def _regenerate_makefiles(self, *a, **k):
            calls.append('makefiles')

    class Args:
        jobs = 4

    class Ctx:
        stem_status = {'Source/a.f90': 'PASS'}
        builder = Builder()
        deps = None
        module_dirs = []
        build_curr = tmp_path
        cpp_candidates = tmp_path / 'cpp_candidates'
        args = Args()
        fflags = []
        cxxflags = []

        def pass_wip_set(self):
            return set()

    def fake_reconcile(ctx):
        calls.append('reconcile')
        return False

    monkeypatch.setattr(build.reconcile, 'ensure_current', fake_reconcile)
    ok, _out, _details, _elapsed = build.build_and_bench(
        Ctx(), clean=False, prev_converted=None, incremental_override=False)
    assert not ok
    assert calls == ['reconcile', 'build']


def test_build_and_bench_converts_when_candidates_missing(tmp_path, monkeypatch):
    """build_and_bench (find_bad_apples' build path) triggers the f2c
    pipeline when cpp_candidates is missing — a fresh target must not
    silently build every stem from Fortran."""
    calls = []
    assert not (tmp_path / 'cpp_candidates').exists()

    class Builder:
        def _build_mixed(self, *a, **k):
            calls.append('build')
            return False, 'fail'  # stop before the benchmark stage

        def _regenerate_makefiles(self, *a, **k):
            calls.append('makefiles')

    class Args:
        jobs = 4

    class Ctx:
        stem_status = {'Source/a.f90': 'PASS'}
        builder = Builder()
        deps = None
        module_dirs = []
        build_curr = tmp_path
        cpp_candidates = tmp_path / 'cpp_candidates'
        args = Args()
        fflags = []
        cxxflags = []

        def pass_wip_set(self):
            return set()

    def fake_f2c_run(ctx, **kw):
        calls.append('f2c')

    monkeypatch.setattr(reconcile.f2c, 'run', fake_f2c_run)
    ok, _out, _details, _elapsed = build.build_and_bench(
        Ctx(), clean=False, prev_converted=None, incremental_override=False)
    assert not ok
    # ensure_current (missing → convert + overlay refresh) then the build
    assert calls == ['f2c', 'makefiles', 'build']


def test_check_and_reconcile_converts_when_candidates_missing(tmp_path,
                                                              monkeypatch):
    """cpp_candidates missing → reconcile self-triggers the f2c pipeline
    instead of returning early (a build would otherwise consume nothing
    and every stem falls back to Fortran)."""
    calls = []
    assert not (tmp_path / 'cpp_candidates').exists()

    class Args:
        pass

    class Ctx:
        build_curr = tmp_path
        cpp_candidates = tmp_path / 'cpp_candidates'
        fflags = []
        cxxflags = []
        args = Args()

        def pass_wip_set(self):
            return set()

    monkeypatch.setattr(reconcile.f2c, 'run',
                        lambda ctx, **kw: calls.append('f2c'))

    assert reconcile.ensure_current(Ctx()) is True
    assert calls == ['f2c']


def test_check_and_reconcile_converts_when_candidates_empty(tmp_path,
                                                            monkeypatch):
    """cpp_candidates exists but has no output (no .cpp, no sentinel —
    e.g. an interrupted reconvert) → reconcile self-triggers f2c."""
    calls = []
    (tmp_path / 'cpp_candidates').mkdir()

    class Args:
        pass

    class Ctx:
        build_curr = tmp_path
        cpp_candidates = tmp_path / 'cpp_candidates'
        fflags = []
        cxxflags = []
        args = Args()

        def pass_wip_set(self):
            return set()

    monkeypatch.setattr(reconcile.f2c, 'run',
                        lambda ctx, **kw: calls.append('f2c'))

    assert reconcile.ensure_current(Ctx()) is True
    assert calls == ['f2c']


def test_check_and_reconcile_skips_convert_when_candidates_ready(tmp_path,
                                                                 monkeypatch):
    """cpp_candidates with pipeline output (sentinel present) → no f2c
    conversion; the normal staleness path runs."""
    calls = []
    cpp = tmp_path / 'cpp_candidates'
    cpp.mkdir()
    (cpp / '_pipeline_done').touch()

    class Args:
        pass

    class Ctx:
        build_curr = tmp_path
        cpp_candidates = cpp
        fflags = []
        cxxflags = []
        args = Args()

        def pass_wip_set(self):
            return set()

    monkeypatch.setattr(reconcile.f2c, 'run',
                        lambda ctx, **kw: calls.append('f2c'))

    assert reconcile.ensure_current(Ctx()) is False
    assert calls == []


def test_reconcile_reconverts_when_src_newer(tmp_path, monkeypatch):
    """src/ .py newer than cpp_candidates → stale output is purged and
    reconverted (f2c.run) so the next build consumes fresh .cpp.

    PROJECT_ROOT is monkeypatched to the tmp project so the check globs
    only the scratch ``src/`` tree — never the real repository.
    """
    from edd import config as cfg_mod

    root = tmp_path / 'proj'
    src = root / 'src' / 'passes'
    src.mkdir(parents=True)
    (src / 'pipeline_def.py').write_text('x')
    (src / 'pipeline_def.py').touch()  # now
    monkeypatch.setattr(cfg_mod, 'PROJECT_ROOT', root)

    cpp = root / 'cpp_candidates'
    cpp.mkdir()
    (cpp / 'a.cpp').write_text('int a;')
    (cpp / '_pipeline_done').touch()
    old = time.time() - 1000
    for p in (cpp / 'a.cpp', cpp / '_pipeline_done'):
        os.utime(p, (old, old))

    calls = []

    class Builder:
        def _regenerate_makefiles(self, *a, **k):
            calls.append('makefiles')

    class Args:
        pass

    class Ctx:
        builder = Builder()
        build_curr = root
        cpp_candidates = cpp
        fflags = []
        cxxflags = []
        args = Args()

        def pass_wip_set(self):
            return set()

    monkeypatch.setattr(reconcile.f2c, 'run',
                        lambda ctx, **kw: calls.append('f2c'))

    assert reconcile.ensure_current(Ctx()) is True
    assert calls == ['f2c', 'makefiles']
    assert not cpp.exists()  # purged before reconvert


def test_rt_h_stale_purges_once_not_forever(tmp_path, monkeypatch):
    """A runtime .h newer than cpp_candidates purges the stale .o exactly
    once per header generation.  The predicate compares the .h against
    cpp_candidates mtime, which a .h edit does not change, so without a
    handled-marker every check_and_reconcile call (bisect_prepare + each
    build_and_bench) would re-report and re-purge — the repeat-message /
    always-full-rebuild bug (find_bad_apples showed the purge on every
    build)."""
    from edd import config as cfg_mod

    root = tmp_path / 'proj'
    rt = root / 'src' / 'alforce' / 'runtime'
    rt.mkdir(parents=True)
    (rt / 'common.h').write_text('x')
    (rt / 'common.h').touch()  # now — newer than the candidates below
    monkeypatch.setattr(cfg_mod, 'PROJECT_ROOT', root)

    cpp = root / 'cpp_candidates'
    cpp.mkdir()
    (cpp / 'a.cpp').write_text('int a;')
    (cpp / '_pipeline_done').touch()
    old = time.time() - 1000
    for p in (cpp / 'a.cpp', cpp / '_pipeline_done'):
        os.utime(p, (old, old))

    class Args:
        pass

    class Ctx:
        build_curr = root / 'curr'
        cpp_candidates = cpp
        fflags = []
        cxxflags = []
        args = Args()

        def pass_wip_set(self):
            return set()

    mis = Ctx.build_curr / 'mis'
    mis.mkdir(parents=True)
    obj = mis / 'a.o'
    obj.write_text('')
    os.utime(obj, (old, old))

    assert reconcile.ensure_current(Ctx()) is True
    assert not obj.exists()  # stale object purged

    # The same header generation must not re-fire on any later check.
    assert reconcile.ensure_current(Ctx()) is False

    # A *new* header generation does trigger again.
    os.utime(rt / 'common.h', (time.time() + 100, time.time() + 100))
    assert reconcile.ensure_current(Ctx()) is True
