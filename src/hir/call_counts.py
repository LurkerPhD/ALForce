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
from typing import Any, Dict, Iterable, Iterator, List, Optional, Tuple

from src.hir.nodes import (HirCall, HirFunctionCall, HirMemberAccess, HirStmt,
                           HirUnit, HirExpr, hir_expr_positions,
                           hir_declaration_exprs,
                           CONSTRUCT_BODY_ATTRS)
from src.symbol_table import ScopedSymbolTable


def _scan(n: Any, totals: Dict[str, int], visibles: Dict[str, int],  # Any: HIR node
          hiddens: Dict[str, int],
          gs: Optional[ScopedSymbolTable] = None,
          owner: str = '') -> None:
    if isinstance(n, (HirCall, HirFunctionCall)):
        # A TYPE-BOUND call counts the PASSED-OBJECT slot too: the call site
        # emits it (lowering prepends ``o`` to the callee's dummy list) but it
        # is written nowhere in the source, so a count taken from ``n.args``
        # alone is one short.  ``called_via`` is the parser's marker for the
        # construct, on the same node the lowering rewrites.
        #
        # The count is keyed by the procedure actually CALLED, which for a
        # type-bound call is the designator's ``bound_target`` — the binding's
        # spelling (``o%bump``) is not a linker symbol, so counting it would
        # size a declaration for a name nothing defines while leaving the
        # real callee's own declaration one parameter short ("too many
        # arguments to function", not a silent wrong value).
        via = getattr(n, 'called_via', None)
        bound = (getattr(via, 'bound_target', '') or '') if via is not None \
            else ''
        if bound:
            nm = bound.lower()
            # NOPASS injects no object (F2018 R447), so only a binding that
            # takes one adds the slot.
            v = len(n.args) + (0 if getattr(via, 'bound_nopass', False) else 1)
        else:
            nm = n.name.lower()
            v = len(n.args)
        if isinstance(n, HirFunctionCall) and gs is not None:
            _sym = gs.get(nm)
            if _sym is not None and _sym.is_array:
                return  # array element disguised as a call
        h = sum(
            1 for a in n.args
            if getattr(a, 'arg_abi', '') in ("char_star", "char_star_null")
            or (getattr(a, 'arg_abi', '') == "array"
                and getattr(a, 'char_len', 0) > 0))
        t = v + h
        # Recorded under the bare name AND, when the caller's module is
        # known, under ``module::name`` — the key a caller in that module
        # reads (see ``collect_call_arg_counts``).
        keys = [nm]
        if owner:
            from src.hir.callee_sig import qualified_key as _qk
            keys.append(_qk(owner, nm))
        for _k in keys:
            if _k not in totals or t > totals[_k]:
                totals[_k] = t
            if _k not in visibles or v > visibles[_k]:
                visibles[_k] = v
            if _k not in hiddens or h > hiddens[_k]:
                hiddens[_k] = h
    elif (isinstance(n, HirMemberAccess) and n.bound_target
            and _count_indices(n)):
        # The EXPRESSION form of a type-bound call — ``x = o%name(a)`` — is a
        # member access, not a call node: the actuals ride on ``indices`` and
        # the procedure reached is ``bound_target`` (recorded by
        # ExprTypeResolutionPass).  Only the form that CARRIES actuals is a
        # call: a designator with empty ``indices`` is the head of a CALL
        # statement (counted, with its passed-object slot, by the branch
        # above) or a bare procedure reference, which calls nothing.
        nm = n.bound_target.lower()
        v = _count_indices(n) + (0 if n.bound_nopass else 1)
        if nm not in totals or v > totals[nm]:
            totals[nm] = v
        if nm not in visibles or v > visibles[nm]:
            visibles[nm] = v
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
    # Every sub-expression, through the class-keyed authority.  The
    # two flat tuples that used to be read here were name-keyed and
    # class-blind, and the VALUE's type was tested for only one of them —
    # so a range subscript (``a(i:j)`` lowers to ``indices=[[lo, hi]]``, a
    # bare python list) had its bounds dropped from the count while the same
    # call in an assignment was counted (round-24 audit).
    for _child in hir_expr_positions(n):
        _scan(_child, totals, visibles, hiddens, gs)
    # A DECLARATION's symbols are a WRAPPER field, so the authority above
    # returns nothing inside them — yet a variable's initializer and its
    # dimension bounds are expression positions, and a call written in one
    # contributes hidden CHARACTER slots exactly like any other call site.
    # Same helper the classifier reads, so the count and the classification
    # cannot disagree about which expressions a declaration owns.
    for _child in hir_declaration_exprs(n):
        _scan(_child, totals, visibles, hiddens, gs)


def _count_indices(n: Any) -> int:
    """The number of written actuals a type-bound member reference carries.

    ``o%name(a, b)`` records the actuals in ``indices`` exactly as ``o%arr(i)``
    records a subscript; a RANGE pair can never be an actual argument (the
    same filter ``lowering.expr_hir._bound_call_expr`` applies), so only the
    ``HirExpr`` entries count.
    """
    return sum(1 for i in (getattr(n, 'indices', None) or [])
               if isinstance(i, HirExpr))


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
    # ONE ENTITY, ONE MAXIMUM.  These maxima size the ABI padding of a
    # callee's definition and of every call to it, so they must describe the
    # procedure those slots belong to.  A bare name does not: two modules of
    # one file may each declare ``one`` with different dummies, and a
    # maximum taken across both padded the INTEGER one with a zero hidden
    # CHARACTER length that its declaration has no slot for (measured:
    # gap_dg_optional_absent_10, "too many arguments to function
    # '__m_int_MOD_one(void*, void*)'").  Each entry is therefore recorded
    # under the callee's OWNER as well, and a caller in that module reads the
    # qualified key first (``_pad_call_args``).
    totals: Dict[str, int] = {}
    visibles: Dict[str, int] = {}
    hiddens: Dict[str, int] = {}
    for hu in h_units:
        owner = (getattr(hu, 'module', '') or '').lower()
        if not owner and str(getattr(hu, 'kind', '')).endswith('MODULE'):
            owner = (hu.name or '').lower()
        for _unit, body in _unit_bodies_keyed(hu):
            for s in body:
                _scan(s, totals, visibles, hiddens, gs,
                      owner=(getattr(_unit, 'module', '') or owner or '').lower())
    return totals, visibles, hiddens


def _unit_bodies_keyed(hu: HirUnit) -> Iterator[Tuple[Any, List[Any]]]:
    """``(unit, body)`` for *hu* and every CONTAINS child, recursively."""
    yield hu, hu.body
    for child in (getattr(hu, 'contains', None) or []):
        yield from _unit_bodies_keyed(child)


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
