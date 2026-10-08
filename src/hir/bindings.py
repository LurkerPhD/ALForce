"""GENERIC type-bound procedure dispatch — single source of truth.

A ``GENERIC :: g => s1, s2`` type-bound binding (F2018 R751) names no single
procedure: the procedure a reference ``o%g(a, b)`` calls is the specific
``s1, s2, ...`` whose dummy arguments have the TYPES of the actual arguments
(F2018 15.5.2.4).  Two layers need that answer — the type-resolution pass,
which types the reference, and the lowering, which emits the call — and they
must not answer it differently, so the rule lives here once (the
``params.py`` / ``type_identity.py`` precedent).

The type comparison is ``cpp_type_identity`` (``src/hir/type_identity.py``),
the same predicate the generic-interface and defined-operator matchers use.
"""

from __future__ import annotations
from typing import Any, Dict, List, Optional

from src.hir.owning import descriptor_element_type
from src.hir.type_identity import cpp_type_identity
from src.cpp_ir.cpp_types import is_scalar_descriptor_type


def bound_target(binding: Any, node: Any) -> str:
    """The procedure a type-bound reference *node* calls through *binding*.

    A non-generic binding names it directly; a GENERIC one has it recorded on
    the node by ``ExprTypeResolutionPass`` (``select_generic_target`` below)
    — the same answer the pass typed the reference with.  Empty when the
    reference is not a type-bound call at all.
    """
    return (getattr(binding, 'target', '') or
            getattr(node, 'bound_target', '') or '')


def register_binding(table: Dict[str, Any], binding: Any) -> None:
    """Record *binding* in a type's binding table *table* under its name.

    ``table`` is ``{binding_name: CppStructBinding}`` for ONE type.  A type
    has exactly one binding per name (F2018 R447/C745), but the same name can
    be declared once per conditional branch, and every branch is kept (a
    branch's declaration is a complete one for the build that takes it — the
    same reading ``step2_preproc`` documents for the emitted text).  A
    repeated name therefore ACCUMULATES its specifics rather than replacing
    the earlier declaration: that is how both reference compilers read a
    repeated ``generic :: g => ...`` (measured on gfortran and ifort), and it
    is the only reading under which each branch declaration is individually
    correct — see ``gap_duplicate_generic_binding``.

    One traversal for one fact: the type-resolution pass and the lowering both
    need this table and must not answer it differently (AGENTS §8), so they
    share this function rather than each folding the bindings their own way.
    """
    name = (getattr(binding, 'name', '') or '').lower()
    prev = table.get(name)
    if prev is None:
        table[name] = binding
        return
    merged = list(getattr(prev, 'generics', None) or [])
    for g in (getattr(binding, 'generics', None) or []):
        if g not in merged:
            merged.append(g)
    prev.generics = merged
    # A ``procedure`` binding of the same name keeps the LAST declaration's
    # target, which is what the previous last-wins fold produced; only the
    # generic list is unioned, because a repeated generic declaration is the
    # only repeated form the branch-kept sources actually produce.
    if getattr(binding, 'target', ''):
        prev.target = binding.target


def select_generic_target(binding: Any, struct_bindings: Dict[str, Any],
                          actual_types: List[Optional[Any]],
                          callee_signatures: Dict[str, Any]) -> Optional[str]:
    """The procedure a GENERIC binding *binding* dispatches to, or ``None``.

    ``binding`` is the generic ``CppStructBinding`` (empty ``target``,
    ``generics`` listing the specifics); ``struct_bindings`` is THAT struct's
    own binding table (``{specific_binding_name: CppStructBinding}``) — the
    same authority the generic itself was read from, so a specific is never
    looked up in a name-keyed side table.  ``actual_types`` are the CppTypes
    of the call's actual arguments; ``callee_signatures`` is the callee
    authority, keyed by procedure name.

    ``None`` whenever the answer is not determined by the arguments — an
    unknown specific, an unmodelled actual type, or no matching specific.
    Callers must read ``None`` as "cannot resolve" (never as "the first
    specific"), so a reference this rule cannot place still reaches the H008
    gate instead of being bound to a guess.
    """
    for specific in (getattr(binding, 'generics', None) or []):
        spec_binding = (struct_bindings or {}).get(specific)
        if spec_binding is None:
            continue
        # The generic's list holds BINDING names (F2018 R751); the procedure
        # is the one that binding is bound to (its own name when no ``=>``
        # was written).  A binding with no target is itself generic — which
        # the standard forbids as a specific — so it is not a candidate.
        target = getattr(spec_binding, 'target', '') or ''
        if not target:
            continue
        sig = (callee_signatures or {}).get(target)
        if sig is None:
            continue
        params = list(sig.get('params') or [])
        # The passed-object dummy is the callee's FIRST dummy (F2018 R447)
        # and the reference does not write it as an actual, so it is dropped
        # from the comparison; a NOPASS binding injects no object.
        if not getattr(spec_binding, 'nopass', False):
            if not params:
                continue  # no passed object to strip — not a valid binding
            params = params[1:]
        if _params_match(params, actual_types):
            return target
    return None


def _params_match(params: List[Any],
                  actual_types: List[Optional[Any]]) -> bool:
    """Whether *params* accept *actual_types* positionally.

    Fortran's association rule (F2018 15.5.2.4): a dummy with no actual must
    be OPTIONAL, and every associated pair must have the same type.  A
    ``None`` type identity on either side cannot be proven equal — the
    identity predicate is the authority and it never guesses.
    """
    if len(actual_types) > len(params):
        return False
    if any(not getattr(hp, 'is_optional', False)
           for hp in params[len(actual_types):]):
        return False
    for hp, actual in zip(params, actual_types):
        dummy_ident = _ident(getattr(hp, 'cpp_type', None))
        if dummy_ident is None:
            return False
        if dummy_ident != _ident(actual):
            return False
    return True


def _ident(cpp_type: Optional[Any]) -> Optional[str]:
    """Type identity of a DUMMY or ACTUAL in this comparison.

    ``cpp_type_identity`` on the POINTEE of a scalar descriptor: the
    POINTER / ALLOCATABLE attribute is not part of the type a specific is
    distinguished by (F2018 15.5.2.4 excludes exactly those attributes), and
    the two sides of an association do not record it in the same place — a
    ``type(t), pointer`` DUMMY carries the plain type while the same
    declaration as an ACTUAL resolves to the ``f2c::scalar_ptr<t>``
    descriptor it is passed as.  Comparing the descriptors' rendered template
    names would make every such pair "different types" (json-fortran's
    ``call me%core%get(me%p, path, val, ...)``); comparing the pointee is what
    the rule asks for.
    """
    if is_scalar_descriptor_type(cpp_type):
        cpp_type = descriptor_element_type(cpp_type)
    return cpp_type_identity(cpp_type)
