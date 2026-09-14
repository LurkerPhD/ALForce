"""Retiring a bad apple must delete only THAT key's artifacts.

``_fallback_to_fortran`` finds a stem's ``.cpp``/``.h`` with
``root.rglob(f'{stem}.cpp')``.  That names one file only while a corpus's
stems are unique — true for MYSTRAN and NASTRAN-95, which is why it went
unnoticed.  LAPACK breaks the assumption: ``xerbla.f`` exists in four
directories (``BLAS/SRC``, ``SRC``, ``TESTING/EIG``, ``TESTING/LIN``) and
``ilaenv.f`` in three.

A retirement of one of them therefore also deleted every homonym's
``.cpp``/``.h`` — stems that were never on trial silently fell back to
Fortran, and a recorded PASS for them became a lie.  Measured before the
fix: retiring ``TESTING/LIN/xerbla.f`` logged "retired 3 artifacts" having
touched only its own tree.

Only the key's own output path may be touched.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd.modules import bisect_mods as bm  # noqa: E402


def _ctx(tmp_path):
    class Ctx:
        pass
    ctx = Ctx()
    ctx.cpp_candidates = tmp_path / 'cpp_candidates'
    ctx.build_curr = tmp_path / 'curr'
    ctx.overlay_dir = tmp_path / 'overlay'
    for d in ('LIN', 'SRC', 'EIG'):
        (ctx.cpp_candidates / d).mkdir(parents=True)
        (ctx.overlay_dir / d).mkdir(parents=True)
    return ctx


def _seed(ctx, sub, stem):
    (ctx.cpp_candidates / sub / f'{stem}.cpp').write_text('// ' + sub)
    (ctx.cpp_candidates / sub / f'{stem}.h').write_text('// ' + sub)
    p = ctx.overlay_dir / sub
    (p / f'{stem}.cpp').write_text('// ' + sub)
    (p / f'{stem}.h').write_text('// ' + sub)


def _quiet(monkeypatch):
    monkeypatch.setattr(bm, 'log', type('L', (), {
        'action': staticmethod(lambda *a, **k: None)}))


def test_retiring_one_xerbla_spares_its_homonyms(tmp_path, monkeypatch):
    ctx = _ctx(tmp_path)
    for sub in ('LIN', 'SRC', 'EIG'):
        _seed(ctx, sub, 'xerbla')
    _quiet(monkeypatch)

    bm._fallback_to_fortran(ctx, 'LIN/xerbla.f')

    # The named key is retired...
    assert not (ctx.cpp_candidates / 'LIN' / 'xerbla.cpp').exists()
    assert not (ctx.cpp_candidates / 'LIN' / 'xerbla.h').exists()
    # ...and the homonyms in other directories survive.  Under the old
    # bare-stem rglob all three went with it.
    for sub in ('SRC', 'EIG'):
        assert (ctx.cpp_candidates / sub / 'xerbla.cpp').exists(), (
            f'{sub}/xerbla.cpp was deleted while retiring LIN/xerbla.f — '
            f'the deletion is keyed on the bare stem, not the key')
        assert (ctx.cpp_candidates / sub / 'xerbla.h').exists()


def test_overlay_is_left_to_the_builder(tmp_path, monkeypatch):
    """The harness does not guess an overlay directory.

    Each corpus's builder re-derives its overlay from ``cpp_candidates`` on
    every mixed build and restores the Fortran source for any stem that left
    the PASS+WIP set (``_build_mixed`` in all three builders).  The harness
    has no corpus-agnostic way to name the overlay — MYSTRAN's is
    ``src_overlay/Source``, LAPACK's ``src_overlay/SRC``, NASTRAN-95 has
    none — so editing in there by bare stem only adds a second way to kill a
    homonym.
    """
    ctx = _ctx(tmp_path)
    for sub in ('LIN', 'SRC', 'EIG'):
        _seed(ctx, sub, 'xerbla')
    _quiet(monkeypatch)

    bm._fallback_to_fortran(ctx, 'LIN/xerbla.f')

    assert (ctx.overlay_dir / 'LIN' / 'xerbla.cpp').exists()
    assert (ctx.overlay_dir / 'SRC' / 'xerbla.h').exists()


def test_flat_layout_is_still_retired(tmp_path, monkeypatch):
    """A corpus whose cpp_candidates is flat keeps working.

    The exact-path rule must not break flat trees (the e2e fixtures, any
    corpus without per-source dirs): the key's own directory is tried, then
    the root.
    """
    ctx = _ctx(tmp_path)
    (ctx.cpp_candidates / 'xerbla.cpp').write_text('// flat')
    (ctx.cpp_candidates / 'xerbla.h').write_text('// flat')
    _quiet(monkeypatch)

    bm._fallback_to_fortran(ctx, 'SRC/xerbla.f')

    assert not (ctx.cpp_candidates / 'xerbla.cpp').exists()
    assert not (ctx.cpp_candidates / 'xerbla.h').exists()
