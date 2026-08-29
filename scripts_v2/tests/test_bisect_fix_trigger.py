"""Tests: find_bad_apples fix trigger honors config.json edd.fix_trigger_states.

edd_loop gates its fix flow on ``ctx.tuning.fix_trigger_states`` (loaded from
config.json "edd" section).  find_bad_apples must behave identically: a
confirmed bad apple only runs the EDD fix flow when its classified state
(BUILD_FAIL / CRASHED / DIFF / SLOW / TIMEOUT) is in that list.  Removing
e.g. TIMEOUT from config.json therefore stops bisect from burning an
error-to-test/fix flow on a pure-timing TIMEOUT stem.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd.config import Tuning  # noqa: E402
from edd.modules import bisect_mods as bm  # noqa: E402
from edd.mod import NEXT  # noqa: E402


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


def _seed_cpp_artifacts(tmp_path, key='SUB/A.f90'):
    """Materialize cpp_candidates/.cpp + .h for a stem (converted but bad)."""
    subdir, fname = key.split('/', 1)
    stem = Path(fname).stem
    cand = tmp_path / 'cpp_candidates' / subdir
    cand.mkdir(parents=True, exist_ok=True)
    (cand / f'{stem}.cpp').write_text('int x;')
    (cand / f'{stem}.h').write_text('')
    return cand


def _counts():
    return type('Counts', (), {'crash': 0, 'timeout': 0, 'diff': 0})


def _fail_ctx(tmp_path, fail_details, build_ok=True):
    """Ctx wired for bisect_batch_classify with a failed single-stem batch."""
    ctx = _make_ctx(tmp_path)
    ctx.batch = ['SUB/A.f90']
    ctx.build_ok = build_ok
    ctx.output = ''
    ctx.fail_details = fail_details
    ctx.batch_level = 2
    ctx.cur_parent = None
    ctx.cur_seq = 7
    ctx.clean = set()
    ctx.bad = set()
    ctx.suspect = list(ctx.batch)
    ctx.stem_status = {k: 'PASS' for k in ctx.batch}
    ctx.cur_layer = 0
    ctx.batch_queue = []
    ctx.timeout_retried = set()
    ctx.args.fix = True
    return ctx


def _run(ctx, monkeypatch, tuning_states):
    ctx.tuning = Tuning(fix_trigger_states=tuning_states)
    fix_calls = []
    monkeypatch.setattr(bm.count.BenchCounts, 'parse',
                        staticmethod(lambda *a: _counts()))
    monkeypatch.setattr(bm, '_fix_bad_stem',
                        lambda c, k: fix_calls.append(k) or 'giveup')
    monkeypatch.setattr(bm, '_save_state', lambda c: None)
    monkeypatch.setattr(bm, '_emit_event', lambda c, e: None)
    monkeypatch.setattr(bm.log, 'action', lambda *a, **k: None)
    sig = bm.bisect_batch_classify(ctx)
    return sig, fix_calls, ctx


def test_diff_triggered_when_in_trigger_states(tmp_path, monkeypatch):
    """DIFF in fix_trigger_states → EDD fix flow runs for the bad apple."""
    ctx = _fail_ctx(tmp_path, 'FAIL SUB/A.bdf (3 diffs, 1.2s)')
    sig, fix_calls, _ = _run(
        ctx, monkeypatch,
        ('BUILD_FAIL', 'CRASHED', 'DIFF', 'SLOW', 'TIMEOUT'))
    assert sig == NEXT
    assert fix_calls == ['SUB/A.f90']


def test_crashed_triggered_by_default(tmp_path, monkeypatch):
    """CRASHED is in the default trigger list → fix flow runs."""
    ctx = _fail_ctx(tmp_path, 'CRASHED SUB/A.bdf')
    sig, fix_calls, _ = _run(ctx, monkeypatch, Tuning().fix_trigger_states)
    assert sig == NEXT
    assert fix_calls == ['SUB/A.f90']


def test_build_fail_triggered_by_default(tmp_path, monkeypatch):
    """BUILD_FAIL (build_ok False) is in the default list → fix flow runs."""
    ctx = _fail_ctx(tmp_path, 'g++: error: undefined reference',
                    build_ok=False)
    sig, fix_calls, _ = _run(ctx, monkeypatch, Tuning().fix_trigger_states)
    assert sig == NEXT
    assert fix_calls == ['SUB/A.f90']


def test_timeout_not_triggered_when_removed_from_config(tmp_path, monkeypatch):
    """TIMEOUT removed from config.json edd.fix_trigger_states → no fix flow;
    the stem falls back to Fortran (cpp artifacts retired, status PASS)."""
    ctx = _fail_ctx(tmp_path, 'TIMEOUT SUB/A.bdf (60.0s > 60s)')
    ctx.timeout_retried = {(tuple(sorted(ctx.batch)), ctx.batch_level)}
    cand = _seed_cpp_artifacts(tmp_path)
    ctx.cpp_candidates = tmp_path / 'cpp_candidates'
    sig, fix_calls, ctx = _run(
        ctx, monkeypatch,
        ('BUILD_FAIL', 'CRASHED', 'DIFF', 'SLOW'))  # TIMEOUT excluded
    assert sig == NEXT
    assert fix_calls == []
    # Fallback to Fortran: the stem IS a bad apple (its C++ failed) but the
    # .cpp/.h are retired so the build contract compiles the Fortran source.
    # It lands in ctx.bad — NOT clean — so dependency gating treats it as a
    # still-Fortran consumer and its producers stay deferred.
    assert ctx.bad == {'SUB/A.f90'}
    assert ctx.stem_status['SUB/A.f90'] == 'F2C_FAIL'
    assert not (cand / 'A.cpp').exists()
    assert not (cand / 'A.h').exists()


def test_fix_flag_off_never_triggers(tmp_path, monkeypatch):
    """Without --fix nothing is in the fix target → every bad apple falls
    back to Fortran, regardless of trigger states."""
    ctx = _fail_ctx(tmp_path, 'FAIL SUB/A.bdf (3 diffs, 1.2s)')
    ctx.args.fix = False
    cand = _seed_cpp_artifacts(tmp_path)
    ctx.cpp_candidates = tmp_path / 'cpp_candidates'
    sig, fix_calls, ctx = _run(
        ctx, monkeypatch,
        ('BUILD_FAIL', 'CRASHED', 'DIFF', 'SLOW', 'TIMEOUT'))
    assert sig == NEXT
    assert fix_calls == []
    # Same as above: fallback-to-Fortran lands in ctx.bad (the stem's C++
    # conversion failed), status F2C_FAIL, artifacts retired so the build
    # compiles the Fortran source.
    assert ctx.bad == {'SUB/A.f90'}
    assert ctx.stem_status['SUB/A.f90'] == 'F2C_FAIL'
    assert not (cand / 'A.cpp').exists()
    assert not (cand / 'A.h').exists()


def test_fix_giveup_still_marks_bad(tmp_path, monkeypatch):
    """A triggered fix that gives up leaves the stem F2C_FAIL (no fallback)."""
    ctx = _fail_ctx(tmp_path, 'FAIL SUB/A.bdf (3 diffs, 1.2s)')
    cand = _seed_cpp_artifacts(tmp_path)
    ctx.cpp_candidates = tmp_path / 'cpp_candidates'
    sig, fix_calls, ctx = _run(
        ctx, monkeypatch,
        ('BUILD_FAIL', 'CRASHED', 'DIFF', 'SLOW', 'TIMEOUT'))
    assert sig == NEXT
    assert fix_calls == ['SUB/A.f90']        # fix ran
    assert ctx.bad == {'SUB/A.f90'}          # gave up → bad, kept artifacts
    assert ctx.stem_status['SUB/A.f90'] == 'F2C_FAIL'
    assert (cand / 'A.cpp').exists()
