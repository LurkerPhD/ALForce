"""A build-config error is not a stem's fault; do not bisect down to one.

The LAPACK run on 2026-09-14: the all-C++ probe failed, so the bisect
split, and every batch failed identically at CMake configure —

    CMake Error at .../src_overlay/INSTALL/CMakeLists.txt:14 (add_executable):
      Cannot find source file: second_INT_ETIME.f

— because a fallback had deleted that file's ``.cpp``.  Nothing about the
error depends on which stems the batch contained: it is the same 41 lines
for every batch, and the eight levels of splitting happened in 31 seconds
(a real LAPACK configure+build takes minutes).  The bisect still walked
all the way down and recorded 45 single-stem fallbacks — 45 innocent
stems marked bad, and an EDD fix flow would have been pointed at them.

The distinguishing property is that the failure is **identical and
unattributable**: the build never got far enough to compile the batch, so
the batch's own contents were never exercised.  Splitting is only
meaningful while a smaller batch can plausibly clear the failure.

These tests drive that decision directly.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd.modules import bisect_mods as bm  # noqa: E402
from edd.mod import NEXT, ABORT  # noqa: E402


# The real signature, trimmed: CMake could not find a source, and neither
# the error nor its file has anything to do with the batch keys.
GLOBAL_CONFIGURE_ERROR = (
    "-- Configuring incomplete, errors occurred!\n"
    "CMake Error at build/curr/src_overlay/INSTALL/CMakeLists.txt:14 "
    "(add_executable):\n"
    "  Cannot find source file:\n\n"
    "    second_INT_ETIME.f\n")


def _counts(**kw):
    base = {'crash': 0, 'timeout': 0, 'diff': 0}
    base.update(kw)
    return type('Counts', (), base)


def _ctx(tmp_path, batch, build_ok, output, fail_details=''):
    class Args:
        batches = 3
        fix = False

    class Ctx:
        pass
    ctx = Ctx()
    ctx.target_dir = tmp_path
    ctx.build_curr = tmp_path / 'curr'
    ctx.args = Args()
    ctx.batch = batch
    ctx.build_ok = build_ok
    ctx.output = output
    ctx.fail_details = fail_details
    ctx.batch_level = 3
    ctx.cur_parent = None
    ctx.cur_seq = 2
    ctx.clean = set()
    ctx.bad = set()
    ctx.suspect = list(batch)
    ctx.stem_status = {k: 'PASS' for k in batch}
    ctx.cur_layer = 0
    ctx.batch_queue = []
    ctx.timeout_retried = set()
    ctx.bisect_global_failures = []
    return ctx


def _quiet(monkeypatch):
    monkeypatch.setattr(bm, '_save_state', lambda c: None)
    monkeypatch.setattr(bm, '_emit_event', lambda c, e: None)
    monkeypatch.setattr(bm.log, 'action', lambda *a, **k: None)


def test_a_global_configure_error_aborts_instead_of_splitting(tmp_path,
                                                             monkeypatch):
    """The same unattributable configure error must not split the batch.

    Before the fix this returned NEXT with two sub-batches queued, and the
    recursion ran to single stems that had nothing to do with the failure.
    """
    _quiet(monkeypatch)
    ctx = _ctx(tmp_path, ['EIG/alareq.f', 'EIG/alasum.f', 'EIG/alasvm.f'],
               build_ok=False, output=GLOBAL_CONFIGURE_ERROR)
    monkeypatch.setattr(bm.count.BenchCounts, 'parse',
                        staticmethod(lambda *a: _counts()))

    assert bm.bisect_batch_classify(ctx) == ABORT
    assert ctx.batch_queue == [], (
        "a global build-config error was split into sub-batches — the "
        "bisect would walk to single stems that the build never reached")
    assert ctx.bad == set(), (
        f"stems were marked bad for a global build error: {sorted(ctx.bad)}")


def test_the_global_error_is_reported_as_the_reason(tmp_path, monkeypatch):
    """The abort names the error, so the operator sees the real cause."""
    seen = []
    monkeypatch.setattr(bm, '_save_state', lambda c: None)
    monkeypatch.setattr(bm, '_emit_event', lambda c, e: None)
    monkeypatch.setattr(bm.log, 'action',
                        lambda msg, **k: seen.append(str(msg)))
    ctx = _ctx(tmp_path, ['EIG/alareq.f', 'EIG/alasum.f'],
               build_ok=False, output=GLOBAL_CONFIGURE_ERROR)
    monkeypatch.setattr(bm.count.BenchCounts, 'parse',
                        staticmethod(lambda *a: _counts()))

    bm.bisect_batch_classify(ctx)
    joined = '\n'.join(seen)
    assert 'second_INT_ETIME' in joined or 'CMake' in joined, (
        f"the abort did not surface the configure error:\n{joined}")


def test_a_normal_compile_error_still_splits(tmp_path, monkeypatch):
    """A failure that DOES name the batch's own code keeps bisecting.

    The global-failure rule must not swallow the ordinary case it exists
    to find: a stem whose own C++ does not compile.  This is the same
    ``build_ok=False`` shape, with an error that names one of the batch's
    stems.
    """
    _quiet(monkeypatch)
    batch = ['EIG/alareq.f', 'EIG/alasum.f']
    output = ('FAILED: EIG/CMakeFiles/lapack.dir/alareq.cpp.o\n'
              'EIG/alareq.cpp:12:5: error: expected \';\' before \'}\'\n')
    ctx = _ctx(tmp_path, batch, build_ok=False, output=output)
    monkeypatch.setattr(bm.count.BenchCounts, 'parse',
                        staticmethod(lambda *a: _counts()))

    assert bm.bisect_batch_classify(ctx) == NEXT
    assert len(ctx.batch_queue) == 2, (
        "an ordinary per-stem compile error stopped bisecting — the "
        "global-failure rule is too broad")


def test_a_named_missing_source_in_the_batch_still_splits(tmp_path,
                                                          monkeypatch):
    """`Cannot find source file` naming a BATCH stem is that stem's problem.

    The fallback deletes a retired stem's ``.cpp``, and the overlay's CMake
    then cannot find it.  When the named file IS in the batch, splitting is
    exactly right — this is the case the defect-F fallback damage created,
    and it must still be bisectable.
    """
    _quiet(monkeypatch)
    batch = ['INSTALL/second_INT_ETIME.f', 'INSTALL/ilaver.f']
    output = GLOBAL_CONFIGURE_ERROR      # names second_INT_ETIME.f
    ctx = _ctx(tmp_path, batch, build_ok=False, output=output)
    monkeypatch.setattr(bm.count.BenchCounts, 'parse',
                        staticmethod(lambda *a: _counts()))

    assert bm.bisect_batch_classify(ctx) == NEXT
    assert len(ctx.batch_queue) == 2
