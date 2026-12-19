"""
ABI argument wrapping for call lowering.

Maps Fortran ABI classifications to CppIR expression wrappers.
This is the ONLY place that knows how to wrap a lowered expression
for the target calling convention — lowering modules delegate here
rather than inlining ABI decisions.

Architecture audit N-4: extracted from ``src/lowering/call_hir.py``.
"""

from __future__ import annotations
from typing import TYPE_CHECKING, Any, List, Optional, Tuple

if TYPE_CHECKING:
    from alforce.abi.target import AbiTarget

from alforce.abi.arg_classes import require_arg_abi
from alforce.abi.calling import char_array_elem_len, char_array_runtime_elem_len
from alforce.cpp_ir.expressions import (
    CppExpression, CppDataRef, CppAddrOf, CppF2CArg, CppBinaryOp,
    CppReinterpretCast, CppVariableRef, CppLiteral,
    CppFunctionCall, CppMethodCall, CppStringLiteral,
    CppSliceRef, CppSubstringRef, is_one_literal,
    CppStaticCast,
)
from alforce.cpp_ir.nodes import CppStatement, CppVarDecl, CppExprStmt
from alforce.cpp_ir.cpp_types import (CppFundamentalType, CppPointerType,
                                  CppReferenceType, CppType,
                                  is_numeric_fundamental_cpp_type,
                                  is_scalar_descriptor_type)
from alforce.type_mapping import fstring_type_name
from alforce.pipeline_utils import PipelineError
from alforce.abi.types import type_to_string


def pack_descriptor_slice(arg_expr: CppExpression) -> CppExpression:
    """Pack a native-Fortran descriptor slice for ABI passing.

    A non-contiguous section of a USE-imported module ALLOCATABLE/POINTER
    array lowers to ``slice_view`` — a writeable view with NO ``data()``
    member.  Passed as an actual argument, Fortran packs the section into
    a contiguous temporary (copy-in); ``to_arr()`` materializes that
    temporary in the same column-major element order the dummy expects,
    so ``f2c_arg`` can hand its data buffer to the callee (mirror of the
    ``f2c::arr`` slice_proxy path, which already exposes ``data()``).
    ``raw_array`` slices return a contiguous ``f2c::arr`` already and are
    left untouched, as are all non-slice expressions.  So is an explicit-shape
    module array's section, whether the emitter declares the array as a bare C
    array (``raw_array``, a contiguous ``f2c::arr``) or as ``f2c::farrs``
    (inline storage — a contiguous section is a NON-OWNING view with
    ``data()``): only a NATIVE descriptor's section is a ``slice_view`` that
    needs materializing, which is what ``descriptor_slice`` marks.  Keying on
    ``module_name`` instead copied the ``farrs`` view too, so the callee's
    write-back landed in the temporary and was discarded
    (gap_module_array_slice_out_arg).
    """
    if isinstance(arg_expr, CppSliceRef) and arg_expr.descriptor_slice:
        return CppMethodCall(target=arg_expr, method="to_arr", args=[])
    if isinstance(arg_expr, CppSliceRef) \
            and any(r.step for r in arg_expr.slices):
        # A STRIDED section of an owning ``f2c::arr``.  Fortran passes the
        # section's own elements in array-element order (F2018 15.5.5.2
        # copy-in), while ``.data()`` is the PARENT's storage at the
        # section's first element — the callee then reads the parent's run.
        # ``to_arr()`` is the one materialization hook here too.
        return CppMethodCall(target=arg_expr, method="to_arr", args=[])
    return arg_expr


def class_descriptor_arg(arg_expr: CppExpression, int_width: int,
                         real_width: int, tagged: bool = False,
                         actual_cpp_type: Optional[CppType] = None,
                         dynamic_type_tag: Optional[str] = None
                         ) -> CppExpression:
    """Wrap an actual bound to a POLYMORPHIC (``class(t)``) dummy.

    Every supported compiler passes such a dummy to a NATIVE module procedure
    as a ``{data, type_info}`` descriptor rather than as the object's address
    (``abi/arg_classes.py``'s ``class_descriptor``; the layout and the reason
    for it are in ``runtime/f2c_class_desc.h``).  ``f2c::make_class_desc``
    builds that descriptor, and the ``is_abi_descriptor`` trait makes
    ``f2c_arg`` hand over the descriptor's ADDRESS — a temporary whose
    lifetime is the full call expression, exactly as a native caller's own
    stack descriptor.

    ``tagged`` selects the builder for a CONVERTED callee: its dummy is
    ``f2c::class_desc<T>`` and its SELECT TYPE reads the actual's DYNAMIC type
    from the tag word.  The untagged form leaves that word null, because for a
    native callee it is the compiler's own vtype slot.

    An actual that ALREADY IS that descriptor (a ``class(t)`` variable being
    forwarded) crosses as ITSELF: the callee denotes the caller's object
    (F2018 15.5.2.4), so a freshly built descriptor would be a copy, and a
    statement the callee executes on it (MOVE_ALLOC, an assignment) would be
    lost.

    One function so the two call forms (a CALL statement's wrapper and an
    expression-form call's) cannot spell the runtime helper differently.
    """
    from alforce.abi.names import (class_descriptor_make_fn_name,
                               class_descriptor_make_tagged_fn_name,
                               class_descriptor_make_parent_fn_name)
    if _is_finite_polymorphic_descriptor(actual_cpp_type):
        return CppF2CArg(inner=arg_expr, int_width=int_width,
                         real_width=real_width)
    if dynamic_type_tag:
        # The address is a PARENT part while the dynamic type is the whole
        # actual's (F2018 15.5.2.4) — see ``make_class_desc_parent``.  The
        # tag is stated by the lowering that knows both objects; a call site
        # that knows only one of them takes the builders below, where the
        # two coincide.
        return CppF2CArg(
            inner=CppFunctionCall(name=class_descriptor_make_parent_fn_name(),
                                  args=[arg_expr,
                                        CppLiteral(value=dynamic_type_tag)]),
            int_width=int_width, real_width=real_width)
    _fn = (class_descriptor_make_tagged_fn_name() if tagged
           else class_descriptor_make_fn_name())
    return CppF2CArg(
        inner=CppFunctionCall(name=_fn, args=[arg_expr]),
        int_width=int_width, real_width=real_width)


def _stated_extents(dummy_extents: Optional[List[str]]) -> List[str]:
    """The extents a dummy's declaration actually STATES.

    An assumed-size dummy's last extent is the placeholder ``"*"`` and an
    assumed-shape one states none; neither is an expression the descriptor
    slot can take, and both mean "bounded by the ACTUAL".  Reading the raw
    list as "the dummy states a shape" is what makes a declared extent and a
    placeholder look alike, so the filter lives here rather than at each of
    the three sites that ask.
    """
    return [e for e in (dummy_extents or [])
            if str(e).strip() not in ("", "*", "0")]


def _is_whole_array_designator(arg_expr: CppExpression) -> bool:
    """Whether a rendered ACTUAL denotes the caller's own array storage.

    ``poly_descriptor_arg`` has to decide between a NON-OWNING view (a
    designator: the callee's writes must reach the caller's elements,
    F2018 15.5.2.4) and a COPY-IN (a value: an array constructor or a
    function result, 15.5.5.2).  Reading the FORTRAN type is not enough for
    that: an ``HirArrayRef`` is typed as its ELEMENT, so a whole-array
    designator and a scalar element look the same there, and asking the C++
    ``CppArrayType`` missed every section whose spelling produced a
    ``slice_view``.

    The rendered C++ object answers it directly: a container or a section
    VIEW is an lvalue over the storage, while an expression the lowering
    materialized is a temporary.  ``CppVariableRef`` covers both the plain
    container and the copy-in temporary the caller declared — which is why
    the caller's own temporary is handed here as a NAME and reaches the view
    path, where the section's ``to_arr()`` / ``slice_view`` still denotes the
    storage it was built from.
    """
    from alforce.cpp_ir.expressions import (CppVariableRef as _VR,
                                        CppMemberAccess as _MA,
                                        CppArrayRef as _AR,
                                        CppFortranArrayRef as _FAR,
                                        CppDeref as _DR)
    return isinstance(arg_expr, (_VR, _MA, _AR, _FAR, _DR))


def poly_descriptor_arg(arg_expr: CppExpression,
                        actual_cpp_type: Optional[CppType],
                        int_width: int, real_width: int,
                        poly_rank: int = 0,
                        assumed_rank_dummy: bool = False,
                        dummy_bounds: Optional[List[str]] = None,
                        dummy_extents: Optional[List[str]] = None
                        ) -> CppExpression:
    """Wrap an actual bound to a ``CLASS(*)`` dummy of a CONVERTED callee.

    Unlimited polymorphic has no declared type, so the callee can only read
    the value through the DYNAMIC type its descriptor carries.  This builds
    that descriptor from the actual's own declared type — the tag's spelling
    is ``type_mapping.poly_tag_for_cpp_type``'s, the same table a SELECT TYPE
    guard reads, so the producer and the consumer cannot disagree.

    The descriptor is an rvalue temporary; ``f2c_arg`` hands over its ADDRESS
    (the ``is_abi_descriptor`` overload), and it lives until the end of the
    full call expression — exactly like a native caller's stack descriptor.
    """
    from alforce.abi.names import (poly_pack_fn_name, poly_array_view_fn_name)
    from alforce.cpp_ir.cpp_types import CppArrayType
    from alforce.type_mapping import poly_tag_for_cpp_type
    if isinstance(actual_cpp_type, CppArrayType) \
            and _is_poly_descriptor(actual_cpp_type) \
            and not _stated_extents(dummy_extents):
        # An ARRAY actual that IS the descriptor already (a ``class(*)`` or
        # ``class(t)`` array being forwarded, a polymorphic function result,
        # a section of one): it crosses as itself — its own tag and shape
        # travel with it, and a wrapper around it would be a descriptor of a
        # descriptor.
        #
        # This is only the right answer when the DUMMY states no shape of its
        # own.  An EXPLICIT-shape dummy associates only as many elements as
        # its declaration names (F2018 15.5.2.4), so forwarding the actual's
        # descriptor hands the callee the CALLER's extent — its ``x(n)`` then
        # walks the wrong number of elements (measured: gap_dg_class_dummy_11,
        # whose ``d4`` forwards its ``a(*)`` to ``d3``'s ``x(n)``: the caller
        # had 7 elements, the bound is 6, and all 7 were negated).  With an
        # extent to state, the descriptor is rebuilt below over the actual's
        # storage, exactly as it is for a non-descriptor actual.
        return CppF2CArg(inner=arg_expr, int_width=int_width,
                         real_width=real_width)
    if _is_poly_descriptor(actual_cpp_type) and not poly_rank:
        # A SCALAR descriptor actual being forwarded: same rule.
        return CppF2CArg(inner=arg_expr, int_width=int_width,
                         real_width=real_width)
    parsed = poly_tag_for_cpp_type(actual_cpp_type)
    if parsed is None:
        # A scalar POINTER/ALLOCATABLE actual: the VALUE it denotes is its
        # pointee (F2018 15.5.2.4 — the dummy associates with the target),
        # and the descriptor carries that value's dynamic type.  The runtime
        # already stores a ``scalar_ptr`` source as its pointee's value
        # (``poly_elem``), so only the TAG needs the element type here.
        # Without it a defined assignment whose value is an ALLOCATABLE
        # function result refused the reference outright (measured:
        # gap_dg_pr114012's ``i = neg(i)``, "no dynamic-type tag for
        # f2c::scalar_ptr<custom_int>").
        from alforce.cpp_ir.cpp_types import is_scalar_descriptor_type
        if is_scalar_descriptor_type(actual_cpp_type):
            _elem = getattr(actual_cpp_type, 'element_type', None)
            if _elem is not None:
                parsed = poly_tag_for_cpp_type(_elem)
    if parsed is None:
        raise PipelineError(
            "cannot build a CLASS(*) descriptor for an actual whose type has "
            f"no dynamic-type tag ({type_to_string(actual_cpp_type) if actual_cpp_type else 'unknown'})")
    tag_expr, _kind = parsed
    rank = poly_rank or (len(actual_cpp_type.extents)
                         if isinstance(actual_cpp_type, CppArrayType) else 0)
    if not rank:
        # An ASSUMED-RANK dummy states no rank, so ``poly_rank`` is 0 there.
        # What crosses is still decided by the ACTUAL: a SCALAR is its own
        # boxed value (below), but an ARRAY is a descriptor over its storage
        # — and with no rank stated, the assumed-rank form the callee binds
        # (``poly_array<0>``, the header-carrying one) is the right shape.
        # Measured: gap_dg_assumed_rank_21's ``sel_rank3(get_tuple(x))``,
        # whose by-value ``tuple`` result was handed to the ARRAY builder.
        if isinstance(actual_cpp_type, CppArrayType):
            call = CppFunctionCall(
                name=f"{poly_array_view_fn_name()}<0>",
                args=[arg_expr, CppLiteral(value=tag_expr)])
            return CppF2CArg(inner=call, int_width=int_width,
                             real_width=real_width)
    if rank:
        # An EXPLICIT-shape dummy states its OWN extent, and that bound is the
        # callee's (F2018 15.5.2.4: the dummy associates only as many elements
        # as its declaration names), so it travels with the descriptor in
        # either arm.  ``poly_array_view`` and ``make_poly_array`` both take
        # it as their LAST argument, after the lower bounds and the element
        # length, which is why the argument list is built once here.
        # The parameter order is (src, tag, lbs, elen, extents), so filling
        # the extent slot means stating the ELEMENT LENGTH too — skip it and
        # an extent lands in ``elen`` (measured: a narrowing warning and a
        # "no matching function" on the rank-3 spelling).  ``POLY_LEN_FROM_VALUE``
        # is the runtime's own "take the value's length", which is what an
        # ordinary dummy wants, so it is the sentinel passed here.
        _tail: List[CppExpression] = []
        if dummy_bounds:
            _tail.append(CppLiteral(value="{" + ", ".join(
                f"static_cast<ptrdiff_t>({b})" for b in dummy_bounds) + "}"))
        # An ASSUMED-SIZE dummy's last extent is the placeholder ``"*"`` (and
        # an assumed-shape one states no extent at all), and neither is an
        # expression this slot can take: such a dummy is bounded by the
        # ACTUAL, which is exactly what the descriptor already says.
        dummy_extents = _stated_extents(dummy_extents)
        if dummy_extents:
            if not dummy_bounds:
                _tail.append(CppLiteral(value="{}"))
            _tail.append(CppLiteral(value="{" + ", ".join(
                f"static_cast<ptrdiff_t>({e})" for e in dummy_extents) + "}"))
            # The trailing ``true`` selects the EXTENT-ONLY overload, which
            # keeps the runtime's element-length sentinel on ITS side — the
            # full form's order is (lbs, elen, extents), and a lowering site
            # may not spell a runtime constant (Invariant 2).
            _tail.append(CppLiteral(value="true"))
        if isinstance(actual_cpp_type, CppArrayType) or _is_whole_array_designator(arg_expr):
            # A WHOLE array: a NON-OWNING descriptor over the actual's own
            # storage — an assumed-shape dummy denotes the actual's elements,
            # so a write through the branch must land on them (F2018 15.5.2.4).
            #
            # The ARRAY-ness is not always in ``actual_cpp_type``: an
            # ``HirArrayRef`` is typed as its ELEMENT (the program is about
            # element extent, which is why ``size(a,1)`` needs the container
            # not the element type).  Reading only the C++ type therefore
            # asked for a COPY-IN of a whole array section, and the callee's
            # writes landed in the discarded temporary — the caller's section
            # came back unchanged (measured: gap_dg_class_dummy_11's
            # ``call d1(td(3:1:-1,9:1:-1), np3)``, whose 27 elements were
            # never assigned while the 1-D sections beside it worked).  The
            # RENDERED form settles it: a whole-array designator is the
            # container or a ``slice_view`` over it, and both are lvalues
            # denoting the caller's storage; anything else is a value.
            call = CppFunctionCall(
                name=f"{poly_array_view_fn_name()}<{rank}>",
                args=[arg_expr, CppLiteral(value=tag_expr)] + _tail)
        else:
            # A VALUE (an array constructor, a function result, an
            # expression): Fortran associates it through a copy-in temporary
            # (F2018 15.5.5.2), which is what the materializing builder
            # produces.
            from alforce.abi.names import poly_array_pack_fn_name
            call = CppFunctionCall(
                name=f"{poly_array_pack_fn_name()}<{rank}>",
                args=[arg_expr, CppLiteral(value=tag_expr)] + _tail)
    else:
        # A SCALAR actual.  Which builder: ``poly`` is the scalar descriptor
        # and is what a ``class(*)`` SCALAR dummy binds; an ASSUMED-RANK dummy
        # binds the rank-erased ARRAY descriptor (``poly_array<0>``) even for
        # a scalar, because its rank is the actual's and its shape is read
        # from the header.  ``poly_rank`` cannot tell the two apart — it is 0
        # for both — so the DUMMY's own form is what the caller passes in.
        from alforce.abi.names import (
            poly_scalar_assumed_rank_fn_name as _scalar_ar)
        _fn = (_scalar_ar() if assumed_rank_dummy else poly_pack_fn_name())
        call = CppFunctionCall(name=_fn,
                               args=[arg_expr, CppLiteral(value=tag_expr)])
    return CppF2CArg(inner=call, int_width=int_width, real_width=real_width)


def _is_finite_polymorphic_descriptor(t: Optional[CppType]) -> bool:
    """Whether *t* IS the ``class(t)`` tag-carrying descriptor."""
    from alforce.cpp_ir.cpp_types import CppTemplateType, KIND_CLASS_DESC
    return isinstance(t, CppTemplateType) and t.kind == KIND_CLASS_DESC


def _is_scalar_poly_descriptor(t: Optional[CppType]) -> bool:
    """Whether *t* is the SCALAR unlimited-polymorphic descriptor (``f2c::poly``).

    A rank-0 ``class(*)`` entity is this object; the rank-erased assumed-rank
    dummy binds ``poly_array<0>`` instead, which is a different C++ type — so
    the two must be asked apart before any association between them is made.
    """
    from alforce.cpp_ir.cpp_types import is_poly_cpp_type
    return is_poly_cpp_type(t)


def _is_poly_descriptor(t: Optional[CppType]) -> bool:
    """Whether *t* IS the tag-carrying polymorphic descriptor (scalar/array).

    An ARRAY of a polymorphic element IS ``f2c::poly_array<N>`` — the
    descriptor itself, whatever the declaration said about the tag
    (``class(*)`` states none, ``class(t)`` states the declared type) — so an
    actual of that type already carries what the callee binds and crosses as
    itself, never repacked.  ``cpp_types.is_poly_array_element`` is the one
    authority for that shape.
    """
    from alforce.cpp_ir.cpp_types import CppArrayType, is_poly_array_element
    if isinstance(t, CppArrayType):
        t = t.element_type
    return is_poly_array_element(t)


def poly_array_view_arg(arg_expr: CppExpression, rank: int,
                        actual_cpp_type: Optional[CppType],
                        int_width: int,
                        real_width: int,
                        dummy_bounds: Optional[List[str]] = None,
                        dummy_extents: Optional[List[str]] = None
                        ) -> CppExpression:
    """The slot value for an array actual bound to a ``CLASS(*)`` dummy.

    A descriptor actual crosses as itself; a concrete array crosses as a
    NON-OWNING descriptor over its storage, tagged with its declared type.

    "Crosses as itself" holds only when the DUMMY states no shape.  An
    EXPLICIT-shape dummy associates just the elements its declaration names
    (F2018 15.5.2.4), so forwarding the actual's descriptor hands the callee
    the CALLER's extent and it walks the wrong number of elements (measured:
    gap_dg_class_dummy_11, whose ``d4`` forwards its ``a(*)`` into ``d3``'s
    ``x(n)``: 7 elements over a bound of 6, and all 7 were negated).  With an
    extent to state, the descriptor is rebuilt over the actual's storage —
    the same builder a concrete array takes, which is what makes the dummy's
    shape the one the callee binds.
    """
    from alforce.abi.names import poly_array_view_fn_name
    from alforce.type_mapping import poly_tag_for_cpp_type
    if _is_poly_descriptor(actual_cpp_type) \
            and not _stated_extents(dummy_extents):
        return CppF2CArg(inner=arg_expr, int_width=int_width,
                         real_width=real_width)
    parsed = poly_tag_for_cpp_type(actual_cpp_type)
    if parsed is None:
        # The actual IS a descriptor (the branch above declined it for having
        # an extent to state), and a descriptor's own element type is what
        # the tag comes from — it is a ``poly_array<N, t>``, whose ``t`` is
        # the declared element type its tag records.
        _el = getattr(actual_cpp_type, 'element_type', None)
        parsed = poly_tag_for_cpp_type(_el) if _el is not None else None
    if parsed is None:
        raise PipelineError(
            "cannot build a polymorphic array descriptor for an actual "
            "whose type has no dynamic-type tag")
    tag_expr, _kind = parsed
    _args: List[CppExpression] = [arg_expr, CppLiteral(value=tag_expr)]
    if dummy_bounds or dummy_extents:
        # The DUMMY's declared lower bounds: an assumed-shape dummy
        # addresses its elements through them (F2018 15.5.2.4), so LBOUND()
        # inside the callee reports these, not the actual's.
        _args.append(CppLiteral(value="{" + ", ".join(
            f"static_cast<ptrdiff_t>({b})"
            for b in (dummy_bounds or [])) + "}"))
    if dummy_extents:
        # An EXPLICIT-shape dummy associates only its own extent
        # (``class(t) :: x(2)``), so the callee's descriptor states the
        # DUMMY's shape over the actual's storage (measured:
        # gap_dg_select_type_48's ``s(c)``, whose size(x) must be 2).
        #
        # The trailing ``true`` selects the EXTENT-ONLY overload: the full
        # form's third slot is the ELEMENT LENGTH, so a bare extent there
        # would be read as one — the same rule, and the same reason, as the
        # sibling ``poly_descriptor_arg`` states above.
        _args.append(CppLiteral(value="{" + ", ".join(
            f"static_cast<ptrdiff_t>({e})" for e in dummy_extents) + "}"))
        _args.append(CppLiteral(value="true"))
    return CppF2CArg(
        inner=CppFunctionCall(
            name=f"{poly_array_view_fn_name()}<{rank}>", args=_args),
        int_width=int_width, real_width=real_width)


def descriptor_arg_object(arg_expr: CppExpression,
                          callee_dummy_is_descriptor: bool) -> CppExpression:
    """The object a scalar POINTER/ALLOCATABLE (or deferred-length CHARACTER)
    actual hands to the callee's ``void*`` slot.

    A descriptor actual has TWO objects and Fortran's argument association
    (F2018 15.5.2.4) picks between them by the DUMMY's declared form, never
    by the actual's:

    * the dummy is itself ALLOCATABLE/POINTER → the DESCRIPTOR OBJECT
      crosses, spelled ``f2c::descriptor_object``.  The adapter rather than
      ``&x`` because the ABI deref block binds an INTENT(IN) dummy
      ``const T&``: ``&x`` is then ``const T*``, which the callee's ``void*``
      cannot take — the shape a descriptor COMPONENT of an INTENT(IN) dummy
      reaches (``p->ival`` / ``t.ival``), where no other spelling exists.
    * ANY other dummy → the TARGET crosses, spelled ``f2c::target_object``.
      An implicit interface belongs here: its dummy declares no ALLOCATABLE
      or POINTER attribute, so it is the plain case (gfortran emits
      ``plainx (x, &r)`` — the target — for ``CALL PLAINX(X, R)`` with
      ``EXTERNAL PLAINX``).  This is also the arm json-fortran's ``call
      integer_to_string(p%int_value, ...)`` takes: its callee declares
      ``integer(kind=IK),intent(in) :: ival``, so the ABI object is the
      stored integer — the descriptor's ``data()`` field — not the
      descriptor.

    Both answers are the runtime's (``f2c::target_object`` /
    ``f2c::descriptor_object``, beside ``f2c_arg`` in common.h), so the
    call site never hand-spells the unwrap and the two call forms cannot
    disagree.  ``callee_dummy_is_descriptor`` is the classifier's decision,
    the same one that produced the ``descriptor`` ABI class.

    gfortran's own lowering states the same split (``-fdump-tree-original``):
    ``call plain(l)`` on ``integer, allocatable :: l`` emits ``plain (l)``
    while ``call descd(l)`` on an ALLOCATABLE dummy emits ``descd (&l)``.
    """
    from alforce.abi.names import (target_object_fn_name,
                               descriptor_object_fn_name)
    if callee_dummy_is_descriptor:
        return CppFunctionCall(name=descriptor_object_fn_name(),
                               args=[arg_expr])
    return CppFunctionCall(name=target_object_fn_name(), args=[arg_expr])


def descriptor_value_expr(arg_expr: CppExpression) -> CppExpression:
    """The VALUE a scalar descriptor actual designates (the pointee, by value).

    The third answer of ``descriptor_arg_object``'s pair, for the one shape
    where neither the descriptor nor the target's ADDRESS is wanted: a
    PARENTHESIZED actual ``(p)`` is an expression (F2018 R1520), so its value
    is copied into a temporary across the call and the callee's writes must
    not reach ``p``'s target.  The copy is what makes the difference — handing
    over the target's address, as the unparenthesized spelling does, aliased
    the two actuals (gap_dg_parens_3: ``tryme((k), k)``).
    """
    from alforce.abi.names import target_value_fn_name
    return CppFunctionCall(name=target_value_fn_name(), args=[arg_expr])


def char_array_hidden_len(char_len: int, arg_expr: CppExpression,
                          actual: Optional[CppType] = None,
                          exact_len: int = -1) -> Optional[CppExpression]:
    """The hidden ELEMENT-length value for a whole CHARACTER array actual, or
    ``None`` when the actual is not a CHARACTER array at all.

    The Fortran ABI passes a string length after every CHARACTER argument,
    CHARACTER ARRAYS included, where it carries the ELEMENT length (verified
    against gfortran's -fdump-tree-original: ``foo(&ifmt, 1)`` for
    ``CHARACTER*1 IFMT(*)``).  Three sources answer it, in order of how
    directly each is known:

    1. *char_len* > 0 — the classifier resolved the element length, which it
       does for a declared literal-length element (``CHARACTER(3) :: a(4)``,
       and a dummy reached through a CHARACTER ACTUAL rather than through the
       dummy's own declaration — a FORWARDED whole array is one).
    2. *exact_len* >= 0 — the same fact read off the ARGUMENT EXPRESSION's
       resolved ``cpp_type``.  That type is what Fortran's argument
       association is defined over (F2018 15.5.2.4: the actual's own type and
       type parameters bind the dummy's), and it is the only source available
       for a dummy this unit did not declare — whose own declaration in HIR is
       untyped, because its declaration STATEMENT is what a body scan resolves
       (``param_resolution._collect_declared_param_types`` skips a declaration
       with no Fortran type, which is how the ABI-generated
       ``CHARACTER(LEN=*), DIMENSION(:) :: s`` is spelled).
    3. otherwise the actual is a CHARACTER array whose element length is a
       RUNTIME value — assumed-length (bound as ``f2c::fstrs_view``) or
       DEFERRED-length (bound as ``f2c::fortran_array``) — and its own
       binding is what knows the length.  Only a shape with no runtime home
       for it (no source 1 or 2, and not one of those two) falls out as
       ``None``, and the caller must then diagnose rather than pass a zero:
       a silently wrong length is worse than a refusal to generate.

    One function so the two call forms (a CALL statement's argument list and
    an expression-form call's) cannot spell the slot differently.
    """
    if char_len <= 0 and exact_len < 0 \
            and not char_array_runtime_elem_len(actual):
        return None
    if char_len > 0:
        return CppLiteral(value=str(char_len))
    if exact_len >= 0:
        return CppLiteral(value=str(exact_len))
    from alforce.abi.names import char_array_elem_len_fn_name
    return CppFunctionCall(name=char_array_elem_len_fn_name(), args=[arg_expr])


def descriptor_char_elem_len(dummy_type: CppType, actual: Any,
                             val_expr: CppExpression
                             ) -> Optional[CppExpression]:
    """The hidden ELEMENT-length value for an ASSUMED-SHAPE CHARACTER dummy
    bound to a materialized array VALUE, or ``None``.

    The Fortran ABI reserves a hidden string-length slot for an assumed-shape
    CHARACTER dummy on top of its descriptor (verified against gfortran
    -fdump-tree-original: ``void f (struct array01_character(kind=1) &
    restrict s, integer(sizetype) _s)`` for ``character(len=*), dimension(:)``
    and for a constant ``len=4``).  The descriptor cannot carry it — its
    element type says only "CHARACTER" — so a caller that builds such a
    descriptor must pass the slot too, and the value is the ACTUAL's element
    length, read from the type its own reference resolved to (the same
    authority Fortran's argument association uses, F2018 15.5.2.4).

    The type-based rule lives in ``char_array_hidden_len`` — one function both
    call forms use.  What differs per form is the EXPRESSION the runtime reads
    a non-literal length off, so that is what this passes in.
    """
    from alforce.abi.calling import is_assumed_shape_char_array
    if not is_assumed_shape_char_array(dummy_type):
        return None
    actual_t = getattr(actual, 'cpp_type', None)
    return char_array_hidden_len(
        char_array_elem_len(actual_t), val_expr, actual_t,
        char_array_elem_len(actual_t))


def chars_flattened_actual(arg_expr: CppExpression, actual_cpp_type: Any,
                           temp_counter: int,
                           extra_stmts: List[CppStatement],
                           post_stmts: Optional[List[CppStatement]],
                           callee_is_assumed_char: bool
                           ) -> Tuple[CppExpression, Optional[CppExpression],
                                      int]:
    """The flat ``char`` buffer for a CHARACTER array actual whose elements
    are OWNING dynamic strings, or ``(arg_expr, None, temp_counter)``.

    The flat CHARACTER-array ABI — what an assumed-length
    (``CHARACTER(LEN=*) :: s(n)``) or assumed-size dummy binds — is ONE
    contiguous character buffer with an element width, i.e. ``char* base``
    addressed as ``base + i*elem`` (F2018 19.5.3.3: an array's elements
    occupy consecutive storage; the reference compilers pass exactly that,
    ``sub(buf, 2, ...)``, with the element length in the hidden slot).

    An ``f2c::arr<f2c::fstring_dyn>`` is NOT that object: each element is a
    ``std::string``, so what sits at ``data()[i]`` is a string OBJECT, and
    its characters live wherever that string keeps them.
    (``cpp_types.is_packed_char_array`` states the same fact from the
    declaration side: an owning-string array "cannot be aliased at all".)
    Handing ``.data()`` over made the callee read string headers as text —
    measured: gap_dg_pr92208's
    ``call function1(noVars, createVarnames("var", noVars), "path")``,
    where the callee's ``varNames /= ['var1','var2']`` fired on a value the
    reference compiler accepts.

    Fortran associates such an actual through a COPY-IN temporary
    (F2018 15.5.5.2), which is what ``char_array_flat`` builds; a definable
    dummy's writes travel back through ``char_array_unflat`` (the same
    pairing the assumed-SHAPE path in ``lowering.call_hir`` uses — this is
    the flat-dummy form of that one rule, so the two call shapes cannot
    disagree).

    The ACTUAL is captured into its own temporary first: it is frequently a
    FUNCTION RESULT or a whole array VALUE, and naming it in both the
    flatten and the hidden-length expression evaluated it TWICE — two
    evaluations, two independent arrays, and the length read off the one
    that was thrown away.

    ONE function, because BOTH call shapes reach it — the ``array`` ABI
    (a whole array to an ordinary array dummy) and the ``char_star`` ABI (a
    whole array to an assumed-length ``CHARACTER(LEN=*)`` dummy, which is
    what a ``CHARACTER(LEN=*) :: s(n)`` dummy classifies as).  The two used
    to state the rule separately, and only the first one did: measured on
    gap_dg_nested_array_constructor_3, where ``sub((/TRIM(x),'a'/) // 'c')``
    handed the callee ``arr<fstring_dyn>::data()`` — string objects read as
    characters — plus ``.size()`` (the element COUNT, 2) where the element
    length belonged.

    Returns ``(data_expr, hidden_len_source, temp_counter)``.  The length
    source is the ACTUAL array, never the flat buffer:
    ``char_array_elem_len(fstring_dyn)`` is that buffer's TOTAL length, which
    for n elements is n*elem.
    """
    from alforce.abi.calling import is_deferred_char_array as _is_def_char
    from alforce.cpp_ir.cpp_types import is_packed_char_array as _is_packed_c
    if not callee_is_assumed_char or actual_cpp_type is None \
            or not _is_def_char(actual_cpp_type) \
            or _is_packed_c(actual_cpp_type):
        return arg_expr, None, temp_counter
    from alforce.abi.names import (char_array_flat_fn_name as _cafn_a,
                               char_array_unflat_fn_name as _caun_a,
                               char_array_elem_len_fn_name as _cael_a)
    from alforce.type_mapping import fstring_dyn_type_name as _fdtn_a
    tc = temp_counter + 1
    _val = f"_f2c_charval_{tc}"
    extra_stmts.append(CppVarDecl(
        name=_val, type=CppFundamentalType("auto", 0),
        init_expr=arg_expr))
    tc += 1
    _flat = f"_f2c_charflat_{tc}"
    extra_stmts.append(CppVarDecl(
        name=_flat, type=CppFundamentalType(_fdtn_a(), 0),
        init_expr=CppFunctionCall(
            name=_cafn_a(),
            args=[CppVariableRef(name=_val)])))
    if post_stmts is not None:
        # COPY-OUT at the width the copy-in used.  A note that reads the
        # callee's writes must see them; an INTENT(IN) dummy cannot have
        # written anything, so the copy is a byte-identical rewrite there and
        # no harm is done by not asking (see the same reasoning in
        # ``lowering.call_hir``, where ``HirParam.intent`` is likewise
        # unpopulated).
        post_stmts.append(CppExprStmt(expr_obj=CppFunctionCall(
            name=_caun_a(),
            args=[CppVariableRef(name=_val),
                  CppVariableRef(name=_flat),
                  CppFunctionCall(name=_cael_a(),
                                  args=[CppVariableRef(name=_val)])],
            is_intrinsic=True)))
    return (CppDataRef(inner=CppVariableRef(name=_flat)),
            CppVariableRef(name=_val), tc)


def descriptor_arg_parts(dummy_type: CppType, arg_expr: CppExpression,
                         actual_is_descriptor: bool = False
                         ) -> Tuple[str, CppExpression]:
    """The ``(element type name, data expression)`` of an assumed-shape
    descriptor argument.

    One function so the two call forms (a CALL statement's argument list and
    an expression-form call's) cannot spell the descriptor differently.

    A CHARACTER array is the case that needs saying.  Its declared element
    length is a RUNTIME value carried by the hidden string-length argument —
    not by the descriptor, whose element type therefore records only that the
    elements are CHARACTERs (the zero-length marker ``f2c::fstring<0>``).  The
    array's contiguous storage is a flat character buffer, whose element
    stride is that runtime length, so the buffer IS the element array: it
    crosses through ``f2c::char_array_elems`` (which names that identity in
    one place).  Every other element type's ``.data()`` is already the
    element pointer the descriptor wants.

    Without this the caller described the elements as the ACTUAL's
    statically known element type (``fstring<3>`` for ``CHARACTER(3) :: a(4)``
    into ``character(len=*), dimension(:)``) while the callee declared the
    zero-length marker — a mismatch that does not compile, and that the flat
    shapes never hit because they pass the raw buffer instead of a descriptor.
    """
    from alforce.abi.calling import is_assumed_shape_char_array, \
        is_packed_char_array_type
    from alforce.abi.types import type_to_string as _tts
    if is_assumed_shape_char_array(dummy_type):
        from alforce.abi.names import char_array_elems_fn_name
        return (fstring_type_name(0),
                CppFunctionCall(name=char_array_elems_fn_name(),
                                args=[arg_expr]))
    # A PACKED DEFERRED-LENGTH CHARACTER array names its elements with the
    # SAME zero-width marker, for the same reason: the width lives in the
    # descriptor's own field (``set_elem_len`` / ``elem_len_bytes``), not in
    # the element's type.  Its storage is already one flat character buffer,
    # so the element pointer is the object's own (``elem_ptr_of``, the
    # accessor the generic arm below spells).
    _packed = is_packed_char_array_type(dummy_type)
    # An actual that IS ALREADY a native-Fortran descriptor — the caller's
    # own ``f2c::array<T,N,f2c::abi>`` (an allocatable array result's buffer,
    # a whole allocatable object) — names its element pointer ``base()``:
    # ``data`` is that descriptor's own FIELD, not an accessor, so
    # ``.data()`` does not exist on it (measured: gap_dg_class_to_type_2's
    # ``_f2c_retbuf_g_2.data()``, "'f2c::array<foo, 1, f2c::abi>' has no
    # member named 'data'").  *actual_is_descriptor* is the caller's read of
    # the actual's DECLARATION, which is where that fact lives.
    from alforce.cpp_ir.cpp_types import CppArrayType
    assert isinstance(dummy_type, CppArrayType)
    # WHICH element-pointer accessor the actual spells is a property of the
    # OBJECT, so it is asked in C++ (``f2c::elem_ptr_of``), not decided here
    # from a declaration.  ``.data()`` and ``.base()`` are each right for one
    # family of objects and each wrong for the other, and the Fortran
    # declaration does not tell them apart: an assumed-shape dummy and an
    # owning ALLOCATABLE local are the same ``f2c::array<T,N,f2c::abi>``, while
    # a parenthesized expression and a section view are an ``arr``.  A site
    # that picked by type guessed, and was measured wrong in BOTH directions
    # (see ``elem_ptr_of``'s comment).  *actual_is_descriptor* is kept for its
    # remaining caller-side meaning but no longer selects the accessor.
    return (fstring_type_name(0) if _packed
            else _tts(dummy_type.element_type),
            CppFunctionCall(name="f2c::elem_ptr_of", args=[arg_expr]))


def _declared_char_len(*types: Optional[CppType]) -> int:
    """The CHARACTER length the DECLARATION fixed, or 0 when it is deferred.

    A descriptor actual reaches the hidden-length slot, and LEN() is then a
    property of the declared type rather than of a member: ``scalar_ptr<
    fstring<N>>`` holds ONE character value of width N, and the descriptor
    itself has no length member to ask.  The type is consulted for the
    length only when it STATES one — ``CppStringType.length`` with
    ``deferred`` clear.  ``fstring<0>`` is the zero-length marker an
    assumed-length CHARACTER carries, so a zero (or a deferred length) means
    "the declaration does not answer" and the caller must ask at run time.
    """
    from alforce.cpp_ir.cpp_types import CppStringType as _CST
    for t in types:
        if isinstance(t, _CST):
            if not t.deferred and t.length and t.length > 0:
                return int(t.length)
            return 0
        elem = getattr(t, 'element_type', None)
        if isinstance(elem, _CST) and not elem.deferred \
                and elem.length and elem.length > 0:
            return int(elem.length)
    return 0


def _is_strided_section_actual(arg_expr: CppExpression) -> bool:
    """True when *arg_expr* is an array section with a non-unit stride.

    A strided section is the ONE section shape that is not a contiguous run
    of the parent's storage, so it is the one that needs a copy-in temporary
    and a copy-back (F2018 15.5.2.4).  Both CppIR spellings of a section are
    read here — the 1-D ``CppSubstringRef`` numeric-section form and the
    general ``CppSliceRef`` form — because which one a given source slice
    lowers to is a detail of that path, not a fact about the Fortran.

    A raw-array or native-descriptor section is excluded: those already have
    their own materialization (``raw_array_slice`` returns an owning ``arr``,
    ``descriptor_slice`` goes through ``pack_descriptor_slice``), and copying
    one twice would discard the callee's write-back.
    """
    if isinstance(arg_expr, CppSubstringRef):
        return (arg_expr.numeric_slice and not arg_expr.whole_array
                and arg_expr.step is not None
                and not is_one_literal(arg_expr.step))
    if isinstance(arg_expr, CppSliceRef):
        if arg_expr.raw_array or arg_expr.descriptor_slice:
            return False
        return any(r.kind == "range" and r.step is not None
                   and r.step.strip() != "1"
                   for r in arg_expr.slices)
    return False


def wrap_call_arg(abi: str, arg_expr: CppExpression,
                  ea: object = None,
                  temp_counter: int = 0,
                  char_len: int = 0,
                  is_raw_ptr: bool = False,
                  is_descriptor_view: bool = False,
                  is_bare_c_array: bool = False,
                  callee_is_assumed_char: bool = False,
                  is_const_lvalue: bool = False,
                  is_substr_lvalue: bool = False,
                  callee_dummy_is_descriptor: bool = False,
                  is_dummy_actual: bool = True,
                  declared_cpp_type: Optional[CppType] = None,
                  actual_cpp_type: Optional[CppType] = None,
                  proc_mod_name: str = "",
                  int_width: int = 4,
                  real_width: int = 4,
                  poly_rank: int = 0,
                  assumed_rank_dummy: bool = False,
                  assumed_rank_keeps_bounds: bool = False,
                  post_stmts: Optional[List[CppStatement]] = None,
                  is_intrinsic_actual: bool = False,
                  dynamic_type_tag: Optional[str] = None,
                  poly_descriptor_actual: bool = False,
                  dummy_bounds: Optional[List[str]] = None,
                  dummy_extents: Optional[List[str]] = None,
                  ) -> Tuple[CppExpression, List[CppStatement], int, Optional[CppExpression]]:
    """Wrap a lowered call argument with ABI-appropriate CppIR wrappers.

    *abi*: a member of ``abi.arg_classes.ARG_ABI_CLASSES`` — that module owns
    the vocabulary; do not restate it here, where it would drift (this list
    used to name ``subroutine_dummy``, which has no producer, and omit
    ``omitted``, which does).  *is_raw_ptr* marks an ASSUMED-SIZE array
    actual — a marker kept for the set of actuals it names, though it no
    longer means "already a raw T*": such a dummy binds as a non-owning
    ``f2c::arr``, so it reaches the callee through ``.data()`` like every
    other array actual; *is_descriptor_view* marks a
    native-Fortran array descriptor (whole-array → ``.base()``);
    *is_bare_c_array* marks a cross-file module explicit-shape array whose
    C++ view is a bare C array (whole-array → the array name itself, which
    decays to the data pointer — there is no ``.data()`` member);
    *callee_is_assumed_char* adds an explicit hidden length.  Despite the
    name, this is True for every CHARACTER dummy — fixed-length
    (CHARACTER(n)) and assumed-length (CHARACTER*(*)) alike — because the
    Fortran ABI passes a string length after every CHARACTER argument;
    *is_const_lvalue* marks a scalar actual that is a ``const T&`` alias
    (an INTENT(IN) dummy restored by the ABI deref block): ``&x`` would be
    ``const T*``, which cannot convert to the callee's ``void*`` parameter.
    *declared_cpp_type* is the type the CALLER's unit declared this actual
    with, when it declares it itself; for an array-classified slot it outranks
    the symbol-table answer, because it is the type the accompanying
    declaration was emitted from (see ``expr_hir._unit_declared_cpp_type``).
    *actual_cpp_type* is the ARGUMENT EXPRESSION's own resolved type
    (``HirExpr.cpp_type``).  The two answer different questions and both are
    needed: the first is what THIS unit's declaration emits, the second is
    what Fortran's argument association binds the dummy with (F2018
    15.5.2.4), which is the only source for a dummy this unit did not declare
    — a whole CHARACTER array actual forwarded from an ABI-generated
    ``CHARACTER(LEN=*), DIMENSION(:)`` dummy, whose own HIR declaration carries
    no type at all.  The hidden-string-length rule
    (``char_array_hidden_len``) reads the second.
    *proc_mod_name* is the module that DEFINES the procedure an
    ``external_func`` actual names, when it is a module procedure — its
    address is taken at that module's mangled symbol.
    Returns ``(wrapped_expr, extra_stmts, new_temp_counter, second_arg)``
    where *second_arg* is the char_star length (``CppLiteral`` or
    ``.size()``).
    """
    extra_stmts: List[CppStatement] = []
    tc = temp_counter

    if abi == "char_star":
        # A CHARACTER actual SHORTER than the dummy's declared length.
        # F2018 15.5.2.4: the dummy is associated with a temporary of its
        # OWN length (the actual's characters followed by blanks), and on
        # return the actual receives the leading characters of that
        # temporary — so a longer dummy WRITES BEYOND a shorter actual if
        # the storage is shared.  Passing the actual's buffer directly made
        # ``character(len=20) :: y`` write 20 bytes into a 10-byte
        # ``character(len=10) :: x``: glibc's fortify check aborted the
        # program ("*** buffer overflow detected ***", gap_dg_whole_file_4).
        # The pair of temporaries is the association the standard defines —
        # copy-in before the call, copy-back (truncating) after it.
        #
        # That is the SCALAR association.  For an ARRAY actual 15.5.2.4 ¶4
        # states the opposite rule, and it is not a detail of the same one:
        # "The length of an array element in the dummy argument array may be
        # different from the length of an array element in the associated
        # actual argument array, but the dummy argument array shall not
        # extend beyond the end of the actual argument array" — the length
        # that must fit is the ENTIRE ARRAY's, not each element's.  So an
        # array actual whose elements are SHORTER than the dummy's is
        # associated directly, through the one contiguous character buffer
        # the flat ABI passes, and the element width the callee indexes with
        # is the DUMMY's.
        #
        # Copying it element-wise into ``fstring<char_len>`` was measured on
        # NASTRAN-95's ``mds/ff.f``, which declares ``CHARACTER*4 CARD(20)``
        # and calls ``FFREAD (*,CARD)`` whose dummy is ``CHARACTER*8
        # CARD(10)`` — the same 80 characters:
        #
        #   error: no matching function for call to
        #     'f2c::fstring<8>::fstring(f2c::array<f2c::fstring<4>>)'
        _actual_len = _declared_char_len(actual_cpp_type, declared_cpp_type)
        if char_len > 0 and _actual_len and _actual_len < char_len \
                and isinstance(arg_expr, CppVariableRef) \
                and not is_const_lvalue \
                and not _is_char_array_actual(ea, char_len):
            from alforce.type_mapping import fstring_type_name as _fstn
            tc += 1
            _tname = f"_f2c_chararg_{tc}"
            extra_stmts.append(CppVarDecl(
                name=_tname,
                type=CppFundamentalType("auto", 0),
                init_expr=CppFunctionCall(name=_fstn(char_len),
                                          args=[arg_expr])))
            if post_stmts is not None:
                # The assignment rule pads/truncates to the ACTUAL's length
                # (F2018 10.2.1.3), which is the copy-back the standard
                # specifies.
                post_stmts.append(CppExprStmt(expr_obj=CppBinaryOp(
                    left=arg_expr, op=" = ", right=CppVariableRef(name=_tname))))
            return (CppDataRef(inner=CppVariableRef(name=_tname)),
                    extra_stmts, tc, CppLiteral(value=str(char_len)))
        # A whole CHARACTER ARRAY whose ELEMENTS are OWNING dynamic strings
        # reaches a CHARACTER dummy through the same flat copy-in buffer the
        # ``array`` arm builds: the flat CHARACTER ABI is one contiguous
        # character buffer (F2018 19.5.3.3), and an array of ``std::string``
        # is not that object.  This arm is the one a
        # ``CHARACTER(LEN=*) :: s(n)`` dummy classifies as, so without it the
        # callee received the string OBJECTS' bytes as text plus the element
        # COUNT where the element length belonged (measured:
        # gap_dg_nested_array_constructor_3's ``sub((/TRIM(x),'a'/) // 'c')``,
        # which printed a blank line and STOP 1 against the reference's
        # ``acac``).
        arg_expr, _flat_len_src, tc = chars_flattened_actual(
            arg_expr, actual_cpp_type, tc, extra_stmts, post_stmts,
            callee_is_assumed_char)
        if _flat_len_src is not None:
            # The hidden slot is the ELEMENT length, never the element count:
            # ``char_array_elem_len`` reads it off the elements of the ACTUAL,
            # which the flatten captured before copying.
            return (arg_expr, extra_stmts, tc,
                    char_array_hidden_len(
                        char_len, _flat_len_src,
                        actual_cpp_type, char_array_elem_len(actual_cpp_type)))
        return _wrap_char_star(arg_expr, ea, temp_counter, char_len,
                               callee_is_assumed_char, is_const_lvalue,
                               is_bare_c_array, is_raw_ptr,
                               is_descriptor_view, is_substr_lvalue,
                               int_width, real_width, declared_cpp_type)
    if abi == "char_star_null":
        return _wrap_char_star_null(temp_counter)
    if abi == "omitted":
        # An OPTIONAL dummy omitted BETWEEN two present one (round-26 R26-1):
        # the ABI slot must stay a bare nullptr IN ITS POSITION.  Wrapping it
        # (f2c_arg(nullptr)) takes the address of a null pointer lvalue, which
        # is NOT null, so the callee's PRESENT() saw TRUE.  Its hidden
        # CHARACTER length, when the dummy reserves one, is filled as 0 by the
        # ordinary trailing-length padding (second_arg None).
        return CppLiteral(value="nullptr"), extra_stmts, tc, None
    if abi == "poly_descriptor":
        # The actual is bound to an UNLIMITED POLYMORPHIC (``class(*)``)
        # dummy of a CONVERTED callee: the callee's SELECT TYPE reads the
        # value's dynamic type from the descriptor, so the call site builds
        # one whose token names the actual's DECLARED type (the type of the
        # value it holds — ``runtime/f2c_class_desc.h``).
        #
        # EXCEPT for an ALLOCATABLE/POINTER ASSUMED-RANK dummy: that dummy is
        # associated with the caller's OBJECT ITSELF (F2018 15.5.5.2 p3), so
        # the slot must be the object's own descriptor by address — never a
        # boxed copy of the value.  The object must BE that descriptor
        # (``f2c::poly_array<N>``): a rank-0 polymorphic entity is
        # ``f2c::class_desc<T>``, a DIFFERENT object, and forwarding its
        # address would have the callee read a rank-erased array descriptor
        # over a two-word scalar one (measured: gap_dg_intent_out_20 — the
        # callee's ``deallocate`` wrote past the descriptor into the next
        # array element).
        #
        # The DECLARED type, not the expression's: a reference to a
        # POINTER/ALLOCATABLE component denotes its VALUE, so
        # ``HirMemberAccess.cpp_type`` is the pointee while the OBJECT the
        # dummy associates with is the descriptor.  Reading the value type
        # boxed the pointee into a fresh ``make_poly_scalar`` temporary and
        # the callee's ``intent(out)`` deallocation released that temporary
        # (measured: gap_dg_intent_out_20, ``STOP 11``).
        _decl_t = declared_cpp_type or actual_cpp_type
        if assumed_rank_dummy and assumed_rank_keeps_bounds \
                and (_is_scalar_poly_descriptor(_decl_t)
                     or _is_finite_polymorphic_descriptor(_decl_t)):
            from alforce.abi.names import (
                poly_class_assoc_fn_name, poly_class_sync_fn_name,
                poly_scalar_assoc_fn_name, poly_scalar_sync_fn_name)
            _fn_assoc, _fn_sync = (
                (poly_class_assoc_fn_name(), poly_class_sync_fn_name())
                if _is_finite_polymorphic_descriptor(_decl_t)
                else (poly_scalar_assoc_fn_name(), poly_scalar_sync_fn_name()))
            # The ACTUAL is evaluated ONCE (F2018 15.5.5.2: the dummy is
            # associated with that one designator), and the reference is what
            # both halves of the association use.  Re-spelling the designator
            # in the copy-back is wrong: its SUBSCRIPTS may read the object
            # the callee just deallocated — ``c(c(1)%ta%i)%ta`` indexes with
            # a component of the very descriptor the INTENT(OUT) prologue
            # released, so re-evaluating it reads freed storage (measured: a
            # segfault in gap_dg_intent_out_20's copy-back).
            tc += 1
            _rf = f"_f2c_arref_{tc}"
            extra_stmts.append(CppVarDecl(
                name=_rf, type=CppReferenceType(
                    pointee_type=CppFundamentalType("auto", 0)),
                init_expr=arg_expr))
            _sd = f"_f2c_arsc_{tc}"
            extra_stmts.append(CppVarDecl(
                name=_sd, type=CppFundamentalType("auto", 0),
                init_expr=CppFunctionCall(name=_fn_assoc,
                                          args=[CppVariableRef(name=_rf)])))
            if post_stmts is not None:
                post_stmts.append(CppExprStmt(expr_obj=CppFunctionCall(
                    name=_fn_sync,
                    args=[CppVariableRef(name=_sd),
                          CppVariableRef(name=_rf)])))
            return (CppAddrOf(inner=CppVariableRef(name=_sd)),
                    extra_stmts, tc, None)
        return (poly_descriptor_arg(arg_expr,
                                    actual_cpp_type or declared_cpp_type,
                                    int_width, real_width,
                                    poly_rank=poly_rank,
                                    assumed_rank_dummy=assumed_rank_dummy,
                                    dummy_bounds=dummy_bounds,
                                    dummy_extents=dummy_extents),
                extra_stmts, tc, None)
    if abi == "class_descriptor":
        # The actual is bound to a POLYMORPHIC (``class(t)``) dummy of a
        # NATIVE module procedure — see ``class_descriptor_arg``.  The tag
        # word is null: a native callee would read its own vtype there.
        return (class_descriptor_arg(arg_expr, int_width, real_width,
                                     actual_cpp_type=(actual_cpp_type
                                                      or declared_cpp_type)),
                extra_stmts, tc, None)
    if abi == "class_descriptor_tagged":
        # The same descriptor for a CONVERTED callee, whose
        # ``f2c::class_desc<T>`` dummy reads the actual's DYNAMIC type from
        # the tag word (``runtime/f2c_class_desc.h``).
        return (class_descriptor_arg(arg_expr, int_width, real_width,
                                     tagged=True,
                                     actual_cpp_type=(actual_cpp_type
                                                      or declared_cpp_type),
                                     dynamic_type_tag=dynamic_type_tag),
                extra_stmts, tc, None)
    if abi == "descriptor":
        # A scalar POINTER/ALLOCATABLE actual: which object crosses its
        # ``void*`` slot is the CALLEE dummy's answer, and
        # ``descriptor_arg_object`` owns both of them (descriptor dummy →
        # the descriptor's address; any other dummy → the target).  It spells
        # the descriptor object through the runtime adapter rather than
        # ``&x``, which is what makes a descriptor COMPONENT of an INTENT(IN)
        # dummy (``p->ival``) compilable at all — the ABI deref block binds
        # that dummy ``const T&``, so ``&x`` is ``const T*``.
        #
        # A deferred-length CHARACTER descriptor still owes the Fortran ABI's
        # hidden length slot: the callee's ``*_e`` argument carries LEN().  A
        # POINTER/other-element descriptor has no CHARACTER dummy shape, so
        # ``char_len`` is 0 there and nothing is appended.
        _len: Optional[CppExpression] = None
        if char_len > 0:
            _len = CppLiteral(value=str(char_len))
        elif callee_is_assumed_char:
            # LEN of the actual.  When the DECLARATION fixed the length, that
            # length IS the answer and it is a compile-time fact — a
            # ``character, allocatable :: ca`` is ``scalar_ptr<fstring<1>>``,
            # whose value is one CHARACTER, not a string object: ``.len()``
            # names a member on the POINTEE, through the descriptor, and
            # ``scalar_ptr`` has no such member at all (measured:
            # gap_dg_value_optional_1).  Only a deferred length — the fact
            # the declaration does NOT state — is asked at run time.
            _fixed = _declared_char_len(actual_cpp_type, declared_cpp_type)
            if _fixed:
                _len = CppLiteral(value=str(_fixed))
            else:
                _len = CppMethodCall(target=arg_expr, method="len", args=[])
        if callee_dummy_is_descriptor and actual_cpp_type is not None \
                and not is_scalar_descriptor_type(actual_cpp_type) \
                and not is_scalar_descriptor_type(declared_cpp_type):
            # The DUMMY is a descriptor but the ACTUAL is not — a plain
            # TARGET object passed to a POINTER dummy (``integer, target ::
            # a; call foo(a)`` with ``integer, pointer, intent(in) :: p``).
            # The callee reads the slot as a descriptor, so handing it the
            # actual's ADDRESS made it read the value's own bytes as a
            # pointer (measured: ASan stack-buffer-overflow in
            # ``scalar_ptr<int>::operator int&``, gap_dg_pointer_target_1).
            # gfortran materializes a descriptor over the actual for the call
            # (``-fdump-tree-original``: ``foo (&&a, &r)``), which is exactly
            # a ``f2c::scalar_ptr<T>`` holding ``&actual``: the callee's
            # association then designates the actual, and writes through it
            # land in it.
            from alforce.type_mapping import scalar_ptr_type_name as _sptn
            from alforce.abi.types import type_to_string as _tts
            from alforce.abi.names import descriptor_object_fn_name as _don
            tc += 1
            _dname = f"_f2c_desc_{tc}"
            extra_stmts.append(CppVarDecl(
                name=_dname,
                type=CppFundamentalType("auto", 0),
                init_expr=CppFunctionCall(
                    name=_sptn(_tts(actual_cpp_type)),
                    args=[CppAddrOf(inner=arg_expr)])))
            return (CppFunctionCall(
                        name=_don(), args=[CppVariableRef(name=_dname)]),
                    extra_stmts, tc, _len)
        return (descriptor_arg_object(arg_expr, callee_dummy_is_descriptor),
                extra_stmts, tc, _len)
    if abi == "scalar":
        # The Fortran ABI (void*) has no const: INTENT(IN) is a C++ static
        # contract that must be dropped exactly at the ABI boundary when a
        # const-aliased dummy is forwarded to another procedure.  f2c_arg is
        # the runtime's const-safe void* adapter (it strips cv-qualifiers),
        # and Fortran permits forwarding an INTENT(IN) dummy to a callee
        # that may modify it (flang Aliasing doc — INTENT(IN) is necessary
        # but not sufficient for non-modification).
        if is_const_lvalue:
            return CppF2CArg(inner=arg_expr, int_width=int_width, real_width=real_width), extra_stmts, tc, None
        # A scalar actual lowered to a literal — a USE-imported module
        # PARAMETER inlined at its use site (module_use_pass) — has no
        # addressable storage: `&1.0E0` would not compile.  f2c_arg
        # materializes a temporary whose lifetime spans the call, matching
        # Fortran semantics: an actual argument that cannot be referenced
        # directly is copied to a temporary across the call (flang docs).
        if isinstance(arg_expr, CppLiteral):
            return CppF2CArg(inner=arg_expr, int_width=int_width, real_width=real_width), extra_stmts, tc, None
        if callee_dummy_is_descriptor \
                and not is_scalar_descriptor_type(actual_cpp_type) \
                and not is_scalar_descriptor_type(declared_cpp_type):
            # The DUMMY is a scalar POINTER/ALLOCATABLE but the ACTUAL is a
            # plain TARGET object: the callee reads its slot as a descriptor,
            # so the actual's ADDRESS crosses as a descriptor over it
            # (``f2c::scalar_ptr<T>{&a}``) — exactly the descriptor gfortran
            # materializes for the call (``-fdump-tree-original``:
            # ``foo (&&a, &r)``).  Handing over ``&a`` made the callee read
            # the value's own bytes as a pointer (measured:
            # gap_dg_pointer_target_1).
            #
            # An actual that is ITSELF a scalar descriptor takes the plain
            # branch below instead: its address IS the descriptor the callee
            # reads (F2018 15.5.2.4 — the descriptor object crosses), and
            # materializing a second one over it asked for
            # ``scalar_ptr<T>(scalar_ptr<T>*)``, which no constructor
            # provides (measured: gap_dg_pr55330's ``call r(stdin, ...)``
            # with ``type(point), pointer :: stdin``).  The predicate is the
            # one the ``descriptor`` ABI branch reads — the actual's TYPE
            # answers whether it already IS the descriptor.
            from alforce.type_mapping import scalar_ptr_type_name as _sptn
            from alforce.abi.names import descriptor_object_fn_name as _don
            from alforce.abi.types import type_to_string as _tts
            _at = actual_cpp_type or declared_cpp_type
            if _at is not None:
                tc += 1
                _dname = f"_f2c_desc_{tc}"
                extra_stmts.append(CppVarDecl(
                    name=_dname,
                    type=CppFundamentalType("auto", 0),
                    init_expr=CppFunctionCall(
                        name=_sptn(_tts(_at)),
                        args=[CppAddrOf(inner=arg_expr)])))
                return (CppFunctionCall(
                            name=_don(), args=[CppVariableRef(name=_dname)]),
                        extra_stmts, tc, None)
        return CppAddrOf(inner=arg_expr), extra_stmts, tc, None
    if abi == "array":
        # The actual's OWN declaration wins the shape decision: when this unit
        # declared the name a numeric SCALAR, its declaration reads `T name`,
        # so the name IS the storage — `&name` is the pointer Fortran passes
        # and `.data()` does not exist on it.  (An actual CLASSIFIED as an
        # array can be a scalar here: the symbol-table answer came from a
        # same-named unit in another file — R12.)
        #
        # Deliberately narrowed to the numeric fundamentals (integer, real,
        # complex, logical kinds), where `&name` is unambiguously the value's
        # address.  A declared common_ref / pointer / fstring reaches its
        # storage some other way (`._ptr`, a pointee abi), so those keep the
        # existing classification rather than getting a wrong `&name`.
        if declared_cpp_type is not None \
                and is_numeric_fundamental_cpp_type(declared_cpp_type):
            return CppAddrOf(inner=arg_expr), extra_stmts, tc, None
        # ── A CHARACTER array whose ELEMENTS are OWNING strings ──────
        #
        # Such an array is NOT the flat ``char* base`` + element width the
        # flat CHARACTER-array ABI binds (F2018 19.5.3.3), so it crosses
        # through the copy-in buffer ``chars_flattened_actual`` builds.  ONE
        # helper, because the ``char_star`` arm below needs the same rule.
        arg_expr, _flat_len_src, tc = chars_flattened_actual(
            arg_expr, actual_cpp_type, tc, extra_stmts, post_stmts,
            callee_is_assumed_char)
        # A whole array actual reaches the callee's void* through its data
        # pointer.  ``is_raw_ptr`` used to mean "this is already a raw T*
        # assumed-size dummy, pass it through" — because the ABI deref block
        # restored such a dummy as a raw pointer.  It no longer does: an
        # assumed-size dummy binds as a NON-OWNING f2c::arr, the same view
        # every other array dummy gets, so it needs ``.data()`` like the rest
        # and passing it through is what now fails:
        #
        #   sbdsvdx.cpp:153: error: cannot convert 'f2c::arr<float, 1>' to 'void*'
        #     i = F2C_ABI_PROC(isamax)(f2c_arg(n), d, f2c_arg(f2c_i4(1)));
        #
        # (is_raw_ptr still names the same set of actuals — assumed-size
        # dummies — which is why it is kept as the marker rather than
        # removed; only the wrapping it implies has changed.)
        # Native-Fortran array descriptor (cross-file ALLOCATABLE/POINTER
        # module array): its raw-pointer accessor is .base(), not .data().
        #
        # Declared as the CppExpression base up front: the branches assign
        # different concrete types (CppMethodCall / the bare name /
        # CppDataRef), and letting the first one fix the inferred type made
        # the others an assignment error.
        wrapped: CppExpression
        # ── A FINITE POLYMORPHIC array actual to a NON-POLYMORPHIC dummy ──
        #
        # ``f2c::poly_array<N, t>`` is an ABI DESCRIPTOR (``is_abi_descriptor``
        # in ``runtime/f2c_class_desc.h``), so ``f2c_arg`` hands over the
        # DESCRIPTOR OBJECT's address — which is the right slot for a
        # ``class(*)`` dummy and the WRONG one here: this dummy binds the
        # STORAGE (``TYPE(REC) A(*)`` → ``f2c::array<rec,1>`` over the
        # caller's data pointer), so what it reads at that address is the
        # descriptor's own words (``_data``, ``type``, ``len``, ``_rank``, …)
        # taken as element values.
        #
        # F2018 15.5.2.4 associates the actual's elements with the dummy
        # directly when they are contiguous, which a whole ``class(t)``
        # object's storage is, so the slot is the data pointer itself — and
        # the callee then walks it at ITS declared type's stride, exactly as
        # both reference compilers do (``-fdump-tree-original`` for
        # gap_dg_class_dummy_7: ``sub2 (a.0, …)`` with
        # ``a.0 = (struct rec[0:] *) a->_data.data``).  That is why the
        # callee over a ``rec2`` array sees ``1 2 2 3 3 4 ...`` and not the
        # declared-type values: the walk is the DUMMY's, not the actual's.
        if poly_descriptor_actual:
            wrapped = CppMethodCall(target=arg_expr, method="data", args=[])
        elif is_descriptor_view:
            wrapped = CppMethodCall(target=arg_expr, method="base", args=[])
        # Cross-file module explicit-shape array: the C++ view is a bare C
        # array (no .data() member) — the array name itself decays to the
        # data pointer, matching the flat storage the native module defines.
        elif is_bare_c_array:
            wrapped = arg_expr
        else:
            # ``f2c_arg``, not a bare ``.data()``: the actual may be a
            # CONST view, and ``arr::data()`` has a const overload returning
            # ``const T*``, which the callee's ``void*`` slot cannot bind.            # A const view is not an edge case — it is what an implied-DO
            # lambda produces, because ``[=]`` captures BY VALUE and the
            # copy inside the closure is const:
            #
            #   BANDIT_MODULE.cpp:3455: error: invalid conversion from
            #     'const void*' to 'void*'
            #   f2c::ido(1, nn, [=](f2c_i4 i){ return std::make_tuple(
            #     int_[(i - 1)], i, F2C_ABI_MODULE(bandit_module, intern)(
            #       f2c_arg(int_[(i - 1)]), inv.data(), ...)); });
            #
            # Stripping cv-qualifiers is exactly what ``f2c_arg`` is for,
            # and the CHARACTER arm below has always used it for this reason
            # (see ``_wrap_char_star_lvalue``'s is_const_lvalue branch).  The
            # array arm skipped it because until assumed-size dummies also
            # bound as ``f2c::arr`` these actuals never reached ``.data()``:
            # in BANDIT_MODULE.f's IGNOR they went as raw ``f2c_i4*``
            # (6 call sites before that change, 17 after), and a raw pointer
            # carries no const for the copy to add.
            # Streak A — a SECTION actual: F2018 15.5.5.2 requires copy-IN
            # when the actual is not contiguous.  ``f2c_arg`` unwraps such a
            # value to its ``data()``, which for a STRIDED section is the
            # parent's storage at the section's first element — the callee
            # then reads the parent's run, not the section's elements
            # (measured: gap_dg_internal_pack_19/20's ``CALL bar(a(n:1:-1),
            # n)`` printed the parent's leading zeros).  ``to_arr()`` is the
            # runtime's one materialization hook (the same one
            # ``pack_descriptor_slice`` uses for a native descriptor's
            # section), and the temporary it returns is contiguous and in
            # column-major order, which is exactly what the callee's
            # explicit-shape dummy describes.
            #
            # Only a VIEW is materialized.  A whole array (``f2c::arr`` /
            # descriptor) is already the storage the callee should write
            # through, so copying it would lose INTENT(OUT) write-back.
            # A STRIDED section needs copy-in AND copy-back: Fortran binds
            # such an actual to an explicit-shape / assumed-size dummy
            # element by element, and the callee's writes must reach the
            # parent (F2018 15.5.2.4).  ``f2c::arg_section`` is that
            # temporary — its data() is the contiguous copy the callee
            # reads AND writes, and its destructor is the copy-back — so it
            # replaces the copy-in-only ``to_arr()`` for exactly the shapes
            # that are not a contiguous run of the parent's storage.
            # Measured: with copy-in alone the callee read (1, −3) instead
            # of (−1, −3) and its writes never returned
            # (gap_dg_internal_pack_1).
            if _is_strided_section_actual(arg_expr):
                from alforce.abi.names import section_arg_fn_name as _safn
                wrapped = CppF2CArg(
                    inner=CppFunctionCall(name=_safn(),
                                          args=[arg_expr]),
                    int_width=int_width, real_width=real_width)
            elif assumed_rank_dummy:
                # An ASSUMED-RANK dummy (``x(..)``) is bound to the actual's
                # own DESCRIPTOR, so a section crosses as itself and NOT
                # through a contiguous temporary.  F2018 15.5.2.4 associates
                # an array actual with its dummy directly whenever the dummy
                # can take it, and an assumed-rank descriptor states the
                # actual's shape AND strides — the copy-in rule of 15.5.5.2
                # is for dummies that cannot.  Materializing here erased the
                # one fact the callee may ask about: IS_CONTIGUOUS inside
                # ``fail_ar (x(..))`` answered for the dense copy rather than
                # for the section the source wrote.  Measured against both
                # reference compilers on ``b(::2,::1)``: gfortran and ifort
                # both answer .false.; the copy answered .true.
                # (gap_dg_is_contiguous_2, STOP 3.)  The slice_view is left
                # intact and ``_assumed_rank_actual_descriptor`` builds the
                # descriptor from its own per-dimension strides.
                wrapped = CppF2CArg(inner=arg_expr,
                                    int_width=int_width, real_width=real_width)
            else:
                if isinstance(arg_expr, CppSubstringRef) \
                        and getattr(arg_expr, 'step', None) is not None:
                    arg_expr = CppMethodCall(target=arg_expr, method="to_arr",
                                             args=[])
                else:
                    # A descriptor section is a ``slice_view`` with NO
                    # ``data()`` at all, so ``f2c_arg`` below falls to its
                    # SCALAR overload and hands the callee the address of the
                    # view OBJECT — the callee reads its bytes as elements
                    # (measured: gap_assumed_shape_2d_section_actual's ``call
                    # take(val(:,i), ...)`` accumulated 6.9e34).  The packing
                    # rule is the shared one, so both call forms agree.
                    arg_expr = pack_descriptor_slice(arg_expr)
                wrapped = CppF2CArg(inner=arg_expr,
                                    int_width=int_width, real_width=real_width)
        # A whole CHARACTER array actual carries a hidden ELEMENT length
        # slot (the Fortran ABI passes a string length after every
        # CHARACTER argument, array actuals included — see
        # needs_hidden_char_len): wrap_call_arg receives it via char_len
        # from the classifier and appends it, so the call site matches the
        # callee's reserved slot.  Non-CHARACTER array actuals have
        # char_len == 0 and append nothing.
        #
        # A whole CHARACTER array actual carries a hidden ELEMENT length
        # slot; ``char_array_hidden_len`` owns which source answers it and
        # returns None for an actual that is not a CHARACTER array at all
        # (this branch is the array ABI, which every element type shares).
        second_arg = char_array_hidden_len(
            char_len, _flat_len_src if _flat_len_src is not None else arg_expr,
            actual_cpp_type, char_array_elem_len(actual_cpp_type))
        return wrapped, extra_stmts, tc, second_arg
    if abi == "external_func":
        return (_wrap_external_func(ea, proc_mod_name, int_width, real_width,
                                    is_intrinsic_actual),
                extra_stmts, tc, None)
    if abi == "contained_proc":
        # An INTERNAL procedure actual: the closure object's address, which
        # has no linker symbol (see ``_wrap_contained_proc``).
        return _wrap_contained_proc(ea), extra_stmts, tc, None
    if abi == "external_dummy":
        # A procedure-pointer ACTUAL — pass the value, never its address.
        return (_wrap_external_dummy(ea, arg_expr, is_dummy_actual),
                extra_stmts, tc, None)
    if abi == "proc_pointer_ref":
        # The actual is bound to a PROCEDURE-POINTER dummy: that dummy is a
        # pointer OBJECT of the caller, so its slot receives the ADDRESS of
        # the actual's own pointer variable (the callee binds it by
        # reference and may associate it — F2018 15.5.2.4).  See
        # ``arg_classes`` and ``passes.call_abi_classifier._is_pointer_object``.
        if arg_expr is None:
            return CppLiteral(value="nullptr"), extra_stmts, tc, None
        return CppAddrOf(inner=arg_expr), extra_stmts, tc, None
    if abi == "literal":
        # A non-contiguous section of a native-Fortran descriptor array
        # (USE-imported module ALLOCATABLE/POINTER) must be packed into a
        # contiguous temporary before f2c_arg (Fortran copy-in of a
        # non-contiguous section — see pack_descriptor_slice).
        arg_expr = pack_descriptor_slice(arg_expr)
        return CppF2CArg(inner=arg_expr, int_width=int_width, real_width=real_width), extra_stmts, tc, None
    # Nothing above matched: the class is outside the vocabulary.  Raise
    # rather than falling through to a plausible wrapper — the old trailing
    # ``return CppF2CArg(...)`` default wrapped an unrecognised actual WITHOUT
    # the hidden CHARACTER length, so the callee read a parameter slot that
    # was never filled for it.  ``subroutine_dummy`` used to have an arm here
    # with no producer anywhere in the tree (audit R27-2); it is gone.
    require_arg_abi(abi)
    raise AssertionError(  # pragma: no cover - require_arg_abi raises first
        f"unreachable: {abi!r} is a known class but has no arm")


def named_procedure_address(
    name: str,
    mod_name: str = "",
    *,
    target: AbiTarget | None = None,
) -> CppExpression:
    """The ``void*`` code address of the procedure *name*.

    The ONE spelling of "the address of a named procedure" for every
    producer: the procedure-pointer ACTUAL ``_wrap_external_func`` wraps,
    and a derived type's procedure-pointer component whose DEFAULT
    INITIALIZER names a procedure (``procedure(iface), pointer :: p => proc``
    — ``type_mapping.derived_type_member_to_cpp_member``).  Both must reach
    the same symbol, so both build the expression here through ``AbiTarget``.

    *mod_name* is the module that DEFINES the procedure, when it is a module
    procedure — the address then exists only at that module's mangled symbol
    (``AbiTarget.module_symbol``, the spelling the definition and its forward
    declaration are emitted from).  Empty otherwise, which keeps the bare
    suffix-mangled name for a top-level procedure.
    """
    from alforce.abi.target import DEFAULT_TARGET

    tgt = target or DEFAULT_TARGET
    sym = tgt.procedure_symbol(name, mod_name)
    return CppReinterpretCast(
        target_type="void*",
        inner=CppAddrOf(inner=CppVariableRef(name=sym)))


def _wrap_external_func(ea: object, mod_name: str = "",
                        int_width: int = 4,
                        real_width: int = 4,
                        is_intrinsic_actual: bool = False) -> CppExpression:
    """Wrap a named procedure argument as a ``void*`` function pointer.

    See ``named_procedure_address`` — this is that spelling applied to the
    argument's own name.  An INTRINSIC name is answered by
    ``intrinsic_procedure_address`` instead: it denotes an intrinsic
    PROCEDURE (F2018 16.9), whose address is a thunk with that procedure's
    interface — no symbol of the spelling ``dacos_`` exists anywhere.
    *is_intrinsic_actual* is the CALLER's answer to "this name denotes an
    intrinsic here" (the symbol table's own rule: no data entity of that
    spelling, so the intrinsic applies) — a unit's own procedure that merely
    shares an intrinsic's name is a linker symbol and keeps the ordinary
    address.
    """
    name = getattr(ea, 'name', '') or ""
    if is_intrinsic_actual and not mod_name:
        addr = intrinsic_procedure_address(name, int_width, real_width)
        if addr is not None:
            return addr
    return named_procedure_address(name, mod_name)


def intrinsic_procedure_address(name: str, int_width: int = 4,
                                real_width: int = 4,
                                *,
                                len_by_value: bool = False) -> Optional[CppExpression]:
    """The ``void*`` code address of the INTRINSIC procedure *name*, or None.

    A Fortran intrinsic written where a procedure is expected denotes the
    intrinsic PROCEDURE, whose interface the standard fixes
    (``intrinsics.INTRINSIC_PROCEDURE_SIGNATURES``).  This ABI passes a
    procedure actual as an address the callee calls with one ``void*`` per
    dummy (the actual's address) plus one per hidden CHARACTER length, so
    the address must have that shape — the runtime helpers take values.
    The thunk is a CAPTURELESS lambda (``+[]...``, whose address is stable
    for the whole program) cast to ``void*``, the same representation
    ``external_func`` has always had; the body applies the intrinsic's own
    runtime helper (``FORTRAN_INTRINSIC_TO_C``) to the dereferenced
    arguments, so the two spellings of one intrinsic cannot diverge.

    CHARACTER arguments arrive as (data, length) pairs, the ABI's hidden
    length being an integer carried through a ``void*`` slot — the same
    convention the callee-side call is emitted with.  ``LEN`` answers that
    length; ``INDEX`` builds the two ``fstring_view``s the runtime helper
    takes.

    None when the name is not in the signature table: a name this module
    knows nothing about keeps the caller's historical address rather than a
    guessed signature.
    """
    from alforce.intrinsics import (INTRINSIC_PROCEDURE_SIGNATURES as _SIG,
                                runtime_name as _rn)
    from alforce.abi.names import (complex_ctor_name, default_int_type_name,
                               default_real_type_name)
    from alforce.type_mapping import fstring_view_type_name
    sig = _SIG.get((name or "").upper())
    if sig is None:
        return None
    from alforce.cpp_ir.expressions import (CppLambdaExpr, CppUnaryOp)

    _INT = default_int_type_name(int_width)
    _types = {
        "real": default_real_type_name(real_width),
        "dbl": "double",
        "int": _INT,
        "cplx": complex_ctor_name(real_width),
        "dcplx": complex_ctor_name(8),
    }

    # The slot ORDER is the ABI's, not the Fortran interface's: every
    # explicit argument first, then the hidden CHARACTER lengths (see the
    # call site this thunk is handed to — ``fn(val1.data(), val2.data(),
    # len1, len2)``).
    data_params: List[str] = []
    len_params: List[str] = []
    args: List[CppExpression] = []
    #: The DATA expression of each CHARACTER argument, in written order;
    #: the hidden length slots are appended below, after every explicit one.
    char_data: List[CppExpression] = []
    for kind in sig[1]:
        if kind == "char":
            data_p = f"void* _a{len(data_params) + len(len_params)}"
            data_params.append(data_p)
            # The CHARACTER's characters are a ``char*`` once dereferenced
            # through the ABI's void* slot.
            data = CppStaticCast(target_type="char*",
                                 inner=CppVariableRef(
                                     name=data_p.split()[-1]))
            char_data.append(data)
            continue
        p = f"void* _a{len(data_params) + len(len_params)}"
        data_params.append(p)
        args.append(CppUnaryOp(
            op="*",
            operand=CppStaticCast(
                target_type=_types[kind] + "*",
                inner=CppVariableRef(name=p.split()[-1]))))
    char_slots: List[Tuple[CppExpression, CppExpression]] = []
    if char_data:
        if len_by_value:
            from alforce.type_mapping import f2c_len_type_name
            char_len_params = [
                f"{f2c_len_type_name()} _len{i}"
                for i in range(len(char_data))
            ]
            len_params.extend(char_len_params)
            char_slots = [
                (d, CppStaticCast(
                    target_type="size_t",
                    inner=CppVariableRef(name=p.split()[-1])))
                for d, p in zip(char_data, char_len_params)
            ]
        else:
            # A hidden length crosses as an integer in a ``void*`` slot.
            char_len_params = [
                f"void* _a{len(data_params) + i}"
                for i in range(len(char_data))]
            len_params.extend(char_len_params)
            char_slots = [
                (d, CppStaticCast(
                    target_type="size_t",
                    inner=CppFunctionCall(
                        name="reinterpret_cast<uintptr_t>",
                        args=[CppVariableRef(name=p.split()[-1])])))
                for d, p in zip(char_data, char_len_params)]
    params = data_params + len_params

    upper = (name or "").upper()
    if char_slots:
        # LEN is the hidden length itself; INDEX searches its first
        # CHARACTER operand, so both operands become the views the runtime
        # helper is written against.
        if upper == "LEN":
            body: CppExpression = CppStaticCast(target_type=_INT,
                                                inner=char_slots[0][1])
        elif upper == "INDEX":
            views = [CppFunctionCall(name=fstring_view_type_name(),
                                     args=[d, ln]) for (d, ln) in char_slots]
            body = CppFunctionCall(
                name=_rn(upper, int_width, real_width),
                args=[views[0],
                      CppFunctionCall(name="std::string",
                                      args=[views[1].args[0],
                                            views[1].args[1]])])
        else:  # pragma: no cover - the table has no other CHARACTER entry
            return None
    else:
        body = CppFunctionCall(name=_rn(upper, int_width, real_width),
                               args=args)

    thunk = CppLambdaExpr(capture="", params=params, body=body,
                          return_type=_types[sig[0]])
    return CppReinterpretCast(target_type="void*",
                              inner=CppUnaryOp(op="+", operand=thunk))


def contained_proc_address(name: str) -> CppExpression:
    """The code address of a CONTAINS (internal) procedure, by its name.

    An internal procedure is lowered to a C++ lambda, not to a linker
    symbol, so its address is the closure object's own; the runtime's
    ``f2c::proc_address`` produces the value the ABI's opaque ``void*``
    carries.  ONE producer for every site that hands one out — a
    ``procedure(iface)`` actual (``_wrap_contained_proc``) and the
    right-hand side of a procedure-pointer assignment
    (``wrap_proc_pointer_target``) — so the two can never spell the same
    address differently.  The spelling of the helper lives in
    ``abi/names``; the expression is a plain call so no C++ syntax is
    decided here.

    The name must be spelled exactly as the lambda is DECLARED
    (``lower_to_cppir._lower_one_contained``), and the declaration takes the
    C++-identifier escape (``AbiTarget.safe_ident``): nothing is reserved in
    Fortran outside a type-spec (F2018 6.3.2), so an internal procedure may
    be called ``double`` or ``div`` while ``auto double = [&]...`` is not
    C++.  Same one escape authority as every other emitted identifier
    (AGENTS.md invariant 4) — an address taken with the raw name against an
    escaped declaration is a ``'double_' was not declared`` build failure.
    """
    from alforce.abi.mangle import safe_ident
    from alforce.abi.names import proc_address_fn_name
    return CppFunctionCall(name=proc_address_fn_name(),
                           args=[CppVariableRef(name=safe_ident(name))])


def _wrap_contained_proc(ea: object) -> CppExpression:
    """Wrap an internal (CONTAINS) procedure actual as a code address.

    The spelling is ``contained_proc_address``'s — the same one a
    procedure-pointer assignment asks for — so an actual and an assignment
    of one internal procedure cannot disagree.
    """
    return contained_proc_address(ea.name.lower() if hasattr(ea, 'name') else "")


def _wrap_external_dummy(ea: object,
                         arg_expr: Optional[CppExpression],
                         is_dummy_actual: bool = True) -> CppExpression:
    """Wrap a procedure-pointer actual as the ``void*`` its dummy expects.

    Three producers, and the difference is WHERE the address is already
    stored.  A DUMMY procedure of the caller has no variable of its own —
    its ``_p_*`` parameter slot IS the value.  A procedure-pointer VARIABLE
    (``procedure(iface), pointer :: p``) owns storage, so the reference to
    it is the value and naming a ``_p_p`` slot emits an identifier no
    declaration creates (measured: gap_dg_proc_ptr_10's
    ``F2C_ABI_MODULE(mymod, proc4)(_p_p)``).  A procedure-pointer COMPONENT
    has no such slot either: its lowered member expression already holds the
    code address, so it is passed through — ``f2c_arg(member)`` would take
    the address of the field and the callee would call the struct.
    """
    ea_name = ea.name.lower() if hasattr(ea, 'name') else ""
    if not ea_name:
        return arg_expr if arg_expr is not None else CppLiteral(value="nullptr")
    if not is_dummy_actual:
        return arg_expr if arg_expr is not None else CppLiteral(value="nullptr")
    return CppVariableRef(name=f"_p_{ea_name}")


def proc_pointer_address_name(name: str, gs: Any) -> Optional[str]:
    """The C++ identifier holding the CODE ADDRESS a pointer entity names.

    A procedure pointer is an OBJECT whose value is a code address, so a
    call through it, a reference to it, and an association of it all read
    and write ONE ``void*``.  Where that ``void*`` lives is the only thing
    the producers differ in:

    * a LOCAL pointer (``procedure(iface), pointer :: p``) — the variable
      the unit declares, spelled with its escaped ``cpp_name``;
    * a pointer DUMMY — the ``void*&`` reference the prologue binds to the
      caller's pointer object (``abi.calling._emit_proc_pointer_bindings``),
      spelled under the dummy's own identifier.  Its ``_p_<name>`` slot
      carries the ADDRESS of that object, not the address itself, so naming
      the slot here would call through a ``void**``.

    ``None`` for every other name (a plain procedure dummy's slot is the
    address itself and keeps ``_p_<name>``; a named procedure has no
    storage), so a caller can fall back to the convention its arm owns.
    """
    if gs is None:
        return None
    sym = gs.lookup(name.lower())
    if sym is None or not getattr(sym, 'is_proc_pointer', False):
        return None
    from alforce.abi.mangle import safe_ident
    return sym.cpp_name or safe_ident(name.lower())


def wrap_proc_pointer_target(name: str, is_param: bool,
                             mod_name: str = "",
                             is_internal: bool = False,
                             bind_c_name: str = "",
                             is_proc_pointer: bool = False) -> CppExpression:
    """C++ value for the right-hand side of a procedure-pointer assignment.

    A procedure pointer's value is a code address, and the whole ABI models
    one as an opaque ``void*`` (``arg_classes.py`` ``external_dummy`` /
    ``external_func``).  The producers differ only in where that address
    already lives: a CONTAINS (internal) procedure's lives in its closure
    object, and any other named procedure must have its address taken and
    cast.  A DUMMY's differs by the one fact its declaration states:

    * ``procedure(iface), POINTER :: p`` declares a POINTER OBJECT, so the
      ABI hands over the ADDRESS of that object and the prologue binds the
      body name to the object's VALUE (``void*& p = *_p_p``, see
      ``_emit_proc_pointer_bindings``).  The value is therefore the BODY
      NAME.  Spelling the slot instead asked whether the pointer OBJECT
      exists, which is true for a disassociated pointer too — so
      ``ASSOCIATED(p)`` answered .true. for a null pointer and
      ``ASSOCIATED(p, t)`` compared the variable's address with the code
      address (measured: gap_dg_proc_ptr_36's ``call s(pp, .false.)``,
      where ``ss`` is disassociated and the callee's second check had to
      answer .false.).
    * any other procedure dummy has no body binding (the deref phase skips a
      void-typed parameter), so the code address is behind the slot.

    *is_internal* is the caller's answer to ``is_internal_procedure`` — the
    symbol table's own statement that the name is a CONTAINS child lowered
    to a lambda, which has no linker symbol for ``declared_symbol`` to spell.
    It is the SAME predicate the argument classifier asks before stamping
    ``contained_proc``, so an internal procedure handed over as an actual and
    one assigned to a procedure pointer are answered by one rule.
    *is_proc_pointer* is the DUMMY's own attribute (F2018 R1512) and is the
    same one ``_emit_proc_pointer_bindings`` reads to decide whether a body
    binding exists, so the two cannot disagree about which object the name
    denotes.
    """
    from alforce.abi.mangle import safe_ident
    from alforce.cpp_ir.nodes import CppParam
    if is_internal:
        return contained_proc_address(name)
    if is_param:
        if is_proc_pointer:
            return CppVariableRef(name=safe_ident(name))
        # A plain procedure dummy carries the CODE ADDRESS in its own slot:
        # the caller hands the procedure over directly (F2018 15.5.2.4 —
        # the dummy is associated with the procedure, and this ABI models a
        # code address as the opaque ``void*``), so the value here IS the
        # slot.  Dereferencing it read the first bytes of the target
        # function's machine code as though they were an address — measured:
        # gap_dg_proc_ptr_result_3's ``psub => x``, which stored
        # 0xe5894855fa1e0ff3 in ``psub`` and then called it (SIGSEGV), while
        # spelling the slot directly runs the reference's own result.
        #
        # Contrast the POINTER case above: ``procedure(iface), POINTER :: p``
        # is a POINTER OBJECT, so the ABI hands over the OBJECT's address and
        # the prologue binds the name to its value (``void*& p = *_p_p``).
        # The two declarations therefore differ by exactly the level of
        # indirection their slot has, which is the fact ``is_proc_pointer``
        # states.
        from alforce.abi.calling import param_void_ptr_name as _pvpn2
        return CppVariableRef(name=_pvpn2(CppParam(
            name=safe_ident(name), type=CppFundamentalType("void", 0),
            is_void_ptr=True)))
    from alforce.abi.target import DEFAULT_TARGET
    # ``declared_symbol`` is the authority the DEFINITION and its forward
    # declaration are emitted from, so a reference to a named procedure can
    # never disagree with them.  *mod_name* is the module that DEFINES it
    # (``hir.proc_owner.module_proc_owner``), needed because a module
    # procedure's address exists only at its module-mangled symbol.
    return CppReinterpretCast(
        target_type="void*",
        inner=CppAddrOf(inner=CppVariableRef(
            name=bind_c_name or DEFAULT_TARGET.declared_symbol(
                name, mod_name))))


def _wrap_char_star(arg_expr: CppExpression, ea: object, temp_counter: int,
                    char_len: int, callee_is_assumed_char: bool,
                    is_const_lvalue: bool = False,
                    is_bare_c_array: bool = False,
                    is_raw_ptr: bool = False,
                    is_descriptor_view: bool = False,
                    is_substr_lvalue: bool = False,
                    int_width: int = 4, real_width: int = 4,
                    declared_cpp_type: Optional[CppType] = None,
                    ) -> Tuple[CppExpression, List[CppStatement], int,
                               Optional[CppExpression]]:
    """CHARACTER actual argument: pass a data pointer + optional hidden length."""
    extra_stmts: List[CppStatement] = []
    tc = temp_counter
    second_arg: Optional[CppExpression] = None
    # COMMON CHARACTER members are already lowered to a void* cast by
    # call_hir (common_ref has no .data()) — pass through, but the ABI still
    # owes the hidden length slot.  Fortran passes a string length after
    # EVERY CHARACTER argument (see needs_hidden_char_len), and the value is
    # the ACTUAL's element length; returning None here left the slot to the
    # trailing padding, which fills it with 0, so the callee built a
    # zero-length view and LEN(A) answered 0 for a CHARACTER*20 (silent wrong
    # value, not a build failure — no corpus call site passes a COMMON
    # CHARACTER).  The length is a compile-time constant of the actual's
    # declared type, which declared_cpp_type carries for this case (call_hir
    # answers it from the COMMON symbol, the same symbol the void* cast above
    # was chosen from).
    from alforce.cpp_ir.expressions import CppReinterpretCast as _CRC
    if isinstance(arg_expr, _CRC) \
            and getattr(arg_expr, 'target_type', '') == 'void*':
        from alforce.cpp_ir.cpp_types import CppStringType as _CppStrT
        if isinstance(declared_cpp_type, _CppStrT) \
                and declared_cpp_type.length > 0:
            return arg_expr, extra_stmts, tc, CppLiteral(
                value=str(declared_cpp_type.length))
        return arg_expr, extra_stmts, tc, None
    if _is_simple_var(ea) or _is_array_elem_var(ea):
        wrapped, second_arg = _wrap_char_star_lvalue(
            arg_expr, ea, char_len, callee_is_assumed_char, is_const_lvalue,
            is_bare_c_array, is_raw_ptr, is_descriptor_view,
            int_width, real_width)
        return wrapped, extra_stmts, tc, second_arg
    if is_substr_lvalue and not is_const_lvalue:
        # Addressable variable substring actual (s(lo:hi) / arr(i)(lo:hi)):
        # the callee binds a region of the PARENT's storage, so a write lands
        # there (Fortran passes variable substrings by reference; a temporary
        # copy would lose INTENT(OUT)/INOUT writes) — ``substring_arg_parts``
        # owns both halves, from the runtime section the node already
        # renders.  ``is_const_lvalue`` is derived from a NAMED variable
        # (call_hir), so it is never set for a substring node and this guard
        # is structural; a const PARENT still goes by reference, which is the
        # case that helper's cv-stripping exists for.
        substr_result = substring_arg_parts(arg_expr, int_width, real_width)
        if substr_result is not None:
            wrapped, second_arg = substr_result
            return wrapped, extra_stmts, tc, second_arg
        # Fall through: not an addressable character substring after all
        # (array slice / unknown bounds) — keep the temporary-copy path.
    # AN ARRAY-VALUED CHARACTER ACTUAL THAT IS NOT A NAMED VARIABLE.
    #
    # ``pp%name`` over an array of a derived type (F2018 9.7.2) and its
    # sections (``pp(1::2)%name``) denote ARRAYS, and the classification
    # flags above only describe DECLARED objects — a whole-array part
    # reference is neither ``_is_simple_var`` nor ``_is_array_elem_var``, so
    # it fell through to the scalar temporary.
    #
    # The scalar path then copied the WHOLE array into one ``fstring<N>``
    # (``f2c::fstring<10>(f2c::part_ref(pp, ...))``) — no such constructor
    # exists, and there could not be one: the shape does not fit into a
    # scalar.  What the flat CHARACTER ABI wants is the elements' character
    # buffer plus the hidden element length, exactly what a declared array
    # actual passes.  The view's own ``to_arr()`` materializes a CONTIGUOUS
    # element array — required here, because the component fields of a
    # derived type's array are interleaved with the other components, so
    # their bytes are not one buffer — and ``char_array_elems`` is the one
    # place that names "this buffer is the element array".
    #
    # The RANK is read from the actual's resolved type, which is where
    # Fortran's argument association reads it (F2018 15.5.2.4); ``ea`` is
    # the HIR expression the classifier already answered.
    if _is_char_array_actual(ea, char_len):
        from alforce.abi.names import char_array_elems_fn_name
        temp_arr = f"_f2c_arr_{temp_counter + 1}"
        extra_stmts.append(CppVarDecl(
            name=temp_arr, type=CppFundamentalType("auto", 0),
            init_expr=CppMethodCall(target=arg_expr, method="to_arr", args=[])))
        return (CppFunctionCall(name=char_array_elems_fn_name(),
                                args=[CppVariableRef(name=temp_arr)]),
                extra_stmts, temp_counter + 1, CppLiteral(value=str(char_len)))
    return _wrap_char_star_temp(
        arg_expr, temp_counter, char_len, callee_is_assumed_char)


def _is_char_array_actual(ea: object, char_len: int) -> bool:
    """Whether *ea*'s resolved type says the CHARACTER actual is an ARRAY.

    One reader of one fact: ``ea.cpp_type``, the type the expression
    resolved to.  A rank-1-or-more CHARACTER array answers True; a scalar
    (including a substring, whose type is a scalar CHARACTER) answers False
    and keeps the existing temporary-copy path.

    ``char_len <= 0`` is refused because then the actual is not a
    fixed-element-length CHARACTER array the flat ABI can describe — that
    shape is the unknown-length path's question, not this one's.
    """
    if char_len <= 0:
        return False
    from alforce.cpp_ir.cpp_types import CppArrayType as _CArrT
    t = getattr(ea, 'cpp_type', None)
    return isinstance(t, _CArrT)


def _wrap_char_star_lvalue(arg_expr: CppExpression, ea: object,
                           char_len: int, callee_is_assumed_char: bool,
                           is_const_lvalue: bool = False,
                           is_bare_c_array: bool = False,
                           is_raw_ptr: bool = False,
                           is_descriptor_view: bool = False,
                           int_width: int = 4, real_width: int = 4,
                           ) -> Tuple[CppExpression, Optional[CppExpression]]:
    """Wrap an addressable CHARACTER lvalue (no temporary copy)."""
    if is_bare_c_array:
        # Cross-file module explicit-shape CHARACTER array: the C++ view is
        # a bare C array (``extern f2c::fstring<N> ...[M]``, no ``.data()``
        # member) — the array name itself decays to the data pointer, the
        # same view the ``array`` ABI uses for these symbols.  The hidden
        # element length is still passed (the Fortran ABI appends a string
        # length after every CHARACTER argument, array actuals included).
        wrapped = arg_expr
    elif is_descriptor_view:
        # Cross-file module ALLOCATABLE/POINTER (deferred-shape) CHARACTER
        # array: its linker symbol is a native-Fortran descriptor
        # (``f2c::fortran_array``), whose raw-pointer accessor is ``.base()``
        # — not ``.data()`` (``void* data`` is a descriptor FIELD).  Same
        # view the ``array`` ABI uses for these symbols (wrap_call_arg's
        # is_descriptor_view branch), so whole-CHARACTER-array actuals and
        # non-CHARACTER-array actuals pass their data identically.  The
        # hidden element length is still appended below.
        wrapped = CppMethodCall(target=arg_expr, method="base", args=[])
    elif is_const_lvalue:
        # INTENT(IN) CHARACTER dummy forwarded to a callee: the ABI deref
        # block restored it as const fstring<N>&, so .data() yields a
        # const char* — the void* ABI needs the const-safe f2c_arg adapter
        # (same treatment as the scalar path in wrap_call_arg; f2c_arg
        # strips cv-qualifiers and, for fstring, forwards the data buffer).
        wrapped = CppF2CArg(inner=arg_expr, int_width=int_width, real_width=real_width)
    else:
        wrapped = CppDataRef(inner=arg_expr)
    # The hidden CHARACTER length slot: a literal, a runtime .size() call, or
    # None when the actual contributes no hidden length.  Declared as the
    # CppExpression base so each branch below assigns what it actually builds.
    second_arg: Optional[CppExpression]
    second_arg = None
    # The hidden length slot follows a CHARACTER actual regardless of the
    # callee dummy's declared type: an implicit-interface call passes by
    # position and the ACTUAL's own type fixes the ABI, so a misaligned
    # CHARACTER actual (shifted past an INTEGER dummy / surplus beyond
    # the last dummy — gap_misaligned_char_actuals) still carries its
    # length.  char_len (the classifier's authority) decides whether a
    # slot exists; callee_is_assumed_char only selects the runtime
    # .size() value for a char_len == 0 actual.
    if char_len <= 0 and not callee_is_assumed_char:
        return wrapped, second_arg  # non-CHARACTER actual: no hidden length
    if char_len > 0:
        # Fixed-length callee dummy (CHARACTER(n)): pass the declared
        # length; CHARACTER*(*) callee dummies receive the element length
        # as the callee's hidden-length ABI slot.
        second_arg = CppLiteral(value=str(char_len))
    elif _is_simple_var(ea) and isinstance(arg_expr, CppVariableRef):
        # Assumed-length actual: only the runtime length is known — pass the
        # view's .size() as the callee's hidden-length ABI slot.
        second_arg = CppFunctionCall(
            name=f"{arg_expr.safe_name}.size", args=[])
    elif _is_array_elem_var(ea):
        # Assumed-length CHARACTER array element
        # (CHARACTER(LEN=*) :: A(N) element) as the actual: its length is
        # a runtime value, not the compile-time 0 the classifier can
        # resolve — pass the ELEMENT VIEW's .size() (Fortran
        # LEN(A(I))), as the callee's hidden-length ABI slot.  A true
        # CHARACTER(LEN=0) element yields .size() == 0, so the
        # empty-string case stays correct.
        second_arg = CppMethodCall(target=arg_expr, method="size", args=[])
    return wrapped, second_arg


def substring_arg_parts(arg_expr: CppExpression, int_width: int = 4,
                        real_width: int = 4,
                        ) -> Optional[Tuple[CppExpression, CppExpression]]:
    """The two ABI halves of an addressable CHARACTER substring actual
    (``s(lo:hi)`` / ``arr(i)(lo:hi)``).

    THE rule for what a substring actual hands a ``void*`` slot, shared by
    BOTH call forms (``wrap_call_arg``'s char_star arm and
    ``lowering.expr_hir._collect_call_arg_exprs``'s char_star arm) so the two
    cannot state the answer twice.

    A substring is a contiguous region of its parent's storage and a
    definable actual argument — gfortran/ifort pass its address, and the
    callee's ``fstring<N>&`` deref (plain ``char data_[N]`` layout) aliases
    exactly that region.  A temporary copy would destroy INTENT(OUT)/INOUT
    writes when the temporary goes out of scope.

    BOTH halves come from the runtime SECTION the lowering already renders
    for this node — ``s({lo, hi})``, a ``substr_proxy`` — because that proxy
    is what DEFINES a substring's two facts:

    * ``.data()`` is the first CHARACTER of the region (the parent's storage
      plus the lower bound), for every bound form: constant, variable and
      the open ``s(lo:)`` whose ``-1`` marker ``substr_bounds`` resolves
      against the parent's own length;
    * ``.size()`` is ``LEN(s(lo:hi))`` — the SUBSTRING's length, never the
      parent's, and again for every bound form.

    It is handed over through ``f2c_arg`` because a ``substr_proxy``'s
    ``data()`` is ``const char*`` (the section may belong to a read-only
    object).  ``f2c_arg`` is this codebase's cv-stripping boundary for
    exactly that shape — "A CHARACTER dummy is restored as fstring<N>&, so
    the callee reads those bytes as character storage" (common.h) — and the
    association is with the PARENT's storage either way, which is what makes
    the callee's write land in the parent.

    Returns ``(wrapped, second_arg)``, or None when the node is not a
    character substring's section value (a CHARACTER array SECTION, or a
    node the comparison lowering rewrote to a bare char access) — the caller
    keeps its own path for those.
    """
    if not isinstance(arg_expr, CppSubstringRef):
        return None
    if arg_expr.is_char_array or arg_expr.address_mode or arg_expr.single_char:
        # Not the section VALUE of a character substring: a CHARACTER array
        # section has no single storage region to alias, and the other two
        # render something that is not a ``substr_proxy`` (``&s(lo)`` /
        # ``s(lo)``, the comparison lowering's char access).
        return None
    wrapped = CppF2CArg(inner=CppDataRef(inner=arg_expr), int_width=int_width,
                        real_width=real_width)
    second_arg = CppMethodCall(target=arg_expr, method="size", args=[])
    return wrapped, second_arg


def _wrap_char_star_temp(arg_expr: CppExpression, temp_counter: int,
                         char_len: int, callee_is_assumed_char: bool
                         ) -> Tuple[CppExpression, List[CppStatement], int,
                                    Optional[CppExpression]]:
    """Wrap a non-addressable CHARACTER expression via a temporary copy."""
    tc = temp_counter + 1
    temp_name = f"_f2c_cat_{tc}"
    extra_stmts: List[CppStatement] = []
    if char_len > 0 or isinstance(arg_expr, CppStringLiteral):
        # Fixed-length CHARACTER actual: a compile-time string literal's
        # length is known even when it is zero (''), so both `'hello'` and
        # `''` take the fstring<N> path (CHARACTER(LEN=0) is legal Fortran).
        extra_stmts.append(CppVarDecl(
            name=temp_name, type=CppFundamentalType("auto", 0),
            init_expr=CppFunctionCall(
                name=fstring_type_name(char_len), args=[arg_expr])))
        # Hidden length slot whenever the actual is CHARACTER: char_len is
        # the actual's element length (a whole CHARACTER array actual's
        # element length is exactly the value the callee's hidden slot
        # expects).  char_len > 0 decides regardless of the callee dummy's
        # declared type (misaligned implicit-interface surplus actuals
        # keep their slot — gap_misaligned_char_actuals); the ABI passes a
        # length after every CHARACTER argument, fixed-length and
        # CHARACTER*(*) dummies, CHARACTER ARRAY dummies included (see
        # needs_hidden_char_len).
        second_arg: Optional[CppExpression] = (
            CppLiteral(value=str(char_len))
            if (callee_is_assumed_char or char_len > 0) else None)
    else:
        # Unknown-length CHARACTER expression (TRIM, substring, ...): the temp
        # (std::string / fstring_view) is not a null-terminated C string, so
        # `-1` is NOT usable — pass the data pointer plus the runtime length.
        extra_stmts.append(CppVarDecl(
            name=temp_name, type=CppFundamentalType("auto", 0),
            init_expr=arg_expr))
        second_arg = CppFunctionCall(name=f"{temp_name}.size", args=[])
    wrapped = CppDataRef(inner=CppVariableRef(name=temp_name))
    return wrapped, extra_stmts, tc, second_arg


def _wrap_char_star_null(temp_counter: int,
                         ) -> Tuple[CppExpression, List[CppStatement], int,
                                    Optional[CppExpression]]:
    """Non-character scalar passed to a CHARACTER*(*) dummy (NASTRAN
    "pass 0 for empty string" trick): pass a null data pointer plus
    a zero hidden length.  The callee sees a zero-length string."""
    tc = temp_counter + 1
    temp_name = f"_f2c_cat_{tc}"
    # Declared as List[CppStatement] (the return slot's type): a bare
    # inference would make it list[CppVarDecl], which does not satisfy the
    # invariant list slot even though every element is a statement.
    extra_stmts: List[CppStatement] = [CppVarDecl(
        name=temp_name,
        type=CppPointerType(pointee_type=CppFundamentalType("void", 0)),
        init_expr=CppLiteral(value="nullptr"))]
    return CppVariableRef(name=temp_name), extra_stmts, tc, CppLiteral(value="0")


def _is_simple_var(expr: object) -> bool:
    """True if *expr* is a HIR simple variable reference (addressable lvalue).

    Duck-typed instead of importing HIR classes: the ABI layer must not
    depend on ``src.hir`` (audit finding 16).  A HIR simple variable
    carries ``name`` and none of ``indices``/``args``/``start``
    (array-element, call, and substring refs all have one of those).
    ``CppExpression`` excludes lowered CppIR nodes (which also carry
    ``name`` but live in a different layer).
    """
    return (expr is not None
            and not isinstance(expr, CppExpression)
            and hasattr(expr, 'name')
            and not hasattr(expr, 'indices')
            and not hasattr(expr, 'args')
            and not hasattr(expr, 'start'))


def _is_array_elem_var(expr: object) -> bool:
    """True if *expr* is a HIR array-element reference (addressable lvalue).

    Duck-typed: carries ``name`` and ``indices`` (HirArrayRef); ``start``
    must be absent — HirSubstringRef also carries name/indices but is a
    (start:end) substring, not an addressable whole element.  Not a
    CppExpression (lowered CppIR nodes carry ``name`` too)."""
    return (expr is not None
            and not isinstance(expr, CppExpression)
            and hasattr(expr, 'name')
            and hasattr(expr, 'indices')
            and not hasattr(expr, 'start'))
