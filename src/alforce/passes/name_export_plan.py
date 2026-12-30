"""WP2.6 Pass 4: allocate emitted C++ names, ExportPlans, and finalize BoundNodes."""

from __future__ import annotations

from alforce.abi.target import AbiTarget, DEFAULT_TARGET
from alforce.hir.guards import GuardArena, Proof
from alforce.hir.semantic_builder import SemanticBuilder, make_guarded_value
from alforce.hir.semantic_plans import (BoundProcedureTarget, CallPlan, ExportPlan, LinkageKind,
                                    NameKind, NamePlan, ProcedureActualInfo,
                                    ProcedureActualKind, ProcedurePlan, ShapeSpec, Visibility)
from alforce.hir.semantic_values import (
    CoverageEvidenceKind,
    DerivedTypeExpr,
    EntityID,
    EntityKind,
    FileID,
    GuardedCase,
    GuardID,
    OperationID,
    OperationKind,
    PlanFamily,
    PlanID,
    ScopeID,
    ScopeKind,
)
from alforce.hir.source_model import MacroEpochID
from alforce.passes.infrastructure import (
    DiagnosticCollector,
    Pass,
    PassContext,
    PassResult,
)


class NameExportPlanPass(Pass):
    """Allocate ABI-safe identifiers, publish NamePlans/ExportPlans, and finalize BoundNodes."""

    name = "name-export-plan"
    description = "Publish NamePlan, ExportPlan, and finalized BoundNode graph"
    input_type = dict
    output_type = dict
    requires = {"semantic_builder", "abi_target", "storage_lifecycle_ready"}
    produces = {"export_ready"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        dc = DiagnosticCollector()
        builder: SemanticBuilder | None = ctx.semantic_builder
        if builder is None:
            dc.error("E060", "name-export-plan missing semantic_builder")
            return PassResult.failure(dc, partial_output=input_data)

        abi: AbiTarget = ctx.abi_target or DEFAULT_TARGET
        arena: GuardArena = builder.guard_arena()
        unit_decls: dict[object, list] = {}
        units_by_scope = {u.unit_scope: u for u in builder.units()}
        procedures = {plan.procedure: plan for _, plan in builder.operations()
                      if isinstance(plan, ProcedurePlan)}

        for spec in builder.intrinsic_module_entities():
            eid = spec.entity_id
            vis_gv = make_guarded_value(
                arena,
                arena.true(),
                (GuardedCase(arena.true(), Visibility.INTERNAL, ()),),
                kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                input_ids=(eid,),
            )
            builder.add_name_plan(
                NamePlan(
                    entity=eid,
                    guard=arena.true(),
                    emitted_name=spec.cpp_runtime_ref or spec.entity_name.lower(),
                    namespace_scope=eid.scope,
                    visibility=vis_gv,
                    name_kind=NameKind.ALLOCATED,
                )
            )

        seen_type_names: set[str] = set()
        occupied_by_scope: dict[object, set[str]] = {}
        for cbrec in builder.common_blocks():
            cb_sym = abi.common_symbol(cbrec.block_name)
            occupied_by_scope.setdefault(cbrec.scope_id.file_id, set()).add(cb_sym)

        stmt_dummy_eids = {
            e for sf in builder.stmt_funcs() for e in sf.dummy_entities
        }
        sorted_entities = sorted(
            (ent for ent in builder.entities() if ent.entity_id.kind is not EntityKind.SYNTHETIC),
            key=lambda ent: (
                str(ent.entity_id.scope.file_id.key),
                repr(ent.entity_id.scope.owner_node.structural_path),
                builder.entity_name(ent.entity_id).lower(),
                ent.entity_id.kind.value,
                ent.entity_id.item_position,
            ),
        )
        # Classify single-TU module PARAMETER arrays that are never referenced
        # from another file (when not emitting separate-compilation .f2cmod
        # headers).  NameExportPlanPass is the single authority for their
        # file-scope static C++ name and empty module_name, matching Submodule
        # file-scope static globals so lowering/OpenMP/emitter never re-derive
        # or override NamePlan.
        allow_local_mpa = not (
            bool(ctx.mod_out_dir) or ctx.session_has_program_override is not None
        )
        external_fids = frozenset(builder.external_file_ids())
        local_mpa_eids: set[EntityID] = set()
        if allow_local_mpa:
            mpa_candidates: dict[EntityID, FileID] = {}
            for entity in sorted_entities:
                eid = entity.entity_id
                if (
                    eid.scope.kind is not ScopeKind.MODULE
                    or eid.scope not in units_by_scope
                    or eid.scope.file_id in external_fids
                    or eid.kind is not EntityKind.DATA
                    or not entity.declarations
                ):
                    continue
                is_comp_mpa = any(
                    rc.value.component for decl in entity.declarations for rc in decl.role.cases
                )
                if is_comp_mpa:
                    continue
                is_param = any(
                    rc.value.parameter for decl in entity.declarations for rc in decl.role.cases
                )
                is_arr = any(
                    isinstance(sc.value, ShapeSpec)
                    for decl in entity.declarations
                    for sc in decl.shape.cases
                )
                if is_param and is_arr:
                    mpa_candidates[eid] = eid.scope.owner_node.origin.file_id
            if mpa_candidates:
                for ref_id, bref in builder.references():
                    r_file = ref_id.node_id.origin.file_id
                    for tc in bref.targets.cases:
                        owner_file = mpa_candidates.get(tc.value)
                        if owner_file is not None and r_file != owner_file:
                            mpa_candidates.pop(tc.value, None)
                local_mpa_eids = set(mpa_candidates.keys())

        # Phase A: reserve all FIXED_ABI names in their namespace scope before ALLOCATED names.
        fixed_names: dict[object, str] = {}
        for entity in sorted_entities:
            eid = entity.entity_id
            if eid.kind is EntityKind.SYNTHETIC:
                continue
            raw_name = builder.entity_name(eid)
            proc = procedures.get(eid)
            if proc is not None and proc.module_name:
                fixed_names[eid] = raw_name.lower()
                occupied_by_scope.setdefault(eid.scope, set()).add(raw_name.lower())
            elif proc is not None and proc.linkage is not LinkageKind.INTERNAL:
                fixed_names[eid] = proc.fixed_abi_name
                occupied_by_scope.setdefault(eid.scope.file_id, set()).add(proc.fixed_abi_name)
            elif (
                eid.scope.kind is ScopeKind.MODULE
                and eid.scope in units_by_scope
                and eid.kind is not EntityKind.DERIVED_TYPE
                and eid not in local_mpa_eids
            ):
                decls = entity.declarations
                is_comp = any(role.value.component for decl in decls for role in decl.role.cases)
                is_ext_iface_proc = (
                    eid.kind is EntityKind.PROCEDURE
                    and not any(role.value.pointer for decl in decls for role in decl.role.cases)
                )
                if is_ext_iface_proc:
                    mangled_ext = abi.mangle(raw_name.lower())
                    fixed_names[eid] = mangled_ext
                    occupied_by_scope.setdefault(eid.scope.file_id, set()).add(mangled_ext)
                elif not is_comp:
                    fixed_names[eid] = raw_name.lower()
                    occupied_by_scope.setdefault(eid.scope, set()).add(raw_name.lower())

        def _alloc_unique(ns_key: object, base: str) -> str:
            from alforce.abi.names import is_internal_temp_name

            used = occupied_by_scope.setdefault(ns_key, set())
            if base not in used and not is_internal_temp_name(base):
                used.add(base)
                return base
            k = 1
            while f"{base}_v{k}" in used:
                k += 1
            cand = f"{base}_v{k}"
            used.add(cand)
            return cand

        type_name_counts: dict[str, int] = {}
        for entity in sorted_entities:
            if entity.entity_id.kind is EntityKind.DERIVED_TYPE:
                bn = abi.derived_type_name(builder.entity_name(entity.entity_id).lower())
                type_name_counts[bn] = type_name_counts.get(bn, 0) + 1

        # Determine which PRIVATE module procedures cannot escape their defining TU
        # (no submodules / separate module procedures, no interface/generic/TBP/FINAL
        # references, no module-scope proc-ptr initializers, no cross-file refs/calls).
        mods_with_submodules: set[str] = {
            u.ancestor_module_name.lower()
            for u in builder.units()
            if u.unit_kind == "Submodule" and u.ancestor_module_name
        }
        for u in builder.units():
            if u.is_separate_module_procedure and u.enclosing_module_name:
                mods_with_submodules.add(u.enclosing_module_name.lower())
        escaped_mod_proc_names_by_scope: dict[ScopeID, set[str]] = {}
        for u in builder.units():
            if u.unit_kind != "Module":
                continue
            esc_names = escaped_mod_proc_names_by_scope.setdefault(u.unit_scope, set())
            for irec in builder.interfaces_in_scope(u.unit_scope):
                for mp in irec.module_procedures:
                    esc_names.add(mp.lower())
                for iface_proc in irec.procedures:
                    esc_names.add(iface_proc.lower())
                for ient in irec.entries:
                    if ient.proc_name:
                        esc_names.add(ient.proc_name.lower())
                    if not irec.generic_name and ient.is_module_procedure:
                        mods_with_submodules.add(u.name.lower())
        for dt in builder.derived_types():
            dt_esc = escaped_mod_proc_names_by_scope.setdefault(dt.scope_id, set())
            for bnd in dt.bindings:
                if bnd.target:
                    dt_esc.add(bnd.target.lower())
                if bnd.name:
                    dt_esc.add(bnd.name.lower())
            for fn_name in dt.finals:
                dt_esc.add(fn_name.lower())
            for fn_name, _fg, _fo in dt.guarded_finals:
                dt_esc.add(fn_name.lower())
        escaped_proc_eids: set[EntityID] = set()
        for ref_id, bref in builder.references():
            is_mod_level_ref = ref_id.owner.kind in (ScopeKind.MODULE, ScopeKind.SUBMODULE)
            for tc in bref.targets.cases:
                tgt_eid = tc.value
                if tgt_eid.kind is not EntityKind.PROCEDURE:
                    continue
                if is_mod_level_ref or ref_id.owner.file_id != tgt_eid.scope.file_id:
                    escaped_proc_eids.add(tgt_eid)
        _call_scope_map = {call.node_id: call.scope_id for call in builder.calls()}
        for _, op in builder.operations():
            if not isinstance(op, CallPlan) or not isinstance(op.plan_id.owner, OperationID):
                continue
            c_sid = _call_scope_map.get(op.plan_id.owner.node_id)
            if c_sid is None:
                continue
            for vcase in op.variant.cases:
                tgt = vcase.value.target
                if isinstance(tgt, BoundProcedureTarget) and tgt.entity.scope.file_id != c_sid.file_id:
                    escaped_proc_eids.add(tgt.entity)
            for grp in op.argument_slots:
                for acase in grp.cases:
                    pinfo = acase.value.procedure_actual
                    if isinstance(pinfo, ProcedureActualInfo) and pinfo.entity.scope.file_id != c_sid.file_id:
                        escaped_proc_eids.add(pinfo.entity)

        for entity in sorted_entities:
            eid = entity.entity_id
            if eid.kind is EntityKind.SYNTHETIC:
                continue
            decls = entity.declarations
            proc = procedures.get(eid)
            domain = proc.guard if proc is not None else decls[0].guard if decls else arena.true()
            raw_name = builder.entity_name(eid)
            mod_name = ""
            is_component = any(
                role.value.component for decl in decls for role in decl.role.cases
            )
            if eid.kind is EntityKind.DERIVED_TYPE:
                base_name = abi.derived_type_name(raw_name.lower())
                if type_name_counts.get(base_name, 0) > 1 or base_name in seen_type_names:
                    scope_unit = units_by_scope.get(eid.scope)
                    suffix = abi.safe_ident(scope_unit.name.lower()) if scope_unit is not None else "local"
                    emitted_name = f"{base_name}_{suffix}"
                    while emitted_name in seen_type_names:
                        emitted_name = f"{emitted_name}_t"
                else:
                    emitted_name = base_name
                seen_type_names.add(emitted_name)
                name_kind = NameKind.ALLOCATED
                vis_cases = [GuardedCase(domain, Visibility.EXPORTED if eid.scope.kind is ScopeKind.MODULE else Visibility.INTERNAL, ())]
            elif is_component:
                emitted_name = abi.safe_ident(raw_name.lower())
                name_kind = NameKind.ALLOCATED
                vis_cases = [GuardedCase(domain, Visibility.INTERNAL, ())]
            elif proc is not None and proc.module_name:
                mod_name = proc.module_name
                emitted_name = raw_name.lower()
                name_kind = NameKind.FIXED_ABI
                g_pub = (
                    arena.and_(domain, builder.module_export_guard(eid.scope, emitted_name))
                    if eid.scope.kind is ScopeKind.MODULE
                    else domain
                )
                can_be_private = (
                    eid.scope.kind is ScopeKind.MODULE
                    and proc.linkage is LinkageKind.FORTRAN_ABI
                    and not proc.entry_entities
                    and proc.guard == arena.true()
                    and arena.satisfiable(g_pub) is Proof.NO
                    and mod_name.lower() not in mods_with_submodules
                    and emitted_name not in escaped_mod_proc_names_by_scope.get(eid.scope, ())
                    and eid not in escaped_proc_eids
                )
                vis_cases = [
                    GuardedCase(
                        domain,
                        Visibility.PRIVATE if can_be_private else Visibility.EXPORTED,
                        (),
                    )
                ]
            elif proc is not None and proc.linkage is LinkageKind.INTERNAL:
                emitted_name = _alloc_unique(eid.scope, abi.safe_ident(raw_name.lower()))
                name_kind = NameKind.ALLOCATED
                vis_cases = [GuardedCase(domain, Visibility.INTERNAL, ())]
            elif proc is not None:
                emitted_name = proc.fixed_abi_name
                name_kind = NameKind.FIXED_ABI
                vis_cases = [GuardedCase(domain, Visibility.EXPORTED, ())]
            elif eid.scope.kind is ScopeKind.MODULE and eid.scope in units_by_scope:
                is_ext_iface_proc = (
                    eid.kind is EntityKind.PROCEDURE
                    and not any(role.value.pointer for decl in decls for role in decl.role.cases)
                )
                if is_ext_iface_proc:
                    emitted_name = abi.mangle(raw_name.lower())
                    name_kind = NameKind.FIXED_ABI
                    vis_cases = [GuardedCase(domain, Visibility.EXPORTED, ())]
                elif eid in local_mpa_eids:
                    mod_name = ""
                    emitted_name = _alloc_unique(eid.scope.file_id, abi.safe_ident(raw_name.lower()))
                    name_kind = NameKind.ALLOCATED
                    g_pub = arena.and_(domain, builder.module_export_guard(eid.scope, raw_name.lower()))
                    g_priv = arena.and_(domain, arena.not_(g_pub))
                    vis_cases = []
                    if arena.satisfiable(g_pub) is not Proof.NO:
                        vis_cases.append(GuardedCase(g_pub, Visibility.EXPORTED, ()))
                    if arena.satisfiable(g_priv) is not Proof.NO:
                        vis_cases.append(GuardedCase(g_priv, Visibility.PRIVATE, ()))
                    if not vis_cases:
                        vis_cases = [GuardedCase(domain, Visibility.PRIVATE, ())]
                else:
                    mod_unit = units_by_scope[eid.scope]
                    mod_name = mod_unit.name
                    emitted_name = raw_name.lower()
                    name_kind = NameKind.FIXED_ABI
                    g_pub = arena.and_(domain, builder.module_export_guard(eid.scope, raw_name.lower()))
                    g_priv = arena.and_(domain, arena.not_(g_pub))
                    vis_cases = []
                    if arena.satisfiable(g_pub) is not Proof.NO:
                        vis_cases.append(GuardedCase(g_pub, Visibility.EXPORTED, ()))
                    if arena.satisfiable(g_priv) is not Proof.NO:
                        vis_cases.append(GuardedCase(g_priv, Visibility.PRIVATE, ()))
                    if not vis_cases:
                        vis_cases = [GuardedCase(domain, Visibility.PRIVATE, ())]
            else:
                from alforce.abi.mangle import escape_intrinsic_ident

                base_name = escape_intrinsic_ident(raw_name) if eid.kind is EntityKind.DATA else abi.safe_ident(raw_name.lower())
                # Submodule-scope data entities are emitted as file-scope static globals,
                # so allocate uniqueness against the translation unit's file_id.
                alloc_ns: object = (
                    eid.scope.file_id
                    if eid.scope.kind is ScopeKind.SUBMODULE and eid.kind is EntityKind.DATA
                    else eid.scope
                )
                emitted_name = _alloc_unique(alloc_ns, base_name)
                name_kind = NameKind.ALLOCATED
                vis_cases = [GuardedCase(domain, Visibility.INTERNAL, ())]
            vis_gv = make_guarded_value(
                arena,
                domain,
                tuple(vis_cases),
                kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                input_ids=(eid,),
            )
            builder.add_name_plan(
                NamePlan(
                    entity=eid,
                    guard=domain,
                    emitted_name=emitted_name,
                    namespace_scope=eid.scope,
                    visibility=vis_gv,
                    name_kind=name_kind,
                    module_name=mod_name,
                )
            )
            is_stmt_func = any(role.value.statement_function
                               for decl in decls for role in decl.role.cases)
            is_external = any(role.value.external for decl in decls for role in decl.role.cases)
            is_proc_ptr = any(
                role.value.pointer and role.value.entity_kind is EntityKind.PROCEDURE and not role.value.dummy and not role.value.result
                for decl in decls for role in decl.role.cases
            )
            is_stmt_dummy = eid in stmt_dummy_eids
            if (eid.kind not in (EntityKind.PROCEDURE, EntityKind.DERIVED_TYPE) or is_proc_ptr) and not (is_component or is_stmt_func or (is_external and not is_proc_ptr) or is_stmt_dummy):
                unit_decls.setdefault(eid.scope, []).append(eid)

        file_epochs: dict[FileID, tuple[MacroEpochID, ...]] = {}
        for sp in builder.source_programs():
            sp_epochs = tuple(ep.epoch_id for ep in sp.macro_epochs)
            for sf in sp.files:
                file_epochs[sf.file_id] = sp_epochs
        proc_by_plan_id = {p.plan_id: p for p in builder.procedure_plans()}
        call_scope_by_node = {call.node_id: call.scope_id for call in builder.calls()}
        proc_file_by_entity: dict[EntityID, FileID] = {
            p.procedure: p.owner.file_id
            for p in builder.procedure_plans()
        }
        proc_file_by_abi_name: dict[str, FileID] = {
            p.fixed_abi_name: p.owner.file_id
            for p in builder.procedure_plans()
            if p.fixed_abi_name
        }
        call_header_deps_by_scope: dict[ScopeID, set[FileID]] = {}
        for _, call_plan in builder.operations():
            if not isinstance(call_plan, CallPlan) or not isinstance(call_plan.plan_id.owner, OperationID):
                continue
            c_scope = call_scope_by_node.get(call_plan.plan_id.owner.node_id)
            if c_scope is None:
                continue
            dep_scope = builder.enclosing_unit_scope_of(c_scope)
            if dep_scope is None:
                continue
            dep_file = dep_scope.file_id
            for case in call_plan.variant.cases:
                target = case.value.target
                if isinstance(target, BoundProcedureTarget) and target.entity.scope.file_id != dep_file:
                    call_header_deps_by_scope.setdefault(dep_scope, set()).add(target.entity.scope.file_id)
            for grp in call_plan.argument_slots:
                for acase in grp.cases:
                    pa = acase.value.procedure_actual
                    if (
                        isinstance(pa, ProcedureActualInfo)
                        and pa.kind is ProcedureActualKind.EXTERNAL_PROCEDURE
                        and pa.fixed_abi_name
                    ):
                        # Prefer the resolved entity's own definition: with
                        # duplicate MODULE names in distinct module
                        # directories the same ABI name is defined in several
                        # files, and the USE closure has already selected the
                        # provider visible to this consumer.
                        def_fid = proc_file_by_entity.get(pa.entity)
                        if def_fid is None:
                            def_fid = proc_file_by_abi_name.get(pa.fixed_abi_name)
                        if def_fid is not None and def_fid != dep_file:
                            call_header_deps_by_scope.setdefault(dep_scope, set()).add(def_fid)

        ref_header_deps_by_scope: dict[ScopeID, set[FileID]] = {}
        for ref_id, bref in builder.references():
            r_scope = builder.enclosing_unit_scope_of(ref_id.owner)
            if r_scope is None:
                continue
            for tc in bref.targets.cases:
                if tc.value.kind is EntityKind.SYNTHETIC:
                    continue
                tgt_fid = tc.value.scope.file_id
                if tgt_fid != r_scope.file_id:
                    walk_dep: ScopeID | None = r_scope
                    while walk_dep is not None:
                        ref_header_deps_by_scope.setdefault(walk_dep, set()).add(tgt_fid)
                        walk_dep = builder.parent_scope_of(walk_dep)

        for unit in builder.units():
            unit_guard = builder.node_guard(unit.unit_node_id)
            proc = procedures.get(unit.proc_entity_id) if unit.proc_entity_id is not None else None
            exp_plan_id = PlanID(
                OperationID(unit.unit_node_id, OperationKind.LIFECYCLE, 0),
                PlanFamily.EXPORT,
            )
            header_deps = set(call_header_deps_by_scope.get(unit.unit_scope, ()))
            header_deps.update(ref_header_deps_by_scope.get(unit.unit_scope, ()))
            dep_queue = list(builder.module_dependencies(unit.unit_scope))
            for blk in builder.blocks_in_scope(unit.unit_scope):
                dep_queue.extend(builder.module_dependencies(blk.block_scope))
            seen_mod_deps: set[ScopeID] = set()
            while dep_queue:
                dep_scope = dep_queue.pop(0)
                if dep_scope in seen_mod_deps:
                    continue
                seen_mod_deps.add(dep_scope)
                dep_unit = units_by_scope.get(dep_scope)
                if dep_unit is not None and dep_unit.file_id != unit.file_id:
                    header_deps.add(dep_unit.file_id)
                dep_queue.extend(builder.module_dependencies(dep_scope))
            header_deps.discard(unit.file_id)
            for ent_id in unit_decls.get(unit.unit_scope, ()):
                for bdecl in builder.bound_declarations(ent_id):
                    for type_case in bdecl.type.cases:
                        if isinstance(type_case.value, DerivedTypeExpr):
                            def_file = type_case.value.type_id.defining_entity.scope.file_id
                            if def_file != unit.file_id:
                                header_deps.add(def_file)
            if unit.unit_kind in ("Module", "Submodule"):
                mod_procs = tuple(
                    p.plan_id for p in builder.procedure_plans()
                    if p.owner.parent == unit.unit_scope
                )
                prototypes = mod_procs
                definitions = mod_procs if mod_procs else (exp_plan_id,)
            else:
                prototypes = (proc.plan_id,) if proc is not None else ()
                definitions = (proc.plan_id,) if proc is not None else (exp_plan_id,)
            unit_epochs = file_epochs.get(unit.file_id, ())
            if unit_epochs:
                leaf_tokens: set[str] = set()
                seen_guards: set[GuardID] = set()
                pending_guards: list[GuardID] = [unit_guard]
                for ent_id in unit_decls.get(unit.unit_scope, ()):
                    for bdecl in builder.bound_declarations(ent_id):
                        for type_case in bdecl.type.cases:
                            pending_guards.append(type_case.guard)
                for pid in prototypes:
                    pp = proc_by_plan_id.get(pid)
                    if pp is not None:
                        pending_guards.append(pp.guard)
                while pending_guards:
                    g = pending_guards.pop()
                    if g in seen_guards:
                        continue
                    seen_guards.add(g)
                    if g.children:
                        pending_guards.extend(g.children)
                    else:
                        leaf_tokens.add(repr(g.expression_key))
                joined_guards = "\n".join(leaf_tokens)
                if "OriginID(" not in joined_guards:
                    event_slice = tuple(
                        ep for ep in unit_epochs if ep.predecessor is None
                    )
                else:
                    event_slice = tuple(
                        ep for ep in unit_epochs
                        if ep.predecessor is None or repr(ep.event_origin) in joined_guards
                    )
            else:
                event_slice = ()
            builder.add_export_plan(
                exp_plan_id,
                ExportPlan(
                    plan_id=exp_plan_id,
                    owner=unit.unit_scope,
                    guard=unit_guard,
                    declarations=tuple(unit_decls.get(unit.unit_scope, ())),
                    prototypes=prototypes,
                    definitions=definitions,
                    header_dependencies=tuple(sorted(header_deps, key=lambda file_id: repr(file_id.key))),
                    source_event_slice=event_slice,
                ),
            )
            builder.associate_node_record(unit.unit_node_id, exp_plan_id)

        builder.finalize_bound_nodes()
        ctx.export_ready = builder.issue_stage_token(
            "name-export-plan", self.name, ("exports",)
        )
        return PassResult.success(input_data, diagnostics=dc)
