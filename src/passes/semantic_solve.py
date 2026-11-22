"""WP2.6 Pass 1: solve PARAMETER SCCs, guarded types, and reference bindings."""

from __future__ import annotations

from dataclasses import replace

from src.hir.bound_program import BoundEntity
from src.hir.guards import GuardArena, Proof
from src.hir.semantic_builder import (
    CellKey,
    CollectedDeclArm,
    SemanticBuilder,
    SolvedExprFact,
    StageToken,
    make_guarded_value,
    source_field,
    source_scalar_bool,
    source_scalar_int,
    source_scalar_str,
    source_single_field,
    source_substring_parts,
)
from src.hir.semantic_plans import BoundDeclaration, Initializer, NoInitializer, NoShape, NoStorage, StorageBinding
from src.hir.semantic_values import (
    BoundReference,
    CoverageEvidenceKind,
    DefaultKind,
    EntityID,
    EntityKind,
    ExplicitCharacterLength,
    ExplicitKind,
    GuardedCase,
    GuardedValue,
    GuardID,
    IntegerLiteral,
    IntentMode,
    IntrinsicCategory,
    IntrinsicTypeExpr,
    NoPlan,
    NodeID,
    OperationID,
    OperationKind,
    OriginID,
    PlanFamily,
    PlanID,
    ReferenceID,
    Role,
    ScopeID,
    StorageID,
    StorageKind,
    TypeExpr,
)
from src.hir.source_model import (
    SourceChild,
    SourceChoice,
    SourceFieldValueChoice,
    SourceLiteralKindForm,
    SourceLiteralKindSite,
    SourceLiteralKindSyntax,
    SourceMappingValue,
    SourceNameSyntax,
    SourceNode,
    SourceSequenceValue,
    SourceUnitBodyPhase,
)
from src.kind_defaults import KIND_DOUBLE
from src.passes.infrastructure import (
    DiagnosticCollector,
    Pass,
    PassContext,
    PassResult,
)
from src.passes.scope_collect import iter_unit_body_nodes
from src.passes.solve_const import (
    ALLOWED_KINDS,
    CONST_VALUE,
    GuardConstEvaluator,
    bind_intrinsic_args,
    char_len_value,
    collect_node_ref_names,
    effective_width,
    eval_literal_value,
    extract_call_actuals,
    intrinsic_category,
    is_numeric,
    make_intrinsic_type,
    promote_numeric,
    unique_const_if_covered,
)


class SemanticSolvePass(Pass):
    """Solve parameter constants, guarded types, expression facts, and BoundReferences."""

    name = "semantic-solve"
    description = "Solve SCC-ordered parameters, guarded scalar types, and reference bindings"
    input_type = dict
    output_type = dict
    requires = {"semantic_builder", "collection_ready"}
    produces = {"solved_program"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        dc = DiagnosticCollector()
        builder: SemanticBuilder | None = ctx.semantic_builder
        if builder is None:
            dc.error("E060", "semantic-solve missing semantic_builder")
            return PassResult.failure(dc, partial_output=input_data)

        if builder.unsupported_constructs():
            for err in builder.unsupported_constructs():
                dc.error("E_UNSUP", str(err))
            ctx.solved_program = StageToken("semantic-solve", self.name, ())
            return PassResult.failure(dc, partial_output=input_data)
        for ub in builder.unbound_references():
            dc.error("E_UNBOUND", str(ub))

        arena: GuardArena = builder.guard_arena()
        int_w = int(ctx.int_width)
        real_w = int(ctx.real_width)

        raw_decls_by_key = builder.scope_decls_by_key()
        for (scope_id, name), raw_arms in raw_decls_by_key.items():
            type_arms = [a for a in raw_arms if a.var_type != "PARAMETER"]
            param_arms = [a for a in raw_arms if a.var_type == "PARAMETER"]
            if param_arms:
                eid_p = raw_arms[0].entity_id
                param_def_arms = [
                    *param_arms,
                    *(a for a in type_arms if a.is_parameter or a.initializer_node is not None),
                ]
                has_param_overlap = False
                for idx1, a1 in enumerate(param_def_arms):
                    for a2 in param_def_arms[idx1 + 1:]:
                        inter_ov = arena.and_(a1.guard, a2.guard)
                        if arena.satisfiable(inter_ov) is not Proof.NO:
                            has_param_overlap = True
                            cell_ov = builder.mark_conflict(
                                CellKey(eid_p, "R2", "param_overlap"),
                                f"conflicting PARAMETER definitions for '{name}' across overlapping guards",
                                subject=eid_p,
                                guard=inter_ov,
                                node_id=a2.decl_node_id,
                            )
                            if cell_ov.error is not None:
                                dc.error("E_CONFLICT", str(cell_ov.error))
                covered_type = (
                    arena.or_(*(ta.guard for ta in type_arms))
                    if type_arms
                    else arena.false()
                )
                unbound_param = False
                for pa in param_arms:
                    if arena.implies(pa.guard, covered_type) is not Proof.YES:
                        unbound_param = True
                        msg_up = f"PARAMETER '{name}' has no explicit or implicit type covering its guard"
                        builder.record_unbound_reference(
                            ReferenceID(scope_id, pa.decl_node_id, ("parameter",)),
                            pa.guard,
                            msg_up,
                            node_id=pa.decl_node_id,
                        )
                        dc.error("E_UNBOUND", msg_up)
                if type_arms and not has_param_overlap and not unbound_param:
                    merged_arms: list[CollectedDeclArm] = []
                    covered_param = arena.or_(*(pa.guard for pa in param_arms))
                    for ta in type_arms:
                        for pa in param_arms:
                            inter_tp = arena.and_(ta.guard, pa.guard)
                            if arena.satisfiable(inter_tp) is not Proof.NO:
                                merged_arms.append(
                                    replace(
                                        ta,
                                        guard=inter_tp,
                                        is_parameter=True,
                                        initializer_node=pa.initializer_node,
                                        origin=pa.origin,
                                    )
                                )
                        rem = arena.and_(ta.guard, arena.not_(covered_param))
                        if arena.satisfiable(rem) is not Proof.NO:
                            merged_arms.append(replace(ta, guard=rem))
                    builder.replace_decl_arms(scope_id, name, merged_arms)
                else:
                    builder.replace_decl_arms(scope_id, name, type_arms)

        decls_by_key = builder.scope_decls_by_key()
        for (_scope_id, _name), check_arms in decls_by_key.items():
            for check_arm in check_arms:
                if check_arm.char_len_is_assumed and not check_arm.is_parameter:
                    cell_al = builder.mark_unsupported(
                        CellKey(check_arm.decl_node_id, "R3", "assumed_char_len"),
                        "R3",
                        f"assumed-length CHARACTER(LEN=*) is only supported for PARAMETER in PROGRAM: '{check_arm.var_name}'",
                        check_arm.decl_node_id,
                    )
                    if cell_al.error is not None:
                        dc.error("E_UNSUP", str(cell_al.error))

        arms_by_entity: dict[EntityID, list[CollectedDeclArm]] = {}
        param_entities_by_key: dict[tuple[ScopeID, str], EntityID] = {}
        for (scope_id, name), arms in decls_by_key.items():
            if not arms:
                continue
            eid = arms[0].entity_id
            arms_by_entity[eid] = list(arms)
            if any(arm.is_parameter for arm in arms):
                param_entities_by_key[(scope_id, name)] = eid
                builder.get_or_create_cell(CellKey(eid, "R2", "param_value"))

        evaluator = GuardConstEvaluator(
            builder=builder,
            arena=arena,
            decls_by_key=decls_by_key,
            param_entities_by_key=param_entities_by_key,
            int_w=int_w,
            real_w=real_w,
        )

        def _expand_dep_names(scope_id: ScopeID, names: set[str]) -> set[str]:
            visited_names: set[str] = set()
            pending = list(names)
            while pending:
                dname = pending.pop()
                if dname in visited_names:
                    continue
                visited_names.add(dname)
                if (scope_id, dname) in decls_by_key and (scope_id, dname) not in param_entities_by_key:
                    for d_arm in decls_by_key[(scope_id, dname)]:
                        if d_arm.kind_selector_node is not None:
                            sub_refs: set[str] = set()
                            collect_node_ref_names(builder, d_arm.kind_selector_node, sub_refs)
                            pending.extend(sub_refs)
                        if d_arm.kind_name:
                            pending.append(d_arm.kind_name)
                        if d_arm.char_len_name:
                            pending.append(d_arm.char_len_name)
                        if d_arm.char_len_expr_node is not None:
                            sub_refs2: set[str] = set()
                            collect_node_ref_names(builder, d_arm.char_len_expr_node, sub_refs2)
                            pending.extend(sub_refs2)
            return visited_names

        for (scope_id, _name), eid in param_entities_by_key.items():
            raw_deps: set[str] = set()
            for arm in arms_by_entity[eid]:
                if arm.initializer_node is not None:
                    collect_node_ref_names(builder, arm.initializer_node, raw_deps)
                if arm.kind_selector_node is not None:
                    collect_node_ref_names(builder, arm.kind_selector_node, raw_deps)
                if arm.kind_name:
                    raw_deps.add(arm.kind_name)
                if arm.char_len_name:
                    raw_deps.add(arm.char_len_name)
                if arm.char_len_expr_node is not None:
                    collect_node_ref_names(builder, arm.char_len_expr_node, raw_deps)
            for dep_name in _expand_dep_names(scope_id, raw_deps):
                dep_eid = param_entities_by_key.get((scope_id, dep_name))
                if dep_eid is not None:
                    builder.add_dependency(
                        CellKey(eid, "R2", "param_value"),
                        CellKey(dep_eid, "R2", "param_value"),
                    )

        def _emit_unsup(
            key: CellKey, family: str, message: str, node_id: NodeID | None = None
        ) -> None:
            cell = builder.mark_unsupported(key, family, message, node_id)
            if cell.error is not None:
                dc.error("E_UNSUP", str(cell.error))

        def _emit_conf(
            key: CellKey,
            code: str,
            message: str,
            *,
            subject: object = None,
            guard: GuardID | None = None,
            node_id: NodeID | None = None,
        ) -> None:
            cell = builder.mark_conflict(
                key, message, subject=subject, guard=guard, node_id=node_id
            )
            if cell.error is not None:
                dc.error(code, str(cell.error))

        def evaluate_param_scc(scc_group: tuple[CellKey, ...]) -> None:
            if len(scc_group) > 1:
                for key in scc_group:
                    _emit_conf(
                        key,
                        "E_CONFLICT",
                        "cyclic PARAMETER dependency is not allowed",
                        subject=key.subject,
                    )
                return
            key = scc_group[0]
            eid = key.subject
            if not isinstance(eid, EntityID):
                return
            arms = arms_by_entity[eid]
            cases: list[GuardedCase[CONST_VALUE]] = []
            for arm in arms:
                if not arm.is_parameter or arm.initializer_node is None:
                    continue
                folded = evaluator.eval_const_under_guard(arm.initializer_node, arm.scope_id, arm.guard)
                covered_arm = arena.or_(*(g for g, _v, _p in folded)) if folded else arena.false()
                if arena.implies(arm.guard, covered_arm) is not Proof.YES:
                    _emit_unsup(
                        key,
                        "R2",
                        f"PARAMETER '{arm.var_name}' initializer is not constant across its guard",
                        arm.decl_node_id,
                    )
                    return
                if arm.var_type == "CHARACTER" and not arm.char_len_is_assumed:
                    for fg, fval, fprov in folded:
                        if not isinstance(fval, str):
                            _emit_conf(
                                key,
                                "E_TYPE",
                                f"CHARACTER PARAMETER '{arm.var_name}' requires character initializer",
                                subject=eid,
                                guard=fg,
                                node_id=arm.decl_node_id,
                            )
                            return
                        lcases = evaluator.resolve_arm_char_len_cases(arm, arm.scope_id, fg)
                        for lg, clen, lprov in lcases:
                            cases.append(GuardedCase(guard=lg, value=fval.ljust(clen)[:clen], provenance=(*fprov, *lprov)))
                else:
                    for fg, fval, fprov in folded:
                        cases.append(GuardedCase(guard=fg, value=fval, provenance=fprov))
            domain = arena.or_(*(c.guard for c in cases)) if cases else arena.false()
            gv = make_guarded_value(
                arena,
                domain,
                tuple(cases),
                kind=CoverageEvidenceKind.SCOPE_RESOLUTION,
                input_ids=(eid,),
            )
            if gv.conflict != arena.false():
                _emit_conf(
                    key,
                    "E_CONFLICT",
                    f"conflicting PARAMETER values for '{arms[0].var_name}' across overlapping guards",
                    subject=eid,
                    guard=gv.conflict,
                )
                return
            builder.set_param_value(eid, gv)
            builder.solve_cell(key, gv, domain="values")

        builder.solve_sccs(evaluate_param_scc)

        entity_type_gvs: dict[EntityID, GuardedValue[TypeExpr]] = {}

        for (scope_id, var_name), arms in decls_by_key.items():
            if not arms:
                continue
            eid = arms[0].entity_id
            type_cases: list[GuardedCase[TypeExpr]] = []
            role_cases: list[GuardedCase[Role]] = []
            init_cases: list[GuardedCase[Initializer | NoInitializer]] = []
            storage_cases: list[GuardedCase[StorageBinding]] = []
            arm_guards: list[GuardID] = []

            for arm in arms:
                arm_guards.append(arm.guard)
                cat = intrinsic_category(arm.var_type)
                role = Role(
                    entity_kind=EntityKind.DATA,
                    parameter=arm.is_parameter,
                    statement_function=False,
                    dummy=False,
                    result=False,
                    component=False,
                    optional=False,
                    value=False,
                    intent=IntentMode.UNSPECIFIED,
                    allocatable=False,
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
                role_cases.append(GuardedCase(arm.guard, role, (arm.origin,)))
                init_val: Initializer | NoInitializer = (
                    Initializer((arm.initializer_node,))
                    if arm.initializer_node is not None
                    else NoInitializer()
                )
                init_cases.append(GuardedCase(arm.guard, init_val, (arm.origin,)))
                storage_val: StorageBinding = (
                    NoStorage()
                    if arm.is_parameter
                    else StorageID(scope_id, StorageKind.LOCAL, eid.declaration_node)
                )
                storage_cases.append(GuardedCase(arm.guard, storage_val, (arm.origin,)))

                kind_cases: list[tuple[GuardID, int | None, tuple[OriginID, ...]]] = []
                if arm.var_type == "DOUBLE PRECISION":
                    kind_cases.append((arm.guard, KIND_DOUBLE, (arm.origin,)))
                elif arm.var_type == "DOUBLE COMPLEX":
                    kind_cases.append((arm.guard, KIND_DOUBLE, (arm.origin,)))
                elif arm.kind_selector_node is not None:
                    kvals = evaluator.eval_const_under_guard(arm.kind_selector_node, scope_id, arm.guard)
                    covered_k = arena.or_(*(kg for kg, _kv, _kp in kvals)) if kvals else arena.false()
                    if arena.implies(arm.guard, covered_k) is not Proof.YES:
                        msg = f"kind selector for '{var_name}' is not covered/constant across guard"
                        builder.record_unbound_reference(
                            ReferenceID(scope_id, arm.kind_selector_node, ("kind_selector",)),
                            arm.guard,
                            msg,
                            node_id=arm.kind_selector_node,
                        )
                        dc.error("E_UNBOUND", msg)
                        continue
                    bad_k = False
                    for kg, kv, kprov in kvals:
                        if not isinstance(kv, int) or isinstance(kv, bool) or kv not in ALLOWED_KINDS[cat]:
                            _emit_unsup(
                                CellKey(arm.kind_selector_node, "R2", "kind"),
                                "R2",
                                f"unsupported kind selector value {kv!r} for {cat.name}",
                                arm.kind_selector_node,
                            )
                            bad_k = True
                            continue
                        kind_cases.append((kg, kv, (*kprov, arm.origin)))
                    if bad_k and not kind_cases:
                        continue
                elif arm.kind_name:
                    nk_cases = evaluator.named_kind_cases(arm.kind_name, scope_id, arm.guard)
                    covered_k = arena.or_(*(kg for kg, _kv, _kp in nk_cases)) if nk_cases else arena.false()
                    if arena.implies(arm.guard, covered_k) is not Proof.YES:
                        msg = f"kind selector '{arm.kind_name}' for '{var_name}' is unbound or non-constant"
                        builder.record_unbound_reference(
                            ReferenceID(scope_id, arm.decl_node_id, ("kind_name",)),
                            arm.guard,
                            msg,
                            node_id=arm.decl_node_id,
                        )
                        dc.error("E_UNBOUND", msg)
                        continue
                    for kg, kv, kprov in nk_cases:
                        if kv not in ALLOWED_KINDS[cat]:
                            _emit_unsup(
                                CellKey(arm.decl_node_id, "R2", "kind"),
                                "R2",
                                f"unsupported kind value {kv!r} for {cat.name}",
                                arm.decl_node_id,
                            )
                            continue
                        kind_cases.append((kg, kv, (*kprov, arm.origin)))
                elif arm.kind_selector_token.isdigit():
                    kw = int(arm.kind_selector_token)
                    if kw not in ALLOWED_KINDS[cat]:
                        _emit_unsup(
                            CellKey(arm.decl_node_id, "R2", "kind"),
                            "R2",
                            f"unsupported kind selector {kw} for {cat.name}",
                            arm.decl_node_id,
                        )
                        continue
                    kind_cases.append((arm.guard, kw, (arm.origin,)))
                elif arm.kind_value > 0:
                    if arm.kind_value not in ALLOWED_KINDS[cat]:
                        _emit_unsup(
                            CellKey(arm.decl_node_id, "R2", "kind"),
                            "R2",
                            f"unsupported kind value {arm.kind_value} for {cat.name}",
                            arm.decl_node_id,
                        )
                        continue
                    kind_cases.append((arm.guard, arm.kind_value, (arm.origin,)))
                else:
                    kind_cases.append((arm.guard, None, (arm.origin,)))

                if cat is IntrinsicCategory.CHARACTER:
                    len_cases = evaluator.resolve_arm_char_len_cases(arm, scope_id, arm.guard)
                    covered_l = arena.or_(*(lg for lg, _lv, _lp in len_cases)) if len_cases else arena.false()
                    if arena.implies(arm.guard, covered_l) is not Proof.YES:
                        msg = f"CHARACTER length for '{var_name}' is unbound or non-constant"
                        builder.record_unbound_reference(
                            ReferenceID(scope_id, arm.char_len_expr_node or arm.decl_node_id, ("char_len",)),
                            arm.guard,
                            msg,
                            node_id=arm.char_len_expr_node or arm.decl_node_id,
                        )
                        dc.error("E_UNBOUND", msg)
                        continue
                    for kg, k_val, kp in kind_cases:
                        for lg, clen, lp in len_cases:
                            ig = arena.and_(kg, lg)
                            if arena.satisfiable(ig) is not Proof.NO:
                                type_cases.append(
                                    GuardedCase(ig, make_intrinsic_type(cat, k_val, clen), (*kp, *lp))
                                )
                else:
                    for kg, k_val, kp in kind_cases:
                        type_cases.append(GuardedCase(kg, make_intrinsic_type(cat, k_val), kp))

            domain = arena.or_(*arm_guards)
            type_gv = make_guarded_value(
                arena, domain, tuple(type_cases),
                kind=CoverageEvidenceKind.SCOPE_RESOLUTION, input_ids=(eid,),
            )
            role_gv = make_guarded_value(
                arena, domain, tuple(role_cases),
                kind=CoverageEvidenceKind.SCOPE_RESOLUTION, input_ids=(eid,),
            )
            shape_gv = make_guarded_value(
                arena, domain, (GuardedCase(domain, NoShape(), (arms[0].origin,)),),
                kind=CoverageEvidenceKind.SCOPE_RESOLUTION, input_ids=(eid,),
            )
            init_gv = make_guarded_value(
                arena, domain, tuple(init_cases),
                kind=CoverageEvidenceKind.SCOPE_RESOLUTION, input_ids=(eid,),
            )
            storage_gv = make_guarded_value(
                arena, domain, tuple(storage_cases),
                kind=CoverageEvidenceKind.SCOPE_RESOLUTION, input_ids=(eid,),
            )

            for label, gv in (("type", type_gv), ("role", role_gv), ("init", init_gv)):
                if gv.conflict != arena.false():
                    _emit_conf(
                        CellKey(eid, "R2", label),
                        "E_CONFLICT",
                        f"conflicting {label} declarations for '{var_name}' across overlapping guards",
                        subject=eid,
                        guard=gv.conflict,
                        node_id=eid.declaration_node,
                    )

            entity_type_gvs[eid] = type_gv
            bdecl = BoundDeclaration(
                entity=eid,
                guard=domain,
                type=type_gv,
                shape=shape_gv,
                role=role_gv,
                owner=scope_id,
                initializer=init_gv,
                storage=storage_gv,
                name_plan_id=PlanID(eid, PlanFamily.NAME),
            )
            builder.add_bound_declaration(eid, bdecl)
            builder.add_entity(
                BoundEntity(entity_id=eid, declarations=builder.bound_declarations(eid))
            )
            builder.solve_cell(CellKey(eid, "R2", "type"), type_gv, domain="types")

        resolved_refs: dict[ReferenceID, BoundReference] = {}

        for ref in builder.ref_records():
            arms = decls_by_key.get((ref.scope_id, ref.name), ())
            if not arms:
                continue
            eid = arms[0].entity_id
            type_gv = entity_type_gvs[eid]
            if ref.is_write and any(arm.is_parameter for arm in arms):
                inter_p = arena.and_(
                    ref.guard,
                    arena.or_(*(arm.guard for arm in arms if arm.is_parameter)),
                )
                if arena.satisfiable(inter_p) is not Proof.NO:
                    _emit_conf(
                        CellKey(ref.node_id, "R2", "param_write"),
                        "E_CONFLICT",
                        f"cannot assign to PARAMETER '{ref.name}'",
                        subject=eid,
                        guard=inter_p,
                        node_id=ref.node_id,
                    )

            target_gv = make_guarded_value(
                arena,
                ref.guard,
                (GuardedCase(ref.guard, eid, (ref.origin,)),),
                kind=CoverageEvidenceKind.SCOPE_RESOLUTION,
                input_ids=(ref.reference_id, eid),
            )
            ref_type_cases = tuple(
                GuardedCase(
                    arena.and_(ref.guard, c.guard),
                    c.value,
                    c.provenance,
                )
                for c in type_gv.cases
                if arena.satisfiable(arena.and_(ref.guard, c.guard)) is not Proof.NO
            )
            val_type_gv = make_guarded_value(
                arena,
                ref.guard,
                ref_type_cases,
                kind=CoverageEvidenceKind.SCOPE_RESOLUTION,
                input_ids=(ref.reference_id, eid),
            )
            access_plan_id = PlanID(
                OperationID(ref.node_id, OperationKind.EXPRESSION, 0),
                PlanFamily.ACCESS,
            )
            bref = BoundReference(
                reference_id=ref.reference_id,
                source_domain=ref.guard,
                targets=target_gv,
                association_path=(),
                access_plan_id=access_plan_id if ref.node_id else NoPlan(PlanFamily.ACCESS),
                value_type=val_type_gv,
                object_type=val_type_gv,
            )
            builder.add_reference(ref.reference_id, bref)
            resolved_refs[ref.reference_id] = bref
            builder.associate_node_record(ref.node_id, access_plan_id)
            first_type = ref_type_cases[0].value if ref_type_cases else None
            if (
                isinstance(first_type, IntrinsicTypeExpr)
                and source_substring_parts(builder.source_node(ref.node_id)) is None
            ):
                builder.set_solved_expr(
                    SolvedExprFact(ref.node_id, ref.guard, first_type)
                )

        def _solve_call_expr(
            node: SourceNode,
            node_id: NodeID,
            scope_id: ScopeID,
            guard: GuardID,
        ) -> IntrinsicTypeExpr | None:
            fn_name = (
                source_scalar_str(node, "name") or source_scalar_str(node, "base_name")
            ).strip().upper()
            actuals = extract_call_actuals(node)
            arg_types: list[tuple[str | None, NodeID, IntrinsicTypeExpr]] = []
            for kw, aid in actuals:
                at = solve_expr_type(aid, scope_id)
                if at is None:
                    return None
                arg_types.append((kw, aid, at))

            val_types = [(aid, at) for kw, aid, at in arg_types if kw != "kind"]
            if fn_name in ("ABS", "IABS", "DABS", "CABS", "CDABS", "INT", "IFIX", "IDINT", "REAL", "DBLE", "SNGL", "FLOAT", "AIMAG", "DIMAG", "CONJG", "DCONJG", "CMPLX", "DCMPLX", "FLOOR", "CEILING", "NINT", "ANINT", "DNINT"):
                if not val_types or not all(is_numeric(at.category) for _id, at in val_types):
                    _emit_conf(
                        CellKey(node_id, "R2", "call_type"),
                        "E_TYPE",
                        f"intrinsic '{fn_name}' requires numeric operand",
                        node_id=node_id,
                    )
                    return None
            elif fn_name in ("AIMAG", "DIMAG", "CONJG", "DCONJG"):
                if val_types[0][1].category is not IntrinsicCategory.COMPLEX:
                    _emit_conf(
                        CellKey(node_id, "R2", "call_type"),
                        "E_TYPE",
                        f"intrinsic '{fn_name}' requires COMPLEX operand",
                        node_id=node_id,
                    )
                    return None
            elif fn_name in ("MOD", "MODULO", "SIGN", "DIM", "DPROD"):
                if len(val_types) != 2 or any(at.category not in (IntrinsicCategory.INTEGER, IntrinsicCategory.REAL) for _id, at in val_types):
                    _emit_conf(
                        CellKey(node_id, "R2", "call_type"),
                        "E_TYPE",
                        f"intrinsic '{fn_name}' requires two INTEGER or REAL operands",
                        node_id=node_id,
                    )
                    return None
            elif fn_name in ("MIN", "MAX"):
                if len(val_types) < 2 or any(at.category in (IntrinsicCategory.COMPLEX, IntrinsicCategory.LOGICAL) for _id, at in val_types):
                    _emit_conf(
                        CellKey(node_id, "R2", "call_type"),
                        "E_TYPE",
                        f"intrinsic '{fn_name}' does not accept COMPLEX or LOGICAL operands",
                        node_id=node_id,
                    )
                    return None
                cats = {at.category for _id, at in val_types}
                if IntrinsicCategory.CHARACTER in cats and len(cats) > 1:
                    _emit_conf(
                        CellKey(node_id, "R2", "call_type"),
                        "E_TYPE",
                        f"intrinsic '{fn_name}' cannot mix CHARACTER and numeric operands",
                        node_id=node_id,
                    )
                    return None
            elif fn_name in ("IAND", "IOR", "IEOR", "ISHFT", "NOT"):
                if any(at.category is not IntrinsicCategory.INTEGER for _id, at in val_types):
                    _emit_conf(
                        CellKey(node_id, "R2", "call_type"),
                        "E_TYPE",
                        f"bitwise intrinsic '{fn_name}' requires INTEGER operands",
                        node_id=node_id,
                    )
                    return None
            elif fn_name in ("LEN", "LEN_TRIM", "TRIM", "ICHAR", "IACHAR", "REPEAT", "ADJUSTL", "ADJUSTR"):
                if not val_types or val_types[0][1].category is not IntrinsicCategory.CHARACTER:
                    _emit_conf(
                        CellKey(node_id, "R2", "call_type"),
                        "E_TYPE",
                        f"intrinsic '{fn_name}' requires CHARACTER operand",
                        node_id=node_id,
                    )
                    return None
            elif fn_name in ("INDEX", "SCAN", "VERIFY"):
                sec_key = "substring" if fn_name == "INDEX" else "set"
                bound_isv, _ = bind_intrinsic_args(actuals, ("string", sec_key, "back", "kind"))
                if "string" not in bound_isv or sec_key not in bound_isv:
                    _emit_conf(
                        CellKey(node_id, "R2", "call_type"),
                        "E_TYPE",
                        f"intrinsic '{fn_name}' requires two CHARACTER operands",
                        node_id=node_id,
                    )
                    return None
                type_map = {aid: at for _kw, aid, at in arg_types}
                if (
                    type_map[bound_isv["string"]].category is not IntrinsicCategory.CHARACTER
                    or type_map[bound_isv[sec_key]].category is not IntrinsicCategory.CHARACTER
                ):
                    _emit_conf(
                        CellKey(node_id, "R2", "call_type"),
                        "E_TYPE",
                        f"intrinsic '{fn_name}' requires CHARACTER operands",
                        node_id=node_id,
                    )
                    return None
                if "back" in bound_isv and type_map[bound_isv["back"]].category is not IntrinsicCategory.LOGICAL:
                    _emit_conf(
                        CellKey(node_id, "R2", "call_type"),
                        "E_TYPE",
                        f"intrinsic '{fn_name}' BACK argument must have LOGICAL type",
                        node_id=node_id,
                    )
                    return None
                if "kind" in bound_isv and type_map[bound_isv["kind"]].category is not IntrinsicCategory.INTEGER:
                    _emit_conf(
                        CellKey(node_id, "R2", "call_type"),
                        "E_TYPE",
                        f"intrinsic '{fn_name}' KIND argument must have INTEGER type",
                        node_id=node_id,
                    )
                    return None
            elif fn_name in ("CHAR", "ACHAR", "SELECTED_INT_KIND", "SELECTED_REAL_KIND"):
                if not val_types or any(at.category is not IntrinsicCategory.INTEGER for _id, at in val_types):
                    _emit_conf(
                        CellKey(node_id, "R2", "call_type"),
                        "E_TYPE",
                        f"intrinsic '{fn_name}' requires INTEGER operand",
                        node_id=node_id,
                    )
                    return None
            elif fn_name == "SELECTED_CHAR_KIND":
                if len(val_types) != 1 or val_types[0][1].category is not IntrinsicCategory.CHARACTER:
                    _emit_conf(
                        CellKey(node_id, "R2", "call_type"),
                        "E_TYPE",
                        "SELECTED_CHAR_KIND requires CHARACTER operand",
                        node_id=node_id,
                    )
                    return None

            kind_param_node: NodeID | None = None
            if fn_name in ("INDEX", "SCAN", "VERIFY"):
                sec_key2 = "substring" if fn_name == "INDEX" else "set"
                bound_isv2, _ = bind_intrinsic_args(actuals, ("string", sec_key2, "back", "kind"))
                kind_param_node = bound_isv2.get("kind")
            else:
                bound_k, _ = bind_intrinsic_args(
                    actuals,
                    ("x", "y", "kind")
                    if fn_name in ("CMPLX",)
                    else ("a", "kind"),
                )
                if "kind" in bound_k and fn_name in (
                    "INT",
                    "REAL",
                    "CMPLX",
                    "LEN",
                    "LEN_TRIM",
                    "ICHAR",
                    "IACHAR",
                    "CHAR",
                    "ACHAR",
                    "FLOOR",
                    "CEILING",
                    "NINT",
                ):
                    kind_param_node = bound_k["kind"]

            tcases = evaluator.infer_call_type_cases(fn_name, actuals, scope_id, guard, node.origin)
            res_t = tcases[0][1] if tcases else None
            if res_t is None:
                _emit_unsup(
                    CellKey(node_id, "R5", "call_type"),
                    "R5",
                    f"unable to resolve return type for intrinsic '{fn_name}'",
                    node_id,
                )
                return None

            if kind_param_node is not None and isinstance(res_t.kind, ExplicitKind) and isinstance(res_t.kind.expression, IntegerLiteral):
                kw_val = res_t.kind.expression.value
                if kw_val not in ALLOWED_KINDS[res_t.category]:
                    _emit_unsup(
                        CellKey(node_id, "R2", "call_kind"),
                        "R2",
                        f"unsupported kind {kw_val} for intrinsic '{fn_name}'",
                        node_id,
                    )
                    return None

            const_cases = evaluator.eval_const_under_guard(node_id, scope_id, guard)
            const_val = unique_const_if_covered(arena, guard, const_cases)
            if (
                res_t.category is IntrinsicCategory.CHARACTER
                and isinstance(const_val, str)
                and not isinstance(res_t.character_length, ExplicitCharacterLength)
            ):
                res_t = make_intrinsic_type(
                    IntrinsicCategory.CHARACTER,
                    res_t.kind.expression.value if isinstance(res_t.kind, ExplicitKind) and isinstance(res_t.kind.expression, IntegerLiteral) else None,
                    len(const_val),
                )
            builder.set_solved_expr(SolvedExprFact(node_id, guard, res_t, const_val))
            return res_t

        def solve_expr_type(node_id: NodeID, scope_id: ScopeID) -> IntrinsicTypeExpr | None:
            existing_fact = builder.solved_expr(node_id)
            if existing_fact is not None:
                return existing_fact.type_expr
            node = builder.source_node(node_id)
            guard = builder.node_guard(node_id)
            st = node.node_id.structural_path
            tag = str(st[1]) if len(st) > 1 else ""
            if tag == "Literal":
                lit_type = source_scalar_str(node, "lit_type").strip().upper()
                cat = intrinsic_category(lit_type)
                kw: int | None = None
                kind_syn = source_single_field(node, "kind_syntax")
                if (
                    not isinstance(kind_syn, SourceLiteralKindSyntax)
                    or kind_syn.form is SourceLiteralKindForm.NONE
                ) and lit_type in ("CHARACTER", "STRING"):
                    kind_syn = source_single_field(node, "character_kind_prefix")
                if isinstance(kind_syn, SourceLiteralKindSyntax) and kind_syn.form is not SourceLiteralKindForm.NONE:
                    if kind_syn.form is SourceLiteralKindForm.NUMERIC:
                        digits = (
                            kind_syn.spelling[1:]
                            if kind_syn.site is SourceLiteralKindSite.SUFFIX
                            else kind_syn.spelling[:-1]
                        )
                        kw = int(digits)
                    elif (
                        kind_syn.form is SourceLiteralKindForm.NAMED
                        and isinstance(kind_syn.name, SourceNameSyntax)
                    ):
                        nk_cases = evaluator.named_kind_cases(kind_syn.name.spelling, scope_id, guard)
                        covered_nk = (
                            arena.or_(*(kg for kg, _kv, _kp in nk_cases))
                            if nk_cases
                            else arena.false()
                        )
                        if arena.implies(guard, covered_nk) is not Proof.YES:
                            msg = f"named literal kind '{kind_syn.name.spelling}' is unbound or non-constant"
                            builder.record_unbound_reference(
                                ReferenceID(scope_id, node_id, ("literal_kind",)),
                                guard,
                                msg,
                                node_id=node_id,
                            )
                            dc.error("E_UNBOUND", msg)
                            return None
                        kw = nk_cases[0][1]
                    if kw is not None and kw not in ALLOWED_KINDS[cat]:
                        _emit_unsup(
                            CellKey(node_id, "R2", "literal_kind"),
                            "R2",
                            f"unsupported kind {kw} for {cat.name} literal",
                            node_id,
                        )
                        return None

                if lit_type in ("COMPLEX", "DOUBLE_COMPLEX"):
                    comp_nodes = [
                        it.node_id for it in source_field(node, "value") if isinstance(it, SourceChild)
                    ]
                    if len(comp_nodes) != 2:
                        return None
                    ct0 = solve_expr_type(comp_nodes[0], scope_id)
                    ct1 = solve_expr_type(comp_nodes[1], scope_id)
                    if ct0 is None or ct1 is None:
                        return None
                    if ct0.category not in (IntrinsicCategory.INTEGER, IntrinsicCategory.REAL) or ct1.category not in (IntrinsicCategory.INTEGER, IntrinsicCategory.REAL):
                        _emit_conf(
                            CellKey(node_id, "R2", "complex_literal_component"),
                            "E_TYPE",
                            "COMPLEX literal parts must be INTEGER or REAL",
                            node_id=node_id,
                        )
                        return None
                    if kw is None:
                        if lit_type == "DOUBLE_COMPLEX":
                            kw = KIND_DOUBLE
                        else:
                            w0 = effective_width(ct0, int_w, real_w) if ct0.category is IntrinsicCategory.REAL else real_w
                            w1 = effective_width(ct1, int_w, real_w) if ct1.category is IntrinsicCategory.REAL else real_w
                            both_def = (
                                (ct0.category is IntrinsicCategory.INTEGER or isinstance(ct0.kind, DefaultKind))
                                and (ct1.category is IntrinsicCategory.INTEGER or isinstance(ct1.kind, DefaultKind))
                            )
                            kw = None if both_def else max(w0, w1)
                    texpr = make_intrinsic_type(IntrinsicCategory.COMPLEX, kw)
                    ccases = evaluator.eval_const_under_guard(node_id, scope_id, guard)
                    cval = unique_const_if_covered(arena, guard, ccases)
                    builder.set_solved_expr(SolvedExprFact(node_id, guard, texpr, cval))
                    return texpr

                val, _lt = eval_literal_value(node)
                if lit_type == "LOGICAL":
                    texpr = make_intrinsic_type(IntrinsicCategory.LOGICAL, kw)
                elif lit_type in ("DOUBLE", "DOUBLE PRECISION"):
                    texpr = make_intrinsic_type(IntrinsicCategory.REAL, kw or KIND_DOUBLE)
                elif lit_type == "REAL":
                    texpr = make_intrinsic_type(IntrinsicCategory.REAL, kw)
                elif lit_type in ("CHARACTER", "STRING"):
                    clen = len(val) if isinstance(val, str) else None
                    texpr = make_intrinsic_type(IntrinsicCategory.CHARACTER, kw, clen)
                else:
                    texpr = make_intrinsic_type(IntrinsicCategory.INTEGER, kw)
                builder.set_solved_expr(SolvedExprFact(node_id, guard, texpr, val))
                return texpr
            if tag == "UnaryOp":
                op = source_scalar_str(node, "op").strip().upper()
                op_child = source_single_field(node, "operand")
                if not isinstance(op_child, SourceChild):
                    return None
                inner = solve_expr_type(op_child.node_id, scope_id)
                if inner is None:
                    return None
                if op == ".NOT." and inner.category is not IntrinsicCategory.LOGICAL:
                    _emit_conf(
                        CellKey(node_id, "R2", "unary_type"),
                        "E_TYPE",
                        ".NOT. requires LOGICAL operand",
                        node_id=node_id,
                    )
                    return None
                if op in ("+", "-") and not is_numeric(inner.category):
                    _emit_conf(
                        CellKey(node_id, "R2", "unary_type"),
                        "E_TYPE",
                        f"unary '{op}' requires numeric operand",
                        node_id=node_id,
                    )
                    return None
                u_cases = evaluator.eval_const_under_guard(node_id, scope_id, guard)
                u_val = unique_const_if_covered(arena, guard, u_cases)
                builder.set_solved_expr(SolvedExprFact(node_id, guard, inner, u_val))
                return inner
            if tag == "BinaryOp":
                op = source_scalar_str(node, "op").strip().upper()
                lc = source_single_field(node, "left")
                rc = source_single_field(node, "right")
                if not (isinstance(lc, SourceChild) and isinstance(rc, SourceChild)):
                    return None
                lt = solve_expr_type(lc.node_id, scope_id)
                rt = solve_expr_type(rc.node_id, scope_id)
                if lt is None or rt is None:
                    return None
                res_t: IntrinsicTypeExpr | None = None
                if op == "//":
                    if lt.category is IntrinsicCategory.CHARACTER and rt.category is IntrinsicCategory.CHARACTER:
                        ll = char_len_value(lt)
                        rl = char_len_value(rt)
                        res_t = make_intrinsic_type(
                            IntrinsicCategory.CHARACTER,
                            None,
                            (ll + rl) if (ll is not None and rl is not None) else None,
                        )
                elif op in ("+", "-", "*", "/", "**"):
                    res_t = promote_numeric(lt, rt, int_w, real_w)
                elif op in ("==", "/=", ".EQ.", ".NE."):
                    if (
                        lt.category is IntrinsicCategory.CHARACTER
                        and rt.category is IntrinsicCategory.CHARACTER
                    ) or (is_numeric(lt.category) and is_numeric(rt.category)):
                        res_t = make_intrinsic_type(IntrinsicCategory.LOGICAL, None)
                elif op in ("<", "<=", ">", ">=", ".LT.", ".LE.", ".GT.", ".GE."):
                    if (
                        lt.category is IntrinsicCategory.CHARACTER
                        and rt.category is IntrinsicCategory.CHARACTER
                    ) or (
                        is_numeric(lt.category)
                        and is_numeric(rt.category)
                        and lt.category is not IntrinsicCategory.COMPLEX
                        and rt.category is not IntrinsicCategory.COMPLEX
                    ):
                        res_t = make_intrinsic_type(IntrinsicCategory.LOGICAL, None)
                elif op in (".AND.", ".OR.", ".EQV.", ".NEQV."):
                    if lt.category is IntrinsicCategory.LOGICAL and rt.category is IntrinsicCategory.LOGICAL:
                        res_t = make_intrinsic_type(IntrinsicCategory.LOGICAL, None)
                if res_t is None:
                    _emit_conf(
                        CellKey(node_id, "R2", "bin_type"),
                        "E_TYPE",
                        f"incompatible operand types for operator '{op}'",
                        node_id=node_id,
                    )
                    return None
                b_cases = evaluator.eval_const_under_guard(node_id, scope_id, guard)
                b_val = unique_const_if_covered(arena, guard, b_cases)
                builder.set_solved_expr(SolvedExprFact(node_id, guard, res_t, b_val))
                return res_t
            if tag in ("ArrayRef", "SubstringRef"):
                sub_parts = source_substring_parts(node)
                if sub_parts is not None:
                    base_name, base_target_id, lo_id, hi_id = sub_parts
                    for bid in (lo_id, hi_id):
                        if bid is not None:
                            bt = solve_expr_type(bid, scope_id)
                            if bt is None:
                                return None
                            if bt.category is not IntrinsicCategory.INTEGER:
                                _emit_conf(
                                    CellKey(bid, "R3", "substr_bound_type"),
                                    "E_TYPE",
                                    "substring bound must have INTEGER type",
                                    node_id=bid,
                                )
                                return None
                    base_t: IntrinsicTypeExpr | None = None
                    if base_name is not None:
                        ref_id = builder.ref_id_for_node(node_id)
                        bref = resolved_refs.get(ref_id) if ref_id is not None else None
                        if bref is not None and bref.targets.cases:
                            t_gv = entity_type_gvs.get(bref.targets.cases[0].value)
                            if (
                                t_gv is not None
                                and t_gv.cases
                                and isinstance(t_gv.cases[0].value, IntrinsicTypeExpr)
                            ):
                                base_t = t_gv.cases[0].value
                    elif base_target_id is not None:
                        base_t = solve_expr_type(base_target_id, scope_id)
                    if base_t is None:
                        return None
                    if base_t.category is not IntrinsicCategory.CHARACTER:
                        _emit_conf(
                            CellKey(node_id, "R3", "substr_parent_type"),
                            "E_TYPE",
                            "substring parent must be of type CHARACTER",
                            node_id=node_id,
                        )
                        return None
                    scases = evaluator.infer_expr_type_under_guard(node_id, scope_id, guard)
                    res_sub = (
                        scases[0][1]
                        if scases
                        else make_intrinsic_type(IntrinsicCategory.CHARACTER, None, None)
                    )
                    sub_const_cases = evaluator.eval_const_under_guard(node_id, scope_id, guard)
                    sub_const_val = unique_const_if_covered(arena, guard, sub_const_cases)
                    builder.set_solved_expr(SolvedExprFact(node_id, guard, res_sub, sub_const_val))
                    return res_sub
                return None
            if tag == "FunctionCall":
                return _solve_call_expr(node, node_id, scope_id, guard)
            return None

        def solve_select_case_item(
            scope_id: ScopeID,
            case_item: object,
            sel_t: IntrinsicTypeExpr | None,
            seen_stmts: set[NodeID],
        ) -> None:
            if isinstance(case_item, SourceChoice):
                for alt in case_item.alternatives:
                    for sub in alt.items:
                        solve_select_case_item(scope_id, sub, sel_t, seen_stmts)
                return
            if isinstance(case_item, SourceFieldValueChoice):
                for val_alt in case_item.alternatives:
                    solve_select_case_item(scope_id, val_alt.value, sel_t, seen_stmts)
                return
            if not isinstance(case_item, SourceSequenceValue) or len(case_item.items) < 2:
                return
            selectors_val, body_val = case_item.items[0], case_item.items[1]
            sel_items = selectors_val.items if isinstance(selectors_val, SourceSequenceValue) else (selectors_val,)
            seen_bounds: set[NodeID] = set()
            for sel_mapping in sel_items:
                if not isinstance(sel_mapping, SourceMappingValue):
                    continue
                for entry in sel_mapping.entries:
                    if entry.key in ("low", "high") and isinstance(entry.value, SourceChild):
                        bid = entry.value.node_id
                        if bid in seen_bounds:
                            continue
                        seen_bounds.add(bid)
                        bt = solve_expr_type(bid, scope_id)
                        if sel_t is not None and bt is not None and sel_t.category is not bt.category:
                            _emit_conf(
                                CellKey(bid, "R2", "select_case_bound_type"),
                                "E_TYPE",
                                f"SELECT CASE bound type {bt.category.value} does not match selector type {sel_t.category.value}",
                                node_id=bid,
                            )
            solve_stmt_field_value(scope_id, body_val, seen_stmts)

        def solve_stmt_field_value(
            scope_id: ScopeID,
            val: object,
            seen_stmts: set[NodeID],
        ) -> None:
            if isinstance(val, SourceChild):
                solve_stmt_node(scope_id, val.node_id, seen_stmts)
            elif isinstance(val, SourceChoice):
                for alt in val.alternatives:
                    for sub in alt.items:
                        solve_stmt_field_value(scope_id, sub, seen_stmts)
            elif isinstance(val, SourceFieldValueChoice):
                for val_alt in val.alternatives:
                    solve_stmt_field_value(scope_id, val_alt.value, seen_stmts)
            elif isinstance(val, SourceSequenceValue):
                for seq_sub in val.items:
                    solve_stmt_field_value(scope_id, seq_sub, seen_stmts)

        def solve_stmt_node(
            scope_id: ScopeID,
            child_id: NodeID,
            seen_stmts: set[NodeID],
        ) -> None:
            if child_id in seen_stmts or not builder.has_source_node(child_id):
                return
            seen_stmts.add(child_id)
            stmt = builder.source_node(child_id)
            st = stmt.node_id.structural_path
            tag = str(st[1]) if len(st) > 1 else ""
            if tag == "Assignment":
                tgt = source_single_field(stmt, "target")
                val = source_single_field(stmt, "value")
                if isinstance(tgt, SourceChild) and isinstance(val, SourceChild):
                    lt = solve_expr_type(tgt.node_id, scope_id)
                    rt = solve_expr_type(val.node_id, scope_id)
                    if lt is not None and rt is not None:
                        ok_log = (
                            (lt.category is IntrinsicCategory.LOGICAL)
                            == (rt.category is IntrinsicCategory.LOGICAL)
                        )
                        ok_chr = (
                            (lt.category is IntrinsicCategory.CHARACTER)
                            == (rt.category is IntrinsicCategory.CHARACTER)
                        )
                        if not (ok_log and ok_chr):
                            _emit_conf(
                                CellKey(child_id, "R2", "assign_type"),
                                "E_TYPE",
                                f"incompatible assignment types {lt.category.value} = {rt.category.value}",
                                node_id=child_id,
                            )
            elif tag == "IoStatement":
                for item in source_field(stmt, "io_list"):
                    if isinstance(item, SourceChild):
                        solve_expr_type(item.node_id, scope_id)
            elif tag == "IfBlock":
                cond = source_single_field(stmt, "condition")
                if isinstance(cond, SourceChild):
                    ct = solve_expr_type(cond.node_id, scope_id)
                    if ct is not None and ct.category is not IntrinsicCategory.LOGICAL:
                        _emit_conf(
                            CellKey(child_id, "R2", "if_cond_type"),
                            "E_TYPE",
                            "IF condition must have LOGICAL type",
                            node_id=child_id,
                        )
                for fld_name in ("then_body", "else_if_blocks", "else_body"):
                    for item in source_field(stmt, fld_name):
                        solve_stmt_field_value(scope_id, item, seen_stmts)
            elif tag == "DoLoop":
                if source_scalar_bool(stmt, "is_do_while", False):
                    wcond = source_single_field(stmt, "while_condition")
                    if isinstance(wcond, SourceChild):
                        wt = solve_expr_type(wcond.node_id, scope_id)
                        if wt is not None and wt.category is not IntrinsicCategory.LOGICAL:
                            _emit_conf(
                                CellKey(child_id, "R2", "do_while_cond"),
                                "E_TYPE",
                                "DO WHILE condition must have LOGICAL type",
                                node_id=child_id,
                            )
                else:
                    loop_var = source_scalar_str(stmt, "var_name").strip().lower()
                    if loop_var:
                        arms = decls_by_key.get((scope_id, loop_var), ())
                        if arms:
                            type_gv = entity_type_gvs[arms[0].entity_id]
                            if any(
                                isinstance(c.value, IntrinsicTypeExpr)
                                and c.value.category not in (IntrinsicCategory.INTEGER, IntrinsicCategory.REAL)
                                for c in type_gv.cases
                            ):
                                _emit_conf(
                                    CellKey(child_id, "R2", "do_var_type"),
                                    "E_TYPE",
                                    f"DO loop variable '{loop_var}' must be INTEGER or REAL",
                                    node_id=child_id,
                                )
                    for bfld_name in ("start", "end", "step"):
                        bfld = source_single_field(stmt, bfld_name)
                        if isinstance(bfld, SourceChild):
                            bt = solve_expr_type(bfld.node_id, scope_id)
                            if bt is not None and (
                                bt.category not in (IntrinsicCategory.INTEGER, IntrinsicCategory.REAL)
                            ):
                                _emit_conf(
                                    CellKey(child_id, "R2", f"do_{bfld_name}_type"),
                                    "E_TYPE",
                                    f"DO loop {bfld_name} must be INTEGER or REAL",
                                    node_id=child_id,
                                )
                for item in source_field(stmt, "body"):
                    solve_stmt_field_value(scope_id, item, seen_stmts)
            elif tag == "SelectCase":
                expr_f = source_single_field(stmt, "expression")
                sel_t = solve_expr_type(expr_f.node_id, scope_id) if isinstance(expr_f, SourceChild) else None
                if sel_t is not None and sel_t.category not in (
                    IntrinsicCategory.INTEGER,
                    IntrinsicCategory.LOGICAL,
                    IntrinsicCategory.CHARACTER,
                ):
                    _emit_conf(
                        CellKey(child_id, "R3", "select_case_type"),
                        "E_TYPE",
                        f"SELECT CASE expression cannot have type {sel_t.category.value}",
                        node_id=child_id,
                    )
                for case_item in source_field(stmt, "cases"):
                    solve_select_case_item(scope_id, case_item, sel_t, seen_stmts)
                for item in source_field(stmt, "default_body"):
                    solve_stmt_field_value(scope_id, item, seen_stmts)
            elif tag == "ComputedGoto":
                expr_f = source_single_field(stmt, "expression")
                if isinstance(expr_f, SourceChild):
                    et = solve_expr_type(expr_f.node_id, scope_id)
                    if et is not None and et.category is not IntrinsicCategory.INTEGER:
                        _emit_conf(
                            CellKey(child_id, "R2", "computed_goto_type"),
                            "E_TYPE",
                            "computed GOTO index must have INTEGER type",
                            node_id=child_id,
                        )
            elif tag == "ArithmeticIf":
                expr_f = source_single_field(stmt, "expression")
                if isinstance(expr_f, SourceChild):
                    et = solve_expr_type(expr_f.node_id, scope_id)
                    if et is not None and et.category not in (IntrinsicCategory.INTEGER, IntrinsicCategory.REAL):
                        _emit_conf(
                            CellKey(child_id, "R2", "arith_if_type"),
                            "E_TYPE",
                            "arithmetic IF expression must be INTEGER or REAL",
                            node_id=child_id,
                        )

        for unit in builder.units():
            unit_node = builder.source_node(unit.unit_node_id)
            seen_stmts: set[NodeID] = set()
            for phase, child_id in iter_unit_body_nodes(builder, unit_node):
                if phase not in (SourceUnitBodyPhase.EXECUTION, SourceUnitBodyPhase.GUARDED):
                    continue
                solve_stmt_node(unit.unit_scope, child_id, seen_stmts)

        for domain_name in ("entities", "references", "types", "values"):
            builder.freeze_domain(domain_name, stage_name="semantic-solve", completed_pass=self.name)
        ctx.solved_program = StageToken(
            "semantic-solve", self.name, ("entities", "references", "types", "values")
        )
        if dc.has_errors:
            return PassResult.failure(dc, partial_output=input_data)
        return PassResult.success(input_data, diagnostics=dc)
