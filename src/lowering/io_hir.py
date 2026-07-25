"""
HIR I/O statement lowering: HirIoStmt → CppStatement(s).

Direct HIR processing — no dict-AST bridge.  Produces CppIR nodes
(CppFunctionCall, CppIf, CppGoto, CppCompound) for I/O operations.
"""

from __future__ import annotations
from typing import List, Optional

from src.cpp_ir.nodes import (
    CppStatement, CppExprStmt, CppCompound, CppIf, CppGoto, CppVarDecl,
)
from src.cpp_ir.expressions import (
    CppFunctionCall, CppLiteral, CppStringLiteral, CppVariableRef,
    CppUnaryOp,
)
from src.cpp_ir.cpp_types import CppFundamentalType
from src.lowering.expr_hir import lower_expr, LowerContext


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
    if io_type in ("OPEN", "CLOSE", "REWIND", "BACKSPACE", "ENDFILE"):
        fn_name = f"f2c::{io_type.lower()}"
        args = [CppLiteral(value=unit)]
        if stmt.file:
            args.append(CppStringLiteral(value=f'"{stmt.file}"'))
        if stmt.status:
            args.append(CppStringLiteral(value=f'"{stmt.status}"'))
        return [CppExprStmt(expr_obj=CppFunctionCall(name=fn_name, args=args))]

    # ── WRITE / PRINT ──
    if io_type in ("WRITE", "PRINT"):
        # Build write base: f2c::write(unit, fmt)
        write_fn = f"f2c::write({unit}"
        if fmt and fmt != "*":
            write_fn += f", {fmt}"
        write_fn += ")"
        return _build_io_chain(write_fn, item_exprs, advance, err_label, iostat_var)

    # ── READ ──
    if io_type == "READ":
        read_fn = f"f2c::read({unit}"
        if fmt and fmt != "*":
            read_fn += f", {fmt}"
        read_fn += ")"
        return _build_read_chain(read_fn, item_exprs, err_label, end_label, iostat_var)

    # ── INQUIRE ──
    if io_type == "INQUIRE":
        fn = f"f2c::inquire_file(\"{stmt.file or ''}\")"
        args = [CppLiteral(value=fn)] + item_exprs
        return [CppExprStmt(expr_obj=CppFunctionCall(name=fn, args=[]))]

    return None


def _build_io_chain(base_fn: str, items: list, advance: str,
                    err_label, iostat_var) -> List[CppStatement]:
    """Build a WRITE/PRINT I/O chain with optional iostat/err handling."""
    stmts: List[CppStatement] = []

    if iostat_var or err_label:
        var_name = "_f2c_io"
        stmts.append(CppVarDecl(
            name=var_name, type=CppFundamentalType("auto", 0),
            init_expr=CppFunctionCall(name=base_fn, args=[])))
        if iostat_var:
            stmts.append(CppExprStmt(expr_obj=CppFunctionCall(
                name=f"{var_name}.iostat", args=[CppVariableRef(name=iostat_var)])))
        for item in items:
            stmts.append(CppExprStmt(expr_obj=CppFunctionCall(
                name=var_name, args=[item])))
        if err_label:
            stmts.append(CppIf(
                cond_obj=CppUnaryOp(op="!", operand=CppFunctionCall(name=f"{var_name}.ok", args=[])),
                then_body=[CppGoto(label=err_label)]))
        return [CppCompound(stmts=stmts)]

    # Simple case: no iostat/err
    args = [CppLiteral(value=base_fn)] + items
    return [CppExprStmt(expr_obj=CppFunctionCall(name=base_fn, args=args))]


def _build_read_chain(base_fn: str, items: list,
                      err_label, end_label, iostat_var) -> List[CppStatement]:
    """Build a READ I/O chain."""
    stmts: List[CppStatement] = []
    var_name = "_f2c_rd"

    stmts.append(CppVarDecl(
        name=var_name, type=CppFundamentalType("auto", 0),
        init_expr=CppFunctionCall(name=base_fn, args=[])))
    if iostat_var:
        stmts.append(CppExprStmt(expr_obj=CppFunctionCall(
            name=f"{var_name}.iostat", args=[CppVariableRef(name=iostat_var)])))
    for item in items:
        stmts.append(CppExprStmt(expr_obj=CppFunctionCall(
            name=var_name, args=[item])))
    stmts.append(CppExprStmt(expr_obj=CppFunctionCall(
        name=f"{var_name}._consume_record", args=[])))
    if err_label:
        stmts.append(CppIf(
            cond_obj=CppUnaryOp(op="!", operand=CppFunctionCall(name=f"{var_name}.ok", args=[])),
            then_body=[CppGoto(label=err_label)]))
    return [CppCompound(stmts=stmts)]
