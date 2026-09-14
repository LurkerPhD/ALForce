"""Shared constant-expression evaluator for kind/length type parameters.

KIND and CHARACTER-length type parameters (``REAL(DOUBLE)``, ``CHARACTER(N)``)
can reference named constants, including USE-imported ones.  Evaluating a
constant HIR expression to its integer value is needed by BOTH analysis
passes (``KindResolutionPass``, ``CharLenResolutionPass``) and lowering
(``_intrinsic_kind_arg``).  Passes must not be imported by lowering, so the
evaluator lives here — a single authority, imported by every consumer, never
re-implemented per layer (AGENTS Rule #8).
"""

from __future__ import annotations
from typing import Optional

from src.hir.nodes import (
    HirLiteral, HirVariable, HirUnaryOp, HirBinaryOp, HirExpr,
)
from src.symbol_table import ScopedSymbolTable


def eval_kind_constant(expr: Optional[HirExpr],
                       gs: ScopedSymbolTable,
                       seen: Optional[set] = None) -> Optional[int]:
    """Evaluate a constant integer expression to a kind value.

    Resolves the named-constant forms a kind type parameter can take: a
    literal (``DOUBLE = 8``), a simple integer expression, or a reference to
    another named constant.  Returns ``None`` when the expression is not
    statically resolvable to an integer (callers then leave the declaration
    untouched rather than silently picking a wrong kind).
    """
    if seen is None:
        seen = set()
    if expr is None:
        return None
    if isinstance(expr, HirLiteral):
        if str(expr.lit_type).upper() in ("INTEGER", "REAL", "DOUBLE"):
            try:
                return int(expr.value)
            except (ValueError, TypeError):
                return None
        return None
    if isinstance(expr, HirUnaryOp):
        v = eval_kind_constant(expr.operand, gs, seen)
        if v is None:
            return None
        return -v if expr.op == "-" else v
    if isinstance(expr, HirBinaryOp):
        left = eval_kind_constant(expr.left, gs, seen)
        right = eval_kind_constant(expr.right, gs, seen)
        if left is None or right is None:
            return None
        if expr.op == "+":
            return left + right
        if expr.op == "-":
            return left - right
        if expr.op == "*":
            return left * right
        if expr.op == "/":
            return left // right if right != 0 else None
        return None
    if isinstance(expr, HirVariable):
        name = expr.name.lower()
        if name in seen:
            return None  # circular reference
        seen.add(name)
        sym = gs.lookup_global(name)
        if sym is None:
            # ISO_FORTRAN_ENV kind parameters (REAL32, INT64, ...) are
            # intrinsic-module entities, not symbols: their numeric value
            # comes from the intrinsic tables.
            from src.intrinsics import intrinsic_module_kind
            return intrinsic_module_kind(name)
        if not sym.is_parameter:
            # A KIND type parameter (and a CHARACTER length type parameter)
            # must be a named constant.  A non-PARAMETER symbol whose
            # ``init_value`` is a variable initializer (e.g. ``INTEGER ::
            # N = 0``) is NOT a constant expression — resolving it here would
            # fold ``CHARACTER(N)`` / ``KIND(N)`` to the initializer value
            # and silently pick a wrong width.  Only PARAMETER symbols carry
            # a constant value (SCONTR's LSETLN vs PENTIUM_II_KIND's BYTE).
            return None
        return eval_kind_constant(sym.init_value if sym else None, gs, seen)
    return None
