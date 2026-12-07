"""Procedure and statement-function plan construction for ``OperationPlanPass``."""

from __future__ import annotations

from typing import Any

from alforce.hir.guards import Proof
from alforce.hir.semantic_builder import make_guarded_value
from alforce.hir.semantic_plans import (
    FormalSlot,
    HiddenSlot,
    HiddenSlotKind,
    LinkageKind,
    NoResult,
    PassingKind,
    PresenceRule,
    ProcedurePlan,
    ProcedureResult,
    ShapeForm,
    ShapeSpec,
    StatementFunctionPlan,
)
from alforce.hir.semantic_values import (
    CoverageEvidenceKind,
    DeferredCharacterLength,
    DerivedTypeExpr,
    EntityID,
    GuardedCase,
    GuardID,
    IntrinsicCategory,
    IntrinsicTypeExpr,
    OperationID,
    OperationKind,
    PlanFamily,
    PlanID,
    UnlimitedPolymorphicTypeExpr,
)
from alforce.passes._op_plan_state import OperationPlanState, _result_protocol_case


def plan_procedures(state: OperationPlanState) -> None:
    """Build ``ProcedurePlan`` and ``StatementFunctionPlan`` records."""
    builder = state.builder
    arena = state.arena
    decls_by_key = state.decls_by_key
    abi = state.abi
    dc = state.dc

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
        proc_id = PlanID(
            OperationID(unit.unit_node_id, OperationKind.PROCEDURE, 0),
            PlanFamily.PROCEDURE,
        )

        def guarded(domain: GuardID, cases: Any, *, _pid: PlanID = proc_id) -> Any:
            return make_guarded_value(
                arena,
                domain,
                tuple(cases),
                kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                input_ids=(_pid,),
            )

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
                    passing = (
                        PassingKind.BY_VALUE if role.value
                        else PassingKind.DESCRIPTOR if descriptor
                        else PassingKind.BY_REFERENCE
                    )
                    slot = FormalSlot(
                        eid, position, passing, role.intent, role.optional,
                        role.value, PresenceRule.OPTIONAL_PRESENCE if role.optional
                        else PresenceRule.REQUIRED, decl.type, (),
                    )
                    slot_cases.append(GuardedCase(active, slot, (origin,)))
                    if role.optional and role.value:
                        optional_cases.append(GuardedCase(active, HiddenSlot(
                            HiddenSlotKind.OPTIONAL_PRESENCE, position, decl.type,
                            unit.dummy_node_ids[position]), (origin,)))
                    if not unit.is_bind_c:
                        for type_case in decl.type.cases:
                            g = arena.and_(active, type_case.guard)
                            if (
                                arena.satisfiable(g) is not Proof.NO
                                and isinstance(type_case.value, IntrinsicTypeExpr)
                                and type_case.value.category is IntrinsicCategory.CHARACTER
                                and not (
                                    (role.allocatable or role.pointer)
                                    and isinstance(type_case.value.character_length, DeferredCharacterLength)
                                )
                            ):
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
        proc_plan = ProcedurePlan(
            proc_id, unit.proc_entity_id, unit.unit_scope, unit_guard, entry_entity_gv,
            tuple(formal_slots), tuple(hidden_slots), (), guarded(unit_guard, result_cases),
            linkage, fixed_abi_name,
            alternate_return_count=unit.alt_return_count,
            module_name=mod_name,
            is_recursive_internal=is_rec_int,
            is_elemental=unit.is_elemental,
        )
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
                        desc = isinstance(sc.value, ShapeSpec) and any(
                            fm.value in (ShapeForm.ASSUMED_SHAPE, ShapeForm.ASSUMED_RANK) for fm in sc.value.form.cases
                        )
                        ps = (
                            PassingKind.BY_VALUE if rl.value
                            else PassingKind.DESCRIPTOR if desc
                            else PassingKind.BY_REFERENCE
                        )
                        eslot = FormalSlot(
                            eeid, pos, ps, rl.intent, rl.optional,
                            rl.value, PresenceRule.OPTIONAL_PRESENCE if rl.optional
                            else PresenceRule.REQUIRED, edecl.type, (),
                        )
                        e_slot_cases.append(GuardedCase(act, eslot, (origin,)))
                        if rl.optional and rl.value:
                            e_opt_cases.append(GuardedCase(act, HiddenSlot(
                                HiddenSlotKind.OPTIONAL_PRESENCE, pos, edecl.type,
                                ent.dummy_node_ids[pos]), (origin,)))
                        if not unit.is_bind_c:
                            for type_case in edecl.type.cases:
                                cg = arena.and_(act, type_case.guard)
                                if (
                                    arena.satisfiable(cg) is not Proof.NO
                                    and isinstance(type_case.value, IntrinsicTypeExpr)
                                    and type_case.value.category is IntrinsicCategory.CHARACTER
                                ):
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
                rarms = (
                    decls_by_key.get((unit.unit_scope, res_key), ())
                    or decls_by_key.get((unit.unit_scope, unit.result_name), ())
                )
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

    for sf in builder.stmt_funcs():
        result_decls = builder.bound_declarations(sf.entity_id)
        dummy_decls = [builder.bound_declarations(entity) for entity in sf.dummy_entities]
        if not result_decls or any(not decl for decl in dummy_decls):
            dc.error("E_UNBOUND", f"statement function '{sf.name}' has incomplete types")
            continue
        sf_id = PlanID(OperationID(sf.stmt_node_id, OperationKind.PROCEDURE, 0), PlanFamily.PROCEDURE)
        sf_plan = StatementFunctionPlan(
            sf_id, sf.entity_id, sf.scope_id, sf.guard, sf.stmt_node_id, sf.body_node_id,
            sf.dummy_entities, tuple(decls[0].type for decls in dummy_decls),
            result_decls[0].type,
        )
        builder.add_operation(sf_id, sf_plan)
        builder.associate_node_record(sf.stmt_node_id, sf_id)
        state.stmt_func_plans_by_key[(sf.scope_id, builder.entity_name(sf.entity_id).lower())] = sf_plan

    state.proc_plans_by_eid = {p.procedure: p for p in builder.procedure_plans()}
    state.defined_abi_names = {
        op.fixed_abi_name for op in state.proc_plans_by_eid.values() if op.fixed_abi_name
    }
