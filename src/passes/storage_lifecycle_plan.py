"""WP2.6 Pass 3: publish scalar TypeLayout, StoragePlan, and LifecyclePlan records."""

from __future__ import annotations

from collections.abc import Callable
from src.hir.guards import GuardArena, Proof
from src.hir.semantic_builder import (
    CollectedDerivedTypeRecord,
    SemanticBuilder,
    StageToken,
    make_guarded_value,
)
from src.hir.semantic_plans import (
    ByteExtent,
    DescriptorByteExtent,
    DynamicByteExtent,
    NoAliasAnchor,
    NoBoundExpression,
    NoShape,
    ShapeForm,
    ShapeSpec,
    ShapeState,
    StaticByteExtent,
    StorageLifetime,
    StorageMember,
    StoragePlan,
    TypeComponent,
    TypeLayout,
)
from src.hir.semantic_values import (
    AssumedCharacterLength,
    AssumedTypeExpr,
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
    OriginID,
    Role,
    ScopeKind,
    SpecificationCharacterLength,
    StorageID,
    StorageKind,
    TypeExpr,
    TypeID,
    UnlimitedPolymorphicTypeExpr,
)
from src.passes.infrastructure import (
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
        return (24 + 24 * rank, 8)
    if (
        isinstance(texpr, IntrinsicTypeExpr)
        and texpr.category is IntrinsicCategory.CHARACTER
        and isinstance(texpr.character_length, DeferredCharacterLength)
    ):
        return (24, 8)
    if (
        role.polymorphic
        or isinstance(texpr, UnlimitedPolymorphicTypeExpr)
        or (isinstance(texpr, DerivedTypeExpr) and texpr.polymorphic)
    ):
        return (24, 8)
    return (8, 8)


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


class StorageLifecyclePlanPass(Pass):
    """Emit TypeLayout and local StoragePlan records for solved entities."""

    name = "storage-lifecycle-plan"
    description = "Compute scalar and array storage layouts and lifecycle plans"
    input_type = dict
    output_type = dict
    requires = {"semantic_builder", "planned_program"}
    produces = {"storage_lifecycle_ready"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        dc = DiagnosticCollector()
        builder: SemanticBuilder | None = ctx.semantic_builder
        if builder is None:
            dc.error("E060", "storage-lifecycle-plan missing semantic_builder")
            return PassResult.failure(dc, partial_output=input_data)

        arena: GuardArena = builder.guard_arena()
        int_w = int(ctx.int_width)
        real_w = int(ctx.real_width)

        layouts_by_tid: dict[TypeID, TypeLayout] = {}
        for dt in _topo_sort_derived_types(builder, builder.derived_types(), dc):
            type_id = dt.type_id
            comp_gvs: list[GuardedValue[TypeComponent]] = []
            cells: list[tuple[GuardID, int, int, tuple[OriginID, ...]]] = [
                (dt.guard, 0, 1, (dt.origin,))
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
                        input_ids=(type_id, mem.entity_id),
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
                    resolved = _resolve_decl_size_align_cases(
                        arena,
                        act_g,
                        m_decl.role,
                        m_decl.type,
                        m_decl.shape,
                        layouts_by_tid,
                        int_w,
                        real_w,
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
                dt.guard,
                size_cases,
                kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                input_ids=(dt.entity_id, type_id),
            )
            dt_align_gv = make_guarded_value(
                arena,
                dt.guard,
                align_cases,
                kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                input_ids=(dt.entity_id, type_id),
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
                    input_ids=(type_id, anc_dt.type_id),
                )
                for anc_g, anc_dt in builder.derived_type_ancestors(type_id, dt.guard)
            )
            binding_gvs: list[GuardedValue[EntityID]] = []
            generic_gvs: list[GuardedValue[EntityID]] = []
            for b in dt.bindings:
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
                                    input_ids=(type_id, u_g.proc_entity_id),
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
                                input_ids=(type_id, u_b.proc_entity_id),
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
                            input_ids=(type_id, u_f.proc_entity_id),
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
            )
            layouts_by_tid[type_id] = dt_layout
            builder.add_layout(dt_layout)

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

        for entity in builder.entities():
            eid = entity.entity_id
            if eid.kind in (EntityKind.PROCEDURE, EntityKind.SYNTHETIC, EntityKind.DERIVED_TYPE):
                continue
            decls = entity.declarations
            if not decls:
                continue
            bdecl = decls[0]
            if any(c.value.parameter or c.value.component for c in bdecl.role.cases):
                continue

            type_id = TypeID(defining_entity=eid, declaration_node=eid.declaration_node)
            is_mod_storage = eid.scope.kind in (ScopeKind.MODULE, ScopeKind.SUBMODULE)
            scope_kind = eid.scope.kind

            def _role_allows_dynamic(
                r: Role,
                *,
                _is_mod: bool = is_mod_storage,
                _sk: ScopeKind = scope_kind,
            ) -> bool:
                return bool(r.dummy) or (
                    not _is_mod
                    and not r.save
                    and _sk in (ScopeKind.PROCEDURE, ScopeKind.BLOCK)
                )

            resolved_ent = _resolve_decl_size_align_cases(
                arena,
                bdecl.guard,
                bdecl.role,
                bdecl.type,
                bdecl.shape,
                layouts_by_tid,
                int_w,
                real_w,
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
                bdecl.guard,
                tuple(ent_size_cases),
                kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                input_ids=(eid, type_id),
            )
            align_gv = make_guarded_value(
                arena,
                bdecl.guard,
                tuple(ent_align_cases),
                kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                input_ids=(eid, type_id),
            )
            for gv_chk in (size_gv, align_gv):
                if (
                    not gv_chk.cases
                    or arena.satisfiable(gv_chk.missing) is not Proof.NO
                    or arena.satisfiable(gv_chk.conflict) is not Proof.NO
                ):
                    dc.error(
                        "E_STORAGE_LAYOUT",
                        f"entity {eid} has incomplete or conflicting storage layout",
                    )
            offset_gv = make_guarded_value(
                arena,
                bdecl.guard,
                (GuardedCase(bdecl.guard, 0, ()),),
                kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                input_ids=(eid, type_id),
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
            storage_id = StorageID(
                owner=bdecl.owner,
                kind=StorageKind.MODULE if is_mod_storage else StorageKind.LOCAL,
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
                input_ids=(eid, storage_id),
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

        builder.freeze_domain("layouts", stage_name="storage-lifecycle-plan", completed_pass=self.name)
        builder.freeze_domain("storage", stage_name="storage-lifecycle-plan", completed_pass=self.name)
        ctx.storage_lifecycle_ready = StageToken(
            "storage-lifecycle-plan", self.name, ("layouts", "storage")
        )
        return PassResult.success(input_data, diagnostics=dc)
