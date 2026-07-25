"""
HIR call lowering: HirCall → CppStatement(s) with typed ABI wrapping.

Orchestrates lowering of Fortran CALL statements into CppIR nodes.
ABI argument wrapping is delegated to ``src.abi.call_lowering``
(architecture audit N-4).
"""

from __future__ import annotations
from typing import Dict, List, Optional

from src.cpp_ir.nodes import (
    CppStatement, CppExprStmt, CppCompound, CppParam, CppVarDecl,
)
from src.cpp_ir.expressions import (
    CppExpression, CppF2CAbiCall, CppDataRef,
    CppAddrOf, CppReinterpretCast, CppVariableRef,
    CppLiteral, CppFunctionCall, CppFunctionPtrCall, CppStringLen,
)
from src.cpp_ir.cpp_types import CppFundamentalType
from src.lowering.expr_hir import lower_expr, LowerContext
from src.abi.call_lowering import wrap_call_arg


# ── Sentinel ──────────────────────────────────────────────────────

_NULLPTR = CppLiteral(value="nullptr")


def _lower_arg_expr(ea, ctx: LowerContext) -> CppExpression:
    """Lower a HIR expression to CppExpression, falling back to nullptr."""
    if ea is None:
        return _NULLPTR
    e = lower_expr(ea, ctx)
    return e if e is not None else _NULLPTR


# ── Main entry point ──────────────────────────────────────────────

def lower_call(stmt, ctx: LowerContext) -> Optional[List[CppStatement]]:
    """Lower a HirCall to CppStatement(s) with typed ABI wrapping."""

    name = stmt.name.lower()

    def _expr(a):
        return a.expr if hasattr(a, 'expr') else a

    # ── Special runtime functions ──
    builtin = _lower_builtin_runtime(name, stmt, ctx)
    if builtin is not None:
        return builtin

    # ── General subroutine call ──
    extra_stmts: List[CppStatement] = []
    call_args: List[CppExpression] = []
    temp_counter = 0

    for a in stmt.args:
        ea = _expr(a)
        arg_expr = _lower_arg_expr(ea, ctx)
        abi = getattr(a, 'arg_abi', '') or "scalar"

        wrapped, xtra, temp_counter, second = wrap_call_arg(
            abi, arg_expr, ea, temp_counter,
            char_len=getattr(a, 'char_len', 0))
        extra_stmts.extend(xtra)
        call_args.append(wrapped)
        if second is not None:
            call_args.append(second)

    # ── Pad with nullptrs ──
    if not call_args:
        return [CppExprStmt(expr_obj=CppF2CAbiCall(name=name, args=[]))]

    func_hu = next((hu for hu in ctx.all_hir_units if hu.name.lower() == name), None)
    if func_hu:
        for _ in range(max(0, len(func_hu.params) - len(call_args))):
            call_args.append(_NULLPTR)
    call_counts = getattr(ctx, 'call_arg_counts', {}) or {}
    max_args = call_counts.get(name, -1)
    for _ in range(max(0, max_args - len(call_args))):
        call_args.append(_NULLPTR)

    # ── Build call expression ──
    gs = ctx.global_symbols
    callee_sym = gs.get(name)

    if name not in ctx.all_unit_names and name in ctx.unit_params:
        from src.abi.calling import param_void_ptr_name
        ptr_name = param_void_ptr_name(CppParam(
            name=name, type=CppFundamentalType("void", 0), is_void_ptr=True))
        call_expr = CppFunctionPtrCall(
            ptr_name=ptr_name, return_type="void",
            n_args=max(len(call_args), 1), call_args=call_args)
    elif name not in ctx.all_unit_names and callee_sym and callee_sym.is_external:
        from src.abi.calling import param_void_ptr_name
        ptr_name = param_void_ptr_name(CppParam(
            name=name, type=CppFundamentalType("void", 0), is_void_ptr=True))
        call_expr = CppFunctionPtrCall(
            ptr_name=ptr_name, return_type="void",
            n_args=max(len(call_args), 1), call_args=call_args)
    else:
        call_expr = CppF2CAbiCall(name=name, args=call_args)

    call_stmt = CppExprStmt(expr_obj=call_expr)
    if extra_stmts:
        return [CppCompound(stmts=extra_stmts + [call_stmt])]
    return [call_stmt]


# ── Built-in runtime functions ────────────────────────────────────

def _lower_builtin_runtime(name: str, stmt, ctx: LowerContext) -> Optional[List[CppStatement]]:
    """Lower special runtime calls to CppFunctionCall nodes. Returns None if not a builtin."""

    def _expr(a):
        return a.expr if hasattr(a, 'expr') else a

    if name == "free":
        args = [_lower_arg_expr(_expr(a), ctx) for a in stmt.args]
        return [CppExprStmt(expr_obj=CppFunctionCall(name="f2c::fortran_free", args=args))]
    if name in ("flush", "fortran_flush"):
        if name not in ctx.all_unit_names:
            u = _lower_arg_expr(_expr(stmt.args[0]), ctx) if stmt.args else CppLiteral(value="6")
            return [CppExprStmt(expr_obj=CppFunctionCall(
                name="fflush", args=[CppFunctionCall(name="f2c::units().get_fp", args=[u])]))]
    if name == "etime":
        args = []
        for a in stmt.args:
            ea = _expr(a)
            e = _lower_arg_expr(ea, ctx)
            a_gs = ctx.global_symbols.get(ea.name.lower()) if hasattr(ea, 'name') else None
            args.append(CppDataRef(inner=e) if (a_gs and a_gs.is_array) else CppAddrOf(inner=e))
        return [CppExprStmt(expr_obj=CppFunctionCall(name="f2c::etime", args=args))]
    if name == "date":
        e = _lower_arg_expr(_expr(stmt.args[0]), ctx) if stmt.args else CppLiteral(value="")
        return [CppExprStmt(expr_obj=CppFunctionCall(
            name="f2c::date", args=[CppDataRef(inner=e), CppStringLen(inner=e)]))]
    if name == "time":
        e = _lower_arg_expr(_expr(stmt.args[0]), ctx) if stmt.args else CppLiteral(value="")
        return [CppExprStmt(expr_obj=CppFunctionCall(
            name="f2c::time", args=[CppDataRef(inner=e), CppStringLen(inner=e)]))]
    if name == "cpu_time":
        e = _lower_arg_expr(_expr(stmt.args[0]), ctx) if stmt.args else CppLiteral(value="")
        return [CppExprStmt(expr_obj=CppFunctionCall(name="f2c::cpu_time", args=[e]))]
    if name == "getenv":
        n = _lower_arg_expr(_expr(stmt.args[0]), ctx) if stmt.args else CppLiteral(value="")
        v = _lower_arg_expr(_expr(stmt.args[1]), ctx) if len(stmt.args) > 1 else CppLiteral(value="")
        return [CppExprStmt(expr_obj=CppFunctionCall(name="f2c::getenv", args=[n, v]))]
    if name == "exit":
        e = _lower_arg_expr(_expr(stmt.args[0]), ctx) if stmt.args else CppLiteral(value="0")
        return [CppExprStmt(expr_obj=CppFunctionCall(name="std::exit", args=[e]))]
    if name == "random_number":
        e = _lower_arg_expr(_expr(stmt.args[0]), ctx) if stmt.args else CppLiteral(value="")
        return [CppExprStmt(expr_obj=CppFunctionCall(name="f2c::random_number", args=[e]))]
    if name == "date_and_time":
        args = []
        for a in stmt.args:
            ea = _expr(a)
            e = _lower_arg_expr(ea, ctx)
            a_gs = ctx.global_symbols.get(ea.name.lower()) if hasattr(ea, 'name') else None
            args.append(CppDataRef(inner=e) if (a_gs and a_gs.is_array) else e)
        return [CppExprStmt(expr_obj=CppFunctionCall(name="f2c::date_and_time", args=args))]
    return None
