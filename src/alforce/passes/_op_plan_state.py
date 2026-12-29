"""Shared mutable state and helpers for ``OperationPlanPass`` sub-modules."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from alforce.abi.target import AbiTarget
from alforce.hir.bound_program import BoundDeclaration
from alforce.hir.guards import GuardArena, Proof
from alforce.hir.semantic_builder import (
    CollectedInterfaceProcedure,
    SemanticBuilder,
    WritePlanRecord,
    source_field,
)
from alforce.hir.semantic_plans import (
    AccessPlan,
    CallPlan,
    HiddenSlot,
    HiddenSlotKind,
    IntrinsicCallPlan,
    IOPlan,
    LinkageKind,
    NoHiddenSource,
    NoProcedureActual,
    NoShape,
    ProcedureActualInfo,
    ProcedureActualKind,
    ProcedurePlan,
    ProcedureResult,
    ResultKind,
    ResultProtocol,
    ShapeForm,
    ShapeSpec,
    StatementFunctionPlan,
)
from alforce.hir.semantic_values import (
    AssumedCharacterLength,
    BoundReference,
    DeferredCharacterLength,
    DerivedTypeExpr,
    EntityID,
    EntityKind,
    GuardedCase,
    GuardedValue,
    GuardID,
    IntrinsicCategory,
    IntrinsicTypeExpr,
    NodeID,
    OriginID,
    PlanID,
    ReferenceID,
    ScopeID,
    SpecificationCharacterLength,
    TypeExpr,
    UnlimitedPolymorphicTypeExpr,
)
from alforce.hir.source_model import (
    SourceActual,
    SourceScalarValue,
    SourceSequenceValue,
)
from alforce.intrinsics import INTRINSIC_PROCEDURE_SIGNATURES
from alforce.passes.infrastructure import DiagnosticCollector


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


def classify_result_kind(
    typ_expr: TypeExpr | None,
    *,
    is_array_res: bool,
    res_is_alloc: bool,
    res_is_ptr: bool,
    res_is_poly: bool = False,
    use_internal_value: bool = False,
) -> ResultKind:
    """Map Fortran function result type/shape/attributes to its ABI ResultKind."""
    if use_internal_value:
        return ResultKind.VALUE
    eff_poly = (
        res_is_poly
        or isinstance(typ_expr, UnlimitedPolymorphicTypeExpr)
        or (isinstance(typ_expr, DerivedTypeExpr) and typ_expr.polymorphic)
    )
    if (
        not is_array_res
        and res_is_alloc
        and not res_is_ptr
        and not eff_poly
        and isinstance(typ_expr, IntrinsicTypeExpr)
        and typ_expr.category is IntrinsicCategory.CHARACTER
        and isinstance(typ_expr.character_length, DeferredCharacterLength)
    ):
        return ResultKind.DESCRIPTOR
    if (
        is_array_res
        and res_is_alloc
        and not res_is_ptr
        and not eff_poly
    ):
        return ResultKind.ALLOC_ARRAY_DESCRIPTOR
    if res_is_alloc or res_is_ptr or eff_poly:
        return ResultKind.VALUE
    if is_array_res:
        return ResultKind.ARRAY_BUFFER
    if isinstance(typ_expr, IntrinsicTypeExpr) and typ_expr.category is IntrinsicCategory.CHARACTER:
        return ResultKind.CHARACTER_BUFFER
    return ResultKind.VALUE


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
    kind = classify_result_kind(
        typ_match,
        is_array_res=is_array_res,
        res_is_alloc=res_is_alloc,
        res_is_ptr=res_is_ptr,
        res_is_poly=res_is_poly,
        use_internal_value=use_internal_value,
    )
    hidden: tuple[HiddenSlot, ...] = ()
    hidden_slot: HiddenSlot | None = None
    if kind in (ResultKind.ARRAY_BUFFER, ResultKind.CHARACTER_BUFFER, ResultKind.ALLOC_ARRAY_DESCRIPTOR):
        slot_kind = (
            HiddenSlotKind.ARRAY_RESULT
            if kind in (ResultKind.ARRAY_BUFFER, ResultKind.ALLOC_ARRAY_DESCRIPTOR)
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


@dataclass(frozen=True, slots=True)
class AssocBinding:
    """Lexical ASSOCIATE / SELECT TYPE binding visible at a call site."""

    name: str
    selector_node: NodeID
    parenthesized: bool
    prev: AssocBinding | None
    selector_env: AssocBinding | None
    is_select_construct: bool = False


@dataclass
class OperationPlanState:
    """Explicit state shared across the phases of ``OperationPlanPass.run``."""

    dc: DiagnosticCollector
    builder: SemanticBuilder
    arena: GuardArena
    true_guard: GuardID
    false_guard: GuardID
    decls_by_key: Any
    abi: AbiTarget
    expr_type_map: dict[NodeID, GuardedValue[TypeExpr]]
    expr_shape_map: dict[NodeID, GuardedValue[ShapeSpec | NoShape]]
    expr_const_map: dict[NodeID, GuardedValue[Any]]
    references: dict[ReferenceID, BoundReference]
    op_index: dict[PlanID, AccessPlan | CallPlan | IntrinsicCallPlan | IOPlan] = field(default_factory=dict)
    write_index: dict[PlanID, WritePlanRecord] = field(default_factory=dict)
    b_decls_cache: dict[EntityID, tuple[Any, ...]] = field(default_factory=dict)
    true_entity_info_cache: dict[EntityID, tuple[list[ShapeSpec], bool, bool]] = field(default_factory=dict)
    stmt_func_plans_by_key: dict[tuple[ScopeID, str], StatementFunctionPlan] = field(default_factory=dict)
    call_plans: dict[PlanID, CallPlan] = field(default_factory=dict)
    pending_call_plans: list[tuple[PlanID, CallPlan, NodeID]] = field(default_factory=list)
    proc_plans_by_eid: dict[EntityID, ProcedurePlan] = field(default_factory=dict)
    defined_abi_names: set[str] = field(default_factory=set)
    explicit_proc_entities: set[EntityID] = field(default_factory=set)
    proc_units_by_parent_name: dict[tuple[ScopeID | None, str], list[Any]] = field(default_factory=dict)
    invalid_subdomains_by_node: dict[NodeID, list[GuardID]] = field(default_factory=dict)
    call_plan_nodes: set[NodeID] = field(default_factory=set)
    call_assoc_env: dict[NodeID, AssocBinding] = field(default_factory=dict)

    def get_b_decls(self, eid: EntityID) -> tuple[Any, ...]:
        """Return cached bound declarations for *eid*."""
        cached = self.b_decls_cache.get(eid)
        if cached is None:
            cached = self.builder.bound_declarations(eid)
            self.b_decls_cache[eid] = cached
        return cached

    def expr_rank_for(self, nid: NodeID, g: GuardID) -> int:
        """Return the solved rank for expression *nid* under guard *g*."""
        sgv = self.expr_shape_map.get(nid)
        if sgv is None:
            return 0
        for sc in sgv.cases:
            if (g == self.true_guard and sc.guard == self.true_guard) or self.arena.satisfiable(
                self.arena.and_(g, sc.guard)
            ) is not Proof.NO:
                if isinstance(sc.value, ShapeSpec):
                    for rc in sc.value.rank.cases:
                        if (g == self.true_guard and rc.guard == self.true_guard) or self.arena.satisfiable(
                            self.arena.and_(g, rc.guard)
                        ) is not Proof.NO:
                            return rc.value
                return 0
        return 0

    def classify_procedure_actual(
        self,
        act_nid: NodeID | None,
        guard: GuardID,
    ) -> ProcedureActualInfo | NoProcedureActual:
        """Classify a call actual argument as a procedure actual if applicable."""
        builder = self.builder
        arena = self.arena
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
        act_bref = self.references.get(act_ref_id)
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
        pplan_act = self.proc_plans_by_eid.get(act_eid)
        if pplan_act is not None and pplan_act.linkage is LinkageKind.INTERNAL:
            return ProcedureActualInfo(
                ProcedureActualKind.INTERNAL_PROCEDURE, act_eid, "", False,
            )
        if pplan_act is not None:
            p_sym = pplan_act.fixed_abi_name
        else:
            p_sym = self.abi.mangle(builder.entity_name(act_eid))
        needs_fwd = p_sym not in self.defined_abi_names
        return ProcedureActualInfo(
            ProcedureActualKind.EXTERNAL_PROCEDURE, act_eid, p_sym, needs_fwd,
        )

    def source_actuals(self, node_id: NodeID) -> list[SourceActual]:
        """Extract all ``SourceActual`` items from a call node."""
        result: list[SourceActual] = []
        stack: list[object] = list(reversed(source_field(self.builder.source_node(node_id), "actuals")))
        while stack:
            item = stack.pop()
            if isinstance(item, SourceActual):
                result.append(item)
            elif isinstance(item, SourceSequenceValue):
                stack.extend(reversed(item.items))
        return result

    def alternate_labels(self, node_id: NodeID) -> tuple[int, ...]:
        """Extract alternate return labels from a call node."""
        labels: list[int] = []
        stack: list[object] = list(
            reversed(source_field(self.builder.source_node(node_id), "alternate_return_labels"))
        )
        while stack:
            item = stack.pop()
            if isinstance(item, SourceScalarValue) and isinstance(item.value, int):
                labels.append(item.value)
            elif isinstance(item, SourceSequenceValue):
                stack.extend(reversed(item.items))
        return tuple(labels)
