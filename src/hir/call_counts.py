"""
Max call-site ABI argument slots per callee — single shared traversal.

CallArgCountPass (pads callee signatures via ``ctx.call_arg_counts``) and
ForwardDeclPass (fallback declarations for undefined callees) need the
same fact: for each callee, the maximum number of ABI argument slots any
call site emits — visible actuals PLUS hidden CHARACTER length slots.
Callee-signature padding additionally needs the two components split:
a call site's surplus slots may be visible actuals (padded as ``void*``)
or hidden CHARACTER lengths (padded as ``f2c_len``) — conflating them
types a length slot as ``void*`` and breaks the C++ build
(gap_misaligned_char_actuals / gap_facsf_char_array_arg).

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
from typing import Any, Dict, Iterable, List, Optional, Tuple

from src.hir.nodes import (HirCall, HirFunctionCall, HirStmt, HirUnit,
                           HIR_EXPR_CHILD_ATTRS, HIR_EXPR_ITEM_ATTRS,
                           CONSTRUCT_BODY_ATTRS)
from src.symbol_table import ScopedSymbolTable


def _scan(n: Any, totals: Dict[str, int], visibles: Dict[str, int],  # Any: HIR node
          hiddens: Dict[str, int],
          gs: Optional[ScopedSymbolTable] = None) -> None:
    if isinstance(n, (HirCall, HirFunctionCall)):
        nm = n.name.lower()
        if isinstance(n, HirFunctionCall) and gs is not None:
            _sym = gs.get(nm)
            if _sym is not None and _sym.is_array:
                return  # array element disguised as a call
        v = len(n.args)
        h = sum(
            1 for a in n.args
            if getattr(a, 'arg_abi', '') in ("char_star", "char_star_null")
            or (getattr(a, 'arg_abi', '') == "array"
                and getattr(a, 'char_len', 0) > 0))
        t = v + h
        if nm not in totals or t > totals[nm]:
            totals[nm] = t
        if nm not in visibles or v > visibles[nm]:
            visibles[nm] = v
        if nm not in hiddens or h > hiddens[nm]:
            hiddens[nm] = h
    if hasattr(n, 'args'):
        for a in n.args:
            _scan(a.expr if hasattr(a, 'expr') else a, totals, visibles,
                  hiddens, gs)
    # Statement bodies, through the shared authority (src/hir/nodes.py).
    # A private list here silently omitted `elsewhere`, so a call in an
    # ELSEWHERE branch contributed no slots to its callee's declared count
    # while the same call one construct away did — and, with the classifier
    # sharing the same gap, the call site emitted no hidden CHARACTER length
    # either (round-21 audit, H-2; reproduced end to end).
    for attr in CONSTRUCT_BODY_ATTRS:
        _lst = getattr(n, attr, None)
        if isinstance(_lst, list):
            for s in _lst:
                _scan(s, totals, visibles, hiddens, gs)
    # Expression children — a call nested inside an expression must be
    # visited too, so the count reserves its hidden CHARACTER length slots.
    # The attribute list is the shared authority (src/hir/nodes.py): it used
    # to be spelled out here and omitted the I/O attributes, so a call in an
    # I/O statement contributed no slots while the same call in an assignment
    # did — the declaration and one of the two call sites then disagreed
    # (round-20 audit, group C finding 2).
    for attr in HIR_EXPR_CHILD_ATTRS:
        _expr = getattr(n, attr, None)
        # An I/O list item may be a plain string and ``rec`` is normally an
        # int: the value's type decides, not the attribute's name.
        if _expr is not None and not isinstance(_expr, (str, int, float)):
            _scan(_expr, totals, visibles, hiddens, gs)
    for attr in HIR_EXPR_ITEM_ATTRS:
        _lst = getattr(n, attr, None)
        if isinstance(_lst, list):
            for s in _lst:
                _scan(s, totals, visibles, hiddens, gs)


def _unit_bodies(hu: HirUnit) -> List[List[HirStmt]]:
    """Statement bodies of a unit, including CONTAINS internal subprograms."""
    bodies = [hu.body]
    for child in getattr(hu, 'contains', []) or []:
        bodies.extend(_unit_bodies(child))
    return bodies


def collect_call_arg_counts(
        h_units: Iterable[HirUnit],
        gs: Optional[ScopedSymbolTable] = None) -> Tuple[Dict[str, int],
                                                        Dict[str, int],
                                                        Dict[str, int]]:
    """Per callee name (lowercased), across every call site in *h_units*:
    ``(max_total_slots, max_visible_slots, max_hidden_char_slots)`` —
    one shared traversal, split so callee-signature padding can type the
    surplus slots correctly (visible → void*, hidden length → f2c_len).

    ``max_total`` is NOT recoverable as ``max_visible + max_hidden``: the
    two maxima may come from different call sites.
    """
    totals: Dict[str, int] = {}
    visibles: Dict[str, int] = {}
    hiddens: Dict[str, int] = {}
    for hu in h_units:
        for body in _unit_bodies(hu):
            for s in body:
                _scan(s, totals, visibles, hiddens, gs)
    return totals, visibles, hiddens


def max_call_arg_counts(
        h_units: Iterable[HirUnit],
        gs: Optional[ScopedSymbolTable] = None) -> Dict[str, int]:
    """Max total ABI arg slots (visible actuals + hidden CHARACTER lengths)
    per callee name (lowercased), across every call site in *h_units*.

    Compatibility wrapper over ``collect_call_arg_counts`` keeping the
    legacy ``{name: total}`` shape (ForwardDeclPass needs only the total
    for its all-void* fallback declarations).
    """
    totals, _, _ = collect_call_arg_counts(h_units, gs)
    return totals
