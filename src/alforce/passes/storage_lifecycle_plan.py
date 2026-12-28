"""WP2.6 Pass 3: publish scalar TypeLayout, StoragePlan, and LifecyclePlan records."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from typing import Any
from alforce.abi.target import AbiTarget, DEFAULT_TARGET
from alforce.hir.guards import GuardArena, Proof
from alforce.hir.semantic_builder import (
    CollectedDerivedTypeRecord,
    CollectedEquivalenceItem,
    SemanticBuilder,
    make_guarded_value,
)
from alforce.hir.semantic_plans import (
    BoundDeclaration,
    ByteExtent,
    DataSubscriptStep,
    DataSubstringStep,
    DataWrite,
    DescriptorByteExtent,
    DynamicByteExtent,
    NoAliasAnchor,
    NoBoundExpression,
    NoShape,
    ShapeForm,
    ShapeSpec,
    ShapeState,
    StaticByteExtent,
    StorageAction,
    StorageLifetime,
    StorageMember,
    StoragePlan,
    TypeComponent,
    TypeLayout,
)
from alforce.hir.semantic_values import (
    AssumedCharacterLength,
    AssumedTypeExpr,
    ConfigDomainStatus,
    CoverageEvidenceKind,
    DefaultCharacterLength,
    DefaultKind,
    DeferredCharacterLength,
    DerivedTypeExpr,
    EntityID,
    EntityKind,
    ExplicitCharacterLength,
    ExplicitKind,
    GuardedCase,
    GuardedValue,
    GuardID,
    IntegerLiteral,
    IntrinsicCategory,
    IntrinsicTypeExpr,
    NodeID,
    OriginID,
    Role,
    ScopeID,
    ScopeKind,
    SpecificationCharacterLength,
    StorageID,
    StorageKind,
    TypeExpr,
    TypeID,
    UnlimitedPolymorphicTypeExpr,
)
from alforce.passes.infrastructure import (
    DiagnosticCollector,
    Pass,
    PassContext,
    PassResult,
)


def _align_up(value: int, align: int) -> int:
    if align <= 1:
        return value
    return ((value + align - 1) // align) * align


def _is_descriptor_backed(role: Role, texpr: TypeExpr) -> bool:
    return bool(
        role.allocatable
        or role.pointer
        or role.polymorphic
        or isinstance(texpr, UnlimitedPolymorphicTypeExpr)
        or (isinstance(texpr, DerivedTypeExpr) and texpr.polymorphic)
    )


def _descriptor_size_and_align(role: Role, texpr: TypeExpr, shape: ShapeState) -> tuple[int, int]:
    rank = len(shape.dimensions) if isinstance(shape, ShapeSpec) else 0
    if rank > 0:
        return (max(136, 24 + 24 * rank), 8)
    if (
        isinstance(texpr, IntrinsicTypeExpr)
        and texpr.category is IntrinsicCategory.CHARACTER
        and isinstance(texpr.character_length, DeferredCharacterLength)
    ):
        return (32, 8)
    if (
        role.polymorphic
        or isinstance(texpr, UnlimitedPolymorphicTypeExpr)
        or (isinstance(texpr, DerivedTypeExpr) and texpr.polymorphic)
    ):
        return (24, 8)
    return (16, 8)


def _intrinsic_size_and_align(
    texpr: IntrinsicTypeExpr,
    int_w: int,
    real_w: int,
    *,
    allow_dynamic_char: bool,
) -> tuple[int | None, int] | None:
    if isinstance(texpr.kind, DefaultKind):
        if texpr.category is IntrinsicCategory.CHARACTER:
            kw = 1
        elif texpr.category in (IntrinsicCategory.REAL, IntrinsicCategory.COMPLEX):
            kw = real_w
        else:
            kw = int_w
    elif isinstance(texpr.kind, ExplicitKind) and isinstance(texpr.kind.expression, IntegerLiteral):
        kw = int(texpr.kind.expression.value)
        if kw <= 0:
            return None
    else:
        return None

    if texpr.category is IntrinsicCategory.CHARACTER:
        clen = texpr.character_length
        if isinstance(clen, DefaultCharacterLength):
            return (kw, kw)
        if isinstance(clen, ExplicitCharacterLength):
            if isinstance(clen.expression, IntegerLiteral):
                return (kw * max(0, int(clen.expression.value)), kw)
            return None
        if isinstance(clen, (SpecificationCharacterLength, AssumedCharacterLength)):
            return (None, kw) if allow_dynamic_char else None
        return None
    if texpr.category is IntrinsicCategory.COMPLEX:
        return (kw * 2, kw)
    return (kw, kw)


def _shape_counts_by_guard(
    arena: GuardArena,
    base_guard: GuardID,
    base_prov: tuple[OriginID, ...],
    shape: ShapeState,
    *,
    allow_dynamic_bounds: bool,
) -> list[tuple[GuardID, int | None, tuple[OriginID, ...]]] | None:
    if isinstance(shape, NoShape):
        return [(base_guard, 1, base_prov)]
    cells: list[tuple[GuardID, int | None, tuple[OriginID, ...]]] = []
    for fc in shape.form.cases:
        fg = arena.and_(base_guard, fc.guard)
        if arena.satisfiable(fg) is Proof.NO:
            continue
        fprov = (*base_prov, *fc.provenance)
        if fc.value is not ShapeForm.EXPLICIT_SHAPE:
            if not allow_dynamic_bounds:
                return None
            cells.append((fg, None, fprov))
            continue
        dim_cells: list[tuple[GuardID, int | None, tuple[OriginID, ...]]] = [(fg, 1, fprov)]
        for dim in shape.dimensions:
            next_cells: list[tuple[GuardID, int | None, tuple[OriginID, ...]]] = []
            has_expr = not isinstance(dim.lower_expression, NoBoundExpression) or not isinstance(
                dim.upper_expression, NoBoundExpression
            )
            for cg, ccount, cprov in dim_cells:
                if ccount is None:
                    next_cells.append((cg, None, cprov))
                    continue
                covered = arena.false()
                for lc in dim.lower_value.cases:
                    for uc in dim.upper_value.cases:
                        ig = arena.and_(cg, lc.guard, uc.guard)
                        if arena.satisfiable(ig) is Proof.NO:
                            continue
                        covered = arena.or_(covered, ig)
                        ext = max(0, int(uc.value) - int(lc.value) + 1)
                        next_cells.append((ig, ccount * ext, (*cprov, *lc.provenance, *uc.provenance)))
                rem_g = arena.and_(cg, arena.not_(covered))
                if arena.satisfiable(rem_g) is not Proof.NO:
                    if not allow_dynamic_bounds or not has_expr:
                        return None
                    next_cells.append((rem_g, None, cprov))
            dim_cells = next_cells
            if not dim_cells:
                return None
        cells.extend(dim_cells)
    return cells if cells else None


def _resolve_decl_size_align_cases(
    arena: GuardArena,
    domain: GuardID,
    role_gv: GuardedValue[Role],
    type_gv: GuardedValue[TypeExpr],
    shape_gv: GuardedValue[ShapeState],
    layouts_by_tid: dict[TypeID, TypeLayout],
    int_w: int,
    real_w: int,
    *,
    role_allows_dynamic: Callable[[Role], bool],
) -> tuple[list[GuardedCase[ByteExtent]], list[GuardedCase[int]]] | None:
    size_cases: list[GuardedCase[ByteExtent]] = []
    align_cases: list[GuardedCase[int]] = []
    covered = arena.false()
    for rc in role_gv.cases:
        allow_dyn = role_allows_dynamic(rc.value)
        for tc in type_gv.cases:
            rt_g = arena.and_(domain, rc.guard, tc.guard)
            if arena.satisfiable(rt_g) is Proof.NO:
                continue
            for sc in shape_gv.cases:
                inter = arena.and_(rt_g, sc.guard)
                if arena.satisfiable(inter) is Proof.NO:
                    continue
                base_prov = (*rc.provenance, *tc.provenance, *sc.provenance)
                if _is_descriptor_backed(rc.value, tc.value):
                    dsz, dal = _descriptor_size_and_align(rc.value, tc.value, sc.value)
                    size_cases.append(GuardedCase(inter, DescriptorByteExtent(dsz), base_prov))
                    align_cases.append(GuardedCase(inter, dal, base_prov))
                    covered = arena.or_(covered, inter)
                    continue
                if isinstance(tc.value, AssumedTypeExpr):
                    if not allow_dyn:
                        return None
                    size_cases.append(GuardedCase(inter, DynamicByteExtent(), base_prov))
                    align_cases.append(GuardedCase(inter, 1, base_prov))
                    covered = arena.or_(covered, inter)
                    continue
                counts = _shape_counts_by_guard(
                    arena, inter, base_prov, sc.value, allow_dynamic_bounds=allow_dyn
                )
                if counts is None:
                    return None
                if isinstance(tc.value, IntrinsicTypeExpr):
                    sa = _intrinsic_size_and_align(
                        tc.value, int_w, real_w, allow_dynamic_char=allow_dyn
                    )
                    if sa is None:
                        return None
                    elem_sz, elem_al = sa
                    for cg, cnt, cprov in counts:
                        ext_val: ByteExtent = (
                            DynamicByteExtent()
                            if elem_sz is None or cnt is None
                            else StaticByteExtent(elem_sz * cnt)
                        )
                        size_cases.append(GuardedCase(cg, ext_val, cprov))
                        align_cases.append(GuardedCase(cg, elem_al, cprov))
                        covered = arena.or_(covered, cg)
                    continue
                if isinstance(tc.value, DerivedTypeExpr):
                    dt_ly = layouts_by_tid.get(tc.value.type_id)
                    if dt_ly is None:
                        return None
                    for cg, cnt, cprov in counts:
                        dt_cov = arena.false()
                        for lsz in dt_ly.size.cases:
                            if not isinstance(lsz.value, StaticByteExtent):
                                return None
                            for lal in dt_ly.alignment.cases:
                                lg = arena.and_(cg, lsz.guard, lal.guard)
                                if arena.satisfiable(lg) is Proof.NO:
                                    continue
                                dt_cov = arena.or_(dt_cov, lg)
                                ext_val_dt: ByteExtent = (
                                    DynamicByteExtent()
                                    if cnt is None
                                    else StaticByteExtent(lsz.value.byte_count * cnt)
                                )
                                size_cases.append(
                                    GuardedCase(lg, ext_val_dt, (*cprov, *lsz.provenance, *lal.provenance))
                                )
                                align_cases.append(
                                    GuardedCase(lg, int(lal.value), (*cprov, *lsz.provenance, *lal.provenance))
                                )
                                covered = arena.or_(covered, lg)
                        if arena.satisfiable(arena.and_(cg, arena.not_(dt_cov))) is not Proof.NO:
                            return None
                    continue
                return None
    if arena.satisfiable(arena.and_(domain, arena.not_(covered))) is not Proof.NO:
        return None
    return (size_cases, align_cases)


def _topo_sort_derived_types(
    builder: SemanticBuilder,
    derived_types: tuple[CollectedDerivedTypeRecord, ...],
    dc: DiagnosticCollector,
) -> list[CollectedDerivedTypeRecord]:
    by_tid = {dt.type_id: dt for dt in derived_types}
    ordered: list[CollectedDerivedTypeRecord] = []
    state: dict[TypeID, int] = {}

    def _visit(dt: CollectedDerivedTypeRecord) -> None:
        st = state.get(dt.type_id, 0)
        if st == 2:
            return
        if st == 1:
            dc.error("E_STORAGE_LAYOUT", f"cyclic derived type layout involving '{dt.name}'")
            return
        state[dt.type_id] = 1
        if dt.extends_name:
            ancs = builder.derived_type_ancestors(dt.type_id, dt.guard)
            if not ancs:
                dc.error(
                    "E_STORAGE_LAYOUT",
                    f"derived type '{dt.name}' extends unresolved parent '{dt.extends_name}'",
                )
            else:
                p_tid = ancs[0][1].type_id
                if p_tid in by_tid:
                    _visit(by_tid[p_tid])
        for mem in dt.members:
            m_decls = builder.bound_declarations(mem.entity_id)
            if not m_decls:
                continue
            m_decl = m_decls[0]
            has_non_desc = any(
                not _is_descriptor_backed(rc.value, tc.value)
                for rc in m_decl.role.cases
                for tc in m_decl.type.cases
            )
            if not has_non_desc:
                continue
            for tc in m_decl.type.cases:
                if isinstance(tc.value, DerivedTypeExpr) and tc.value.type_id in by_tid:
                    _visit(by_tid[tc.value.type_id])
        state[dt.type_id] = 2
        ordered.append(dt)

    for dt in derived_types:
        _visit(dt)
    return ordered


def _resolve_int_operand(
    builder: SemanticBuilder,
    val: int | NodeID,
) -> int | None:
    if isinstance(val, int):
        return None if isinstance(val, bool) else val
    fact = builder.solved_expr(val)
    if fact is not None:
        if isinstance(fact.const_value, IntegerLiteral):
            return int(fact.const_value.value)
        if isinstance(fact.const_value, int) and not isinstance(fact.const_value, bool):
            return fact.const_value
    return None


def _elem_byte_size_from_decl(
    bdecl: BoundDeclaration,
    layouts_by_tid: dict[TypeID, TypeLayout],
    int_w: int,
    real_w: int,
) -> int | None:
    if not bdecl.type.cases:
        return None
    texpr = next(iter(bdecl.type.cases)).value
    if isinstance(texpr, IntrinsicTypeExpr):
        sz_al = _intrinsic_size_and_align(texpr, int_w, real_w, allow_dynamic_char=False)
        return sz_al[0] if sz_al is not None else None
    if isinstance(texpr, DerivedTypeExpr):
        tl = layouts_by_tid.get(texpr.type_id)
        if tl is not None:
            st_ext = next((c.value for c in tl.size.cases if isinstance(c.value, StaticByteExtent)), None)
            if st_ext is not None:
                return int(st_ext.byte_count)
    return None


def _resolve_equiv_item_offset(
    builder: SemanticBuilder,
    item: CollectedEquivalenceItem,
    bdecl: BoundDeclaration,
    elem_size: int,
) -> int | None:
    offset = 0
    if item.index_values:
        shape_sp = next((c.value for c in bdecl.shape.cases if isinstance(c.value, ShapeSpec)), None)
        if shape_sp is None:
            return None
        dims = shape_sp.dimensions
        if len(item.index_values) == 1 and len(dims) > 1:
            idx_val = _resolve_int_operand(builder, item.index_values[0])
            if idx_val is None:
                return None
            lo0 = int(next(iter(dims[0].lower_value.cases)).value) if dims[0].lower_value.cases else 1
            flat = idx_val - lo0
        elif len(item.index_values) != len(dims):
            return None
        else:
            flat = 0
            stride = 1
            for k, raw_idx in enumerate(item.index_values):
                idx_val = _resolve_int_operand(builder, raw_idx)
                if idx_val is None:
                    return None
                dim = dims[k]
                if not dim.lower_value.cases or not dim.upper_value.cases:
                    return None
                lo = int(next(iter(dim.lower_value.cases)).value)
                hi = int(next(iter(dim.upper_value.cases)).value)
                ext = max(1, hi - lo + 1)
                flat += (idx_val - lo) * stride
                stride *= ext
        offset += flat * elem_size
    if item.substr_start is not None:
        s_val = _resolve_int_operand(builder, item.substr_start)
        if s_val is None or s_val < 1:
            return None
        offset += s_val - 1
    return offset


def _data_write_elem_offset(
    wr: DataWrite,
    bdecl: BoundDeclaration,
    elem_size: int,
) -> int:
    offset = 0
    for step in wr.target.steps:
        if isinstance(step, DataSubscriptStep):
            shape_sp = next((c.value for c in bdecl.shape.cases if isinstance(c.value, ShapeSpec)), None)
            if shape_sp is not None:
                dims = shape_sp.dimensions
                flat = 0
                stride = 1
                for k, idx_val in enumerate(step.indices):
                    if k < len(dims) and dims[k].lower_value.cases and dims[k].upper_value.cases:
                        lo = int(next(iter(dims[k].lower_value.cases)).value)
                        hi = int(next(iter(dims[k].upper_value.cases)).value)
                        ext = max(1, hi - lo + 1)
                        flat += (idx_val - lo) * stride
                        stride *= ext
                offset += flat * elem_size
        elif isinstance(step, DataSubstringStep):
            offset += max(0, int(step.start) - 1)
    return offset


def _adjusted_entity_data_actions(
    builder: SemanticBuilder,
    arena: GuardArena,
    eid: EntityID,
    bdecl: BoundDeclaration,
    member_offset: int,
    elem_size: int,
) -> tuple[GuardedValue[StorageAction], ...]:
    raw_actions = builder.solved_data_actions(eid)
    if not raw_actions:
        return ()
    out: list[GuardedValue[StorageAction]] = []
    for act_gv in raw_actions:
        new_cases: list[GuardedCase[StorageAction]] = []
        for act_c in act_gv.cases:
            act = act_c.value
            new_writes = tuple(
                replace(wr, byte_offset=member_offset + _data_write_elem_offset(wr, bdecl, elem_size))
                for wr in act.writes
            )
            new_cases.append(GuardedCase(act_c.guard, replace(act, writes=new_writes), act_c.provenance))
        out.append(
            make_guarded_value(
                arena,
                act_gv.domain,
                tuple(new_cases),
                kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                input_ids=(eid,),
            )
        )
    return tuple(out)


class StorageLifecyclePlanPass(Pass):
    """Emit TypeLayout and local StoragePlan records for solved entities."""

    name = "storage-lifecycle-plan"
    description = "Compute scalar and array storage layouts and lifecycle plans"
    input_type = dict
    output_type = dict
    requires = {"semantic_builder", "planned_program", "abi_target"}
    produces = {"storage_lifecycle_ready"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        dc = DiagnosticCollector()
        builder: SemanticBuilder | None = ctx.semantic_builder
        if builder is None:
            dc.error("E060", "storage-lifecycle-plan missing semantic_builder")
            return PassResult.failure(dc, partial_output=input_data)

        abi: AbiTarget = ctx.abi_target or DEFAULT_TARGET
        arena: GuardArena = builder.guard_arena()

        layouts_by_tid: dict[TypeID, TypeLayout] = {}
        for im_spec in builder.intrinsic_module_entities():
            if getattr(im_spec, "kind_category", "") != "intrinsic_type":
                continue
            im_tid = TypeID(defining_entity=im_spec.entity_id, declaration_node=im_spec.entity_id.declaration_node)
            if im_tid in layouts_by_tid:
                continue
            im_guard = arena.true()
            im_orig = (im_spec.entity_id.declaration_node.origin,)
            im_layout = TypeLayout(
                type_id=im_tid,
                guard=im_guard,
                parent_types=(),
                members=(),
                bindings=(),
                generics=(),
                finals=(),
                size=make_guarded_value(
                    arena,
                    im_guard,
                    (GuardedCase(im_guard, StaticByteExtent(8), im_orig),),
                    kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                    input_ids=(im_spec.entity_id,),
                ),
                alignment=make_guarded_value(
                    arena,
                    im_guard,
                    (GuardedCase(im_guard, 8, im_orig),),
                    kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                    input_ids=(im_spec.entity_id,),
                ),
            )
            layouts_by_tid[im_tid] = im_layout
            builder.add_layout(im_layout)

        im_known_guards = [
            rec.guard
            for rec in builder.invalid_subdomains()
            if rec.status is ConfigDomainStatus.INPUT_MISSING
            and arena.satisfiable(rec.guard) is not Proof.UNKNOWN
        ]
        not_input_missing_guard = (
            arena.and_(*(arena.not_(g) for g in im_known_guards))
            if im_known_guards
            else arena.true()
        )
        source_invalid_by_scope: dict[ScopeID, list[GuardID]] = {}
        # A guard that is SOURCE_INVALID *for one entity* (anchored on that
        # entity's declaration node) is a configuration arm where the entity
        # does not exist -- e.g. a kind selector that resolves to an
        # unrepresentable value only in that build.  Indexed once here so the
        # per-entity layout loop can narrow its own domain without rescanning.
        source_invalid_by_decl_node: dict[NodeID, list[GuardID]] = {}
        for rec in builder.invalid_subdomains():
            if rec.status is not ConfigDomainStatus.SOURCE_INVALID:
                continue
            if arena.satisfiable(rec.guard) is not Proof.NO:
                source_invalid_by_decl_node.setdefault(rec.node_id, []).append(rec.guard)
            if arena.satisfiable(rec.guard) is not Proof.UNKNOWN:
                source_invalid_by_scope.setdefault(rec.scope_id, []).append(rec.guard)

        def _not_invalid_guard_for_scope(scope_id: ScopeID) -> GuardID:
            parts: list[GuardID] = []
            if not_input_missing_guard != arena.true():
                parts.append(not_input_missing_guard)
            cur: ScopeID | None = scope_id
            while cur is not None:
                for g in source_invalid_by_scope.get(cur, ()):
                    parts.append(arena.not_(g))
                cur = builder.parent_scope_of(cur) or cur.parent
            return arena.and_(*parts) if parts else arena.true()

        def _narrowed_derived_type_invalid_guards(
            bdecl_type: GuardedValue[TypeExpr],
            domain_guard: GuardID,
        ) -> list[GuardID]:
            inv_out: list[GuardID] = []
            for tc in bdecl_type.cases:
                if not isinstance(tc.value, DerivedTypeExpr):
                    continue
                comp_ly = layouts_by_tid.get(tc.value.type_id)
                if comp_ly is None:
                    continue
                ly_dom = comp_ly.size.domain
                if arena.implies(arena.and_(domain_guard, tc.guard), ly_dom) is not Proof.YES:
                    uncov = arena.and_(domain_guard, tc.guard, arena.not_(ly_dom))
                    if arena.satisfiable(uncov) is Proof.YES:
                        inv_out.append(uncov)
            return inv_out

        for dt in _topo_sort_derived_types(builder, builder.derived_types(), dc):
            type_id = dt.type_id
            dt_eff_guard = (
                arena.and_(dt.guard, not_input_missing_guard)
                if not_input_missing_guard != arena.true()
                else dt.guard
            )
            if arena.satisfiable(dt_eff_guard) is Proof.NO:
                dt_eff_guard = dt.guard
            dt_inv_guards: list[GuardID] = []
            if dt.extends_name:
                ancs_inv = builder.derived_type_ancestors(type_id, dt_eff_guard)
                if ancs_inv:
                    anc_cov = arena.or_(*(ag for ag, _adt in ancs_inv))
                    rem_anc_cov = arena.and_(dt_eff_guard, arena.not_(anc_cov))
                    if arena.satisfiable(rem_anc_cov) is Proof.YES:
                        dt_inv_guards.append(rem_anc_cov)
                    for anc_g_i, anc_dt_i in ancs_inv:
                        anc_ly_i = layouts_by_tid.get(anc_dt_i.type_id)
                        if anc_ly_i is not None:
                            anc_uncov = arena.and_(
                                dt_eff_guard, anc_g_i, arena.not_(anc_ly_i.size.domain)
                            )
                            if arena.satisfiable(anc_uncov) is Proof.YES:
                                dt_inv_guards.append(anc_uncov)
            for mem_i in dt.members:
                for g_i in source_invalid_by_decl_node.get(mem_i.entity_id.declaration_node, ()):
                    mem_inv = arena.and_(dt_eff_guard, g_i)
                    if arena.satisfiable(mem_inv) is Proof.YES:
                        dt_inv_guards.append(mem_inv)
                for m_decl_i in builder.bound_declarations(mem_i.entity_id):
                    dt_inv_guards.extend(
                        _narrowed_derived_type_invalid_guards(m_decl_i.type, dt_eff_guard)
                    )
            if dt_inv_guards:
                inv_union = arena.and_(dt_eff_guard, arena.or_(*dt_inv_guards))
                narrowed_dt = arena.and_(dt_eff_guard, arena.not_(inv_union))
                if (
                    arena.satisfiable(narrowed_dt) is Proof.YES
                    and builder.try_isolate_invalid_subdomain(
                        dt.scope_id,
                        dt.node_id,
                        inv_union,
                        f"derived type '{dt.name}' layout narrowed by invalid component/ancestor domain",
                        status=ConfigDomainStatus.SOURCE_INVALID,
                    )
                ):
                    dt_eff_guard = narrowed_dt
            comp_gvs: list[GuardedValue[TypeComponent]] = []
            cells: list[tuple[GuardID, int, int, tuple[OriginID, ...]]] = [
                (dt_eff_guard, 0, 1, (dt.origin,))
            ]
            if dt.extends_name:
                ancs = builder.derived_type_ancestors(type_id, dt.guard)
                if not ancs or ancs[0][1].type_id not in layouts_by_tid:
                    dc.error(
                        "E_STORAGE_LAYOUT",
                        f"derived type '{dt.name}' missing parent layout for '{dt.extends_name}'",
                    )
                    cells = []
                else:
                    anc_g, anc_dt = ancs[0]
                    anc_ly = layouts_by_tid[anc_dt.type_id]
                    next_cells: list[tuple[GuardID, int, int, tuple[OriginID, ...]]] = []
                    for cg, off, malign, cprov in cells:
                        rem_anc = arena.and_(cg, arena.not_(anc_g))
                        if arena.satisfiable(rem_anc) is not Proof.NO:
                            dc.error(
                                "E_STORAGE_LAYOUT",
                                f"derived type '{dt.name}' parent '{dt.extends_name}' does not cover domain",
                            )
                        for lsz in anc_ly.size.cases:
                            if not isinstance(lsz.value, StaticByteExtent):
                                dc.error(
                                    "E_STORAGE_LAYOUT",
                                    f"derived type '{dt.name}' parent '{dt.extends_name}' has non-static size",
                                )
                                continue
                            for lal in anc_ly.alignment.cases:
                                lg = arena.and_(cg, anc_g, lsz.guard, lal.guard)
                                if arena.satisfiable(lg) is Proof.NO:
                                    continue
                                next_cells.append(
                                    (
                                        lg,
                                        off + lsz.value.byte_count,
                                        max(malign, int(lal.value)),
                                        (*cprov, *lsz.provenance, *lal.provenance),
                                    )
                                )
                    cells = next_cells

            for idx, mem in enumerate(dt.members):
                m_decls = builder.bound_declarations(mem.entity_id)
                if not m_decls:
                    dc.error(
                        "E_STORAGE_LAYOUT",
                        f"derived type '{dt.name}' component '{mem.name}' has no bound declaration",
                    )
                    cells = []
                    break
                m_decl = m_decls[0]
                comp = TypeComponent(
                    entity=mem.entity_id,
                    source_order=idx,
                    type=m_decl.type,
                    shape=m_decl.shape,
                )
                comp_gvs.append(
                    make_guarded_value(
                        arena,
                        mem.guard,
                        (GuardedCase(mem.guard, comp, (mem.origin or dt.origin,)),),
                        kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                        input_ids=(type_id, mem.entity_id),  # type: ignore[arg-type]
                    )
                )
                next_cells = []
                for cg, off, malign, cprov in cells:
                    inact_g = arena.and_(cg, arena.not_(mem.guard))
                    if arena.satisfiable(inact_g) is not Proof.NO:
                        next_cells.append((inact_g, off, malign, cprov))
                    act_g = arena.and_(cg, mem.guard)
                    if arena.satisfiable(act_g) is Proof.NO:
                        continue
                    dt_opts = builder.file_compile_options(dt.scope_id.file_id)
                    resolved = _resolve_decl_size_align_cases(
                        arena,
                        act_g,
                        m_decl.role,
                        m_decl.type,
                        m_decl.shape,
                        layouts_by_tid,
                        dt_opts.int_width,
                        dt_opts.real_width,
                        role_allows_dynamic=lambda _r: False,
                    )
                    if resolved is None:
                        dc.error(
                            "E_STORAGE_LAYOUT",
                            f"derived type '{dt.name}' component '{mem.name}' has unresolved size/alignment",
                        )
                        continue
                    msz_cases, mal_cases = resolved
                    for sc_sz, sc_al in zip(msz_cases, mal_cases):
                        if not isinstance(sc_sz.value, (StaticByteExtent, DescriptorByteExtent)):
                            dc.error(
                                "E_STORAGE_LAYOUT",
                                f"derived type '{dt.name}' component '{mem.name}' has dynamic size",
                            )
                            continue
                        aligned_off = _align_up(off, int(sc_al.value))
                        next_cells.append(
                            (
                                sc_sz.guard,
                                aligned_off + sc_sz.value.byte_count,
                                max(malign, int(sc_al.value)),
                                (*cprov, *sc_sz.provenance),
                            )
                        )
                cells = next_cells

            size_cases = tuple(
                GuardedCase(cg, StaticByteExtent(max(1, _align_up(off, malign))), cprov)
                for cg, off, malign, cprov in cells
            )
            align_cases = tuple(
                GuardedCase(cg, max(1, malign), cprov)
                for cg, _off, malign, cprov in cells
            )
            dt_size_gv = make_guarded_value(
                arena,
                dt_eff_guard,
                size_cases,
                kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                input_ids=(dt.entity_id, type_id),  # type: ignore[arg-type]
            )
            dt_align_gv = make_guarded_value(
                arena,
                dt_eff_guard,
                align_cases,
                kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                input_ids=(dt.entity_id, type_id),  # type: ignore[arg-type]
            )
            for gv_chk in (dt_size_gv, dt_align_gv):
                if (
                    not gv_chk.cases
                    or arena.satisfiable(gv_chk.missing) is not Proof.NO
                    or arena.satisfiable(gv_chk.conflict) is not Proof.NO
                ):
                    dc.error(
                        "E_STORAGE_LAYOUT",
                        f"derived type '{dt.name}' has incomplete or conflicting layout coverage",
                    )
            anc_gvs = tuple(
                make_guarded_value(
                    arena,
                    anc_g,
                    (GuardedCase(anc_g, anc_dt.type_id, (anc_dt.origin,)),),
                    kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                    input_ids=(type_id, anc_dt.type_id),  # type: ignore[arg-type]
                )
                for anc_g, anc_dt in builder.derived_type_ancestors(type_id, dt.guard)
            )
            from alforce.hir.semantic_plans import TypeBindingSpec
            binding_gvs: list[GuardedValue[EntityID]] = []
            binding_spec_gvs: list[GuardedValue[TypeBindingSpec]] = []
            generic_gvs: list[GuardedValue[EntityID]] = []
            for b in dt.bindings:
                binding_spec_gvs.append(
                    make_guarded_value(
                        arena,
                        b.guard,
                        (
                            GuardedCase(
                                b.guard,
                                TypeBindingSpec(
                                    name=b.name,
                                    target=b.target,
                                    nopass=b.nopass,
                                    pass_arg=b.pass_arg,
                                    generics=b.generics,
                                    iface=b.iface,
                                    deferred=b.deferred,
                                    non_overridable=b.non_overridable,
                                ),
                                (b.origin,),
                            ),
                        ),
                        kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                        input_ids=(type_id,),  # type: ignore[arg-type]
                    )
                )
                if b.generics:
                    for g_spec in b.generics:
                        u_g = builder.resolve_contained_or_external_procedure(dt.scope_id, g_spec)
                        if u_g is not None and u_g.proc_entity_id is not None:
                            generic_gvs.append(
                                make_guarded_value(
                                    arena,
                                    b.guard,
                                    (GuardedCase(b.guard, u_g.proc_entity_id, (b.origin,)),),
                                    kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                                    input_ids=(type_id, u_g.proc_entity_id),  # type: ignore[arg-type]
                                )
                            )
                elif b.target:
                    u_b = builder.resolve_contained_or_external_procedure(dt.scope_id, b.target)
                    if u_b is not None and u_b.proc_entity_id is not None:
                        binding_gvs.append(
                            make_guarded_value(
                                arena,
                                b.guard,
                                (GuardedCase(b.guard, u_b.proc_entity_id, (b.origin,)),),
                                kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                                input_ids=(type_id, u_b.proc_entity_id),  # type: ignore[arg-type]
                            )
                        )
            final_gvs: list[GuardedValue[EntityID]] = []
            for fname in dt.finals:
                u_f = builder.resolve_contained_or_external_procedure(dt.scope_id, fname)
                if u_f is not None and u_f.proc_entity_id is not None:
                    final_gvs.append(
                        make_guarded_value(
                            arena,
                            dt.guard,
                            (GuardedCase(dt.guard, u_f.proc_entity_id, (dt.origin,)),),
                            kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                            input_ids=(type_id, u_f.proc_entity_id),  # type: ignore[arg-type]
                        )
                    )
            for fname, fguard, forigin in dt.guarded_finals:
                eff_fguard = arena.and_(dt.guard, fguard)
                if arena.satisfiable(eff_fguard) is Proof.NO:
                    continue
                u_f = builder.resolve_contained_or_external_procedure(dt.scope_id, fname)
                if u_f is not None and u_f.proc_entity_id is not None:
                    final_gvs.append(
                        make_guarded_value(
                            arena,
                            eff_fguard,
                            (GuardedCase(eff_fguard, u_f.proc_entity_id, (forigin,)),),
                            kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                            input_ids=(type_id, u_f.proc_entity_id),  # type: ignore[arg-type]
                        )
                    )
            dt_layout = TypeLayout(
                type_id=type_id,
                guard=dt.guard,
                parent_types=anc_gvs,
                members=tuple(comp_gvs),
                bindings=tuple(binding_gvs),
                generics=tuple(generic_gvs),
                finals=tuple(final_gvs),
                size=dt_size_gv,
                alignment=dt_align_gv,
                binding_specs=tuple(binding_spec_gvs),
            )
            layouts_by_tid[type_id] = dt_layout
            builder.add_layout(dt_layout)

        ent_layout_info: dict[EntityID, tuple[BoundDeclaration, GuardedValue[ByteExtent], GuardedValue[int]]] = {}
        scope_var_entities: dict[tuple[ScopeID, str], EntityID] = {}
        scope_proc_entities: dict[tuple[ScopeID, str], EntityID] = {}
        units_by_scope = {u.unit_scope: u for u in builder.units()}

        for entity in builder.entities():
            eid = entity.entity_id
            if eid.kind is EntityKind.PROCEDURE:
                pname = builder.entity_name(eid).lower()
                if pname:
                    scope_proc_entities.setdefault((eid.scope, pname), eid)
                continue
            if eid.kind in (EntityKind.SYNTHETIC, EntityKind.DERIVED_TYPE):
                continue
            decls = entity.declarations
            if not decls:
                continue
            bdecl = decls[0]
            if any(c.value.parameter or c.value.component for c in bdecl.role.cases):
                continue
            ent_name = builder.entity_name(eid).lower()
            if ent_name:
                scope_var_entities.setdefault((eid.scope, ent_name), eid)

            type_id = TypeID(defining_entity=eid, declaration_node=eid.declaration_node)
            is_mod_storage = eid.scope.kind in (ScopeKind.MODULE, ScopeKind.SUBMODULE)
            scope_kind = eid.scope.kind
            has_common_or_equiv_storage = any(
                isinstance(sc.value, StorageID)
                and sc.value.kind in (StorageKind.COMMON, StorageKind.EQUIVALENCE)
                for sc in bdecl.storage.cases
            )
            has_cray_pointee_storage = any(
                isinstance(sc.value, StorageID) and sc.value.kind is StorageKind.CRAY_POINTEE
                for sc in bdecl.storage.cases
            )

            def _role_allows_dynamic(
                r: Role,
                *,
                _is_mod: bool = is_mod_storage,
                _sk: ScopeKind = scope_kind,
                _ce: bool = has_common_or_equiv_storage,
                _cp: bool = has_cray_pointee_storage,
            ) -> bool:
                if _ce:
                    return False
                if _cp:
                    return True
                return bool(r.dummy) or (
                    not _is_mod
                    and not r.save
                    and _sk in (ScopeKind.PROCEDURE, ScopeKind.BLOCK)
                )

            ent_opts = builder.file_compile_options(eid.scope.file_id)
            scope_not_inv = _not_invalid_guard_for_scope(eid.scope)
            # Remove exactly the arms in which *this* entity is invalid (a
            # kind selector that an unrepresentable macro value activates only
            # in that build) so its layout is planned only where it is valid;
            # a scope-wide invalid guard (a genuinely broken sibling construct)
            # must still invalidate the whole entity, as before.
            own_inv_guards = source_invalid_by_decl_node.get(eid.declaration_node, ())
            ent_eff_guard = (
                arena.and_(bdecl.guard, scope_not_inv)
                if scope_not_inv != arena.true()
                else bdecl.guard
            )
            if own_inv_guards:
                ent_eff_guard = arena.and_(
                    ent_eff_guard, arena.and_(*(arena.not_(g) for g in own_inv_guards))
                )
            ent_dt_inv = _narrowed_derived_type_invalid_guards(bdecl.type, ent_eff_guard)
            if ent_dt_inv:
                ent_inv_union = arena.and_(ent_eff_guard, arena.or_(*ent_dt_inv))
                narrowed_ent = arena.and_(ent_eff_guard, arena.not_(ent_inv_union))
                if (
                    arena.satisfiable(narrowed_ent) is Proof.YES
                    and builder.try_isolate_invalid_subdomain(
                        eid.scope,
                        eid.declaration_node,
                        ent_inv_union,
                        f"entity {eid} layout narrowed by invalid derived-type domain",
                        status=ConfigDomainStatus.SOURCE_INVALID,
                    )
                ):
                    ent_eff_guard = narrowed_ent
            if arena.satisfiable(ent_eff_guard) is Proof.NO:
                continue
            resolved_ent = _resolve_decl_size_align_cases(
                arena,
                ent_eff_guard,
                bdecl.role,
                bdecl.type,
                bdecl.shape,
                layouts_by_tid,
                ent_opts.int_width,
                ent_opts.real_width,
                role_allows_dynamic=_role_allows_dynamic,
            )
            if resolved_ent is None:
                dc.error(
                    "E_STORAGE_LAYOUT",
                    f"entity {eid} has unresolved size/alignment or uncovered layout domain",
                )
                continue
            ent_size_cases, ent_align_cases = resolved_ent
            size_gv = make_guarded_value(
                arena,
                ent_eff_guard,
                tuple(ent_size_cases),
                kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                input_ids=(eid, type_id),  # type: ignore[arg-type]
            )
            align_gv = make_guarded_value(
                arena,
                ent_eff_guard,
                tuple(ent_align_cases),
                kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                input_ids=(eid, type_id),  # type: ignore[arg-type]
            )
            for chk_gv in (size_gv, align_gv):
                if (
                    not chk_gv.cases
                    or arena.satisfiable(chk_gv.missing) is not Proof.NO
                    or arena.satisfiable(chk_gv.conflict) is not Proof.NO
                ):
                    dc.error(
                        "E_STORAGE_LAYOUT",
                        f"entity {eid} has incomplete or conflicting storage layout",
                    )
            builder.add_layout(
                TypeLayout(
                    type_id=type_id,
                    guard=bdecl.guard,
                    parent_types=(),
                    members=(),
                    bindings=(),
                    generics=(),
                    finals=(),
                    size=size_gv,
                    alignment=align_gv,
                )
            )
            if any(c.value.dummy for c in bdecl.role.cases):
                continue
            ent_layout_info[eid] = (bdecl, size_gv, align_gv)

        handled_entities: set[EntityID] = set()

        for scope_id in builder.scopes():
            scope_not_inv = _not_invalid_guard_for_scope(scope_id)
            cb_recs = builder.common_blocks_for_scope(scope_id)
            eq_recs = builder.equivalence_groups_for_scope(scope_id)

            # Build EQUIVALENCE weighted union-find: eid -> (root_eid, offset_from_root)
            eq_parent: dict[EntityID, tuple[EntityID, int]] = {}

            def _eq_find(e: EntityID) -> tuple[EntityID, int]:
                if e not in eq_parent:
                    eq_parent[e] = (e, 0)
                    return (e, 0)
                p, off = eq_parent[e]
                if p == e:
                    return (e, 0)
                root, root_off = _eq_find(p)
                eq_parent[e] = (root, off + root_off)
                return eq_parent[e]

            for eqrec in eq_recs:
                if scope_not_inv != arena.true() and arena.satisfiable(arena.and_(eqrec.guard, scope_not_inv)) is Proof.NO:
                    continue
                if len(eqrec.items) < 2:
                    continue
                resolved_items: list[tuple[EntityID, int]] = []
                ok_eq = True
                for item in eqrec.items:
                    eid_opt = scope_var_entities.get((scope_id, item.var_name))
                    if eid_opt is None or eid_opt not in ent_layout_info:
                        dc.error(
                            "E_STORAGE_CONFLICT",
                            f"EQUIVALENCE member '{item.var_name}' has no storage layout",
                        )
                        ok_eq = False
                        break
                    bdecl_i, _sz_i, _al_i = ent_layout_info[eid_opt]
                    eq_opts = builder.file_compile_options(eid_opt.scope.file_id)
                    esz_i = _elem_byte_size_from_decl(bdecl_i, layouts_by_tid, eq_opts.int_width, eq_opts.real_width)
                    if esz_i is None:
                        dc.error(
                            "E_STORAGE_LAYOUT",
                            f"EQUIVALENCE member '{item.var_name}' requires static element size",
                        )
                        ok_eq = False
                        break
                    ioff = _resolve_equiv_item_offset(builder, item, bdecl_i, esz_i)
                    if ioff is None:
                        dc.error(
                            "E_STORAGE_LAYOUT",
                            f"EQUIVALENCE subscript/substring for '{item.var_name}' is not constant",
                        )
                        ok_eq = False
                        break
                    resolved_items.append((eid_opt, ioff))
                if not ok_eq or len(resolved_items) < 2:
                    continue
                base_eid, base_off = resolved_items[0]
                for other_eid, other_off in resolved_items[1:]:
                    delta = base_off - other_off
                    r_base, off_base = _eq_find(base_eid)
                    r_other, off_other = _eq_find(other_eid)
                    if r_base == r_other:
                        if off_other - off_base != delta:
                            dc.error(
                                "E_STORAGE_CONFLICT",
                                f"contradictory EQUIVALENCE offsets for {other_eid} and {base_eid}",
                            )
                    else:
                        eq_parent[r_other] = (r_base, off_base + delta - off_other)

            eq_components: dict[EntityID, list[tuple[EntityID, int]]] = {}
            for e in list(eq_parent.keys()):
                root, off = _eq_find(e)
                eq_components.setdefault(root, []).append((e, off))

            # Group COMMON records in this scope by canonical block name
            cb_by_name: dict[str, list[Any]] = {}
            for cbrec in cb_recs:
                if scope_not_inv != arena.true() and arena.satisfiable(arena.and_(cbrec.guard, scope_not_inv)) is Proof.NO:
                    continue
                cb_by_name.setdefault(cbrec.block_name, []).append(cbrec)

            entity_to_common: dict[EntityID, list[tuple[str, GuardID]]] = {}
            for bname, recs in cb_by_name.items():
                cb_storage_id = StorageID(scope_id, StorageKind.COMMON, recs[0].node_id)
                cb_guard = arena.or_(*(r.guard for r in recs))
                all_disjoint = len(recs) > 1 and all(
                    arena.disjoint(recs[i].guard, recs[j].guard) is Proof.YES
                    for i in range(len(recs))
                    for j in range(i + 1, len(recs))
                )
                cursor = 0
                max_align = 1
                cb_members_order: list[EntityID] = []
                cb_member_offset_cases: dict[EntityID, list[GuardedCase[int]]] = {}
                cb_member_guards: dict[EntityID, GuardID] = {}
                cb_member_offsets: dict[EntityID, int] = {}
                cb_inits: list[GuardedValue[StorageAction]] = []
                cb_size_cases: list[GuardedCase[StaticByteExtent]] = []
                cb_ok = True

                for rec in recs:
                    if all_disjoint:
                        cursor = 0
                    for mname in rec.member_names:
                        meid = scope_var_entities.get((scope_id, mname))
                        if meid is None or meid not in ent_layout_info:
                            dc.error("E_STORAGE_LAYOUT", f"COMMON /{bname}/ member '{mname}' has no layout")
                            cb_ok = False
                            continue
                        prev_entries = entity_to_common.get(meid, ())
                        if any(
                            prev_b != bname or arena.disjoint(prev_g, rec.guard) is not Proof.YES
                            for prev_b, prev_g in prev_entries
                        ):
                            dc.error(
                                "E_STORAGE_CONFLICT",
                                f"member '{mname}' declared in multiple COMMON blocks",
                            )
                            cb_ok = False
                            continue
                        entity_to_common.setdefault(meid, []).append((bname, rec.guard))
                        bdecl_m, sz_gv_m, al_gv_m = ent_layout_info[meid]
                        if not sz_gv_m.cases or not all(isinstance(c.value, (StaticByteExtent, DescriptorByteExtent)) for c in sz_gv_m.cases):
                            dc.error("E_STORAGE_LAYOUT", f"COMMON /{bname}/ member '{mname}' must have static size")
                            cb_ok = False
                            continue
                        m_size = max(int(c.value.byte_count) for c in sz_gv_m.cases if isinstance(c.value, (StaticByteExtent, DescriptorByteExtent)))
                        m_align = max((int(c.value) for c in al_gv_m.cases), default=1)
                        cursor = _align_up(cursor, m_align)
                        m_off = cursor
                        cursor += m_size
                        max_align = max(max_align, m_align)
                        cb_member_offsets[meid] = m_off
                        m_guard = arena.and_(bdecl_m.guard, rec.guard) if all_disjoint else bdecl_m.guard
                        if meid not in cb_member_offset_cases:
                            cb_members_order.append(meid)
                            cb_member_offset_cases[meid] = []
                            cb_member_guards[meid] = m_guard
                        else:
                            cb_member_guards[meid] = arena.or_(cb_member_guards[meid], m_guard)
                        cb_member_offset_cases[meid].append(GuardedCase(m_guard, m_off, ()))
                        cb_m_opts = builder.file_compile_options(meid.scope.file_id)
                        esz_m = _elem_byte_size_from_decl(bdecl_m, layouts_by_tid, cb_m_opts.int_width, cb_m_opts.real_width) or m_size
                        cb_inits.extend(
                            _adjusted_entity_data_actions(builder, arena, meid, bdecl_m, m_off, esz_m)
                        )
                        handled_entities.add(meid)
                    if all_disjoint:
                        cb_size_cases.append(GuardedCase(rec.guard, StaticByteExtent(cursor), ()))

                cb_members: list[StorageMember] = []
                for meid in cb_members_order:
                    bdecl_m, sz_gv_m, al_gv_m = ent_layout_info[meid]
                    m_dom = cb_member_guards[meid]
                    off_gv = make_guarded_value(
                        arena,
                        m_dom,
                        tuple(cb_member_offset_cases[meid]),
                        kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                        input_ids=(meid, cb_storage_id),  # type: ignore[arg-type]
                    )
                    cb_members.append(
                        StorageMember(
                            entity=meid,
                            guard=m_dom,
                            type=bdecl_m.type,
                            shape=bdecl_m.shape,
                            byte_size=sz_gv_m,
                            byte_offset=off_gv,
                            alignment=al_gv_m,
                            alias_anchor=NoAliasAnchor(),
                        )
                    )

                # Pull in EQUIVALENCE components connected to any member of this COMMON block
                total_size = cursor
                seen_roots: set[EntityID] = set()
                for meid in list(cb_member_offsets.keys()):
                    if meid not in eq_parent:
                        continue
                    root, m_rel = _eq_find(meid)
                    if root in seen_roots:
                        continue
                    seen_roots.add(root)
                    anchor_off = cb_member_offsets[meid]
                    for eq_eid, eq_rel in eq_components.get(root, ()):
                        eq_off = anchor_off + (eq_rel - m_rel)
                        if eq_off < 0:
                            dc.error(
                                "E_STORAGE_CONFLICT",
                                f"EQUIVALENCE extends COMMON /{bname}/ before start (offset {eq_off})",
                            )
                            cb_ok = False
                            continue
                        if eq_eid in cb_member_offsets:
                            if cb_member_offsets[eq_eid] != eq_off:
                                dc.error(
                                    "E_STORAGE_CONFLICT",
                                    f"EQUIVALENCE conflicts with COMMON /{bname}/ layout for {eq_eid}",
                                )
                                cb_ok = False
                            continue
                        if any(prev_b != bname for prev_b, _ in entity_to_common.get(eq_eid, ())):
                            other_b = next(prev_b for prev_b, _ in entity_to_common[eq_eid] if prev_b != bname)
                            dc.error(
                                "E_STORAGE_CONFLICT",
                                f"EQUIVALENCE associates COMMON /{bname}/ with /{other_b}/",
                            )
                            cb_ok = False
                            continue
                        if eq_eid in handled_entities:
                            continue
                        bdecl_e, sz_gv_e, al_gv_e = ent_layout_info[eq_eid]
                        if not sz_gv_e.cases or not all(isinstance(c.value, (StaticByteExtent, DescriptorByteExtent)) for c in sz_gv_e.cases):
                            dc.error("E_STORAGE_LAYOUT", f"EQUIVALENCE member {eq_eid} must have static size")
                            cb_ok = False
                            continue
                        e_size = max(int(c.value.byte_count) for c in sz_gv_e.cases if isinstance(c.value, (StaticByteExtent, DescriptorByteExtent)))
                        e_align = max((int(c.value) for c in al_gv_e.cases), default=1)
                        max_align = max(max_align, e_align)
                        total_size = max(total_size, eq_off + e_size)
                        off_gv = make_guarded_value(
                            arena,
                            bdecl_e.guard,
                            (GuardedCase(bdecl_e.guard, eq_off, ()),),
                            kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                            input_ids=(eq_eid, cb_storage_id),  # type: ignore[arg-type]
                        )
                        cb_members.append(
                            StorageMember(
                                entity=eq_eid,
                                guard=bdecl_e.guard,
                                type=bdecl_e.type,
                                shape=bdecl_e.shape,
                                byte_size=sz_gv_e,
                                byte_offset=off_gv,
                                alignment=al_gv_e,
                                alias_anchor=meid,
                            )
                        )
                        cb_e_opts = builder.file_compile_options(eq_eid.scope.file_id)
                        esz_e = _elem_byte_size_from_decl(bdecl_e, layouts_by_tid, cb_e_opts.int_width, cb_e_opts.real_width) or e_size
                        cb_inits.extend(
                            _adjusted_entity_data_actions(builder, arena, eq_eid, bdecl_e, eq_off, esz_e)
                        )
                        handled_entities.add(eq_eid)

                if not cb_ok or not cb_members:
                    continue
                cb_size_gv = make_guarded_value(
                    arena,
                    cb_guard,
                    tuple(cb_size_cases) if all_disjoint else (GuardedCase(cb_guard, StaticByteExtent(total_size), ()),),
                    kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                    input_ids=(cb_storage_id,),  # type: ignore[arg-type]
                )
                cb_align_gv = make_guarded_value(
                    arena,
                    cb_guard,
                    (GuardedCase(cb_guard, max_align, ()),),
                    kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                    input_ids=(cb_storage_id,),  # type: ignore[arg-type]
                )
                builder.add_storage(
                    StoragePlan(
                        storage_id=cb_storage_id,
                        owner=scope_id,
                        guard=cb_guard,
                        members=tuple(cb_members),
                        lifetime=StorageLifetime.COMMON,
                        byte_size=cb_size_gv,
                        alignment=cb_align_gv,
                        initialization=tuple(cb_inits),
                        common_block_name=bname,
                        common_abi_name=abi.common_symbol(bname),
                    )
                )

            # Non-COMMON EQUIVALENCE components
            for root, comp_items in eq_components.items():
                if any(e in handled_entities for e, _ in comp_items):
                    continue
                if len(comp_items) < 2:
                    continue
                min_off = min(off for _e, off in comp_items)
                norm_items = [(e, off - min_off) for e, off in comp_items]
                # Anchor node matches semantic_solve.py's first declaration in decls_by_key order
                anchor_eid = norm_items[0][0]
                for e_cand, _ in norm_items:
                    if e_cand in ent_layout_info and any(
                        isinstance(sc.value, StorageID) and sc.value.kind is StorageKind.EQUIVALENCE
                        for sc in ent_layout_info[e_cand][0].storage.cases
                    ):
                        for sc in ent_layout_info[e_cand][0].storage.cases:
                            if isinstance(sc.value, StorageID) and sc.value.kind is StorageKind.EQUIVALENCE:
                                anchor_node = sc.value.declaration_node
                                anchor_slot = sc.value.slot
                                break
                        break
                else:
                    anchor_node = anchor_eid.declaration_node
                    anchor_slot = anchor_eid.item_position
                eq_storage_id = StorageID(scope_id, StorageKind.EQUIVALENCE, anchor_node, anchor_slot)
                eq_guard = ent_layout_info[anchor_eid][0].guard
                eq_members: list[StorageMember] = []
                eq_inits: list[GuardedValue[StorageAction]] = []
                total_size = 0
                max_align = 1
                any_saved = False
                is_mod_eq = scope_id.kind in (ScopeKind.MODULE, ScopeKind.SUBMODULE)
                for e_mem, e_off in norm_items:
                    bdecl_e, sz_gv_e, al_gv_e = ent_layout_info[e_mem]
                    if not sz_gv_e.cases or not all(isinstance(c.value, (StaticByteExtent, DescriptorByteExtent)) for c in sz_gv_e.cases):
                        dc.error("E_STORAGE_LAYOUT", f"EQUIVALENCE member {e_mem} must have static size")
                        continue
                    e_size = max(int(c.value.byte_count) for c in sz_gv_e.cases if isinstance(c.value, (StaticByteExtent, DescriptorByteExtent)))
                    e_align = max((int(c.value) for c in al_gv_e.cases), default=1)
                    total_size = max(total_size, e_off + e_size)
                    max_align = max(max_align, e_align)
                    if any(rc.value.save for rc in bdecl_e.role.cases) or builder.solved_data_actions(e_mem):
                        any_saved = True
                    off_gv = make_guarded_value(
                        arena,
                        bdecl_e.guard,
                        (GuardedCase(bdecl_e.guard, e_off, ()),),
                        kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                        input_ids=(e_mem, eq_storage_id),  # type: ignore[arg-type]
                    )
                    eq_members.append(
                        StorageMember(
                            entity=e_mem,
                            guard=bdecl_e.guard,
                            type=bdecl_e.type,
                            shape=bdecl_e.shape,
                            byte_size=sz_gv_e,
                            byte_offset=off_gv,
                            alignment=al_gv_e,
                            alias_anchor=NoAliasAnchor() if e_mem == anchor_eid else anchor_eid,
                        )
                    )
                    eq_e_opts = builder.file_compile_options(e_mem.scope.file_id)
                    esz_e = _elem_byte_size_from_decl(bdecl_e, layouts_by_tid, eq_e_opts.int_width, eq_e_opts.real_width) or e_size
                    eq_inits.extend(
                        _adjusted_entity_data_actions(builder, arena, e_mem, bdecl_e, e_off, esz_e)
                    )
                    handled_entities.add(e_mem)

                if not eq_members:
                    continue
                eq_lt = (
                    StorageLifetime.MODULE
                    if is_mod_eq
                    else StorageLifetime.SAVED
                    if any_saved
                    else StorageLifetime.AUTOMATIC
                )
                builder.add_storage(
                    StoragePlan(
                        storage_id=eq_storage_id,
                        owner=scope_id,
                        guard=eq_guard,
                        members=tuple(eq_members),
                        lifetime=eq_lt,
                        byte_size=make_guarded_value(
                            arena,
                            eq_guard,
                            (GuardedCase(eq_guard, StaticByteExtent(total_size), ()),),
                            kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                            input_ids=(eq_storage_id,),  # type: ignore[arg-type]
                        ),
                        alignment=make_guarded_value(
                            arena,
                            eq_guard,
                            (GuardedCase(eq_guard, max_align, ()),),
                            kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                            input_ids=(eq_storage_id,),  # type: ignore[arg-type]
                        ),
                        initialization=tuple(eq_inits),
                    )
                )

            # Storage-associated FUNCTION/ENTRY result variables
            unit = units_by_scope.get(scope_id)
            if unit is not None and unit.unit_kind == "Function" and unit.entries:
                res_eids: list[EntityID] = []
                seen_res: set[EntityID] = set()
                for rname in (unit.result_name, *(e.result_name for e in unit.entries)):
                    reid = scope_var_entities.get((scope_id, rname))
                    if reid is not None and reid in ent_layout_info and reid not in handled_entities and reid not in seen_res:
                        seen_res.add(reid)
                        res_eids.append(reid)
                if len(res_eids) >= 1:
                    primary_res = res_eids[0]
                    res_storage_id = StorageID(scope_id, StorageKind.ENTRY_SHARED, primary_res.declaration_node)
                    res_guard = ent_layout_info[primary_res][0].guard
                    res_members: list[StorageMember] = []
                    res_total = 0
                    res_align = 1
                    for reid in res_eids:
                        bdecl_r, sz_gv_r, al_gv_r = ent_layout_info[reid]
                        for sz_c in sz_gv_r.cases:
                            if isinstance(sz_c.value, StaticByteExtent):
                                res_total = max(res_total, int(sz_c.value.byte_count))
                        for al_c in al_gv_r.cases:
                            res_align = max(res_align, int(al_c.value))
                        off_gv = make_guarded_value(
                            arena,
                            bdecl_r.guard,
                            (GuardedCase(bdecl_r.guard, 0, ()),),
                            kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                            input_ids=(reid, res_storage_id),  # type: ignore[arg-type]
                        )
                        res_members.append(
                            StorageMember(
                                entity=reid,
                                guard=bdecl_r.guard,
                                type=bdecl_r.type,
                                shape=bdecl_r.shape,
                                byte_size=sz_gv_r,
                                byte_offset=off_gv,
                                alignment=al_gv_r,
                                alias_anchor=NoAliasAnchor() if reid == primary_res else primary_res,
                            )
                        )
                        handled_entities.add(reid)
                    builder.add_storage(
                        StoragePlan(
                            storage_id=res_storage_id,
                            owner=scope_id,
                            guard=res_guard,
                            members=tuple(res_members),
                            lifetime=StorageLifetime.AUTOMATIC,
                            byte_size=make_guarded_value(
                                arena,
                                res_guard,
                                (GuardedCase(res_guard, StaticByteExtent(res_total), ()),),
                                kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                                input_ids=(res_storage_id,),  # type: ignore[arg-type]
                            ),
                            alignment=make_guarded_value(
                                arena,
                                res_guard,
                                (GuardedCase(res_guard, res_align, ()),),
                                kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                                input_ids=(res_storage_id,),  # type: ignore[arg-type]
                            ),
                            initialization=(),
                        )
                    )

            for cprec in builder.cray_pointers_for_scope(scope_id):
                ptee_eid = scope_var_entities.get((scope_id, cprec.pointee_name))
                ptr_eid = scope_var_entities.get((scope_id, cprec.pointer_name))
                if ptr_eid is None:
                    continue
                if ptee_eid is None:
                    proc_ptee = scope_proc_entities.get((scope_id, cprec.pointee_name))
                    if proc_ptee is not None and proc_ptee not in handled_entities:
                        pdecls = builder.bound_declarations(proc_ptee)
                        if pdecls and any(
                            isinstance(sc.value, StorageID) and sc.value.kind is StorageKind.CRAY_POINTEE
                            for sc in pdecls[0].storage.cases
                        ):
                            bdecl_p = pdecls[0]
                            cp_storage_id = StorageID(scope_id, StorageKind.CRAY_POINTEE, proc_ptee.declaration_node)
                            sz_gv_p = make_guarded_value(
                                arena,
                                bdecl_p.guard,
                                (GuardedCase(bdecl_p.guard, StaticByteExtent(0), ()),),
                                kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                                input_ids=(proc_ptee, cp_storage_id),  # type: ignore[arg-type]
                            )
                            al_gv_p = make_guarded_value(
                                arena,
                                bdecl_p.guard,
                                (GuardedCase(bdecl_p.guard, 1, ()),),
                                kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                                input_ids=(proc_ptee, cp_storage_id),  # type: ignore[arg-type]
                            )
                            off_gv_p = make_guarded_value(
                                arena,
                                bdecl_p.guard,
                                (GuardedCase(bdecl_p.guard, 0, ()),),
                                kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                                input_ids=(proc_ptee, cp_storage_id),  # type: ignore[arg-type]
                            )
                            cp_member = StorageMember(
                                entity=proc_ptee,
                                guard=bdecl_p.guard,
                                type=bdecl_p.type,
                                shape=bdecl_p.shape,
                                byte_size=sz_gv_p,
                                byte_offset=off_gv_p,
                                alignment=al_gv_p,
                                alias_anchor=ptr_eid,
                            )
                            builder.add_storage(
                                StoragePlan(
                                    storage_id=cp_storage_id,
                                    owner=scope_id,
                                    guard=bdecl_p.guard,
                                    members=(cp_member,),
                                    lifetime=StorageLifetime.AUTOMATIC,
                                    byte_size=sz_gv_p,
                                    alignment=al_gv_p,
                                    initialization=(),
                                )
                            )
                            handled_entities.add(proc_ptee)
                    continue
                if ptee_eid not in ent_layout_info or ptee_eid in handled_entities:
                    continue
                bdecl_cp, sz_gv_cp, al_gv_cp = ent_layout_info[ptee_eid]
                cp_storage_id = StorageID(scope_id, StorageKind.CRAY_POINTEE, ptee_eid.declaration_node)
                off_gv_p = make_guarded_value(
                    arena,
                    bdecl_cp.guard,
                    (GuardedCase(bdecl_cp.guard, 0, ()),),
                    kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                    input_ids=(ptee_eid, cp_storage_id),  # type: ignore[arg-type]
                )
                cp_member = StorageMember(
                    entity=ptee_eid,
                    guard=bdecl_cp.guard,
                    type=bdecl_cp.type,
                    shape=bdecl_cp.shape,
                    byte_size=sz_gv_cp,
                    byte_offset=off_gv_p,
                    alignment=al_gv_cp,
                    alias_anchor=ptr_eid,
                )
                builder.add_storage(
                    StoragePlan(
                        storage_id=cp_storage_id,
                        owner=scope_id,
                        guard=bdecl_cp.guard,
                        members=(cp_member,),
                        lifetime=StorageLifetime.AUTOMATIC,
                        byte_size=sz_gv_cp,
                        alignment=al_gv_cp,
                        initialization=(),
                    )
                )
                handled_entities.add(ptee_eid)

        for eid, (bdecl, size_gv, align_gv) in ent_layout_info.items():
            if eid in handled_entities:
                continue
            is_mod_storage = eid.scope.kind in (ScopeKind.MODULE, ScopeKind.SUBMODULE)
            offset_gv = make_guarded_value(
                arena,
                bdecl.guard,
                (GuardedCase(bdecl.guard, 0, ()),),
                kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                input_ids=(eid,),
            )
            unit = units_by_scope.get(bdecl.owner)
            is_entry_saved = (
                unit is not None
                and bool(unit.entries)
                and any(c.value.save for c in bdecl.role.cases)
            )
            storage_id = StorageID(
                owner=bdecl.owner,
                kind=(
                    StorageKind.MODULE
                    if is_mod_storage
                    else StorageKind.ENTRY_SHARED
                    if is_entry_saved
                    else StorageKind.LOCAL
                ),
                declaration_node=eid.declaration_node,
            )
            member = StorageMember(
                entity=eid,
                guard=bdecl.guard,
                type=bdecl.type,
                shape=bdecl.shape,
                byte_size=size_gv,
                byte_offset=offset_gv,
                alignment=align_gv,
                alias_anchor=NoAliasAnchor(),
            )
            lifetime_cases: list[GuardedCase[StorageLifetime]] = []
            if is_mod_storage:
                lifetime_cases.append(GuardedCase(bdecl.guard, StorageLifetime.MODULE, ()))
            else:
                for rc in bdecl.role.cases:
                    lt = StorageLifetime.SAVED if rc.value.save else StorageLifetime.AUTOMATIC
                    lifetime_cases.append(GuardedCase(rc.guard, lt, rc.provenance))
            guarded_lt = make_guarded_value(
                arena,
                bdecl.guard,
                tuple(lifetime_cases),
                kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                input_ids=(eid, storage_id),  # type: ignore[arg-type]
            )
            summary_lt = (
                StorageLifetime.MODULE
                if is_mod_storage
                else StorageLifetime.SAVED
                if any(c.value is StorageLifetime.SAVED for c in lifetime_cases)
                else StorageLifetime.AUTOMATIC
            )
            builder.add_storage(
                StoragePlan(
                    storage_id=storage_id,
                    owner=bdecl.owner,
                    guard=bdecl.guard,
                    members=(member,),
                    lifetime=summary_lt,
                    byte_size=size_gv,
                    alignment=align_gv,
                    initialization=builder.solved_data_actions(eid),
                    guarded_lifetime=guarded_lt,
                    save_evidence=builder.save_evidence(eid),
                )
            )

        if dc.has_errors:
            return PassResult.failure(dc, partial_output=input_data)

        ctx.storage_lifecycle_ready = builder.issue_stage_token(
            "storage-lifecycle-plan", self.name, ("layouts", "storage")
        )
        return PassResult.success(input_data, diagnostics=dc)
