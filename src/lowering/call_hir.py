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
    CppGoto, CppIf, CppLambda,
)
from src.cpp_ir.expressions import (
    CppExpression, CppF2CAbiCall, CppDataRef,
    CppAddrOf, CppReinterpretCast, CppVariableRef,
    CppLiteral, CppFunctionCall, CppFunctionPtrCall, CppStringLen,
    CppBinaryOp, CppF2CArg,
)
from src.cpp_ir.cpp_types import CppFundamentalType, CppArrayType as _CppArrType
from src.lowering.expr_hir import lower_expr, LowerContext, resolve_rename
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

    name = resolve_rename(stmt.name.lower(), ctx)

    def _expr(a):
        return a.expr if hasattr(a, 'expr') else a

    # ── Special runtime functions ──
    builtin = _lower_builtin_runtime(name, stmt, ctx)
    if builtin is not None:
        return builtin

    # ── ELEMENTAL function → wrap with f2c::ido ──
    gs = ctx.global_symbols
    callee_sym = gs.get(name)
    if callee_sym and getattr(callee_sym, 'is_elemental', False):
        return _lower_elemental_call(name, stmt, ctx)

    # ── General subroutine call ──
    extra_stmts: List[CppStatement] = []
    call_args: List[CppExpression] = []
    temp_counter = 0

    # Build callee param info for assumed-shape detection
    callee_info = ctx.callee_signatures.get(name, {})
    callee_params = callee_info.get("params", [])

    for i, a in enumerate(stmt.args):
        ea = _expr(a)
        arg_expr = _lower_arg_expr(ea, ctx)
        abi = getattr(a, 'arg_abi', '') or "scalar"
        chl = getattr(a, 'char_len', 0)

        # Check if this is an assumed-size array param (raw T* pointer).
        # Only applies when the variable is an actual parameter of the current
        # unit (dereferenced from void* by the ABI block).  A local arr<T>
        # variable in the current scope is NOT a raw pointer even if the flat
        # global symbol table has is_assumed_size from another program unit.
        is_raw_ptr = False
        if hasattr(ea, 'name'):
            if ea.name.lower() in ctx.unit_params:
                a_gs = ctx.global_symbols.get(ea.name.lower())
                if a_gs and a_gs.is_array and a_gs.cpp_type:
                    if isinstance(a_gs.cpp_type, _CppArrType) and getattr(a_gs.cpp_type, 'is_assumed_size', False):
                        is_raw_ptr = True

        # Determine if callee param at this index is CHARACTER*(*)
        callee_is_ac = False
        if callee_params and i < len(callee_params):
            callee_is_ac = callee_params[i].is_assumed_char

        wrapped, xtra, temp_counter, second = wrap_call_arg(
            abi, arg_expr, ea, temp_counter,
            char_len=chl, is_raw_ptr=is_raw_ptr,
            callee_is_assumed_char=callee_is_ac)
        extra_stmts.extend(xtra)
        call_args.append(wrapped)
        if second is not None:
            call_args.append(second)

        # Add hidden dimension arguments for assumed-shape callee params
        if callee_params and i < len(callee_params) and hasattr(ea, 'name'):
            _hp = callee_params[i]
            if (isinstance(_hp.cpp_type, _CppArrType)
                    and _hp.cpp_type.is_assumed_shape):
                for di in range(len(_hp.cpp_type.extents)):
                    dim_call = CppFunctionCall(
                        name=f"{ea.name.lower()}.extent",
                        args=[CppLiteral(value=str(di))])
                    call_args.append(dim_call)

    # ── Alternate return labels ──
    alt_returns = getattr(stmt, 'alt_return_labels', []) or []

    # ── Pad with nullptrs / defaults ──
    if not call_args and not alt_returns:
        if name in ctx.contained_names:
            return [CppExprStmt(expr_obj=CppFunctionCall(name=name, args=[]))]
        if name not in ctx.all_unit_names and name in ctx.unit_params:
            # Function pointer parameter with zero args → call through _p_<name>
            from src.abi.calling import param_void_ptr_name
            ptr_name = param_void_ptr_name(CppParam(
                name=name, type=CppFundamentalType("void", 0), is_void_ptr=True))
            return [CppExprStmt(expr_obj=CppFunctionPtrCall(
                ptr_name=ptr_name, return_type="void", n_args=0, call_args=[]))]
        return [CppExprStmt(expr_obj=CppF2CAbiCall(name=name, args=[], mod_name=ctx.module_proc_map.get(name, "")))]

    func_hu_params = ctx.callee_signatures.get(name, {}).get("params", [])
    if func_hu_params:
        # Rebuild call_args interleaving hidden CHARACTER*(*) length params
        # correctly: after each assumed_char param, there is an implicit
        # f2c_len argument.  Use 0 (int-compatible) instead of nullptr
        # so the generated C++ compiles against the typed forward declaration.
        real_params = [hp for hp in func_hu_params
                       if hp.name and not hp.is_alternate_return]
        old_args = list(call_args)
        call_args = []
        arg_iter = iter(old_args)
        for hp in real_params:
            try:
                call_args.append(next(arg_iter))
            except StopIteration:
                call_args.append(_NULLPTR)
            if hp.is_assumed_char:
                try:
                    call_args.append(next(arg_iter))
                except StopIteration:
                    # f2c_len-typed slot: use 0 (null pointer constant + int)
                    call_args.append(CppLiteral(value="0"))
        # Consume any remaining old_args (extra padding not in definition)
        for remaining in arg_iter:
            call_args.append(remaining)
    call_counts = ctx.call_arg_counts or {}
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
            n_args=len(call_args), call_args=call_args)
    elif name not in ctx.all_unit_names and callee_sym and callee_sym.is_external:
        from src.abi.calling import param_void_ptr_name
        ptr_name = param_void_ptr_name(CppParam(
            name=name, type=CppFundamentalType("void", 0), is_void_ptr=True))
        call_expr = CppFunctionPtrCall(
            ptr_name=ptr_name, return_type="void",
            n_args=len(call_args), call_args=call_args)
    elif name in ctx.contained_names:
        # Contained function → direct lambda call (no ABI mangling)
        call_expr = CppFunctionCall(name=name, args=call_args)
    else:
        mod_name = ctx.module_proc_map.get(name, "")
        call_expr = CppF2CAbiCall(name=name, args=call_args, mod_name=mod_name)

    # ── Alternate return handling ──
    if alt_returns:
        ret_var = "_f2c_ret"
        ret_decl = CppVarDecl(
            name=ret_var,
            type=CppFundamentalType("f2c_integer", ctx.int_width),
            init_expr=call_expr)
        alt_stmts: List[CppStatement] = [ret_decl]
        for idx, lbl in enumerate(alt_returns, start=1):
            alt_stmts.append(CppIf(
                cond_obj=CppBinaryOp(
                    left=CppVariableRef(name=ret_var),
                    op=" == ",
                    right=CppLiteral(value=str(idx))),
                then_body=[CppGoto(label=lbl)]))
        result = extra_stmts + alt_stmts
        return [CppCompound(stmts=result)] if len(result) > 1 else result

    call_stmt = CppExprStmt(expr_obj=call_expr)
    if extra_stmts:
        return [CppCompound(stmts=extra_stmts + [call_stmt])]
    return [call_stmt]


# ── Built-in runtime functions ────────────────────────────────────

def _lower_builtin_runtime(name: str, stmt, ctx: LowerContext) -> Optional[List[CppStatement]]:
    """Lower special runtime calls to CppFunctionCall nodes. Returns None if not a builtin."""

    def _expr(a):
        return a.expr if hasattr(a, 'expr') else a

    from src.intrinsics import runtime_name as _rn

    if name == "free":
        args = [_lower_arg_expr(_expr(a), ctx) for a in stmt.args]
        return [CppExprStmt(expr_obj=CppFunctionCall(name=_rn("free"), args=args))]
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
        return [CppExprStmt(expr_obj=CppFunctionCall(name=_rn("etime"), args=args))]
    if name == "date":
        e = _lower_arg_expr(_expr(stmt.args[0]), ctx) if stmt.args else CppLiteral(value="")
        return [CppExprStmt(expr_obj=CppFunctionCall(
            name=_rn("date"), args=[CppDataRef(inner=e), CppStringLen(inner=e)]))]
    if name == "time":
        e = _lower_arg_expr(_expr(stmt.args[0]), ctx) if stmt.args else CppLiteral(value="")
        return [CppExprStmt(expr_obj=CppFunctionCall(
            name=_rn("time"), args=[CppDataRef(inner=e), CppStringLen(inner=e)]))]
    if name == "cpu_time":
        e = _lower_arg_expr(_expr(stmt.args[0]), ctx) if stmt.args else CppLiteral(value="")
        return [CppExprStmt(expr_obj=CppFunctionCall(name=_rn("cpu_time"), args=[e]))]
    if name == "getenv":
        n = _lower_arg_expr(_expr(stmt.args[0]), ctx) if stmt.args else CppLiteral(value="")
        v = _lower_arg_expr(_expr(stmt.args[1]), ctx) if len(stmt.args) > 1 else CppLiteral(value="")
        return [CppExprStmt(expr_obj=CppFunctionCall(name=_rn("getenv"), args=[n, v]))]
    if name == "exit":
        e = _lower_arg_expr(_expr(stmt.args[0]), ctx) if stmt.args else CppLiteral(value="0")
        return [CppExprStmt(expr_obj=CppFunctionCall(name=_rn("exit"), args=[e]))]
    if name == "random_number":
        e = _lower_arg_expr(_expr(stmt.args[0]), ctx) if stmt.args else CppLiteral(value="")
        return [CppExprStmt(expr_obj=CppFunctionCall(name=_rn("random_number"), args=[e]))]
    if name == "date_and_time":
        args = []
        for a in stmt.args:
            ea = _expr(a)
            e = _lower_arg_expr(ea, ctx)
            a_gs = ctx.global_symbols.get(ea.name.lower()) if hasattr(ea, 'name') else None
            is_char = a_gs and a_gs.fortran_type and a_gs.fortran_type.upper().startswith("CHARACTER")
            args.append(CppDataRef(inner=e) if (a_gs and (a_gs.is_array or is_char)) else e)
        return [CppExprStmt(expr_obj=CppFunctionCall(name=_rn("date_and_time"), args=args))]
    if name == "itime":
        args = []
        for a in stmt.args:
            ea = _expr(a)
            e = _lower_arg_expr(ea, ctx)
            a_gs = ctx.global_symbols.get(ea.name.lower()) if hasattr(ea, 'name') else None
            args.append(CppDataRef(inner=e) if (a_gs and a_gs.is_array) else CppAddrOf(inner=e))
        return [CppExprStmt(expr_obj=CppFunctionCall(name=_rn("itime"), args=args))]
    if name == "idate":
        args = []
        for a in stmt.args:
            ea = _expr(a)
            e = _lower_arg_expr(ea, ctx)
            a_gs = ctx.global_symbols.get(ea.name.lower()) if hasattr(ea, 'name') else None
            args.append(CppDataRef(inner=e) if (a_gs and a_gs.is_array) else CppAddrOf(inner=e))
        return [CppExprStmt(expr_obj=CppFunctionCall(name=_rn("idate"), args=args))]
    if name == "getarg":
        args = [_lower_arg_expr(_expr(a), ctx) for a in stmt.args]
        return [CppExprStmt(expr_obj=CppFunctionCall(name=_rn("getarg"), args=args))]
    return None


# ── ELEMENTAL function call expansion ──────────────────────────────

def _lower_elemental_call(name: str, stmt, ctx: LowerContext) -> Optional[List[CppStatement]]:
    """Lower an ELEMENTAL function call with array arguments.

    Generates an f2c::ido(1, N, [&](auto idx) { return func(...); })
    wrapper to expand element-wise.
    """
    def _expr(a):
        return a.expr if hasattr(a, 'expr') else a

    raw_args = [_expr(a) for a in stmt.args]
    arg_exprs = []
    for a in raw_args:
        e = lower_expr(a, ctx)
        if e is None:
            e = _NULLPTR
        arg_exprs.append(e)

    # If no array args, emit normal call
    is_array_call = False
    for a in raw_args:
        if hasattr(a, 'name'):
            gs = ctx.global_symbols
            sym = gs.get(a.name.lower())
            if sym and sym.is_array:
                is_array_call = True
                break
    if not is_array_call:
        call_args = [CppF2CArg(inner=e) for e in arg_exprs]
        return [CppExprStmt(expr_obj=CppF2CAbiCall(name=name, args=call_args))]

    # Elemental: wrap in f2c::ido
    call_expr = CppF2CAbiCall(name=name, args=[CppF2CArg(inner=a) for a in arg_exprs])
    return [CppExprStmt(expr_obj=CppFunctionCall(
        name=_rn("elemental"),
        args=[CppLiteral(value="1"), CppLiteral(value="0"),
              CppLambda(name="", params=[],
                        body=[CppExprStmt(expr_obj=call_expr)],
                        return_type=CppFundamentalType("auto", 0))]))]
