"""Discriminating variant of the STAT-slot gap: multi-target
``ALLOCATE(a(3), b(5), STAT=ierr)`` must follow the Fortran
stop-on-first-error rule (gfortran: later targets stay deallocated and STAT
holds the error — verified experimentally with gfortran 12).

A naive fix that assigns every ``resize()`` return value unconditionally
(``ierr = a.resize(3); ierr = b.resize(5);``) lets a successful later
allocation overwrite an earlier failure back to 0 — the error branch is
silently skipped and the later target is allocated although Fortran leaves
it deallocated.  The second assignment must therefore be guarded by
``if (ierr == 0)``.
"""

from src.hir.nodes import HirAllocate, HirAllocation, HirLiteral
from src.lowering.stmt_hir import _lower_hir_allocate
from src.lowering.expr_hir import LowerContext
from src.cpp_ir.expressions import CppBinaryOp
from src.cpp_ir.nodes import CppExprStmt, CppIf


def _render(expr) -> str:
    try:
        return expr.render()
    except Exception:
        return repr(expr)


class TestAllocateStatSlotVariant:
    def test_multi_target_stat_guard_after_first(self):
        """The second resize must be guarded by ``if (ierr == 0)`` — an
        unconditional ``ierr = b.resize(5)`` would overwrite a failure
        from ``a.resize(3)`` back to 0 (masked error, target allocated
        although Fortran leaves it deallocated)."""
        stmt = HirAllocate(
            allocations=[
                HirAllocation(name="a",
                              shape=[HirLiteral(value=3, lit_type="INTEGER")]),
                HirAllocation(name="b",
                              shape=[HirLiteral(value=5, lit_type="INTEGER")]),
            ],
            stat_var="ierr",
        )
        stmts = _lower_hir_allocate(
            stmt, LowerContext(unit_name="gapallocstatvariant")) or []

        assert len(stmts) == 2, (
            "multi-target STAT ALLOCATE must lower to 2 statements "
            "(first assignment + guarded second); got: "
            + ", ".join(_render(getattr(s, 'expr_obj', s)) for s in stmts))

        first = stmts[0]
        assert isinstance(first, CppExprStmt) and isinstance(
            first.expr_obj, CppBinaryOp), (
            "first target must be 'ierr = a.resize(3)'; got: "
            + _render(first.expr_obj))

        guard = stmts[1]
        assert isinstance(guard, CppIf), (
            "second target must be guarded by 'if (ierr == 0)'; got: "
            + _render(guard))
        cond = guard.cond_obj
        assert isinstance(cond, CppBinaryOp) and cond.op.strip() == "==", (
            "guard condition must compare ierr to 0; got: " + _render(cond))
        assert _render(cond.left).strip().lower() == "ierr", (
            "guard must test the STAT variable; got: " + _render(cond))

        inner = guard.then_body[0]
        assert isinstance(inner, CppExprStmt) and isinstance(
            inner.expr_obj, CppBinaryOp), (
            "guarded body must be 'ierr = b.resize(5)'; got: "
            + _render(inner))
