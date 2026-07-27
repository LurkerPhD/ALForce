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
from typing import List, Optional, Set

from src.cpp_ir.expressions import (
    CppExpression, CppStringLiteral, CppBinaryOp, CppFunctionCall,
)
from src.cpp_ir.nodes import CppStatement, CppVarDecl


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
    """Check if any statement's rendered text contains ``match_text``.

    Used to prevent duplicate alias declarations when the same
    buffer name would be emitted multiple times.
    """
    return any(match_text in str(s) for s in stmts)


# ── Cray pointer text pattern matchers ──────────────────────────

import re as _re


def match_loc_assignment(rendered: str):
    """Match ``name = f2c::loc(ptr)`` in rendered statement text.

    Returns ``(lhs_name, rhs_name)`` or ``None``.
    """
    m = _re.match(r'(\w+)\s*=\s*f2c::loc\s*\((\w+)\)', rendered)
    if m:
        return (m.group(1).lower(), m.group(2).lower())
    return None


def match_malloc_call(rendered: str, ptr_name: str) -> bool:
    """Check if rendered text starts with a f2c::malloc/f2c::fortran_malloc
    assignment for the given pointer name.
    """
    safe = ptr_name.lower()
    return any(
        rendered.startswith(f"{safe} = f2c::{name}")
        for name in ("fortran_malloc", "fortran_alloc", "malloc")
    )
