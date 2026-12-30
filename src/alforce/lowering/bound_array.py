"""Post-seal array, section, constructor, implied-DO, and array/elemental intrinsic lowering."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence

from alforce.abi.mangle import safe_ident
from alforce.abi.names import (
    as_rank_fn_name,
    complex_ctor_name,
    default_int_type_name,
    default_logical_type_name,
    default_real_type_name,
    ew_map_fn_name,
    int_cast_type_name,
    matmul_operand_fn_name,
    open_section_arg,
    range_type_name,
    read_tuple_fn_name,
    real_cast_type_name,
    value_of_fn_name,
)
from alforce.abi.types import type_to_string
from alforce.lowering.bound_guards import (
    expr_const_in_domain,
    expr_rank_in_domain,
    expr_type_in_domain,
    guarded_case_value,
    guarded_case_value_or_none,
    uniform_guarded_value,
    uniform_guarded_value_or_none,
)
from alforce.cpp_ir.cpp_types import (
    CppArrayType,
    CppFundamentalType,
    CppNamedType,
    CppPointerType,
    CppStringType,
    CppTemplateType,
    CppType,
    KIND_CLASS_DESC,
    KIND_PTR_ARRAY,
    KIND_SCALAR_PTR,
    is_aliased_logical_cpp_type,
)
from alforce.cpp_ir.expressions import (
    CppAggregateInit,
    CppAsLogical,
    CppBinaryOp,
    CppExpression,
    CppF2CAbiCall,
    CppF2CArg,
    CppFortranArrayRef,
    CppFunctionCall,
    CppIifeExpr,
    CppIndirectCall,
    CppInitializerList,
    CppLambdaExpr,
    CppLiteral,
    CppMemberAccess,
    CppMethodCall,
    CppParenExpr,
    CppReinterpretCast,
    CppSliceRange,
    CppSliceRef,
    CppStaticCast,
    CppStringLiteral,
    CppSubscript,
    CppSubstringRef,
    CppTemplateInstantiation,
    CppUnaryOp,
    CppVariableRef,
)
from alforce.hir.bound_program import BoundProgram
from alforce.hir.semantic_builder import (
    source_array_subscripts,
    source_field,
    source_implied_do_all_parts,
    source_scalar_bool,
    source_scalar_str,
    source_single_field,
    source_substring_parts,
)
from alforce.hir.semantic_plans import BoundExpression, ShapeForm, ShapeSpec, ShapeState
from alforce.hir.semantic_values import (
    AssumedCharacterLength,
    AssumedTypeExpr,
    ConstArrayValue,
    DefaultCharacterLength,
    DeferredCharacterLength,
    SpecificationCharacterLength,
    DerivedTypeExpr,
    EntityID,
    EntityKind,
    ExplicitCharacterLength,
    ExplicitKind,
    IntegerLiteral,
    IntrinsicCategory,
    IntrinsicTypeExpr,
    NoCharacterLength,
    NodeID,
    ReferenceID,
    Role,
    ScalarConstValue,
    ScopeKind,
    TypeExpr,
    UnlimitedPolymorphicTypeExpr,
)
from alforce.hir.source_model import (
    ActualKeywordToken,
    SourceActual,
    SourceChild,
    SourceNode,
    SourceSequenceValue,
    SourceSyntaxClass,
)
from alforce.intrinsics import (
    ARRAY_INQUIRY_ARRAY_INTRINSICS,
    ARRAY_REDUCTION_INTRINSICS,
    ARRAY_TRANSFORM_DUMMY_NAMES,
    ARRAY_TRANSFORM_INTRINSICS,
    CAST_KIND_INTRINSICS,
    ELEMENTAL_ARRAY_DIRECT,
    ELEMENTAL_INTRINSICS,
    KEYWORD_DUMMY_ORDER,
    KIND_SELECTOR_VALUE_ARITY,
    MASK_KIND_INTRINSICS,
    OPERAND_AS_WRITTEN_INTRINSICS,
    OPERAND_KIND_INTRINSICS,
    ORDERED_ARGUMENT_INTRINSICS,
    TAGGED_INTRINSIC_ARGS,
    TYPE_ONLY_INQUIRY_INTRINSICS,
    VALUE_KIND_INTRINSICS,
    complex_ctor_for_kind,
    conversion_cast_width,
    runtime_name,
    type_directed_runtime_name,
)
from alforce.type_mapping import (
    ARR_TEMPLATE,
    arr_type_name,
    fstring_dyn_type_name,
    fstring_type_name,
    ptr_array_element_char_len_deferred,
    ptr_array_element_type,
    ptr_array_type_name,
    scalar_ptr_type_name,
)

LowerExprFn = Callable[
    [BoundProgram, NodeID, int, int, Mapping[str, str] | None],
    CppExpression,
]
LowerScalarConstFn = Callable[
    [ScalarConstValue, TypeExpr | None, int],
    CppExpression,
]

ARRAY_OP_INTRINSICS: frozenset[str] = frozenset({
    "SIZE",
    "SHAPE",
    "LBOUND",
    "UBOUND",
    "RANK",
    "MAXLOC",
    "MINLOC",
    "FINDLOC",
    "DOT_PRODUCT",
    "TRANSFER",
    *ARRAY_REDUCTION_INTRINSICS,
    *ARRAY_TRANSFORM_INTRINSICS.keys(),
    *ARRAY_INQUIRY_ARRAY_INTRINSICS.keys(),
})


def deferred_shape_spec(domain: object, arena: object, rank: int) -> ShapeSpec:
    """Construct a deferred-shape ShapeSpec of *rank* under *domain*."""
    from alforce.hir.guards import GuardArena
    from alforce.hir.semantic_plans import DimensionPlan, NoBoundExpression
    from alforce.hir.semantic_values import GuardedCase, GuardedValue, GuardID

    assert isinstance(arena, GuardArena) and isinstance(domain, GuardID)
    false_g = arena.false()
    form_gv = GuardedValue(
        domain=domain,
        cases=(GuardedCase(domain, ShapeForm.DEFERRED_SHAPE, ()),),
        missing=false_g,
        conflict=false_g,
        unknown=false_g,
        evidence=(),
    )
    rank_gv = GuardedValue(
        domain=domain,
        cases=(GuardedCase(domain, rank, ()),),
        missing=false_g,
        conflict=false_g,
        unknown=false_g,
        evidence=(),
    )
    empty_gv: GuardedValue[int] = GuardedValue(
        domain=domain,
        cases=(),
        missing=domain,
        conflict=false_g,
        unknown=false_g,
        evidence=(),
    )
    dims = tuple(
        DimensionPlan(NoBoundExpression(), NoBoundExpression(), empty_gv, empty_gv)
        for _ in range(rank)
    )
    return ShapeSpec(form=form_gv, rank=rank_gv, dimensions=dims, codimensions=())


def explicit_kind_width(type_expr: TypeExpr | None) -> int | None:
    """Return explicit kind byte width from an IntrinsicTypeExpr, or None."""
    if (
        isinstance(type_expr, IntrinsicTypeExpr)
        and isinstance(type_expr.kind, ExplicitKind)
        and isinstance(type_expr.kind.expression, IntegerLiteral)
    ):
        return type_expr.kind.expression.value
    return None


def type_expr_to_cpp(
    type_expr: TypeExpr,
    int_width: int,
    real_width: int,
    *,
    program: BoundProgram | None = None,
) -> CppType:
    """Convert a TypeExpr into its scalar CppType representation."""
    if isinstance(type_expr, UnlimitedPolymorphicTypeExpr):
        from alforce.type_mapping import unlimited_polymorphic_cpp_type
        return unlimited_polymorphic_cpp_type()
    if isinstance(type_expr, AssumedTypeExpr):
        from alforce.type_mapping import assumed_type_element_type
        return assumed_type_element_type()
    if isinstance(type_expr, DerivedTypeExpr):
        if type_expr.type_id.defining_entity.kind is EntityKind.SYNTHETIC:
            return CppPointerType(pointee_type=CppFundamentalType("void", 0))
        if program is not None:
            names = program.names_for(type_expr.type_id.defining_entity)
            if names:
                return CppNamedType(name=names[0].emitted_name)
        return CppNamedType(name=f"type_{type_expr.type_id.defining_entity.item_position}")
    if not isinstance(type_expr, IntrinsicTypeExpr):
        raise ValueError(f"unsupported TypeExpr in bound lowering: {type_expr!r}")
    kw = explicit_kind_width(type_expr) or 0
    if type_expr.category is IntrinsicCategory.INTEGER:
        w = kw if kw > 0 else int_width
        return CppFundamentalType(name=default_int_type_name(w), size=w)
    if type_expr.category is IntrinsicCategory.REAL:
        w = kw if kw > 0 else real_width
        return CppFundamentalType(name=default_real_type_name(w), size=w)
    if type_expr.category is IntrinsicCategory.COMPLEX:
        w = kw if kw > 0 else real_width
        return CppFundamentalType(name=complex_ctor_name(w), size=w * 2)
    if type_expr.category is IntrinsicCategory.CHARACTER:
        n = (
            type_expr.character_length.expression.value
            if isinstance(type_expr.character_length, ExplicitCharacterLength)
            and isinstance(type_expr.character_length.expression, IntegerLiteral)
            else 1
        )
        char_kind = kw if kw > 0 else 1
        return CppStringType(length=n, char_kind=char_kind)
    w = kw if kw > 0 else int_width
    return CppFundamentalType(name=default_logical_type_name(w), size=w)


def shape_to_cpp_array_type(elem_cpp: CppType, shape: ShapeSpec) -> CppArrayType:
    """Wrap *elem_cpp* in a CppArrayType matching explicit *shape*."""
    extents: list[str] = []
    lower_bounds: list[str] = []
    for dim in shape.dimensions:
        lb = uniform_guarded_value_or_none(dim.lower_value)
        if lb is None:
            lb = 1
        ub = uniform_guarded_value_or_none(dim.upper_value)
        if ub is None:
            ub = 0
        ext = min(2147483647, max(0, ub - lb + 1))
        extents.append(str(ext))
        lower_bounds.append(str(lb))
    return CppArrayType(
        element_type=elem_cpp,
        extents=extents,
        lower_bounds=lower_bounds,
    )


def alloc_array_result_elem_and_rank(
    type_expr: TypeExpr,
    shape: ShapeState,
    int_width: int,
    real_width: int,
    *,
    program: BoundProgram | None = None,
) -> tuple[CppType, str, int]:
    """Return ``(elem_cpp_type, elem_cpp_name, rank)`` for an ALLOCATABLE array result descriptor."""
    from alforce.cpp_ir.cpp_types import is_packed_char_array
    from alforce.hir.semantic_values import IntentMode as _IM_aa
    from alforce.type_mapping import fstring_type_name

    syn_role = Role(
        entity_kind=EntityKind.DATA,
        parameter=False,
        statement_function=False,
        dummy=False,
        result=True,
        component=False,
        optional=False,
        value=False,
        intent=_IM_aa.UNSPECIFIED,
        allocatable=True,
        pointer=False,
        target=False,
        polymorphic=False,
        save=False,
        external=False,
        intrinsic=False,
        contiguous=False,
        volatile=False,
        asynchronous=False,
    )
    arr_t = decl_cpp_type(type_expr, shape, syn_role, int_width, real_width, program=program)
    if not isinstance(arr_t, CppArrayType) or not arr_t.owning_descriptor:
        raise ValueError(f"expected owning descriptor array type for allocatable array result, got {arr_t!r}")
    elem_name = fstring_type_name(0) if is_packed_char_array(arr_t) else type_to_string(arr_t.element_type)
    return arr_t.element_type, elem_name, len(arr_t.extents)


def decl_cpp_type(
    type_expr: TypeExpr,
    shape: ShapeState,
    role: Role | None,
    int_width: int,
    real_width: int,
    *,
    program: BoundProgram | None = None,
) -> CppType:
    """Resolve the C++ declaration type for an entity or component from (TypeExpr, ShapeState, Role)."""
    elem_cpp = type_expr_to_cpp(type_expr, int_width, real_width, program=program)
    if isinstance(type_expr, IntrinsicTypeExpr) and type_expr.category is IntrinsicCategory.CHARACTER:
        clen = type_expr.character_length
        is_const_len = (
            isinstance(clen, ExplicitCharacterLength)
            and isinstance(clen.expression, IntegerLiteral)
        )
        if isinstance(clen, DeferredCharacterLength) or (
            (bool(role and (role.allocatable or role.pointer)))
            and not is_const_len
            and not isinstance(clen, (DefaultCharacterLength, AssumedCharacterLength, NoCharacterLength))
        ):
            char_k = explicit_kind_width(type_expr) or 0
            elem_cpp = CppStringType(length=0, deferred=True, char_kind=char_k)

    is_ptr = bool(role and role.pointer)
    if is_ptr and role and role.entity_kind is EntityKind.PROCEDURE:
        return CppPointerType(pointee_type=CppFundamentalType("void", 0))
    is_alloc = bool(role and role.allocatable)
    is_poly_decl = isinstance(type_expr, UnlimitedPolymorphicTypeExpr) or (
        isinstance(type_expr, DerivedTypeExpr)
        and type_expr.polymorphic
        and bool(role and (role.dummy or role.allocatable or role.pointer or role.polymorphic))
    )
    if isinstance(type_expr, DerivedTypeExpr) and is_poly_decl:
        from alforce.type_mapping import class_desc_type_name
        elem_cpp = CppTemplateType(
            kind=KIND_CLASS_DESC,
            name=class_desc_type_name(type_to_string(elem_cpp)),
            element_type=elem_cpp,
        )

    if isinstance(shape, ShapeSpec):
        rank = len(shape.dimensions)
        if is_poly_decl:
            return CppArrayType(
                element_type=elem_cpp,
                extents=["0"] * rank,
            )
        if is_ptr:
            if role and role.component:
                # Derived-type POINTER array components share the native
                # Fortran array descriptor layout with ALLOCATABLE array
                # components (gfortran 40 + 24*rank B, ifx 48 + 24*rank B).
                # Using f2c::ptr_array (136 B internal layout) misaligns both
                # the descriptor fields and any trailing components across a
                # mixed-build ABI boundary.
                exts_ptr = ["0"] * rank
                if isinstance(elem_cpp, CppStringType) and elem_cpp.deferred:
                    packed = CppStringType(
                        length=0,
                        deferred=True,
                        allocatable=False,
                        pointer_view=False,
                        char_kind=elem_cpp.char_kind,
                    )
                    return CppArrayType(
                        element_type=packed,
                        extents=exts_ptr,
                        owning_descriptor=True,
                    )
                return CppArrayType(
                    element_type=elem_cpp,
                    extents=exts_ptr,
                    owning_descriptor=True,
                )
            len_def = ptr_array_element_char_len_deferred(elem_cpp)
            p_elem = ptr_array_element_type(elem_cpp)
            is_ar = any(c.value is ShapeForm.ASSUMED_RANK for c in shape.form.cases)
            ptr_rank = 0 if is_ar else rank
            return CppTemplateType(
                kind=KIND_PTR_ARRAY,
                name=ptr_array_type_name(type_to_string(p_elem), rank=ptr_rank),
                element_type=p_elem,
                rank=ptr_rank,
                char_len_deferred=len_def,
            )
        if is_alloc:
            exts_alloc = ["0"] * rank
            if isinstance(elem_cpp, CppStringType) and elem_cpp.deferred:
                packed = CppStringType(
                    length=0,
                    deferred=True,
                    allocatable=False,
                    pointer_view=False,
                    char_kind=elem_cpp.char_kind,
                )
                return CppArrayType(
                    element_type=packed,
                    extents=exts_alloc,
                    owning_descriptor=True,
                )
            return CppArrayType(
                element_type=elem_cpp,
                extents=exts_alloc,
                owning_descriptor=True,
                alloc_contiguous=True,
            )
        return shape_to_cpp_array_type(elem_cpp, shape)

    if is_poly_decl:
        return elem_cpp
    if is_alloc:
        if isinstance(elem_cpp, CppStringType):
            return CppStringType(
                length=elem_cpp.length,
                deferred=True,
                allocatable=True,
                char_kind=elem_cpp.char_kind,
                # A DEFERRED-length ALLOCATABLE CHARACTER that is a
                # DERIVED-TYPE COMPONENT is split record storage, not the
                # contiguous {data,len} descriptor a variable/dummy is (see
                # type_mapping.char_component_storage_type_name).  This is
                # the reference compilers' record layout (gcc/fortran
                # resolve.cc ``resolve_fl_derived0`` hoists the length; ifx
                # stores one 48-byte descriptor inline).  Only a DEFERRED
                # length is hoisted: a FIXED-length allocatable component
                # (``character(5), allocatable``) stores a lone data pointer
                # and no length word, so it keeps its prior representation
                # (``elem_cpp.deferred`` is the discriminator — the fixed
                # form arrives here not-deferred).  ``role.component`` tells a
                # component from a variable/dummy.
                component_storage=bool(role and role.component and elem_cpp.deferred),
            )
        return CppTemplateType(
            kind=KIND_SCALAR_PTR,
            name=scalar_ptr_type_name(type_to_string(elem_cpp)),
            element_type=elem_cpp,
        )
    if is_ptr:
        if isinstance(elem_cpp, CppStringType):
            is_def = isinstance(type_expr, IntrinsicTypeExpr) and isinstance(
                type_expr.character_length, DeferredCharacterLength
            )
            decl_len = (
                elem_cpp.length
                if (
                    not is_def
                    and isinstance(type_expr, IntrinsicTypeExpr)
                    and isinstance(type_expr.character_length, ExplicitCharacterLength)
                    and elem_cpp.length > 0
                )
                else 0
            )
            return CppStringType(
                length=decl_len,
                deferred=is_def,
                pointer_view=True,
                char_kind=elem_cpp.char_kind,
            )
        return CppTemplateType(
            kind=KIND_SCALAR_PTR,
            name=scalar_ptr_type_name(type_to_string(elem_cpp)),
            element_type=elem_cpp,
        )
    return elem_cpp


def project_bit_value_kind(
    value: CppExpression, operand_type: TypeExpr | None, int_width: int,
) -> CppExpression:
    """Give a kind-deducing runtime helper the bound integer type of I."""
    width = explicit_kind_width(operand_type) or int_width
    return CppStaticCast(target_type=default_int_type_name(width), inner=value)


def cast_to_c_int_if_wide(
    program: BoundProgram,
    node_id: NodeID,
    expr: CppExpression,
    int_width: int,
) -> CppExpression:
    """Cast 64-bit integer subscript/section bounds to C++ ``int`` for brace initializers."""
    if isinstance(expr, CppLiteral) and expr.lit_type == "INTEGER":
        s_val = expr.value.strip()
        digits = s_val[1:] if s_val[:1] in "+-" else s_val
        if digits.isdigit() and -2147483648 <= int(s_val) <= 2147483647:
            return expr
    kw = explicit_kind_width(expr_type_in_domain(program, node_id)) or int_width
    if kw > 4:
        return CppStaticCast(target_type="int", inner=expr)
    return expr


def const_array_to_cpp(
    val: ConstArrayValue,
    type_expr: TypeExpr,
    int_width: int,
    real_width: int,
    lower_const_scalar: LowerScalarConstFn,
    *,
    for_var_decl: bool = False,
) -> CppExpression:
    """Render a ConstArrayValue either for a declaration initializer or as a C++ value."""
    elems = [lower_const_scalar(el, type_expr, real_width) for el in val.elements]
    if for_var_decl:
        return CppInitializerList(elements=elems)
    elem_cpp_s = type_to_string(type_expr_to_cpp(type_expr, int_width, real_width))
    rank = len(val.shape)
    if rank == 1:
        return CppAggregateInit(type_name=arr_type_name(elem_cpp_s, 1), elements=elems)
    dims_agg = CppAggregateInit(
        type_name=f"std::array<int, {rank}>",
        elements=[CppLiteral(value=str(d), lit_type="INTEGER") for d in val.shape],
    )
    return CppTemplateInstantiation(
        template_name=ARR_TEMPLATE,
        template_args=[elem_cpp_s, str(rank)],
        ctor_args=[dims_agg, CppInitializerList(elements=elems)],
    )


def _entity_shape_for_node(program: BoundProgram, node_id: NodeID) -> ShapeSpec | None:
    bnode = program.node(node_id)
    if not isinstance(bnode.records, tuple):
        return None
    ref_id = next((rec for rec in bnode.records if isinstance(rec, ReferenceID)), None)
    if ref_id is None:
        return None
    bref = program.reference(ref_id)
    if not bref.targets.cases:
        return None
    eid: EntityID = guarded_case_value(bref.targets, program.node(node_id).source_guard, program.guard_arena())
    decls = program.entity(eid).declarations
    if not decls:
        return None
    bdecl = decls[0]
    for sc in bdecl.shape.cases:
        if isinstance(sc.value, ShapeSpec):
            return sc.value
    return None


def _lower_bound_int(
    program: BoundProgram,
    bid: NodeID,
    int_width: int,
    real_width: int,
    lower_expr: LowerExprFn,
    local_vars: Mapping[str, str] | None,
) -> CppExpression:
    be = lower_expr(program, bid, int_width, real_width, local_vars)
    return cast_to_c_int_if_wide(program, bid, be, int_width)


def cray_pointee_info(
    program: BoundProgram,
    entity_id: EntityID,
) -> tuple[EntityID, object] | None:
    """Return (pointer_entity_id, StorageMember) if *entity_id* is a Cray pointee."""
    from alforce.hir.semantic_values import StorageID, StorageKind

    ent = program.entity(entity_id)
    if not ent.declarations:
        return None
    for sc in ent.declarations[0].storage.cases:
        if isinstance(sc.value, StorageID) and sc.value.kind is StorageKind.CRAY_POINTEE:
            splan = program.storage_plan(sc.value)
            if splan.members and isinstance(splan.members[0].alias_anchor, EntityID):
                return (splan.members[0].alias_anchor, splan.members[0])
    return None


def cray_pointee_view_expr(
    program: BoundProgram,
    entity_id: EntityID,
    int_width: int,
    real_width: int,
) -> CppExpression | None:
    """Return live-dereferencing C++ view expression for a Cray pointee."""
    from alforce.cpp_ir.emitter import emit_type
    from alforce.hir.semantic_plans import NoShape, ShapeSpec, StorageMember

    info = cray_pointee_info(program, entity_id)
    if info is None:
        return None
    ptr_eid, mem_obj = info
    assert isinstance(mem_obj, StorageMember)
    ptr_np = program.single_name_for(ptr_eid)
    ptr_name = ptr_np.emitted_name
    texpr = guarded_case_value(mem_obj.type, mem_obj.guard, program.guard_arena())
    shape = guarded_case_value_or_none(mem_obj.shape, mem_obj.guard, program.guard_arena()) or NoShape()
    ptr_uptr = CppStaticCast(
        target_type="uintptr_t",
        inner=CppVariableRef(
            name=ptr_name,
            safe_name=ptr_name,
            module_name=ptr_np.module_name,
        ),
    )

    if isinstance(shape, ShapeSpec):
        from alforce.lowering.bound_expr import lower_bound_expr

        elem_cpp = emit_type(type_expr_to_cpp(texpr, int_width, real_width, program=program))
        extents: list[CppExpression] = []
        lbs: list[CppExpression] = []
        for dim in shape.dimensions:
            lo_val = uniform_guarded_value_or_none(dim.lower_value)
            hi_val = uniform_guarded_value_or_none(dim.upper_value)
            if lo_val is not None:
                lo = int(lo_val)
                lo_expr: CppExpression = CppLiteral(value=str(lo), lit_type="INTEGER")
            elif isinstance(dim.lower_expression, BoundExpression):
                src_lo = dim.lower_expression.source
                lo_expr = lower_bound_expr(
                    program,
                    src_lo if isinstance(src_lo, NodeID) else src_lo.node_id,
                    int_width,
                    real_width,
                )
            else:
                lo = 1
                lo_expr = CppLiteral(value="1", lit_type="INTEGER")

            if lo_val is not None and hi_val is not None:
                ext = max(1, int(hi_val) - int(lo_val) + 1)
                extents.append(CppLiteral(value=str(ext), lit_type="INTEGER"))
                lbs.append(CppLiteral(value=str(int(lo_val)), lit_type="INTEGER"))
            else:
                if hi_val is not None:
                    hi_expr: CppExpression | None = CppLiteral(value=str(int(hi_val)), lit_type="INTEGER")
                elif isinstance(dim.upper_expression, BoundExpression):
                    src_hi = dim.upper_expression.source
                    hi_expr = lower_bound_expr(
                        program,
                        src_hi if isinstance(src_hi, NodeID) else src_hi.node_id,
                        int_width,
                        real_width,
                    )
                else:
                    hi_expr = None
                if hi_expr is None:
                    extents.append(CppLiteral(value="1", lit_type="INTEGER"))
                else:
                    diff = CppBinaryOp(
                        left=CppParenExpr(inner=hi_expr),
                        op=" - ",
                        right=CppParenExpr(inner=lo_expr),
                    )
                    extents.append(
                        CppStaticCast(
                            target_type="ptrdiff_t",
                            inner=CppBinaryOp(left=diff, op=" + ", right=CppLiteral(value="1", lit_type="INTEGER")),
                        )
                    )
                lbs.append(CppStaticCast(target_type="ptrdiff_t", inner=lo_expr))
        from alforce.abi.names import ALIAS_VIEW_TEMPLATE
        return CppTemplateInstantiation(
            template_name=ALIAS_VIEW_TEMPLATE,
            template_args=[elem_cpp, str(len(extents))],
            ctor_args=[
                CppReinterpretCast(target_type=f"{elem_cpp}*", inner=ptr_uptr),
                CppInitializerList(elements=extents),
                CppInitializerList(elements=lbs),
            ],
        )

    t_str = emit_type(type_expr_to_cpp(texpr, int_width, real_width, program=program))
    if isinstance(texpr, IntrinsicTypeExpr) and texpr.category in (
        IntrinsicCategory.INTEGER,
        IntrinsicCategory.REAL,
        IntrinsicCategory.COMPLEX,
        IntrinsicCategory.LOGICAL,
    ):
        from alforce.type_mapping import common_ref_type_name

        return CppFunctionCall(
            name=common_ref_type_name(t_str),
            args=[CppReinterpretCast(target_type="void*", inner=ptr_uptr)],
        )
    return CppParenExpr(
        inner=CppUnaryOp(
            op="*",
            operand=CppReinterpretCast(target_type=f"{t_str}*", inner=ptr_uptr),
        )
    )


def lower_array_ref_or_call(
    program: BoundProgram,
    node_id: NodeID,
    syntax: SourceNode,
    tag: str,
    int_width: int,
    real_width: int,
    lower_expr: LowerExprFn,
    lower_const_scalar: LowerScalarConstFn,
    local_vars: Mapping[str, str] | None = None,
    *,
    is_lhs: bool = False,
    actuals_override: Sequence[tuple[str | None, NodeID]] | None = None,
) -> CppExpression:
    """Lower ArrayRef, SubstringRef, and array-entity FunctionCall nodes."""
    if tag == "SubstringRef":
        sub_parts = source_substring_parts(syntax)
        if sub_parts is None:
            raise ValueError(f"invalid SubstringRef syntax: {node_id}")
        base_name, base_target_id, lo_id, hi_id = sub_parts
        lo_e = (
            _lower_bound_int(program, lo_id, int_width, real_width, lower_expr, local_vars)
            if lo_id is not None
            else CppLiteral(value="1", lit_type="INTEGER")
        )
        hi_e = (
            _lower_bound_int(program, hi_id, int_width, real_width, lower_expr, local_vars)
            if hi_id is not None
            else None
        )
        if base_name is not None:
            bnode = program.node(node_id)
            ref_id = (
                next((r for r in bnode.records if isinstance(r, ReferenceID)), None)
                if isinstance(bnode.records, tuple)
                else None
            )
            if ref_id is None:
                raise ValueError(f"substring node missing ReferenceID: {node_id}")
            eid = guarded_case_value(program.reference(ref_id).targets, bnode.source_guard, program.guard_arena())
            np = program.single_name_for(eid)
            safe_name = np.emitted_name
            eff_mod = np.module_name
            is_file_static = eid.scope.kind in (ScopeKind.MODULE, ScopeKind.SUBMODULE)
            return CppSubstringRef(
                name=safe_name if (eff_mod or is_file_static) else base_name,
                safe_name=safe_name,
                lo=lo_e,
                hi=hi_e,
                module_name=eff_mod,
            )

        assert base_target_id is not None
        tgt_bnode = program.node(base_target_id)
        tgt_syn = tgt_bnode.syntax.source
        tgt_st = tgt_syn.node_id.structural_path
        tgt_tag = str(tgt_st[1]) if len(tgt_st) > 1 else ""
        has_base_range_or_vec = False
        if tgt_tag in ("ArrayRef", "MemberArrayRef"):
            _ap_sub = source_array_subscripts(tgt_syn)
            has_base_range_or_vec = bool(
                _ap_sub is not None
                and any(
                    s.is_range or (s.expr_node is not None and expr_rank_in_domain(program, s.expr_node) > 0)
                    for s in _ap_sub[1]
                )
            )
        if tgt_tag in ("ArrayRef", "FunctionCall") and expr_rank_in_domain(program, base_target_id) == 0 and not has_base_range_or_vec:
            low_tgt = (
                source_scalar_str(tgt_syn, "name") or source_scalar_str(tgt_syn, "base_name")
            ).strip().lower()
            if local_vars is not None and low_tgt and low_tgt in local_vars:
                safe_name = local_vars[low_tgt]
                arr_base = safe_name
                mod_name = ""
                if tgt_tag == "ArrayRef":
                    ap = source_array_subscripts(tgt_syn)
                    idx_ids = [s.expr_node for s in ap[1] if s.expr_node is not None] if ap else []
                else:
                    idx_ids = [aid for _kw, aid in _extract_actuals(tgt_syn)]
                idx_exprs = [
                    lower_expr(program, iid, int_width, real_width, local_vars)
                    for iid in idx_ids
                ]
                return CppSubstringRef(
                    name=arr_base,
                    safe_name=safe_name,
                    lo=lo_e,
                    hi=hi_e,
                    indices=idx_exprs,
                    fortran_style_indices=False,
                    module_name="",
                )
            tgt_ref_id = (
                next((r for r in tgt_bnode.records if isinstance(r, ReferenceID)), None)
                if isinstance(tgt_bnode.records, tuple)
                else None
            )
            if tgt_ref_id is not None:
                eid = guarded_case_value(program.reference(tgt_ref_id).targets, tgt_bnode.source_guard, program.guard_arena())
                np = program.single_name_for(eid)
                safe_name = np.emitted_name
                eff_mod = np.module_name
                is_file_static = eid.scope.kind in (ScopeKind.MODULE, ScopeKind.SUBMODULE)
                arr_base = (
                    safe_name
                    if (eff_mod or is_file_static)
                    else (
                        source_scalar_str(tgt_syn, "name")
                        or source_scalar_str(tgt_syn, "base_name")
                        or safe_name
                    )
                )
                if tgt_tag == "ArrayRef":
                    ap = source_array_subscripts(tgt_syn)
                    idx_ids = [s.expr_node for s in ap[1] if s.expr_node is not None] if ap else []
                else:
                    idx_ids = [aid for _kw, aid in _extract_actuals(tgt_syn)]
                idx_exprs = [
                    lower_expr(program, iid, int_width, real_width, local_vars)
                    for iid in idx_ids
                ]
                return CppSubstringRef(
                    name=arr_base,
                    safe_name=safe_name,
                    lo=lo_e,
                    hi=hi_e,
                    indices=idx_exprs,
                    fortran_style_indices=True,
                    module_name=eff_mod,
                )

        const_sub = expr_const_in_domain(program, node_id)
        if const_sub is not None and not isinstance(const_sub, ConstArrayValue) and not is_lhs:
            return lower_const_scalar(const_sub, expr_type_in_domain(program, node_id), real_width)
        parent = lower_expr(program, base_target_id, int_width, real_width, local_vars)
        base_rank = expr_rank_in_domain(program, base_target_id)
        if base_rank == 0 and has_base_range_or_vec:
            base_rank = 1
        if base_rank > 0:
            if hi_e is None:
                return CppFunctionCall(
                    name=runtime_name("ELEM_SUBSTR_FROM_RANKED" if base_rank > 1 else "ELEM_SUBSTR_FROM", int_width, real_width),
                    args=[parent, lo_e],
                    is_intrinsic=True,
                )
            return CppFunctionCall(
                name=runtime_name("ELEM_SUBSTR_RANKED" if base_rank > 1 else "ELEM_SUBSTR", int_width, real_width),
                args=[parent, lo_e, hi_e],
                is_intrinsic=True,
            )
        from alforce.lowering._component_access import is_char_component_access_expr

        if (
            tgt_tag in ("MemberAccess", "MemberArrayRef")
            and not source_scalar_bool(tgt_syn, "parenthesized", False)
            and (isinstance(parent, CppMemberAccess) or is_char_component_access_expr(parent))
        ):
            return CppSubstringRef(
                base_expr=parent,
                lo=lo_e,
                hi=hi_e,
            )
        if (
            isinstance(parent, CppStringLiteral)
            and len(parent.value) >= 2
            and parent.value[0] == '"'
            and parent.value[-1] == '"'
        ):
            parent = CppFunctionCall(
                name=runtime_name("CHAR_VALUE", int_width, real_width),
                args=[
                    parent,
                    CppLiteral(value=str(len(parent.value) - 2), lit_type="INTEGER"),
                ],
                is_intrinsic=True,
            )
        if hi_e is None:
            return CppFunctionCall(
                name=runtime_name("SUBSTRING_FROM_VALUE", int_width, real_width),
                args=[parent, lo_e],
                is_intrinsic=True,
            )
        return CppFunctionCall(
            name=runtime_name("SUBSTRING_VALUE", int_width, real_width),
            args=[parent, lo_e, hi_e],
            is_intrinsic=True,
        )

    raw_ident = (
        source_scalar_str(syntax, "name")
        or source_scalar_str(syntax, "base_name")
        or ""
    ).strip()
    low_ident = raw_ident.lower()
    arr_eid: EntityID | None = None
    if local_vars is not None and low_ident in local_vars:
        safe_name = local_vars[low_ident]
        mod_name = ""
        raw_base = safe_name
        shape = _entity_shape_for_node(program, node_id)
    else:
        bnode = program.node(node_id)
        ref_id = (
            next((r for r in bnode.records if isinstance(r, ReferenceID)), None)
            if isinstance(bnode.records, tuple)
            else None
        )
        if ref_id is None:
            raise ValueError(f"{tag} missing ReferenceID: {node_id}")
        arr_eid = guarded_case_value(program.reference(ref_id).targets, program.node(node_id).source_guard, program.guard_arena())
        np = program.single_name_for(arr_eid)
        safe_name = np.emitted_name
        mod_name = np.module_name
        is_file_static = arr_eid.scope.kind in (ScopeKind.MODULE, ScopeKind.SUBMODULE)
        raw_base = (
            safe_name
            if (mod_name or is_file_static)
            else (
                raw_ident
                or safe_name
            )
        )
        shape = _entity_shape_for_node(program, node_id)

    local_is_scalar_char_substr = False
    if shape is None and tag == "ArrayRef" and local_vars is not None and low_ident in local_vars:
        node_t_sub = expr_type_in_domain(program, node_id)
        local_is_scalar_char_substr = bool(
            expr_rank_in_domain(program, node_id) == 0
            and isinstance(node_t_sub, IntrinsicTypeExpr)
            and node_t_sub.category is IntrinsicCategory.CHARACTER
            and source_substring_parts(syntax) is not None
        )
    if shape is None and (
        local_is_scalar_char_substr
        or not (local_vars is not None and low_ident in local_vars and tag != "SubstringRef")
    ):
        sub_parts = source_substring_parts(syntax)
        if sub_parts is None:
            raise ValueError(f"scalar {tag} without substring parts: {node_id}")
        _bn, _bt, lo_id, hi_id = sub_parts
        lo_e = (
            _lower_bound_int(program, lo_id, int_width, real_width, lower_expr, local_vars)
            if lo_id is not None
            else CppLiteral(value="1", lit_type="INTEGER")
        )
        hi_e = (
            _lower_bound_int(program, hi_id, int_width, real_width, lower_expr, local_vars)
            if hi_id is not None
            else None
        )
        return CppSubstringRef(
            name=raw_base,
            safe_name=safe_name,
            lo=lo_e,
            hi=hi_e,
            module_name=mod_name,
        )

    if tag == "ArrayRef":
        arr_parts = source_array_subscripts(syntax)
        if arr_parts is None:
            raise ValueError(f"cannot decode ArrayRef subscripts: {node_id}")
        specs = [
            (s.is_range, s.expr_node, s.lower_node, s.upper_node, s.step_node)
            for s in arr_parts[1]
        ]
    else:
        actuals = list(actuals_override) if actuals_override is not None else _extract_actuals(syntax)
        specs = [(False, aid, None, None, None) for _kw, aid in actuals]

    has_vector = any(
        (not is_rng and expr_id is not None and expr_rank_in_domain(program, expr_id) > 0)
        for is_rng, expr_id, _lo, _hi, _st in specs
    )
    has_range = any(is_rng for is_rng, _e, _lo, _hi, _st in specs)

    cray_view = cray_pointee_view_expr(program, arr_eid, int_width, real_width) if arr_eid is not None else None
    if not has_vector and not has_range:
        indices = [
            (
                _lower_bound_int(program, expr_id, int_width, real_width, lower_expr, local_vars)
                if cray_view is not None
                else lower_expr(program, expr_id, int_width, real_width, local_vars)
            )
            for _ir, expr_id, _lo, _hi, _st in specs
            if expr_id is not None
        ]
        if cray_view is not None:
            assert arr_eid is not None
            info = cray_pointee_info(program, arr_eid)
            if info is not None:
                from alforce.cpp_ir.emitter import emit_type
                from alforce.hir.semantic_plans import ShapeForm, ShapeSpec, StorageMember

                ptr_eid, mem_obj = info
                assert isinstance(mem_obj, StorageMember)
                shape_c = guarded_case_value_or_none(mem_obj.shape, mem_obj.guard, program.guard_arena())
                if (
                    isinstance(shape_c, ShapeSpec)
                    and len(indices) == 1
                    and len(shape_c.dimensions) == 1
                    and shape_c.form.cases
                    and uniform_guarded_value(shape_c.form) is ShapeForm.ASSUMED_SIZE
                ):
                    ptr_name = program.single_name_for(ptr_eid).emitted_name
                    elem_cpp = emit_type(
                        type_expr_to_cpp(guarded_case_value(mem_obj.type, mem_obj.guard, program.guard_arena()), int_width, real_width, program=program)
                    )
                    lo0_val = uniform_guarded_value_or_none(shape_c.dimensions[0].lower_value)
                    lo0 = int(lo0_val) if lo0_val is not None else 1
                    idx_expr = (
                        indices[0]
                        if lo0 == 0
                        else CppBinaryOp(
                            left=indices[0],
                            op=" - ",
                            right=CppLiteral(value=str(lo0), lit_type="INTEGER"),
                        )
                    )
                    ptr_cast = CppReinterpretCast(
                        target_type=f"{elem_cpp}*",
                        inner=CppStaticCast(target_type="uintptr_t", inner=CppVariableRef(name=ptr_name)),
                    )
                    return CppSubscript(
                        target=ptr_cast,
                        index=idx_expr,
                        parenthesize_target=True,
                    )
            return CppIndirectCall(callee=cray_view, args=indices)
        return CppFortranArrayRef(
            name=raw_base,
            safe_name=safe_name,
            indices=indices,
            module_name=mod_name,
        )

    base_ref: CppExpression = cray_view if cray_view is not None else CppVariableRef(
        name=raw_base, safe_name=safe_name, module_name=mod_name
    )

    def _resolved_bound(
        dim_idx: int,
        bid: NodeID | None,
        is_lower: bool,
    ) -> CppExpression:
        if bid is not None:
            return _lower_bound_int(program, bid, int_width, real_width, lower_expr, local_vars)
        if shape is not None and dim_idx < len(shape.dimensions):
            dplan = shape.dimensions[dim_idx]
            val = (
                uniform_guarded_value_or_none(dplan.lower_value)
                if is_lower
                else uniform_guarded_value_or_none(dplan.upper_value)
            )
            if val is not None:
                return CppLiteral(value=str(val), lit_type="INTEGER")
        bound_fn = runtime_name("LBOUND" if is_lower else "UBOUND", 4, real_width)
        return CppStaticCast(
            target_type="int",
            inner=CppFunctionCall(
                name=bound_fn,
                args=[base_ref, CppLiteral(value=str(dim_idx + 1), lit_type="INTEGER")],
                is_intrinsic=True,
            ),
        )

    if has_vector:
        vs_fn = runtime_name("VECTOR_SUBSCRIPT_REF" if is_lhs else "VECTOR_SUBSCRIPT")
        selectors: list[CppExpression] = []
        for dim_idx, (is_rng, expr_id, lo_id, hi_id, step_id) in enumerate(specs):
            if not is_rng and expr_id is not None:
                sel_e = lower_expr(program, expr_id, int_width, real_width, local_vars)
                if expr_rank_in_domain(program, expr_id) == 0:
                    sel_e = cast_to_c_int_if_wide(program, expr_id, sel_e, int_width)
                selectors.append(sel_e)
            else:
                lo_e = _resolved_bound(dim_idx, lo_id, True)
                hi_e = _resolved_bound(dim_idx, hi_id, False)
                rng_args = [lo_e, hi_e]
                if step_id is not None:
                    rng_args.append(
                        _lower_bound_int(
                            program, step_id, int_width, real_width, lower_expr, local_vars
                        )
                    )
                selectors.append(
                    CppFunctionCall(
                        name=runtime_name("INDEX_RANGE"),
                        args=rng_args,
                        is_intrinsic=True,
                    )
                )
        return CppFunctionCall(name=vs_fn, args=[base_ref, *selectors], is_intrinsic=True)

    slices: list[CppSliceRange] = []
    for dim_idx, (is_rng, expr_id, lo_id, hi_id, step_id) in enumerate(specs):
        if not is_rng and expr_id is not None:
            idx_e = _lower_bound_int(program, expr_id, int_width, real_width, lower_expr, local_vars)
            slices.append(CppSliceRange(kind="index", lo=idx_e.render()))
        else:
            step_s = (
                _lower_bound_int(
                    program, step_id, int_width, real_width, lower_expr, local_vars
                ).render()
                if step_id is not None
                else None
            )
            if step_s is not None:
                lo_s = _resolved_bound(dim_idx, lo_id, True).render()
                hi_s = _resolved_bound(dim_idx, hi_id, False).render()
            else:
                lo_s = (
                    _lower_bound_int(
                        program, lo_id, int_width, real_width, lower_expr, local_vars
                    ).render()
                    if lo_id is not None
                    else ""
                )
                hi_s = (
                    _lower_bound_int(
                        program, hi_id, int_width, real_width, lower_expr, local_vars
                    ).render()
                    if hi_id is not None
                    else ""
                )
            slices.append(
                CppSliceRange(
                    kind="range",
                    lo=lo_s,
                    hi=(hi_s or None),
                    step=step_s,
                )
            )
    if is_lhs and len(slices) == 1 and slices[0].kind == "range" and arr_eid is not None and program.has_entity(arr_eid):
        from alforce.hir.semantic_plans import ShapeSpec as _SS_pa
        _pa_decls = program.entity(arr_eid).declarations
        _pa_shp = guarded_case_value_or_none(_pa_decls[0].shape, program.node(node_id).source_guard, program.guard_arena()) if _pa_decls else None
        _pa_role = guarded_case_value_or_none(_pa_decls[0].role, program.node(node_id).source_guard, program.guard_arena()) if _pa_decls else None
        from alforce.lowering.bound_guards import guarded_comp_type_or_none as _gct_pa
        _pa_type = _gct_pa(_pa_decls[0].type, program.node(node_id).source_guard, program.guard_arena()) if _pa_decls else None
        _pa_is_poly = isinstance(_pa_type, DerivedTypeExpr) and _pa_type.polymorphic
        if (
            _pa_role is not None
            and _pa_role.pointer
            and isinstance(_pa_shp, _SS_pa)
            and len(_pa_shp.dimensions) == 1
        ):
            s0 = slices[0]
            if _pa_is_poly:
                if not s0.lo and not s0.hi and s0.step is None:
                    return CppMethodCall(target=base_ref, method="slice", args=[CppLiteral(value="{}")])
                lo_s = s0.lo or "1"
                if s0.hi:
                    parts = [lo_s, s0.hi] + ([s0.step] if s0.step is not None else [])
                    return CppMethodCall(
                        target=base_ref, method="slice",
                        args=[CppLiteral(value=f"{{{', '.join(parts)}}}")],
                    )
                return CppMethodCall(target=base_ref, method="slice", args=[CppLiteral(value="{}")])
            bounds: list[CppExpression] = [
                CppLiteral(value=bound, lit_type="INTEGER")
                if bound else CppLiteral(value="std::nullopt")
                for bound in (s0.lo, s0.hi)
            ]
            if s0.step is not None:
                bounds.append(CppLiteral(value=s0.step, lit_type="INTEGER"))
            return CppMethodCall(target=base_ref, method="slice", args=bounds)
    slice_target = base_ref
    slice_raw_base = raw_base
    slice_mod_name = mod_name
    slice_safe_name = safe_name
    if arr_eid is not None and cray_pointee_info(program, arr_eid) is not None:
        cray_view = cray_pointee_view_expr(program, arr_eid, int_width, real_width)
        if cray_view is not None:
            slice_target = cray_view
            cray_s = cray_view.render()
            slice_raw_base = cray_s
            slice_mod_name = ""
            slice_safe_name = cray_s
    if len(slices) >= 6:
        slice_args: list[CppExpression] = []
        for s_item in slices:
            if s_item.kind == "index":
                slice_args.append(CppLiteral(value=s_item.lo, lit_type="INTEGER"))
            elif s_item.step is not None:
                slice_args.append(
                    CppLiteral(value=f"{range_type_name()}{{{s_item.lo}, {s_item.hi}, {s_item.step}}}")
                )
            elif not s_item.lo and not s_item.hi:
                slice_args.append(CppLiteral(value=open_section_arg(None, None)))
            else:
                lo_c = s_item.lo or "1"
                hi_c = s_item.hi or "0"
                slice_args.append(CppLiteral(value=f"{range_type_name()}{{{lo_c}, {hi_c}}}"))
        return CppMethodCall(target=slice_target, method="slice", args=slice_args)
    return CppSliceRef(name=slice_raw_base, module_name=slice_mod_name, safe_name=slice_safe_name, slices=slices)


_ACTIVE_IDO_VARS: list[str] = []


def lower_implied_do(
    program: BoundProgram,
    node_id: NodeID,
    syntax: SourceNode,
    int_width: int,
    real_width: int,
    lower_expr: LowerExprFn,
    local_vars: Mapping[str, str] | None = None,
    *,
    in_io_list: bool = False,
    is_read_io: bool = False,
    logical_io_tag: str = "",
) -> CppExpression:
    """Lower ImpliedDo into f2c::ido_ref or f2c::ido with captured lambda variable."""
    ido_all = source_implied_do_all_parts(syntax)
    if ido_all is None:
        raise ValueError(f"invalid ImpliedDo syntax: {node_id}")
    var_name, body_ids, start_id, end_id, step_id = ido_all
    start_e = lower_expr(program, start_id, int_width, real_width, local_vars)
    end_e = lower_expr(program, end_id, int_width, real_width, local_vars)
    step_e = (
        lower_expr(program, step_id, int_width, real_width, local_vars)
        if step_id is not None
        else None
    )

    if in_io_list and len(body_ids) == 1:
        body_id = body_ids[0]
        body_node = program.node(body_id).syntax.source
        body_st = body_node.node_id.structural_path
        body_tag = str(body_st[1]) if len(body_st) > 1 else ""
        bnode = program.node(node_id)
        ref_id = (
            next((r for r in bnode.records if isinstance(r, ReferenceID)), None)
            if isinstance(bnode.records, tuple)
            else None
        )
        if (
            ref_id is not None
            and body_tag == "Identifier"
            and (source_scalar_str(body_node, "name") or source_scalar_str(body_node, "base_name")).strip().lower()
            == var_name.lower()
        ):
            target_eid = guarded_case_value(program.reference(ref_id).targets, bnode.source_guard, program.guard_arena())
            var_np = program.single_name_for(target_eid)
            var_safe = var_np.emitted_name
            s_c = cast_to_c_int_if_wide(program, start_id, start_e, int_width)
            e_c = cast_to_c_int_if_wide(program, end_id, end_e, int_width)
            ref_args: list[CppExpression] = [s_c, e_c]
            if step_e is not None and step_id is not None:
                ref_args.append(cast_to_c_int_if_wide(program, step_id, step_e, int_width))
            ref_args.append(
                CppVariableRef(
                    name=var_safe if var_np.module_name else var_name,
                    safe_name=var_safe,
                    module_name=var_np.module_name,
                )
            )
            return CppFunctionCall(name=runtime_name("IDO_REF"), args=ref_args, is_intrinsic=True)

    var_kw: int | None = None
    scan_ids: list[NodeID] = list(body_ids)
    while scan_ids:
        cur_id = scan_ids.pop(0)
        cur_syn = program.node(cur_id).syntax.source
        cur_st = cur_syn.node_id.structural_path
        cur_tag = str(cur_st[1]) if len(cur_st) > 1 else ""
        if cur_tag == "Identifier" and (source_scalar_str(cur_syn, "name") or source_scalar_str(cur_syn, "base_name")).strip().lower() == var_name.lower():
            vt = expr_type_in_domain(program, cur_id)
            if isinstance(vt, IntrinsicTypeExpr) and vt.category is IntrinsicCategory.INTEGER:
                var_kw = explicit_kind_width(vt) or int_width
                break
        for fld in cur_syn.fields:
            for item in fld.items:
                stack_i: list[object] = [item]
                while stack_i:
                    it = stack_i.pop()
                    if isinstance(it, SourceChild):
                        scan_ids.append(it.node_id)
                    elif hasattr(it, "items"):
                        stack_i.extend(getattr(it, "items"))
                    elif hasattr(it, "alternatives"):
                        for alt in getattr(it, "alternatives"):
                            stack_i.extend(getattr(alt, "items", ()))
    bound_kws = [
        explicit_kind_width(expr_type_in_domain(program, bid)) or int_width
        for bid in (start_id, end_id, step_id)
        if bid is not None
    ]
    ido_kw = max([var_kw or int_width, *bound_kws])
    ido_t = default_int_type_name(ido_kw)

    raw_var = safe_ident(var_name.lower())
    used_ido_names = set((local_vars or {}).values())
    param_name = raw_var if raw_var not in used_ido_names else f"_ido_{var_name.lower()}_{len(local_vars or {})}"
    outer_ido = [v for v in _ACTIVE_IDO_VARS if v.isidentifier() and v != param_name]
    is_nonlocal_ido = False
    sp_ido = node_id.structural_path
    if "contains" not in sp_ido:
        root_idx_ido = next((seg for seg in sp_ido if isinstance(seg, int)), None)
        for rn in program.root_nodes():
            if rn.node_id.origin.file_id != node_id.origin.file_id:
                continue
            rn_idx = next((seg for seg in rn.node_id.structural_path if isinstance(seg, int)), None)
            if root_idx_ido is not None and rn_idx == root_idx_ido:
                is_nonlocal_ido = rn.syntax.source.syntax_class in (
                    SourceSyntaxClass.MODULE,
                    SourceSyntaxClass.SUBMODULE,
                    SourceSyntaxClass.BLOCKDATA,
                )
                break
    if is_read_io or (in_io_list and not is_nonlocal_ido):
        capture_spec = "&, " + ", ".join(dict.fromkeys(outer_ido)) if outer_ido else "&"
    elif is_nonlocal_ido:
        capture_spec = ", ".join(dict.fromkeys(outer_ido))
    else:
        capture_spec = "="
    next_locals = dict(local_vars) if local_vars else {}
    next_locals[var_name.lower()] = param_name
    body_exprs: list[CppExpression] = []
    _ACTIVE_IDO_VARS.append(param_name)
    try:
        for bid in body_ids:
            b_expr = lower_expr(program, bid, int_width, real_width, next_locals)
            if logical_io_tag:
                b_st = program.node(bid).syntax.source.node_id.structural_path
                b_tag = str(b_st[1]) if len(b_st) > 1 else ""
                if b_tag != "ImpliedDo":
                    bt = expr_type_in_domain(program, bid)
                    if isinstance(bt, IntrinsicTypeExpr) and bt.category is IntrinsicCategory.LOGICAL and (
                        logical_io_tag == "all"
                        or is_aliased_logical_cpp_type(type_expr_to_cpp(bt, int_width, real_width, program=program))
                    ):
                        b_expr = CppAsLogical(inner=b_expr)
            body_exprs.append(b_expr)
    finally:
        _ACTIVE_IDO_VARS.pop()
    if len(body_exprs) == 1:
        body_expr: CppExpression = body_exprs[0]
    else:
        tuple_fn = read_tuple_fn_name() if is_read_io else "std::make_tuple"
        body_expr = CppFunctionCall(name=tuple_fn, args=body_exprs, is_intrinsic=True)
    lam = CppLambdaExpr(
        capture=capture_spec,
        params=[f"{ido_t} {param_name}"],
        body=body_expr,
        return_type="decltype(auto)" if is_read_io else "",
    )
    if ido_kw != int_width or len(set(bound_kws)) > 1:
        start_e = CppStaticCast(target_type=ido_t, inner=start_e)
        end_e = CppStaticCast(target_type=ido_t, inner=end_e)
        if step_e is not None:
            step_e = CppStaticCast(target_type=ido_t, inner=step_e)
    ido_args: list[CppExpression] = [start_e, end_e]
    if step_e is not None:
        ido_args.append(step_e)
    ido_args.append(lam)
    return CppFunctionCall(name=runtime_name("IDO"), args=ido_args, is_intrinsic=True)


def lower_array_constructor(
    program: BoundProgram,
    node_id: NodeID,
    syntax: SourceNode,
    int_width: int,
    real_width: int,
    lower_expr: LowerExprFn,
    local_vars: Mapping[str, str] | None = None,
    *,
    elem_type_override: TypeExpr | None = None,
    for_var_decl: bool = False,
) -> CppExpression:
    """Lower ArrayConstructor into a braced initializer list, f2c::array<T, 1>, or f2c::ac_values<T>."""
    elem_t = elem_type_override if elem_type_override is not None else expr_type_in_domain(program, node_id)
    val_nodes = [
        it.node_id for it in source_field(syntax, "values") if isinstance(it, SourceChild)
    ]
    if elem_t is None and val_nodes:
        elem_t = expr_type_in_domain(program, val_nodes[0])
    elem_cpp_t = (
        type_expr_to_cpp(elem_t, int_width, real_width, program=program)
        if elem_t is not None
        else CppFundamentalType(name=default_int_type_name(int_width), size=int_width)
    )
    elem_cpp_s = type_to_string(elem_cpp_t)
    has_type_spec = isinstance(source_single_field(syntax, "type_spec"), SourceChild)
    spec_len_node = (
        elem_t.character_length.expression_node
        if isinstance(elem_t, IntrinsicTypeExpr)
        and elem_t.category is IntrinsicCategory.CHARACTER
        and isinstance(elem_t.character_length, SpecificationCharacterLength)
        else None
    )
    if (
        isinstance(elem_t, IntrinsicTypeExpr)
        and elem_t.category is IntrinsicCategory.CHARACTER
        and not isinstance(elem_t.character_length, ExplicitCharacterLength)
        and (not has_type_spec or spec_len_node is not None)
    ):
        elem_cpp_s = fstring_dyn_type_name()

    has_dynamic_piece = (
        elem_cpp_s == fstring_dyn_type_name()
        or any(
            str(program.node(vn).syntax.source.node_id.structural_path[1]) == "ImpliedDo"
            or expr_rank_in_domain(program, vn) > 0
            for vn in val_nodes
            if len(program.node(vn).syntax.source.node_id.structural_path) > 1
        )
    )

    if has_dynamic_piece:
        piece_exprs = [
            lower_expr(program, vn, int_width, real_width, local_vars)
            for vn in val_nodes
        ]
        tuple_call = CppFunctionCall(
            name="std::make_tuple",
            args=piece_exprs,
            is_intrinsic=True,
        )
        if spec_len_node is not None and has_type_spec:
            spec_len_expr = lower_expr(program, spec_len_node, int_width, real_width, local_vars)
            return CppTemplateInstantiation(
                template_name=runtime_name("AC_VALUES_LEN"),
                template_args=[elem_cpp_s],
                ctor_args=[spec_len_expr, tuple_call],
            )
        if isinstance(elem_cpp_t, CppStringType) and has_type_spec:
            return CppTemplateInstantiation(
                template_name=runtime_name("AC_VALUES_LEN"),
                template_args=[elem_cpp_s],
                ctor_args=[
                    CppLiteral(value=str(elem_cpp_t.length), lit_type="INTEGER"),
                    tuple_call,
                ],
            )
        return CppTemplateInstantiation(
            template_name=runtime_name("AC_VALUES"),
            template_args=[elem_cpp_s],
            ctor_args=[tuple_call],
        )

    rendered_elems: list[CppExpression] = []
    for vn in val_nodes:
        e_expr = lower_expr(program, vn, int_width, real_width, local_vars)
        vt = expr_type_in_domain(program, vn)
        if has_type_spec and isinstance(elem_t, IntrinsicTypeExpr):
            if elem_t.category is IntrinsicCategory.CHARACTER and isinstance(elem_cpp_t, CppStringType):
                e_expr = CppFunctionCall(
                    name=fstring_type_name(elem_cpp_t.length),
                    args=[e_expr],
                    is_intrinsic=True,
                )
            elif (
                isinstance(vt, IntrinsicTypeExpr)
                and (vt.category != elem_t.category or explicit_kind_width(vt) != explicit_kind_width(elem_t))
            ):
                e_expr = CppStaticCast(target_type=elem_cpp_s, inner=e_expr)
        rendered_elems.append(e_expr)

    if for_var_decl:
        return CppInitializerList(elements=rendered_elems)
    if not rendered_elems:
        return CppAggregateInit(type_name=arr_type_name(elem_cpp_s, 1), elements=[])
    return CppFunctionCall(
        name=arr_type_name(elem_cpp_s, 1),
        args=[CppInitializerList(elements=rendered_elems)],
    )


def _extract_actuals(syntax: SourceNode) -> list[tuple[str | None, NodeID]]:
    actuals: list[tuple[str | None, NodeID]] = []
    pending: list[object] = list(reversed(source_field(syntax, "actuals")))
    while pending:
        item = pending.pop()
        if isinstance(item, SourceActual):
            kw = (
                item.keyword.spelling.strip().lower()
                if isinstance(item.keyword, ActualKeywordToken)
                else None
            )
            val = item.value
            if hasattr(val, "expression_node") and isinstance(getattr(val, "expression_node"), NodeID):
                actuals.append((kw, getattr(val, "expression_node")))
        elif isinstance(item, SourceSequenceValue):
            pending.extend(reversed(item.items))
        elif isinstance(item, SourceChild):
            actuals.append((None, item.node_id))
    return actuals


def _bind_dummy_order(
    actuals: list[tuple[str | None, NodeID]],
    param_names: tuple[str, ...],
) -> dict[str, NodeID]:
    bound: dict[str, NodeID] = {}
    pos_idx = 0
    for kw, nid in actuals:
        if kw is not None:
            bound[kw] = nid
            continue
        while pos_idx < len(param_names) and param_names[pos_idx] in bound:
            pos_idx += 1
        if pos_idx < len(param_names):
            bound[param_names[pos_idx]] = nid
            pos_idx += 1
    return bound


def _bind_dummy_order_with_mask(
    program: BoundProgram,
    fn_name: str,
    actuals: list[tuple[str | None, NodeID]],
    param_names: tuple[str, ...],
    arg_types: Mapping[NodeID, TypeExpr | None] | None = None,
) -> dict[str, NodeID]:
    bound = _bind_dummy_order(actuals, param_names)
    mask_intrinsics = {"SUM", "PRODUCT", "MINVAL", "MAXVAL", "MINLOC", "MAXLOC", "IALL", "IANY", "IPARITY", "FINDLOC"}
    dim_pos = 2 if fn_name == "FINDLOC" else 1
    if (
        fn_name in mask_intrinsics
        and "dim" in bound
        and "mask" not in bound
        and not any(kw == "dim" for kw, _ in actuals)
        and dim_pos < len(actuals)
        and actuals[dim_pos][0] is None
    ):
        dim_nid = bound["dim"]
        dim_t = (arg_types or {}).get(dim_nid, expr_type_in_domain(program, dim_nid))
        if isinstance(dim_t, IntrinsicTypeExpr) and dim_t.category is IntrinsicCategory.LOGICAL:
            bound["mask"] = dim_nid
            del bound["dim"]
    return bound


def _is_ptr_array_var_expr(
    program: BoundProgram,
    nid: NodeID,
    expr: CppExpression,
) -> bool:
    if not isinstance(expr, CppVariableRef):
        return False
    bnode = program.node(nid)
    if not isinstance(bnode.records, tuple):
        return False
    ref_id = next((r for r in bnode.records if isinstance(r, ReferenceID)), None)
    if ref_id is None:
        return False
    guard = bnode.source_guard
    arena = program.guard_arena()
    eid = guarded_case_value_or_none(program.reference(ref_id).targets, guard, arena)
    if eid is None or not program.has_entity(eid):
        return False
    decls = program.entity(eid).declarations
    if not decls:
        return False
    decl = decls[0]
    role = guarded_case_value_or_none(decl.role, guard, arena)
    if (
        role is None
        or not role.pointer
        or role.component
        or role.entity_kind is EntityKind.PROCEDURE
    ):
        return False
    shp = guarded_case_value_or_none(decl.shape, guard, arena)
    if not isinstance(shp, ShapeSpec) or len(shp.dimensions) <= 1:
        return False
    from alforce.lowering.bound_guards import guarded_comp_type_or_none

    te = guarded_comp_type_or_none(decl.type, guard, arena)
    return not (
        isinstance(te, UnlimitedPolymorphicTypeExpr)
        or (isinstance(te, DerivedTypeExpr) and te.polymorphic)
    )


_RANK_ERASING_RUNTIME_FNS = frozenset({runtime_name("POW"), runtime_name("ABS")})
_ZERO_COPY_RANKED_REDUCTIONS = frozenset({
    "SUM",
    "PRODUCT",
    "MAXVAL",
    "MINVAL",
    "ALL",
    "ANY",
    "COUNT",
    "IALL",
    "IANY",
    "IPARITY",
    "REDUCE",
    "NORM2",
    "PARITY",
})


def _expr_may_erase_rank(expr: CppExpression | None) -> bool:
    """True if *expr* may evaluate to a C++ type with dynamic_rank (rank-erased section/ew tree)."""
    if expr is None:
        return False
    if (
        isinstance(expr, CppSliceRef)
        or (isinstance(expr, CppMemberAccess) and expr.is_section)
        or (isinstance(expr, CppMethodCall) and expr.method in ("slice", "slice_stride"))
    ):
        return True
    if isinstance(expr, CppParenExpr):
        return _expr_may_erase_rank(expr.inner)
    if isinstance(expr, CppUnaryOp):
        return _expr_may_erase_rank(expr.operand)
    if isinstance(expr, CppBinaryOp):
        return _expr_may_erase_rank(expr.left) or _expr_may_erase_rank(expr.right)
    if isinstance(expr, CppFunctionCall) and expr.name in _RANK_ERASING_RUNTIME_FNS:
        return any(_expr_may_erase_rank(a) for a in expr.args)
    return False


def _as_rank_if_needed(
    program: BoundProgram,
    nid: NodeID,
    expr: CppExpression,
    rank: int | None = None,
) -> CppExpression:
    """Stamp a statically known rank via zero-copy f2c::as_rank<rk>(expr) when rank may be erased."""
    rk = rank if rank is not None else expr_rank_in_domain(program, nid)
    if rk >= 1 and (_expr_may_erase_rank(expr) or _is_ptr_array_var_expr(program, nid, expr)):
        return CppFunctionCall(name=as_rank_fn_name(rk), args=[expr])
    return expr


def _materialize_rank_sensitive_arg(
    program: BoundProgram,
    nid: NodeID,
    expr: CppExpression,
    rank: int | None = None,
) -> CppExpression:
    mat = _materialize_section_if_needed(program, nid, expr, rank)
    if mat is not expr:
        return mat
    rk = rank if rank is not None else expr_rank_in_domain(program, nid)
    if rk > 1 and _is_ptr_array_var_expr(program, nid, expr):
        return CppMethodCall(target=expr, method=f"template to_arr_ranked<{rk}>", args=[])
    return expr


def _is_direct_section_expr(expr: CppExpression) -> bool:
    return (
        isinstance(expr, CppSliceRef)
        or (isinstance(expr, CppMemberAccess) and expr.is_section)
        or (isinstance(expr, CppMethodCall) and expr.method in ("slice", "slice_stride"))
    )


def _materialize_section_if_needed(
    program: BoundProgram,
    nid: NodeID,
    expr: CppExpression,
    rank: int | None = None,
) -> CppExpression:
    if _is_direct_section_expr(expr):
        rk = rank if rank is not None else expr_rank_in_domain(program, nid)
        if rk > 1:
            return CppMethodCall(target=expr, method=f"template to_arr_ranked<{rk}>", args=[])
        return CppMethodCall(target=expr, method="to_arr", args=[])
    if _expr_may_erase_rank(expr):
        rk = rank if rank is not None else expr_rank_in_domain(program, nid)
        if rk >= 1:
            return CppFunctionCall(name=value_of_fn_name(rk), args=[expr])
        return CppFunctionCall(name=value_of_fn_name(), args=[expr])
    return expr


def lower_array_or_elemental_call(
    program: BoundProgram,
    node_id: NodeID,
    syntax: SourceNode,
    fn_name: str,
    actuals: list[tuple[str | None, NodeID]],
    int_width: int,
    real_width: int,
    lower_expr: LowerExprFn,
    local_vars: Mapping[str, str] | None = None,
    *,
    result_type_override: IntrinsicTypeExpr | None = None,
    result_rank_override: int | None = None,
    argument_type_overrides: Mapping[NodeID, IntrinsicTypeExpr] | None = None,
    argument_rank_overrides: Mapping[NodeID, int] | None = None,
    optional_bindings: object | None = None,
) -> CppExpression | None:
    """Lower array-transform/reduction/inquiry calls and array-argument elemental calls."""
    if fn_name in ("LEN", "PRESENT"):
        return None
    res_type = result_type_override or expr_type_in_domain(program, node_id)
    res_kw = explicit_kind_width(res_type)
    res_rank = result_rank_override if result_rank_override is not None else expr_rank_in_domain(program, node_id)

    def argument_type(argument: NodeID) -> TypeExpr | None:
        return (argument_type_overrides or {}).get(argument, expr_type_in_domain(program, argument))

    def argument_rank(argument: NodeID) -> int:
        return (argument_rank_overrides or {}).get(argument, expr_rank_in_domain(program, argument))

    def _opt_presence_expr(arg_nid: NodeID) -> CppExpression | None:
        if optional_bindings is None:
            return None
        from alforce.lowering.bound_context import OptionalBindings

        assert isinstance(optional_bindings, OptionalBindings)
        ab_node = program.node(arg_nid)
        ab_syn = ab_node.syntax.source
        ab_st = ab_syn.node_id.structural_path
        if len(ab_st) < 2 or str(ab_st[1]) != "Identifier" or source_scalar_bool(ab_syn, "parenthesized", False):
            return None
        ab_ref_id = (
            next((r for r in ab_node.records if isinstance(r, ReferenceID)), None)
            if isinstance(ab_node.records, tuple)
            else None
        )
        if ab_ref_id is None:
            return None
        ab_eid = guarded_case_value(program.reference(ab_ref_id).targets, ab_node.source_guard, program.guard_arena())
        if ab_eid in optional_bindings.optional_value_flags:
            return CppVariableRef(name=optional_bindings.optional_value_flags[ab_eid])
        if ab_eid in optional_bindings.optional_ptr_names:
            return CppFunctionCall(
                name=runtime_name("PRESENT"),
                args=[CppVariableRef(name=optional_bindings.optional_ptr_names[ab_eid])],
                is_intrinsic=True,
            )
        return None

    if fn_name == "TRANSFER":
        bound_tr = _bind_dummy_order(actuals, ("source", "mold", "size"))
        tr_args: list[CppExpression] = []
        for k in ("source", "mold", "size"):
            if k in bound_tr:
                nid_t = bound_tr[k]
                arg_e = lower_expr(program, nid_t, int_width, real_width, local_vars)
                if k in ("source", "mold"):
                    arg_e = _materialize_section_if_needed(program, nid_t, arg_e, argument_rank(nid_t))
                tr_args.append(arg_e)
        return CppFunctionCall(
            name=runtime_name("TRANSFER", int_width, real_width),
            args=tr_args,
            is_intrinsic=True,
        )

    if fn_name == "RESHAPE":
        bound_rs = _bind_dummy_order(actuals, ("source", "shape", "pad", "order"))
        rank_r = max(1, res_rank)
        rs_args: list[CppExpression] = []
        for k in ("source", "shape", "pad", "order"):
            if k in bound_rs:
                nid_r = bound_rs[k]
                arg_e = lower_expr(program, nid_r, int_width, real_width, local_vars)
                arg_e = _materialize_section_if_needed(program, nid_r, arg_e, argument_rank(nid_r))
                rs_args.append(arg_e)
            elif k == "pad" and "order" in bound_rs:
                rs_args.append(CppInitializerList(elements=[]))
        return CppTemplateInstantiation(
            template_name=runtime_name("RESHAPE"),
            template_args=[str(rank_r)],
            ctor_args=rs_args,
        )

    if fn_name == "EOSHIFT":
        order_eo, defaults_eo = KEYWORD_DUMMY_ORDER["EOSHIFT"]
        bound_eo = _bind_dummy_order(actuals, order_eo)
        tag_pair = TAGGED_INTRINSIC_ARGS["EOSHIFT"]

        def _build_eoshift_call(b_eo: Mapping[str, NodeID]) -> CppExpression:
            last_idx = max((i for i, p in enumerate(order_eo) if p in b_eo), default=-1)
            eo_args: list[CppExpression] = []
            for idx in range(last_idx + 1):
                pname = order_eo[idx]
                if pname in b_eo:
                    nid_eo = b_eo[pname]
                    arg_e = lower_expr(program, nid_eo, int_width, real_width, local_vars)
                    rk_eo = argument_rank(nid_eo)
                    if rk_eo > 0:
                        arg_e = _materialize_section_if_needed(program, nid_eo, arg_e, rk_eo)
                    if pname == "dim":
                        arg_e = cast_to_c_int_if_wide(program, nid_eo, arg_e, int_width)
                    if pname == tag_pair[0]:
                        arg_e = CppFunctionCall(name=tag_pair[1], args=[arg_e], is_intrinsic=True)
                    eo_args.append(arg_e)
                elif idx in defaults_eo and defaults_eo[idx] is not None:
                    eo_args.append(CppLiteral(value=str(defaults_eo[idx])))
            return CppFunctionCall(name=runtime_name("EOSHIFT"), args=eo_args, is_intrinsic=True)

        def _recurse_eo(b_eo: Mapping[str, NodeID], rem_opts: tuple[str, ...]) -> CppExpression:
            from alforce.cpp_ir.expressions import CppConditional

            for i_o, opt_k in enumerate(rem_opts):
                if opt_k in b_eo:
                    pres_o = _opt_presence_expr(b_eo[opt_k])
                    if pres_o is not None:
                        sub_rem = rem_opts[i_o + 1 :]
                        without_o = {k: v for k, v in b_eo.items() if k != opt_k}
                        return CppConditional(
                            condition=pres_o,
                            when_true=_recurse_eo(b_eo, sub_rem),
                            when_false=_recurse_eo(without_o, sub_rem),
                        )
            return _build_eoshift_call(b_eo)

        if any(k in bound_eo and _opt_presence_expr(bound_eo[k]) is not None for k in ("boundary", "dim")):
            return _recurse_eo(bound_eo, ("boundary", "dim"))
        return _build_eoshift_call(bound_eo)

    if fn_name == "REDUCE":
        from alforce.abi.target import DEFAULT_TARGET
        from alforce.cpp_ir.nodes import CppExprStmt, CppReturn, CppStatement, CppVarDecl
        from alforce.hir.semantic_plans import LinkageKind, PassingKind, ProcedurePlan, ResultKind, ResultProtocol
        from alforce.type_mapping import f2c_len_type_name

        bound_rd = _bind_dummy_order(actuals, KEYWORD_DUMMY_ORDER["REDUCE"][0])
        arr_nid_r = bound_rd["array"]
        arr_expr_r = _materialize_section_if_needed(
            program,
            arr_nid_r,
            lower_expr(program, arr_nid_r, int_width, real_width, local_vars),
            argument_rank(arr_nid_r),
        )
        op_nid_r = bound_rd["operation"]
        op_bnode = program.node(op_nid_r)
        op_syn = op_bnode.syntax.source
        op_name = (source_scalar_str(op_syn, "name") or source_scalar_str(op_syn, "base_name")).strip()
        op_eid: EntityID | None = None
        if isinstance(op_bnode.records, tuple):
            op_ref_id = next((r for r in op_bnode.records if isinstance(r, ReferenceID)), None)
            if op_ref_id is not None and program.reference(op_ref_id).targets.cases:
                op_eid = guarded_case_value(program.reference(op_ref_id).targets, op_bnode.source_guard, program.guard_arena())
        op_plan: ProcedurePlan | None = (
            program.procedure_plan_for_entity(op_eid) if op_eid is not None else None
        )

        d_by_val = [False, False]
        is_char_buf_res = False
        if op_plan is not None:
            for di in range(min(2, len(op_plan.formal_slots))):
                sc = guarded_case_value_or_none(op_plan.formal_slots[di], op_bnode.source_guard, program.guard_arena())
                if sc is not None and sc.representation is PassingKind.BY_VALUE:
                    d_by_val[di] = True
            rc_op = guarded_case_value_or_none(op_plan.result, op_bnode.source_guard, program.guard_arena())
            if isinstance(rc_op, ResultProtocol) and rc_op.kind is ResultKind.CHARACTER_BUFFER:
                is_char_buf_res = True
        else:
            arr_el_t = argument_type(arr_nid_r)
            if isinstance(arr_el_t, IntrinsicTypeExpr) and arr_el_t.category is IntrinsicCategory.CHARACTER:
                is_char_buf_res = True

        op_stmts: list[CppStatement] = []
        a_expr: CppExpression = CppVariableRef(name="_f2c_rx")
        b_expr: CppExpression = CppVariableRef(name="_f2c_ry")
        if not d_by_val[0]:
            op_stmts.append(CppVarDecl(name="_f2c_op_a", type=CppFundamentalType("auto", 0), init_expr=a_expr))
            a_expr = CppVariableRef(name="_f2c_op_a")
        if not d_by_val[1]:
            op_stmts.append(CppVarDecl(name="_f2c_op_b", type=CppFundamentalType("auto", 0), init_expr=b_expr))
            b_expr = CppVariableRef(name="_f2c_op_b")
        call_args_op: list[CppExpression] = []
        if is_char_buf_res:
            op_stmts.append(
                CppVarDecl(
                    name="_f2c_op_res",
                    type=CppTemplateType(kind="std_decay", name="std::decay_t<decltype(_f2c_rx)>"),
                    init_expr=CppInitializerList(elements=[]),
                )
            )
            res_ref_op = CppVariableRef(name="_f2c_op_res")
            call_args_op.extend([
                CppMethodCall(target=res_ref_op, method="data", args=[]),
                CppStaticCast(
                    target_type=f2c_len_type_name(),
                    inner=CppFunctionCall(
                        name=runtime_name("LEN", int_width, real_width),
                        args=[res_ref_op],
                        is_intrinsic=True,
                    ),
                ),
            ])
        for is_val_d, arg_ref_op in ((d_by_val[0], a_expr), (d_by_val[1], b_expr)):
            call_args_op.append(
                arg_ref_op
                if is_val_d
                else CppF2CArg(inner=arg_ref_op, int_width=int_width, real_width=real_width)
            )
        if is_char_buf_res:
            for arg_ref_op in (a_expr, b_expr):
                call_args_op.append(
                    CppStaticCast(
                        target_type=f2c_len_type_name(),
                        inner=CppFunctionCall(
                            name=runtime_name("LEN", int_width, real_width),
                            args=[arg_ref_op],
                            is_intrinsic=True,
                        ),
                    )
                )
        if op_plan is not None and op_plan.linkage is LinkageKind.INTERNAL:
            op_call: CppExpression = CppFunctionCall(
                name=program.single_name_for(op_plan.procedure).emitted_name,
                args=call_args_op,
            )
        elif op_plan is not None and op_plan.linkage is LinkageKind.BIND_C:
            op_call = CppFunctionCall(name=op_plan.fixed_abi_name, args=call_args_op)
        elif op_plan is not None:
            from alforce.abi.target import DEFAULT_TARGET as _ABI_T_arr
            op_call = CppF2CAbiCall(name="", symbol=_ABI_T_arr.source_symbol(op_plan.fixed_abi_name), args=call_args_op)
        else:
            op_call = CppF2CAbiCall(
                name="",
                symbol=DEFAULT_TARGET.mangle(op_name or "op"),
                args=call_args_op,
            )
        if is_char_buf_res:
            op_stmts.append(CppExprStmt(expr_obj=op_call))
            op_stmts.append(CppReturn(value_expr=CppVariableRef(name="_f2c_op_res")))
        else:
            op_stmts.append(CppReturn(value_expr=op_call))

        op_lambda = CppLambdaExpr(
            params=["const auto& _f2c_rx", "const auto& _f2c_ry"],
            body=CppIifeExpr(stmts=op_stmts),
        )
        rd_args: list[CppExpression] = [arr_expr_r, op_lambda]
        if "dim" in bound_rd:
            dim_nid_r = bound_rd["dim"]
            rd_args.append(
                cast_to_c_int_if_wide(
                    program,
                    dim_nid_r,
                    lower_expr(program, dim_nid_r, int_width, real_width, local_vars),
                    int_width,
                )
            )
        if "mask" in bound_rd or "identity" in bound_rd:
            if "mask" in bound_rd:
                mask_nid_r = bound_rd["mask"]
                rd_args.append(
                    _materialize_section_if_needed(
                        program,
                        mask_nid_r,
                        lower_expr(program, mask_nid_r, int_width, real_width, local_vars),
                        argument_rank(mask_nid_r),
                    )
                )
            else:
                rd_args.append(CppLiteral(value="true"))
        if "identity" in bound_rd:
            rd_args.append(lower_expr(program, bound_rd["identity"], int_width, real_width, local_vars))
        return CppFunctionCall(
            name=runtime_name("REDUCE", int_width, real_width),
            args=rd_args,
            is_intrinsic=True,
        )

    if fn_name in KEYWORD_DUMMY_ORDER and fn_name in ARRAY_OP_INTRINSICS:
        order_kd, defaults_kd = KEYWORD_DUMMY_ORDER[fn_name]
        arg_t_map = {aid: argument_type(aid) for _kw, aid in actuals}
        bound_kd = _bind_dummy_order_with_mask(program, fn_name, actuals, order_kd, arg_t_map)
        iw = res_kw if res_kw is not None else int_width

        def _build_kd_call(b_kd: Mapping[str, NodeID]) -> CppExpression:
            last_idx = max((i for i, p in enumerate(order_kd) if p in b_kd), default=-1)
            kd_args: list[CppExpression] = []
            for idx in range(last_idx + 1):
                pname = order_kd[idx]
                if pname == "kind":
                    continue
                if pname in b_kd:
                    nid_kd = b_kd[pname]
                    arg_e = lower_expr(program, nid_kd, int_width, real_width, local_vars)
                    if pname == "dim":
                        arg_e = cast_to_c_int_if_wide(program, nid_kd, arg_e, int_width)
                    elif pname in ("array", "mask") and fn_name not in OPERAND_AS_WRITTEN_INTRINSICS:
                        if fn_name in _ZERO_COPY_RANKED_REDUCTIONS:
                            arg_e = _as_rank_if_needed(program, nid_kd, arg_e, argument_rank(nid_kd))
                        else:
                            arg_e = _materialize_section_if_needed(program, nid_kd, arg_e, argument_rank(nid_kd))
                    kd_args.append(arg_e)
                elif idx in defaults_kd and defaults_kd[idx] is not None:
                    kd_args.append(CppLiteral(value=str(defaults_kd[idx])))
            return CppFunctionCall(
                name=runtime_name(fn_name, iw, real_width),
                args=kd_args,
                is_intrinsic=True,
            )

        def _recurse_kd(b_kd: Mapping[str, NodeID], rem_opts: tuple[str, ...]) -> CppExpression:
            from alforce.cpp_ir.expressions import CppConditional

            for i_o, opt_k in enumerate(rem_opts):
                if opt_k in b_kd and not (fn_name in ("ANY", "ALL", "COUNT", "PARITY") and opt_k == "mask"):
                    pres_o = _opt_presence_expr(b_kd[opt_k])
                    if pres_o is not None:
                        sub_rem = rem_opts[i_o + 1 :]
                        without_o = {k: v for k, v in b_kd.items() if k != opt_k}
                        return CppConditional(
                            condition=pres_o,
                            when_true=_recurse_kd(b_kd, sub_rem),
                            when_false=_recurse_kd(without_o, sub_rem),
                        )
            return _build_kd_call(b_kd)

        return _recurse_kd(bound_kd, ("mask", "dim", "back", "vector", "boundary"))

    if fn_name in ("SIZE", "SHAPE", "LBOUND", "UBOUND"):
        pnames = (
            ("source", "kind") if fn_name == "SHAPE" else ("array", "dim", "kind")
        )
        bound_iq = _bind_dummy_order(actuals, pnames)
        iq_args: list[CppExpression] = []
        for pname in pnames:
            if pname == "kind" or pname not in bound_iq:
                continue
            arg_e = lower_expr(program, bound_iq[pname], int_width, real_width, local_vars)
            if pname == "dim":
                arg_e = cast_to_c_int_if_wide(program, bound_iq[pname], arg_e, int_width)
            iq_args.append(arg_e)
        iw = res_kw if res_kw is not None else int_width
        if fn_name in ("LBOUND", "UBOUND") and "array" in bound_iq:
            arr_syn_iq = program.node(bound_iq["array"]).syntax.source
            arr_sp_iq = arr_syn_iq.node_id.structural_path
            arr_tag_iq = str(arr_sp_iq[1]) if len(arr_sp_iq) > 1 else ""
            if source_scalar_bool(arr_syn_iq, "parenthesized", False) or arr_tag_iq == "ParenExpr":
                if fn_name == "LBOUND":
                    return CppFunctionCall(
                        name=runtime_name("LBOUND_EXPR", iw, real_width),
                        args=iq_args,
                        is_intrinsic=True,
                    )
                return CppFunctionCall(
                    name=runtime_name("SIZE" if "dim" in bound_iq else "SHAPE", iw, real_width),
                    args=iq_args,
                    is_intrinsic=True,
                )
        return CppFunctionCall(
            name=runtime_name(fn_name, iw, real_width),
            args=iq_args,
            is_intrinsic=True,
        )

    if fn_name == "MATMUL":
        bound_mm = _bind_dummy_order(actuals, ("matrix_a", "matrix_b"))
        mm_keys = [k for k in ("matrix_a", "matrix_b") if k in bound_mm]
        mm_ranks = [argument_rank(bound_mm[k]) for k in mm_keys]
        t0 = argument_type(bound_mm["matrix_a"]) if "matrix_a" in bound_mm else None
        if isinstance(t0, IntrinsicTypeExpr) and t0.category is IntrinsicCategory.LOGICAL:
            mm_name = type_directed_runtime_name("MATMUL", "logical") or runtime_name("MATMUL", int_width, real_width)
        else:
            mm_name = runtime_name("MATMUL", int_width, real_width)
        if len(mm_keys) == 2 and all(r in (1, 2) for r in mm_ranks) and mm_ranks != [1, 1]:
            mm_args: list[CppExpression] = []
            for k, rk in zip(mm_keys, mm_ranks):
                nid_mm = bound_mm[k]
                arg_e = lower_expr(program, nid_mm, int_width, real_width, local_vars)
                mat_e = _materialize_section_if_needed(program, nid_mm, arg_e, rk)
                if mat_e is arg_e:
                    mat_e = CppFunctionCall(name=matmul_operand_fn_name(rk), args=[arg_e])
                mm_args.append(mat_e)
            return CppFunctionCall(name=mm_name, args=mm_args, is_intrinsic=True)
        mm_args = [
            _materialize_rank_sensitive_arg(
                program,
                bound_mm[k],
                lower_expr(program, bound_mm[k], int_width, real_width, local_vars),
                rk,
            )
            for k, rk in zip(mm_keys, mm_ranks)
        ]
        return CppFunctionCall(name=mm_name, args=mm_args, is_intrinsic=True)

    if fn_name in ("DOT_PRODUCT", "TRANSPOSE", "PACK", "UNPACK", "SPREAD", "MERGE", "PARITY", "NORM2"):
        dummy_order: tuple[str, ...] = (
            ("vector_a", "vector_b")
            if fn_name == "DOT_PRODUCT"
            else ("tsource", "fsource", "mask")
            if fn_name == "MERGE"
            else ("source", "dim", "ncopies")
            if fn_name == "SPREAD"
            else ("mask", "dim")
            if fn_name == "PARITY"
            else ("array", "dim")
            if fn_name == "NORM2"
            else tuple(d.lower() for d in ARRAY_TRANSFORM_DUMMY_NAMES[fn_name])
        )
        bound_tr = _bind_dummy_order(actuals, dummy_order)
        tr_args = []
        for k in dummy_order:
            if k in bound_tr:
                nid_tr = bound_tr[k]
                arg_e = lower_expr(program, nid_tr, int_width, real_width, local_vars)
                if k in ("dim", "ncopies"):
                    arg_e = cast_to_c_int_if_wide(program, nid_tr, arg_e, int_width)
                elif k in ("vector_a", "vector_b", "matrix", "array", "mask", "vector", "field", "source", "tsource", "fsource"):
                    if fn_name == "DOT_PRODUCT":
                        pass
                    elif fn_name in _ZERO_COPY_RANKED_REDUCTIONS:
                        arg_e = _as_rank_if_needed(program, nid_tr, arg_e, argument_rank(nid_tr))
                    elif fn_name == "TRANSPOSE":
                        arg_e = _materialize_rank_sensitive_arg(program, nid_tr, arg_e, argument_rank(nid_tr))
                    else:
                        arg_e = _materialize_section_if_needed(program, nid_tr, arg_e, argument_rank(nid_tr))
                tr_args.append(arg_e)
        if fn_name in ORDERED_ARGUMENT_INTRINSICS:
            ord_fn, ord_agg = ORDERED_ARGUMENT_INTRINSICS[fn_name]
            return CppFunctionCall(
                name=ord_fn,
                args=[CppAggregateInit(type_name=ord_agg, elements=tr_args)],
                is_intrinsic=True,
            )
        return CppFunctionCall(
            name=runtime_name(fn_name, int_width, real_width),
            args=tr_args,
            is_intrinsic=True,
        )

    if fn_name in TYPE_ONLY_INQUIRY_INTRINSICS or fn_name == "NEW_LINE":
        return None

    kind_idx_el: int | None = None
    for idx_k, (act_kw, _nid) in enumerate(actuals):
        if act_kw == "kind":
            kind_idx_el = idx_k
            break
    if kind_idx_el is None and fn_name in KIND_SELECTOR_VALUE_ARITY:
        arity_el = KIND_SELECTOR_VALUE_ARITY[fn_name]
        if len(actuals) > arity_el:
            kind_idx_el = arity_el
    elif kind_idx_el is None and fn_name in CAST_KIND_INTRINSICS and len(actuals) >= 2:
        kind_idx_el = 1
    value_nodes = [aid for idx_a, (kw, aid) in enumerate(actuals) if kw != "kind" and idx_a != kind_idx_el]
    if not any(argument_rank(aid) > 0 for aid in value_nodes):
        return None

    lowered_args = [
        lower_expr(program, nid, int_width, real_width, local_vars)
        for nid in value_nodes
    ]
    if fn_name in ELEMENTAL_ARRAY_DIRECT:
        if fn_name in ("ABS", "IABS", "CABS", "CDABS", "ZABS"):
            dir_args = lowered_args
        else:
            dir_args = [
                _materialize_section_if_needed(program, nid, arg_e)
                for nid, arg_e in zip(value_nodes, lowered_args)
            ]
        return CppFunctionCall(
            name=runtime_name(fn_name, int_width, real_width),
            args=dir_args,
            is_intrinsic=True,
        )

    if res_rank > 0 and (
        fn_name in ELEMENTAL_INTRINSICS or any(argument_rank(aid) > 0 for aid in value_nodes)
    ):
        arr_indices = [i for i, nid in enumerate(value_nodes) if argument_rank(nid) > 0]
        first_arr_idx = arr_indices[0]
        arg_types = [argument_type(nid) for nid in value_nodes]
        scalar_fn = _resolve_scalar_intrinsic_callee(
            fn_name, arg_types, res_type, int_width, real_width
        )
        from alforce.hir.semantic_values import ExplicitCharacterLength as _ECL_ea, IntegerLiteral as _IL_ea, IntrinsicCategory as _IC_ea, IntrinsicTypeExpr as _ITE_ea
        from alforce.type_mapping import fstring_dyn_type_name as _fsdyn_ea

        ret_cpp_t: CppType
        if (
            isinstance(res_type, _ITE_ea)
            and res_type.category is _IC_ea.CHARACTER
            and not (isinstance(res_type.character_length, _ECL_ea) and isinstance(res_type.character_length.expression, _IL_ea))
        ):
            ret_cpp_t = CppNamedType(name=_fsdyn_ea())
        else:
            ret_cpp_t = (
                type_expr_to_cpp(res_type, int_width, real_width, program=program)
                if res_type is not None
                else CppFundamentalType(name=default_real_type_name(real_width), size=real_width)
            )
        ret_cpp_s = type_to_string(ret_cpp_t)
        eff_rank = max(1, res_rank)
        _ew_cats = (_IC_ea.INTEGER, _IC_ea.REAL, _IC_ea.COMPLEX, _IC_ea.LOGICAL)
        is_ew_map_candidate = (
            fn_name not in VALUE_KIND_INTRINSICS
            and fn_name not in MASK_KIND_INTRINSICS
            and isinstance(res_type, _ITE_ea)
            and res_type.category in _ew_cats
            and all(isinstance(at, _ITE_ea) and at.category in _ew_cats for at in arg_types)
        )
        if is_ew_map_candidate:
            ew_params: list[str] = []
            ew_call_args: list[CppExpression] = []
            for idx in range(len(value_nodes)):
                pname = f"_f2c_ea{idx}"
                ew_params.append(f"auto {pname}")
                ew_call_args.append(CppVariableRef(name=pname))
            ew_scalar_call = CppFunctionCall(name=scalar_fn, args=ew_call_args, is_intrinsic=True)
            ew_lam = CppLiteral(
                value=f"[]({', '.join(ew_params)}) -> {ret_cpp_s} {{ return {ew_scalar_call.render()}; }}"
            )
            _ = syntax
            return CppFunctionCall(
                name=ew_map_fn_name(eff_rank),
                args=[ew_lam, *lowered_args],
                is_intrinsic=True,
            )
        elem_idx_var = "_f2c_ei"
        setup_stmts: list[str] = []
        call_args: list[CppExpression] = []
        for idx, (nid, arg_e) in enumerate(zip(value_nodes, lowered_args)):
            if argument_rank(nid) > 0:
                aname = f"_f2c_ea{idx}"
                rendered = arg_e.render()
                setup_stmts.append(f"auto {aname} = ({rendered}).to_arr();")
                call_args.append(
                    CppMethodCall(
                        target=CppVariableRef(name=aname),
                        method="flat_elem",
                        args=[CppVariableRef(name=elem_idx_var)],
                    )
                )
            else:
                call_args.append(arg_e)
        if fn_name in VALUE_KIND_INTRINSICS and call_args:
            call_args[0] = project_bit_value_kind(call_args[0], arg_types[0], int_width)
        elif fn_name in MASK_KIND_INTRINSICS and call_args:
            call_args[0] = project_bit_value_kind(call_args[0], res_type, int_width)
        lead = f"_f2c_ea{first_arr_idx}"
        scalar_call = CppFunctionCall(name=scalar_fn, args=call_args, is_intrinsic=True)
        inner_lam = CppLambdaExpr(
            capture="&",
            params=[f"int {elem_idx_var}"],
            body=scalar_call,
        )
        ido_call = CppFunctionCall(
            name=runtime_name("IDO"),
            args=[
                CppLiteral(value="0", lit_type="INTEGER"),
                CppBinaryOp(
                    left=CppStaticCast(
                        target_type="int",
                        inner=CppMethodCall(target=CppVariableRef(name=lead), method="capacity"),
                    ),
                    op="-",
                    right=CppLiteral(value="1", lit_type="INTEGER"),
                ),
                inner_lam,
            ],
            is_intrinsic=True,
        )
        eff_rank = max(1, res_rank)
        mat_call = CppTemplateInstantiation(
            template_name=ARR_TEMPLATE,
            template_args=[ret_cpp_s, str(eff_rank)],
            ctor_args=[
                CppTemplateInstantiation(
                    template_name="std::array",
                    template_args=["int", str(eff_rank)],
                    ctor_args=[
                        CppMethodCall(
                            target=CppVariableRef(name=lead),
                            method="extent",
                            args=[CppLiteral(value=str(d), lit_type="INTEGER")],
                        )
                        for d in range(eff_rank)
                    ],
                    is_aggregate=True,
                ),
                ido_call,
            ],
        )
        outer_body = CppLiteral(
            value=f"{' '.join(setup_stmts)} return {mat_call.render()};"
        )
        # Render immediately-invoked lambda `[&](){ ... }()`.
        _ = syntax
        return CppFunctionCall(
            name=f"[&](){{ {outer_body.render()} }}",
            args=[],
            is_intrinsic=True,
        )

    return None


def _resolve_scalar_intrinsic_callee(
    fn_name: str,
    arg_types: Sequence[TypeExpr | None],
    res_type: TypeExpr | None,
    int_width: int,
    real_width: int,
) -> str:
    if fn_name == "ATAN" and len(arg_types) == 2:
        fn_name = "ATAN2"
    res_kw = explicit_kind_width(res_type)
    if fn_name in ("CMPLX", "DCMPLX"):
        width = 8 if fn_name == "DCMPLX" else (res_kw or real_width)
        return complex_ctor_for_kind(width)
    if fn_name in ("INT", "IFIX", "IDINT"):
        if res_kw is not None:
            return int_cast_type_name(res_kw)
        return runtime_name(fn_name, int_width, real_width)
    if fn_name in ("REAL", "FLOAT"):
        w = res_kw or conversion_cast_width(fn_name, default_real_type_name(real_width), real_width)
        if w is not None and not (
            arg_types
            and isinstance(arg_types[0], IntrinsicTypeExpr)
            and arg_types[0].category is IntrinsicCategory.COMPLEX
        ):
            return real_cast_type_name(w)
        return runtime_name(fn_name, int_width, real_width)
    if fn_name in ("LEN", "LEN_TRIM", "ICHAR", "IACHAR", "FLOOR", "CEILING", "NINT", "INDEX", "SCAN", "VERIFY"):
        iw = res_kw if res_kw is not None else int_width
        return runtime_name(fn_name, iw, real_width)
    if fn_name in OPERAND_KIND_INTRINSICS:
        best_iw = int_width
        for at in arg_types:
            if isinstance(at, IntrinsicTypeExpr) and at.category is IntrinsicCategory.INTEGER:
                best_iw = max(best_iw, explicit_kind_width(at) or int_width)
        return runtime_name(fn_name, best_iw, real_width)
    for at in arg_types:
        if isinstance(at, IntrinsicTypeExpr):
            kw = explicit_kind_width(at)
            tkey: str | None = None
            if at.category is IntrinsicCategory.INTEGER:
                tkey = "int"
            elif at.category is IntrinsicCategory.REAL:
                tkey = default_real_type_name(kw or real_width)
            elif at.category is IntrinsicCategory.COMPLEX:
                tkey = complex_ctor_name(kw or real_width)
            if tkey is not None:
                td = type_directed_runtime_name(fn_name, tkey)
                if td:
                    return td
    return runtime_name(fn_name, int_width, real_width)
