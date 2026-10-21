"""FINAL procedure bindings — the single fold (F2018 7.5.3.2 / 9.7.3.2).

A derived type declares ``final :: s1, s2`` in its CONTAINS block (R454).
Those subroutines are not bindings a reference can name: they are INVOKED
when an object of the type is finalized.  This module answers the one
question the call sites ask — "which invocations does finalizing an object of
this declared type consist of?" — from the type declaration itself
(``ctx.struct_defs``, the same authority ``hir.bindings`` reads the bindings
from), so the lowering cannot fold it a second way.

F2018 9.7.3.2 makes finalization of an entity a SEQUENCE:

1. if the type declares a final subroutine applicable to the entity's rank,
   invoke it with the entity;
2. finalize each finalizable component of the entity (in component order);
3. if the type is an extension whose parent is finalizable, finalize the
   parent component (the parent is the object's component, F2018 7.5.1).

A type is finalizable when it declares a final subroutine or has a
finalizable component.  ``finalization_actions`` returns the sequence as
``(procedure name, member path)`` pairs: the path is empty for the entity
itself and names the component chain for a component's finalization
(``nde`` → ``[("sld", ("r",))]``).

Rank (F2018 7.5.3.2(3)): a final subroutine whose sole dummy is scalar
applies to an array entity only when it is ELEMENTAL.  ``proc_rank`` and
``proc_is_elemental`` are supplied by the caller (the lowering, which has
``callee_signatures`` / the symbol table); an unknown rank is -1 and only
matches a scalar entity.

Deliberate limits of this first landing (each extended when a case demands
it), stated here so a missing call is not mistaken for a rule:

* only a BY-VALUE component is followed; an allocatable/pointer component of
  a finalizable type is not finalized yet;
* ``rank`` is the object's declared rank, so an ARRAY entity selects the
  array/elemental form only when the call site knows it is an array.
"""

from __future__ import annotations
from typing import Any, Callable, Dict, List, Optional, Tuple

from src.cpp_ir.cpp_types import CppArrayType, CppNamedType

#: ``(final subroutine name, component path)`` — the path is empty when the
#: entity itself is the actual argument.
FinalAction = Tuple[str, Tuple[str, ...]]


def by_value_component(mtype: Any) -> Tuple[str, int]:
    """``(element type name, declared rank)`` of a by-value component.

    A component's BY-VALUE form is its declared type: a scalar derived type
    (rank 0) or a fixed-shape array of one (rank = its declared extents,
    F2018 7.5.1 — a component's rank is its own).  The distinction matters
    because a final subroutine is selected by the RANK it applies to
    (7.5.3.2): ``type(foo) :: b(2)`` inside a scalar entity is a rank-1
    entity whose finalization is ``foo``'s rank-1 (or elemental) subroutine,
    not its scalar one.

    ``("", -1)`` for a component that is not by-value — an ALLOCATABLE or
    POINTER component (a descriptor, whose target is finalized by
    deallocation) or a procedure component — so a caller skips it rather
    than folding its descriptor's element type into the entity's sequence.
    """
    if isinstance(mtype, CppNamedType) and mtype.name:
        return mtype.name, 0
    if isinstance(mtype, CppArrayType):
        extents = getattr(mtype, 'extents', None) or []
        elem = getattr(mtype, 'element_type', None)
        # Only a FIXED-shape array is a by-value member: its
        # ``extents`` state the rank.  An owning ``f2c::arr`` member
        # (allocatable) carries no extents and is not followed — its target
        # is finalized when it is deallocated, not with the entity.
        if extents and isinstance(elem, CppNamedType) and elem.name:
            return elem.name, len(extents)
    return "", -1


def struct_finals(ctx: Any) -> Dict[str, List[str]]:
    """``{struct_name: [final procedure names]}`` for every derived type.

    Read from the type declarations (``ctx.struct_defs`` — types of converted
    modules — and ``ctx.external_struct_defs`` — types of native ones), the
    same two tables ``hir.bindings.build_struct_bindings`` reads.  Types that
    declare no final subroutine are absent.  A name declared by several types
    (a local type of the same name in two units) keeps the first definition,
    matching ``_build_struct_modules`` — a struct name denotes one emitted
    entity.
    """
    result: Dict[str, List[str]] = {}
    for source in (getattr(ctx, 'struct_defs', None) or {},
                   getattr(ctx, 'external_struct_defs', None) or {}):
        for file_defs in source.values():
            for sd in file_defs:
                names = [str(f).lower()
                         for f in (getattr(sd, 'finals', None) or [])]
                if names:
                    result.setdefault(sd.name.lower(), names)
    return result


def finalization_actions(
        type_name: str, rank: int,
        finals_of: Callable[[str], List[str]],
        members_of: Callable[[str], Dict[str, Any]],
        proc_rank: Optional[Callable[[str, str], int]] = None,
        proc_is_elemental: Optional[Callable[[str, str], bool]] = None,
        _seen: Tuple[str, ...] = ()) -> List[FinalAction]:
    """The finalization sequence for a SCALAR or ``rank``-rank entity.

    *type_name* is the declared (mangled) type of the entity, *finals_of*
    returns a type's declared final procedure names, and *members_of* returns
    a type's components as ``{component: CppType}`` — both keyed by the
    struct name.  *proc_rank* / *proc_is_elemental* answer for a final
    procedure, and receive the name of the type that DECLARES it as their
    second argument: a final subroutine is a module procedure of the module
    containing its type (F2018 R454), so its declaration is read in that
    module's scope rather than from a flat name-keyed table (see
    ``final_hir._proc_symbol``).  Omitted, every final procedure is taken as
    scalar and non-elemental.

    The result is in F2018 9.7.3.2 order: the entity's own final subroutine,
    its components' finalization in declaration order, then the parent
    component.
    """
    proc_rank = proc_rank or (lambda _p, _t: 0)
    proc_is_elemental = proc_is_elemental or (lambda _p, _t: False)
    name = (type_name or '').lower()
    if not name or name in _seen:
        return []          # a cycle cannot exist by value; guard anyway
    actions: List[FinalAction] = []

    own = applicable_final(finals_of(name), rank, name, proc_rank,
                           proc_is_elemental)
    if own is not None:
        actions.append((own, ()))

    for member, mtype in (members_of(name) or {}).items():
        comp_name, comp_rank = by_value_component(mtype)
        if comp_rank < 0:
            continue       # allocatable / pointer / array component: deferred
        # A component of an ARRAY entity is itself an array of that rank
        # (F2018 7.5.1), but its C++ member is one per ELEMENT — the array
        # finalizer this rank would select expects a container of them.  The
        # element-wise walk such an entity needs is not implemented, so the
        # components of an array entity are left unfinalized rather than
        # handed a pointer to the first element's member as if it were one.
        if rank:
            continue
        for proc, path in finalization_actions(
                comp_name, comp_rank, finals_of, members_of, proc_rank,
                proc_is_elemental, _seen + (name,)):
            actions.append((proc, (member,) + path))
    return actions


def is_finalizable(type_name: str,
                   finals_of: Callable[[str], List[str]],
                   members_of: Callable[[str], Dict[str, Any]],
                   _seen: Tuple[str, ...] = ()) -> bool:
    """Whether an object of *type_name* is finalized at all (F2018 9.7.3.2).

    True when the type declares a final subroutine or holds a by-value
    component whose type is finalizable.  The components this landing does
    not follow yet (allocatable/pointer) are still counted as making the type
    finalizable when their own type is — the property is a fact about the
    type, independent of which call sites are implemented.
    """
    name = (type_name or '').lower()
    if not name or name in _seen:
        return False
    if finals_of(name):
        return True
    for mtype in (members_of(name) or {}).values():
        comp_name, comp_rank = by_value_component(mtype)
        if comp_rank >= 0 and is_finalizable(
                comp_name, finals_of, members_of, _seen + (name,)):
            return True
    return False


#: ``proc_rank``'s answer for an ASSUMED-RANK final subroutine's dummy
#: (``x(..)``): it applies to an entity of ANY rank (F2018 7.5.6.2 p1).
ANY_RANK = -2


def applicable_final(procs: List[str], rank: int, type_name: str,
                      proc_rank: Callable[[str, str], int],
                      proc_is_elemental: Callable[[str, str], bool]
                      ) -> Optional[str]:
    """The declared final subroutine applicable to an entity of *rank*.

    F2018 7.5.6.2: a final subroutine has exactly one dummy, and it applies
    when that dummy is the entity's own rank, when the entity is an ARRAY and
    the subroutine is ELEMENTAL with a scalar dummy, or when the dummy is
    ASSUMED-RANK (then any rank).  The first applicable declaration wins (a
    type may declare one per rank).
    *type_name* is the type declaring them, which is where *proc_rank* and
    *proc_is_elemental* read each declaration.
    """
    for proc in procs or []:
        r = proc_rank(proc, type_name)
        if r == ANY_RANK or r == rank:
            return proc
        if rank > 0 and r == 0 and proc_is_elemental(proc, type_name):
            return proc
    return None
