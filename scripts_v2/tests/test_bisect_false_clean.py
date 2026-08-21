"""Tests for bisect batch build-artifact verification (false-clean guard).

A batch is only clean if its stems actually compiled as C++.  If the
overlay apply silently failed (stem stays .f90, or no .cpp destination),
the stem falls back to native Fortran, the build may still pass, and the
batch would be promoted to clean without ever testing the C++ — a false
clean (the all-cpp bisect bug family).  ``_batch_stems_verified`` checks
the overlay state and the produced .cpp.o, and ``bisect_batch_classify``
aborts instead of recording an unverified clean.
"""
import sys
import json
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd.modules import bisect_mods as bm  # noqa: E402
from edd.mod import NEXT, ABORT  # noqa: E402


def _make_ctx(tmp_path):
    class Args:
        batches = 3
        fix = False

    class Ctx:
        target_dir = tmp_path
        build_curr = tmp_path / 'curr'
        args = Args()

    ctx = Ctx()
    (tmp_path / 'curr' / 'src_overlay' / 'Source').mkdir(parents=True)
    (tmp_path / 'curr' / '_build').mkdir(parents=True)
    return ctx


def test_verified_when_cpp_and_object_present(tmp_path):
    """A stem with overlay .cpp (no .f90) and a .cpp.o is verified."""
    ctx = _make_ctx(tmp_path)
    (ctx.build_curr / 'src_overlay' / 'Source' / 'A.cpp').write_text('int x;')
    (ctx.build_curr / 'src_overlay' / 'Source' / 'B.f90').unlink(missing_ok=True)
    (ctx.build_curr / '_build' / 'A.cpp.o').write_text('')
    assert bm._batch_stems_verified(ctx, ['SUB/A.f90'])


def test_unverified_when_f90_remains(tmp_path):
    """A stem still present as .f90 in the overlay is NOT verified — the
    .cpp replacement was not applied, so it compiled as Fortran."""
    ctx = _make_ctx(tmp_path)
    (ctx.build_curr / 'src_overlay' / 'Source' / 'A.cpp').write_text('int x;')
    (ctx.build_curr / 'src_overlay' / 'Source' / 'A.f90').write_text('x')
    (ctx.build_curr / '_build' / 'A.cpp.o').write_text('')
    assert not bm._batch_stems_verified(ctx, ['SUB/A.f90'])


def test_unverified_when_object_missing(tmp_path):
    """A stem with overlay .cpp but no compiled .cpp.o is NOT verified."""
    ctx = _make_ctx(tmp_path)
    (ctx.build_curr / 'src_overlay' / 'Source' / 'A.cpp').write_text('int x;')
    assert not bm._batch_stems_verified(ctx, ['SUB/A.f90'])


def test_unverified_when_cpp_missing(tmp_path):
    """A stem with no overlay .cpp at all is NOT verified."""
    ctx = _make_ctx(tmp_path)
    (ctx.build_curr / 'src_overlay' / 'Source' / 'A.f90').write_text('x')
    assert not bm._batch_stems_verified(ctx, ['SUB/A.f90'])


def test_classify_aborts_on_false_clean(tmp_path, monkeypatch):
    """A green batch whose stems were not compiled as C++ aborts instead of
    promoting the batch to clean."""
    ctx = _make_ctx(tmp_path)
    # batch stem A has overlay .cpp + .cpp.o → verified; stem B has only
    # .f90 → NOT verified, so the whole batch must abort.
    (ctx.build_curr / 'src_overlay' / 'Source' / 'A.cpp').write_text('int x;')
    (ctx.build_curr / '_build' / 'A.cpp.o').write_text('')
    (ctx.build_curr / 'src_overlay' / 'Source' / 'B.f90').write_text('x')

    class Counts:
        crash = 0
        timeout = 0
        diff = 0
    monkeypatch.setattr(bm.count.BenchCounts, 'parse',
                        staticmethod(lambda *a: Counts()))
    ctx.batch = ['SUB/A.f90', 'SUB/B.f90']
    ctx.build_ok = True
    ctx.output = ''
    ctx.fail_details = None
    ctx.batch_level = 1
    ctx.cur_parent = None
    ctx.cur_seq = 1
    ctx.clean = set()
    ctx.suspect = ['SUB/A.f90', 'SUB/B.f90']
    ctx.stem_status = {'SUB/A.f90': 'PASS', 'SUB/B.f90': 'PASS'}
    ctx.cur_layer = 0
    monkeypatch.setattr(bm, '_save_state', lambda c: None)
    monkeypatch.setattr(bm, '_emit_event', lambda c, e: None)
    monkeypatch.setattr(bm.log, 'action', lambda *a, **k: None)
    assert bm.bisect_batch_classify(ctx) == ABORT
    assert ctx.clean == set()


def test_classify_promotes_when_verified(tmp_path, monkeypatch):
    """A green batch whose stems all compiled as C++ promotes to clean."""
    ctx = _make_ctx(tmp_path)
    (ctx.build_curr / 'src_overlay' / 'Source' / 'A.cpp').write_text('int x;')
    (ctx.build_curr / '_build' / 'A.cpp.o').write_text('')

    class Counts:
        crash = 0
        timeout = 0
        diff = 0
    monkeypatch.setattr(bm.count.BenchCounts, 'parse',
                        staticmethod(lambda *a: Counts()))
    ctx.batch = ['SUB/A.f90']
    ctx.build_ok = True
    ctx.output = ''
    ctx.fail_details = None
    ctx.batch_level = 1
    ctx.cur_parent = None
    ctx.cur_seq = 1
    ctx.clean = set()
    ctx.suspect = ['SUB/A.f90']
    ctx.stem_status = {'SUB/A.f90': 'PASS'}
    ctx.cur_layer = 0
    monkeypatch.setattr(bm, '_save_state', lambda c: None)
    monkeypatch.setattr(bm, '_emit_event', lambda c, e: None)
    monkeypatch.setattr(bm.log, 'action', lambda *a, **k: None)
    assert bm.bisect_batch_classify(ctx) == NEXT
    assert ctx.clean == {'SUB/A.f90'}
