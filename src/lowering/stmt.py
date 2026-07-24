"""
Statement lowering: Fortran statements → CppIR.

Extracted from ``FortranToCppTransformer``.  The dispatcher
``transform_statement`` routes to individual handlers.
"""

from __future__ import annotations
from typing import Dict, List, Optional, Any, Callable

from src.cpp_ir.nodes import (CppStatement, CppExprStmt,
                               CppFor, CppIf, CppGoto, CppReturn)
from src.cpp_ir.expressions import CppRawExpr, CppLiteral
from src.cpp_ir.cpp_types import CppStringType
from src.lowering.context import LoweringContext
from src.lowering.expr import expr_str as _expr_str, transform_expr as _xform_expr
from src.abi.mangle import safe_ident as _safe_ident


# ═══════════════════════════════════════════════════════════════════
# Main dispatcher
# ═══════════════════════════════════════════════════════════════════

def transform_statement(stmt: dict, ctx: LoweringContext,
                        declared_vars: dict = None) -> Optional[List[CppStatement]]:
    """Transform a single Fortran statement to CppIR statements.

    Args:
        stmt: Fortran statement dict from parser.
        ctx: Shared lowering context.
        declared_vars: Map of variable name → CppType (from declarations).

    Returns:
        List of CppStatement, or None if statement produces no code.
    """
    if not isinstance(stmt, dict):
        return None

    stype = stmt.get("__type__", "")

    if stype == "Assignment":
        return _transform_assignment(stmt, ctx, declared_vars)
    elif stype == "Call":
        return _transform_call(stmt, ctx, declared_vars)
    elif stype == "IfBlock":
        return _transform_if(stmt, ctx, declared_vars)
    elif stype == "DoLoop":
        return _transform_do(stmt, ctx, declared_vars)
    elif stype == "DoWhile":
        return _transform_do_while(stmt, ctx, declared_vars)
    elif stype == "Goto":
        return _transform_goto(stmt, ctx)
    elif stype == "Return":
        return _transform_return(stmt, ctx)
    elif stype == "Stop":
        return _transform_stop(stmt, ctx)
    elif stype == "IoStatement":
        from src.lowering.io import transform_io
        return transform_io(stmt, ctx)
    elif stype == "Declaration":
        return None  # Handled by declaration pass
    elif stype == "Format":
        return None  # Handled by format pass
    elif stype == "DataStmt":
        return None  # Handled by data pass
    elif stype == "NullifyStmt":
        return _transform_nullify(stmt, ctx)
    elif stype == "Allocate":
        return _transform_allocate(stmt, ctx)
    elif stype == "Deallocate":
        return _transform_deallocate(stmt, ctx)
    elif stype == "ArithmeticIf":
        return _transform_arithmetic_if(stmt, ctx)
    elif stype == "ComputedGoto":
        return _transform_computed_goto(stmt, ctx)
    elif stype == "PointerAssignment":
        return _transform_pointer_assignment(stmt, ctx)
    elif stype == "PointerStmt":
        return _transform_pointer_stmt(stmt, ctx)
    elif stype in ("SelectCase", "WhereConstruct", "ForallConstruct",
                   "Entry", "Interface", "UseStmt", "Equivalence",
                   "StructureDeclaration", "TypeDeclaration", "Continue",
                   "ASTNode"):
        return None  # Handled by transformer or pre-pass


# ═══════════════════════════════════════════════════════════════════
# Assignment
# ═══════════════════════════════════════════════════════════════════

def _transform_assignment(stmt: dict, ctx: LoweringContext,
                          declared_vars: dict = None) -> Optional[List[CppStatement]]:
    """Transform an assignment ``a = b``."""
    target_node = stmt.get("target")
    value_node = stmt.get("value")

    symtab = ctx.symtab

    # Array section target (range indices) — generate a for-loop
    if isinstance(target_node, dict) and target_node.get("__type__") == "ArrayRef":
        indices = target_node.get("indices", [])
        if indices and all(isinstance(idx, list) for idx in indices):
            name = target_node.get("name", "")
            val_is_ctor = (isinstance(value_node, dict)
                           and value_node.get("__type__") == "ArrayConstructor")
            if val_is_ctor:
                val = _expr_str(value_node, symtab)
                if name and val is not None:
                    return [CppExprStmt(expr_obj=CppRawExpr(text=f"{name} = {val}"))]
            val_has_range = (isinstance(value_node, dict)
                             and value_node.get("__type__") == "ArrayRef"
                             and any(isinstance(idx, list) for idx in value_node.get("indices", [])))
            if not val_has_range:
                v_sym = symtab.lookup(name) if symtab else None
                is_char_var = v_sym is not None and isinstance(v_sym.cpp_type, CppStringType)
                if is_char_var:
                    pass  # fall through to substring assignment
                else:
                    lo_expr = _expr_str(indices[0][0], symtab)
                    hi_expr = _expr_str(indices[0][1], symtab)
                    if lo_expr and hi_expr and name:
                        loop_var = f"_f2c_s{ctx.cat_counter}"
                        ctx.cat_counter += 1
                        new_target = _replace_range_indices(target_node, loop_var)
                        new_target_str = _expr_str(new_target, symtab)
                        val_str = _expr_str(value_node, symtab)
                        if new_target_str and val_str is not None:
                            body = [CppExprStmt(
                                expr_obj=CppRawExpr(text=f"{new_target_str} = {val_str}"))]
                            init = f"f2c_integer {loop_var} = {lo_expr}"
                            cond = f"{loop_var} <= {hi_expr}"
                            return [CppFor(init=init, cond_obj=CppRawExpr(text=cond),
                                           incr=f"++{loop_var}", body=body)]
            else:
                lo_expr = _expr_str(indices[0][0], symtab)
                hi_expr = _expr_str(indices[0][1], symtab)
                if lo_expr and hi_expr and name:
                    loop_var = f"_f2c_s{ctx.cat_counter}"
                    ctx.cat_counter += 1
                    new_target = _replace_range_indices(target_node, loop_var)
                    new_value = _replace_range_indices(value_node, loop_var)
                    new_target_str = _expr_str(new_target, symtab)
                    new_val_str = _expr_str(new_value, symtab)
                    if new_target_str and new_val_str is not None:
                        body = [CppExprStmt(
                            expr_obj=CppRawExpr(text=f"{new_target_str} = {new_val_str}"))]
                        init = f"f2c_integer {loop_var} = {lo_expr}"
                        cond = f"{loop_var} <= {hi_expr}"
                        return [CppFor(init=init, cond_obj=CppRawExpr(text=cond),
                                       incr=f"++{loop_var}", body=body)]

    # Substring assignment
    if isinstance(target_node, dict) and target_node.get("__type__") == "ArrayRef":
        name = target_node.get("name", "")
        indices = target_node.get("indices", [])
        v_sym = symtab.lookup(name) if symtab else None
        is_char_var = v_sym is not None and isinstance(v_sym.cpp_type, CppStringType)
        if is_char_var and indices and isinstance(indices[0], list) and len(indices[0]) == 2:
            lo = _expr_str(indices[0][0], symtab)
            hi = _expr_str(indices[0][1], symtab)
            if lo and hi:
                vtype = value_node.get("__type__", "") if isinstance(value_node, dict) else ""
                if vtype == "Literal" and value_node.get("lit_type") == "CHARACTER":
                    val_raw = str(value_node.get("value", ""))
                    val_inner = val_raw.strip("'") if val_raw.startswith("'") else val_raw.strip('"')
                    if len(val_inner) == 1:
                        c = val_inner
                        if c == "'": c = "\\'"
                        elif c == "\\": c = "\\\\"
                        return [CppExprStmt(
                            expr_obj=CppRawExpr(text=f"{name}.write_substr({lo}, {hi}, '{c}')"))]
                    else:
                        return [CppExprStmt(
                            expr_obj=CppRawExpr(
                                text=f'{name}.write_substr({lo}, {hi}, "{val_inner}", {len(val_inner)})'))]
                elif vtype == "FunctionCall":
                    val = _expr_str(value_node, symtab)
                    if val:
                        return [CppExprStmt(
                            expr_obj=CppRawExpr(
                                text=f"{name}.write_substr({lo}, {hi}, ({val}).c_str())"))]
                else:
                    val = _expr_str(value_node, symtab)
                    if val:
                        return [CppExprStmt(
                            expr_obj=CppRawExpr(text=f"{name}.write_substr({lo}, {hi}, {val})"))]

    target = _expr_str(target_node, symtab)
    value = _expr_str(value_node, symtab)
    if target is None or value is None:
        return None

    # CHARACTER literal assigned to INTEGER target
    char_to_int_value = None
    if (isinstance(target_node, dict) and target_node.get("__type__") == "Identifier"
            and isinstance(value_node, dict) and value_node.get("__type__") == "Literal"
            and value_node.get("lit_type") == "CHARACTER"):
        tgt_name = target_node.get("name", "").lower()
        tgt_sym = symtab.lookup(tgt_name) if symtab else None
        if tgt_sym and tgt_sym.cpp_type and hasattr(tgt_sym.cpp_type, 'name'):
            tgt_cpp_name = tgt_sym.cpp_type.name
            if "f2c_integer" in tgt_cpp_name:
                raw = str(value_node.get("value", ""))
                if raw.startswith("'") and raw.endswith("'"):
                    inner = raw[1:-1].replace("''", "'")
                elif raw.startswith('"') and raw.endswith('"'):
                    inner = raw[1:-1].replace('""', '"')
                else:
                    inner = raw
                int_size = ctx.int_width
                chars = inner[:int_size].ljust(int_size, ' ')
                val = 0
                for i in range(int_size):
                    val |= ord(chars[i]) << (i * 8)
                char_to_int_value = str(val)
                value = char_to_int_value

    assign_expr = CppRawExpr(text=f"{target} = {value}")
    return [CppExprStmt(expr_obj=assign_expr)]


# ═══════════════════════════════════════════════════════════════════
# Call
# ═══════════════════════════════════════════════════════════════════

def _transform_call(stmt: dict, ctx: LoweringContext,
                    declared_vars: dict = None) -> Optional[List[CppStatement]]:
    """Transform a CALL statement."""
    name = stmt.get("name", "")
    args = stmt.get("args", [])
    low = name.lower()
    symtab = ctx.symtab

    arg_strs = [_expr_str(a, symtab) for a in args]
    arg_strs = [s for s in arg_strs if s is not None]

    sym = symtab.lookup(name) if symtab else None
    is_contained = low in (ctx.contained_lambda_names or set())

    if sym and sym.sym_type in ("SUBROUTINE", "FUNCTION"):
        if is_contained:
            wrapped = [f"f2c_arg({s})" for s in arg_strs]
            return [CppExprStmt(expr_obj=CppRawExpr(text=f"{low}({', '.join(wrapped)});"))]
        return [CppExprStmt(expr_obj=CppRawExpr(text=f"{low}_({', '.join(arg_strs)});"))]

    if sym and sym.sym_type == "INTRINSIC":
        c_name = sym.cpp_name or f"f2c::{low}"
        return [CppExprStmt(expr_obj=CppRawExpr(text=f"{c_name}({', '.join(arg_strs)});"))]

    if is_contained:
        wrapped = [f"f2c_arg({s})" for s in arg_strs]
        return [CppExprStmt(expr_obj=CppRawExpr(text=f"{low}({', '.join(wrapped)});"))]

    call_args = ", ".join(arg_strs)
    cpp_name = low
    if not is_contained and not stmt.get("is_intrinsic", False):
        cpp_name = f"{low}_"

    return [CppExprStmt(expr_obj=CppRawExpr(text=f"{cpp_name}({call_args});"))]


# ═══════════════════════════════════════════════════════════════════
# Control flow
# ═══════════════════════════════════════════════════════════════════

def _transform_if(stmt: dict, ctx: LoweringContext,
                  declared_vars: dict = None) -> Optional[List[CppStatement]]:
    """Transform an IF statement or IF-THEN-ELSE construct."""
    symtab = ctx.symtab
    cond = _expr_str(stmt.get("condition"), symtab)
    then_body = _process_body(stmt.get("then_body", []), ctx, declared_vars)
    else_body = _process_body(stmt.get("else_body", []), ctx, declared_vars)

    if cond is None:
        return None

    if else_body:
        return [CppIf(cond_obj=CppRawExpr(text=cond),
                      then_body=then_body, else_body=else_body)]
    return [CppIf(cond_obj=CppRawExpr(text=cond), then_body=then_body)]


def _transform_do(stmt: dict, ctx: LoweringContext,
                  declared_vars: dict = None) -> Optional[List[CppStatement]]:
    """Transform a DO loop."""
    symtab = ctx.symtab
    var = stmt.get("var", "i")
    start = _expr_str(stmt.get("start"), symtab)
    end = _expr_str(stmt.get("end"), symtab)
    step = _expr_str(stmt.get("step"), symtab)
    body = _process_body(stmt.get("body", []), ctx, declared_vars)

    if start is None or end is None:
        return None

    init = f"f2c_integer {var} = {start}"
    if step and step != "1":
        cond = f"{var} <= {end}" if (step.startswith("-") if step else False) else f"{var} <= {end}"
        incr = f"{var} += {step}"
    else:
        cond = f"{var} <= {end}"
        incr = f"++{var}"

    return [CppFor(init=init, cond_obj=CppRawExpr(text=cond), incr=incr, body=body)]


def _transform_do_while(stmt: dict, ctx: LoweringContext,
                        declared_vars: dict = None) -> Optional[List[CppStatement]]:
    """Transform a DO WHILE loop."""
    symtab = ctx.symtab
    cond = _expr_str(stmt.get("condition"), symtab)
    body = _process_body(stmt.get("body", []), ctx, declared_vars)

    if cond is None:
        return None

    return [CppFor(init="", cond_obj=CppRawExpr(text=cond), incr="", body=body)]


def _transform_goto(stmt: dict, ctx: LoweringContext) -> Optional[List[CppStatement]]:
    """Transform a GOTO statement."""
    label = stmt.get("label", 0)
    if label:
        return [CppGoto(label=f"label_{label}")]
    target = stmt.get("target", "")
    if target:
        return [CppGoto(label=f"label_{target}")]
    return None


def _transform_return(stmt: dict, ctx: LoweringContext) -> Optional[List[CppStatement]]:
    """Transform a RETURN statement."""
    alt = stmt.get("alt_return", 0)
    if alt:
        return [CppReturn(value=f"label_{alt}")]
    return [CppReturn()]


def _transform_stop(stmt: dict, ctx: LoweringContext) -> Optional[List[CppStatement]]:
    """Transform a STOP statement."""
    code = stmt.get("code", "")
    if code:
        return [CppExprStmt(expr_obj=CppRawExpr(text=f"f2c::stop({code});"))]
    return [CppExprStmt(expr_obj=CppRawExpr(text="f2c::stop(0);"))]


# ═══════════════════════════════════════════════════════════════════
# Memory management
# ═══════════════════════════════════════════════════════════════════

def _transform_nullify(stmt: dict, ctx: LoweringContext) -> Optional[List[CppStatement]]:
    """Transform a NULLIFY statement."""
    items = stmt.get("items", [])
    symtab = ctx.symtab
    stmts = []
    for item in items:
        name = _expr_str(item, symtab)
        if name:
            stmts.append(CppExprStmt(expr_obj=CppRawExpr(text=f"{name} = nullptr;")))
    return stmts if stmts else None


def _transform_allocate(stmt: dict, ctx: LoweringContext) -> Optional[List[CppStatement]]:
    """Transform an ALLOCATE statement."""
    items = stmt.get("items", [])
    symtab = ctx.symtab
    stmts = []
    for item in items:
        name = _expr_str(item, symtab)
        if name:
            stmts.append(CppExprStmt(expr_obj=CppRawExpr(text=f"{name}.allocate();")))
    return stmts if stmts else None


def _transform_deallocate(stmt: dict, ctx: LoweringContext) -> Optional[List[CppStatement]]:
    """Transform a DEALLOCATE statement."""
    items = stmt.get("items", [])
    symtab = ctx.symtab
    stmts = []
    for item in items:
        name = _expr_str(item, symtab)
        if name:
            stmts.append(CppExprStmt(expr_obj=CppRawExpr(text=f"{name}.deallocate();")))
    return stmts if stmts else None


# ═══════════════════════════════════════════════════════════════════
# Arithmetic IF / Computed GOTO
# ═══════════════════════════════════════════════════════════════════

def _transform_arithmetic_if(stmt: dict, ctx: LoweringContext) -> Optional[List[CppStatement]]:
    """Transform an arithmetic IF."""
    cond = _expr_str(stmt.get("condition"), ctx.symtab)
    lt_label = stmt.get("lt_label", 0)
    eq_label = stmt.get("eq_label", 0)
    gt_label = stmt.get("gt_label", 0)

    if cond is None:
        return None

    lines = [
        f"if ({cond} < 0) goto label_{lt_label};",
        f"if ({cond} == 0) goto label_{eq_label};",
        f"goto label_{gt_label};",
    ]
    return [CppExprStmt(expr_obj=CppRawExpr(text="\n".join(lines)))]


def _transform_computed_goto(stmt: dict, ctx: LoweringContext) -> Optional[List[CppStatement]]:
    """Transform a computed GOTO."""
    expr = _expr_str(stmt.get("expression"), ctx.symtab)
    labels = stmt.get("labels", [])

    if expr is None or not labels:
        return None

    cases = []
    for i, lbl in enumerate(labels):
        cases.append(f"case {i+1}: goto label_{lbl};")
    switch = f"switch ({expr}) {{\n" + "\n".join(cases) + "\n}"
    switch += "default: break;\n}"
    return [CppExprStmt(expr_obj=CppRawExpr(text=switch))]


# ═══════════════════════════════════════════════════════════════════
# Pointer assignment / statement
# ═══════════════════════════════════════════════════════════════════

def _transform_pointer_assignment(stmt: dict, ctx: LoweringContext) -> Optional[List[CppStatement]]:
    """Transform a pointer assignment ``p => t``."""
    target = _expr_str(stmt.get("target"), ctx.symtab)
    value = _expr_str(stmt.get("value"), ctx.symtab)
    if target and value:
        return [CppExprStmt(expr_obj=CppRawExpr(text=f"{target} = &{value};"))]
    return None


def _transform_pointer_stmt(stmt: dict, ctx: LoweringContext) -> Optional[List[CppStatement]]:
    """Transform a POINTER statement (declaration already handled)."""
    return None  # POINTER declarations handled by decl pass


# ═══════════════════════════════════════════════════════════════════
# Stubs for complex constructs (delegate to transformer for now)
# ═══════════════════════════════════════════════════════════════════

def _transform_select_case(stmt: dict, ctx: LoweringContext,
                           declared_vars: dict = None) -> Optional[List[CppStatement]]:
    """Transform SELECT CASE into a switch statement."""
    from src.cpp_ir.nodes import CppSwitch, CppCase
    symtab = ctx.symtab
    expr_obj = _xform_expr(stmt.get("select_expr"), symtab)
    if expr_obj is None:
        return None
    cases = stmt.get("cases", [])
    cpp_cases = []
    for case in cases:
        case_exprs = case.get("case_value", [])
        body_stmts = _process_body(case.get("body", []), ctx, declared_vars)
        if case_exprs:
            for cv in case_exprs:
                cpp_cases.append(CppCase(
                    value=_expr_str(cv, symtab) or "?",
                    body=list(body_stmts),
                ))
        else:
            cpp_cases.append(CppCase(value="", body=body_stmts, is_default=True))
    return [CppSwitch(cases=cpp_cases, expr_obj=expr_obj)]


def _transform_where(stmt: dict, ctx: LoweringContext) -> Optional[List[CppStatement]]:
    """Transform WHERE — not yet implemented."""
    return None


def _transform_forall(stmt: dict, ctx: LoweringContext) -> Optional[List[CppStatement]]:
    """Transform FORALL — not yet implemented."""
    return None


# ═══════════════════════════════════════════════════════════════════
# Helpers
# ═══════════════════════════════════════════════════════════════════

def _process_body(body_list: list, ctx: LoweringContext,
                  declared_vars: dict = None) -> List[CppStatement]:
    """Process a list of statements into CppIR."""
    result = []
    for s in body_list:
        stmts = transform_statement(s, ctx, declared_vars)
        if stmts:
            result.extend(stmts)
    return result


def _replace_range_indices(node, loop_var: str):
    """Replace range indices in ArrayRef AST nodes with a scalar loop variable."""
    if isinstance(node, dict):
        updated = dict(node)
        if node.get("__type__") == "ArrayRef":
            indices = node.get("indices", [])
            if indices and all(isinstance(idx, list) for idx in indices):
                updated["indices"] = [{"__type__": "Identifier", "name": loop_var}]
        for key, val in list(updated.items()):
            if isinstance(val, (dict, list)):
                updated[key] = _replace_range_indices(val, loop_var)
        return updated
    elif isinstance(node, list):
        return [_replace_range_indices(item, loop_var) for item in node]
    return node
