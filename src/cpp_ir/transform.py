"""
CppIR-level transformations (pure functions, no pass dependencies).

ALL CppIR tree rewrites, constant folding, alias dedup, and
pattern-matched optimizations live here — NOT in passes/ or lowering/.

Rationale:
  - passes/ may read ctx fields and schedule transforms, but must not
    construct CppIR nodes or regex-match rendered text.
  - lowering/ translates Fortran constructs to CppIR one node at a time
    and must not do cross-node optimization.

Every function in this module is a pure function: given a CppIR tree,
return a transformed CppIR tree.  No mutable state, no pass context.
"""

from __future__ import annotations
from typing import List, Optional, Set, Tuple

from src.cpp_ir.expressions import (
    CppExpression, CppStringLiteral, CppBinaryOp, CppFunctionCall,
)
from src.cpp_ir.nodes import (CppStatement, CppVarDecl, CppExprStmt,
                               CppFor, CppWhile, CppIf, CppCompound)
from src.cpp_ir.cpp_types import CppFundamentalType, CppArrayType, CppReferenceType
from src.cpp_ir.expressions import (
    CppBinaryOp, CppVariableRef, CppLiteral, CppDataRef,
    CppReinterpretCast, CppArrayRef, CppFortranArrayRef,
    CppUnaryOp, CppStaticCast, CppDeref, CppAddrOf,
    CppMemberAccess, CppTemplateInstantiation, CppPtrAdd,
)
from src.intrinsics import runtime_name as _runtime_name


def constant_fold_string_concat(
    left: CppExpression, right: CppExpression, op: str
) -> Optional[CppBinaryOp]:
    """Fold two consecutive string literals into one at compile time.

    ``"Open" // "AI"`` → ``CppStringLiteral("OpenAI")``.
    Avoids invalid C++ ``const char* + const char*``.

    When folding is not possible (not both literals), wraps string
    literals in ``std::string(...)`` so mixed-type concatenation
    (e.g. ``const char* + fstring<N>``) resolves via overloads.

    Returns ``None`` if the operation is not string concatenation,
    allowing the caller to fall through to normal binary op lowering.
    """
    if op != "//":
        return None

    if isinstance(left, CppStringLiteral) and isinstance(right, CppStringLiteral):
        l_val = left.value.strip('"')
        r_val = right.value.strip('"')
        return CppStringLiteral(value=f'"{l_val}{r_val}"')

    wrapped_left: CppExpression = left
    wrapped_right: CppExpression = right
    if isinstance(left, CppStringLiteral):
        wrapped_left = CppFunctionCall(name="std::string", args=[left])
    if isinstance(right, CppStringLiteral):
        wrapped_right = CppFunctionCall(name="std::string", args=[right])

    if wrapped_left is not left or wrapped_right is not right:
        return CppBinaryOp(left=wrapped_left, op=" + ", right=wrapped_right)

    return None


def remove_cpp_var_decls(
    body: List[CppStatement], remove_names: Set[str]
) -> List[CppStatement]:
    """Remove ``CppVarDecl`` nodes whose lowercased name is in ``remove_names``.

    Used by EQUIVALENCE lowering: aliased variables get reference aliases
    instead of their own storage, so their declarations must be removed.
    """
    return [
        s for s in body
        if not (isinstance(s, CppVarDecl) and s.name.lower() in remove_names)
    ]


def find_var_decl_insert_pos(body: List[CppStatement]) -> int:
    """Find insertion position after the last ``CppVarDecl`` in the initial block.

    Stops at the first non-declaration statement to avoid being pushed
    past executable statements by later declarations (e.g. DO loop vars).
    Returns index in ``[0, len(body)]``.
    """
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
    """True if any statement declares a variable named ``match_text``.

    Structured replacement for the old repr-substring check (audit
    finding 21): ``str(s)`` is a dataclass repr, and a substring match
    could misfire (the name appearing inside some other field's value).
    All callers pass a buffer/variable name and mean 'a declaration with
    this exact name already exists'.
    """
    return any(isinstance(s, CppVarDecl) and s.name == match_text
               for s in stmts)


# ── Cray pointer structured pattern matchers ──────────────────────
#
# These inspect CppIR expression trees directly.  The old text-regex
# matchers were removed: regex-on-render is forbidden (铁律 6) — a
# structured check is equivalent for the simple cases the fixup supports
# and cannot silently mis-parse a rendered string.

_ASSIGN_OP = " = "

# Runtime names come from the single authoritative intrinsic table
# (src/intrinsics.py) — never hardcode "f2c::..." strings here (铁律 2).
_LOC_RUNTIME_NAMES = (_runtime_name("LOC"),)
_MALLOC_RUNTIME_NAMES = (_runtime_name("MALLOC"),)


def match_loc_assignment(expr: CppExpression):
    """Match ``name = f2c::loc(var)`` in a structured CppIR expression.

    Returns ``(lhs_name, rhs_name)`` or ``None``.
    """
    if not isinstance(expr, CppBinaryOp) or expr.op != _ASSIGN_OP:
        return None
    rhs = expr.right
    if (isinstance(expr.left, CppVariableRef)
            and isinstance(rhs, CppFunctionCall)
            and rhs.name in _LOC_RUNTIME_NAMES
            and len(rhs.args) == 1
            and isinstance(rhs.args[0], CppVariableRef)):
        return (expr.left.name.lower(), rhs.args[0].name.lower())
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


def match_any_assignment(expr: CppExpression, target_names: set):
    """Match ``name = <expr>`` where ``name`` is in ``target_names``.

    Returns ``(matched_name, rhs_expr)`` or ``None``.
    """
    if not isinstance(expr, CppBinaryOp) or expr.op != _ASSIGN_OP:
        return None
    if isinstance(expr.left, CppVariableRef) and expr.left.name.lower() in target_names:
        return (expr.left.name.lower(), expr.right)
    return None


def _iter_subexprs(expr: CppExpression):
    """Yield *expr* and every descendant ``CppExpression`` node (pre-order)."""
    if expr is None:
        return
    yield expr
    for child in _expr_children(expr):
        yield from _iter_subexprs(child)


def _expr_children(expr: CppExpression) -> list:
    """Return the immediate child ``CppExpression`` nodes of *expr*."""
    if isinstance(expr, CppBinaryOp):
        return [expr.left, expr.right]
    if isinstance(expr, CppUnaryOp):
        return [expr.operand]
    if isinstance(expr, (CppReinterpretCast, CppStaticCast, CppDataRef,
                         CppAddrOf, CppDeref)):
        return [expr.inner]
    if isinstance(expr, CppFunctionCall):
        return list(expr.args)
    if isinstance(expr, (CppArrayRef, CppFortranArrayRef)):
        return list(expr.indices)
    if isinstance(expr, CppMemberAccess):
        return [expr.target]
    if isinstance(expr, CppPtrAdd):
        return [expr.base]
    if isinstance(expr, CppTemplateInstantiation):
        return list(expr.ctor_args)
    return []


def match_reinterpret_to_data(expr: CppExpression):
    """Match ``reinterpret_cast<char*>(var.data())`` anywhere in *expr*.

    The target cast may be nested inside a dereference or a larger
    expression (e.g. ``*reinterpret_cast<T*>(reinterpret_cast<char*>(v.data()) + 0)``),
    so this searches the whole tree rather than only the top-level node —
    matching the previous ``re.search`` semantics on rendered text.

    Returns the variable name or ``None``.
    """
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


# ── DATA initialization rewrite ────────────────────────────────

from typing import Dict


def dedup_cpp_var_decls(body: List[CppStatement],
                        _seen: Optional[Set[str]] = None) -> List[CppStatement]:
    """Remove duplicate ``CppVarDecl`` nodes (same name, keep first).

    Recursively traverses into ``CppFor.body``, ``CppWhile.body``,
    ``CppIf.then_body``/``else_body``, and ``CppCompound.stmts``
    so that DO loop variable declarations nested inside loop bodies
    are removed when an outer declaration already exists (Fortran
    has no block scoping — all variables are function-scoped).
    """
    if _seen is None:
        _seen = set()
    result = []
    for s in body:
        if isinstance(s, CppVarDecl) and s.name.lower() in _seen:
            continue
        if isinstance(s, CppVarDecl):
            _seen.add(s.name.lower())
        elif isinstance(s, CppFor):
            s.body = dedup_cpp_var_decls(s.body, _seen)
        elif isinstance(s, CppWhile):
            s.body = dedup_cpp_var_decls(s.body, _seen)
        elif isinstance(s, CppIf):
            s.then_body = dedup_cpp_var_decls(s.then_body, _seen)
            s.else_body = dedup_cpp_var_decls(s.else_body, _seen)
        elif isinstance(s, CppCompound):
            s.stmts = dedup_cpp_var_decls(s.stmts, set(_seen))
        result.append(s)
    return result


def apply_data_inits(
    body: List[CppStatement],
    local_data_inits: Dict[str, str],
    is_commontype_fn=None,
) -> List[CppStatement]:
    """Apply DATA initializer values to local variable declarations.

    For each ``CppVarDecl`` whose lowercased name matches a DATA init key:
    - If the variable is a COMMON member (checked by ``is_commontype_fn``):
      emit a separate assignment **after** the declaration.
    - Otherwise: set the declaration's ``init_expr`` to the DATA literal
      and mark it ``is_static=True``.

    Also deduplicates simple ``name = literal;`` statements that are already
    covered by DATA initialization.

    ``is_commontype_fn`` is a callable ``(cpp_type) -> bool`` that returns
    True if the type is a COMMON reference type.  Defaults to always False.
    """
    if is_commontype_fn is None:
        is_commontype_fn = lambda _: False
    if not local_data_inits:
        return body

    new_body: List[CppStatement] = []
    for s in body:
        if isinstance(s, CppVarDecl) and s.name.lower() in local_data_inits:
            vn = s.name.lower()
            dv = local_data_inits[vn]
            if is_commontype_fn(s.type) or isinstance(s.type, CppArrayType):
                new_body.append(s)
                # For array types with function-call DATA inits (e.g. f2c::hollerith),
                # don't create a new assignment here — the original _lower_hir_data
                # assignment will be kept (see elif branch below).  For CppLiteral
                # inits (e.g. numeric literals), create a new assignment.
                if '(' in dv.lstrip():
                    pass  # keep original body assignment
                else:
                    new_body.append(CppExprStmt(expr_obj=CppBinaryOp(
                        left=CppVariableRef(name=s.name),
                        op=" = ",
                        right=CppLiteral(value=dv))))
            elif isinstance(s.type, CppReferenceType):
                # EQUIVALENCE alias (reference) — the declaration binds the
                # alias to shared storage; DATA initialization must write
                # through the alias into that storage.  Replacing the alias
                # init would bind a reference to an rvalue (ill-formed).
                new_body.append(s)
                if '(' in dv.lstrip():
                    pass  # keep original body assignment (function-call DATA init)
                else:
                    new_body.append(CppExprStmt(expr_obj=CppBinaryOp(
                        left=CppVariableRef(name=s.name),
                        op=_ASSIGN_OP,
                        right=CppLiteral(value=dv))))
            else:
                s.is_static = True
                s.init_expr = CppLiteral(value=dv)
                new_body.append(s)
        elif isinstance(s, CppExprStmt):
            # Dedup ``name = literal;`` statements already covered by DATA init.
            eo = s.expr_obj
            if (isinstance(eo, CppBinaryOp) and eo.op == _ASSIGN_OP
                    and isinstance(eo.left, CppVariableRef)
                    and eo.left.name.lower() in local_data_inits
                    and isinstance(eo.right, CppLiteral)):
                vn = eo.left.name.lower()
                dv = local_data_inits[vn]
                if eo.right.value.strip() == dv:
                    # For function-call DATA inits (e.g. f2c::hollerith), keep the
                    # body assignment.  The declaration may have been hoisted to
                    # file scope, making the init unavailable as a static initializer.
                    if '(' in dv.lstrip():
                        pass  # keep body assignment
                    else:
                        continue  # skip — already covered by DATA init
            new_body.append(s)
        else:
            new_body.append(s)
    return new_body


def insert_assign_tracking_var(
    body: List[CppStatement], var_name: str
) -> List[CppStatement]:
    """Insert an ASSIGN tracking variable declaration if not already present."""
    safe = f"_f2c_assign_{var_name}"
    for s in body:
        if isinstance(s, CppVarDecl) and s.name == safe:
            return body  # already present
    body.insert(0, CppVarDecl(
        name=safe,
        type=CppFundamentalType("f2c_integer", 4),
        init="{0}",
    ))
    return body
