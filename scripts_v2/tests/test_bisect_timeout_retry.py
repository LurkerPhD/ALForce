"""Tests for bisect TIMEOUT-only retry and .cpp.o freshness gating.

A pure-TIMEOUT benchmark failure is usually environment timing variance:
a deck whose runtime sits at the per-deck timeout flips PASS/FAIL with
machine load, unrelated to the batch stems (observed: mitc8 Raasch hook
16-32s on quiet runs vs 60.0s > 60s timeout under load).  Bisecting such
a batch — or declaring a single stem bad — off one flaky timeout burns an
expensive error-to-test/fix flow on an innocent stem, so the batch is
retried once before splitting.  ``_batch_stems_verified`` additionally
rejects a .cpp.o that is older than the candidate .cpp it was built from
(a stale-object reuse would be a false clean).
"""
import os
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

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


def _timeout_counts(n_timeout=1):
    return type('Counts', (), {'crash': 0, 'timeout': n_timeout, 'diff': 0})


def _classify_ctx(tmp_path, batch, fail_details, counts):
    """Ctx wired for bisect_batch_classify with a failed batch."""
    ctx = _make_ctx(tmp_path)
    ctx.batch = batch
    ctx.build_ok = True
    ctx.output = ''
    ctx.fail_details = fail_details
    ctx.batch_level = 2
    ctx.cur_parent = None
    ctx.cur_seq = 7
    ctx.clean = set()
    ctx.bad = set()
    ctx.suspect = list(batch)
    ctx.stem_status = {k: 'PASS' for k in batch}
    ctx.cur_layer = 0
    ctx.batch_queue = []
    ctx.timeout_retried = set()
    return ctx


def test_pure_timeout_retries_batch_not_split(tmp_path, monkeypatch):
    """A TIMEOUT-only failure re-queues the same batch instead of splitting
    or judging a single stem bad."""
    ctx = _classify_ctx(
        tmp_path, ['SUB/A.f90', 'SUB/B.f90'],
        'TIMEOUT vic/10/NAS S30 mitc8 Raasch hook.bdf (60.0s > 60s)',
        _timeout_counts())
    monkeypatch.setattr(bm.count.BenchCounts, 'parse',
                        staticmethod(lambda *a: _timeout_counts()))
    monkeypatch.setattr(bm, '_save_state', lambda c: None)
    monkeypatch.setattr(bm, '_emit_event', lambda c, e: None)
    monkeypatch.setattr(bm.log, 'action', lambda *a, **k: None)

    assert bm.bisect_batch_classify(ctx) == NEXT
    # Same batch re-queued, not split into sub-batches, nothing promoted.
    assert len(ctx.batch_queue) == 1
    assert ctx.batch_queue[0][0] == ctx.batch
    assert ctx.batch_queue[0][1] == ctx.batch_level
    assert ctx.clean == set()
    assert ctx.timeout_retried == {(tuple(sorted(ctx.batch)), 2)}


def test_single_stem_timeout_retries_not_bad(tmp_path, monkeypatch):
    """A single-stem TIMEOUT is retried once before being declared bad."""
    ctx = _classify_ctx(
        tmp_path, ['UTIL/WRITE_MATRIX_1.f90'],
        'TIMEOUT vic/10/NAS S30 mitc8 Raasch hook.bdf (60.0s > 60s)',
        _timeout_counts())
    monkeypatch.setattr(bm.count.BenchCounts, 'parse',
                        staticmethod(lambda *a: _timeout_counts()))
    monkeypatch.setattr(bm, '_save_state', lambda c: None)
    monkeypatch.setattr(bm, '_emit_event', lambda c, e: None)
    monkeypatch.setattr(bm.log, 'action', lambda *a, **k: None)

    assert bm.bisect_batch_classify(ctx) == NEXT
    assert len(ctx.batch_queue) == 1          # retried, not judged bad
    assert ctx.bad == set()
    assert ctx.stem_status['UTIL/WRITE_MATRIX_1.f90'] == 'PASS'


def test_second_timeout_splits_or_bad(tmp_path, monkeypatch):
    """After one retry, a repeated TIMEOUT follows the normal FAIL path:
    multi-stem batches split, single stems become bad."""
    ctx = _classify_ctx(
        tmp_path, ['SUB/A.f90', 'SUB/B.f90'],
        'TIMEOUT vic/10/NAS S30 mitc8 Raasch hook.bdf (60.0s > 60s)',
        _timeout_counts())
    ctx.timeout_retried = {(tuple(sorted(ctx.batch)), 2)}
    monkeypatch.setattr(bm.count.BenchCounts, 'parse',
                        staticmethod(lambda *a: _timeout_counts()))
    monkeypatch.setattr(bm, '_save_state', lambda c: None)
    monkeypatch.setattr(bm, '_emit_event', lambda c, e: None)
    monkeypatch.setattr(bm.log, 'action', lambda *a, **k: None)

    assert bm.bisect_batch_classify(ctx) == NEXT
    # Split into sub-batches (batches=3 → ceil(2/3)=1, two sub-batches).
    assert len(ctx.batch_queue) == 2
    assert ctx.clean == set()


def test_mixed_timeout_and_diff_splits_immediately(tmp_path, monkeypatch):
    """A batch failing with TIMEOUT *and* DIFF is a real failure — no retry."""
    ctx = _classify_ctx(
        tmp_path, ['SUB/A.f90', 'SUB/B.f90'],
        'TIMEOUT x.bdf (60.0s > 60s); FAIL y.bdf (3 diffs, 1.2s)',
        _timeout_counts())
    monkeypatch.setattr(bm.count.BenchCounts, 'parse',
                        staticmethod(lambda *a: _timeout_counts()))
    monkeypatch.setattr(bm, '_save_state', lambda c: None)
    monkeypatch.setattr(bm, '_emit_event', lambda c, e: None)
    monkeypatch.setattr(bm.log, 'action', lambda *a, **k: None)

    assert bm.bisect_batch_classify(ctx) == NEXT
    assert len(ctx.batch_queue) == 2          # split immediately
    assert ctx.timeout_retried == set()


def _mystran_verify():
    """MYSTRAN's `_stem_compiled_as_cpp`, where the freshness rule lives.

    Through the SEAM: the corpus is described by data now, so the builder is
    obtained from its config rather than imported from a corpus module.  The
    member is the same `BUILDER_CONTRACT` slot it always was.
    """
    import json
    root = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(root))
    from edd.builder_seam import builder_for
    from edd.config import resolve_corpus_config_path
    cfg = json.loads(resolve_corpus_config_path('f2c_mystran.json', root).read_text(encoding='utf-8'))
    cfg['_config_dir'] = str(root)
    return builder_for(cfg, target_dir=root / 'build_mystran')._stem_compiled_as_cpp


def test_freshness_gate_rejects_stale_object(tmp_path):
    """A .cpp.o older than its candidate .cpp is NOT compiled-as-C++.

    The freshness rule belongs to the corpus (only the builder knows where
    its objects and candidates live), so this drives the MYSTRAN builder's
    implementation directly rather than the harness.
    """
    verify = _mystran_verify()
    build = tmp_path / 'curr'
    (build / 'src_overlay' / 'Source').mkdir(parents=True)
    (build / '_build').mkdir(parents=True)
    (build / 'src_overlay' / 'Source' / 'A.cpp').write_text('int x;')
    cand = tmp_path / 'cpp_candidates' / 'SUB'
    cand.mkdir(parents=True)
    cpp = cand / 'A.cpp'
    cpp.write_text('int x;')
    obj = build / '_build' / 'A.cpp.o'
    obj.write_text('')
    now = time.time()
    os.utime(obj, (now - 3600, now - 3600))   # compiled BEFORE the candidate
    os.utime(cpp, (now, now))
    assert not verify(build, 'SUB/A.f90', tmp_path / 'cpp_candidates')


def test_freshness_gate_accepts_current_object(tmp_path):
    """A .cpp.o at least as new as its candidate .cpp verifies."""
    verify = _mystran_verify()
    build = tmp_path / 'curr'
    (build / 'src_overlay' / 'Source').mkdir(parents=True)
    (build / '_build').mkdir(parents=True)
    (build / 'src_overlay' / 'Source' / 'A.cpp').write_text('int x;')
    cand = tmp_path / 'cpp_candidates' / 'SUB'
    cand.mkdir(parents=True)
    cpp = cand / 'A.cpp'
    cpp.write_text('int x;')
    obj = build / '_build' / 'A.cpp.o'
    obj.write_text('')
    now = time.time()
    os.utime(cpp, (now - 3600, now - 3600))   # candidate older
    os.utime(obj, (now, now))                 # object newer
    assert verify(build, 'SUB/A.f90', tmp_path / 'cpp_candidates')
