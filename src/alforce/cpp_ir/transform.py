"""
CppIR-level transformations (pure functions, no pass dependencies).

All pure CppIR tree rewrites, constant folding, declaration dedup, and
pattern-matched helpers live here — not in passes/ or lowering/.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, Iterator, List, Optional, Set, Tuple

from alforce.cpp_ir.cpp_types import (
    CppArrayType,
    CppFundamentalType,
    CppReferenceType,
    CppType,
)
from alforce.cpp_ir.expressions import (
    CppAddrOf,
    CppArrayRef,
    CppBinaryOp,
    CppConstCast,
    CppDataRef,
    CppDeref,
    CppExpression,
    CppFortranArrayRef,
    CppFunctionCall,
    CppIndirectCall,
    CppLiteral,
    CppMemberAccess,
    CppPtrAdd,
    CppReinterpretCast,
    CppStaticCast,
    CppStringLiteral,
    CppSubscript,
    CppTemplateInstantiation,
    CppUnaryOp,
    CppVariableRef,
)
from alforce.abi.names import F2C_INTEGER_CTOR
from alforce.cpp_ir.nodes import (
    CppCompound,
    CppExprStmt,
    CppGoto,
    CppLabel,
    CppPreprocessorChoice,
    CppStatement,
    CppVarDecl,
    CppWriteStmt,
    cpp_stmt_body_attrs,
)
from alforce.intrinsics import runtime_name as _runtime_name


def as_string_literal(expr: CppExpression) -> Optional[CppStringLiteral]:
    """View *expr* as a C++ string literal, or ``None`` when it is not one."""
    if isinstance(expr, CppStringLiteral):
        return expr
    if (isinstance(expr, CppLiteral)
            and len(expr.value) >= 2
            and expr.value.startswith('"') and expr.value.endswith('"')):
        return CppStringLiteral(value=expr.value)
    return None


def _wrap_string_literal_for_concat(lit: CppStringLiteral) -> CppFunctionCall:
    """Wrap a C++ string literal in ``std::string(...)`` preserving embedded NULs."""
    if lit.has_embedded_nul():
        return CppFunctionCall(
            name="std::string",
            args=[lit, CppLiteral(value=str(lit.byte_length()))],
            is_intrinsic=True,
        )
    return CppFunctionCall(name="std::string", args=[lit])


def constant_fold_string_concat(
    left: CppExpression, right: CppExpression, op: str
) -> Optional[CppExpression]:
    """Fold two consecutive string literals into one or wrap literals for C++ ``+``."""
    if op != "//":
        return None

    l_lit = as_string_literal(left)
    r_lit = as_string_literal(right)

    if l_lit is not None and r_lit is not None:
        l_val = l_lit.interior()
        r_val = r_lit.interior()
        folded = CppStringLiteral(value=f'"{l_val}{r_val}"')
        if folded.byte_length() == l_lit.byte_length() + r_lit.byte_length():
            if folded.has_embedded_nul():
                return _wrap_string_literal_for_concat(folded)
            return folded

    wrapped_left: CppExpression = left
    wrapped_right: CppExpression = right
    if l_lit is not None:
        wrapped_left = _wrap_string_literal_for_concat(l_lit)
    if r_lit is not None:
        wrapped_right = _wrap_string_literal_for_concat(r_lit)

    if wrapped_left is not left or wrapped_right is not right:
        return CppBinaryOp(left=wrapped_left, op=" + ", right=wrapped_right)

    return None


def remove_cpp_var_decls(
    body: List[CppStatement], remove_names: Set[str]
) -> List[CppStatement]:
    """Remove ``CppVarDecl`` nodes whose lowercased name is in ``remove_names``."""
    return [
        s for s in body
        if not (isinstance(s, CppVarDecl) and s.name.lower() in remove_names)
    ]


def find_var_decl_insert_pos(body: List[CppStatement]) -> int:
    """Find insertion position after the last ``CppVarDecl`` in the initial block."""
    pos = 0
    for i, s in enumerate(body):
        if isinstance(s, CppVarDecl):
            pos = i + 1
        else:
            break
    return pos


def dedup_stmt_by_text(
    stmts: List[CppStatement], match_text: str
) -> bool:
    """True if any statement declares a variable named ``match_text``."""
    return any(isinstance(s, CppVarDecl) and s.name == match_text
               for s in stmts)


_ASSIGN_OP = " = "
_LOC_RUNTIME_NAMES = (_runtime_name("LOC"),)
_MALLOC_RUNTIME_NAMES = (_runtime_name("MALLOC"),)


def match_loc_assignment(expr: CppExpression) -> Optional[Tuple[str, str]]:
    """Match ``name = f2c::loc(var)`` in a structured CppIR expression."""
    if not isinstance(expr, CppBinaryOp) or expr.op != _ASSIGN_OP:
        return None
    rhs = expr.right
    if (isinstance(expr.left, CppVariableRef)
            and isinstance(rhs, CppFunctionCall)
            and rhs.name in _LOC_RUNTIME_NAMES
            and len(rhs.args) == 1
            and isinstance(rhs.args[0], CppVariableRef)):
        t = rhs.args[0]
        return (expr.left.name.lower(), t.name.lower())
    return None


def match_malloc_call(expr: CppExpression, ptr_name: str) -> bool:
    """Check if *expr* is ``ptr_name = f2c::malloc(...)`` (or an alias)."""
    if not isinstance(expr, CppBinaryOp) or expr.op != _ASSIGN_OP:
        return False
    rhs = expr.right
    return (isinstance(expr.left, CppVariableRef)
            and expr.left.name.lower() == ptr_name.lower()
            and isinstance(rhs, CppFunctionCall)
            and rhs.name in _MALLOC_RUNTIME_NAMES)


def match_any_assignment(
    expr: CppExpression, target_names: set
) -> Optional[Tuple[str, Optional[CppExpression]]]:
    """Match ``name = <expr>`` where ``name`` is in ``target_names``."""
    if not isinstance(expr, CppBinaryOp) or expr.op != _ASSIGN_OP:
        return None
    if isinstance(expr.left, CppVariableRef) and expr.left.name.lower() in target_names:
        return (expr.left.name.lower(), expr.right)
    return None


def _iter_subexprs(expr: CppExpression) -> Iterator[CppExpression]:
    """Yield *expr* and every descendant ``CppExpression`` node (pre-order)."""
    if expr is None:
        return
    yield expr
    for child in _expr_children(expr):
        yield from _iter_subexprs(child)


def _expr_children(expr: CppExpression) -> List[CppExpression]:
    """Return immediate child ``CppExpression`` nodes of *expr*."""
    if isinstance(expr, CppBinaryOp):
        return [c for c in (expr.left, expr.right) if c is not None]
    if isinstance(expr, CppUnaryOp):
        return [expr.operand] if expr.operand is not None else []
    if isinstance(expr, (CppReinterpretCast, CppStaticCast, CppConstCast, CppDataRef,
                         CppAddrOf, CppDeref)):
        return [expr.inner] if expr.inner is not None else []
    if isinstance(expr, CppSubscript):
        return [c for c in (expr.target, expr.index) if c is not None]
    if isinstance(expr, CppIndirectCall):
        return ([expr.callee] if expr.callee is not None else []) + list(expr.args)
    if isinstance(expr, CppFunctionCall):
        return list(expr.args)
    if isinstance(expr, (CppArrayRef, CppFortranArrayRef)):
        return list(expr.indices)
    if isinstance(expr, CppMemberAccess):
        return [expr.target] if expr.target is not None else []
    if isinstance(expr, CppPtrAdd):
        return [expr.base] if expr.base is not None else []
    if isinstance(expr, CppTemplateInstantiation):
        return list(expr.ctor_args)
    return []


def match_reinterpret_to_data(expr: CppExpression) -> Optional[str]:
    """Match ``reinterpret_cast<char*>(var.data())`` anywhere in *expr*."""
    for e in _iter_subexprs(expr):
        if (isinstance(e, CppReinterpretCast)
                and e.target_type == "char*"
                and isinstance(e.inner, CppDataRef)
                and isinstance(e.inner.inner, CppVariableRef)):
            return e.inner.inner.name.lower()
    return None


def match_equiv_assignment(expr: CppExpression, equiv_name: str) -> bool:
    """Match ``equiv_name(args) = <expr>`` as a structured expression."""
    if not isinstance(expr, CppBinaryOp) or expr.op != _ASSIGN_OP:
        return False
    lhs = expr.left
    if isinstance(lhs, (CppArrayRef, CppFortranArrayRef)):
        return lhs.name.lower() == equiv_name.lower()
    if isinstance(lhs, CppFunctionCall):
        return lhs.name.lower() == equiv_name.lower()
    return False


def dedup_cpp_var_decls(
    body: List[CppStatement],
    _seen: Optional[Set[str]] = None,
) -> List[CppStatement]:
    """Remove duplicate ``CppVarDecl`` nodes (same name, keep first)."""
    if _seen is None:
        _seen = set()
    result: List[CppStatement] = []
    for s in body:
        if isinstance(s, CppPreprocessorChoice):
            branch_seen = []
            for arm in s.arms:
                seen_in_arm = set(_seen)
                arm.body = dedup_cpp_var_decls(arm.body, seen_in_arm)
                branch_seen.append(seen_in_arm)
            if branch_seen:
                _seen.update(set.intersection(*branch_seen))
            result.append(s)
            continue
        if (isinstance(s, CppVarDecl) and s.name.lower() in _seen
                and not getattr(s, 'is_shadow', False)):
            continue
        if isinstance(s, CppVarDecl) and not getattr(s, 'is_shadow', False):
            _seen.add(s.name.lower())
        else:
            for _attr in cpp_stmt_body_attrs(s):
                _children = getattr(s, _attr, None) or []
                _sub = set(_seen) if isinstance(s, CppCompound) else _seen
                setattr(s, _attr, dedup_cpp_var_decls(_children, _sub))
        result.append(s)
    return result


def apply_data_inits(
    body: List[CppStatement],
    local_data_inits: Dict[str, str],
    is_commontype_fn: Optional[Callable[[CppType], bool]] = None,
    static_data_inited: Optional[set] = None,
) -> List[CppStatement]:
    """Apply DATA initializer values to local variable declarations."""
    if is_commontype_fn is None:
        def is_commontype_fn(_: Any) -> bool:
            return False
    if not local_data_inits:
        return body
    if static_data_inited is None:
        static_data_inited = set()

    new_body: List[CppStatement] = []
    written: Set[str] = set()
    for s in body:
        if isinstance(s, CppVarDecl) and s.name.lower() in local_data_inits:
            new_body.extend(_apply_data_init_to_decl(
                s, local_data_inits[s.name.lower()], is_commontype_fn,
                static_data_inited))
        elif isinstance(s, CppExprStmt):
            eo = s.expr_obj
            if (isinstance(eo, CppBinaryOp) and eo.op == _ASSIGN_OP
                    and isinstance(eo.left, CppVariableRef)
                    and eo.left.name.lower() in local_data_inits):
                vn = eo.left.name.lower()
                dv = local_data_inits[vn]
                if (isinstance(eo.right, CppLiteral)
                        and eo.right.value.strip() == dv
                        and vn not in written
                        and '(' not in dv.lstrip()):
                    continue
                written.add(vn)
            else:
                if (isinstance(eo, CppBinaryOp) and eo.op == _ASSIGN_OP
                        and isinstance(eo.left, CppFunctionCall)):
                    _aname = eo.left.name.lower()
                    if _aname in local_data_inits:
                        written.add(_aname)
                else:
                    written.update(local_data_inits.keys())
            new_body.append(s)
        elif isinstance(s, CppWriteStmt):
            if s.internal_file:
                written.add(s.internal_file.split("(")[0].strip().lower())
            new_body.append(s)
        elif isinstance(s, CppVarDecl):
            new_body.append(s)
        else:
            written.update(local_data_inits.keys())
            new_body.append(s)
    return new_body


def _apply_data_init_to_decl(
    s: CppVarDecl,
    dv: str,
    is_commontype_fn: Callable[[CppType], bool],
    static_data_inited: Optional[set] = None,
) -> list:
    """Apply one DATA init value to a declaration (decl + optional assign)."""
    if is_commontype_fn(s.type) or isinstance(s.type, CppArrayType):
        if '(' in dv.lstrip():
            return [s]
        return [s, CppExprStmt(expr_obj=CppBinaryOp(
            left=CppVariableRef(name=s.name), op=" = ",
            right=CppLiteral(value=dv)))]
    if isinstance(s.type, CppReferenceType):
        if static_data_inited and s.name.lower() in static_data_inited:
            return [s]
        if '(' in dv.lstrip():
            return [s]
        return [s, CppExprStmt(expr_obj=CppBinaryOp(
            left=CppVariableRef(name=s.name), op=_ASSIGN_OP,
            right=CppLiteral(value=dv)))]
    s.is_static = True
    s.init_expr = CppLiteral(value=dv)
    return [s]


def insert_assign_tracking_var(
    body: List[CppStatement], var_name: str, is_static: bool = False
) -> List[CppStatement]:
    """Insert an ASSIGN tracking variable declaration if not already present."""
    safe = f"_f2c_assign_{var_name}"
    for s in body:
        if isinstance(s, CppVarDecl) and s.name == safe:
            return body
    body.insert(0, CppVarDecl(
        name=safe,
        type=CppFundamentalType(F2C_INTEGER_CTOR, 4),
        is_static=is_static,
        init="{0}",
    ))
    return body


def _has_goto_or_label(stmts: List[CppStatement]) -> bool:
    """True if the statement list (recursively) contains any goto/label."""
    for s in stmts:
        if isinstance(s, (CppGoto, CppLabel)):
            return True
        for _attr in cpp_stmt_body_attrs(s):
            _children = getattr(s, _attr, None)
            if _children and _has_goto_or_label(_children):
                return True
    return False
