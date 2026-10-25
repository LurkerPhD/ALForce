"""Fortran CALL ARGUMENT ASSOCIATION — what the callee's dummy declares.

F2018 15.5.2.4: an actual argument is associated with the dummy argument it
is written at (or NAMES, for ``dummy=value``), and the association is legal
only when the two agree in type and rank.  Tooling that reads a call
therefore reads the CALLEE, and this module is where each such question is
answered once:

* ``dummy_at`` — which dummy occupies an argument position;
* ``dummy_is_procedure`` — is that dummy declared ``procedure(iface)``, i.e.
  is the actual a code address rather than a value;
* ``procedure_dummy_actuals`` — the bare names a unit writes at such a
  position, which are therefore NOT variables of that unit.

The last one exists because the answer is a property of the CALL, never of
the name: the SAME name may be the actual of a ``procedure`` dummy in one
call and of an INTEGER dummy in another, in the same unit (gfortran:
``call take(xyz)`` is the procedure for ``procedure(iface) :: f`` and an
implicitly typed REAL value for ``integer :: v``, and it REJECTS the call
where the unit declares a variable of that name — ``Invalid procedure
argument``).  A unit-wide answer cannot exist, so nothing here is recorded
on a symbol; the module sits beside ``keyword_args.py``, applying the same
association rule to the same two layers.

Nothing here re-derives a declaration: the callees come from
``ctx.callee_signatures`` (CalleeSignaturePass) and the type-bound bindings
from ``build_struct_bindings`` — the authorities the ABI classifier, the
call lowering and the generic matcher already index by — and the
code-address test is ``cpp_type_identity``'s PROCEDURE identity, the same
predicate the matcher compares types with.
"""

from __future__ import annotations
from typing import Any, Dict, List, Optional, Sequence, Tuple

from src.hir.iface_dummies import interface_dummy_list
from src.hir.owning import descriptor_element_type


def callee_decl_is_fallback(callee_sig: Optional[Dict[str, Any]]) -> bool:
    """Whether this callee's declaration in THIS translation unit is the
    all-``void*`` fallback.

    ``ForwardDeclPass`` emits a fallback declaration for every callee that has
    no lowered definition in this conversion, and it types EVERY slot
    ``void*``.  A call site must therefore cast the slots whose natural C++
    type is not ``void*`` — the hidden CHARACTER length is an integer — or the
    declaration and the call disagree and the build fails ("invalid
    conversion from 'int' to 'void*'").

    Two callee shapes have no local definition, and both answer True: a name
    with no signature at all (an implicit-interface call), and a procedure of
    a NATIVE (unconverted) module — ``callee_signatures`` marks the latter
    ``external_module`` since CalleeSignaturePass began merging native-module
    signatures into that authority.  Keying only on the missing signature was
    correct while the native half was absent from the authority; the marker is
    what it became.
    """
    return not callee_sig or bool(callee_sig.get("external_module"))


def dummy_at(callee_signatures: Optional[Dict[str, Any]], callee_name: str,
             index: int) -> Optional[Any]:
    """The dummy occupying argument position *index* of *callee_name*.

    ``callee_signatures`` is keyed by procedure name and holds the VISIBLE
    parameter list (alternate-return placeholders already stripped) — the
    list ``CallABIClassifierPass`` and the call lowering index by.  ``None``
    when the callee is unknown (an implicit-interface call has no dummy list
    at all) or the position is past the last dummy (a legal surplus actual —
    gfortran "pushes all slots, callee reads by its own declared layout").
    """
    sig = (callee_signatures or {}).get(callee_name)
    if not sig:
        return None
    params = sig.get("params") or []
    if 0 <= index < len(params):
        return params[index]
    return None


def dummy_is_procedure(dummy: Any) -> bool:
    """Whether *dummy* is declared a PROCEDURE (so it takes a code address).

    ``procedure(iface) :: f`` is the declaration; its parameter is typed by
    the ABI's code-address placeholder rather than by any Fortran VALUE type.
    ``cpp_type_identity`` is the ONE place that placeholder is named as the
    procedure it stands for, so this asks it rather than testing the shape —
    the same predicate the generic matcher compares dummies and actuals with.
    """
    if dummy is None:
        return False
    from src.hir.type_identity import is_procedure_cpp_type
    return is_procedure_cpp_type(getattr(dummy, 'cpp_type', None))


def dummy_is_poly_array(dummy: Any) -> bool:
    """Whether *dummy* is a POLYMORPHIC ARRAY — ``class(t) :: a(:)``.

    Such a dummy binds the tag-carrying ARRAY descriptor
    (``f2c::poly_array<N>``), exactly as a ``class(*)`` array does: one
    dynamic type for the whole array (F2018 7.3.2.2), carried in the
    descriptor, so the callee's SELECT TYPE can ask it.  The question is
    asked of BOTH halves of the declaration — the polymorphic attribute (the
    parser records CLASS before normalizing the type-spec) and the rank (a
    scalar crosses as ``class_desc<T>``, a different object) — never inferred
    from a name or a shape.

    The predicate lives here, beside ``dummy_is_unlimited_polymorphic``,
    because the classifier and the lowering both decide from it which
    builder the call site uses.
    """
    if dummy is None or not getattr(dummy, 'is_polymorphic', False):
        return False
    from src.cpp_ir.cpp_types import CppArrayType
    return isinstance(getattr(dummy, 'cpp_type', None), CppArrayType)


def dummy_uses_class_descriptor(dummy: Any, callee_sig: Any) -> bool:
    """Whether an actual bound to *dummy* must cross as a CLASS descriptor.

    A dummy declared ``class(t)`` is POLYMORPHIC (F2018 R702), and a NATIVE
    (unconverted) module procedure receives such a dummy as the compiler's
    two-word ``{data, type_info}`` descriptor rather than as the object's
    address — the rule ``abi/arg_classes.py``'s ``class_descriptor`` names and
    ``runtime/f2c_class_desc.h`` implements.

    BOTH halves are the descriptor, and only its type-tag word differs: a
    converted callee's dummy is typed ``f2c::class_desc<T>`` by
    ``DeclResolutionPass`` (the tag IS what its SELECT TYPE guard reads), while
    a NATIVE callee is handed a null tag (see ``make_class_desc`` — the word
    is the compiler's own vtype slot there, and an alforce token in it would
    be read as one).  Both are still the same two-word descriptor by ADDRESS,
    which is what a native CALLER builds too, so the shape is right in either
    direction.

    A rank is what decides WHICH descriptor: this one is the SCALAR entity
    (word 0 is the object), while a ``class(t)`` ARRAY dummy associates with
    an array descriptor whose element type the container states — the same
    shape every other array dummy crosses as (F2018 15.5.2.4).  So the answer
    is read from the declarations — ``is_polymorphic`` from the dummy (the
    parser records CLASS before normalizing the type-spec), rank from the
    dummy's own resolved type — never inferred from a name or a shape.
    """
    if dummy is None or not getattr(dummy, 'is_polymorphic', False):
        return False
    # ``CLASS(*)`` is polymorphic too (F2018 R703), but its descriptor is a
    # DIFFERENT object: unlimited polymorphic has no declared type, so the
    # callee reads the value through ``f2c::poly``, which carries the dynamic
    # type among fields a ``class_desc<T>`` does not have (``data``/``type``/
    # ``len`` rather than ``data``/``type_info``).  Answering True here handed
    # a ``class_desc`` to a ``class(*)`` slot: a string actual then reached
    # the runtime as ``class_desc<const char(*)[4]>`` and failed to compile
    # ("invalid const_cast from 'const char (*)[4]' to 'const char**'",
    # gap_dg_unlimited_polymorphic_26).  The two shapes are told apart by the
    # same predicate the ``class(*)`` side already uses, so this function
    # answers only for the FINITE descriptor.
    if dummy_is_unlimited_polymorphic(dummy):
        return False
    t = getattr(dummy, 'cpp_type', None)
    if t is None:
        return True
    from src.cpp_ir.cpp_types import (CppArrayType, CppTemplateType,
                                      KIND_PTR_ARRAY)
    if isinstance(t, CppArrayType):
        return False
    if isinstance(t, CppTemplateType) and t.kind == KIND_PTR_ARRAY:
        return False
    return True


def dummy_is_unlimited_polymorphic(dummy: Any) -> bool:
    """Whether *dummy* is declared ``CLASS(*)`` (F2018 R703).

    Unlimited polymorphic has no declared type at all, so a call bound to it
    must hand over the value's DYNAMIC type: the runtime descriptor that
    carries it (``runtime/f2c_class_desc.h``).  The answer is a property of
    the DUMMY's resolved type (``type_mapping.unlimited_polymorphic_cpp_type``),
    never of a name or of the actual.
    """
    if dummy is None:
        return False
    # An ABSTRACT-INTERFACE dummy states this in its declaration's type text
    # and has no resolved C++ type to ask (see ``iface_dummies.InterfaceDummy``).
    if getattr(dummy, '_unlimited', None) is not None:
        return bool(dummy._unlimited)
    from src.cpp_ir.cpp_types import CppArrayType, is_poly_cpp_type
    t = getattr(dummy, 'cpp_type', None)
    if isinstance(t, CppArrayType):
        t = t.element_type
    return is_poly_cpp_type(t)


def passed_object_dummy(binding: Any,
                        params: Sequence[Any]) -> Optional[int]:
    """WHICH dummy of *params* the passed object binds to — the one authority.

    F2018 R447 gives each TYPE-BOUND binding its own ``pass-arg-spec``:
    ``procedure, pass(obj_last) :: b => p`` names the dummy of *p* that the
    passed object is associated with, and the omitted spec (a bare ``PASS``,
    or none at all) means the FIRST one.  ``NOPASS`` means the reference
    injects no object at all.  This is a property of the BINDING DECLARATION —
    not of the call, not of the name — so it is read once, here, and every
    consumer of "where does the object go" reads it from here:

    * ``binding_dummy_lists`` — which dummies the written actuals bind to;
    * ``passed_object_index`` — the same answer for a caller that holds the
      designator rather than the binding (``CallABIClassifierPass`` and the
      object-inserting lowering);
    * ``call_hir._bound_call_stmt`` / ``expr_hir._bound_call_args`` — the slot
      the synthesized object argument is INSERTED AT.

    Injecting at slot 0 regardless (the old convention) is wrong for every
    ``PASS`` that does not name the first dummy: the object lands in a
    written actual's dummy, that actual lands in another's, and the whole
    list is shifted.  It is not merely an ordering defect — the object's slot
    is the only one with no written actual, so the offset also decides which
    dummy the ABI classifier reads each actual's class from.

    ``params`` is the reached procedure's declared dummy list (the callee
    authority).  ``None`` means "no object is injected" — NOPASS, or a callee
    this conversion has no declaration for.  A ``pass-arg-spec`` naming a
    dummy *params* does not declare is not a position this rule can answer,
    and falls back to the default (position 0) rather than to no object: the
    binding declares one, and dropping it would shift every actual.
    """
    if binding is None or getattr(binding, 'nopass', False) or not params:
        return None
    named = (getattr(binding, 'pass_arg', '') or '').lower()
    if not named:
        return 0
    for i, p in enumerate(params):
        if (getattr(p, 'name', '') or '').lower() == named:
            return i
    return 0


def without_passed_object(params: Sequence[Any],
                          index: Optional[int]) -> List[Any]:
    """*params* as the reference WRITES it: the passed-object dummy removed.

    A type-bound reference never writes the passed-object dummy, so the
    written actuals associate with the REMAINING dummies in order (F2018
    15.5.2.4).  Removing position *index* — not simply the head — is what
    makes the association right for a ``PASS`` naming any other dummy.
    """
    items = list(params)
    if index is None or not (0 <= index < len(items)):
        return items
    return items[:index] + items[index + 1:]


def bound_binding_pairs(via: Any, struct_bindings: Dict[str, Any]
                        ) -> List[Tuple[Any, str]]:
    """``(binding, procedure)`` for every binding a type-bound designator names.

    One entry per (specific) binding, in the PROCEDURE spelling used by
    ``callee_signatures``.  A GENERIC binding names no single procedure
    (F2018 R751 lists SPECIFIC BINDING names), so each specific contributes
    its own binding — the one that carries ITS ``pass-arg-spec`` — paired
    with the procedure that binding is bound to.  ``via.bound_target``, once
    the dispatch has happened, narrows the list to the one that runs; the
    member name alone does not identify the type, and it never identifies the
    procedure.
    """
    member = (getattr(via, 'member', '') or '').lower()
    if not member:
        return []
    dispatched = (getattr(via, 'bound_target', '') or '').lower()
    pairs: List[Tuple[Any, str]] = []
    for _sname, table in (struct_bindings or {}).items():
        binding = table.get(member)
        if binding is None:
            continue
        if getattr(binding, 'target', ''):
            candidates = [(binding, binding.target)]
        else:
            candidates = [(table.get(g), getattr(table.get(g), 'target', ''))
                          for g in (getattr(binding, 'generics', None) or [])
                          if table.get(g) is not None]
        for spec, name in candidates:
            if not name:
                continue
            if dispatched and name.lower() != dispatched:
                continue
            pairs.append((spec, name))
    return pairs


def passed_object_index(via: Any,
                        callee_signatures: Optional[Dict[str, Any]],
                        struct_bindings: Dict[str, Any],
                        reached: str) -> Optional[int]:
    """The passed-object slot the procedure *reached* declares, or ``None``.

    The designator form of :func:`passed_object_dummy`, for a consumer that
    holds the reference rather than the binding: it resolves the binding(s)
    ``via`` names (``bound_binding_pairs``), keeps the one whose procedure is
    *reached*, and asks the callee authority for that procedure's dummy list.
    ``None`` is "no object is injected" — a NOPASS binding, a name that is not
    a binding of any declared type, or a callee with no declaration here.
    """
    lowered = (reached or '').lower()
    for binding, name in bound_binding_pairs(via, struct_bindings):
        if name.lower() != lowered:
            continue
        sig = (callee_signatures or {}).get(name)
        return passed_object_dummy(
            binding, list((sig or {}).get("params") or []))
    return None


def binding_dummy_lists(via: Any, index: int,
                        callee_signatures: Dict[str, Any],
                        struct_bindings: Dict[str, Any],
                        iface_param_types: Optional[Dict[str, Any]] = None
                        ) -> List[Optional[Any]]:
    """The candidate dummies for actual *index* of a TYPE-BOUND call.

    ``call o%g(a)`` records ``g`` on the call and the object as the access's
    own target (``called_via``), so the written actuals line up with the
    dummies AFTER the passed-object one (F2018 R447 — ``PASS(arg-name)``
    names which dummy that is, the omitted spec means the first, and NOPASS
    means there is none).  A GENERIC binding names several specifics and which
    one runs is decided by the arguments (F2018 15.5.2.4); until that dispatch
    has happened this returns one entry per specific, and the actuals' TYPES
    are then what decides — the matcher's question.

    Once the reference IS dispatched, however, exactly one specific runs and
    the association question must be asked of THAT procedure's dummies alone.
    ``via.bound_target`` (``hir.bindings``) is that answer — the one
    ExprTypeResolutionPass records on the designator (``_resolve_designator``)
    and the one the lowering emits from — so a reference that has one
    contributes a SINGLE candidate list.  Evidence from the siblings would be
    wrong evidence: a specific's ``procedure(iface)`` dummy at this position
    says nothing about an actual that binds to another specific's INTEGER
    dummy, and reading the merged list as "the dummies of this call" made every
    ordinary scalar actual of such a call look like a code address
    (``gap_generic_sibling_proc_dummy_scalar_actual``).

    ``bound_target`` is recorded while the designator is resolved, which is
    after the unit's PRE-typing consumers have run — the retraction of implicit
    locals (``ExprTypeResolutionPass._drop_procedure_actuals``) happens on the
    whole unit first, so it still sees the undecided candidate set here.  That
    is the honest state of the question at that point, not a claim that the
    dispatch is known everywhere.

    ``member`` names a binding of the object's OWN type, so only the binding
    that name resolves to contributes its dummies — a same-named binding of an
    unrelated type must not adopt a procedure name this reference's dispatch
    produced, and the ``bound_binding_pairs`` scan below is what says so.

    Two specifics of one generic are distinguishable by their actuals — that
    is what makes a generic a generic — so "two of them cannot disagree" is
    false in exactly the case that matters: one declaring a procedure dummy
    where another declares a value dummy.  The list is a candidate SET only
    while the dispatch is still open.
    """
    dummies: List[Optional[Any]] = []
    for binding, name in bound_binding_pairs(via, struct_bindings):
        sig = (callee_signatures or {}).get(name)
        if sig:
            params = list(sig.get("params") or [])
            written = without_passed_object(
                params, passed_object_dummy(binding, params))
            if 0 <= index < len(written):
                dummies.append(written[index])
            continue
        # A DEFERRED binding (F2018 R446) has no ``=> target``, so no callee
        # signature exists under any spelling — the implementing procedure is
        # chosen by the object's dynamic type at run time.  Its dummies are
        # still declared, by the ABSTRACT INTERFACE the binding names
        # (``binding.iface``), and the association must use them: without
        # this the actual bound to a ``class(t)`` interface dummy crossed as
        # the pointee and the callee read a descriptor out of it (measured:
        # gap_dg_actual_array_offset_1).
        iface = (getattr(binding, 'iface', '') or '').lower()
        if iface:
            iface_params = interface_dummy_list(
                iface_param_types or {}, iface)
            written = without_passed_object(
                iface_params, passed_object_dummy(binding, iface_params))
            if 0 <= index < len(written):
                dummies.append(written[index])
    return dummies


def bound_expr_actuals(reference: Any) -> Optional[List[Any]]:
    """The written actuals of the EXPRESSION form of a type-bound call, or None.

    ``x = o%name(a, b)`` is NOT a call node: the parser records it as a member
    access that carries the actuals in ``indices`` — exactly as ``o%arr(i)``
    carries subscripts — and ``ExprTypeResolutionPass`` records the procedure
    reached on ``bound_target``.  So the two spellings of one reference differ
    in WHERE the actuals live (``args`` on a call node, ``indices`` here) and
    in which node is the DESIGNATOR (``called_via``, or the member access
    itself); everything else about the reference — the callee, the
    passed-object dummy, the association — is one rule, and this is where a
    consumer asks which spelling it holds.

    ``None`` means "not this form": a call node (its actuals are ``args``), or
    a member reference that is no call at all.  A designator with EMPTY
    ``indices`` is the head of a CALL statement's designator (that statement's
    call node carries it) or a bare procedure reference, which calls nothing —
    hence ``[]`` is not a call either, and callers test the list's truth.

    A RANGE pair (``o%arr(i:j)``) can never be an actual argument, so it is
    dropped — the same filter the lowering (``expr_hir._bound_call_expr``) and
    the slot count (``hir.call_counts._count_indices``) apply.
    """
    if getattr(reference, 'args', None) is not None:
        return None                      # a call node — actuals ride on `args`
    if not (getattr(reference, 'bound_target', '') or ''):
        return None                      # not a type-bound reference
    from src.hir.nodes import HirExpr
    return [i for i in (getattr(reference, 'indices', None) or [])
            if isinstance(i, HirExpr)]


def proc_component_actuals(reference: Any,
                           proc_components: Any) -> Optional[List[Any]]:
    """The written actuals of a call through a PROCEDURE-POINTER COMPONENT.

    ``res = actual%boog(a)`` is a member access whose ``member`` names a
    component declared ``PROCEDURE(iface), POINTER`` (F2018 R741) — a third
    spelling of an indirect call beside the type-bound binding (whose
    ``bound_target`` is recorded) and the plain procedure pointer.  Its
    actuals ride on ``indices`` exactly as the type-bound expression form's
    do, and its CALLEE is the interface the component names, so the same
    association rule applies to them.

    ``None`` when the reference is not such a call: a call node (its actuals
    are ``args``), a designator with no subscripts, or a member the
    DECLARATION does not list as a procedure component.  The table is
    ``hir.bindings.build_struct_proc_components``'s — the same one the
    lowering reads, so the two spellings of "this member is a procedure
    pointer" cannot disagree.

    The struct name comes from the reference's own resolved type, which the
    type pass records on the node; a name-keyed scan of every struct would
    let a same-named component of an unrelated type answer.
    """
    from src.hir.nodes import HirExpr, HirMemberAccess
    if getattr(reference, 'args', None) is not None:
        return None
    if not isinstance(reference, HirMemberAccess):
        return None
    idx = [i for i in (getattr(reference, 'indices', None) or [])
           if isinstance(i, HirExpr)]
    if not idx:
        return None                      # not a call — a bare component ref
    member = (getattr(reference, 'member', '') or '').lower()
    if not member or not proc_components:
        return None
    base = getattr(reference, 'target', None)
    sname = struct_name_of_cpp_type(getattr(base, 'cpp_type', None))
    if sname is None:
        return None
    entry = (proc_components or {}).get(sname, {}).get(member)
    return idx if entry is not None else None


def struct_name_of_cpp_type(t: Any) -> Optional[str]:
    """The derived-type name a C++ type designates, containers unwrapped."""
    from src.cpp_ir.cpp_types import CppArrayType, CppNamedType
    while t is not None:
        if isinstance(t, CppArrayType):
            t = t.element_type
            continue
        inner = descriptor_element_type(t)
        if inner is t:
            break
        t = inner
    return t.name.lower() if isinstance(t, CppNamedType) else None


#: The per-argument ABI facts CallABIClassifierPass stamps on an actual.
#: It writes them onto the ``HirCallArg`` slot of a CALL statement, but the
#: EXPRESSION form of a type-bound reference has no wrapper to stamp — its
#: actuals are the member access's ``indices`` — so there it records them on
#: the expression node itself, and every consumer reads the pair duck-typed
#: (``getattr(a, 'arg_abi', '')``).  A lowering that REPACKS the actuals into
#: wrappers therefore has to carry these across, or a CHARACTER actual loses
#: its hidden length and a descriptor actual its descriptor (measured:
#: gap_dg_pr99602b's ``model%set(model%get_par_data_ptr("bar "))`` emitted
#: ``&"bar "`` with no length slot).
_ARG_ABI_FACTS = ("arg_abi", "char_len", "parenthesized", "by_val",
                  "poly_rank", "poly_assumed_rank")


def as_written_call_arg(actual: Any) -> Any:
    """The ``HirCallArg`` for an actual written at a type-bound reference.

    One actual, two carriers: a CALL statement holds ``HirCallArg`` slots
    (the classifier's home for the ABI class), while the expression form
    holds the bare expression nodes with the same facts set on them.  A
    caller that needs the SLOT SHAPE for both spellings — the lowering of a
    synchronized dynamic dispatch does, because it rebuilds the argument
    list with the passed-object inserted — asks here rather than converting
    the two carriers itself, so the facts cannot be dropped in one spelling
    and kept in the other.
    """
    from src.hir.nodes import HirCallArg
    if isinstance(actual, HirCallArg):
        return actual
    kw = {}
    for fact in _ARG_ABI_FACTS:
        val = getattr(actual, fact, None)
        if val:
            kw[fact] = val
    return HirCallArg(expr=actual, **kw)


def call_actual_dummies(call: Any, callee_signatures: Optional[Dict[str, Any]],
                        struct_bindings: Optional[Dict[str, Any]] = None,
                        iface_param_types: Optional[Dict[str, Any]] = None
                        ) -> List[List[Optional[Any]]]:
    """Per written actual of *call*, the dummy candidates it may bind to.

    One entry per actual argument, in source order; an entry lists every
    dummy the association rule could place that actual in (one for an
    ordinary call, one per specific for a type-bound generic).  Empty when
    the callee is unknown — an implicit-interface call has no dummies to
    consult, so its actuals keep whatever meaning the name has.

    The expression form of a type-bound reference reaches its dummies through
    the SAME rule as a call node: it is the designator itself (its
    ``bound_target`` names the procedure, its binding carries the
    ``pass-arg-spec``), so ``binding_dummy_lists`` is asked of *call* — see
    ``bound_expr_actuals``.  Without this the expression form answered "no
    dummies" for every actual (a member access has no ``args``), which is how
    a :class:`descriptor` actual crossed as a plain scalar there.
    """
    written = bound_expr_actuals(call)
    if written is not None:
        return [binding_dummy_lists(call, i, callee_signatures or {},
                                    struct_bindings or {},
                                    iface_param_types)
                for i in range(len(written))]
    callee = (getattr(call, 'name', '') or '').lower()
    via = getattr(call, 'called_via', None)
    out: List[List[Optional[Any]]] = []
    for i, a in enumerate(getattr(call, 'args', None) or []):
        if via is not None:
            out.append(binding_dummy_lists(via, i, callee_signatures or {},
                                           struct_bindings or {},
                                           iface_param_types))
        else:
            out.append([dummy_at(callee_signatures, callee, i)])
    return out
