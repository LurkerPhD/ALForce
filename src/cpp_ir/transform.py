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
from typing import List, Optional

from src.cpp_ir.expressions import (
    CppExpression, CppStringLiteral, CppBinaryOp, CppFunctionCall,
)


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
