"""Regression: ``ALLOCATE(..., STAT=ierr)`` must lower the allocation status
into the STAT variable.

Source: benchmarks/MYSTRAN/Source/UTIL/ALLOCATE_MODEL_STUF.f90
Prod cycle: UTIL/ALLOCATE_MODEL_STUF   Failure: CRASHED
  The generated C++ for this stem contains 150 ``<arr>.resize(...)``
  calls whose return value (the STAT slot of Fortran ``ALLOCATE(...,STAT=
  IERR)``) is discarded:
      sets_ids.resize(lsets);            // return value dropped
      if (ierr == 0) { ... }             // ierr never written -> always 0
  On allocation failure the Fortran branch reports the error (FATAL_ERR+1)
  while the C++ branch silently proceeds on the unallocated array
  (undefined behavior).  The HIR already carries the STAT variable
  (``HirAllocate.stat_var``); lowering must emit
  ``ierr = <target>.resize(...)`` and feed that value into the follow-up
  ``IF (ierr == 0)`` decision.
"""

from src.hir.nodes import HirAllocate, HirAllocation, HirLiteral
from src.lowering.stmt_hir import _lower_hir_allocate
from src.lowering.expr_hir import LowerContext
from src.cpp_ir.expressions import CppBinaryOp
from src.cpp_ir.nodes import CppExprStmt


def _render(expr) -> str:
    """Best-effort textual render of a CppIR expression (the emitter is not
    needed for the structural assertion; the binary-op LHS suffices)."""
    try:
        return expr.render()
    except Exception:
        return repr(expr)


def _stat_assigns(stmts):
    """Statements that assign the resize() return value into ``ierr``."""
    out = []
    for s in stmts or []:
        if isinstance(s, CppExprStmt) and isinstance(s.expr_obj, CppBinaryOp):
            op = s.expr_obj.op
            lhs = _render(s.expr_obj.left)
            if "=" in op and lhs.strip().lower() == "ierr":
                out.append(s)
    return out


def _assert_stat_assigned(stmt, lctx):
    stmts = _lower_hir_allocate(stmt, lctx) or []
    assigns = _stat_assigns(stmts)
    rendered = ", ".join(_render(getattr(s, 'expr_obj', s)) for s in stmts)
    assert assigns, (
        "ALLOCATE(...,STAT=ierr) must lower to 'ierr = <target>.resize(...)' "
        "(the resize() return value is the Fortran STAT slot); got: "
        + (rendered or "<no statements>")
    )


class TestAllocateStatSlot:
    def test_stat_var_receives_resize_return_value(self):
        """``ALLOCATE(x(10), STAT=ierr)`` must lower to an assignment
        ``ierr = x.resize(10)`` — the allocation status feeds the
        subsequent ``IF (ierr == 0)`` branch."""
        stmt = HirAllocate(
            allocations=[HirAllocation(
                name="x", shape=[HirLiteral(value=10, lit_type="INTEGER")])],
            stat_var="ierr",
        )
        _assert_stat_assigned(stmt, LowerContext(unit_name="gapallocstat"))

    def test_stat_var_multi_dim_resize(self):
        """Multi-dim ALLOCATE (e.g. ALLOCATE(PBAR(LPBAR,MPBAR),STAT=IERR)
        in ALLOCATE_MODEL_STUF) — the variadic resize() return value must
        be assigned to the STAT variable too."""
        stmt = HirAllocate(
            allocations=[HirAllocation(
                name="y",
                shape=[HirLiteral(value=3, lit_type="INTEGER"),
                       HirLiteral(value=4, lit_type="INTEGER")])],
            stat_var="ierr",
        )
        _assert_stat_assigned(stmt, LowerContext(unit_name="gapallocstat2"))

    def test_stat_var_external_module_var(self):
        """ALLOCATE of a USE-imported module ALLOCATABLE (the exact shape
        ALLOCATE_MODEL_STUF uses: module MODEL_STUF variables are ALLOCATEd
        with STAT=IERR) — the external-module descriptor resize() return
        value must be assigned to the STAT variable."""
        stmt = HirAllocate(
            allocations=[HirAllocation(
                name="a", shape=[HirLiteral(value=10, lit_type="INTEGER")])],
            stat_var="ierr",
        )
        lctx = LowerContext(
            unit_name="gapallocstat3",
            global_symbols=None,
            external_module_use={
                ("", "gapallocstat3"): {
                    "a": {"module": "gapmstat", "name": "a"},
                },
            },
        )
        _assert_stat_assigned(stmt, lctx)
