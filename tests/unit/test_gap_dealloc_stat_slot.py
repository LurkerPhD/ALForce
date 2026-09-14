"""Regression: ``DEALLOCATE(..., STAT=ierr)`` must write the status variable.

Round-24 audit, finding F-7 (🔴) — a SILENT WRONG ANSWER, the worst class.
Reproduced before the fix:

    IOST = 5                       ! pre-set, so a missing write is visible
    ALLOCATE(B(2), STAT=IOST)
    DEALLOCATE(B, STAT=IOST)
    PRINT *, 'AFTER DEALLOC', IOST

gfortran prints ``AFTER DEALLOC 0``.  The generated C++ emitted a bare
``b.deallocate();`` — no assignment — so it printed the stale ``5``: the
program disagrees with the Fortran, and nothing reports an error.

``HirDeallocate.stat_var`` exists and the parser / ast_to_hir populate it;
only the lowering dropped it (the ALLOCATE path at ``_resize_stmt`` uses it).

The shape differs from ALLOCATE in one way that matters: ``resize()`` returns
``int`` so ``ierr = x.resize(n)`` is well-typed, but every ``deallocate()``
runtime overload returns ``void`` (array_v2.h, f2c_ptr_array.h,
fortran_descriptor.h, fortran_string.h), so the fix cannot mirror the ALLOCATE
assignment literally.  On the success path the status is 0 by definition, so
the emission is ``ierr = 0;``, and for targets 2..N it is guarded by the same
``if (ierr == 0)`` stop-on-first-error rule ALLOCATE uses.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.cpp_ir.expressions import CppBinaryOp  # noqa: E402
from src.cpp_ir.nodes import CppExprStmt, CppIf  # noqa: E402
from src.hir.nodes import HirArrayRef, HirDeallocate, HirVariable  # noqa: E402
from src.lowering.expr_hir import LowerContext  # noqa: E402
from src.lowering.stmt_hir import _lower_hir_deallocate  # noqa: E402


def _render(expr) -> str:
    try:
        return expr.render()
    except Exception:
        return repr(expr)


def _stat_assigns(stmts):
    """Statements that assign into the STAT variable."""
    out = []
    for s in stmts or []:
        if isinstance(s, CppExprStmt) and isinstance(s.expr_obj, CppBinaryOp):
            op = s.expr_obj.op
            lhs = _render(s.expr_obj.left)
            if "=" in op and lhs.strip().lower() == "ierr":
                out.append(s)
    return out


def _lower(names, stat_var, targets=None):
    stmt = HirDeallocate(names=list(names), stat_var=stat_var,
                         targets=list(targets or []))
    return _lower_hir_deallocate(stmt, LowerContext(unit_name="gapdeallocstat")) or []


def test_deallocate_stat_is_written():
    """The core requirement: the STAT variable must be assigned, not left
    holding whatever it had."""
    stmts = _lower(["b"], "ierr")
    assigns = _stat_assigns(stmts)
    rendered = ", ".join(_render(getattr(s, 'expr_obj', s)) for s in stmts)
    assert assigns, (
        "DEALLOCATE(B, STAT=ierr) must write ierr — without it the program "
        "silently keeps the PREVIOUS value and disagrees with the Fortran; "
        "got: " + (rendered or "<no statements>"))


def test_the_deallocate_call_is_still_emitted():
    """The assignment must not replace the deallocation itself."""
    stmts = _lower(["b"], "ierr")
    rendered = " ".join(_render(getattr(s, 'expr_obj', s)) for s in stmts)
    assert "deallocate" in rendered, (
        "the deallocate() call itself disappeared: " + rendered)


def test_no_stat_means_no_assignment():
    """Without STAT= there is nothing to assign — and nothing may be invented."""
    stmts = _lower(["b"], "")
    assert not _stat_assigns(stmts), (
        "an assignment to a STAT variable was emitted for a DEALLOCATE that "
        "has no STAT= specifier")
    rendered = " ".join(_render(getattr(s, 'expr_obj', s)) for s in stmts)
    assert "deallocate" in rendered


def test_second_target_is_guarded_by_the_first_status():
    """Multi-target DEALLOCATE follows the ALLOCATE stop-on-first-error rule:
    targets 2..N run only while the status is still 0 (Fortran stops at the
    first failure)."""
    stmts = _lower(["b", "c"], "ierr")
    guards = [s for s in stmts if isinstance(s, CppIf)]
    assert guards, (
        "the second target is not guarded by 'if (ierr == 0)', so a failure "
        "deallocating the first is ignored and the rest still run")


def test_stat_is_written_even_for_a_member_chain_target():
    """A component target (``DEALLOCATE(p(1)%a)``) takes the expression path;
    it must still write the status."""
    stmts = _lower(["p%a"], "ierr",
                   targets=[HirArrayRef(name="p", indices=[
                       __import__('src.hir.nodes', fromlist=['HirLiteral'])
                       .HirLiteral(value=1, lit_type="INTEGER")])])
    assert _stat_assigns(stmts), (
        "a member-chain DEALLOCATE target wrote no status: "
        + ", ".join(_render(getattr(s, 'expr_obj', s)) for s in stmts))
