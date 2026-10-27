"""Derived-type MEMBER declarations, asked of the HIR.

A member has no symbol of its own: ``obj%comp`` is one designator, and the
only statement of what ``comp`` IS — its declared type, its attributes — is
the ``HirStructureDef`` that declares it (F2018 R736/R741).  Consumers that
need that fact must ask here rather than re-deriving it from the resolved
expression type, for two reasons:

* at the passes that run BEFORE ``ExprTypeResolutionPass`` (implicit typing,
  usage annotation) an expression node has no ``cpp_type`` at all, so a
  reader that consults it answers "not a procedure" for every member;
* the resolved type of a member reference is its VALUE type, which for a
  procedure-pointer component is already the code address — the same answer
  a procedure VARIABLE gives, so the type alone cannot separate the two
  spellings that matter to the ABI.

The EXTENDS chain is walked because a child object CONTAINS its parent
component, so every parent member is a member of the child (F2018 7.5.1) —
the same rule the lowering's inherited-member chains read.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from src.hir.nodes import (CONSTRUCT_BODY_ATTRS, HirStructureDef,
                           HirStructureMember)


def structure_defs(units: Any) -> Dict[str, HirStructureDef]:
    """``{type name lowercased: HirStructureDef}`` for every unit in *units*.

    A type may be declared in a module or inside a subprogram (a local type),
    and both are reachable the same way — from the unit bodies and, for a
    module or program, from its CONTAINS children.  The map is keyed by the
    declared type NAME, which is what a ``CppNamedType`` names.
    """
    out: Dict[str, HirStructureDef] = {}

    def _walk(stmts: Any) -> None:
        for stmt in stmts or []:
            if isinstance(stmt, HirStructureDef) and stmt.name:
                out.setdefault(stmt.name.lower(), stmt)
                continue          # a type does not contain types
            # The body-attribute authority, not a hand-written list: a
            # statement-list field added to the IR must be descended by every
            # walker, and a copy here is exactly how one of them starts
            # skipping it (``tests/unit/test_hir_body_attr_authority.py``).
            # ``contains`` is NOT one of them — it holds UNITS, which is what
            # the loop below states.
            for attr in CONSTRUCT_BODY_ATTRS:
                blk = getattr(stmt, attr, None)
                if isinstance(blk, list):
                    _walk(blk)

    for hu in units or []:
        _walk(getattr(hu, 'body', None))
        _walk(getattr(hu, 'contains', None))
    return out


def find_member(defs: Dict[str, HirStructureDef], type_name: str,
                member: str) -> Optional[HirStructureMember]:
    """The declaration of *member* in *type_name*, walking EXTENDS parents.

    ``None`` when the type is unknown to this run or declares no such member
    — the caller then keeps its own answer rather than acting on a guess.
    """
    name = (type_name or '').lower()
    want = (member or '').lower()
    if not name or not want:
        return None
    seen: List[str] = []
    while name and name not in seen:
        seen.append(name)
        sd = defs.get(name)
        if sd is None:
            return None
        for m in getattr(sd, 'members', None) or []:
            if (getattr(m, 'name', '') or '').lower() == want:
                return m
        name = (getattr(sd, 'extends', '') or '').lower()
    return None


def type_name_of(cpp_type: Any) -> str:
    """The declared TYPE NAME a ``CppNamedType`` spells, else ""."""
    from src.cpp_ir.cpp_types import CppNamedType
    if isinstance(cpp_type, CppNamedType):
        return (getattr(cpp_type, 'name', '') or '').lower()
    return ''


def member_is_procedure_pointer(defs: Dict[str, HirStructureDef],
                                base_cpp_type: Any,
                                member: str) -> bool:
    """Whether ``<base>%<member>`` is a PROCEDURE-pointer component.

    The declaration's own words (F2018 R741): the member's type is
    ``PROCEDURE(iface)`` and it carries the POINTER attribute.  A
    ``PROCEDURE(iface)`` member WITHOUT the pointer attribute is not a valid
    component at all, so the two are asked together rather than one standing
    for the other.
    """
    decl = find_member(defs, type_name_of(base_cpp_type), member)
    if decl is None:
        return False
    vt = (getattr(decl, 'var_type', '') or '').upper()
    return vt.startswith('PROCEDURE') and bool(
        getattr(decl, 'is_pointer', False))


def allocatable_member_table(units: Any) -> Dict[str, Dict[str, bool]]:
    """``{type name: {member name: is_allocatable}}`` — the ALLOCATABLE
    components.

    Read from the HIR declarations for the same reason
    :func:`pointer_member_table` is: the mapped C++ type states the
    REPRESENTATION, and an ALLOCATABLE component and a plain
    array/scalar component of one declared type can share it
    (``f2c::arr<T,N>`` is both, and a deferred-length ``character`` is an
    ``f2c::fstring_dyn`` either way).  A consumer asking whether the OWNER
    object "has an allocated allocatable subobject" (F2018 7.5.6.3(1), the
    clause that decides whether intrinsic assignment finalizes first) cannot
    recover the attribute from the type, and assuming it from the type made
    every derived-type component look allocatable.

    Types this run has no declaration for are absent, and an absent type is
    NOT known to be allocatable — a caller must treat "no entry" as unknown,
    never as True.
    """
    out: Dict[str, Dict[str, bool]] = {}
    for name, sd in structure_defs(units).items():
        for m in getattr(sd, 'members', None) or []:
            mname = (getattr(m, 'name', '') or '').lower()
            if mname:
                out.setdefault(name, {})[mname] = bool(
                    getattr(m, 'is_allocatable', False))
    return out


def pointer_member_table(units: Any) -> Dict[str, Dict[str, bool]]:
    """``{type name: {member name: is_pointer}}`` — the DATA-pointer components.

    Read from the HIR declarations (:func:`structure_defs`), because the
    emitted ``CppStructMember`` does not carry the attribute: the component's
    C++ type already expresses it (``scalar_ptr<T>``/``poly``/``ptr_array``),
    so the pass that MAPS the type has no need to state it again — but a
    consumer asking a semantic question about the OWNER object ("does this
    selector have the POINTER attribute?", F2018 19.5.1.6) cannot recover it
    from the mapped type, because a pointer and a plain object of the same
    declared type can share it.

    Types this run has no declaration for are absent from the table, and an
    absent type is NOT a pointer — a caller must not read "no entry" as an
    answer about a different entity.

    One fold, here, for the same reason the rest of this module exists: the
    pass layer produces it, the lowering consumes it, and neither may
    re-derive it (rule #8).
    """
    out: Dict[str, Dict[str, bool]] = {}
    for name, sd in structure_defs(units).items():
        for m in getattr(sd, 'members', None) or []:
            mname = (getattr(m, 'name', '') or '').lower()
            if mname:
                out.setdefault(name, {})[mname] = bool(
                    getattr(m, 'is_pointer', False))
    return out
