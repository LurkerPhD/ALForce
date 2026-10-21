"""Abstract-interface DUMMY declarations — the callee-side half of a
``PROCEDURE(iface) :: name`` call's argument association.

F2018 15.5.2.4 associates an actual with the DUMMY it is written at, and
which of an actual's two objects a descriptor actual hands over is decided by
what that dummy declares about itself, never by the actual
(``abi.call_lowering.descriptor_arg_object``; gfortran's
``-fdump-tree-original`` emits ``descd(&l)`` for an ALLOCATABLE dummy and
``plain(l)`` for any other).

When the callee IS a procedure dummy (``PROCEDURE(iface) :: name`` written at
the call), the dummies that association applies to are the INTERFACE's — an
interface body is that procedure's declaration (F2018 15.4.3), so its dummy
declarations are the only statement of them.  This module owns the one walk
that reads them (AGENTS.md §8: one traversal in ``src/hir/``, every consumer
imports it) and the one predicate that turns a dummy's declared attributes
into the descriptor answer.

The interface's own ``proc_params`` (parser → ``HirInterfaceBlock``) holds the
declared attribute WORDS in dummy-argument order; nothing here re-derives a
declaration from the HIR body.
"""

from __future__ import annotations
from typing import Dict, Iterable, List, Tuple

from src.hir.nodes import HirInterfaceBlock, HirUnit


# The attributes that make a dummy itself a descriptor: such a dummy receives
# the object's DESCRIPTOR, not the object (F2018 8.5.2 POINTER / 8.5.3
# ALLOCATABLE; the same split ``is_scalar_descriptor_type`` states on the
# resolved C++ type, which is what a declared interface has not got).
_DESCRIPTOR_ATTRS = frozenset({"POINTER", "ALLOCATABLE"})


def dummy_decl_is_descriptor(attrs: Iterable[str]) -> bool:
    """Whether a dummy declared with *attrs* is itself a descriptor dummy.

    The dummy's own declaration is the authority (F2018 15.5.2.4): POINTER or
    ALLOCATABLE makes the dummy a descriptor, so the descriptor OBJECT crosses
    the ``void*`` slot.  A deferred-length CHARACTER dummy
    (``character(len=:)``) is ALLOCATABLE or POINTER by the standard, so it is
    covered by the same two attributes.
    """
    return bool(_DESCRIPTOR_ATTRS & {str(a).upper() for a in attrs})


def interface_param_types(hir_units: Iterable[HirUnit],
                          ) -> Dict[str, List[Tuple[str, str, int, bool, list]]]:
    """``interface procedure name → [(dummy, type text, rank, optional)]``.

    A call THROUGH a ``procedure(iface)`` dummy binds its actuals by the
    INTERFACE's declarations (F2018 15.4.3.2) — exactly as a direct call
    binds them by the callee's.  One traversal, shared by every consumer, so
    the ABI classifier and the lowering cannot disagree.

    The list is in the interface's dummy-argument order — the order a
    positional call site indexes by — so the answer for position *i* is
    ``entry[i]``; the dummy NAME is carried so a ``dummy=value`` actual binds
    by name (F2018 15.5.2.4).  The type text is the interface body's own
    spelling (``CLASS(*)``, ``INTEGER``, ``TYPE(t)``); the rank comes from the
    same entity declaration (``x(:)`` → 1, ``x(:,:)`` → 2), 0 for a scalar.

    OPTIONAL travels with them because a named actual may SKIP a dummy, and
    the slot that dummy owns must still be passed (as null) when it is
    optional — the one attribute that decides whether the call is legal at
    all (F2018 15.5.2.12).  Dropping it here made every interface-bound call
    pass its keyword actuals positionally and omit the hole: measured
    ``CALL f(2, o=4)`` against ``sub_template(i, j, o)`` with ``j``/``o``
    OPTIONAL, which bound 4 to ``j`` (gap_dg_proc_ptr_comp_11).
    """
    out: Dict[str, List[Tuple[str, str, int, bool, list]]] = {}

    def _scan(hu: HirUnit) -> None:
        for stmt in getattr(hu, 'body', None) or []:
            if not isinstance(stmt, HirInterfaceBlock):
                continue
            for proc, params in (stmt.proc_params or {}).items():
                if not params or proc in out:
                    continue
                types = (stmt.proc_param_types or {}).get(proc) or {}
                ranks = (stmt.proc_param_ranks or {}).get(proc) or {}
                dims = (stmt.proc_param_dims or {}).get(proc) or {}
                if not types:
                    continue
                out[proc] = [
                    (name, types.get(name, ""), ranks.get(name, 0),
                     "OPTIONAL" in {str(a).strip().upper() for a in attrs},
                     list(dims.get(name) or ()))
                    for (name, attrs) in params]
        for child in getattr(hu, 'contains', None) or []:
            _scan(child)

    for hu in hir_units or []:
        _scan(hu)
    return out


def dummy_decl_is_unlimited_polymorphic(type_text: str) -> bool:
    """Whether the declared type text of a dummy is ``CLASS(*)`` (F2018 R703).

    The interface body's declaration IS the dummy's type (F2018 15.4.3.2);
    an unlimited polymorphic dummy has no declared type at all, so a call
    bound to it must hand over the value's DYNAMIC type.  The type text is
    the parser's spelling (``CLASS(*)``), the same form
    ``type_mapping.poly_tag_for_guard_spec`` reads.
    """
    return str(type_text or "").replace(" ", "").upper() == "CLASS(*)"


def interface_return_types(hir_units: Iterable[HirUnit],
                           ) -> Dict[str, str]:
    """``interface procedure name → result type text``.

    A ``PROCEDURE(iface) :: name`` dummy takes its result type from the
    interface, and inside a bare ``FUNCTION F(...) ... END FUNCTION`` that
    type is written only on the RESULT variable's body declaration (F2018
    15.4.3.2).  The parser records it on the interface block
    (``proc_return_types``), so this is the ONE traversal that publishes it —
    a call THROUGH such a dummy reads it here instead of falling back to the
    IMPLICIT rule (which answered ``class(*)`` results with REAL).

    First declaration wins, on the same flat-name key the descriptor-dummy
    map uses.
    """
    out: Dict[str, str] = {}

    def _scan(hu: HirUnit) -> None:
        for stmt in getattr(hu, 'body', None) or []:
            if not isinstance(stmt, HirInterfaceBlock):
                continue
            for proc, ft in (stmt.proc_return_types or {}).items():
                if ft and proc not in out:
                    out[proc] = ft
        for child in getattr(hu, 'contains', None) or []:
            _scan(child)

    for hu in hir_units or []:
        _scan(hu)
    return out


def interface_descriptor_dummies(hir_units: Iterable[HirUnit],
                                 ) -> Dict[str, List[bool]]:
    """``interface procedure name → [is_descriptor]`` per dummy, by position.

    The caller-side reader of a ``PROCEDURE(iface) :: name`` call needs, for
    each argument position, whether the interface's dummy there is a
    descriptor dummy.  The list is in the interface's dummy-argument order —
    the order a call site indexes by — so the answer for position *i* is
    ``flags[i]``.

    First declaration wins, keyed by the interface PROCEDURE's name (the name
    a ``PROCEDURE(iface)`` attribute spells), matching the flat-name
    limitation ``callee_signatures`` already carries.  Only procedures whose
    body declared at least one dummy contribute: a bare ``INTERFACE`` with no
    recorded body would answer "not a descriptor" for a position it knows
    nothing about, which is worse than no entry at all.
    """
    out: Dict[str, List[bool]] = {}

    def _scan(hu: HirUnit) -> None:
        for stmt in getattr(hu, 'body', None) or []:
            if not isinstance(stmt, HirInterfaceBlock):
                continue
            for proc, params in (stmt.proc_params or {}).items():
                if not params or proc in out:
                    continue
                out[proc] = [dummy_decl_is_descriptor(attrs)
                             for (_name, attrs) in params]
        for child in getattr(hu, 'contains', None) or []:
            _scan(child)

    for hu in hir_units or []:
        _scan(hu)
    return out
