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


def member_base_is_polymorphic(target: Any, lookup: Any,
                               rendered_as: Optional[str] = None) -> bool:
    """Whether a member access's TARGET designates a POLYMORPHIC entity.

    ``class(t) :: x`` is the tag-carrying descriptor ``f2c::class_desc<t>``,
    whose components are the DECLARED type's (F2018 7.5.1) — reached through
    the descriptor's ``data``, never through a member of the descriptor
    itself.  Every renderer of ``x%c`` therefore has to make the same
    decision, and it has two independent sources for it:

    * the target NODE's resolved ``cpp_type`` — present once
      ``ExprTypeResolutionPass`` has typed it, and for any base reached
      through an already-typed expression (a SELECT TYPE view, an element of
      a polymorphic array);
    * the SYMBOL's ``is_polymorphic`` flag — the declaration's own fact
      (``ast_to_hir``), which is the one that survives when the node carries
      no type.  It is needed as well as the type because ``CLASS(t)`` and
      ``TYPE(t)`` state the same declared type NAME — only the attribute
      says which object the entity becomes.

    Two renderers asked this question and read different halves: the
    declaration renderer (``hir.dim_expr``) read both, and the expression
    renderer (``lowering.expr_hir._lower_member_access``) read only the
    node's type.  One function then, in ``src/hir/``, because the two sit in
    layers that may not import each other (the same reason as the rest of
    this module).

    THE SCOPE IS THE AUTHORITY.  When a *lookup* is supplied it is the symbol
    table of the scope the reference is being RENDERED IN, and a name it
    cannot resolve is not that scope's object at all — so the answer is
    False and the node's ``cpp_type`` is not consulted.  That ordering
    matters for a CROSS-SCOPE rendering: an array-valued function's result
    extent is written in the CALLEE's scope (``dimension(self%n)`` with
    ``class(t) :: self``) and rendered at the CALL SITE, where ``self`` has
    been substituted by the actual the caller bound to it.  Reading the
    node's type there applied the CALLEE's descriptor reach to the CALLER's
    object, emitting ``data.data->n_foo_s`` for a concrete ``type(data_t)``
    actual (measured: gap_dg_pr92586).  A base that reaches here as a
    non-name (a nested member access, an element) has no symbol to look up
    and keeps the type test, which is the only statement it has.

    THE NODE'S OWN TYPE WINS.  ``ExprTypeResolutionPass`` types a reference
    in the scope it is WRITTEN in, so the node's ``cpp_type`` already reflects
    a SELECT TYPE branch's typed view (F2018 11.1.3 re-binds the associate
    name, and the bound reference is the guard's concrete type there).  Asking
    the SYMBOL table first would answer for the SELECTOR instead and put a
    ``.data`` reach on the typed view — the symbol is the declaration's fact
    about the OBJECT, not about a name that the construct has re-bound.  The
    symbol is therefore read only when the node carries no type at all, which
    is the case a declaration renderer has (it walks the HIR, not a typed
    expression).

    ``rendered_as`` is the C++ text the base will be SPELLED as, when that is
    not simply its own name.  That happens for a SUBSTITUTION: an
    array-valued result's extent is written against the CALLEE's dummies and
    rendered at the CALL SITE with each dummy replaced by the actual bound to
    it, so the text may also be an EXPRESSION (``self.data->foo(ith)``).  The
    object being reached is then the CALLER's, and only this table describes
    it — the callee's declared ``class(t)`` dummy does not.  Answering from
    the node's type there applied the callee's descriptor reach to the
    caller's object (measured: gap_dg_pr92586, ``data->n_foo_s`` for a
    ``type(data_t)`` actual).
    """
    name = (getattr(target, 'name', '') or '').lower()
    if rendered_as is not None and rendered_as != name:
        # Ask about the SUBSTITUTE, never the original name: the emitted text
        # is a different object, and the original name is the CALLEE's (which
        # may share a spelling with a caller-scope variable that is a
        # different entity altogether).  A substitute that is not an
        # identifier — ``self.data->foo(ith)`` — cannot be found and needs no
        # reach here: its own lowering already chose one.
        sym = lookup(rendered_as.lower()) if lookup is not None else None
        if sym is None:
            return False
        return bool(getattr(sym, 'is_polymorphic', False)) \
            or is_polymorphic_descriptor(getattr(sym, 'cpp_type', None))
    node_type = getattr(target, 'cpp_type', None)
    if node_type is not None:
        return is_polymorphic_descriptor(node_type)
    if lookup is not None and name:
        sym = lookup(name)
        if sym is not None:
            return bool(getattr(sym, 'is_polymorphic', False)) \
                or is_polymorphic_descriptor(getattr(sym, 'cpp_type', None))
    return False


def selector_is_pointer(selector: Any, lookup: Any,
                        member_is_pointer: Any = None) -> bool:
    """Whether a construct SELECTOR has the POINTER attribute.

    This decides WHAT the associate name is associated with, and it is not a
    detail: F2018 19.5.1.6 — "If a selector has the POINTER attribute, it
    shall be associated; the associate name is associated with the TARGET of
    the pointer and does not have the POINTER attribute."  An associate name
    bound to the selector OBJECT therefore tracks the pointer, so a later
    ``p => other`` re-points it too; one bound to the TARGET keeps denoting
    what was designated at construct entry.  Measured (gap_dg_pr88688): the
    program re-points ``tp%ptr`` between the selector and the use, and the
    associate name followed the re-association, so ``i`` kept 3 and ``j``
    became 7 — gfortran reports the opposite, and the standard says why.

    The question is about the DECLARATION, never the resolved expression
    type: a reference to a pointer denotes its pointee, so the value type of
    ``p`` and of a plain object of the same type are identical.

    ``lookup(name)`` reaches the symbol table for a named selector.  A
    member-chain selector (``x%comp``) has no symbol of its own — its
    declaration is the component statement — so the caller supplies
    ``member_is_pointer(base, member)``, which answers about the base
    DESIGNATOR the reference spells.  Answers False when the declaration
    cannot be reached: an unknown object is not a pointer, and the caller
    keeps the plain association rather than acting on a guess.
    """
    from src.hir.nodes import HirMemberAccess, HirVariable

    if isinstance(selector, HirVariable):
        sym = lookup(selector.name.lower()) if lookup is not None else None
        return bool(sym is not None
                    and getattr(sym, 'is_f90_pointer', False))
    if isinstance(selector, HirMemberAccess) and member_is_pointer is not None:
        return bool(member_is_pointer(getattr(selector, 'target', None),
                                      getattr(selector, 'member', '') or ''))
    return False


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


def declaration_shape_type(t: Any, is_dummy_here: bool,
                           own_param_type: Any = None) -> Any:
    """*t* as the type a DECLARATION of the current procedure may state.

    An ASSUMED-SHAPE array is a property of a DUMMY (F2018 8.5.8.2: the
    shape comes from the caller), so it and "is a dummy of THIS procedure"
    are the same fact stated twice.  An ENTRY's declaration block is the
    parent unit's and ``hu.params`` is shared by every entry, so both
    directions of that mismatch occur and each needs the OTHER spelling:

    * a name this procedure does NOT take as a dummy but whose type says
      assumed shape — the type describes a SIBLING entry's dummy, and for
      this scope the object is a local of that shape: the owning descriptor,
      which always exists and starts unallocated.  The assumed-shape spelling
      is a reference bound to the caller's descriptor and cannot be
      constructed at all, so leaving it emits an initializer it has no
      constructor for (``b(0)``, "no matching function for call to
      f2c::fortran_array<int, 1>::fortran_array(int)").
    * a name this procedure DOES take as a dummy, whose inherited type states
      a DEFERRED shape (``:`` on a local ALLOCATABLE — the parent was lowered
      as an owning object).  ``own_param_type`` is the real signature's own
      answer, and it is used, because the parameter's representation is
      decided by the ABI, not by the block it was declared in.

    Both producers ask THIS function — an ENTRY's inherited-param pass and
    the parent body's declaration loop — so a declaration and the object it
    initializes cannot be spelled by two different rules.

    *is_dummy_here* is the caller's answer to "is this name a dummy of the
    procedure being declared", read from that scope's own dummy list — never
    from the shared ``hu.params``, which is exactly the set that is wrong
    here.  Measured: gap_dg_entry_3 (``foo``'s ``b`` and ``bar``'s ``a``,
    the two directions of one defect).
    """
    from src.cpp_ir.cpp_types import CppArrayType
    if not isinstance(t, CppArrayType):
        return t
    if is_dummy_here:
        if own_param_type is not None:
            return own_param_type
        return t
    if t.is_assumed_shape:
        from dataclasses import replace
        return replace(t, is_assumed_shape=False, owning_descriptor=True)
    return t
