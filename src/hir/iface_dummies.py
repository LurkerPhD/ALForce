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
from typing import Any, Dict, Iterable, List, Optional, Tuple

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


def iface_dummy_dims_is_assumed_shape(dims: Any) -> bool:
    """Whether an interface dummy's recorded dimension list is ``(:)``-style.

    An assumed-shape dummy writes every dimension's UPPER bound as a bare
    ``:`` (F2018 R825); an explicit-shape or assumed-size one writes a bound
    expression or ``*``.  The interface body's own dimension list is that
    statement, and it is recorded PER DIMENSION — ``x(:)`` arrives as
    ``[[':']]``, ``y(2,:)`` as ``[[2], [':']]`` — the same encoding
    ``type_mapping._map_array_type`` decodes for a declaration's dimensions.

    One reader for the question, because three places ask it (the lowering's
    two call forms and its assumed-shape descriptor builder) and a
    hand-written comparison per place is a comparison that drifts: the
    lowering's copy compared each DIMENSION's rendered text against ``':'``,
    which is true only for a flat ``[':']`` that no producer writes, so every
    interface-declared assumed-shape dummy answered "not assumed".  Its slot
    then carried the actual's element pointer instead of a descriptor and the
    callee read elements as descriptor fields (measured:
    gap_dg_proc_ptr_comp_23 — a procedure POINTER and a procedure-pointer
    COMPONENT, both with an interface declaring ``x(:)``, read past a
    two-element array).
    """
    if not dims:
        return False
    for dim in dims:
        bounds = dim if isinstance(dim, (list, tuple)) else [dim]
        if not bounds:
            return False
        last = bounds[-1]
        if isinstance(last, dict):
            last = last.get("value", last)
        if str(last).strip() != ":":
            return False
    return True


def iface_dummy_array_type(entry: Any, flags: Any = None) -> Any:
    """The ``CppArrayType`` an interface dummy's ARRAY declaration describes.

    An interface-bound call's callee has no signature in
    ``callee_signatures``, so the facts an array slot depends on — the
    ELEMENT type and the RANK — are the interface body's declaration
    (F2018 15.4.3.2).  Those are exactly the two fields a
    ``CppArrayType`` states, so the declaration is rendered into one here:
    every consumer that asks "is this dummy assumed-shape / what does its
    descriptor look like" then reads the SAME shape a declared callee's dummy
    would give it, rather than a per-call-site guess.

    The element type goes through ``type_mapping`` — the one mapping a
    declaration's type takes — so an interface dummy and a declared dummy of
    the same type spell the same element.  A text that does not map keeps the
    ``void`` placeholder, which fails loudly at the site instead of
    silently describing the elements as something else.

    The *flags* are the BUILD's type-mapping flags (``-r8`` makes a default
    REAL eight bytes wide), so the element type is the one the emitted
    declaration uses — an interface dummy must not describe its elements at a
    width the rest of the translation unit does not use.
    """
    from src.cpp_ir.cpp_types import (CppArrayType, CppFundamentalType,
                                      CppType)
    type_text = str((entry[1] if len(entry) > 1 else '') or '').strip()
    elem: CppType = CppFundamentalType("void", 0)
    if type_text and type_text.upper() != "CHARACTER":
        try:
            from src.ast_nodes import ScalarType
            from src.type_mapping import fortran_to_cpp_type, TypeMappingFlags
            mapped = fortran_to_cpp_type(ScalarType(base=type_text, kind=0),
                                         flags or TypeMappingFlags())
            if mapped is not None:
                elem = mapped
        except Exception:
            elem = CppFundamentalType("void", 0)
    rank = int(entry[2]) if len(entry) > 2 and entry[2] else 0
    return CppArrayType(element_type=elem, extents=[""] * max(rank, 1),
                        is_assumed_shape=True)


def iface_dummy_assumed_shapes(decl: Any) -> List[bool]:
    """Per-dummy "is this one ASSUMED shape", from an interface's declarations.

    ``decl`` is one entry of ``interface_param_types`` — the
    ``(name, type text, rank, optional, dims)`` list — so the answer is a
    property of the interface body and of nothing else.  A caller that holds
    the interface but no procedure of that name (a procedure POINTER
    variable or COMPONENT, a DEFERRED binding) reads it here rather than
    re-deciding which of its dummies gets a descriptor.
    """
    return [iface_dummy_dims_is_assumed_shape(entry[4] if len(entry) > 4
                                              else ())
            for entry in (decl or [])]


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


def iface_dummy_class_descriptor(type_text: str) -> bool:
    """Whether an interface dummy's declared type text is a FINITE polymorphic
    (``CLASS(t)``) dummy — so an actual bound to it crosses as the
    ``class_desc<T>`` two-word descriptor.

    ``CLASS(*)`` answers False: its descriptor is a different object
    (``f2c::poly``), the same split ``dummy_uses_class_descriptor`` states
    from the resolved dummy type.

    The TYPE TEXT is the authority here because an interface body's dummies
    have no ``HirParam`` of their own — ``proc_param_types`` is the parser's
    record of that body's declarations (F2018 15.4.3.2), which is exactly
    what a call through the interface binds its actuals by.
    """
    t = (type_text or '').strip().upper().replace(' ', '')
    return t.startswith('CLASS(') and t != 'CLASS(*)'


class InterfaceDummy:
    """A dummy of an ABSTRACT INTERFACE, as a call site binds actuals to it.

    A DEFERRED type-bound binding (``procedure(iface), deferred :: b``,
    F2018 R446) names no procedure of the code: the implementing procedure is
    chosen by the object's dynamic type at run time.  Its dummies are still
    fully declared — by the interface body — and a call site must associate
    its actuals by THAT declaration, or a polymorphic dummy receives the
    pointee where the callee reads a descriptor (measured:
    gap_dg_actual_array_offset_1's ``call v%copy(array((j+i)/2))``, whose
    interface dummy is ``class(myclass), intent(in)``; the actual crossed as
    ``target_object`` and the callee dereferenced the tag word of a plain
    ``mysortable``).

    This is a read-only VIEW of one ``proc_param_types`` entry, shaped like
    the ``HirParam`` the other dummy paths carry, so the predicates that ask
    a dummy about itself (``dummy_uses_class_descriptor``,
    ``dummy_is_unlimited_polymorphic``) answer for it without a second rule.
    """
    __slots__ = ('name', 'cpp_type', 'is_polymorphic', '_unlimited', 'rank',
                 'is_optional', 'is_alternate_return', 'is_value',
                 'is_proc_pointer', 'is_allocatable', 'is_f90_pointer',
                 'is_assumed_char')

    def __init__(self, name: str, type_text: str, rank: int = 0,
                 is_optional: bool = False) -> None:
        self.name = name
        self.rank = rank
        self.is_optional = is_optional
        t = (type_text or '').strip().upper().replace(' ', '')
        self._unlimited = t == 'CLASS(*)'
        self.is_polymorphic = t.startswith('CLASS(')
        self.cpp_type = None
        # Attributes a HirParam carries that the association predicates read.
        # An interface body's OPTIONAL/rank are already extracted by the
        # traversal; the rest have no representation here, and False is the
        # answer for a dummy that does not declare them.
        self.is_alternate_return = False
        self.is_value = False
        self.is_proc_pointer = False
        self.is_allocatable = False
        self.is_f90_pointer = False
        self.is_assumed_char = False


def interface_dummy_list(iface_param_types: Optional[Dict[str, Any]],
                         iface_name: str) -> List[Any]:
    """The dummies of interface *iface_name*, in declaration order.

    Empty when the interface is unknown to this run — the caller then keeps
    its own answer rather than associating on a guess.
    """
    entries = (iface_param_types or {}).get((iface_name or '').lower()) or []
    return [InterfaceDummy(name, text, rank, opt)
            for (name, text, rank, opt, _dims) in entries]
