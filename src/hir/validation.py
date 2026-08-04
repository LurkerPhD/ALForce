"""
HIR validation checks.

Validates structural invariants of the typed HIR (``src/hir/nodes.py``)
that must hold before lowering.  Mirror of ``src/cpp_ir/validation.py``:
each check returns a list of :class:`Diagnostic` records; the caller
decides whether to fail the pipeline.

Checks are intentionally conservative — they flag only clear structural
violations, never stylistic or semantic preferences, so valid Fortran
input never trips them.
"""

from __future__ import annotations
from typing import List

from src.diagnostics import Diagnostic
from src.hir.nodes import (
    HirUnit, HirUnitKind, HirAssignment, HirArrayRef, HirCrayPointerStmt,
    HirIoStmt,
)


def validate_hir_units(units: List[HirUnit]) -> List[Diagnostic]:
    """Validate all invariants of a list of HIR units.

    Returns a list of :class:`Diagnostic` records.  Empty list means the
    IR passed all checks.
    """
    diags: List[Diagnostic] = []
    for hu in units:
        diags.extend(_validate_unit(hu))
        for child in getattr(hu, 'contains', []):
            diags.extend(validate_hir_units([child]))
    return diags


def _diag(code: str, message: str) -> Diagnostic:
    return Diagnostic.error(code, message)


def _validate_unit(hu: HirUnit) -> List[Diagnostic]:
    diags: List[Diagnostic] = []

    # ── Unit name uniqueness is the caller's job; here we check that a
    #    non-empty name is registered in the global symbol table by the
    #    symbol collector (a named unit with no symbol would break call
    #    lowering).  We cannot consult ctx from here, so this is checked
    #    by SymbolCollectorPass instead.  Structural checks only:
    if hu.kind == HirUnitKind.FUNCTION and not hu.name:
        diags.append(_diag("H001", "FUNCTION unit has no name"))

    # ── Statement functions: an assignment marked is_stmt_func must have
    #    an array-ref target (F(X) = ...) whose indices are the dummy args.
    for stmt in hu.body:
        if isinstance(stmt, HirAssignment) and stmt.is_stmt_func:
            if not isinstance(stmt.target, HirArrayRef):
                diags.append(_diag(
                    "H002",
                    f"is_stmt_func assignment target must be an ArrayRef, "
                    f"got {type(stmt.target).__name__}"))
            elif not stmt.target.indices:
                diags.append(_diag(
                    "H003", "statement function F(X) must have at least one "
                            "dummy-argument index"))

    # ── Cray pointer statements must reference a pointer and a pointee. ──
    for stmt in hu.body:
        if isinstance(stmt, HirCrayPointerStmt):
            for pair in stmt.pairs:
                if not pair.pointer_name:
                    diags.append(_diag("H004", "Cray POINTER statement with "
                                              "missing pointer name"))
                if not pair.pointee_name:
                    diags.append(_diag("H005", "Cray POINTER statement with "
                                              "missing pointee name"))

    # ── PURE procedures must not contain I/O statements (F90 12.6) ──
    if hu.is_pure:
        for stmt in hu.body:
            if isinstance(stmt, HirIoStmt):
                diags.append(_diag(
                    "H006", f"PURE procedure '{hu.name}' contains I/O "
                            f"statement ({stmt.io_type})"))

    return diags
