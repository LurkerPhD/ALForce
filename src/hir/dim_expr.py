"""Dimension-bound expression → C++ string (single shared implementation).

A dimension bound is a full Fortran expression (F2018 8.5.8.2) but, unlike
statement expressions, it never passes through ``ExprTypeResolutionPass`` or
the full lowering pipeline: bounds are constant/symbolic expressions over
integer literals, variables (resolved to their C++ ``cpp_name``) and
intrinsic calls (``MAX``/``MIN``/``SIZE``/...).  This module renders exactly
that subset — the same ``FORTRAN_INTRINSIC_TO_C`` table statement expressions
use, so a bound renders like the same expression in a DO-loop bound.

Every ``HirDim``→``CppArrayType`` converter (DeclResolutionPass,
ParamTypeResolutionPass, declaration/slice lowerers) imports this single
implementation instead of re-deriving the mapping — one authority, no
per-consumer string re-writing.
"""

from __future__ import annotations
from typing import Callable, Optional


def cpp_name_of(gs, name: str) -> str:
    """Resolve a Fortran variable name to its C++ ``cpp_name``.

    ``gs`` is the scoped symbol table (``ctx.global_symbols``); the lookup
    follows the caller's current-unit scope.  Unknown names return the raw
    name unchanged — the same fallback the symbolic-string bound path uses.
    """
    sym = gs.get(name) if gs is not None else None
    return sym.cpp_name if (sym and sym.cpp_name) else name


def dim_bound_to_str(expr, resolve_name: Callable[[str], Optional[str]]) -> Optional[str]:
    """Convert a parsed dimension-bound ``HirExpr`` to a C++ expression string.

    ``resolve_name(name)`` maps a Fortran variable name to its C++ identifier
    (``global_symbols`` ``cpp_name`` lookup at the call site); it may return
    ``None`` or the raw name for unknown symbols.  Returns ``None`` when the
    expression is outside the supported constant/symbolic subset.
    """
    from src.hir.nodes import (
        HirLiteral, HirVariable, HirBinaryOp, HirUnaryOp, HirFunctionCall,
    )
    from src.intrinsics import runtime_name

    if expr is None:
        return None
    if isinstance(expr, HirLiteral):
        return _lit_to_str(expr)
    if isinstance(expr, HirVariable):
        name = (expr.name or "").lower()
        return resolve_name(name) or name
    if isinstance(expr, HirBinaryOp):
        left = dim_bound_to_str(expr.left, resolve_name)
        right = dim_bound_to_str(expr.right, resolve_name)
        if left is None or right is None:
            return None
        if expr.op == "**":
            return f"{runtime_name('POW')}({left}, {right})"
        # No outer parens: precedence is C++-identical for the integer
        # arithmetic subset, and every caller wraps the whole bound in
        # parens when it participates in an extent formula.
        return f"{left} {expr.op} {right}"
    if isinstance(expr, HirUnaryOp):
        operand = dim_bound_to_str(expr.operand, resolve_name)
        if operand is None:
            return None
        return f"-{operand}" if expr.op == "-" else f"+{operand}"
    if isinstance(expr, HirFunctionCall):
        c_name = runtime_name(expr.name or "")
        if c_name == (expr.name or ""):
            # Unknown name — not a table intrinsic; the bound subset has no
            # user-function mapping here.
            return None
        args = []
        for a in expr.args:
            inner = getattr(a, "expr", a)
            s = dim_bound_to_str(inner, resolve_name)
            if s is None:
                return None
            args.append(s)
        return f"{c_name}({', '.join(args)})"
    return None


def _lit_to_str(expr) -> Optional[str]:
    """Render an integer/real literal; kind suffixes are stripped (the bound
    is a count/limit, not a typed value — same narrowing the DO-loop path
    applies to plain integer bounds)."""
    lit_type = (expr.lit_type or "").upper()
    if lit_type in ("INTEGER", "REAL", "DOUBLE"):
        v = str(expr.value)
        if "_" in v:
            v = v.split("_", 1)[0]
        if lit_type != "INTEGER" and "." not in v and "e" not in v.lower():
            v += ".0"
        return v
    return None
