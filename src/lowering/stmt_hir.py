"""
HIR statement lowering: HIR statement nodes → CppStatement nodes.

Extracted from ``LowerToCppIRPass._lower_hir_*`` methods.
All functions are pure — state is passed via parameters.
"""

from __future__ import annotations
from typing import Dict, List, Optional, Any

from src.cpp_ir.nodes import (
    CppStatement, CppExprStmt, CppVarDecl, CppCompound,
    CppFor, CppWhile, CppIf, CppGoto, CppReturn, CppLabel, CppSwitch, CppCase,
    CppLambda, CppParam,
)
from src.cpp_ir.expressions import (
    CppExpression, CppBinaryOp, CppVariableRef, CppLiteral,
    CppFunctionCall, CppF2CAbiCall, CppStringLiteral,
    CppFortranArrayRef, CppInitializerList,
)
from src.cpp_ir.cpp_types import CppFundamentalType
from src.lowering.expr_hir import lower_expr, expr_to_str, LowerContext
from src.abi.mangle import safe_ident as _safe_ident
from src.cpp_ir.analysis import body_has_goto_to


# ═══════════════════════════════════════════════════════════════════
# Main dispatcher
# ═══════════════════════════════════════════════════════════════════

def lower_stmt(stmt, hu, ctx: LowerContext, declared: Dict[str, Any],
               call_lowerer=None, flow_info=None) -> Optional[List[CppStatement]]:
    """Lower a single HIR statement to CppStatement(s).

    Args:
        stmt: HIR statement node
        hu: HirUnit (for kind checks)
        ctx: LowerContext
        declared: declared variable name → CppType mapping
        call_lowerer: callable for lowering HirCall (from call_hir.py)
        flow_info: DoLoopFlowInfo dict for this unit

    Returns:
        List of CppStatement, or None if no-op (CONTINUE, FORMAT).
    """
    from src.hir.nodes import (
        HirAssignment, HirCall, HirIf, HirDoLoop,
        HirGoto, HirReturn, HirStop, HirContinue, HirDeclaration,
        HirIoStmt, HirArithmeticIf, HirSelectCase, HirDataStmt,
        HirAllocate, HirDeallocate, HirFormat, HirUnitKind,
    )

    # ── Label handling ──
    if stmt.label:
        from src.hir.nodes import HirContinue as _HC
        if isinstance(stmt, HirFormat):
            return None
        lbl_stmt = CppLabel(label=stmt.label)
        saved_label = stmt.label
        stmt.label = 0
        inner = lower_stmt(stmt, hu, ctx, declared, call_lowerer, flow_info)
        stmt.label = saved_label
        if inner:
            return [lbl_stmt] + inner
        return [lbl_stmt]

    # ── Dispatch ──
    if isinstance(stmt, HirDeclaration):
        return _lower_hir_decl(stmt, ctx, declared)
    elif isinstance(stmt, HirAssignment):
        return _lower_hir_assign(stmt, ctx)
    elif isinstance(stmt, HirCall):
        if call_lowerer:
            return call_lowerer(stmt, ctx)
        return _lower_hir_call_builtin(stmt, ctx)
    elif isinstance(stmt, HirIf):
        return _lower_hir_if(stmt, hu, ctx, declared, call_lowerer, flow_info)
    elif isinstance(stmt, HirDoLoop):
        return _lower_hir_do(stmt, hu, ctx, declared, call_lowerer, flow_info)
    elif isinstance(stmt, HirGoto):
        target = getattr(stmt, 'target_label', 0)
        return [CppGoto(label=target)] if target else None
    elif isinstance(stmt, HirReturn):
        return _lower_hir_return(stmt, hu, ctx)
    elif isinstance(stmt, HirStop):
        return _lower_hir_stop(stmt)
    elif isinstance(stmt, HirContinue):
        return None
    elif isinstance(stmt, HirDataStmt):
        return _lower_hir_data(stmt, hu, ctx)
    elif isinstance(stmt, HirIoStmt):
        return _lower_hir_io(stmt, ctx)
    elif isinstance(stmt, HirArithmeticIf):
        return _lower_hir_arithmetic_if(stmt, ctx)
    elif isinstance(stmt, HirSelectCase):
        return _lower_hir_select_case(stmt, hu, ctx, declared, call_lowerer, flow_info)
    elif isinstance(stmt, HirAllocate):
        return _lower_hir_allocate(stmt, ctx)
    elif isinstance(stmt, HirDeallocate):
        return _lower_hir_deallocate(stmt)

    return None


# ═══════════════════════════════════════════════════════════════════
# Assignment
# ═══════════════════════════════════════════════════════════════════

def _lower_hir_assign(stmt, ctx: LowerContext) -> Optional[List[CppStatement]]:
    """Lower HirAssignment to CppExprStmt."""
    from src.hir.nodes import HirArrayRef, HirSubstringRef, HirVariable

    is_stmt_func = getattr(stmt, 'is_stmt_func', False)

    # Check for array slice assignment
    is_slice = False
    if isinstance(stmt.target, (HirArrayRef, HirSubstringRef)):
        if isinstance(stmt.target, HirArrayRef):
            if any(isinstance(i, (list, tuple)) for i in stmt.target.indices):
                is_slice = True
        elif isinstance(stmt.target, HirSubstringRef):
            if stmt.target.start is not None or stmt.target.end is not None:
                is_slice = True

    if is_slice:
        return _lower_hir_slice_assign(stmt, ctx)

    # Statement function definition
    if is_stmt_func:
        return _lower_hir_stmt_func(stmt, ctx)

    # Normal assignment: target = value
    tgt = lower_expr(stmt.target, ctx)
    val = lower_expr(stmt.value, ctx)

    if tgt is None or val is None:
        return None

    # Function return value renaming: `fun = expr` → `_ret_fun_ = expr`
    if isinstance(stmt.target, HirVariable):
        raw_name = stmt.target.name.lower()
        if raw_name == ctx.unit_name:
            tgt = CppVariableRef(name=f"_ret_{ctx.unit_name}_")
        elif raw_name in ctx.entry_names:
            tgt = CppVariableRef(name=f"{raw_name}_")

    return [CppExprStmt(expr_obj=CppBinaryOp(left=tgt, op=" = ", right=val))]


def _lower_hir_stmt_func(stmt, ctx: LowerContext) -> Optional[List[CppStatement]]:
    """Lower a statement function definition to a CppLambda."""
    from src.hir.nodes import HirVariable
    from src.cpp_ir.nodes import CppLambda, CppReturn

    name = stmt.target.name.lower()
    params = []
    param_types = {}
    for idx in stmt.target.indices:
        if isinstance(idx, HirVariable):
            pname = idx.name.lower()
            params.append(pname)
            first = pname[0] if pname else 'i'
            ptype = "f2c_integer" if first in 'ijklmn' else "f2c_real"
            param_types[pname] = ptype

    val_expr = lower_expr(stmt.value, ctx)
    if val_expr is None:
        return None

    lambda_params = [
        CppParam(name=p, type=CppFundamentalType(param_types.get(p, "f2c_integer"), 4), is_void_ptr=False)
        for p in params
    ]
    return [CppLambda(
        name=_safe_ident(name),
        params=lambda_params,
        body=[CppReturn(value_expr=val_expr)],
        return_type=CppFundamentalType("auto", 0),
    )]


def _lower_hir_slice_assign(stmt, ctx: LowerContext) -> Optional[List[CppStatement]]:
    """Lower array slice assignment to a CppFor loop."""
    from src.hir.nodes import (
        HirArrayRef, HirSubstringRef, HirVariable,
        HirLiteral, HirBinaryOp, HirUnaryOp, HirFunctionCall,
    )

    tgt = stmt.target
    # Find the slice range variable and bounds
    range_indices = []
    if isinstance(tgt, HirArrayRef):
        for i, idx in enumerate(tgt.indices):
            if isinstance(idx, (list, tuple)):
                range_indices.append((i, idx))
    elif isinstance(tgt, HirSubstringRef):
        range_indices = [(0, [tgt.start, tgt.end])]

    if not range_indices:
        return None

    ri, (lo_expr, hi_expr) = range_indices[0]
    lo_s = expr_to_str(lo_expr, ctx) if lo_expr else "1"
    hi_s = expr_to_str(hi_expr, ctx) if hi_expr else lo_s

    # Generate loop variable
    loop_var = "_lv"
    tgt_name = tgt.name.lower()

    # Replace range indices with loop variable
    def _replace_ranges(expr, lv):
        if isinstance(expr, HirArrayRef):
            new_indices = []
            for j, idx in enumerate(expr.indices):
                if isinstance(idx, (list, tuple)):
                    new_indices.append(HirVariable(name=lv))
                else:
                    new_indices.append(idx)
            return HirArrayRef(name=expr.name, indices=new_indices)
        if isinstance(expr, HirSubstringRef):
            return HirSubstringRef(name=expr.name, start=HirVariable(name=lv),
                                   end=HirVariable(name=lv))
        if isinstance(expr, HirBinaryOp):
            left = _replace_ranges(expr.left, lv)
            right = _replace_ranges(expr.right, lv)
            if left and right:
                return HirBinaryOp(op=expr.op, left=left, right=right)
            return None
        if isinstance(expr, HirUnaryOp):
            inner = _replace_ranges(expr.operand, lv)
            if inner:
                return HirUnaryOp(op=expr.op, operand=inner)
            return None
        if isinstance(expr, HirFunctionCall):
            raw_args_inner = [a.expr if hasattr(a, 'expr') else a for a in expr.args]
            new_args = [_replace_ranges(a, lv) for a in raw_args_inner]
            return HirFunctionCall(name=expr.name, args=new_args, is_intrinsic=expr.is_intrinsic)
        return expr

    new_tgt = _replace_ranges(tgt, loop_var)
    new_val = _replace_ranges(stmt.value, loop_var)
    if new_val is None:
        return None

    new_val_expr = lower_expr(new_val, ctx)
    if new_val_expr is None:
        return None

    loop_var_ref = CppVariableRef(name=loop_var)
    tgt_ref = CppFortranArrayRef(name=tgt_name, indices=[loop_var_ref])
    body = [CppExprStmt(expr_obj=CppBinaryOp(left=tgt_ref, op=" = ", right=new_val_expr))]
    return [CppFor(
        init=f"f2c_integer {loop_var} = {lo_s}",
        cond_obj=CppBinaryOp(left=CppVariableRef(name=loop_var), op=" <= ",
                              right=CppLiteral(value=hi_s)),
        incr=f"++{loop_var}",
        body=body)]


# ═══════════════════════════════════════════════════════════════════
# Built-in call lowering (fallback when call_hir.py not available)
# ═══════════════════════════════════════════════════════════════════

def _lower_hir_call_builtin(stmt, ctx: LowerContext) -> Optional[List[CppStatement]]:
    """Built-in call lowering — delegates to call_hir."""
    from src.lowering.call_hir import _lower_builtin_runtime
    name = stmt.name.lower()
    return _lower_builtin_runtime(name, stmt, ctx)


def _lower_body(body_stmts: list, hu, ctx: LowerContext,
                declared: dict, call_lowerer=None, flow_info=None
                ) -> List[CppStatement]:
    """Lower a list of HIR body statements to CppStatement list."""
    result: List[CppStatement] = []
    for stmt in body_stmts:
        r = lower_stmt(stmt, hu, ctx, declared, call_lowerer, flow_info)
        if r:
            if isinstance(r, list):
                result.extend(r)
            else:
                result.append(r)
    return result


# ═══════════════════════════════════════════════════════════════════
# IF / DO / SELECT CASE
# ═══════════════════════════════════════════════════════════════════

def _lower_hir_if(stmt, hu, ctx: LowerContext, declared: dict,
                  call_lowerer=None, flow_info=None) -> Optional[List[CppStatement]]:
    """Lower HirIf to CppIf."""
    cond = lower_expr(stmt.condition, ctx)
    if cond is None:
        return None

    then_body = _lower_body(stmt.then_body, hu, ctx, declared, call_lowerer, flow_info)
    else_body = _lower_body(stmt.else_body, hu, ctx, declared, call_lowerer, flow_info)

    if else_body:
        return [CppIf(cond_obj=cond, then_body=then_body, else_body=else_body)]
    return [CppIf(cond_obj=cond, then_body=then_body)]


def _lower_hir_do(stmt, hu, ctx: LowerContext, declared: dict,
                  call_lowerer=None, flow_info=None) -> Optional[List[CppStatement]]:
    """Lower HirDoLoop to CppFor/CppWhile."""
    body = _lower_body(stmt.body, hu, ctx, declared, call_lowerer, flow_info)

    # Strip terminal labels not referenced by any GOTO inside the loop
    if stmt.terminal_label and not body_has_goto_to(body, stmt.terminal_label):
        body = [s for s in body if not (isinstance(s, CppLabel) and s.label == stmt.terminal_label)]

    # DO WHILE
    if stmt.is_do_while and stmt.while_condition:
        cond = lower_expr(stmt.while_condition, ctx)
        return [CppWhile(cond_obj=cond or CppLiteral(value="true"), body=body)]

    var = stmt.var_name.lower()
    start_s = expr_to_str(stmt.start, ctx) if stmt.start else "1"
    end_s = expr_to_str(stmt.end, ctx) if stmt.end else "1"
    step_s = expr_to_str(stmt.step, ctx) if stmt.step else None

    if start_s is None or end_s is None:
        return None

    cond_s = f"{var} <= {end_s}"
    incr = f"{var} += {step_s}" if step_s else f"++{var}"

    # Flow analysis: does this DO have GOTOs that exit the loop?
    do_key = (var, stmt.terminal_label)
    do_flow = flow_info.get(do_key) if flow_info else None
    has_exit_goto = bool(do_flow and do_flow.exit_gotos)

    if has_exit_goto:
        init = f"{var} = {start_s}"
        decl = CppVarDecl(name=var, type=CppFundamentalType("f2c_integer", ctx.int_width), init="{0}")
        loop_cond = CppBinaryOp(left=CppVariableRef(name=var), op=" <= ", right=CppLiteral(value=end_s))
        return [decl, CppFor(init=init, cond_obj=loop_cond, incr=incr, body=body)]

    init = f"f2c_integer {var} = {start_s}"
    loop_cond = CppBinaryOp(left=CppVariableRef(name=var), op=" <= ", right=CppLiteral(value=end_s))
    return [CppFor(init=init, cond_obj=loop_cond, incr=incr, body=body)]


def _lower_hir_select_case(stmt, hu, ctx: LowerContext, declared: dict,
                           call_lowerer=None, flow_info=None) -> Optional[List[CppStatement]]:
    """Lower HirSelectCase to CppSwitch."""
    expr_obj = lower_expr(stmt.expression, ctx)
    if expr_obj is None:
        return None

    cpp_cases = []
    for case in stmt.cases:
        body_stmts = _lower_body(case.body, hu, ctx, declared, call_lowerer, flow_info)
        for sel in case.selectors:
            if sel.is_default:
                cpp_cases.append(CppCase(value="", body=list(body_stmts), is_default=True))
            elif sel.low is not None:
                val = expr_to_str(sel.low, ctx)
                if sel.high is not None:
                    hi = expr_to_str(sel.high, ctx)
                    val = f"{val} ... {hi}"
                cpp_cases.append(CppCase(value=val or "?", body=list(body_stmts)))

    if stmt.default_body:
        def_stmts = _lower_body(stmt.default_body, hu, ctx, declared, call_lowerer, flow_info)
        cpp_cases.append(CppCase(value="", body=def_stmts, is_default=True))

    return [CppSwitch(cases=cpp_cases, expr_obj=expr_obj)]


# ═══════════════════════════════════════════════════════════════════
# Simple statements
# ═══════════════════════════════════════════════════════════════════

def _lower_hir_return(stmt, hu, ctx: LowerContext) -> List[CppStatement]:
    """Lower HirReturn."""
    from src.hir.nodes import HirUnitKind
    is_func = hu.kind == HirUnitKind.FUNCTION if hasattr(hu, 'kind') else False
    is_prog = hu.kind == HirUnitKind.PROGRAM if hasattr(hu, 'kind') else False

    if is_func:
        func_name = ctx.unit_name
        return [CppReturn(value=f"_ret_{func_name}_")]
    if is_prog:
        return [CppReturn(value="0")]
    return [CppReturn(value="")]


def _lower_hir_stop(stmt) -> List[CppStatement]:
    """Lower HirStop to CppFunctionCall."""
    if stmt.message:
        try:
            code = int(stmt.message)
            return [CppExprStmt(expr_obj=CppFunctionCall(
                name="f2c::stop", args=[CppLiteral(value=str(code))]))]
        except ValueError:
            msg_escaped = stmt.message.replace('"', '\\"')
            return [CppExprStmt(expr_obj=CppFunctionCall(
                name="f2c::stop", args=[CppStringLiteral(value=f'"{msg_escaped}"')]))]
    return [CppExprStmt(expr_obj=CppFunctionCall(name="f2c::stop", args=[]))]


def _lower_hir_arithmetic_if(stmt, ctx: LowerContext) -> Optional[List[CppStatement]]:
    """Lower HirArithmeticIf to three CppIf nodes."""
    cond_expr = lower_expr(stmt.condition, ctx)
    if cond_expr is None:
        return None
    return [
        CppIf(cond_obj=CppBinaryOp(left=cond_expr, op=" < ", right=CppLiteral(value="0")),
              then_body=[CppGoto(label=stmt.neg_label)]),
        CppIf(cond_obj=CppBinaryOp(left=cond_expr, op=" == ", right=CppLiteral(value="0")),
              then_body=[CppGoto(label=stmt.zero_label)]),
        CppGoto(label=stmt.pos_label),
    ]


def _lower_hir_allocate(stmt, ctx: LowerContext) -> Optional[List[CppStatement]]:
    """Lower HirAllocate."""
    stmts = []
    for alloc in stmt.allocations:
        dim_exprs = [lower_expr(s, ctx) or CppLiteral(value="0") for s in alloc.shape]
        stmts.append(CppExprStmt(expr_obj=CppFunctionCall(
            name=f"{alloc.name.lower()}.resize", args=dim_exprs)))
    return stmts if stmts else None


def _lower_hir_deallocate(stmt) -> Optional[List[CppStatement]]:
    """Lower HirDeallocate."""
    if stmt.names:
        return [CppExprStmt(expr_obj=CppFunctionCall(
            name=f"{stmt.names[0].lower()}.clear", args=[]))]
    return None


# ═══════════════════════════════════════════════════════════════════
# DATA statement
# ═══════════════════════════════════════════════════════════════════

def _lower_hir_data(stmt, hu, ctx: LowerContext) -> Optional[List[CppStatement]]:
    """Lower HirDataStmt."""
    from src.hir.nodes import HirUnitKind

    stmts = []
    for pair in stmt.pairs:
        target_low = pair.target.lower()
        target_base = target_low.split('(')[0] if '(' in target_low else target_low
        gs = ctx.global_symbols
        tsym = gs.get(target_base)
        is_common = tsym is not None and getattr(tsym, 'is_common', False)

        if is_common and hu.kind != HirUnitKind.PROGRAM:
            # COMMON DATA init collected elsewhere
            val_str = expr_to_str(pair.value, ctx)
            if val_str:
                ctx._common_data_init = getattr(ctx, '_common_data_init', {}) or {}
                ctx._common_data_init[target_base] = val_str
            continue

        if pair.array_values:
            val_exprs = [lower_expr(av, ctx) for av in pair.array_values if av]
            val_exprs = [e for e in val_exprs if e is not None]
            if val_exprs:
                from src.cpp_ir.expressions import CppInitializerList
                stmts.append(CppExprStmt(expr_obj=CppBinaryOp(
                    left=CppVariableRef(name=pair.target),
                    op=" = ",
                    right=CppInitializerList(elements=val_exprs))))
        else:
            val_expr = lower_expr(pair.value, ctx)
            if val_expr is not None:
                stmts.append(CppExprStmt(expr_obj=CppBinaryOp(
                    left=CppVariableRef(name=pair.target),
                    op=" = ",
                    right=val_expr)))
    return stmts if stmts else None


# ═══════════════════════════════════════════════════════════════════
# I/O statement (delegates to src/lowering/io.py)
# ═══════════════════════════════════════════════════════════════════

def _lower_hir_io(stmt, ctx: LowerContext) -> Optional[List[CppStatement]]:
    """Lower HirIoStmt — delegates to io_hir."""
    from src.lowering.io_hir import lower_io
    return lower_io(stmt, ctx)

def _lower_hir_decl(stmt, ctx: LowerContext, declared: Dict[str, Any]) -> Optional[List[CppStatement]]:
    """Lower HirDeclaration to CppVarDecl list."""
    from src.cpp_ir.cpp_types import CppNamedType, CppArrayType as _CppArrType
    from src.passes.infrastructure import is_void_cpp_type

    stmts = []
    param_names = ctx.unit_params
    all_names = ctx.all_unit_names
    hu_name = ctx.unit_name
    gs = ctx.global_symbols

    for sym in stmt.variables:
        vname = sym.name.lower()

        # Skip function return variable
        if hu_name and vname == hu_name:
            continue
        # Skip parameters (declared in function signature)
        if vname in param_names:
            continue
        # Skip already-declared
        if vname in declared:
            continue
        # Skip COMMON
        if sym.is_common:
            continue
        # Skip EXTERNAL function names
        if vname in all_names:
            continue
        # Skip Cray pointee (handled by CrayPointerFixupPass)
        if sym.is_cray_pointee:
            continue

        cpp_type = sym.cpp_type
        if is_void_cpp_type(cpp_type):
            continue

        safe_name = _safe_ident(vname)

        if sym.is_array and sym.dimensions:
            from src.cpp_ir.cpp_types import CppArrayType as CArrType
            extents = [str(d.upper) if d.upper and d.upper > 0 else "0" for d in sym.dimensions]
            arr_type = CArrType(element_type=cpp_type, extents=extents)
            stmts.append(CppVarDecl(name=safe_name, type=arr_type))
        elif sym.is_parameter:
            stmts.append(CppVarDecl(name=safe_name, type=cpp_type, is_constexpr=True,
                                    init=expr_to_str(sym.init_value, ctx) if sym.init_value else None))
        elif sym.init_value_str:
            stmts.append(CppVarDecl(name=safe_name, type=cpp_type, init=sym.init_value_str))
        else:
            init_val = expr_to_str(sym.init_value, ctx) if sym.init_value else "{0}"
            stmts.append(CppVarDecl(name=safe_name, type=cpp_type, init=init_val))
            # Track for DATA merging
            if sym.init_value and init_val:
                val_expr = lower_expr(sym.init_value, ctx)
                if val_expr:
                    stmts.append(CppExprStmt(expr_obj=CppBinaryOp(
                        left=CppVariableRef(name=safe_name),
                        op=" = ",
                        right=val_expr)))

        declared[vname] = cpp_type

    return stmts if stmts else None
