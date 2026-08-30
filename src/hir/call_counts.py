"""
Max call-site ABI argument slots per callee — single shared traversal.

Both CallArgCountPass (pads callee signatures via ``ctx.call_arg_counts``)
and ForwardDeclPass (fallback declarations for undefined callees) need the
same fact: for each callee, the maximum number of ABI argument slots any
call site emits — visible actuals PLUS hidden CHARACTER length slots.

The hidden slots are read from ``HirCallArg.arg_abi`` / ``HirCallArg.char_len``,
which CallABIClassifierPass writes onto the HIR (the single authority for how
a call site passes each argument); counting must NOT re-derive that
classification from the symbol table.  ``gs`` (optional) filters
array-element references modeled as HirFunctionCall — a call-looking node
whose name is an array, not a procedure (same disambiguation as
``hir_utils.collect_func_calls``).

The unit bodies walked include CONTAINS internal subprograms recursively:
an internal subroutine is lowered to a C++ lambda, so its CALL sites still
emit ABI args for the host unit's callees and must be counted.
"""

from __future__ import annotations
from typing import Dict, Optional

from src.hir.nodes import HirCall, HirFunctionCall


def _scan(n, result: Dict[str, int], gs=None) -> None:
    if isinstance(n, (HirCall, HirFunctionCall)):
        nm = n.name.lower()
        if isinstance(n, HirFunctionCall) and gs is not None:
            _sym = gs.get(nm)
            if _sym is not None and _sym.is_array:
                return  # array element disguised as a call
        cnt = len(n.args) + sum(
            1 for a in n.args
            if getattr(a, 'arg_abi', '') in ("char_star", "char_star_null")
            or (getattr(a, 'arg_abi', '') == "array"
                and getattr(a, 'char_len', 0) > 0))
        if nm not in result or cnt > result[nm]:
            result[nm] = cnt
    if hasattr(n, 'args'):
        for a in n.args:
            _scan(a.expr if hasattr(a, 'expr') else a, result, gs)
    # Statement bodies (IF/DO/SELECT CASE branches, CONTAINS lambdas)
    for attr in ('body', 'then_body', 'else_body', 'else_if_blocks'):
        _lst = getattr(n, attr, None)
        if isinstance(_lst, list):
            for s in _lst:
                _scan(s, result, gs)
    # SELECT CASE: case branches + default branch
    for attr in ('cases', 'default_body'):
        _lst = getattr(n, attr, None)
        if isinstance(_lst, list):
            for s in _lst:
                _scan(s, result, gs)
    # Expression children (HirBinaryOp.left/right, HirUnaryOp.operand,
    # subscripts, substring bounds, member target, ASSIGN target/value) — a
    # call nested inside an expression must be visited too, so the count
    # reserves its hidden CHARACTER length slots.
    for attr in ('target', 'value', 'start', 'end', 'left', 'right',
                 'operand', 'step', 'base'):
        _expr = getattr(n, attr, None)
        if _expr is not None:
            _scan(_expr, result, gs)
    for attr in ('indices', 'elements'):
        _lst = getattr(n, attr, None)
        if isinstance(_lst, list):
            for s in _lst:
                _scan(s, result, gs)


def _unit_bodies(hu):
    """Statement bodies of a unit, including CONTAINS internal subprograms."""
    bodies = [hu.body]
    for child in getattr(hu, 'contains', []) or []:
        bodies.extend(_unit_bodies(child))
    return bodies


def max_call_arg_counts(h_units, gs=None) -> Dict[str, int]:
    """Max ABI arg slots (visible actuals + hidden CHARACTER lengths) per
    callee name (lowercased), across every call site in *h_units*."""
    result: Dict[str, int] = {}
    for hu in h_units:
        for body in _unit_bodies(hu):
            for s in body:
                _scan(s, result, gs)
    return result
