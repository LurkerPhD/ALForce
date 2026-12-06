"""WP2.6 Pass 2: construct AccessPlan and IOPlan records from solved semantic facts."""

from __future__ import annotations

from dataclasses import replace
import re
from typing import Any

from src.abi.target import AbiTarget, DEFAULT_TARGET
from src.intrinsics import FORTRAN_INTRINSIC_TO_C, INTRINSIC_PROCEDURE_SIGNATURES
from src.hir.guards import GuardArena, Proof
from src.hir.semantic_builder import (
    CellKey,
    CollectedInterfaceProcedure,
    CollectedInterfaceRecord,
    SemanticBuilder,
    StageToken,
    WritePlanRecord,
    flatten_io_group_node_ids,
    interface_type_str_to_expr,
    make_guarded_value,
    normalize_derived_type_spelling,
    source_actual_nodes,
    source_actual_variants,
    source_array_subscripts,
    source_field,
    source_scalar_bool,
    source_scalar_int,
    source_scalar_str,
    source_single_field,
    source_substring_parts,
    unwrap_percent_val_node,
)
from src.hir.semantic_values import (
    ConfigDomainStatus,
    CoverageClaim,
    CoverageEvidence,
    CoverageEvidenceKind,
    CoverageState,
    DeferredCharacterLength,
    DerivedTypeExpr,
    IntrinsicCategory,
    IntrinsicTypeExpr,
    EntityID,
    ScopeID,
    EntityKind,
    AssumedCharacterLength,
    ExplicitCharacterLength,
    SpecificationCharacterLength,
    GuardedValue,
    GuardID,
    GuardedCase,
    IntentMode,
    IntegerLiteral,
    NodeID,
    NoPlan,
    OperationID,
    OperationKind,
    OriginID,
    PlanFamily,
    PlanID,
    TypeExpr,
    TypeID,
    UnlimitedPolymorphicTypeExpr,
)
from src.hir.semantic_plans import (
    AccessKind,
    AccessPlan,
    AbsentActual,
    ActualBinding,
    AdaptationKind,
    AlternateReturnContinuation,
    ArgumentPlan,
    BoundProcedureTarget,
    CallPlan,
    CallVariant,
    ConversionKind,
    DispatchKind,
    DtioItemPlan,
    ExternalContract,
    FallbackSlotBudget,
    FormalSlot,
    HiddenSlot,
    HiddenSlotKind,
    IntrinsicActual,
    IntrinsicCallPlan,
    IntrinsicCallVariant,
    LinkageKind,
    NoDataConstValue,
    NoDtioProcedure,
    NoDummyEntity,
    NoHiddenSource,
    NoIOEntity,
    NoKnownProcedure,
    NoOptionalSource,
    NoPassedObject,
    NoProcedureActual,
    NoResult,
    NoShape,
    NoTypeExpr,
    NormalContinuation,
    PassingKind,
    PresenceRule,
    ProcedureActualInfo,
    ProcedureActualKind,
    ProcedurePlan,
    ResultKind,
    ResultProtocol,
    ProcedureResult,
    ShapeForm,
    DimensionPlan,
    ExpressionFormat,
    IOControl,
    IOControlKind,
    IODirection,
    IOItem,
    IOLiteralControl,
    IOPlan,
    LabelFormat,
    ListDirectedFormat,
    LiteralFormat,
    ShapeSpec,
    ShapeState,
    StatementFunctionPlan,
    StatementFunctionTarget,
    TemporaryLifetime,
)
from src.hir.source_model import (
    ActualKeywordToken,
    NoSourceValue,
    PercentValueActual,
    SourceActual,
    SourceChild,
    SourceChoice,
    SourceFieldValueChoice,
    SourceForm,
    SourceLiteralKindSyntax,
    SourceMappingValue,
    SourceNameSyntax,
    SourceNode,
    SourceNodeKind,
    SourceScalarValue,
    SourceSequenceValue,
    SourceSyntaxClass,
    SourceTokenSlice,
    SourceUnitBodyPhase,
    SourceUnitBodySyntax,
    iter_source_nested_stmt_ids,
)
from src.passes.infrastructure import (
    DiagnosticCollector,
    Pass,
    PassContext,
    PassResult,
)
from src.hir.bound_program import BoundDeclaration
from src.passes.scope_collect import iter_unit_body_nodes


def _resolve_iface_result_char_len(
    iface_proc: CollectedInterfaceProcedure | None,
    builder: SemanticBuilder,
    guard: GuardID,
) -> tuple[int, str]:
    """Resolve an explicit interface procedure's effective (char_len, char_len_expr)."""
    if iface_proc is None:
        return 0, ""
    rlen = iface_proc.return_length
    rlen_expr = iface_proc.result_char_len_expr
    if rlen == 0 and rlen_expr and rlen_expr.isidentifier():
        res_l = builder.resolve_name_in_scope(iface_proc.scope_id, rlen_expr.lower(), guard)
        for rc in res_l.cases:
            pv = builder.param_value(rc.entity_id)
            if pv is None:
                continue
            for pc in pv.cases:
                if (
                    builder.guard_arena().satisfiable(builder.guard_arena().and_(guard, pc.guard)) is not Proof.NO
                    and isinstance(pc.value, int)
                    and not isinstance(pc.value, bool)
                ):
                    return pc.value, ""
    return rlen, rlen_expr


def _result_protocol_case(
    arena: GuardArena,
    decl: BoundDeclaration,
    eid: EntityID,
    g: GuardID,
    origin: OriginID,
    *,
    allow_internal_value: bool = False,
) -> tuple[GuardedCase[ProcedureResult], HiddenSlot | None]:
    """Build one guarded ``ProcedureResult`` case and optional hidden slot for *decl*."""
    typ_match = next(
        (tc.value for tc in decl.type.cases if arena.satisfiable(arena.and_(g, tc.guard)) is not Proof.NO),
        None,
    )
    shape_match = next(
        (sc.value for sc in decl.shape.cases if arena.satisfiable(arena.and_(g, sc.guard)) is not Proof.NO),
        None,
    )
    is_array_res = any(
        isinstance(sc.value, ShapeSpec)
        for sc in decl.shape.cases
        if arena.satisfiable(arena.and_(g, sc.guard)) is not Proof.NO
    )
    res_is_alloc = any(
        rc.value.allocatable
        for rc in decl.role.cases
        if arena.satisfiable(arena.and_(g, rc.guard)) is not Proof.NO
    )
    res_is_ptr = any(
        rc.value.pointer
        for rc in decl.role.cases
        if arena.satisfiable(arena.and_(g, rc.guard)) is not Proof.NO
    )
    res_is_poly = any(
        rc.value.polymorphic
        for rc in decl.role.cases
        if arena.satisfiable(arena.and_(g, rc.guard)) is not Proof.NO
    )
    res_is_dyn = res_is_alloc or res_is_ptr or res_is_poly
    use_internal_value = False
    if allow_internal_value and not res_is_dyn:
        if is_array_res:
            use_internal_value = (
                isinstance(shape_match, ShapeSpec)
                and any(
                    fc.value is ShapeForm.EXPLICIT_SHAPE
                    for fc in shape_match.form.cases
                    if arena.satisfiable(arena.and_(g, fc.guard)) is not Proof.NO
                )
                and not (
                    isinstance(typ_match, IntrinsicTypeExpr)
                    and typ_match.category is IntrinsicCategory.CHARACTER
                    and isinstance(typ_match.character_length, (AssumedCharacterLength, SpecificationCharacterLength))
                )
            )
        elif isinstance(typ_match, IntrinsicTypeExpr) and typ_match.category is IntrinsicCategory.CHARACTER:
            use_internal_value = not isinstance(typ_match.character_length, AssumedCharacterLength)
    kind = (
        ResultKind.VALUE if (res_is_dyn or use_internal_value)
        else ResultKind.ARRAY_BUFFER if is_array_res
        else ResultKind.CHARACTER_BUFFER if isinstance(typ_match, IntrinsicTypeExpr)
        and typ_match.category is IntrinsicCategory.CHARACTER
        else ResultKind.VALUE
    )
    hidden: tuple[HiddenSlot, ...] = ()
    hidden_slot: HiddenSlot | None = None
    if kind is not ResultKind.VALUE:
        slot_kind = (
            HiddenSlotKind.ARRAY_RESULT
            if kind is ResultKind.ARRAY_BUFFER
            else HiddenSlotKind.CHARACTER_LENGTH
        )
        hidden_slot = HiddenSlot(slot_kind, 0, decl.type, NoHiddenSource())
        hidden = (hidden_slot,)
    return (
        GuardedCase(
            g,
            ResultProtocol(kind, eid, decl.type, hidden, is_allocatable=res_is_alloc, is_pointer=res_is_ptr),
            (origin,),
        ),
        hidden_slot,
    )


class OperationPlanPass(Pass):
    """Build AccessPlan and IOPlan records prior to storage/name planning."""

    name = "operation-plan"
    description = "Build AccessPlan and IOPlan records from solved BoundReferences"
    input_type = dict
    output_type = dict
    requires = {"semantic_builder", "solved_program", "abi_target"}
    produces = {
        "operation_plan_index",
        "call_plan_store",
        "write_plan_index",
        "planned_program",
    }

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        dc = DiagnosticCollector()
        builder: SemanticBuilder | None = ctx.semantic_builder
        if builder is None:
            dc.error("E060", "operation-plan missing semantic_builder")
            return PassResult.failure(dc, partial_output=input_data)

        arena: GuardArena = builder.guard_arena()
        true_guard = arena.true()
        false_guard = arena.false()
        decls_by_key = builder.scope_decls_by_key()
        op_index: dict[PlanID, AccessPlan | CallPlan | IntrinsicCallPlan | IOPlan] = {}
        write_index: dict[PlanID, WritePlanRecord] = {}
        abi: AbiTarget = ctx.abi_target or DEFAULT_TARGET
        expr_type_map = dict(builder.expr_guarded_types())
        expr_shape_map = dict(builder.expr_guarded_shapes())
        expr_const_map = dict(builder.expr_guarded_constants())
        b_decls_cache: dict[EntityID, tuple[Any, ...]] = {}
        true_entity_info_cache: dict[EntityID, tuple[list[ShapeSpec], bool, bool]] = {}

        def _get_b_decls(eid: EntityID) -> tuple[Any, ...]:
            cached = b_decls_cache.get(eid)
            if cached is None:
                cached = builder.bound_declarations(eid)
                b_decls_cache[eid] = cached
            return cached

        def _expr_rank_for(nid: NodeID, g: GuardID) -> int:
            sgv = expr_shape_map.get(nid)
            if sgv is None:
                return 0
            for sc in sgv.cases:
                if (g == true_guard and sc.guard == true_guard) or arena.satisfiable(arena.and_(g, sc.guard)) is not Proof.NO:
                    if isinstance(sc.value, ShapeSpec):
                        for rc in sc.value.rank.cases:
                            if (g == true_guard and rc.guard == true_guard) or arena.satisfiable(arena.and_(g, rc.guard)) is not Proof.NO:
                                return rc.value
                    return 0
            return 0

        references = dict(builder.references())
        for ref in builder.ref_records():
            bref = references.get(ref.reference_id)
            if bref is None or not bref.targets.cases:
                continue
            op_id = OperationID(ref.node_id, OperationKind.EXPRESSION, 0)
            plan_id = PlanID(op_id, PlanFamily.ACCESS)
            eid_gv = make_guarded_value(
                arena,
                ref.guard,
                bref.targets.cases,
                kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                input_ids=(ref.reference_id, plan_id),
            )
            ref_node = builder.source_node(ref.node_id)
            st = ref_node.node_id.structural_path
            ref_tag = str(st[1]) if len(st) > 1 else ""
            kind_cases: list[GuardedCase[AccessKind]] = []
            comp_path_cases: list[GuardedCase[tuple[EntityID, ...]]] = []
            dims_cases: list[GuardedCase[tuple[DimensionPlan, ...]]] = []
            rank_cases: list[GuardedCase[int]] = []
            desc_cases: list[GuardedCase[bool]] = []
            writ_cases: list[GuardedCase[bool]] = []

            for tcase in bref.targets.cases:
                if ref.guard == true_guard and tcase.guard == true_guard:
                    tguard = true_guard
                else:
                    tguard = arena.and_(ref.guard, tcase.guard)
                    if arena.satisfiable(tguard) is Proof.NO:
                        continue
                eid = tcase.value
                b_decls = _get_b_decls(eid)
                ref_rank = _expr_rank_for(ref.node_id, tguard)
                if tguard == true_guard:
                    einfo = true_entity_info_cache.get(eid)
                    if einfo is None:
                        s_specs = [
                            c.value
                            for decl in b_decls
                            for c in decl.shape.cases
                            if isinstance(c.value, ShapeSpec)
                            and (c.guard == true_guard or arena.satisfiable(c.guard) is not Proof.NO)
                        ]
                        d_flag = any(
                            any(form.value in (ShapeForm.ASSUMED_SHAPE, ShapeForm.ASSUMED_RANK) for form in shape.form.cases)
                            for shape in s_specs
                        )
                        p_flag = any(
                            role.value.parameter
                            for decl in b_decls
                            for role in decl.role.cases
                            if role.guard == true_guard or arena.satisfiable(role.guard) is not Proof.NO
                        )
                        einfo = (s_specs, d_flag, p_flag)
                        true_entity_info_cache[eid] = einfo
                    shape_specs, is_desc, is_param = einfo
                    writable_flag = ref.is_write and not is_param
                else:
                    shape_specs = [
                        c.value
                        for decl in b_decls
                        for c in decl.shape.cases
                        if isinstance(c.value, ShapeSpec)
                        and arena.satisfiable(arena.and_(tguard, c.guard)) is not Proof.NO
                    ]
                    is_desc = any(
                        any(form.value in (ShapeForm.ASSUMED_SHAPE, ShapeForm.ASSUMED_RANK) for form in shape.form.cases)
                        for shape in shape_specs
                    )
                    writable_flag = ref.is_write and not any(
                        role.value.parameter
                        for decl in b_decls
                        for role in decl.role.cases
                        if arena.satisfiable(arena.and_(tguard, role.guard)) is not Proof.NO
                    )
                dims: tuple[DimensionPlan, ...] = ()
                comp_path: tuple[EntityID, ...] = ()
                if ref_tag in ("MemberAccess", "MemberArrayRef"):
                    op_kind = AccessKind.MEMBER
                    chain: list[tuple[SourceNode, str]] = []
                    cur_n: SourceNode | None = ref_node
                    while cur_n is not None:
                        cur_st = cur_n.node_id.structural_path
                        cur_tag = str(cur_st[1]) if len(cur_st) > 1 else ""
                        if cur_tag not in ("MemberAccess", "MemberArrayRef"):
                            break
                        chain.append((cur_n, source_scalar_str(cur_n, "member").strip().lower()))
                        tgt_f = source_single_field(cur_n, "target")
                        cur_n = (
                            builder.source_node(tgt_f.node_id)
                            if isinstance(tgt_f, SourceChild) and builder.has_source_node(tgt_f.node_id)
                            else None
                        )
                    chain.reverse()
                    cur_t: TypeExpr | None = next(
                        (
                            tc.value
                            for decl in b_decls
                            for tc in decl.type.cases
                            if arena.satisfiable(arena.and_(tguard, tc.guard)) is not Proof.NO
                        ),
                        None,
                    )
                    resolved_comps: list[EntityID] = []
                    for _mn, mname in chain:
                        if not isinstance(cur_t, DerivedTypeExpr):
                            break
                        dt_rec = builder.derived_type_for_id(cur_t.type_id)
                        if dt_rec is None:
                            break
                        matched_m = next((m for m in dt_rec.members if m.name == mname), None)
                        if matched_m is None:
                            break
                        resolved_comps.append(matched_m.entity_id)
                        m_decls = builder.bound_declarations(matched_m.entity_id)
                        cur_t = next(
                            (
                                tc.value
                                for md in m_decls
                                for tc in md.type.cases
                                if arena.satisfiable(arena.and_(tguard, tc.guard)) is not Proof.NO
                            ),
                            None,
                        )
                    comp_path = tuple(resolved_comps)
                elif ref_tag == "SubstringRef":
                    op_kind = AccessKind.SUBSTRING
                elif ref_tag in ("ArrayRef", "FunctionCall"):
                    if shape_specs:
                        op_kind = AccessKind.SECTION if ref_rank > 0 else AccessKind.ARRAY
                        dims = shape_specs[0].dimensions if ref_tag == "Identifier" or ref_rank == 0 else ()
                    elif source_substring_parts(ref_node) is not None:
                        op_kind = AccessKind.SUBSTRING
                    else:
                        op_kind = AccessKind.SCALAR
                elif shape_specs:
                    op_kind = AccessKind.ARRAY
                    dims = shape_specs[0].dimensions
                else:
                    op_kind = AccessKind.SCALAR
                kind_cases.append(GuardedCase(tguard, op_kind, (ref.origin,)))
                comp_path_cases.append(GuardedCase(tguard, comp_path, (ref.origin,)))
                dims_cases.append(GuardedCase(tguard, dims, (ref.origin,)))
                rank_cases.append(GuardedCase(tguard, ref_rank, (ref.origin,)))
                desc_cases.append(GuardedCase(tguard, is_desc, (ref.origin,)))
                writ_cases.append(GuardedCase(tguard, writable_flag, (ref.origin,)))

            if not kind_cases:
                continue
            if len(kind_cases) == 1 and kind_cases[0].guard == ref.guard:
                plan_ev = (
                    CoverageEvidence(
                        kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                        claim=CoverageClaim.DOMAIN_COVERED_BY_CASES,
                        domain=ref.guard,
                        covered_domain=ref.guard,
                        input_ids=(plan_id,),
                        result=CoverageState.RESOLVED,
                    ),
                )
                plan = AccessPlan(
                    plan_id=plan_id,
                    entity=eid_gv,
                    guard=ref.guard,
                    kind=GuardedValue(ref.guard, (kind_cases[0],), false_guard, false_guard, false_guard, plan_ev),
                    component_path=GuardedValue(ref.guard, (comp_path_cases[0],), false_guard, false_guard, false_guard, plan_ev),
                    rank=GuardedValue(ref.guard, (rank_cases[0],), false_guard, false_guard, false_guard, plan_ev),
                    dimensions=GuardedValue(ref.guard, (dims_cases[0],), false_guard, false_guard, false_guard, plan_ev),
                    descriptor=GuardedValue(ref.guard, (desc_cases[0],), false_guard, false_guard, false_guard, plan_ev),
                    writable=GuardedValue(ref.guard, (writ_cases[0],), false_guard, false_guard, false_guard, plan_ev),
                    aliases=(),
                )
            else:
                plan = AccessPlan(
                    plan_id=plan_id,
                    entity=eid_gv,
                    guard=ref.guard,
                    kind=make_guarded_value(
                        arena, ref.guard, tuple(kind_cases),
                        kind=CoverageEvidenceKind.PLAN_CONSTRUCTION, input_ids=(plan_id,),
                    ),
                    component_path=make_guarded_value(
                        arena, ref.guard, tuple(comp_path_cases),
                        kind=CoverageEvidenceKind.PLAN_CONSTRUCTION, input_ids=(plan_id,),
                    ),
                    rank=make_guarded_value(
                        arena, ref.guard, tuple(rank_cases),
                        kind=CoverageEvidenceKind.PLAN_CONSTRUCTION, input_ids=(plan_id,),
                    ),
                    dimensions=make_guarded_value(
                        arena, ref.guard, tuple(dims_cases),
                        kind=CoverageEvidenceKind.PLAN_CONSTRUCTION, input_ids=(plan_id,),
                    ),
                    descriptor=make_guarded_value(
                        arena, ref.guard, tuple(desc_cases),
                        kind=CoverageEvidenceKind.PLAN_CONSTRUCTION, input_ids=(plan_id,),
                    ),
                    writable=make_guarded_value(
                        arena, ref.guard, tuple(writ_cases),
                        kind=CoverageEvidenceKind.PLAN_CONSTRUCTION, input_ids=(plan_id,),
                    ),
                    aliases=(),
                )
            builder.add_operation(plan_id, plan)
            op_index[plan_id] = plan

        internal_proc_eids = {
            u.proc_entity_id
            for u in builder.units()
            if u.is_internal_procedure and u.proc_entity_id is not None
        }
        escaping_internal_eids: set[EntityID] = set()
        if internal_proc_eids:
            for _rid, bref in builder.references():
                for tc in bref.targets.cases:
                    if tc.value in internal_proc_eids:
                        src_r = builder.source_node(bref.reference_id.node_id)
                        sp_r = src_r.node_id.structural_path
                        if len(sp_r) > 1 and str(sp_r[1]) == "Identifier":
                            escaping_internal_eids.add(tc.value)

        for unit in builder.units():
            if unit.unit_kind not in ("Subroutine", "Function") or unit.proc_entity_id is None:
                continue
            unit_guard = builder.node_guard(unit.unit_node_id)
            origin = builder.source_node(unit.unit_node_id).origin
            proc_id = PlanID(OperationID(unit.unit_node_id, OperationKind.PROCEDURE, 0),
                             PlanFamily.PROCEDURE)

            def guarded(domain: GuardID, cases: Any) -> Any:
                return make_guarded_value(arena, domain, tuple(cases),
                                          kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                                          input_ids=(proc_id,))

            formal_slots = []
            presence_slots = []
            char_slots = []
            for position, name in enumerate(unit.dummy_names):
                arms = decls_by_key.get((unit.unit_scope, name), ())
                if not arms:
                    continue
                eid = arms[0].entity_id
                decls = builder.bound_declarations(eid)
                if not decls:
                    continue
                decl = decls[0]
                slot_cases = []
                optional_cases = []
                char_cases = []
                for role_case in decl.role.cases:
                    for shape_case in decl.shape.cases:
                        active = arena.and_(role_case.guard, shape_case.guard, unit_guard)
                        if arena.satisfiable(active) is Proof.NO:
                            continue
                        role = role_case.value
                        descriptor = (
                            role.allocatable
                            or role.pointer
                            or role.polymorphic
                            or any(
                                isinstance(tc.value, UnlimitedPolymorphicTypeExpr)
                                or (isinstance(tc.value, DerivedTypeExpr) and tc.value.polymorphic)
                                for tc in decl.type.cases
                            )
                            or (
                                isinstance(shape_case.value, ShapeSpec)
                                and any(
                                    form.value in (ShapeForm.ASSUMED_SHAPE, ShapeForm.DEFERRED_SHAPE, ShapeForm.ASSUMED_RANK)
                                    for form in shape_case.value.form.cases
                                )
                            )
                        )
                        passing = (PassingKind.BY_VALUE if role.value else
                                   PassingKind.DESCRIPTOR if descriptor else PassingKind.BY_REFERENCE)
                        slot = FormalSlot(eid, position, passing, role.intent, role.optional,
                                          role.value, PresenceRule.OPTIONAL_PRESENCE if role.optional
                                          else PresenceRule.REQUIRED, decl.type, ())
                        slot_cases.append(GuardedCase(active, slot, (origin,)))
                        if role.optional and role.value:
                            optional_cases.append(GuardedCase(active, HiddenSlot(
                                HiddenSlotKind.OPTIONAL_PRESENCE, position, decl.type,
                                unit.dummy_node_ids[position]), (origin,)))
                        if not unit.is_bind_c:
                            for type_case in decl.type.cases:
                                g = arena.and_(active, type_case.guard)
                                if (arena.satisfiable(g) is not Proof.NO
                                        and isinstance(type_case.value, IntrinsicTypeExpr)
                                        and type_case.value.category is IntrinsicCategory.CHARACTER
                                        and not (
                                            (role.allocatable or role.pointer)
                                            and isinstance(type_case.value.character_length, DeferredCharacterLength)
                                        )):
                                    char_cases.append(GuardedCase(g, HiddenSlot(
                                        HiddenSlotKind.CHARACTER_LENGTH, position, decl.type,
                                        unit.dummy_node_ids[position]), (origin,)))
                formal_slots.append(guarded(unit_guard, slot_cases))
                if optional_cases:
                    presence_slots.append(guarded(arena.or_(*(c.guard for c in optional_cases)), optional_cases))
                if char_cases:
                    char_slots.append(guarded(arena.or_(*(c.guard for c in char_cases)), char_cases))

            result_cases: list[GuardedCase[ProcedureResult]] = []
            result_hidden = []
            if unit.unit_kind == "Subroutine":
                result_cases.append(GuardedCase(unit_guard, NoResult(), (origin,)))
            else:
                arms = decls_by_key.get((unit.unit_scope, unit.result_name), ())
                if arms and builder.bound_declarations(arms[0].entity_id):
                    eid = arms[0].entity_id
                    decl = builder.bound_declarations(eid)[0]
                    allow_int_val = (
                        unit.is_internal_procedure
                        and unit.proc_entity_id not in escaping_internal_eids
                        and not unit.entries
                        and len(decl.type.cases) == 1
                        and len(decl.shape.cases) == 1
                    )
                    for type_case in decl.type.cases:
                        for shape_case in decl.shape.cases:
                            g = arena.and_(type_case.guard, shape_case.guard, unit_guard)
                            if arena.satisfiable(g) is Proof.NO:
                                continue
                            rcase, hslot = _result_protocol_case(
                                arena, decl, eid, g, origin, allow_internal_value=allow_int_val
                            )
                            if hslot is not None:
                                result_hidden.append(GuardedCase(g, hslot, (origin,)))
                            result_cases.append(rcase)
            hidden_slots = []
            if result_hidden:
                hidden_slots.append(guarded(arena.or_(*(c.guard for c in result_hidden)), result_hidden))
            hidden_slots.extend(presence_slots)
            hidden_slots.extend(char_slots)
            abi = ctx.abi_target or DEFAULT_TARGET
            if unit.is_bind_c:
                linkage = LinkageKind.BIND_C
                fixed_abi_name = unit.bind_c_name or unit.name.lower()
                mod_name = ""
                is_rec_int = False
            elif unit.is_module_procedure:
                linkage = LinkageKind.FORTRAN_ABI
                fixed_abi_name = abi.module_symbol(unit.enclosing_module_name, unit.name)
                mod_name = unit.enclosing_module_name
                is_rec_int = False
            elif unit.is_internal_procedure:
                linkage = LinkageKind.INTERNAL
                fixed_abi_name = abi.safe_ident(unit.name)
                mod_name = ""
                is_rec_int = (
                    unit.parent_scope is not None
                    and builder.is_recursive_internal_proc(unit.unit_scope, unit.parent_scope)
                )
            else:
                linkage = LinkageKind.FORTRAN_ABI
                fixed_abi_name = abi.mangle(unit.name)
                mod_name = ""
                is_rec_int = False
            entry_entity_gv = tuple(
                guarded(arena.and_(unit_guard, ent.guard), [GuardedCase(arena.and_(unit_guard, ent.guard), ent.proc_entity_id, (origin,))])
                for ent in unit.entries
            )
            proc_plan = ProcedurePlan(proc_id, unit.proc_entity_id, unit.unit_scope, unit_guard, entry_entity_gv,
                                 tuple(formal_slots), tuple(hidden_slots), (), guarded(unit_guard, result_cases),
                                 linkage, fixed_abi_name,
                                 alternate_return_count=unit.alt_return_count,
                                 module_name=mod_name,
                                 is_recursive_internal=is_rec_int,
                                 is_elemental=unit.is_elemental)
            builder.add_procedure_plan(proc_id, proc_plan)
            builder.associate_node_record(unit.unit_node_id, proc_id)

            for e_idx, ent in enumerate(unit.entries):
                ent_guard = arena.and_(unit_guard, ent.guard)
                if arena.satisfiable(ent_guard) is Proof.NO:
                    continue
                ent_proc_id = PlanID(OperationID(ent.node_id, OperationKind.PROCEDURE, e_idx + 1), PlanFamily.PROCEDURE)
                ent_formal_slots = []
                ent_presence_slots = []
                ent_char_slots = []
                for pos, dname in enumerate(ent.dummy_names):
                    earms = decls_by_key.get((unit.unit_scope, dname), ())
                    if not earms:
                        continue
                    eeid = earms[0].entity_id
                    edecls = builder.bound_declarations(eeid)
                    if not edecls:
                        continue
                    edecl = edecls[0]
                    e_slot_cases = []
                    e_opt_cases = []
                    e_char_cases: list[GuardedCase[HiddenSlot]] = []
                    for rc in edecl.role.cases:
                        for sc in edecl.shape.cases:
                            act = arena.and_(rc.guard, sc.guard, ent_guard)
                            if arena.satisfiable(act) is Proof.NO:
                                continue
                            rl = rc.value
                            desc = (isinstance(sc.value, ShapeSpec) and any(
                                fm.value in (ShapeForm.ASSUMED_SHAPE, ShapeForm.ASSUMED_RANK) for fm in sc.value.form.cases))
                            ps = (PassingKind.BY_VALUE if rl.value else
                                  PassingKind.DESCRIPTOR if desc else PassingKind.BY_REFERENCE)
                            eslot = FormalSlot(eeid, pos, ps, rl.intent, rl.optional,
                                               rl.value, PresenceRule.OPTIONAL_PRESENCE if rl.optional
                                               else PresenceRule.REQUIRED, edecl.type, ())
                            e_slot_cases.append(GuardedCase(act, eslot, (origin,)))
                            if rl.optional and rl.value:
                                e_opt_cases.append(GuardedCase(act, HiddenSlot(
                                    HiddenSlotKind.OPTIONAL_PRESENCE, pos, edecl.type,
                                    ent.dummy_node_ids[pos]), (origin,)))
                            if not unit.is_bind_c:
                                for type_case in edecl.type.cases:
                                    cg = arena.and_(act, type_case.guard)
                                    if (arena.satisfiable(cg) is not Proof.NO
                                            and isinstance(type_case.value, IntrinsicTypeExpr)
                                            and type_case.value.category is IntrinsicCategory.CHARACTER):
                                        e_char_cases.append(GuardedCase(cg, HiddenSlot(
                                            HiddenSlotKind.CHARACTER_LENGTH, pos, edecl.type,
                                            ent.dummy_node_ids[pos]), (origin,)))
                    if e_slot_cases:
                        ent_formal_slots.append(guarded(ent_guard, e_slot_cases))
                    if e_opt_cases:
                        ent_presence_slots.append(guarded(arena.or_(*(c.guard for c in e_opt_cases)), e_opt_cases))
                    if e_char_cases:
                        ent_char_slots.append(guarded(arena.or_(*(c.guard for c in e_char_cases)), e_char_cases))
                ent_result_cases: list[GuardedCase[ProcedureResult]] = []
                ent_result_hidden = []
                if unit.unit_kind == "Subroutine":
                    ent_result_cases.append(GuardedCase(ent_guard, NoResult(), (origin,)))
                else:
                    res_key = ent.result_name or unit.result_name
                    rarms = decls_by_key.get((unit.unit_scope, res_key), ()) or decls_by_key.get((unit.unit_scope, unit.result_name), ())
                    if rarms and builder.bound_declarations(rarms[0].entity_id):
                        reid = rarms[0].entity_id
                        rdecl = builder.bound_declarations(reid)[0]
                        for type_case in rdecl.type.cases:
                            for sc in rdecl.shape.cases:
                                rg = arena.and_(type_case.guard, sc.guard, ent_guard)
                                if arena.satisfiable(rg) is Proof.NO:
                                    continue
                                rcase, rhslot = _result_protocol_case(arena, rdecl, reid, rg, origin)
                                if rhslot is not None:
                                    ent_result_hidden.append(GuardedCase(rg, rhslot, (origin,)))
                                ent_result_cases.append(rcase)
                ent_hidden = []
                if ent_result_hidden:
                    ent_hidden.append(guarded(arena.or_(*(c.guard for c in ent_result_hidden)), ent_result_hidden))
                ent_hidden.extend(ent_presence_slots)
                ent_hidden.extend(ent_char_slots)
                ent_fixed_abi = (
                    abi.module_symbol(unit.enclosing_module_name, ent.name)
                    if unit.is_module_procedure
                    else abi.mangle(ent.name)
                )
                ent_plan = ProcedurePlan(
                    ent_proc_id, ent.proc_entity_id, unit.unit_scope, ent_guard, (),
                    tuple(ent_formal_slots), tuple(ent_hidden), (), guarded(ent_guard, ent_result_cases),
                    linkage, ent_fixed_abi,
                    alternate_return_count=ent.alt_return_count,
                    module_name=mod_name,
                    is_recursive_internal=is_rec_int,
                    is_elemental=unit.is_elemental,
                )
                builder.add_procedure_plan(ent_proc_id, ent_plan)
                builder.associate_node_record(ent.node_id, ent_proc_id)

        stmt_func_plans_by_key: dict[tuple[ScopeID, str], StatementFunctionPlan] = {}
        for sf in builder.stmt_funcs():
            result_decls = builder.bound_declarations(sf.entity_id)
            dummy_decls = [builder.bound_declarations(entity) for entity in sf.dummy_entities]
            if not result_decls or any(not decl for decl in dummy_decls):
                dc.error("E_UNBOUND", f"statement function '{sf.name}' has incomplete types")
                continue
            sf_id = PlanID(OperationID(sf.stmt_node_id, OperationKind.PROCEDURE, 0),
                           PlanFamily.PROCEDURE)
            sf_plan = StatementFunctionPlan(
                sf_id, sf.entity_id, sf.scope_id, sf.guard, sf.stmt_node_id, sf.body_node_id,
                sf.dummy_entities, tuple(decls[0].type for decls in dummy_decls),
                result_decls[0].type)
            builder.add_operation(sf_id, sf_plan)
            builder.associate_node_record(sf.stmt_node_id, sf_id)
            stmt_func_plans_by_key[(sf.scope_id, builder.entity_name(sf.entity_id).lower())] = sf_plan

        call_plans: dict[PlanID, CallPlan] = {}
        pending_call_plans: list[tuple[PlanID, CallPlan, NodeID]] = []
        proc_plans_by_eid = {p.procedure: p for p in builder.procedure_plans()}
        defined_abi_names = {
            op.fixed_abi_name for op in proc_plans_by_eid.values() if op.fixed_abi_name
        }

        def _classify_procedure_actual(
            act_nid: NodeID | None, guard: GuardID,
        ) -> ProcedureActualInfo | NoProcedureActual:
            if act_nid is None or not builder.has_source_node(act_nid):
                return NoProcedureActual()
            act_sn = builder.source_node(act_nid)
            act_st = act_sn.node_id.structural_path
            act_tag = str(act_st[1]) if len(act_st) > 1 else ""
            if act_tag != "Identifier":
                return NoProcedureActual()
            act_ref_id = builder.ref_id_for_node(act_nid)
            if act_ref_id is None:
                return NoProcedureActual()
            act_bref = references.get(act_ref_id)
            if act_bref is None or not act_bref.targets.cases:
                return NoProcedureActual()
            act_eid = next(
                (
                    tc.value for tc in act_bref.targets.cases
                    if arena.satisfiable(arena.and_(guard, tc.guard)) is not Proof.NO
                ),
                None,
            )
            if act_eid is None:
                return NoProcedureActual()
            act_decls = builder.bound_declarations(act_eid)
            is_intr_proc = any(
                rc.value.intrinsic and not rc.value.external
                for d in act_decls
                for rc in d.role.cases
                if arena.satisfiable(arena.and_(guard, rc.guard)) is not Proof.NO
            )
            if is_intr_proc:
                intr_upper = builder.entity_name(act_eid).upper()
                if intr_upper in INTRINSIC_PROCEDURE_SIGNATURES:
                    return ProcedureActualInfo(
                        ProcedureActualKind.INTRINSIC_PROCEDURE, act_eid, intr_upper, False,
                    )
            is_proc_ptr = any(
                rc.value.pointer
                for d in act_decls
                for rc in d.role.cases
                if arena.satisfiable(arena.and_(guard, rc.guard)) is not Proof.NO
            )
            if is_proc_ptr:
                return NoProcedureActual()
            is_dummy_proc = any(
                rc.value.dummy and rc.value.external
                for d in act_decls
                for rc in d.role.cases
                if arena.satisfiable(arena.and_(guard, rc.guard)) is not Proof.NO
            )
            if is_dummy_proc:
                return ProcedureActualInfo(
                    ProcedureActualKind.DUMMY_PROCEDURE, act_eid, "", False,
                )
            is_ext_proc = (
                act_eid.kind is EntityKind.PROCEDURE
                or any(
                    rc.value.external
                    for d in act_decls
                    for rc in d.role.cases
                    if arena.satisfiable(arena.and_(guard, rc.guard)) is not Proof.NO
                )
            )
            if not is_ext_proc:
                return NoProcedureActual()
            pplan_act = proc_plans_by_eid.get(act_eid)
            if pplan_act is not None and pplan_act.linkage is LinkageKind.INTERNAL:
                return ProcedureActualInfo(
                    ProcedureActualKind.INTERNAL_PROCEDURE, act_eid, "", False,
                )
            if pplan_act is not None:
                p_sym = pplan_act.fixed_abi_name
            else:
                p_sym = abi.mangle(builder.entity_name(act_eid))
            needs_fwd = p_sym not in defined_abi_names
            return ProcedureActualInfo(
                ProcedureActualKind.EXTERNAL_PROCEDURE, act_eid, p_sym, needs_fwd,
            )

        def source_actuals(node_id: NodeID) -> list[SourceActual]:
            result: list[SourceActual] = []
            stack: list[object] = list(reversed(source_field(builder.source_node(node_id), "actuals")))
            while stack:
                item = stack.pop()
                if isinstance(item, SourceActual):
                    result.append(item)
                elif isinstance(item, SourceSequenceValue):
                    stack.extend(reversed(item.items))
            return result

        def alternate_labels(node_id: NodeID) -> tuple[int, ...]:
            labels: list[int] = []
            stack: list[object] = list(reversed(source_field(builder.source_node(node_id), "alternate_return_labels")))
            while stack:
                item = stack.pop()
                if isinstance(item, SourceScalarValue) and isinstance(item.value, int):
                    labels.append(item.value)
                elif isinstance(item, SourceSequenceValue):
                    stack.extend(reversed(item.items))
            return tuple(labels)

        construct_assoc_names_by_origin: dict[object, set[str]] = {}
        if builder.has_syntax_class(SourceSyntaxClass.SELECTTYPE, SourceSyntaxClass.ASSOCIATECONSTRUCT):
            _seen_assoc_walk: set[NodeID] = set()
            _assoc_stack: list[object] = [SourceChild(node_id=_u.unit_node_id) for _u in builder.units()]
            _skip_leaf_types = (SourceScalarValue, NoSourceValue, SourceNameSyntax, SourceLiteralKindSyntax, SourceTokenSlice)
            while _assoc_stack:
                val = _assoc_stack.pop()
                if isinstance(val, SourceChild):
                    if val.node_id in _seen_assoc_walk or not builder.has_source_node(val.node_id):
                        continue
                    _seen_assoc_walk.add(val.node_id)
                    _sn = builder.source_node(val.node_id)
                    _sp = _sn.node_id.structural_path
                    _stag = str(_sp[1]) if len(_sp) > 1 else ""
                    if _stag == "SelectType":
                        _an = source_scalar_str(_sn, "name").strip().lower()
                        if _an:
                            construct_assoc_names_by_origin.setdefault(_sn.node_id.origin.file_id, set()).add(_an)
                    elif _stag == "AssociateConstruct":
                        for _ai in source_field(_sn, "associations"):
                            if isinstance(_ai, SourceChild) and builder.has_source_node(_ai.node_id):
                                _anode_op = builder.source_node(_ai.node_id)
                                _an = source_scalar_str(_anode_op, "name").strip().lower()
                                if _an and isinstance(source_single_field(_anode_op, "target"), SourceChild):
                                    construct_assoc_names_by_origin.setdefault(_sn.node_id.origin.file_id, set()).add(_an)
                    for _fld in _sn.fields:
                        for _it in _fld.items:
                            if type(_it) not in _skip_leaf_types:
                                _assoc_stack.append(_it)
                elif isinstance(val, SourceSequenceValue):
                    for _it in val.items:
                        if type(_it) not in _skip_leaf_types:
                            _assoc_stack.append(_it)
                elif isinstance(val, SourceUnitBodySyntax):
                    for _bi in val.source_order:
                        _assoc_stack.append(_bi.child)
                elif isinstance(val, SourceChoice):
                    for _alt in val.alternatives:
                        for _it in _alt.items:
                            if type(_it) not in _skip_leaf_types:
                                _assoc_stack.append(_it)
                elif isinstance(val, SourceFieldValueChoice):
                    for _valt in val.alternatives:
                        _assoc_stack.append(_valt.value)
                elif isinstance(val, SourceMappingValue):
                    for _ent in val.entries:
                        if type(_ent.value) not in _skip_leaf_types:
                            _assoc_stack.append(_ent.value)

        invalid_subdomains_by_node: dict[NodeID, list[GuardID]] = {}
        for _inv_rec in builder.invalid_subdomains():
            if _inv_rec.status is ConfigDomainStatus.SOURCE_INVALID:
                invalid_subdomains_by_node.setdefault(_inv_rec.node_id, []).append(_inv_rec.guard)
        entry_proc_by_name: dict[str, EntityID] = {}
        explicit_proc_entities: set[EntityID] = set()
        proc_units_by_parent_name: dict[tuple[ScopeID | None, str], list[Any]] = {}
        for _cand_u in builder.units():
            if _cand_u.proc_entity_id is not None:
                proc_units_by_parent_name.setdefault(
                    (_cand_u.parent_scope, _cand_u.name), []
                ).append(_cand_u)
                if _cand_u.is_module_procedure or _cand_u.is_internal_procedure:
                    explicit_proc_entities.add(_cand_u.proc_entity_id)
            for _cand_e in _cand_u.entries:
                entry_proc_by_name.setdefault(_cand_e.name, _cand_e.proc_entity_id)

        for call in builder.calls():
            inv_call_guards = invalid_subdomains_by_node.get(call.node_id, ())
            if inv_call_guards:
                inv_union = arena.or_(*inv_call_guards)
                if arena.implies(call.guard, inv_union) is Proof.YES:
                    continue
            if (
                call.callee_name in construct_assoc_names_by_origin.get(call.node_id.origin.file_id, ())
                and builder.resolve_procedure_unit(call.scope_id, call.callee_name) is None
                and builder.find_interface_proc(call.scope_id, call.callee_name) is None
            ):
                continue
            call_ref_chk = builder.ref_id_for_node(call.node_id)
            call_bref_chk = references.get(call_ref_chk) if call_ref_chk is not None else None
            if (
                call_bref_chk is not None
                and call_bref_chk.targets.cases
                and all(
                    rc_c.value.kind is EntityKind.DATA
                    and not any(
                        r_c.value.entity_kind is EntityKind.PROCEDURE or r_c.value.external
                        for fd_c in builder.bound_declarations(rc_c.value)
                        for r_c in fd_c.role.cases
                    )
                    for rc_c in call_bref_chk.targets.cases
                )
            ):
                continue
            call_id = PlanID(OperationID(call.node_id, OperationKind.CALL, 0), PlanFamily.CALL)
            source = builder.source_node(call.node_id)
            actuals = source_actuals(call.node_id)
            sf_target = stmt_func_plans_by_key.get((call.scope_id, call.callee_name))
            procedure: ProcedurePlan | None = None
            proc_candidates: list[tuple[GuardID, ProcedurePlan]] = []
            iface_proc: CollectedInterfaceProcedure | None = None
            resolved_callee = call.callee_name
            if sf_target is None:
                from src.hir.semantic_builder import ProcedureActualType

                actual_facts_op: list[tuple[str | None, Any, int]] = []
                for act_item in actuals:
                    kw_s = act_item.keyword.spelling.lower() if isinstance(act_item.keyword, ActualKeywordToken) else None
                    anodes = source_actual_nodes(act_item)
                    act_nid_op = anodes[0] if anodes else None
                    is_pa_op = isinstance(_classify_procedure_actual(act_nid_op, call.guard), ProcedureActualInfo)
                    if not is_pa_op and act_nid_op is not None and builder.has_source_node(act_nid_op):
                        asn_op = builder.source_node(act_nid_op)
                        atag_op = str(asn_op.node_id.structural_path[1]) if len(asn_op.node_id.structural_path) > 1 else ""
                        if atag_op == "Identifier":
                            aref_op = builder.ref_id_for_node(act_nid_op)
                            abref_op = references.get(aref_op) if aref_op is not None else None
                            if abref_op is not None:
                                is_pa_op = any(
                                    arena.satisfiable(arena.and_(call.guard, tc.guard)) is not Proof.NO
                                    and (
                                        tc.value.kind is EntityKind.PROCEDURE
                                        or any(
                                            rc.value.entity_kind is EntityKind.PROCEDURE or rc.value.external
                                            for d in builder.bound_declarations(tc.value)
                                            for rc in d.role.cases
                                        )
                                    )
                                    for tc in abref_op.targets.cases
                                )
                    if is_pa_op:
                        actual_facts_op.append((kw_s, ProcedureActualType(), 0))
                    else:
                        f_op = builder.solved_expr(act_nid_op) if act_nid_op is not None else None
                        actual_facts_op.append((
                            kw_s,
                            f_op.type_expr if f_op is not None else None,
                            f_op.rank if f_op is not None else 0,
                        ))
                gen_match = builder.resolve_generic_specific(
                    call.scope_id, call.callee_name, actual_facts_op, call.is_subroutine_call, call.guard
                )
                if gen_match is not None:
                    resolved_callee, target_unit, iface_proc = gen_match
                    if resolved_callee in entry_proc_by_name:
                        procedure = proc_plans_by_eid.get(entry_proc_by_name[resolved_callee])
                    elif target_unit is not None:
                        procedure = builder.procedure_plan_for_scope(target_unit.unit_scope)
                else:
                    low_callee_op = call.callee_name.lower()
                    for cand_u_op in proc_units_by_parent_name.get((call.scope_id, low_callee_op), ()):
                        cand_p = builder.procedure_plan_for_scope(cand_u_op.unit_scope)
                        if cand_p is not None:
                            ig = arena.and_(call.guard, cand_p.guard)
                            if arena.satisfiable(ig) is not Proof.NO:
                                proc_candidates.append((ig, cand_p))
                    if proc_candidates:
                        procedure = proc_candidates[0][1]
                    if procedure is None:
                        res = builder.resolve_name_in_scope(call.scope_id, call.callee_name, call.guard)
                        for rc in res.cases:
                            if rc.entity_id in proc_plans_by_eid:
                                cand_p = proc_plans_by_eid[rc.entity_id]
                                ig = arena.and_(call.guard, rc.guard, cand_p.guard)
                                if arena.satisfiable(ig) is not Proof.NO:
                                    proc_candidates.append((ig, cand_p))
                        if proc_candidates:
                            procedure = proc_candidates[0][1]
                    if procedure is None:
                        walk_op: ScopeID | None = builder.parent_scope_of(call.scope_id)
                        while walk_op is not None:
                            for cand_u_op in proc_units_by_parent_name.get((walk_op, low_callee_op), ()):
                                cand_p = builder.procedure_plan_for_scope(cand_u_op.unit_scope)
                                if cand_p is not None:
                                    ig = arena.and_(call.guard, cand_p.guard)
                                    if arena.satisfiable(ig) is not Proof.NO:
                                        proc_candidates.append((ig, cand_p))
                            if proc_candidates:
                                procedure = proc_candidates[0][1]
                                break
                            walk_op = builder.parent_scope_of(walk_op)
                    if procedure is None:
                        cand_iface = builder.find_interface_proc(call.scope_id, call.callee_name)
                        cand_ext = builder.resolve_procedure_unit(call.scope_id, call.callee_name)
                        if cand_iface is not None and cand_ext is not None:
                            iface_lbl = (cand_iface.bind_c_name or cand_iface.proc_name).lower() if cand_iface.is_bind_c else ""
                            ext_lbl = (cand_ext.bind_c_name or cand_ext.name).lower() if cand_ext.is_bind_c else ""
                            if (
                                (cand_iface.is_bind_c != cand_ext.is_bind_c)
                                or (cand_iface.is_bind_c and iface_lbl != ext_lbl)
                                or (len(cand_iface.param_names) != len(cand_ext.dummy_names))
                            ):
                                iface_proc = cand_iface
                                cand_ext = None
                        if cand_ext is not None:
                            procedure = builder.procedure_plan_for_scope(cand_ext.unit_scope)
                    if procedure is None and iface_proc is None:
                        entry_eid = entry_proc_by_name.get(call.callee_name.lower())
                        if entry_eid is not None:
                            procedure = proc_plans_by_eid.get(entry_eid)
                    if procedure is None and iface_proc is None:
                        iface_proc = builder.find_interface_proc(call.scope_id, call.callee_name)
                        if iface_proc is None:
                            cand_arms_c = decls_by_key.get((call.scope_id, call.callee_name), ())
                            if not cand_arms_c:
                                res_ca_c = builder.resolve_name_in_scope(call.scope_id, call.callee_name, call.guard)
                                for _rc_c in res_ca_c.cases:
                                    _orig_c = _rc_c.edge.original_name.lower() if _rc_c.edge is not None else call.callee_name.lower()
                                    cand_arms_c = tuple(
                                        a for a in builder.decl_arms_for_scope(_rc_c.entity_id.scope).get(_orig_c, ())
                                        if a.entity_id == _rc_c.entity_id
                                    )
                                    if cand_arms_c:
                                        break
                            for ca in cand_arms_c:
                                if ca.is_procedure and ca.procedure_interface:
                                    iface_proc = (
                                        builder.find_interface_proc(call.scope_id, ca.procedure_interface)
                                        or builder.find_interface_proc(ca.scope_id, ca.procedure_interface)
                                    )
                                    if iface_proc is None:
                                        t_u = (
                                            builder.resolve_contained_or_external_procedure(call.scope_id, ca.procedure_interface)
                                            or builder.resolve_contained_or_external_procedure(ca.scope_id, ca.procedure_interface)
                                        )
                                        if t_u is not None:
                                            procedure = builder.procedure_plan_for_scope(t_u.unit_scope)
                                    break
            labels = alternate_labels(call.node_id)
            _INTRINSIC_SUBROUTINES = frozenset({
                "move_alloc",
                "random_number",
                "random_seed",
                "cpu_time",
                "abort",
                "tracebackqq",
                "exit",
                "getarg",
                "itime",
                "idate",
                "get_environment_variable",
                "date_and_time",
                "ltime",
                "gmtime",
                "second",
                "fgetc",
                "fputc",
                "ftell",
                "unlink",
                "flush",
                "fseek",
                "sleep",
                "system",
                "execute_command_line",
                "get_command",
                "get_command_argument",
                "perror",
            })
            is_intr_sub = call.callee_name.lower() in _INTRINSIC_SUBROUTINES and not labels
            if not is_intr_sub and sf_target is None and procedure is None and iface_proc is None:
                _res_im_op = builder.resolve_name_in_scope(call.scope_id, call.callee_name, call.guard)
                _im_match = next(
                    (
                        _im_op
                        for _c_op in _res_im_op.cases
                        if (_im_op := builder.intrinsic_module_entity(_c_op.entity_id)) is not None
                        and _im_op.kind_category == "intrinsic_proc"
                    ),
                    None,
                )
                if _im_match is not None:
                    if call.is_subroutine_call and _im_match.cpp_runtime_ref:
                        # Intrinsic-module SUBROUTINE (e.g. OMP_SET_NUM_THREADS): seal an
                        # IntrinsicCallPlan so a CALL statement lowers like the function form.
                        _sub_plan_id = PlanID(
                            OperationID(call.node_id, OperationKind.CALL, 1), PlanFamily.INTRINSIC_CALL
                        )
                        _sub_cases: list[GuardedCase[IntrinsicCallVariant]] = []
                        for _sub_guard, _sub_acts in source_actual_variants(
                            source, arena, call.guard, lambda child_id: builder.node_guard(child_id)
                        ):
                            _sub_arg_t: list[TypeExpr | NoTypeExpr] = []
                            _sub_arg_s: list[ShapeState] = []
                            for _kw_s, _anid_s in _sub_acts:
                                _t_gv = expr_type_map.get(_anid_s)
                                _t_v: TypeExpr | NoTypeExpr = NoTypeExpr()
                                if _t_gv is not None:
                                    for _tc_s in _t_gv.cases:
                                        if arena.satisfiable(arena.and_(_sub_guard, _tc_s.guard)) is not Proof.NO:
                                            _t_v = _tc_s.value
                                            break
                                _s_gv = expr_shape_map.get(_anid_s)
                                _s_v: ShapeState = NoShape()
                                if _s_gv is not None:
                                    for _sc_s in _s_gv.cases:
                                        if arena.satisfiable(arena.and_(_sub_guard, _sc_s.guard)) is not Proof.NO:
                                            _s_v = _sc_s.value
                                            break
                                _sub_arg_t.append(_t_v)
                                _sub_arg_s.append(_s_v)
                            _sub_cases.append(GuardedCase(
                                _sub_guard,
                                IntrinsicCallVariant(
                                    intrinsic_name=call.callee_name.upper(),
                                    runtime_target=_im_match.cpp_runtime_ref,
                                    actuals=tuple(IntrinsicActual(kw or "", anid) for kw, anid in _sub_acts),
                                    arg_types=tuple(_sub_arg_t),
                                    arg_shapes=tuple(_sub_arg_s),
                                    result_type=NoTypeExpr(),
                                    result_shape=NoShape(),
                                    const_value=NoDataConstValue(),
                                ),
                                (source.origin,),
                            ))
                        if _sub_cases:
                            _sub_plan = IntrinsicCallPlan(
                                plan_id=_sub_plan_id,
                                guard=call.guard,
                                variant=make_guarded_value(
                                    arena, call.guard, tuple(_sub_cases),
                                    kind=CoverageEvidenceKind.PLAN_CONSTRUCTION, input_ids=(_sub_plan_id,),
                                ),
                            )
                            builder.add_operation(_sub_plan_id, _sub_plan)
                            builder.associate_node_record(call.node_id, _sub_plan_id)
                            op_index[_sub_plan_id] = _sub_plan
                    continue
            if is_intr_sub:
                resolved_intr_targets = builder.resolve_name_in_scope(
                    call.scope_id, call.callee_name, call.guard
                )
                for _c in resolved_intr_targets.cases:
                    for _bd in builder.bound_declarations(_c.entity_id):
                        if any(
                            rc.value.external or rc.value.dummy
                            for rc in _bd.role.cases
                        ):
                            is_intr_sub = False
                            break
                    if not is_intr_sub:
                        break
            if (
                sf_target is None
                and procedure is None
                and iface_proc is None
                and (
                    is_intr_sub
                    or (
                        not call.is_subroutine_call
                        and call.callee_name.upper() in FORTRAN_INTRINSIC_TO_C
                        and not any(a.is_external or getattr(a, "is_dummy", False) for a in decls_by_key.get((call.scope_id, call.callee_name), ()))
                    )
                    or builder.resolve_derived_type_in_scope(call.scope_id, call.callee_name, call.guard) is not None
                )
            ):
                continue
            if procedure and len(labels) != procedure.alternate_return_count:
                dc.error("E_CONFLICT", f"alternate-return count differs for '{call.callee_name}'")

            if procedure:
                formal_groups = procedure.formal_slots
                formal_names = [builder.entity_name(next(iter(group.cases)).value.dummy_entity).lower()
                                for group in formal_groups]
            elif sf_target:
                formal_groups = ()
                formal_names = [builder.entity_name(entity).lower() for entity in sf_target.dummy_entities]
            elif iface_proc is not None:
                formal_groups = ()
                formal_names = list(iface_proc.param_names)
            else:
                formal_groups = ()
                formal_names = [str(index) for index in range(len(actuals))]
            ordered: list[SourceActual | None] = [None] * len(formal_names)
            next_pos = 0
            saw_keyword = False
            allow_abi_mismatch = bool(
                procedure is not None
                and procedure.linkage is LinkageKind.FORTRAN_ABI
                and iface_proc is None
                and procedure.procedure not in explicit_proc_entities
                and builder.source_form_for_file(call.scope_id.file_id) is SourceForm.FIXED
            )
            for actual in actuals:
                if isinstance(actual.keyword, ActualKeywordToken):
                    saw_keyword = True
                    keyword = actual.keyword.spelling.lower()
                    if keyword not in formal_names or not (procedure or sf_target or iface_proc):
                        dc.error("E_CONFLICT", f"unknown keyword '{keyword}' for '{call.callee_name}'")
                        continue
                    position = formal_names.index(keyword)
                else:
                    if saw_keyword:
                        dc.error("E_CONFLICT", "positional actual follows a keyword")
                    position = next_pos
                    next_pos += 1
                if position >= len(ordered):
                    if allow_abi_mismatch and not saw_keyword:
                        ordered.extend([None] * (position + 1 - len(ordered)))
                    else:
                        dc.error("E_CONFLICT", f"too many actual arguments for '{call.callee_name}'")
                        continue
                if ordered[position] is not None:
                    dc.error("E_CONFLICT", f"duplicate actual argument for '{call.callee_name}'")
                else:
                    ordered[position] = actual

            slot_values: list[GuardedValue[ArgumentPlan]] = []
            bindings: list[ActualBinding] = []
            for position, actual_opt in enumerate(ordered):
                formal_cases = (formal_groups[position].cases if (procedure and position < len(formal_groups)) else ())
                iface_dname = (
                    iface_proc.param_names[position]
                    if iface_proc is not None and position < len(iface_proc.param_names)
                    else ""
                )
                iface_attrs = iface_proc.param_attrs.get(iface_dname, ()) if iface_dname and iface_proc is not None else ()
                iface_raw_t = iface_proc.param_types.get(iface_dname, "").strip() if iface_dname and iface_proc is not None else ""
                iface_dims = iface_proc.param_dims.get(iface_dname, ()) if iface_dname and iface_proc is not None else ()
                iface_is_assumed_rank = any(d.strip() == ".." for d in iface_dims)
                iface_is_assumed_shape = bool(iface_dims) and all(d.strip().endswith(":") for d in iface_dims)
                iface_is_opt = "OPTIONAL" in iface_attrs
                iface_is_desc = (
                    "POINTER" in iface_attrs
                    or "ALLOCATABLE" in iface_attrs
                    or iface_raw_t.upper().startswith("CLASS(")
                    or iface_is_assumed_shape
                    or iface_is_assumed_rank
                )
                iface_is_val = (
                    iface_proc is not None
                    and iface_dname != ""
                    and (
                        "VALUE" in iface_attrs
                        or any(p[0] == iface_dname and p[2] for p in iface_proc.bind_c_params)
                    )
                )
                if actual_opt is None and not formal_cases and not iface_is_opt:
                    dc.error("E_CONFLICT", f"missing argument for '{call.callee_name}'")
                    continue
                argument_cases: list[GuardedCase[ArgumentPlan]] = []
                nodes: list[NodeID | None] = list(source_actual_nodes(actual_opt)) if actual_opt is not None else [None]
                alternatives: list[tuple[GuardID, FormalSlot | None]] = (
                    [
                        (arena.and_(pg, case.guard), case.value)
                        for pg, pc in proc_candidates
                        if position < len(pc.formal_slots)
                        for case in pc.formal_slots[position].cases
                    ]
                    if len(proc_candidates) > 1
                    else [(case.guard, case.value) for case in formal_cases]
                    if (procedure and formal_cases) else [(call.guard, None)])
                for formal_guard, formal in alternatives:
                    for actual_node in nodes:
                        active = arena.and_(call.guard, formal_guard,
                                            builder.node_guard(actual_node) if actual_node else call.guard)
                        if arena.satisfiable(active) is Proof.NO:
                            continue
                        if actual_node is None and formal is not None and not formal.optional and not (allow_abi_mismatch and not saw_keyword):
                            dc.error("E_CONFLICT", f"missing required argument '{formal_names[position]}'")
                            continue
                        inner_pct_val = unwrap_percent_val_node(builder, actual_node, active) if actual_node else None
                        unwrapped_pct_val = inner_pct_val is not None
                        if inner_pct_val is not None:
                            actual_node = inner_pct_val
                        fact = builder.solved_expr(actual_node) if actual_node else None
                        actual_type: TypeExpr | NoTypeExpr = (
                            fact.type_expr if fact is not None and fact.type_expr is not None else NoTypeExpr()
                        )
                        actual_rank = fact.rank if fact is not None else 0
                        ref_id = builder.ref_id_for_node(actual_node) if actual_node else None
                        bound_ref = references.get(ref_id) if ref_id else None
                        target_entities: list[tuple[GuardID, EntityID | None]] = (
                            [(tc.guard, tc.value) for tc in bound_ref.targets.cases]
                            if bound_ref and bound_ref.targets.cases
                            else [(active, None)]
                        )
                        form = (
                            PassingKind.BY_VALUE
                            if unwrapped_pct_val or (actual_opt and isinstance(actual_opt.value, PercentValueActual))
                            else formal.representation
                            if formal
                            else (
                                PassingKind.BY_VALUE
                                if sf_target or iface_is_val
                                else PassingKind.DESCRIPTOR
                                if iface_is_desc
                                else PassingKind.BY_REFERENCE
                            )
                        )
                        dummy_intent = formal.intent if formal else IntentMode.UNSPECIFIED
                        actual_syntax = builder.source_node(actual_node) if actual_node else None
                        actual_tag = str(actual_syntax.node_id.structural_path[1]) if actual_syntax and len(actual_syntax.node_id.structural_path) > 1 else ""
                        dummy_type_cases: list[tuple[GuardID, TypeExpr | NoTypeExpr]]
                        formal_decls = builder.bound_declarations(formal.dummy_entity) if formal else ()
                        formal_alloc_or_ptr_opt = bool(
                            (
                                formal_decls
                                and any(
                                    rc.value.allocatable or rc.value.pointer
                                    for fd in formal_decls
                                    for rc in fd.role.cases
                                )
                            )
                            or ("POINTER" in iface_attrs or "ALLOCATABLE" in iface_attrs)
                        )
                        is_bare_null_optional = bool(
                            ((formal is not None and formal.optional) or iface_is_opt)
                            and not formal_alloc_or_ptr_opt
                            and actual_syntax is not None
                            and actual_tag == "FunctionCall"
                            and (source_scalar_str(actual_syntax, "name") or source_scalar_str(actual_syntax, "base_name")).strip().lower() == "null"
                            and actual_node is not None
                            and len(source_actuals(actual_node)) <= 1
                        )
                        is_substring = actual_tag == "SubstringRef"
                        dummy_shapes: list[tuple[GuardID, Any]] = (
                            [(case.guard, case.value) for fd in formal_decls for case in fd.shape.cases]
                            if formal_decls else [(active, None)]
                        )
                        for ent_guard, entity in target_entities:
                            ent_active = arena.and_(active, ent_guard)
                            if arena.satisfiable(ent_active) is Proof.NO:
                                continue
                            actual_decls = builder.bound_declarations(entity) if entity else ()
                            if actual_syntax is not None and actual_tag in ("MemberAccess", "MemberArrayRef"):
                                tgt_m_f = source_single_field(actual_syntax, "target")
                                mem_m_s = source_scalar_str(actual_syntax, "member").strip().lower()
                                tgt_m_fact = builder.solved_expr(tgt_m_f.node_id) if isinstance(tgt_m_f, SourceChild) else None
                                if tgt_m_fact is not None and isinstance(tgt_m_fact.type_expr, DerivedTypeExpr) and mem_m_s:
                                    dt_m = builder.derived_type_for_id(tgt_m_fact.type_expr.type_id)
                                    comp_m = next((m for m in dt_m.members if m.name == mem_m_s), None) if dt_m is not None else None
                                    if comp_m is None:
                                        for _ag_m, anc_m in builder.derived_type_ancestors(tgt_m_fact.type_expr.type_id, ent_active):
                                            comp_m = next((m for m in anc_m.members if m.name == mem_m_s), None)
                                            if comp_m is not None:
                                                break
                                    if comp_m is not None:
                                        cdecls_m = builder.bound_declarations(comp_m.entity_id)
                                        if cdecls_m:
                                            actual_decls = cdecls_m
                            actual_type_cases: list[tuple[GuardID, TypeExpr | NoTypeExpr]] = (
                                [(case.guard, case.value) for case in fact.guarded_type.cases]
                                if fact is not None and fact.guarded_type is not None else
                                [(case.guard, case.value) for ad in actual_decls for case in ad.type.cases]
                                if actual_decls else [(ent_active, actual_type)])
                            if formal is not None:
                                dummy_type_cases = [(case.guard, case.value) for case in formal.type.cases]
                            elif sf_target is not None:
                                dummy_type_cases = [(case.guard, case.value)
                                                    for case in sf_target.dummy_types[position].cases]
                            elif iface_proc is not None and iface_dname and iface_proc.param_types.get(iface_dname):
                                iface_dt = interface_type_str_to_expr(
                                    iface_proc.param_types[iface_dname],
                                    iface_proc.param_lengths.get(iface_dname, 0),
                                    builder=builder,
                                    scope_id=iface_proc.scope_id,
                                    guard=ent_active,
                                )
                                dummy_type_cases = [(ent_active, iface_dt)] if iface_dt is not None else actual_type_cases
                            else:
                                dummy_type_cases = actual_type_cases
                            role_cases: list[tuple[GuardID, Any]] = (
                                [(case.guard, case.value) for ad in actual_decls for case in ad.role.cases]
                                if actual_decls else [(ent_active, None)])
                            shape_cases: list[tuple[GuardID, Any]] = (
                                [(case.guard, case.value) for ad in actual_decls for case in ad.shape.cases]
                                if actual_decls else [(ent_active, None)])
                            ranked_shapes = [(arena.and_(shape_guard, rank_guard), actual_shape, rank)
                                for shape_guard, actual_shape in shape_cases
                                for rank_guard, rank in ([(case.guard, case.value) for case in fact.guarded_rank.cases]
                                    if fact is not None and fact.guarded_rank is not None else [(ent_active, actual_rank)])
                                if arena.satisfiable(arena.and_(shape_guard, rank_guard)) is not Proof.NO]
                            for actual_guard, guarded_actual_type in actual_type_cases:
                                for dummy_guard, guarded_dummy_type in dummy_type_cases:
                                    for role_guard, role in role_cases:
                                        for shape_guard, actual_shape, selected_rank in ranked_shapes:
                                            for dummy_shape_guard, dummy_shape in dummy_shapes:
                                                case_guard = arena.and_(ent_active, actual_guard, dummy_guard,
                                                                        role_guard, shape_guard, dummy_shape_guard)
                                                if arena.satisfiable(case_guard) is Proof.NO:
                                                    continue
                                                parenthesized = bool(actual_opt and actual_opt.parenthesized) or bool(
                                                    actual_syntax and source_scalar_bool(actual_syntax, "parenthesized", False))
                                                optional_source: EntityID | NoOptionalSource = (
                                                    entity if entity and role and role.optional
                                                    and actual_tag == "Identifier" and not parenthesized
                                                    and formal is not None and formal.optional
                                                    else NoOptionalSource()
                                                )
                                                binding = ActualBinding(
                                                    AbsentActual() if is_bare_null_optional else (actual_node if actual_node else AbsentActual()),
                                                    formal.dummy_entity if formal else
                                                    sf_target.dummy_entities[position] if sf_target else NoDummyEntity(),
                                                    position,
                                                    parenthesized,
                                                    bool(
                                                        unwrapped_pct_val
                                                        or (actual_opt and isinstance(actual_opt.value, PercentValueActual))
                                                    ),
                                                    optional_source, bool(role and role.value))
                                                if not bindings or bindings[-1].dummy_position != position:
                                                    bindings.append(binding)
                                                substr_base_ref = bound_ref
                                                if is_substring and substr_base_ref is None and actual_syntax is not None:
                                                    sub_parts_act = source_substring_parts(actual_syntax)
                                                    if sub_parts_act is not None and sub_parts_act[1] is not None:
                                                        base_nid: NodeID | None = sub_parts_act[1]
                                                        while base_nid is not None:
                                                            b_ref_id = builder.ref_id_for_node(base_nid)
                                                            if b_ref_id is not None and b_ref_id in references:
                                                                substr_base_ref = references[b_ref_id]
                                                                break
                                                            if builder.has_source_node(base_nid):
                                                                next_f = source_single_field(builder.source_node(base_nid), "target")
                                                                base_nid = next_f.node_id if isinstance(next_f, SourceChild) else None
                                                            else:
                                                                break
                                                formal_is_ptr = bool(
                                                    (
                                                        formal_decls
                                                        and any(
                                                            rc.value.pointer
                                                            for fd in formal_decls
                                                            for rc in fd.role.cases
                                                        )
                                                    )
                                                    or ("POINTER" in iface_attrs)
                                                )
                                                actual_is_ptr_func = False
                                                if actual_tag == "FunctionCall" and bound_ref is not None:
                                                    for tc_fn in bound_ref.targets.cases:
                                                        if tc_fn.value in proc_plans_by_eid:
                                                            pp_fn = proc_plans_by_eid[tc_fn.value]
                                                            if isinstance(pp_fn.result, ResultProtocol) and pp_fn.result.is_pointer:
                                                                actual_is_ptr_func = True
                                                                break
                                                bound_ref_is_data_obj = bool(
                                                    bound_ref is not None
                                                    and any(
                                                        tc.value.kind is EntityKind.DATA
                                                        for tc in bound_ref.targets.cases
                                                    )
                                                    and not (
                                                        role is not None
                                                        and (
                                                            role.entity_kind is EntityKind.PROCEDURE
                                                            or role.external
                                                        )
                                                    )
                                                )
                                                actual_is_call = (
                                                    (actual_tag == "FunctionCall" and not bound_ref_is_data_obj and not actual_is_ptr_func)
                                                    or (actual_node is not None and builder.call_override(actual_node) is not None)
                                                )
                                                definable = bool(
                                                    (substr_base_ref or bound_ref)
                                                    and not actual_is_call
                                                    and not binding.parenthesized
                                                    and not (
                                                        not actual_is_ptr_func
                                                        and role
                                                        and (
                                                            role.parameter
                                                            or (role.intent is IntentMode.IN and (not role.pointer or formal_is_ptr))
                                                        )
                                                    )
                                                )
                                                if (formal and dummy_intent in (IntentMode.OUT, IntentMode.INOUT)
                                                        and actual_node and not definable):
                                                    dc.error("E_CONFLICT", f"non-definable argument for '{formal_names[position]}'")
                                                assumed_shape_actual = (isinstance(actual_shape, ShapeSpec) and any(
                                                    f.value is ShapeForm.ASSUMED_SHAPE for f in actual_shape.form.cases))
                                                assumed_rank_actual = (isinstance(actual_shape, ShapeSpec) and any(
                                                    f.value is ShapeForm.ASSUMED_RANK for f in actual_shape.form.cases))
                                                actual_is_assumed_size_val = (
                                                    actual_tag == "Identifier"
                                                    and not parenthesized
                                                    and isinstance(actual_shape, ShapeSpec)
                                                    and any(f.value is ShapeForm.ASSUMED_SIZE for f in actual_shape.form.cases)
                                                )
                                                dummy_is_assumed_rank_val = (
                                                    (isinstance(dummy_shape, ShapeSpec)
                                                     and any(f.value is ShapeForm.ASSUMED_RANK for f in dummy_shape.form.cases))
                                                    or iface_is_assumed_rank
                                                )
                                                formal_alloc_or_ptr = bool(
                                                    (
                                                        formal_decls
                                                        and any(
                                                            rc.value.allocatable or rc.value.pointer
                                                            for fd in formal_decls
                                                            for rc in fd.role.cases
                                                        )
                                                    )
                                                    or ("POINTER" in iface_attrs or "ALLOCATABLE" in iface_attrs)
                                                )
                                                actual_is_poly = isinstance(guarded_actual_type, UnlimitedPolymorphicTypeExpr) or (
                                                    isinstance(guarded_actual_type, DerivedTypeExpr) and guarded_actual_type.polymorphic
                                                )
                                                dummy_is_poly = isinstance(guarded_dummy_type, UnlimitedPolymorphicTypeExpr) or (
                                                    isinstance(guarded_dummy_type, DerivedTypeExpr) and guarded_dummy_type.polymorphic
                                                )
                                                case_rank = (len(actual_shape.dimensions)
                                                             if actual_tag == "Identifier" and isinstance(actual_shape, ShapeSpec)
                                                             else selected_rank)
                                                is_data_ptr_actual = bool(
                                                    role
                                                    and (
                                                        role.allocatable
                                                        or (role.pointer and role.entity_kind is not EntityKind.PROCEDURE)
                                                    )
                                                )
                                                descriptor = (
                                                    (assumed_shape_actual and case_rank > 0)
                                                    or assumed_rank_actual
                                                    or (is_data_ptr_actual and actual_tag in ("Identifier", "MemberAccess"))
                                                    or actual_is_ptr_func
                                                    or (actual_is_poly and case_rank > 0 and actual_tag == "Identifier")
                                                    or formal_alloc_or_ptr
                                                ) and not (actual_is_poly and case_rank == 0 and not dummy_is_poly and not formal_alloc_or_ptr)
                                                is_elem_slot = bool(
                                                    procedure is not None and procedure.is_elemental and case_rank > 0
                                                )
                                                tgt_rank_act = 0
                                                has_range_member = False
                                                if actual_syntax is not None and actual_tag in ("MemberAccess", "MemberArrayRef"):
                                                    tgt_f_act = source_single_field(actual_syntax, "target")
                                                    tgt_fact_act = builder.solved_expr(tgt_f_act.node_id) if isinstance(tgt_f_act, SourceChild) else None
                                                    if tgt_fact_act is not None:
                                                        tgt_rank_act = (
                                                            max((c.value for c in tgt_fact_act.guarded_rank.cases), default=0)
                                                            if tgt_fact_act.guarded_rank is not None
                                                            else tgt_fact_act.rank
                                                        )
                                                    if actual_tag == "MemberArrayRef":
                                                        sub_m = source_array_subscripts(actual_syntax)
                                                        has_range_member = bool(sub_m is not None and any(s.is_range for s in sub_m[1]))
                                                is_section = (
                                                    not is_elem_slot
                                                    and (
                                                        (actual_tag in ("ArrayRef", "FunctionCall") and bound_ref is not None)
                                                        or (actual_tag in ("MemberAccess", "MemberArrayRef") and tgt_rank_act > 0)
                                                        or has_range_member
                                                        or is_substring
                                                    )
                                                    and case_rank > 0
                                                )
                                                needs_pack = (
                                                    not is_elem_slot
                                                    and (
                                                        ((is_section or (assumed_shape_actual and case_rank > 0)) and form is PassingKind.BY_REFERENCE)
                                                        or (role is not None and role.pointer and not role.contiguous and case_rank > 0 and form is PassingKind.BY_REFERENCE)
                                                        or (is_substring and case_rank > 0)
                                                    )
                                                )
                                                copy_out = bool(needs_pack and definable and dummy_intent is not IntentMode.IN)
                                                steps = ((AdaptationKind.COPY_IN, AdaptationKind.COPY_OUT) if copy_out else
                                                         (AdaptationKind.COPY_IN,) if needs_pack or binding.parenthesized else ())
                                                presence = (PresenceRule.ABSENT_ACTUAL if (actual_node is None or is_bare_null_optional) else
                                                            PresenceRule.OPTIONAL_FORWARD if isinstance(optional_source, EntityID) else
                                                            PresenceRule.OPTIONAL_PRESENCE if formal and formal.optional else
                                                            PresenceRule.REQUIRED)
                                                is_hollerith_actual = (
                                                    actual_syntax is not None
                                                    and actual_tag == "Literal"
                                                    and source_scalar_str(actual_syntax, "lit_type").strip().upper() == "HOLLERITH"
                                                )
                                                char_dummy = (isinstance(guarded_dummy_type, IntrinsicTypeExpr)
                                                              and guarded_dummy_type.category is IntrinsicCategory.CHARACTER)
                                                char_actual = (
                                                    isinstance(guarded_actual_type, IntrinsicTypeExpr)
                                                    and guarded_actual_type.category is IntrinsicCategory.CHARACTER
                                                    and not (is_hollerith_actual and formal and not char_dummy)
                                                )
                                                conversion = (ConversionKind.NUMERIC if sf_target is not None
                                                              and guarded_actual_type != guarded_dummy_type else ConversionKind.NONE)
                                                actual_len = (guarded_actual_type.character_length
                                                              if isinstance(guarded_actual_type, IntrinsicTypeExpr) else None)
                                                dummy_len = (guarded_dummy_type.character_length
                                                             if isinstance(guarded_dummy_type, IntrinsicTypeExpr) else None)
                                                is_array_elem_actual = (
                                                    case_rank == 0
                                                    and (
                                                        actual_tag in ("ArrayRef", "MemberArrayRef")
                                                        or (actual_tag == "FunctionCall" and bound_ref is not None)
                                                    )
                                                )
                                                needs_pad = (case_rank == 0 and not is_array_elem_actual
                                                             and isinstance(actual_len, ExplicitCharacterLength)
                                                             and isinstance(actual_len.expression, IntegerLiteral)
                                                             and isinstance(dummy_len, ExplicitCharacterLength)
                                                             and isinstance(dummy_len.expression, IntegerLiteral)
                                                             and actual_len.expression.value < dummy_len.expression.value)
                                                copyback = ((AdaptationKind.COPY_OUT,) if copy_out or (
                                                    needs_pad and definable and dummy_intent is not IntentMode.IN) else ())
                                                proc_actual = _classify_procedure_actual(actual_node, case_guard)
                                                argument_cases.append(GuardedCase(case_guard, ArgumentPlan(
                                                    binding, form, conversion, steps, (),
                                                    bound_ref.access_plan_id if bound_ref else NoPlan(PlanFamily.ACCESS), copyback,
                                                    TemporaryLifetime.THROUGH_POST_CALL_ACTIONS if copyback else TemporaryLifetime.CALL,
                                                    presence, guarded_dummy_type, guarded_actual_type,
                                                    dummy_rank=(
                                                        len(dummy_shape.dimensions)
                                                        if isinstance(dummy_shape, ShapeSpec)
                                                        else (len(iface_dims) if iface_dims else 0)
                                                    ),
                                                    actual_rank=case_rank, dummy_intent=dummy_intent,
                                                    actual_is_definable=definable, actual_is_noncontiguous=needs_pack,
                                                    actual_is_descriptor=descriptor,
                                                    actual_is_char_array=char_actual and case_rank > 0,
                                                    actual_is_substring=is_substring,
                                                    hidden_presence_needed=bool(
                                                        (formal and formal.optional and formal.value_mode)
                                                        or (iface_is_opt and iface_is_val)
                                                    ),
                                                    hidden_char_len_needed=(
                                                        False
                                                        if (procedure is not None and procedure.linkage is LinkageKind.BIND_C)
                                                        or (iface_proc is not None and (iface_proc.is_bind_c or iface_proc.bind_c_name or iface_proc.bind_c_params))
                                                        else (char_dummy if formal else (char_actual and not is_hollerith_actual))
                                                    ),
                                                    needs_char_pad_temp=needs_pad,
                                                    actual_is_section=is_section,
                                                    dummy_is_assumed_rank=dummy_is_assumed_rank_val,
                                                    actual_is_assumed_size=actual_is_assumed_size_val,
                                                    dummy_is_alloc_or_ptr=formal_alloc_or_ptr,
                                                    procedure_actual=proc_actual), (source.origin,)))
                # Equal descriptions can arise from intersecting a formal's
                # type, role and shape guards.  Merge them within this slot;
                # never form a product with alternatives of another slot.
                merged: list[GuardedCase[ArgumentPlan]] = []
                for candidate in argument_cases:
                    for index, previous in enumerate(merged):
                        if previous.value == candidate.value:
                            merged[index] = GuardedCase(arena.or_(previous.guard, candidate.guard),
                                                        previous.value, (*previous.provenance, *candidate.provenance))
                            break
                    else:
                        merged.append(candidate)
                slot_values.append(make_guarded_value(
                    arena, call.guard, tuple(merged), kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                    input_ids=(call_id,)))
            def _is_indirect_decl_set(decls: tuple[BoundDeclaration, ...]) -> bool:
                from src.hir.semantic_values import StorageID, StorageKind

                for bd in decls:
                    for rc in bd.role.cases:
                        if (
                            (rc.value.dummy and (rc.value.external or rc.value.entity_kind is EntityKind.PROCEDURE))
                            or (rc.value.pointer and (rc.value.external or rc.value.entity_kind is EntityKind.PROCEDURE))
                        ):
                            return True
                    for sc in bd.storage.cases:
                        if isinstance(sc.value, StorageID) and sc.value.kind is StorageKind.CRAY_POINTEE:
                            return True
                return False

            def _find_indirect_callee_entity() -> EntityID | None:
                for cand_name in dict.fromkeys((resolved_callee, call.callee_name)):
                    resolved_callee_entities = builder.resolve_name_in_scope(
                        call.scope_id, cand_name, call.guard
                    )
                    for _rc in resolved_callee_entities.cases:
                        _bds = builder.bound_declarations(_rc.entity_id)
                        if _bds and _is_indirect_decl_set(_bds):
                            return _rc.entity_id
                    cur_sc: ScopeID | None = call.scope_id
                    while cur_sc is not None:
                        caller_arms_t = decls_by_key.get((cur_sc, cand_name), ())
                        caller_decls_t = builder.bound_declarations(caller_arms_t[0].entity_id) if caller_arms_t else ()
                        if caller_decls_t and _is_indirect_decl_set(caller_decls_t):
                            return caller_arms_t[0].entity_id
                        cur_sc = builder.parent_scope_of(cur_sc)
                return None

            indirect_callee_eid = _find_indirect_callee_entity()
            iface_rlen, iface_rlen_expr = _resolve_iface_result_char_len(iface_proc, builder, call.guard)
            dependencies: tuple[PlanID, ...]
            if sf_target:
                target: BoundProcedureTarget | ExternalContract | StatementFunctionTarget = StatementFunctionTarget(
                    sf_target.entity, sf_target.plan_id)
                result: ProcedureResult = ResultProtocol(ResultKind.VALUE, sf_target.entity, sf_target.return_type, ())
                dependencies = (sf_target.plan_id,)
            elif procedure:
                if indirect_callee_eid is not None:
                    proc_pnames = tuple(
                        builder.entity_name(next(iter(g.cases)).value.dummy_entity)
                        for g in procedure.formal_slots
                    )
                    target = ExternalContract(
                        LinkageKind.INTERNAL,
                        resolved_callee,
                        indirect_callee_eid,
                        iface_param_names=proc_pnames,
                        iface_result_dims=iface_proc.result_dims if iface_proc else (),
                        iface_result_char_len=iface_rlen_expr,
                    )
                else:
                    target = BoundProcedureTarget(procedure.procedure, procedure.plan_id)
                if not procedure.result.cases:
                    dc.error("E_UNBOUND", f"procedure '{call.callee_name}' has no covered result protocol")
                    continue
                result = next(iter(procedure.result.cases)).value
                if (isinstance(result, ResultProtocol) and result.kind is ResultKind.CHARACTER_BUFFER
                        and any(isinstance(case.value, IntrinsicTypeExpr)
                                and isinstance(case.value.character_length, AssumedCharacterLength)
                                for case in result.type.cases)):
                    caller_arms = decls_by_key.get((call.scope_id, call.callee_name), ())
                    caller_decls = builder.bound_declarations(caller_arms[0].entity_id) if caller_arms else ()
                    if caller_decls:
                        result = replace(result, type=caller_decls[0].type)
                dependencies = (procedure.plan_id,)
            else:
                dummy_target_eid = indirect_callee_eid
                iface_pnames = iface_proc.param_names if iface_proc else ()
                iface_rdims = iface_proc.result_dims if iface_proc else ()
                if dummy_target_eid is not None:
                    target = ExternalContract(
                        LinkageKind.INTERNAL,
                        resolved_callee,
                        dummy_target_eid,
                        iface_param_names=iface_pnames,
                        iface_result_dims=iface_rdims,
                        iface_result_char_len=iface_rlen_expr,
                    )
                else:
                    is_iface_bind_c = bool(
                        iface_proc is not None
                        and (iface_proc.is_bind_c or iface_proc.bind_c_name or iface_proc.bind_c_params)
                    )
                    contract_linkage = LinkageKind.BIND_C if is_iface_bind_c else LinkageKind.FORTRAN_ABI
                    contract_abi_name = (
                        iface_proc.bind_c_name
                        if iface_proc is not None and iface_proc.bind_c_name
                        else resolved_callee if is_iface_bind_c
                        else (ctx.abi_target or DEFAULT_TARGET).mangle(resolved_callee)
                    )
                    target = ExternalContract(
                        contract_linkage,
                        contract_abi_name,
                        NoKnownProcedure(),
                        iface_param_names=iface_pnames,
                        iface_result_dims=iface_rdims,
                        iface_result_char_len=iface_rlen_expr,
                    )
                result = NoResult()
                if not call.is_subroutine_call:
                    has_iface_array_res = bool(iface_proc is not None and iface_proc.result_dims)
                    has_iface_alloc = bool(iface_proc is not None and "ALLOCATABLE" in iface_proc.result_attrs)
                    has_iface_ptr = bool(iface_proc is not None and "POINTER" in iface_proc.result_attrs)
                    caller_arms = decls_by_key.get((call.scope_id, call.callee_name), ())
                    iface_ret_t = (
                        interface_type_str_to_expr(
                            iface_proc.return_type,
                            char_len=iface_rlen,
                            builder=builder,
                            scope_id=iface_proc.scope_id,
                            guard=call.guard,
                        )
                        if iface_proc is not None and iface_proc.return_type
                        else None
                    )
                    if iface_ret_t is not None:
                        assert iface_proc is not None
                        ret_eid = caller_arms[0].entity_id if caller_arms else EntityID(
                            EntityKind.PROCEDURE, call.scope_id, call.node_id, 0
                        )
                        ret_gv = make_guarded_value(
                            arena,
                            call.guard,
                            (GuardedCase(call.guard, iface_ret_t, (source.origin,)),),
                            kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                            input_ids=(call_id,),
                        )
                        result_kind = (
                            ResultKind.VALUE
                            if (has_iface_alloc or has_iface_ptr)
                            else ResultKind.ARRAY_BUFFER
                            if has_iface_array_res
                            else ResultKind.CHARACTER_BUFFER
                            if isinstance(iface_ret_t, IntrinsicTypeExpr)
                            and iface_ret_t.category is IntrinsicCategory.CHARACTER
                            else ResultKind.VALUE
                        )
                        res_attrs_up = {a.upper() for a in iface_proc.result_attrs}
                        result = ResultProtocol(
                            result_kind,
                            ret_eid,
                            ret_gv,
                            (),
                            is_allocatable="ALLOCATABLE" in res_attrs_up,
                            is_pointer="POINTER" in res_attrs_up,
                        )
                    elif caller_arms and builder.bound_declarations(caller_arms[0].entity_id):
                        decl = builder.bound_declarations(caller_arms[0].entity_id)[0]
                        c_res_alloc = has_iface_alloc or any(
                            rc.value.allocatable and (rc.value.result or rc.value.entity_kind is not EntityKind.PROCEDURE)
                            for rc in decl.role.cases
                        )
                        c_res_ptr = has_iface_ptr or any(
                            rc.value.pointer and (rc.value.result or rc.value.entity_kind is not EntityKind.PROCEDURE)
                            for rc in decl.role.cases
                        )
                        result_kind = (
                            ResultKind.VALUE
                            if (c_res_alloc or c_res_ptr)
                            else ResultKind.ARRAY_BUFFER
                            if has_iface_array_res
                            else ResultKind.CHARACTER_BUFFER
                            if any(
                                isinstance(c.value, IntrinsicTypeExpr) and c.value.category is IntrinsicCategory.CHARACTER
                                for c in decl.type.cases
                            )
                            else ResultKind.VALUE
                        )
                        result = ResultProtocol(
                            result_kind,
                            decl.entity,
                            decl.type,
                            (),
                            is_allocatable=c_res_alloc,
                            is_pointer=c_res_ptr,
                        )
                dependencies = ()
            result_alternatives: list[tuple[GuardID, ProcedureResult]] = [(call.guard, result)]
            if procedure is not None:
                result_alternatives = []
                for case in procedure.result.cases:
                    guard = arena.and_(call.guard, case.guard)
                    if arena.satisfiable(guard) is Proof.NO:
                        continue
                    selected = case.value
                    if (isinstance(selected, ResultProtocol) and selected.kind is ResultKind.CHARACTER_BUFFER
                            and any(isinstance(item.value, IntrinsicTypeExpr)
                                    and isinstance(item.value.character_length, AssumedCharacterLength)
                                    for item in selected.type.cases)):
                        caller_arms = decls_by_key.get((call.scope_id, call.callee_name), ())
                        caller_decls = builder.bound_declarations(caller_arms[0].entity_id) if caller_arms else ()
                        if caller_decls:
                            selected = replace(selected, type=caller_decls[0].type)
                    for index, (previous_guard, previous_result) in enumerate(result_alternatives):
                        if previous_result == selected:
                            result_alternatives[index] = (arena.or_(previous_guard, guard), previous_result)
                            break
                    else:
                        result_alternatives.append((guard, selected))
            elif isinstance(target, ExternalContract) and isinstance(result, ResultProtocol):
                result_alternatives = []
                for type_case in result.type.cases:
                    guard = arena.and_(call.guard, type_case.guard)
                    if arena.satisfiable(guard) is Proof.NO:
                        continue
                    result_kind = (
                        ResultKind.ARRAY_BUFFER
                        if result.kind is ResultKind.ARRAY_BUFFER
                        else ResultKind.CHARACTER_BUFFER
                        if isinstance(type_case.value, IntrinsicTypeExpr)
                        and type_case.value.category is IntrinsicCategory.CHARACTER
                        else ResultKind.VALUE
                    )
                    selected = replace(result, kind=result_kind)
                    for index, (previous_guard, previous_result) in enumerate(result_alternatives):
                        if previous_result == selected:
                            result_alternatives[index] = (arena.or_(previous_guard, guard), previous_result)
                            break
                    else:
                        result_alternatives.append((guard, selected))
            is_elem_call = bool(
                procedure is not None
                and procedure.is_elemental
                and any(
                    c.value.actual_rank > 0
                    for g in slot_values
                    for c in g.cases
                )
            )
            if len(proc_candidates) > 1:
                variant_cases = tuple(
                    GuardedCase(
                        arena.and_(call.guard, pg, rc.guard),
                        CallVariant(
                            BoundProcedureTarget(pc.procedure, pc.plan_id),
                            tuple(bindings),
                            (),
                            NoPassedObject(),
                            rc.value,
                            DispatchKind.DIRECT,
                            (pc.plan_id,),
                            AlternateReturnContinuation(labels) if labels else NormalContinuation(),
                            is_elemental_call=is_elem_call,
                        ),
                        (source.origin,),
                    )
                    for pg, pc in proc_candidates
                    for rc in pc.result.cases
                    if arena.satisfiable(arena.and_(call.guard, pg, rc.guard)) is not Proof.NO
                )
            else:
                variant_cases = tuple(GuardedCase(guard, CallVariant(
                    target, tuple(bindings), (), NoPassedObject(), selected, DispatchKind.DIRECT, dependencies,
                    AlternateReturnContinuation(labels) if labels else NormalContinuation(),
                    is_elemental_call=is_elem_call), (source.origin,))
                    for guard, selected in result_alternatives)
            call_plan = CallPlan(call_id, call.guard, make_guarded_value(
                arena, call.guard, variant_cases,
                kind=CoverageEvidenceKind.PLAN_CONSTRUCTION, input_ids=(call_id,)), tuple(slot_values))
            pending_call_plans.append((call_id, call_plan, call.node_id))

        for ov in builder.call_overrides():
            ov_node = builder.source_node(ov.node_id)
            ov_guard = builder.node_guard(ov.node_id)
            ov_call_id = PlanID(OperationID(ov.node_id, OperationKind.CALL, 0), PlanFamily.CALL)
            ov_entry_eid = (
                entry_proc_by_name.get(ov.specific_name.lower())
                if ov.specific_name
                else None
            )
            ov_proc = (
                proc_plans_by_eid.get(ov_entry_eid)
                if ov_entry_eid is not None
                else (
                    builder.procedure_plan_for_scope(ov.target_unit.unit_scope)
                    if ov.target_unit is not None
                    else None
                )
            )
            if ov_proc is None and ov.iface_proc is None and ov.ppc_member is None:
                continue
            ov_formal_groups = ov_proc.formal_slots if ov_proc is not None else ()
            ov_formal_names = (
                [builder.entity_name(next(iter(g.cases)).value.dummy_entity).lower() for g in ov_formal_groups]
                if ov_proc is not None
                else list(ov.iface_proc.param_names if ov.iface_proc is not None else ())
            )
            rem_nodes = list(ov.arg_nodes)
            kw_pairs = list(ov.keyword_args)
            pass_pos: int | None = None
            if ov_proc is None and ov.iface_proc is None and ov.ppc_member is not None:
                total_ppc_args = (1 if (ov.passed_obj_node is not None and not ov.ppc_member.nopass) else 0) + len(rem_nodes)
                ov_ordered: list[NodeID | None] = []
                if ov.passed_obj_node is not None and not ov.ppc_member.nopass:
                    pass_pos = 0
                    ov_ordered.append(ov.passed_obj_node)
                ov_ordered.extend(rem_nodes)
                ov_formal_names = [f"arg_{i}" for i in range(total_ppc_args)]
            else:
                ov_ordered = [None] * len(ov_formal_names)
                if ov.passed_obj_node is not None:
                    is_nopass = (
                        ov.binding.nopass if ov.binding is not None
                        else ov.ppc_member.nopass if ov.ppc_member is not None
                        else False
                    )
                    p_arg_name = (
                        ov.binding.pass_arg if ov.binding is not None
                        else ov.ppc_member.pass_arg if ov.ppc_member is not None
                        else ""
                    )
                    if not is_nopass:
                        if p_arg_name and p_arg_name in ov_formal_names:
                            pass_pos = ov_formal_names.index(p_arg_name)
                        elif ov_formal_names:
                            pass_pos = 0
                            if ov.ppc_member is not None and ov.owner_type is not None and len(ov_formal_names) > 1:
                                for cand_i, cand_fn in enumerate(ov_formal_names):
                                    cand_is_owner = False
                                    if cand_i < len(ov_formal_groups):
                                        cand_fs = next(iter(ov_formal_groups[cand_i].cases)).value
                                        cand_t = next((tc.value for tc in cand_fs.type.cases), None)
                                        cand_is_owner = (
                                            isinstance(cand_t, DerivedTypeExpr)
                                            and cand_t.type_id == ov.owner_type.type_id
                                        )
                                    elif ov.iface_proc is not None:
                                        raw_cp = ov.iface_proc.param_types.get(cand_fn, "").strip()
                                        c_pt = (
                                            interface_type_str_to_expr(
                                                raw_cp,
                                                builder=builder,
                                                scope_id=ov.iface_proc.scope_id,
                                                guard=ov_guard,
                                            )
                                            if raw_cp
                                            else None
                                        )
                                        cand_is_owner = (
                                            isinstance(c_pt, DerivedTypeExpr)
                                            and c_pt.type_id == ov.owner_type.type_id
                                        )
                                    if cand_is_owner:
                                        pass_pos = cand_i
                                        break
                        if pass_pos is not None and pass_pos < len(ov_ordered):
                            ov_ordered[pass_pos] = ov.passed_obj_node
                if kw_pairs and len(kw_pairs) == len(rem_nodes):
                    free_pos = 0
                    for kw_s, nid_a in kw_pairs:
                        if kw_s is not None and kw_s.lower() in ov_formal_names:
                            ov_ordered[ov_formal_names.index(kw_s.lower())] = nid_a
                        else:
                            while free_pos < len(ov_ordered) and ov_ordered[free_pos] is not None:
                                free_pos += 1
                            if free_pos < len(ov_ordered):
                                ov_ordered[free_pos] = nid_a
                                free_pos += 1
                else:
                    free_pos = 0
                    for nid_a in rem_nodes:
                        while free_pos < len(ov_ordered) and ov_ordered[free_pos] is not None:
                            free_pos += 1
                        if free_pos < len(ov_ordered):
                            ov_ordered[free_pos] = nid_a
                            free_pos += 1
            ov_bindings: list[ActualBinding] = []
            ov_slots: list[GuardedValue[ArgumentPlan]] = []
            for pos, act_nid in enumerate(ov_ordered):
                formal_s = (
                    next(
                        (
                            fc.value for fc in ov_formal_groups[pos].cases
                            if arena.satisfiable(arena.and_(ov_guard, fc.guard)) is not Proof.NO
                        ),
                        None,
                    )
                    if pos < len(ov_formal_groups)
                    else None
                )
                d_ent = formal_s.dummy_entity if formal_s is not None else NoDummyEntity()
                d_type = (
                    next(
                        (
                            tc.value for tc in formal_s.type.cases
                            if arena.satisfiable(arena.and_(ov_guard, tc.guard)) is not Proof.NO
                        ),
                        NoTypeExpr(),
                    )
                    if formal_s is not None
                    else NoTypeExpr()
                )
                d_intent = formal_s.intent if formal_s is not None else IntentMode.INOUT
                d_rep = formal_s.representation if formal_s is not None else PassingKind.BY_REFERENCE
                if formal_s is None and ov.iface_proc is not None:
                    if pos == pass_pos and ov.owner_type is not None:
                        d_type = DerivedTypeExpr(type_id=ov.owner_type.type_id, polymorphic=True, parameters=())
                        d_rep = PassingKind.DESCRIPTOR
                    elif pos < len(ov_formal_names):
                        fn_k = ov_formal_names[pos]
                        raw_pt = ov.iface_proc.param_types.get(fn_k, "").strip()
                        if raw_pt:
                            parsed_pt = interface_type_str_to_expr(
                                raw_pt, builder=builder, scope_id=ov.iface_proc.scope_id, guard=ov_guard,
                            )
                            if parsed_pt is not None:
                                d_type = parsed_pt
                        raw_pa = ov.iface_proc.param_attrs.get(fn_k, ())
                        ov_iface_dims = ov.iface_proc.param_dims.get(fn_k, ())
                        if (
                            raw_pt.upper().startswith("CLASS(")
                            or "POINTER" in raw_pa
                            or "ALLOCATABLE" in raw_pa
                            or any(d.strip() == ".." for d in ov_iface_dims)
                            or (bool(ov_iface_dims) and all(d.strip().endswith(":") for d in ov_iface_dims))
                        ):
                            d_rep = PassingKind.DESCRIPTOR
                        elif "VALUE" in raw_pa:
                            d_rep = PassingKind.BY_VALUE
                        for pa in raw_pa:
                            if pa.startswith("INTENT(") and pa.endswith(")"):
                                d_intent = IntentMode(pa[7:-1].strip().lower())
                a_fact = builder.solved_expr(act_nid) if act_nid is not None else None
                a_type = a_fact.type_expr if a_fact is not None else NoTypeExpr()
                a_rank = a_fact.rank if a_fact is not None else 0
                a_ref_id = builder.ref_id_for_node(act_nid) if act_nid is not None else None
                a_bref = references.get(a_ref_id) if a_ref_id is not None else None
                a_eid = (
                    next(
                        (
                            tc.value for tc in a_bref.targets.cases
                            if arena.satisfiable(arena.and_(ov_guard, tc.guard)) is not Proof.NO
                        ),
                        None,
                    )
                    if a_bref is not None
                    else None
                )
                a_decls = builder.bound_declarations(a_eid) if a_eid is not None else ()
                a_syn_ov = builder.source_node(act_nid) if act_nid is not None and builder.has_source_node(act_nid) else None
                a_tag_ov = str(a_syn_ov.node_id.structural_path[1]) if a_syn_ov is not None and len(a_syn_ov.node_id.structural_path) > 1 else ""
                if a_syn_ov is not None and a_tag_ov in ("MemberAccess", "MemberArrayRef"):
                    tgt_mf_ov = source_single_field(a_syn_ov, "target")
                    mem_ms_ov = source_scalar_str(a_syn_ov, "member").strip().lower()
                    tgt_mfact_ov = builder.solved_expr(tgt_mf_ov.node_id) if isinstance(tgt_mf_ov, SourceChild) else None
                    if tgt_mfact_ov is not None and isinstance(tgt_mfact_ov.type_expr, DerivedTypeExpr) and mem_ms_ov:
                        dt_m_ov = builder.derived_type_for_id(tgt_mfact_ov.type_expr.type_id)
                        comp_m_ov = next((m for m in dt_m_ov.members if m.name == mem_ms_ov), None) if dt_m_ov is not None else None
                        if comp_m_ov is None:
                            for _ag_m_ov, anc_m_ov in builder.derived_type_ancestors(tgt_mfact_ov.type_expr.type_id, ov_guard):
                                comp_m_ov = next((m for m in anc_m_ov.members if m.name == mem_ms_ov), None)
                                if comp_m_ov is not None:
                                    break
                        if comp_m_ov is not None:
                            cdecls_m_ov = builder.bound_declarations(comp_m_ov.entity_id)
                            if cdecls_m_ov:
                                a_decls = cdecls_m_ov
                a_role = next(
                    (
                        rc.value for ad in a_decls for rc in ad.role.cases
                        if arena.satisfiable(arena.and_(ov_guard, rc.guard)) is not Proof.NO
                    ),
                    None,
                )
                a_par_ov = bool(a_syn_ov is not None and source_scalar_bool(a_syn_ov, "parenthesized", False))
                a_bref_is_data_ov = bool(
                    a_bref is not None
                    and any(tc.value.kind is EntityKind.DATA for tc in a_bref.targets.cases)
                    and not (a_role is not None and (a_role.entity_kind is EntityKind.PROCEDURE or a_role.external))
                )
                a_is_call_ov = (
                    (a_tag_ov == "FunctionCall" and not a_bref_is_data_ov)
                    or (act_nid is not None and builder.call_override(act_nid) is not None)
                )
                a_definable_ov = bool(
                    (
                        a_bref is not None
                        or (act_nid == ov.passed_obj_node and a_tag_ov == "Identifier")
                    )
                    and not a_is_call_ov
                    and not a_par_ov
                    and not (
                        a_role is not None
                        and (
                            a_role.parameter
                            or (a_role.intent is IntentMode.IN and not a_role.pointer)
                        )
                    )
                )
                has_elem_via_subs = bool(
                    ov.called_via_subscripts
                    and act_nid == ov.passed_obj_node
                    and all(":" not in sg for _si, sgs in ov.called_via_subscripts for sg in sgs)
                )
                if has_elem_via_subs:
                    a_rank = 0
                    act_via_tag = (
                        str(builder.source_node(act_nid).node_id.structural_path[1])
                        if act_nid is not None and builder.has_source_node(act_nid)
                        and len(builder.source_node(act_nid).node_id.structural_path) > 1
                        else ""
                    )
                    base_arr_indexed = any(si == 0 for si, _ in ov.called_via_subscripts) and act_via_tag == "Identifier"
                    a_is_desc = bool(
                        (not base_arr_indexed and a_role and (a_role.allocatable or a_role.pointer or a_role.polymorphic))
                        or isinstance(a_type, UnlimitedPolymorphicTypeExpr)
                        or (isinstance(a_type, DerivedTypeExpr) and a_type.polymorphic)
                        or (formal_s is not None and formal_s.representation is PassingKind.DESCRIPTOR and isinstance(a_type, DerivedTypeExpr) and a_type.polymorphic)
                    )
                else:
                    a_is_desc = bool(
                        (
                            a_tag_ov in ("Identifier", "MemberAccess")
                            and a_role
                            and (a_role.allocatable or a_role.pointer or a_role.polymorphic)
                        )
                        or isinstance(a_type, UnlimitedPolymorphicTypeExpr)
                        or (isinstance(a_type, DerivedTypeExpr) and a_type.polymorphic)
                        or (formal_s is not None and formal_s.representation is PassingKind.DESCRIPTOR and isinstance(a_type, DerivedTypeExpr) and a_type.polymorphic)
                    )
                d_decls = builder.bound_declarations(d_ent) if isinstance(d_ent, EntityID) else ()
                if (
                    any(
                        rc.value.polymorphic
                        for dd in d_decls
                        for rc in dd.role.cases
                        if arena.satisfiable(arena.and_(ov_guard, rc.guard)) is not Proof.NO
                    )
                    and isinstance(d_type, DerivedTypeExpr)
                    and not d_type.polymorphic
                ):
                    d_type = replace(d_type, polymorphic=True)
                d_shape = next(
                    (
                        sc.value
                        for dd in d_decls
                        for sc in dd.shape.cases
                        if arena.satisfiable(arena.and_(ov_guard, sc.guard)) is not Proof.NO
                    ),
                    None,
                )
                ov_iface_dims_r = (
                    ov.iface_proc.param_dims.get(ov_formal_names[pos], ())
                    if (ov.iface_proc is not None and pos < len(ov_formal_names))
                    else ()
                )
                d_rank = (
                    len(d_shape.dimensions)
                    if isinstance(d_shape, ShapeSpec)
                    else (len(ov_iface_dims_r) if ov_iface_dims_r else 0)
                )
                ov_iface_attrs_r = (
                    ov.iface_proc.param_attrs.get(ov_formal_names[pos], ())
                    if (ov.iface_proc is not None and pos < len(ov_formal_names))
                    else ()
                )
                ov_dummy_alloc_or_ptr = (
                    ("POINTER" in ov_iface_attrs_r or "ALLOCATABLE" in ov_iface_attrs_r)
                    or any(
                        rc.value.allocatable or rc.value.pointer
                        for dd in d_decls
                        for rc in dd.role.cases
                        if arena.satisfiable(arena.and_(ov_guard, rc.guard)) is not Proof.NO
                    )
                )
                ov_iface_is_opt = "OPTIONAL" in ov_iface_attrs_r
                ov_opt_src_default: EntityID | NoOptionalSource = (
                    a_eid
                    if (
                        a_eid is not None
                        and a_role is not None
                        and a_role.optional
                        and a_tag_ov == "Identifier"
                        and not a_par_ov
                        and ((formal_s is not None and formal_s.optional) or ov_iface_is_opt)
                    )
                    else NoOptionalSource()
                )
                ov_bind = ActualBinding(
                    act_nid if act_nid is not None else AbsentActual(),
                    d_ent,
                    pos,
                    a_par_ov,
                    False,
                    ov_opt_src_default,
                    bool(a_role and a_role.value),
                )
                ov_bindings.append(ov_bind)
                ov_dummy_cases: list[tuple[GuardID, Any, TypeExpr | NoTypeExpr]] = []
                if pos < len(ov_formal_groups) and ov_formal_groups[pos].cases:
                    for fc in ov_formal_groups[pos].cases:
                        if arena.satisfiable(arena.and_(ov_guard, fc.guard)) is Proof.NO:
                            continue
                        if fc.value.type.cases:
                            for type_case in fc.value.type.cases:
                                fg = arena.and_(fc.guard, type_case.guard)
                                if arena.satisfiable(arena.and_(ov_guard, fg)) is not Proof.NO:
                                    ov_dummy_cases.append((fg, fc.value, type_case.value))
                        else:
                            ov_dummy_cases.append((fc.guard, fc.value, NoTypeExpr()))
                if not ov_dummy_cases:
                    ov_dummy_cases = [(ov_guard, formal_s, d_type)]
                ov_actual_type_cases: list[tuple[GuardID, TypeExpr | NoTypeExpr]] = (
                    [(ac.guard, ac.value) for ac in a_fact.guarded_type.cases]
                    if a_fact is not None and a_fact.guarded_type is not None and a_fact.guarded_type.cases
                    else [(ac.guard, ac.value) for ad in a_decls for ac in ad.type.cases]
                    if a_decls
                    else [(ov_guard, a_type if a_type is not None else NoTypeExpr())]
                )
                ov_arg_cases: list[GuardedCase[ArgumentPlan]] = []
                ov_proc_actual = _classify_procedure_actual(act_nid, ov_guard)
                for dt_g, fc_slot, dt_val in ov_dummy_cases:
                    eff_dt_val = dt_val
                    if (
                        isinstance(eff_dt_val, DerivedTypeExpr)
                        and not eff_dt_val.polymorphic
                        and any(
                            rc.value.polymorphic
                            for dd in d_decls
                            for rc in dd.role.cases
                            if arena.satisfiable(arena.and_(ov_guard, dt_g, rc.guard)) is not Proof.NO
                        )
                    ):
                        eff_dt_val = replace(eff_dt_val, polymorphic=True)
                    eff_d_rep = fc_slot.representation if fc_slot is not None else d_rep
                    eff_d_intent = fc_slot.intent if fc_slot is not None else d_intent
                    eff_fc_opt = (fc_slot is not None and fc_slot.optional) or ov_iface_is_opt
                    eff_hidden_pres = bool(fc_slot and fc_slot.optional and fc_slot.value_mode)
                    eff_opt_src: EntityID | NoOptionalSource = (
                        a_eid
                        if (
                            a_eid is not None
                            and a_role is not None
                            and a_role.optional
                            and a_tag_ov == "Identifier"
                            and not a_par_ov
                            and eff_fc_opt
                        )
                        else NoOptionalSource()
                    )
                    eff_bind = (
                        ov_bind
                        if eff_opt_src == ov_bind.optional_source_entity
                        else replace(ov_bind, optional_source_entity=eff_opt_src)
                    )
                    eff_presence = (
                        PresenceRule.ABSENT_ACTUAL
                        if act_nid is None
                        else PresenceRule.OPTIONAL_FORWARD
                        if isinstance(eff_opt_src, EntityID)
                        else PresenceRule.OPTIONAL_PRESENCE
                        if eff_fc_opt
                        else PresenceRule.REQUIRED
                    )
                    for at_g, at_val in ov_actual_type_cases:
                        cg = arena.and_(ov_guard, arena.and_(dt_g, at_g))
                        if arena.satisfiable(cg) is Proof.NO:
                            continue
                        ov_arg_plan = ArgumentPlan(
                            actual_binding=eff_bind,
                            representation=eff_d_rep,
                            conversion=ConversionKind.NONE,
                            adaptation_steps=(),
                            prefix_actions=(),
                            expression_access=a_bref.access_plan_id if a_bref is not None else NoPlan(PlanFamily.ACCESS),
                            suffix_copyback=(),
                            temporary_lifetime=TemporaryLifetime.CALL,
                            presence=eff_presence,
                            dummy_type=eff_dt_val,
                            actual_type=at_val,
                            dummy_rank=d_rank,
                            actual_rank=a_rank,
                            dummy_intent=eff_d_intent,
                            actual_is_definable=a_definable_ov,
                            actual_is_noncontiguous=False,
                            actual_is_descriptor=a_is_desc,
                            actual_is_char_array=bool(
                                isinstance(at_val, IntrinsicTypeExpr)
                                and at_val.category is IntrinsicCategory.CHARACTER
                                and a_rank > 0
                            ),
                            actual_is_substring=False,
                            hidden_presence_needed=eff_hidden_pres,
                            hidden_char_len_needed=bool(
                                isinstance(eff_dt_val, IntrinsicTypeExpr)
                                and eff_dt_val.category is IntrinsicCategory.CHARACTER
                            ),
                            needs_char_pad_temp=False,
                            actual_is_section=False,
                            dummy_is_alloc_or_ptr=ov_dummy_alloc_or_ptr,
                            procedure_actual=ov_proc_actual,
                        )
                        ov_arg_cases.append(GuardedCase(cg, ov_arg_plan, (ov_node.origin,)))
                rem_guard = (
                    ov_guard
                    if not ov_arg_cases
                    else arena.and_(ov_guard, arena.not_(arena.or_(*(c.guard for c in ov_arg_cases))))
                )
                if arena.satisfiable(rem_guard) is not Proof.NO:
                    rem_fc_opt = (formal_s is not None and formal_s.optional) or ov_iface_is_opt
                    rem_presence = (
                        PresenceRule.ABSENT_ACTUAL
                        if act_nid is None
                        else PresenceRule.OPTIONAL_FORWARD
                        if isinstance(ov_opt_src_default, EntityID)
                        else PresenceRule.OPTIONAL_PRESENCE
                        if rem_fc_opt
                        else PresenceRule.REQUIRED
                    )
                    ov_arg_cases.append(
                        GuardedCase(
                            rem_guard,
                            ArgumentPlan(
                                actual_binding=ov_bind,
                                representation=d_rep,
                                conversion=ConversionKind.NONE,
                                adaptation_steps=(),
                                prefix_actions=(),
                                expression_access=a_bref.access_plan_id if a_bref is not None else NoPlan(PlanFamily.ACCESS),
                                suffix_copyback=(),
                                temporary_lifetime=TemporaryLifetime.CALL,
                                presence=rem_presence,
                                dummy_type=d_type,
                                actual_type=a_type if a_type is not None else NoTypeExpr(),
                                dummy_rank=d_rank,
                                actual_rank=a_rank,
                                dummy_intent=d_intent,
                                actual_is_definable=a_definable_ov,
                                actual_is_noncontiguous=False,
                                actual_is_descriptor=a_is_desc,
                                actual_is_char_array=bool(
                                    isinstance(a_type, IntrinsicTypeExpr)
                                    and a_type.category is IntrinsicCategory.CHARACTER
                                    and a_rank > 0
                                ),
                                actual_is_substring=False,
                                hidden_presence_needed=bool(formal_s and formal_s.optional and formal_s.value_mode),
                                hidden_char_len_needed=bool(
                                    isinstance(d_type, IntrinsicTypeExpr)
                                    and d_type.category is IntrinsicCategory.CHARACTER
                                ),
                                needs_char_pad_temp=False,
                                actual_is_section=False,
                                dummy_is_alloc_or_ptr=ov_dummy_alloc_or_ptr,
                                procedure_actual=ov_proc_actual,
                            ),
                            (ov_node.origin,),
                        )
                    )
                ov_slots.append(
                    make_guarded_value(
                        arena, ov_guard, tuple(ov_arg_cases),
                        kind=CoverageEvidenceKind.PLAN_CONSTRUCTION, input_ids=(ov_call_id,),
                    )
                )
            ov_target: BoundProcedureTarget | ExternalContract
            ov_deps: tuple[PlanID, ...]
            if ov.ppc_member is not None:
                ov_rlen, ov_rlen_expr = _resolve_iface_result_char_len(ov.iface_proc, builder, ov_guard)
                ov_target = ExternalContract(
                    LinkageKind.INTERNAL,
                    ov.ppc_member.name,
                    ov.ppc_member.entity_id,
                    iface_param_names=tuple(ov_formal_names),
                    iface_result_dims=ov.iface_proc.result_dims if ov.iface_proc is not None else (),
                    iface_result_char_len=ov_rlen_expr,
                )
                if ov_proc is not None and ov.target_unit is not None:
                    ov_result = next(
                        (
                            rc.value for rc in ov_proc.result.cases
                            if arena.satisfiable(arena.and_(ov_guard, rc.guard)) is not Proof.NO
                        ),
                        NoResult(),
                    )
                    ov_deps = (ov_proc.plan_id,)
                elif ov.iface_proc is not None and ov.iface_proc.return_type:
                    ip_rt = interface_type_str_to_expr(
                        ov.iface_proc.return_type,
                        char_len=ov_rlen,
                        builder=builder,
                        scope_id=ov.iface_proc.scope_id,
                        guard=ov_guard,
                    )
                    if ip_rt is not None:
                        ip_rt_gv = make_guarded_value(
                            arena, ov_guard, (GuardedCase(ov_guard, ip_rt, (ov_node.origin,)),),
                            kind=CoverageEvidenceKind.PLAN_CONSTRUCTION, input_ids=(ov_call_id,),
                        )
                        ip_rk = (
                            ResultKind.ARRAY_BUFFER
                            if ov.iface_proc.result_dims
                            else ResultKind.CHARACTER_BUFFER
                            if isinstance(ip_rt, IntrinsicTypeExpr) and ip_rt.category is IntrinsicCategory.CHARACTER
                            else ResultKind.VALUE
                        )
                        ip_res_attrs = {a.upper() for a in ov.iface_proc.result_attrs}
                        ov_result = ResultProtocol(
                            ip_rk,
                            ov.ppc_member.entity_id,
                            ip_rt_gv,
                            (),
                            is_allocatable="ALLOCATABLE" in ip_res_attrs,
                            is_pointer="POINTER" in ip_res_attrs,
                        )
                    else:
                        ov_result = NoResult()
                    ov_deps = ()
                elif ov.node_id == ov.ppc_expr_node and ov_node.node_id.structural_path[1] == "MemberArrayRef":
                    solved_ppc_f = builder.solved_expr(ov.node_id)
                    ppc_rt = solved_ppc_f.type_expr if solved_ppc_f is not None else None
                    if ppc_rt is not None:
                        ppc_rt_gv = make_guarded_value(
                            arena, ov_guard, (GuardedCase(ov_guard, ppc_rt, (ov_node.origin,)),),
                            kind=CoverageEvidenceKind.PLAN_CONSTRUCTION, input_ids=(ov_call_id,),
                        )
                        ppc_rk = (
                            ResultKind.CHARACTER_BUFFER
                            if isinstance(ppc_rt, IntrinsicTypeExpr) and ppc_rt.category is IntrinsicCategory.CHARACTER
                            else ResultKind.VALUE
                        )
                        ov_result = ResultProtocol(ppc_rk, ov.ppc_member.entity_id, ppc_rt_gv, ())
                    else:
                        ov_result = NoResult()
                    ov_deps = ()
                else:
                    ov_result = NoResult()
                    ov_deps = ()
            elif ov_proc is not None and ov.target_unit is not None and (ov_entry_eid is not None or ov.target_unit.proc_entity_id is not None):
                ov_proc_eid = ov_entry_eid if ov_entry_eid is not None else ov.target_unit.proc_entity_id
                assert ov_proc_eid is not None
                ov_target = BoundProcedureTarget(
                    ov_proc_eid, ov_proc.plan_id
                )
                ov_result = next(
                    (
                        rc.value for rc in ov_proc.result.cases
                        if arena.satisfiable(arena.and_(ov_guard, rc.guard)) is not Proof.NO
                    ),
                    NoResult(),
                )
                ov_deps = (ov_proc.plan_id,)
            else:
                ov_abi = (
                    ov.iface_proc.bind_c_name
                    if ov.iface_proc is not None and ov.iface_proc.bind_c_name
                    else (ctx.abi_target or DEFAULT_TARGET).mangle(
                        ov.binding.target if ov.binding is not None else "proc"
                    )
                )
                ov_target = ExternalContract(LinkageKind.FORTRAN_ABI, ov_abi, NoKnownProcedure())
                ov_result = NoResult()
                if ov.iface_proc is not None and ov.iface_proc.return_type:
                    dt_rt = interface_type_str_to_expr(
                        ov.iface_proc.return_type,
                        builder=builder,
                        scope_id=ov.iface_proc.scope_id,
                        guard=ov_guard,
                    )
                    if dt_rt is not None:
                        dt_rt_gv = make_guarded_value(
                            arena, ov_guard, (GuardedCase(ov_guard, dt_rt, (ov_node.origin,)),),
                            kind=CoverageEvidenceKind.PLAN_CONSTRUCTION, input_ids=(ov_call_id,),
                        )
                        dt_rk = (
                            ResultKind.ARRAY_BUFFER
                            if ov.iface_proc.result_dims
                            else ResultKind.CHARACTER_BUFFER
                            if isinstance(dt_rt, IntrinsicTypeExpr) and dt_rt.category is IntrinsicCategory.CHARACTER
                            else ResultKind.VALUE
                        )
                        dt_res_attrs = {a.upper() for a in ov.iface_proc.result_attrs}
                        ov_result = ResultProtocol(
                            dt_rk,
                            EntityID(EntityKind.PROCEDURE, ov.iface_proc.scope_id, ov.node_id, 0),
                            dt_rt_gv,
                            (),
                            is_allocatable="ALLOCATABLE" in dt_res_attrs,
                            is_pointer="POINTER" in dt_res_attrs,
                        )
                ov_deps = ()
            ov_dispatch = DispatchKind.DYNAMIC if ov.is_dynamic else DispatchKind.DIRECT
            ov_is_elem = bool(
                ((ov_proc is not None and ov_proc.is_elemental) or (ov.iface_proc is not None and ov.iface_proc.is_elemental))
                and any(
                    c.value.actual_rank > c.value.dummy_rank
                    for g in ov_slots
                    for c in g.cases
                )
            )
            ov_variant = CallVariant(
                ov_target,
                tuple(ov_bindings),
                (),
                NoPassedObject(),
                ov_result,
                ov_dispatch,
                ov_deps,
                NormalContinuation(),
                is_elemental_call=ov_is_elem,
                dynamic_binding_name=ov.binding.name.lower() if ov.binding is not None and ov.binding.name else "",
            )
            ov_plan = CallPlan(
                ov_call_id,
                ov_guard,
                make_guarded_value(
                    arena, ov_guard, (GuardedCase(ov_guard, ov_variant, (ov_node.origin,)),),
                    kind=CoverageEvidenceKind.PLAN_CONSTRUCTION, input_ids=(ov_call_id,),
                ),
                tuple(ov_slots),
                called_via_subscripts=ov.called_via_subscripts,
            )
            pending_call_plans.append((ov_call_id, ov_plan, ov.node_id))

        # Seal cross-TU FallbackSlotBudget on every ExternalContract with NoKnownProcedure
        ext_budget_max: dict[str, tuple[int, int]] = {}
        for _cid, cplan, _cnid in pending_call_plans:
            vis_count = len(cplan.argument_slots)
            len_count = sum(
                1 for sgv in cplan.argument_slots
                if any(ac.value.hidden_char_len_needed for ac in sgv.cases)
            )
            for vc in cplan.variant.cases:
                tgt = vc.value.target
                if isinstance(tgt, ExternalContract) and isinstance(tgt.known_procedure, NoKnownProcedure):
                    prev_v, prev_l = ext_budget_max.get(tgt.fixed_abi_name, (0, 0))
                    ext_budget_max[tgt.fixed_abi_name] = (max(prev_v, vis_count), max(prev_l, len_count))
        call_plan_nodes: set[NodeID] = set()
        for cid, cplan, cnid in pending_call_plans:
            new_vcases: list[GuardedCase[CallVariant]] = []
            changed = False
            for vc in cplan.variant.cases:
                tgt = vc.value.target
                if isinstance(tgt, ExternalContract) and isinstance(tgt.known_procedure, NoKnownProcedure):
                    mv, ml = ext_budget_max.get(tgt.fixed_abi_name, (0, 0))
                    budget = FallbackSlotBudget(mv, ml, vc.guard)
                    budget_gv = make_guarded_value(
                        arena, vc.guard, (GuardedCase(vc.guard, budget, vc.provenance),),
                        kind=CoverageEvidenceKind.PLAN_CONSTRUCTION, input_ids=(cid,),
                    )
                    new_tgt = replace(tgt, fallback_budget=budget_gv)
                    new_vcases.append(GuardedCase(vc.guard, replace(vc.value, target=new_tgt), vc.provenance))
                    changed = True
                else:
                    new_vcases.append(vc)
            final_plan = (
                replace(
                    cplan,
                    variant=make_guarded_value(
                        arena, cplan.guard, tuple(new_vcases),
                        kind=CoverageEvidenceKind.PLAN_CONSTRUCTION, input_ids=(cid,),
                    ),
                )
                if changed else cplan
            )
            builder.add_operation(cid, final_plan)
            builder.associate_node_record(cnid, cid)
            call_plans[cid] = final_plan
            op_index[cid] = final_plan
            call_plan_nodes.add(cnid)

        # Seal compact IntrinsicCallPlan for intrinsic FunctionCall nodes
        unit_scope_by_node = {u.unit_node_id: u.unit_scope for u in builder.units()}
        node_to_unit_scope: dict[NodeID, ScopeID] | None = None

        def _get_node_to_unit_scope() -> dict[NodeID, ScopeID]:
            nonlocal node_to_unit_scope
            if node_to_unit_scope is not None:
                return node_to_unit_scope
            node_to_unit_scope = {}
            _idx_stack: list[tuple[object, ScopeID]] = [
                (SourceChild(node_id=_u.unit_node_id), _u.unit_scope)
                for _u in builder.units()
                if _u.unit_node_id not in node_to_unit_scope
            ]
            while _idx_stack:
                val, cur_scope = _idx_stack.pop()
                if isinstance(val, SourceChild):
                    if not builder.has_source_node(val.node_id):
                        continue
                    next_scope = unit_scope_by_node.get(val.node_id, cur_scope)
                    node_to_unit_scope[val.node_id] = next_scope
                    _sn = builder.source_node(val.node_id)
                    for _fld in _sn.fields:
                        for _it in _fld.items:
                            _idx_stack.append((_it, next_scope))
                elif hasattr(val, "source_order"):
                    for _bi in getattr(val, "source_order"):
                        if hasattr(_bi, "child"):
                            _idx_stack.append((getattr(_bi, "child"), cur_scope))
                elif isinstance(val, SourceSequenceValue):
                    for _it in val.items:
                        _idx_stack.append((_it, cur_scope))
                elif isinstance(val, SourceChoice):
                    for _alt in val.alternatives:
                        for _it in _alt.items:
                            _idx_stack.append((_it, cur_scope))
                elif isinstance(val, SourceFieldValueChoice):
                    for _valt in val.alternatives:
                        _idx_stack.append((_valt.value, cur_scope))
                elif hasattr(val, "entries") and isinstance(getattr(val, "entries"), tuple):
                    for _ent in getattr(val, "entries"):
                        if hasattr(_ent, "value"):
                            _idx_stack.append((getattr(_ent, "value"), cur_scope))
            return node_to_unit_scope

        for nid, tgv in expr_type_map.items():
            if nid in call_plan_nodes or not builder.has_source_node(nid):
                continue
            snode = builder.source_node(nid)
            sp = snode.node_id.structural_path
            stag = str(sp[1]) if len(sp) > 1 else ""
            if stag != "FunctionCall":
                continue
            ref_id_ic = builder.ref_id_for_node(nid)
            if ref_id_ic is not None:
                bref_ic = references.get(ref_id_ic)
                if bref_ic is not None and any(
                    not (tc.value.kind is EntityKind.SYNTHETIC and not builder.bound_declarations(tc.value))
                    for tc in bref_ic.targets.cases
                ):
                    continue
            fn_name_ic = source_scalar_str(snode, "name").strip().upper()
            if not fn_name_ic:
                continue
            ic_guard = builder.node_guard(nid)
            ic_plan_id = PlanID(OperationID(nid, OperationKind.EXPRESSION, 1), PlanFamily.INTRINSIC_CALL)
            runtime_tgt = FORTRAN_INTRINSIC_TO_C.get(fn_name_ic, "")
            if not runtime_tgt and ref_id_ic is not None and bref_ic is not None:
                for _tc in bref_ic.targets.cases:
                    _im_spec = builder.intrinsic_module_entity(_tc.value)
                    if _im_spec is not None and _im_spec.cpp_runtime_ref:
                        runtime_tgt = _im_spec.cpp_runtime_ref
                        break
            if not runtime_tgt:
                _enc_scope = _get_node_to_unit_scope().get(nid)
                if _enc_scope is not None:
                    _mod_res = builder.resolve_name_in_scope(_enc_scope, fn_name_ic.lower(), ic_guard)
                    for _mc in _mod_res.cases:
                        _im_spec = builder.intrinsic_module_entity(_mc.entity_id)
                        if _im_spec is not None and _im_spec.cpp_runtime_ref:
                            runtime_tgt = _im_spec.cpp_runtime_ref
                            break
            ic_cases: list[GuardedCase[IntrinsicCallVariant]] = []
            sgv = expr_shape_map.get(nid)
            cgv = expr_const_map.get(nid)
            for act_guard, selected_acts in source_actual_variants(
                snode, arena, ic_guard, lambda child_id: builder.node_guard(child_id)
            ):
                act_list = tuple(IntrinsicActual(kw or "", anid) for kw, anid in selected_acts)
                for res_tc in tgv.cases:
                    g_res = arena.and_(act_guard, res_tc.guard)
                    if arena.satisfiable(g_res) is Proof.NO:
                        continue
                    res_shape: ShapeState = NoShape()
                    if sgv is not None:
                        for sc in sgv.cases:
                            if arena.satisfiable(arena.and_(g_res, sc.guard)) is not Proof.NO:
                                res_shape = sc.value
                                break
                    cval_ic: Any = NoDataConstValue()
                    if cgv is not None:
                        for cc in cgv.cases:
                            if arena.satisfiable(arena.and_(g_res, cc.guard)) is not Proof.NO:
                                cval_ic = cc.value
                                break
                    arg_t_list: list[TypeExpr | NoTypeExpr] = []
                    arg_s_list: list[ShapeState] = []
                    for _kw, anid in selected_acts:
                        at_gv = expr_type_map.get(anid)
                        at_v: TypeExpr | NoTypeExpr = NoTypeExpr()
                        if at_gv is not None:
                            for atc in at_gv.cases:
                                if arena.satisfiable(arena.and_(g_res, atc.guard)) is not Proof.NO:
                                    at_v = atc.value
                                    break
                        as_gv = expr_shape_map.get(anid)
                        as_v: ShapeState = NoShape()
                        if as_gv is not None:
                            for asc in as_gv.cases:
                                if arena.satisfiable(arena.and_(g_res, asc.guard)) is not Proof.NO:
                                    as_v = asc.value
                                    break
                        arg_t_list.append(at_v)
                        arg_s_list.append(as_v)
                    ic_cases.append(GuardedCase(
                        g_res,
                        IntrinsicCallVariant(
                            intrinsic_name=fn_name_ic,
                            runtime_target=runtime_tgt,
                            actuals=act_list,
                            arg_types=tuple(arg_t_list),
                            arg_shapes=tuple(arg_s_list),
                            result_type=res_tc.value,
                            result_shape=res_shape,
                            const_value=cval_ic,
                        ),
                        (snode.origin,),
                    ))
            if ic_cases:
                ic_plan = IntrinsicCallPlan(
                    plan_id=ic_plan_id,
                    guard=ic_guard,
                    variant=make_guarded_value(
                        arena, ic_guard, tuple(ic_cases),
                        kind=CoverageEvidenceKind.PLAN_CONSTRUCTION, input_ids=(ic_plan_id,),
                    ),
                )
                builder.add_operation(ic_plan_id, ic_plan)
                builder.associate_node_record(nid, ic_plan_id)
                op_index[ic_plan_id] = ic_plan

        user_call_nodes_by_scope: dict[ScopeID, set[NodeID]] = {}
        for _c in builder.calls():
            if not _c.is_subroutine_call:
                _rp = builder.resolve_contained_or_external_procedure(_c.scope_id, _c.callee_name)
                if _rp is not None and _rp.proc_entity_id is not None:
                    user_call_nodes_by_scope.setdefault(_c.scope_id, set()).add(_c.node_id)

        _DT_EDIT_RE = re.compile(
            r"(?i)(?<![A-Z0-9_])DT(?:'([^']*)'|\"([^\"]*)\")?(?=\s*(?:[,)/(:]|$))"
        )
        _module_name_by_scope: dict[ScopeID, str] = {
            u.unit_scope: u.name.lower()
            for u in builder.units()
            if u.unit_kind == "Module" and u.name
        }
        _unit_by_proc_eid = {
            u.proc_entity_id: u
            for u in builder.units()
            if u.proc_entity_id is not None
        }
        _unit_by_parent_name = {
            (u.unit_scope.parent, u.name.lower()): u
            for u in builder.units()
            if u.unit_kind in ("Subroutine", "Function") and u.name
        }

        def _module_name_for_scope(sc: ScopeID) -> str:
            cur: ScopeID | None = sc
            seen_sc: set[ScopeID] = set()
            while cur is not None and cur not in seen_sc:
                seen_sc.add(cur)
                if cur in _module_name_by_scope:
                    return _module_name_by_scope[cur]
                cur = builder.parent_scope_of(cur)
            return ""

        def _dtio_type_matches(
            item_tid: TypeID,
            dtv_tid: TypeID | None,
            dtv_poly: bool,
            guard: GuardID,
        ) -> bool:
            if dtv_tid is None:
                return False
            if item_tid == dtv_tid:
                return True
            if dtv_poly:
                return any(
                    anc_dt.type_id == dtv_tid
                    for _ag, anc_dt in builder.derived_type_ancestors(item_tid, guard)
                )
            return False

        def _dtio_proc_dummy_info(
            proc_name: str,
            search_scope: ScopeID,
            guard: GuardID,
            iface_proc: CollectedInterfaceProcedure | None = None,
        ) -> tuple[EntityID | None, str, TypeID | None, bool]:
            low_p = proc_name.strip().lower()
            pu = builder.resolve_procedure_unit(search_scope, low_p)
            if pu is None:
                pu = _unit_by_parent_name.get((search_scope, low_p))
            if pu is None:
                for rcp in builder.resolve_name_in_scope(search_scope, low_p, guard).cases:
                    if arena.satisfiable(arena.and_(guard, rcp.guard)) is not Proof.NO:
                        cand_pu = _unit_by_proc_eid.get(rcp.entity_id)
                        if cand_pu is not None:
                            pu = cand_pu
                            break
            if pu is not None:
                mod_n = _module_name_for_scope(pu.unit_scope)
                dtv_tid: TypeID | None = None
                dtv_poly = False
                if pu.dummy_names:
                    res0 = builder.resolve_name_in_scope(pu.unit_scope, pu.dummy_names[0], guard)
                    for rc0 in res0.cases:
                        if arena.satisfiable(arena.and_(guard, rc0.guard)) is Proof.NO:
                            continue
                        for bd0 in builder.bound_declarations(rc0.entity_id):
                            for tc0 in bd0.type.cases:
                                if (
                                    isinstance(tc0.value, DerivedTypeExpr)
                                    and arena.satisfiable(arena.and_(guard, rc0.guard, tc0.guard)) is not Proof.NO
                                ):
                                    dtv_tid = tc0.value.type_id
                                    dtv_poly = tc0.value.polymorphic
                                    break
                            if dtv_tid is not None:
                                break
                        if dtv_tid is not None:
                            break
                return pu.proc_entity_id, mod_n, dtv_tid, dtv_poly
            proc_eid: EntityID | None = None
            res_p = builder.resolve_name_in_scope(search_scope, low_p, guard)
            for rcp in res_p.cases:
                if arena.satisfiable(arena.and_(guard, rcp.guard)) is not Proof.NO:
                    proc_eid = rcp.entity_id
                    break
            mod_n = _module_name_for_scope(search_scope)
            if iface_proc is not None and iface_proc.param_names:
                mod_n = _module_name_for_scope(iface_proc.scope_id) or mod_n
                p0_name = iface_proc.param_names[0]
                raw_t0 = normalize_derived_type_spelling(iface_proc.param_types.get(p0_name, ""))
                up0 = raw_t0.upper()
                dtv_poly = up0.startswith("CLASS(")
                dtv_tid_i: TypeID | None = None
                if (up0.startswith("TYPE(") or up0.startswith("CLASS(")) and raw_t0.endswith(")"):
                    inner0 = raw_t0[raw_t0.find("(") + 1 : -1].strip()
                    if inner0 and inner0 != "*":
                        dt_i = builder.resolve_derived_type_in_scope(iface_proc.scope_id, inner0, guard)
                        if dt_i is not None:
                            dtv_tid_i = dt_i.type_id
                return proc_eid, mod_n, dtv_tid_i, dtv_poly
            return proc_eid, mod_n, None, False

        def _is_scalar_dt_ptr_or_alloc(item_nid: NodeID, item_rank: int, item_t: DerivedTypeExpr, guard: GuardID) -> bool:
            if item_rank != 0 or item_t.polymorphic:
                return False
            op_id_e = PlanID(OperationID(item_nid, OperationKind.EXPRESSION, 0), PlanFamily.ACCESS)
            ap = op_index.get(op_id_e)
            if isinstance(ap, AccessPlan):
                cpath = next(
                    (c.value for c in ap.component_path.cases if arena.satisfiable(arena.and_(guard, c.guard)) is not Proof.NO),
                    (),
                )
                target_eid: EntityID | None = cpath[-1] if cpath else next(
                    (c.value for c in ap.entity.cases if arena.satisfiable(arena.and_(guard, c.guard)) is not Proof.NO),
                    None,
                )
                if target_eid is not None:
                    for bd in builder.bound_declarations(target_eid):
                        for rc in bd.role.cases:
                            if arena.satisfiable(arena.and_(guard, rc.guard)) is not Proof.NO:
                                return bool(rc.value.pointer or rc.value.allocatable)
            return False

        def _decode_fmt_literal(raw_lit: str) -> str:
            s = raw_lit.strip()
            if len(s) >= 2 and s[0] == s[-1] and s[0] in ("'", '"'):
                q = s[0]
                return s[1:-1].replace(q + q, q)
            return s

        for unit in builder.units():
            if builder.is_external_file(unit.unit_node_id.origin.file_id):
                continue
            unit_node = builder.source_node(unit.unit_node_id)
            stmt_ids: list[NodeID] = []
            for phase, top_child_id in iter_unit_body_nodes(builder, unit_node):
                if phase not in (SourceUnitBodyPhase.EXECUTION, SourceUnitBodyPhase.GUARDED):
                    continue
                stmt_ids.extend(iter_source_nested_stmt_ids(
                    SourceChild(top_child_id),
                    lambda nid: builder.source_node(nid) if builder.has_source_node(nid) else None,
                ))
            for child_id in stmt_ids:
                stmt = builder.source_node(child_id)
                if stmt.kind is not SourceNodeKind.IO_STATEMENT:
                    continue
                stmt_guard = builder.node_guard(child_id)
                io_type = source_scalar_str(stmt, "io_type").strip().upper()
                _IO_DIRS = {
                    "READ": IODirection.READ,
                    "WRITE": IODirection.WRITE,
                    "PRINT": IODirection.WRITE,
                    "TYPE": IODirection.WRITE,
                    "OPEN": IODirection.OPEN,
                    "CLOSE": IODirection.CLOSE,
                    "INQUIRE": IODirection.INQUIRE,
                    "REWIND": IODirection.POSITION,
                    "BACKSPACE": IODirection.POSITION,
                    "ENDFILE": IODirection.POSITION,
                    "FLUSH": IODirection.OTHER,
                }
                if io_type not in _IO_DIRS:
                    err = builder.mark_unsupported(
                        CellKey(child_id, "R7", "io_kind"),
                        "R7",
                        f"I/O statement '{io_type}' is not supported",
                        child_id,
                    ).error
                    dc.error("E_UNSUP", str(err))
                    continue

                unit_f = source_single_field(stmt, "unit")
                if io_type in ("PRINT", "TYPE"):
                    unit_spec = "*"
                elif isinstance(unit_f, SourceScalarValue) and isinstance(unit_f.value, int) and not isinstance(unit_f.value, bool):
                    unit_spec = str(unit_f.value)
                else:
                    unit_spec = source_scalar_str(stmt, "unit", "*").strip()
                norm_unit = "5" if (io_type == "READ" and unit_spec in ("", "*")) else ("6" if unit_spec in ("", "*") else unit_spec)

                fmt_label = source_scalar_int(stmt, "fmt_label", 0)
                fmt_expr_f = source_single_field(stmt, "fmt_expr")
                raw_fmt = source_scalar_str(stmt, "fmt", "").strip()
                resolved_fmt_text = ""
                if fmt_label == 0 and isinstance(fmt_expr_f, SourceChild) and builder.has_source_node(fmt_expr_f.node_id):
                    fn_lbl_src = builder.source_node(fmt_expr_f.node_id)
                    fn_lbl_sp = fn_lbl_src.node_id.structural_path
                    if (
                        len(fn_lbl_sp) > 1
                        and str(fn_lbl_sp[1]) == "Literal"
                        and source_scalar_str(fn_lbl_src, "lit_type").strip().upper() == "INTEGER"
                    ):
                        cand_lbl = source_scalar_int(fn_lbl_src, "value", 0)
                        if cand_lbl <= 0:
                            lit_s = source_scalar_str(fn_lbl_src, "literal").strip()
                            cand_lbl = int(lit_s) if lit_s.isdigit() else 0
                        if cand_lbl > 0 and any(
                                fr.label == cand_lbl
                                and arena.satisfiable(arena.and_(stmt_guard, fr.guard)) is not Proof.NO
                                for fr in builder.format_records_for_scope(unit.unit_scope)
                            ):
                                fmt_label = cand_lbl
                is_list_directed = raw_fmt in ("", "*") and fmt_label == 0 and not isinstance(fmt_expr_f, SourceChild)
                if fmt_label > 0:
                    fmt_rec = next(
                        (
                            fr for fr in builder.format_records_for_scope(unit.unit_scope)
                            if fr.label == fmt_label
                            and arena.satisfiable(arena.and_(stmt_guard, fr.guard)) is not Proof.NO
                        ),
                        None,
                    )
                    if fmt_rec is None:
                        dc.error("E_UNBOUND", f"FORMAT label {fmt_label} not found in scope")
                        continue
                    resolved_fmt_text = fmt_rec.format_string
                    fmt_src: Any = LabelFormat(label=EntityID(EntityKind.SYNTHETIC, unit.unit_scope, fmt_rec.node_id, 0))
                elif isinstance(fmt_expr_f, SourceChild):
                    ref_f = builder.ref_id_for_node(fmt_expr_f.node_id)
                    fmt_src = (
                        ExpressionFormat(reference=ref_f)
                        if ref_f is not None
                        else LiteralFormat(source_node=fmt_expr_f.node_id)
                    )
                elif raw_fmt in ("", "*"):
                    fmt_src = ListDirectedFormat()
                else:
                    fmt_src = LiteralFormat(source_node=child_id)

                nml_group = source_scalar_str(stmt, "nml_group").strip().lower()
                resolved_nml_group = nml_group
                if not nml_group and fmt_label == 0 and isinstance(fmt_expr_f, SourceChild) and builder.has_source_node(fmt_expr_f.node_id):
                    fn_src = builder.source_node(fmt_expr_f.node_id)
                    f_sp = fn_src.node_id.structural_path
                    f_tag = str(f_sp[1]) if len(f_sp) > 1 else ""
                    if f_tag == "Identifier":
                        cand_nml = (
                            source_scalar_str(fn_src, "name") or source_scalar_str(fn_src, "base_name")
                        ).strip().lower()
                        if cand_nml and any(
                            arena.satisfiable(arena.and_(stmt_guard, nr.guard)) is not Proof.NO
                            for nr in builder.visible_namelist_records(unit.unit_scope, cand_nml)
                        ):
                            nml_group = cand_nml
                            resolved_nml_group = cand_nml
                            fmt_src = ListDirectedFormat()
                nml_entities: list[GuardedValue[EntityID]] = []
                if nml_group:
                    nml_recs = [
                        nr for nr in builder.visible_namelist_records(unit.unit_scope, nml_group)
                        if nr.group_name == nml_group
                        and arena.satisfiable(arena.and_(stmt_guard, nr.guard)) is not Proof.NO
                    ]
                    if not nml_recs:
                        dc.error("E_UNBOUND", f"NAMELIST /{nml_group}/ not found in scope")
                        continue
                    seen_nml_names: set[str] = set()
                    for nrec in nml_recs:
                        for mname in nrec.member_names:
                            if mname in seen_nml_names:
                                continue
                            seen_nml_names.add(mname)
                            resolved_gv = builder.resolve_name_in_scope(unit.unit_scope, mname, stmt_guard)
                            for rc in resolved_gv.cases:
                                og = arena.and_(stmt_guard, rc.guard)
                                if arena.satisfiable(og) is not Proof.NO:
                                    nml_entities.append(
                                        make_guarded_value(
                                            arena,
                                            og,
                                            (GuardedCase(og, rc.entity_id, (nrec.origin,)),),
                                            kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                                            input_ids=(rc.entity_id,),
                                        )
                                    )
                                    break

                user_call_nodes = user_call_nodes_by_scope.get(unit.unit_scope, set())
                has_internal_file = (
                    isinstance(source_single_field(stmt, "internal_file"), SourceChild)
                    or bool(source_scalar_str(stmt, "internal_file"))
                )
                if not has_internal_file and isinstance(unit_f, SourceChild):
                    u_se = builder.solved_expr(unit_f.node_id)
                    if u_se is not None and u_se.guarded_type is not None:
                        has_internal_file = any(
                            isinstance(tc.value, IntrinsicTypeExpr)
                            and tc.value.category is IntrinsicCategory.CHARACTER
                            for tc in u_se.guarded_type.cases
                        )
                flat_io_children = flatten_io_group_node_ids(
                    source_field(stmt, "io_list"),
                    lambda nid: builder.source_node(nid) if builder.has_source_node(nid) else None,
                    lambda nid: (
                        (se := builder.solved_expr(nid)) is not None and se.const_value is not None
                    ),
                )

                def _is_direct_user_func_call(nid_c: NodeID) -> bool:
                    if not builder.has_source_node(nid_c):
                        return False
                    cn = builder.source_node(nid_c)
                    ctag = str(cn.node_id.structural_path[1]) if len(cn.node_id.structural_path) > 1 else ""
                    return ctag == "FunctionCall" and nid_c in user_call_nodes

                item_nodes: list[NodeID] = []
                io_items: list[GuardedCase[IOItem]] = []
                item_op_plans: list[PlanID] = []
                is_input_io = io_type == "READ"
                hoisted_indices: list[int] = (
                    [0]
                    if (
                        not is_input_io
                        and not has_internal_file
                        and len(flat_io_children) == 1
                        and _is_direct_user_func_call(flat_io_children[0])
                    )
                    else []
                )
                for idx, item_nid in enumerate(flat_io_children):
                    item_nodes.append(item_nid)
                    item_op = PlanID(
                        OperationID(item_nid, OperationKind.IO, idx),
                        PlanFamily.ACCESS,
                    )
                    ref_id = builder.ref_id_for_node(item_nid)
                    if ref_id is not None:
                        item_op_id = PlanID(
                            OperationID(item_nid, OperationKind.EXPRESSION, 0),
                            PlanFamily.ACCESS,
                        )
                        item_op_plans.append(item_op_id)
                        io_items.append(
                            GuardedCase(
                                stmt_guard,
                                IOItem(reference=ref_id, access_plan=item_op_id, is_input=is_input_io),
                                (stmt.origin,),
                            )
                        )
                    else:
                        item_op_plans.append(item_op)

                op_id = OperationID(child_id, OperationKind.IO, 0)
                plan_id = PlanID(op_id, PlanFamily.IO)
                unit_ctrl = IOControl(kind=IOControlKind.UNIT, value=IOLiteralControl(literal=child_id))
                fmt_ctrl = IOControl(kind=IOControlKind.FORMAT, value=IOLiteralControl(literal=child_id))
                ctrl_cases = (
                    GuardedCase(stmt_guard, unit_ctrl, (stmt.origin,)),
                    GuardedCase(stmt_guard, fmt_ctrl, (stmt.origin,)),
                )
                controls_gv = (
                    make_guarded_value(
                        arena,
                        stmt_guard,
                        (ctrl_cases[0],),
                        kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                        input_ids=(plan_id,),
                    ),
                    make_guarded_value(
                        arena,
                        stmt_guard,
                        (ctrl_cases[1],),
                        kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                        input_ids=(plan_id,),
                    ),
                )
                items_gv = tuple(
                    make_guarded_value(
                        arena,
                        stmt_guard,
                        (icase,),
                        kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                        input_ids=(plan_id,),
                    )
                    for icase in io_items
                )
                fmt_gv = make_guarded_value(
                    arena,
                    stmt_guard,
                    (GuardedCase(stmt_guard, fmt_src, (stmt.origin,)),),
                    kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                    input_ids=(plan_id,),
                )
                extra_char_specs: list[tuple[str, str, EntityID | NoIOEntity]] = []
                from src.hir.semantic_builder import extract_io_stmt_keyword_specs
                from src.passes.declaration_collect import _event_tokens_for_span
                for sp_k, (sp_is_lit, sp_val) in extract_io_stmt_keyword_specs(builder, stmt).items():
                    if isinstance(source_single_field(stmt, sp_k), SourceChild) or source_scalar_str(stmt, sp_k).strip():
                        continue
                    if sp_is_lit:
                        extra_char_specs.append((sp_k, sp_val, NoIOEntity()))
                    elif sp_val:
                        sp_eid: EntityID | None = None
                        for sp_rc in builder.resolve_name_in_scope(unit.unit_scope, sp_val, stmt_guard).cases:
                            if arena.satisfiable(arena.and_(stmt_guard, sp_rc.guard)) is not Proof.NO:
                                sp_eid = sp_rc.entity_id
                                break
                        extra_char_specs.append((sp_k, sp_val, sp_eid if sp_eid is not None else NoIOEntity()))

                dtio_items_list: list[DtioItemPlan] = []
                err_lbl_io = source_scalar_int(stmt, "err_label", 0)
                end_lbl_io = source_scalar_int(stmt, "end_label", 0)
                has_rec_io = (
                    isinstance(source_single_field(stmt, "rec"), SourceChild)
                    or bool(source_scalar_str(stmt, "rec", "").strip())
                )
                has_pos_io = (
                    isinstance(source_single_field(stmt, "pos"), SourceChild)
                    or bool(source_scalar_str(stmt, "pos", "").strip())
                )
                if (
                    io_type in ("WRITE", "PRINT", "TYPE", "READ")
                    and not nml_group
                    and not err_lbl_io
                    and not end_lbl_io
                    and not has_rec_io
                    and not has_pos_io
                ):
                    fmt_expr_is_lit = False
                    lit_fmt_str = ""
                    if resolved_fmt_text:
                        lit_fmt_str = resolved_fmt_text
                    elif isinstance(fmt_expr_f, SourceChild) and builder.has_source_node(fmt_expr_f.node_id):
                        fn_s = builder.source_node(fmt_expr_f.node_id)
                        fn_sp_s = fn_s.node_id.structural_path
                        if (
                            len(fn_sp_s) > 1
                            and fn_sp_s[1] == "Literal"
                            and source_scalar_str(fn_s, "lit_type").strip().upper() in ("CHARACTER", "STRING")
                        ):
                            fmt_expr_is_lit = True
                            lit_fmt_str = _decode_fmt_literal(source_scalar_str(fn_s, "literal"))
                    elif raw_fmt and raw_fmt != "*":
                        lit_fmt_str = _decode_fmt_literal(raw_fmt)

                    is_runtime_fmt = isinstance(fmt_expr_f, SourceChild) and not fmt_expr_is_lit
                    is_unformatted_io = (
                        io_type in ("WRITE", "READ")
                        and not isinstance(fmt_expr_f, SourceChild)
                        and not resolved_fmt_text
                        and raw_fmt == ""
                        and unit_spec not in ("", "*", "5", "6")
                        and not has_internal_file
                    )
                    dtio_iotype: str | None = None
                    if not is_runtime_fmt:
                        if is_unformatted_io:
                            dtio_iotype = "UNFORMATTED"
                        elif (raw_fmt == "*" and not resolved_fmt_text and not isinstance(fmt_expr_f, SourceChild)) or (
                            not raw_fmt and not resolved_fmt_text and not isinstance(fmt_expr_f, SourceChild) and not is_unformatted_io
                        ):
                            dtio_iotype = "LISTDIRECTED"
                        elif lit_fmt_str:
                            m_dt = _DT_EDIT_RE.search(lit_fmt_str)
                            if m_dt is not None:
                                dtio_iotype = "DT" + (m_dt.group(1) or m_dt.group(2) or "")

                    if dtio_iotype is not None:
                        gen_kw = "read" if io_type == "READ" else "write"
                        form_kw = "unformatted" if is_unformatted_io else "formatted"
                        for idx_d, item_nid_d in enumerate(item_nodes):
                            se_d = builder.solved_expr(item_nid_d)
                            if se_d is None:
                                continue
                            item_t_d = (
                                next(
                                    (
                                        tc.value
                                        for tc in se_d.guarded_type.cases
                                        if arena.satisfiable(arena.and_(stmt_guard, tc.guard)) is not Proof.NO
                                    ),
                                    se_d.type_expr,
                                )
                                if se_d.guarded_type is not None
                                else se_d.type_expr
                            )
                            if not isinstance(item_t_d, DerivedTypeExpr):
                                continue
                            item_rk_d = (
                                next(
                                    (
                                        rc.value
                                        for rc in se_d.guarded_rank.cases
                                        if arena.satisfiable(arena.and_(stmt_guard, rc.guard)) is not Proof.NO
                                    ),
                                    se_d.rank,
                                )
                                if se_d.guarded_rank is not None
                                else se_d.rank
                            )
                            matched_plan: DtioItemPlan | None = None
                            base_dt_d = builder.derived_type_for_id(item_t_d.type_id)
                            dt_chain_d = (
                                [(stmt_guard, base_dt_d)] if base_dt_d is not None else []
                            ) + list(builder.derived_type_ancestors(item_t_d.type_id, stmt_guard))
                            b_sym_dt: str | None = None
                            for cg_d, dt_rec_d in dt_chain_d:
                                for tb_d in dt_rec_d.bindings:
                                    if (
                                        tb_d.name == gen_kw
                                        and len(tb_d.generics) >= 2
                                        and tb_d.generics[0].lower() == form_kw
                                        and arena.satisfiable(arena.and_(cg_d, tb_d.guard)) is not Proof.NO
                                    ):
                                        b_sym_dt = tb_d.generics[1].lower()
                                        break
                                if b_sym_dt is not None:
                                    break
                            if b_sym_dt is not None:
                                impl_resolved = builder.resolve_type_binding(item_t_d.type_id, b_sym_dt, stmt_guard)
                                if impl_resolved is not None:
                                    impl_tb, impl_dt = impl_resolved
                                    if impl_tb.deferred:
                                        if item_t_d.polymorphic and impl_tb.iface:
                                            iproc_d = (
                                                builder.find_interface_proc(impl_dt.scope_id, impl_tb.iface)
                                                or builder.find_interface_proc(unit.unit_scope, impl_tb.iface)
                                            )
                                            if iproc_d is not None and iproc_d.param_names:
                                                p0_t = normalize_derived_type_spelling(
                                                    iproc_d.param_types.get(iproc_d.param_names[0], "")
                                                ).upper()
                                                matched_plan = DtioItemPlan(
                                                    item_index=idx_d,
                                                    proc_entity=NoDtioProcedure(),
                                                    proc_name="",
                                                    module_name="",
                                                    dispatch_binding=impl_tb.name.lower(),
                                                    dtv_is_polymorphic=p0_t.startswith("CLASS("),
                                                    item_is_polymorphic=True,
                                                    item_is_pointer_or_alloc_scalar=False,
                                                    item_rank=item_rk_d,
                                                    declared_type_id=item_t_d.type_id,
                                                    iotype=dtio_iotype,
                                                )
                                    else:
                                        spec_n = (impl_tb.target or impl_tb.name).lower()
                                        p_eid, p_mod, _dtv_t, dtv_poly = _dtio_proc_dummy_info(
                                            spec_n, impl_dt.scope_id, stmt_guard
                                        )
                                        if p_eid is None and impl_dt.scope_id != unit.unit_scope:
                                            p_eid, p_mod, _dtv_t, dtv_poly = _dtio_proc_dummy_info(
                                                spec_n, unit.unit_scope, stmt_guard
                                            )
                                        if not p_mod:
                                            p_mod = _module_name_for_scope(impl_dt.scope_id)
                                        matched_plan = DtioItemPlan(
                                            item_index=idx_d,
                                            proc_entity=p_eid if p_eid is not None else NoDtioProcedure(),
                                            proc_name=spec_n,
                                            module_name=p_mod,
                                            dispatch_binding="",
                                            dtv_is_polymorphic=dtv_poly,
                                            item_is_polymorphic=item_t_d.polymorphic,
                                            item_is_pointer_or_alloc_scalar=_is_scalar_dt_ptr_or_alloc(
                                                item_nid_d, item_rk_d, item_t_d, stmt_guard
                                            ),
                                            item_rank=item_rk_d,
                                            declared_type_id=item_t_d.type_id,
                                            iotype=dtio_iotype,
                                        )
                            if matched_plan is None:
                                cand_ifaces: list[tuple[CollectedInterfaceRecord, GuardID]] = [
                                    (ir, ir.guard)
                                    for ir in builder.interfaces_in_scope(unit.unit_scope)
                                    if ir.generic_name == gen_kw
                                ] + list(builder.visible_generics_in_scope(unit.unit_scope, gen_kw))
                                seen_iface_ids: set[NodeID] = set()
                                for irec, ig in cand_ifaces:
                                    if irec.node_id in seen_iface_ids:
                                        continue
                                    seen_iface_ids.add(irec.node_id)
                                    if arena.satisfiable(arena.and_(stmt_guard, ig)) is Proof.NO:
                                        continue
                                    hdr_toks = [t.lower() for t in _event_tokens_for_span(builder, irec.origin)]
                                    if hdr_toks and ("formatted" in hdr_toks or "unformatted" in hdr_toks):
                                        if form_kw not in hdr_toks:
                                            continue
                                    cand_names = list(irec.module_procedures)
                                    for cp in irec.procedures:
                                        if cp not in cand_names:
                                            cand_names.append(cp)
                                    for cp in cand_names:
                                        ep_d = next((e for e in irec.entries if e.proc_name == cp), None)
                                        p_eid, p_mod, dtv_tid, dtv_poly = _dtio_proc_dummy_info(
                                            cp, irec.scope_id, stmt_guard, iface_proc=ep_d
                                        )
                                        if _dtio_type_matches(item_t_d.type_id, dtv_tid, dtv_poly, stmt_guard):
                                            matched_plan = DtioItemPlan(
                                                item_index=idx_d,
                                                proc_entity=p_eid if p_eid is not None else NoDtioProcedure(),
                                                proc_name=cp.lower(),
                                                module_name=p_mod,
                                                dispatch_binding="",
                                                dtv_is_polymorphic=dtv_poly,
                                                item_is_polymorphic=item_t_d.polymorphic,
                                                item_is_pointer_or_alloc_scalar=_is_scalar_dt_ptr_or_alloc(
                                                    item_nid_d, item_rk_d, item_t_d, stmt_guard
                                                ),
                                                item_rank=item_rk_d,
                                                declared_type_id=item_t_d.type_id,
                                                iotype=dtio_iotype,
                                            )
                                            break
                                    if matched_plan is not None:
                                        break
                            if matched_plan is not None:
                                dtio_items_list.append(matched_plan)

                io_plan = IOPlan(
                    plan_id=plan_id,
                    guard=stmt_guard,
                    direction=_IO_DIRS[io_type],
                    controls=controls_gv,
                    items=items_gv,
                    format_source=fmt_gv,  # type: ignore[arg-type]
                    namelist_entities=tuple(nml_entities),
                    operation_plans=tuple(item_op_plans),
                    io_type=io_type,
                    resolved_format_text=resolved_fmt_text,
                    hoisted_item_indices=tuple(hoisted_indices),
                    resolved_nml_group=resolved_nml_group,
                    extra_char_specs=tuple(extra_char_specs),
                    dtio_items=tuple(dtio_items_list),
                )
                rec = WritePlanRecord(
                    plan_id=plan_id,
                    stmt_node_id=child_id,
                    guard=stmt_guard,
                    unit=norm_unit,
                    fmt=raw_fmt or "*",
                    is_list_directed=is_list_directed,
                    item_nodes=tuple(item_nodes),
                    io_plan=io_plan,
                )
                builder.add_write_plan(rec)
                builder.associate_node_record(child_id, plan_id)
                op_index[plan_id] = io_plan
                write_index[plan_id] = rec

        ctx.operation_plan_index = op_index
        ctx.call_plan_store = call_plans
        ctx.write_plan_index = write_index
        builder.freeze_domain("operations", stage_name="operation-plan", completed_pass=self.name)
        ctx.planned_program = StageToken("operation-plan", self.name, ("operations",))
        if dc.has_errors:
            return PassResult.failure(dc, partial_output=input_data)
        return PassResult.success(input_data, diagnostics=dc)
