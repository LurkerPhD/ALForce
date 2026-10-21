"""Owning-descriptor authority for scalar POINTER / ALLOCATABLE names.

A scalar with the POINTER or ALLOCATABLE attribute is not a value: it is a
DESCRIPTOR that may or may not hold an element, and the Fortran the program
writes about it (``ALLOCATE``/``DEALLOCATE``/``ALLOCATED``/``NULLIFY``,
``p => target``, ``e%component``) is the descriptor's own state.  The C++
representation is therefore selected once, by ``DeclResolutionPass``, and
recorded on the symbol table; every other layer READS it from there.

Three layers need to ask the same question — "is this name a scalar whose
storage is owned by a descriptor, so the symbol table's type (not the
declaration's element type) is the one to use?":

* ``ParamTypeResolutionPass`` types a dummy argument,
* ``lowering.stmt_hir._decl_resolve_cpp_type`` types a body declaration,
* ``DeclResolutionPass._wrap_scalar_allocatable_types`` decides what to
  record in the first place.

They must agree, or a unit declares the bare element and then uses descriptor
operations on it.  The predicate lives here, in ``src/hir/``, because these
consumers sit in different layers that may not import each other — the same
reasoning that put the unit-PARAMETER authority in ``src/hir/params.py``.
"""

from __future__ import annotations

from typing import Any, Optional


def is_scalar_owning_descriptor(sym: Any) -> bool:
    """True when *sym* is a SCALAR object whose storage a descriptor owns.

    Scalar only.  An ARRAY with either attribute is owned by its array
    container (``f2c::arr`` / the native-descriptor mirror), which the array
    path already selects, so answering True here would put an array behind a
    scalar descriptor.  A Cray pointee is excluded: it aliases storage the
    program never allocated, and its own fixup pass owns the representation.
    """
    if sym is None:
        return False
    if getattr(sym, "is_array", False):
        return False
    if getattr(sym, "is_cray_pointee", False):
        return False
    return bool(getattr(sym, "is_allocatable", False)
                or getattr(sym, "is_f90_pointer", False))


def owning_descriptor_type(sym: Any) -> Optional[Any]:
    """The descriptor CppType recorded for *sym*, or None when it has none.

    The single reading of ``is_scalar_owning_descriptor`` plus the type — so
    a consumer cannot test the predicate and then read the wrong field (or
    forget the type-is-set guard) in a way the other consumers do not.
    """
    if not is_scalar_owning_descriptor(sym):
        return None
    return getattr(sym, "cpp_type", None)


def is_polymorphic_descriptor(t: Any) -> bool:
    """Whether *t* is a POLYMORPHIC descriptor — ``class(*)`` or ``class(t)``.

    Both carry the entity's run-time DYNAMIC type: ``f2c::poly`` for the
    unlimited form (no declared type at all) and ``f2c::class_desc<T>`` for
    the finite one (a declared type plus the dynamic type that refines it).
    They are the two shapes a SELECT TYPE guard can dispatch on
    (``runtime/f2c_class_desc.h``), so every layer that asks "can this
    selector's dynamic type decide a guard?" answers this question once.
    """
    from src.cpp_ir.cpp_types import CppArrayType, CppTemplateType, \
        KIND_CLASS_DESC, is_poly_cpp_type
    if isinstance(t, CppArrayType):
        return is_polymorphic_descriptor(t.element_type)
    return is_poly_cpp_type(t) or (
        isinstance(t, CppTemplateType) and t.kind == KIND_CLASS_DESC)


def selector_entity_type(selector: Any,
                         lookup: Any) -> Any:
    """The SELECTOR's DECLARED type, descriptor included, for a guard.

    A SELECT TYPE guard is a question about the selector's ENTITY type and
    its run-time dynamic type (F2018 11.1.3.3), so it must read the
    declaration, not the VALUE a reference denotes.  For a scalar
    POINTER/ALLOCATABLE the two differ on purpose: a reference to it denotes
    the pointee, while the descriptor is what carries the declared and the
    dynamic type.  ``lookup(name)`` reaches the symbol table, which is the
    declaration's own record — supplied by the caller because the two layers
    that ask (``passes.expr_type_resolution`` and ``lowering.stmt_hir``)
    resolve names through their own accessors.
    """
    t = getattr(selector, 'cpp_type', None)
    if is_polymorphic_descriptor(t):
        return t
    name = (getattr(selector, 'name', '') or '').lower()
    if not name:
        return t
    sym = lookup(name)
    st = getattr(sym, 'cpp_type', None)
    if st is not None and is_polymorphic_descriptor(st):
        return st
    return t



def descriptor_element_type(t: Any) -> Any:
    """The element a wrapper CppType holds, or *t* itself.

    ``f2c::scalar_ptr<T>``, ``ptr_array<T>`` and ``f2c::fortran_array<T, N>``
    are containers whose MEMBER CHAIN continues in ``T``: ``error%stat``
    reaches the pointee's component, ``ep(1)%elem_val`` the element struct of
    an array member.  Reading it from the type's own structured
    ``element_type`` slot — never by parsing the rendered template name —
    is what keeps the pass side and the lowering side from disagreeing about
    where that chain continues.

    Lives here, with the rest of the descriptor facts, because BOTH
    ``passes/expr_type_resolution`` and ``lowering/expr_hir`` need it and may
    not import each other; a copy in each is the drift this module exists to
    prevent (rule #8: one traversal in ``src/hir/``).
    """
    from src.cpp_ir.cpp_types import CppTemplateType
    if isinstance(t, CppTemplateType) and t.element_type is not None:
        return t.element_type
    return t


def is_assumed_shape_decl(sym: Any) -> bool:
    """Whether a ``:`` dimension on *sym* is an ASSUMED shape, not a deferred one.

    F2018 8.5.8.3 makes a colon-shaped DUMMY take its bounds from the actual
    argument; 8.5.8.5 makes the same colon on an ALLOCATABLE/POINTER object a
    DEFERRED shape that the object's own ALLOCATE sets.  The two select
    different C++ objects — an assumed shape crosses the ABI as the
    compiler's array descriptor, while a local deferred shape is the local
    container (``f2c::arr``, or the owning descriptor when
    ``owning_descriptor`` already says so) — and ``abi.types.type_to_string``
    reads ``CppArrayType.is_assumed_shape`` to choose between them.

    ``array_layout`` reports the colon as "assumed shape" because that is
    what it means on the declarations it was written for; every pass that
    records the flag therefore asks this predicate, so a local ALLOCATABLE
    is never spelled as a descriptor it is not (measured:
    ``character(len=10), allocatable :: xx(:)`` was declared
    ``f2c::array<f2c::fstring<10>, 1, f2c::abi> xx(0)`` — the descriptor
    ctor takes no extent, gap_dg_char_expr_3).

    Lives here, beside the other declaration-attribute facts, because three
    passes record the flag and may not import each other (rule #8).
    """
    if sym is None:
        return True  # an expression type, not a declaration — no attribute
    if getattr(sym, 'is_dummy', False):
        return True
    return not (getattr(sym, 'is_allocatable', False)
                or getattr(sym, 'is_f90_pointer', False))
