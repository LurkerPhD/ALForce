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
        # F2018 7.5.1: a component of an ARRAY entity is itself an array of
        # that rank.  So a by-value SCALAR component of a rank-N entity is a
        # rank-N array of the component type, and the final that applies to
        # it is the component type's rank-N final — not its scalar one.  That
        # is the parent component's rule (7.5.6.2(2)(3)) for an array entity:
        # ``deallocate`` of a rank-1 ``complicated`` runs ``destructor4`` and
        # then the parent's rank-1 ``destructor2`` (measured:
        # gap_dg_finalize_38, whose final_count read 1 where the case expects
        # 2 — STOP 161).
        #
        # A component that is ITSELF an array (``comp_rank > 0``) would be a
        # rank ``rank + comp_rank`` view inside each element, which the
        # descriptor this walks cannot express; those stay unfinalized rather
        # than being handed a pointer to one element's member.
        if rank and comp_rank > 0:
            continue
        comp_entity_rank = rank if rank else comp_rank
        for proc, path in finalization_actions(
                comp_name, comp_entity_rank, finals_of, members_of, proc_rank,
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


# ---------------------------------------------------------------------------
# The declaration facts a caller supplies to ``finalization_actions``
# ---------------------------------------------------------------------------
#
# ``proc_rank`` / ``proc_is_elemental`` are answered from a final subroutine's
# DECLARATION, which lives in the symbol table and in ``ctx.callee_signatures``
# — both analysis-layer facts.  They are here rather than in the lowering
# because TWO layers ask them: the fold (``finalization_actions``, below the
# pass layer) and ``TypeDeclPass``, which records the element-by-element final
# a type owes its dynamic-type finalization hook (``CppStructDef
# .scalar_final``).  A copy in each is exactly the drift this module exists to
# prevent, and the pass layer may not import the lowering, so the authority
# sits here beside the fold it feeds.

def struct_module(ctx: Any, type_name: str) -> str:
    """The module that DECLARES *type_name*, or ``""``.

    ``ctx.struct_modules`` — the module a derived type is declared in
    (``CppStructDef.module``).  It is the module a type's final subroutines
    are module procedures of (F2018 R454 declares them in the type's own
    CONTAINS block), so it is the module their mangled symbol belongs to.
    """
    return ((getattr(ctx, 'struct_modules', None) or {})
            .get((type_name or '').lower(), '') or '')


def proc_symbol(ctx: Any, proc: str, module: str = "") -> Any:
    """The symbol a final subroutine's NAME denotes, read in *module*'s scope.

    A final subroutine is a module procedure of the module declaring the type,
    and the symbol table is name-keyed above unit scope: two modules may
    declare the same final-subroutine name (finalize_44's ``foo_destroy``
    exists in three), so the flat lookup answers with whichever was collected
    last — and the ELEMENTAL/RANK answer it gives is then the other module's
    subroutine's.  Read the declaring module's OWN scope first (F2018 11.2.2:
    the name resolves inside the module that declares it) and fall back to the
    flat lookup only when the module is unknown.
    """
    symtab = getattr(ctx, 'global_symbols', None)
    if symtab is None:
        return None
    if module:
        sym = symtab.lookup_in_unit(module, proc)
        if sym is not None:
            return sym
    return symtab.get(proc)


def proc_rank(ctx: Any, proc: str, module: str = "") -> int:
    """Rank of a final subroutine's sole dummy (0 when not declared).

    Read from the DECLARATION of that one dummy — ``HirSymbol.dimensions`` in
    the symbol table, the same authority every other rank question reads.

    Two earlier sources are deliberately NOT used here, and both were measured
    wrong at the site that needs this answer.  ``callee_signatures`` is
    published by pass 22 while ``TypeDeclPass`` — which records a type's final
    subroutines for the dynamic-type finalizer — runs at 14, so its records do
    not exist yet.  ``HirParam.cpp_type`` is resolved at pass 16, for the same
    reason.  Reading either made EVERY final look scalar, which is precisely
    the bug this function's caller must not have (gap_dg_finalize_38: a
    rank-1 ``destructor2`` read as rank 0, so the array's finalization fell
    through to the scalar walk).

    An ASSUMED-RANK dummy (``x(..)``) is answered with ``ANY_RANK``: F2018
    7.5.6.2 p1 makes such a subroutine applicable to an entity of ANY rank,
    so reading it as rank 1 selected it for array entities only (measured:
    gap_dg_finalize_51's ``dimension(..)`` finalize, whose rank-0
    ``a = finalizable_type(42)`` never called it).
    """
    module = module or struct_module(ctx, '')
    # The dummy's NAME: a final subroutine has exactly one (F2018 R454), so
    # the first dummy of the unit's head is the entity this answers for.
    def _find(units: Any) -> Any:
        for _u in (units or []):
            if (getattr(_u, 'name', '') or '').lower() == proc:
                return _u
            _hit = _find(getattr(_u, 'contains', None))
            if _hit is not None:
                return _hit
        return None
    hu = _find(getattr(ctx, 'hir_units', None))
    dummy_name = ""
    if hu is not None:
        _params = getattr(hu, 'params', None) or []
        if _params:
            dummy_name = (getattr(_params[0], 'name', '') or '').lower()
    if not dummy_name:
        # LOWERING has no ``hir_units`` — the AST is purged and the HIR is
        # published only as derived tables (AGENTS.md): ``ctx.hir_units`` is
        # EMPTY there, so a walk of it answers "no such unit" for every final
        # subroutine.  The declaration the question needs is the dummy's
        # ``HirSymbol``, so fall back to the signature table, which every
        # phase has, and read the dummy's rank off its resolved type.
        return _proc_rank_from_signature(ctx, proc, module)
    if not dummy_name:
        return 0
    symtab = getattr(ctx, 'global_symbols', None)
    if symtab is None:
        return 0
    # The dummy is declared in the FINAL SUBROUTINE's own scope, not in the
    # module that contains it — a dummy of a contained unit is a local of
    # that unit.  So the unit that declares it is the one to look in, and the
    # module is only the fallback for a subroutine whose scope is not
    # registered separately.
    sym = symtab.lookup_in_unit((getattr(hu, 'name', '') or '').lower(),
                                dummy_name)
    if sym is None and module:
        sym = symtab.lookup_in_unit(module, dummy_name)
    if sym is None:
        sym = symtab.get(dummy_name)
    if sym is None:
        return 0
    dims = getattr(sym, 'dimensions', None) or []
    if not dims:
        return 0
    if any(getattr(d, 'assumed_rank', False) for d in dims):
        return ANY_RANK
    return len(dims)


def _proc_rank_from_signature(ctx: Any, proc: str, module: str = "") -> int:
    """Rank of a final subroutine's dummy, from the SIGNATURE table.

    The lowering cannot reach the HIR unit a final subroutine is declared in
    (``ctx.hir_units`` is empty after the AST purge), so it answers from the
    one table every phase publishes: ``callee_signatures``, whose record for
    each procedure holds its params with their resolved ``cpp_type``.

    Same rule as ``proc_rank``: an assumed-rank dummy is ``ANY_RANK``, an
    array's dimension count is its rank, and a scalar answers 0.
    """
    sig = (getattr(ctx, 'callee_signatures', None) or {}).get(proc, {})
    if module:
        sig = ((getattr(ctx, 'callee_signatures_by_module', None) or {})
               .get((module, proc), sig))
    params = (sig or {}).get('params', [])
    dummy = getattr(params[0], 'cpp_type', None) if params else None
    if isinstance(dummy, CppArrayType):
        if getattr(dummy, 'is_assumed_rank', False):
            return ANY_RANK
        return len(getattr(dummy, 'extents', None) or []) or 1
    return 0


def proc_is_elemental(ctx: Any, proc: str, module: str = "") -> bool:
    """Whether the final subroutine is ELEMENTAL (F2018 7.5.3.2(3))."""
    return bool(getattr(proc_symbol(ctx, proc, module), 'is_elemental', False))


def scalar_final_of(ctx: Any, type_name: str, finals: Any,
                    module: str = "") -> str:
    """The declared final of *type_name* that applies ELEMENT BY ELEMENT.

    F2018 7.5.3.2: an ELEMENTAL final, or one whose sole dummy is a SCALAR,
    applies to each element on its own; a rank-N final takes the whole array.
    The runtime's dynamic-type finalization walks a dynamic array one element
    at a time (``poly_array::finalize_by_tag``), so only the first kind can be
    driven through it — a rank-N final would need a whole-array descriptor a
    per-element walk cannot build.

    Read from the declaration, never from a call site's shape: *finals* is the
    type's declared ``final ::`` list and the subroutine's own signature and
    ``is_elemental`` attribute answer the rest, in the module that declares
    the type (F2018 R454).

    *module* states the scope the type is declared in, when the caller
    already knows it — ``ctx.struct_modules`` is published by a LATER pass,
    so a caller running before that one must pass it or every final reads as
    a scalar of an unknown module.

    ``""`` when the type declares no final of that shape, so the emitter's
    dynamic-type hook states ``has = false`` and every declared-type call site
    keeps the sequence it has always emitted.
    """
    module = module or struct_module(ctx, type_name)
    for name in (finals or []):
        low = str(name).lower()
        if not low:
            continue
        if proc_is_elemental(ctx, low, module):
            return low
        # An ASSUMED-RANK dummy finalizes an entity of ANY rank, so it is not
        # an element-by-element shape and is excluded with the rank-N ones
        # (the per-element walk cannot hand it a whole-array descriptor
        # either).
        if proc_rank(ctx, low, module) == 0:
            return low
    return ""


def array_finals_of(ctx: Any, type_name: str, finals: Any,
                    module: str = "") -> List[Tuple[str, int]]:
    """The declared finals of *type_name* that take the WHOLE ARRAY, by rank.

    F2018 7.5.6.2(1)(1) selects a final by RANK FIRST: "If the dynamic type
    of the entity has a final subroutine whose dummy argument has the same
    kind type parameters and rank as the entity being finalized, it is
    called ... Otherwise, if there is an elemental final subroutine ...".
    So an array entity whose type declares a rank-N final takes THAT one, and
    the elemental fallback never runs.  ``scalar_final_of`` above states only
    the fallback half, which is what a per-element walk can drive.

    A type may declare ONE FINAL PER RANK (the same standard paragraph), so
    this answers the whole list — a single answer would force one rank's
    shape onto every entity of the type.  Ranks are 1..15; an ASSUMED-RANK
    dummy (``ANY_RANK``) is left out, because the descriptor this drives is
    built for a stated rank and an assumed-rank slot is the rank-erased form.
    """
    module = module or struct_module(ctx, type_name)
    out: List[Tuple[str, int]] = []
    for name in (finals or []):
        low = str(name).lower()
        if not low or proc_is_elemental(ctx, low, module):
            continue
        r = proc_rank(ctx, low, module)
        if r > 0:
            out.append((low, r))
    return out
