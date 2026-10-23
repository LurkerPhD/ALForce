"""``src/hir/cray.py`` — a Cray pointee is a PROCEDURE only when it says so.

The fold answers one question for two layers that may not import each other
(``DeclResolutionPass`` and the lowering's declaration skip).  Its first
version answered it NEGATIVELY — "a pointee with no compile-time extent is a
procedure" — and that was wrong in a way the corpus caught: ``type(drvd)
dpte1(n)`` declares a real ARRAY whose extent is a run-time expression, so it
looks extent-less, was classified a procedure, and its declaration was
skipped ("'dpte1' was not declared in this scope", gap_dg_cray_pointers_2,
which had compiled before that version existed).

So the predicate must be positive, and these are the shapes that separate it.

``pointer (fnptr, fnpte)`` + ``integer, external :: fnpte`` — a procedure.
``pointer (iptr1, dpte1)`` + ``type(drvd) dpte1(n)``   — an array, run-time n.
``pointer (iptr,  var)``    + ``real var``             — a scalar view.
``pointer (pp,    arr(3))``                            — an array by the
                                                         statement itself.
"""
from src.hir.cray import (cray_pointee_is_procedure,
                          cray_pointee_states_real_extent)
from src.hir.nodes import HirSymbol, HirDim


def _pointee(**kw):
    sym = HirSymbol(name='p', cpp_name='p')
    sym.is_cray_pointee = True
    sym.cray_pointer_name = 'ptr'
    for k, v in kw.items():
        setattr(sym, k, v)
    return sym


def test_external_pointee_is_a_procedure():
    assert cray_pointee_is_procedure(_pointee(is_external=True))


def test_pointee_with_a_run_time_extent_is_not_a_procedure():
    # The regression: `type(drvd) dpte1(n)` — dim_expr is a NAME, so `upper`
    # is None.  A "no real extent therefore a procedure" test got this wrong.
    sym = _pointee(dimensions=[HirDim(lower=1, upper=None, dim_expr='n')])
    assert not cray_pointee_states_real_extent(sym)
    assert not cray_pointee_is_procedure(sym)


def test_literal_extent_pointee_is_not_a_procedure():
    sym = _pointee(dimensions=[HirDim(lower=1, upper=3)])
    assert cray_pointee_states_real_extent(sym)
    assert not cray_pointee_is_procedure(sym)


def test_bare_scalar_pointee_is_not_a_procedure():
    assert not cray_pointee_is_procedure(_pointee())


def test_a_non_pointee_is_never_a_procedure_here():
    # The fold is about pointees only; an ordinary EXTERNAL function is the
    # procedure-call path's business, not this predicate's.
    sym = HirSymbol(name='f', cpp_name='f')
    sym.is_external = True
    assert not cray_pointee_is_procedure(sym)


def test_a_pointee_without_a_pointer_name_is_never_a_procedure():
    # Unreachable through a pointer, so there is no address to call through.
    sym = _pointee(is_external=True)
    sym.cray_pointer_name = ''
    assert not cray_pointee_is_procedure(sym)


def test_the_extent_test_reads_the_upper_bound_not_the_flag():
    # A placeholder dimension carries no upper bound at all; `is_array` alone
    # is exactly the flag that used to be set unconditionally.
    sym = _pointee(dimensions=[HirDim(lower=None, upper=None)])
    assert not cray_pointee_states_real_extent(sym)
