"""
HIR I/O statement lowering: HirIoStmt → CppStatement(s).

Direct HIR processing — no dict-AST bridge.  Produces CppIR nodes
(CppFunctionCall, CppIf, CppGoto, CppCompound) for I/O operations.
"""

from __future__ import annotations
from typing import List, Optional

from src.cpp_ir.nodes import (
    CppStatement, CppExprStmt, CppCompound, CppIf, CppGoto, CppVarDecl,
    CppWriteStmt, CppReadStmt,
)
from src.cpp_ir.expressions import (
    CppFunctionCall, CppLiteral, CppStringLiteral,
)
from src.cpp_ir.cpp_types import CppFundamentalType
from src.lowering.expr_hir import lower_expr, LowerContext
from src.intrinsics import FORTRAN_INTRINSIC_TO_C


def _unit_str(unit) -> str:
    """Resolve I/O unit to a C++ string."""
    if unit is None:
        return "6"
    if isinstance(unit, (int, float)):
        return str(int(unit))
    if hasattr(unit, 'name'):
        return unit.name.lower()
    return str(unit)


def lower_io(stmt, ctx: LowerContext,
             format_labels: dict = None,
             cat_counter: int = 0,
             hir_units: list = None) -> Optional[List[CppStatement]]:
    """Lower a HirIoStmt to CppStatement(s).

    Produces typed CppIR nodes — no raw C++ string building.
    """
    io_type = stmt.io_type.upper()
    unit = _unit_str(stmt.unit)
    fmt = stmt.fmt or "*"
    fmt_label = stmt.fmt_label
    io_items = stmt.io_list or []
    err_label = stmt.err_label
    end_label = stmt.end_label
    iostat_var = stmt.iostat_var
    advance = getattr(stmt, 'advance', '')

    # ── Build item expressions ──
    item_exprs = [lower_expr(item, ctx) for item in io_items]
    item_exprs = [e for e in item_exprs if e is not None]

    # ── OPEN / CLOSE / REWIND / BACKSPACE / ENDFILE ──
    if io_type in FORTRAN_INTRINSIC_TO_C and io_type not in ("WRITE", "READ"):
        fn_name = FORTRAN_INTRINSIC_TO_C[io_type]
        args = [CppLiteral(value=unit)]
        if stmt.file:
            args.append(CppStringLiteral(value=f'"{stmt.file}"'))
        if stmt.status:
            args.append(CppStringLiteral(value=f'"{stmt.status}"'))
        return [CppExprStmt(expr_obj=CppFunctionCall(name=fn_name, args=args))]

    # ── WRITE / PRINT ──
    if io_type in ("WRITE", "PRINT"):
        return [CppWriteStmt(
            unit=unit, fmt=fmt,
            items=item_exprs,
            iostat_var=iostat_var,
            err_label=err_label,
            advance=advance,
        )]

    # ── READ ──
    if io_type == "READ":
        return [CppReadStmt(
            unit=unit, fmt=fmt,
            items=item_exprs,
            iostat_var=iostat_var,
            err_label=err_label,
            end_label=end_label,
        )]

    # ── INQUIRE ──
    if io_type == "INQUIRE":
        fn = f"f2c::inquire_file(\"{stmt.file or ''}\")"
        args = [CppLiteral(value=fn)] + item_exprs
        return [CppExprStmt(expr_obj=CppFunctionCall(name=fn, args=[]))]

    return None
