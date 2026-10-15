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
from typing import Dict, Iterable, List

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
