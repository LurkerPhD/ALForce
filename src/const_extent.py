"""Constant-extent folding — pure arithmetic on an expression STRING.

A bound that reaches the mapper as text ("6 * 8", "(n)-(1)+1") is a
compile-time constant precisely when it names nothing.  Folding it is
arithmetic alone: no Fortran keyword, no HIR node, no symbol table.  It lives
in this module — below both ``hir`` and ``cpp_ir`` — so every consumer (the
array-layout mapper in ``hir.dim_expr`` and the derived-type member mapper in
``type_mapping``) reads ONE implementation, and the CppIR layer never has to
reach into the Fortran layer for it (AGENTS.md layer architecture: ``cpp_ir``
must not import ``hir``).
"""

from __future__ import annotations
import ast
import re
from typing import Any, Optional


def fold_const_extent(s: str) -> str:
    """Fold a constant integer extent expression to its value.

    An upper bound spelled as an expression reaches here as a string —
    ``B(6,6*8,4)`` renders ``"6 * 8"``, which MYSTRAN's MITC_ADD_TO_B
    declares verbatim.  That is a compile-time constant precisely when it
    names nothing, and while it stays a string every consumer is told the
    shape is a RUNTIME fact: the dummy binds as the runtime-extent
    ``f2c::arr`` instead of the folding ``farrs_view``, and each element
    access recomputes the whole index in a per-dimension loop.

    Measured: ``tests/perf/perf_elem_dummy_update.f`` 6.70x, and on the
    corpus routine itself 83 instructions against gfortran's 22 — gfortran
    hoists the index and vectorizes, g++ does neither.

    Only ``+ - *`` over integer literals and parentheses is folded.  ``/``
    and ``**`` are left alone deliberately: Fortran truncates integer
    division toward zero where Python floors it, and ``**`` can be spelled
    with the same characters as multiplication — folding either would invent
    a divergence rather than remove one.
    """
    if not isinstance(s, str):
        return s
    t = s.strip()
    if not t or '**' in t or not re.fullmatch(r'[0-9+\-*() ]+', t):
        return s
    v = _eval_int_const(t)
    return str(v) if v is not None else s


def nonneg_extent(s: str) -> str:
    """Fold *s*, then apply the dimension-extent floor of zero.

    Fortran 5.3.8.3: when a dimension's upper bound is less than its lower
    bound the range is empty, "the extent in that dimension is zero, and the
    array is of zero size" — never a negative count.  ``INTEGER, PARAMETER
    :: a(-1)`` has the dimension ``1:-1`` and is a ZERO-SIZED constant array,
    but the raw difference ``-1-1+1`` reached the declaration as
    ``static f2c_i4 a[-1] = 1;``, which no C++ compiler accepts
    (gap_dg_shape_11).

    Only a value that FOLDS counts: a symbolic extent is a runtime fact this
    layer cannot clamp.
    """
    folded = fold_const_extent(s)
    try:
        return "0" if int(folded) < 0 else folded
    except ValueError:
        return folded


def _eval_int_const(t: str) -> Optional[int]:
    """Evaluate ``+ - *`` over integer literals, or None.

    Deliberately not ``eval``/``ast.literal_eval``: the string is already
    restricted to that character set, and walking the three operators that
    set allows is both narrower than either and immune to whatever the
    expression could otherwise mean.  ``ast.literal_eval`` would also reject
    ``6*8``, which is the case this exists for.
    """
    try:
        node = ast.parse(t, mode='eval').body
    except SyntaxError:
        return None

    def ev(n: Any) -> Optional[int]:
        if isinstance(n, ast.Constant):
            return n.value if isinstance(n.value, int) \
                and not isinstance(n.value, bool) else None
        if isinstance(n, ast.BinOp):
            a, b = ev(n.left), ev(n.right)
            if a is None or b is None:
                return None
            if isinstance(n.op, ast.Add):
                return a + b
            if isinstance(n.op, ast.Sub):
                return a - b
            if isinstance(n.op, ast.Mult):
                return a * b
            return None
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.UAdd, ast.USub)):
            v = ev(n.operand)
            if v is None:
                return None
            return v if isinstance(n.op, ast.UAdd) else -v
        return None

    return ev(node)
