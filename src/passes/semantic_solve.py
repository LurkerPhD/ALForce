"""WP2.6 Pass 1: solve PARAMETER SCCs, guarded types, and reference bindings."""

from __future__ import annotations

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
)
from src.hir.semantic_plans import BoundDeclaration, Initializer, NoInitializer, NoShape, NoStorage, StorageBinding
from src.hir.semantic_values import (
    BoundReference,
    CoverageEvidenceKind,
    DefaultCharacterLength,
    DefaultKind,
    EntityID,
    EntityKind,
    ExplicitKind,
    GuardedCase,
    GuardedValue,
    GuardID,
    IntegerLiteral,
    IntentMode,
    IntrinsicCategory,
    IntrinsicTypeExpr,
    NoCharacterLength,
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
    SourceNode,
    SourceNodeKind,
    SourceScalarValue,
    SourceSequenceValue,
    SourceUnitBodyPhase,
)
from src.passes.infrastructure import (
    DiagnosticCollector,
    Pass,
    PassContext,
    PassResult,
)
from src.passes.scope_collect import iter_unit_body_nodes

_ALLOWED_KINDS: dict[IntrinsicCategory, frozenset[int]] = {
    IntrinsicCategory.INTEGER: frozenset({1, 2, 4, 8}),
    IntrinsicCategory.REAL: frozenset({4, 8}),
    IntrinsicCategory.LOGICAL: frozenset({1, 2, 4, 8}),
}

_CONST_VALUE = int | float | bool


def _collect_node_ref_names(builder: SemanticBuilder, node_id: NodeID, out: set[str]) -> None:
    if not builder.has_source_node(node_id):
        return
    node = builder.source_node(node_id)
    if node.kind is SourceNodeKind.DESIGNATOR:
        name = source_scalar_str(node, "name") or source_scalar_str(node, "base_name")
        if name:
            out.add(name.strip().lower())
        return
    for fld in node.fields:
        for item in fld.items:
            if isinstance(item, SourceChild):
                _collect_node_ref_names(builder, item.node_id, out)


def _eval_literal_value(node: SourceNode) -> tuple[_CONST_VALUE | None, str]:
    val_item = source_single_field(node, "value")
    lit_type = source_scalar_str(node, "lit_type").strip().upper()
    if not isinstance(val_item, SourceScalarValue):
        return None, lit_type
    raw = val_item.value
    if lit_type == "LOGICAL":
        return bool(raw), lit_type
    if lit_type in ("DOUBLE", "DOUBLE PRECISION", "REAL"):
        if isinstance(raw, str):
            norm = raw.replace("d", "e").replace("D", "E")
            return float(norm), lit_type
        if isinstance(raw, (int, float)) and not isinstance(raw, bool):
            return float(raw), lit_type
        return None, lit_type
    if lit_type == "INTEGER":
        if isinstance(raw, int) and not isinstance(raw, bool):
            return raw, lit_type
        if isinstance(raw, str):
            return int(raw), lit_type
    return None, lit_type


def _intrinsic_category(var_type: str) -> IntrinsicCategory:
    vt = var_type.strip().upper()
    if vt == "INTEGER":
        return IntrinsicCategory.INTEGER
    if vt in ("REAL", "DOUBLE PRECISION", "DOUBLE"):
        return IntrinsicCategory.REAL
    return IntrinsicCategory.LOGICAL


def _make_intrinsic_type(category: IntrinsicCategory, kind_val: int | None) -> IntrinsicTypeExpr:
    selector = (
        ExplicitKind(IntegerLiteral(kind_val, DefaultKind()))
        if kind_val is not None and kind_val > 0
        else DefaultKind()
    )
    char_len = DefaultCharacterLength() if category is IntrinsicCategory.CHARACTER else NoCharacterLength()
    return IntrinsicTypeExpr(category=category, kind=selector, character_length=char_len)


def _is_numeric(cat: IntrinsicCategory) -> bool:
    return cat in (IntrinsicCategory.INTEGER, IntrinsicCategory.REAL)


def _effective_width(texpr: IntrinsicTypeExpr, int_w: int, real_w: int) -> int:
    if isinstance(texpr.kind, ExplicitKind) and isinstance(texpr.kind.expression, IntegerLiteral):
        return texpr.kind.expression.value
    if texpr.category is IntrinsicCategory.REAL:
        return real_w
    return int_w


def _promote_numeric(
    left: IntrinsicTypeExpr, right: IntrinsicTypeExpr, int_w: int, real_w: int
) -> IntrinsicTypeExpr | None:
    if not _is_numeric(left.category) or not _is_numeric(right.category):
        return None
    lw = _effective_width(left, int_w, real_w)
    rw = _effective_width(right, int_w, real_w)
    if left.category is IntrinsicCategory.REAL or right.category is IntrinsicCategory.REAL:
        res_w = max(lw if left.category is IntrinsicCategory.REAL else real_w,
                    rw if right.category is IntrinsicCategory.REAL else real_w)
        if left.category is IntrinsicCategory.REAL and isinstance(left.kind, DefaultKind) and right.category is IntrinsicCategory.INTEGER:
            return left
        if right.category is IntrinsicCategory.REAL and isinstance(right.kind, DefaultKind) and left.category is IntrinsicCategory.INTEGER:
            return right
        return _make_intrinsic_type(IntrinsicCategory.REAL, res_w)
    if isinstance(left.kind, DefaultKind) and isinstance(right.kind, DefaultKind):
        return _make_intrinsic_type(IntrinsicCategory.INTEGER, None)
    return _make_intrinsic_type(IntrinsicCategory.INTEGER, max(lw, rw))


def _apply_unary_const(op: str, val: _CONST_VALUE) -> _CONST_VALUE | None:
    if op == "+":
        return +val if isinstance(val, (int, float)) and not isinstance(val, bool) else None
    if op == "-":
        return -val if isinstance(val, (int, float)) and not isinstance(val, bool) else None
    if op == ".NOT.":
        return (not val) if isinstance(val, bool) else None
    return None


def _apply_binary_const(op: str, lv: _CONST_VALUE, rv: _CONST_VALUE) -> _CONST_VALUE | None:
    if op in (".AND.", ".OR.", ".EQV.", ".NEQV."):
        if not (isinstance(lv, bool) and isinstance(rv, bool)):
            return None
        if op == ".AND.":
            return lv and rv
        if op == ".OR.":
            return lv or rv
        if op == ".EQV.":
            return lv == rv
        return lv != rv
    if isinstance(lv, bool) or isinstance(rv, bool):
        return None
    if op == "+":
        return lv + rv
    if op == "-":
        return lv - rv
    if op == "*":
        return lv * rv
    if op == "/":
        if rv == 0:
            return None
        if isinstance(lv, int) and isinstance(rv, int):
            quotient = abs(lv) // abs(rv)
            return -quotient if (lv < 0) != (rv < 0) else quotient
        return lv / rv
    if op == "**":
        return lv ** rv
    if op in ("==", ".EQ."):
        return lv == rv
    if op in ("/=", ".NE."):
        return lv != rv
    if op in ("<", ".LT."):
        return lv < rv
    if op in ("<=", ".LE."):
        return lv <= rv
    if op in (">", ".GT."):
        return lv > rv
    if op in (">=", ".GE."):
        return lv >= rv
    return None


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

        decls_by_key = builder.scope_decls_by_key()
        arms_by_entity: dict[EntityID, list[CollectedDeclArm]] = {}
        param_entities_by_key: dict[tuple[ScopeID, str], EntityID] = {}
        for (scope_id, name), arms in decls_by_key.items():
            eid = arms[0].entity_id
            arms_by_entity[eid] = list(arms)
            if any(arm.is_parameter for arm in arms):
                param_entities_by_key[(scope_id, name)] = eid
                builder.get_or_create_cell(CellKey(eid, "R2", "param_value"))

        for (scope_id, _name), eid in param_entities_by_key.items():
            dep_names: set[str] = set()
            for arm in arms_by_entity[eid]:
                if arm.initializer_node is not None:
                    _collect_node_ref_names(builder, arm.initializer_node, dep_names)
            for dep_name in dep_names:
                dep_eid = param_entities_by_key.get((scope_id, dep_name))
                if dep_eid is not None:
                    builder.add_dependency(
                        CellKey(eid, "R2", "param_value"),
                        CellKey(dep_eid, "R2", "param_value"),
                    )

        def eval_const_under_guard(
            node_id: NodeID, scope_id: ScopeID, active_guard: GuardID
        ) -> list[tuple[GuardID, _CONST_VALUE, tuple[OriginID, ...]]]:
            if arena.satisfiable(active_guard) is Proof.NO:
                return []
            node = builder.source_node(node_id)
            st = node.node_id.structural_path
            tag = str(st[1]) if len(st) > 1 else ""
            if tag == "Literal":
                val, _lt = _eval_literal_value(node)
                if val is None:
                    return []
                return [(active_guard, val, (node.origin,))]
            if tag == "Identifier":
                raw = source_scalar_str(node, "name") or source_scalar_str(node, "base_name")
                dep_eid = param_entities_by_key.get((scope_id, raw.strip().lower()))
                if dep_eid is None:
                    return []
                pv = builder.param_value(dep_eid)
                if pv is None:
                    return []
                out: list[tuple[GuardID, _CONST_VALUE, tuple[OriginID, ...]]] = []
                for case in pv.cases:
                    inter = arena.and_(active_guard, case.guard)
                    if arena.satisfiable(inter) is not Proof.NO:
                        out.append((inter, case.value, (*case.provenance, node.origin)))
                return out
            if tag == "UnaryOp":
                op = source_scalar_str(node, "op").strip().upper()
                op_child = source_single_field(node, "operand")
                if not isinstance(op_child, SourceChild):
                    return []
                inner = eval_const_under_guard(op_child.node_id, scope_id, active_guard)
                out_u: list[tuple[GuardID, _CONST_VALUE, tuple[OriginID, ...]]] = []
                for g, v, prov in inner:
                    res = _apply_unary_const(op, v)
                    if res is not None:
                        out_u.append((g, res, (*prov, node.origin)))
                return out_u
            if tag == "BinaryOp":
                op = source_scalar_str(node, "op").strip().upper()
                lc = source_single_field(node, "left")
                rc = source_single_field(node, "right")
                if not (isinstance(lc, SourceChild) and isinstance(rc, SourceChild)):
                    return []
                lcases = eval_const_under_guard(lc.node_id, scope_id, active_guard)
                rcases = eval_const_under_guard(rc.node_id, scope_id, active_guard)
                out_b: list[tuple[GuardID, _CONST_VALUE, tuple[OriginID, ...]]] = []
                for lg, lv, lprov in lcases:
                    for rg, rv, rprov in rcases:
                        inter = arena.and_(lg, rg)
                        if arena.satisfiable(inter) is Proof.NO:
                            continue
                        res = _apply_binary_const(op, lv, rv)
                        if res is not None:
                            out_b.append((inter, res, (*lprov, *rprov, node.origin)))
                return out_b
            return []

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
            cases: list[GuardedCase[_CONST_VALUE]] = []
            for arm in arms:
                if not arm.is_parameter or arm.initializer_node is None:
                    continue
                folded = eval_const_under_guard(arm.initializer_node, arm.scope_id, arm.guard)
                covered_arm = arena.or_(*(g for g, _v, _p in folded)) if folded else arena.false()
                if arena.implies(arm.guard, covered_arm) is not Proof.YES:
                    _emit_unsup(
                        key,
                        "R2",
                        f"PARAMETER '{arm.var_name}' initializer is not constant across its guard",
                        arm.decl_node_id,
                    )
                    return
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
            eid = arms[0].entity_id
            type_cases: list[GuardedCase[TypeExpr]] = []
            role_cases: list[GuardedCase[Role]] = []
            init_cases: list[GuardedCase[Initializer | NoInitializer]] = []
            storage_cases: list[GuardedCase[StorageBinding]] = []
            arm_guards: list[GuardID] = []

            for arm in arms:
                arm_guards.append(arm.guard)
                cat = _intrinsic_category(arm.var_type)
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

                if arm.var_type == "DOUBLE PRECISION":
                    type_cases.append(
                        GuardedCase(
                            arm.guard,
                            _make_intrinsic_type(IntrinsicCategory.REAL, 8),
                            (arm.origin,),
                        )
                    )
                elif arm.kind_selector_node is not None:
                    kvals = eval_const_under_guard(arm.kind_selector_node, scope_id, arm.guard)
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
                    for kg, kv, kprov in kvals:
                        if not isinstance(kv, int) or isinstance(kv, bool) or kv not in _ALLOWED_KINDS[cat]:
                            _emit_unsup(
                                CellKey(arm.kind_selector_node, "R2", "kind"),
                                "R2",
                                f"unsupported kind selector value {kv!r} for {cat.name}",
                                arm.kind_selector_node,
                            )
                            continue
                        type_cases.append(
                            GuardedCase(kg, _make_intrinsic_type(cat, kv), (*kprov, arm.origin))
                        )
                elif arm.kind_selector_token.isdigit():
                    kw = int(arm.kind_selector_token)
                    if kw not in _ALLOWED_KINDS[cat]:
                        _emit_unsup(
                            CellKey(arm.decl_node_id, "R2", "kind"),
                            "R2",
                            f"unsupported kind selector {kw} for {cat.name}",
                            arm.decl_node_id,
                        )
                        continue
                    type_cases.append(
                        GuardedCase(arm.guard, _make_intrinsic_type(cat, kw), (arm.origin,))
                    )
                elif arm.kind_value > 0:
                    if arm.kind_value not in _ALLOWED_KINDS[cat]:
                        _emit_unsup(
                            CellKey(arm.decl_node_id, "R2", "kind"),
                            "R2",
                            f"unsupported kind value {arm.kind_value} for {cat.name}",
                            arm.decl_node_id,
                        )
                        continue
                    type_cases.append(
                        GuardedCase(arm.guard, _make_intrinsic_type(cat, arm.kind_value), (arm.origin,))
                    )
                else:
                    type_cases.append(
                        GuardedCase(arm.guard, _make_intrinsic_type(cat, None), (arm.origin,))
                    )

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
            builder.add_reference(
                ref.reference_id,
                BoundReference(
                    reference_id=ref.reference_id,
                    source_domain=ref.guard,
                    targets=target_gv,
                    association_path=(),
                    access_plan_id=access_plan_id if ref.node_id else NoPlan(PlanFamily.ACCESS),
                    value_type=val_type_gv,
                    object_type=val_type_gv,
                ),
            )
            builder.associate_node_record(ref.node_id, access_plan_id)
            first_type = ref_type_cases[0].value if ref_type_cases else None
            if isinstance(first_type, IntrinsicTypeExpr):
                builder.set_solved_expr(
                    SolvedExprFact(ref.node_id, ref.guard, first_type)
                )

        def solve_expr_type(node_id: NodeID) -> IntrinsicTypeExpr | None:
            existing_fact = builder.solved_expr(node_id)
            if existing_fact is not None:
                return existing_fact.type_expr
            node = builder.source_node(node_id)
            guard = builder.node_guard(node_id)
            st = node.node_id.structural_path
            tag = str(st[1]) if len(st) > 1 else ""
            if tag == "Literal":
                val, lit_type = _eval_literal_value(node)
                kind_syn = source_single_field(node, "kind_syntax")
                kw: int | None = None
                if isinstance(kind_syn, SourceLiteralKindSyntax):
                    if kind_syn.form is SourceLiteralKindForm.NUMERIC and kind_syn.site is SourceLiteralKindSite.SUFFIX:
                        kw = int(kind_syn.spelling[1:])
                    elif kind_syn.form is SourceLiteralKindForm.NAMED and hasattr(kind_syn.name, "spelling"):
                        pass
                if lit_type == "LOGICAL":
                    texpr = _make_intrinsic_type(IntrinsicCategory.LOGICAL, kw)
                elif lit_type in ("DOUBLE", "DOUBLE PRECISION"):
                    texpr = _make_intrinsic_type(IntrinsicCategory.REAL, kw or 8)
                elif lit_type == "REAL":
                    texpr = _make_intrinsic_type(IntrinsicCategory.REAL, kw)
                elif lit_type in ("CHARACTER", "STRING"):
                    texpr = _make_intrinsic_type(IntrinsicCategory.CHARACTER, kw)
                else:
                    texpr = _make_intrinsic_type(IntrinsicCategory.INTEGER, kw)
                builder.set_solved_expr(SolvedExprFact(node_id, guard, texpr, val))
                return texpr
            if tag == "UnaryOp":
                op = source_scalar_str(node, "op").strip().upper()
                op_child = source_single_field(node, "operand")
                if not isinstance(op_child, SourceChild):
                    return None
                inner = solve_expr_type(op_child.node_id)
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
                if op in ("+", "-") and not _is_numeric(inner.category):
                    _emit_conf(
                        CellKey(node_id, "R2", "unary_type"),
                        "E_TYPE",
                        f"unary '{op}' requires numeric operand",
                        node_id=node_id,
                    )
                    return None
                builder.set_solved_expr(SolvedExprFact(node_id, guard, inner))
                return inner
            if tag == "BinaryOp":
                op = source_scalar_str(node, "op").strip().upper()
                lc = source_single_field(node, "left")
                rc = source_single_field(node, "right")
                if not (isinstance(lc, SourceChild) and isinstance(rc, SourceChild)):
                    return None
                lt = solve_expr_type(lc.node_id)
                rt = solve_expr_type(rc.node_id)
                if lt is None or rt is None:
                    return None
                res_t: IntrinsicTypeExpr | None = None
                if op in ("+", "-", "*", "/", "**"):
                    res_t = _promote_numeric(lt, rt, int_w, real_w)
                elif op in ("==", "/=", "<", "<=", ">", ">=", ".EQ.", ".NE.", ".LT.", ".LE.", ".GT.", ".GE."):
                    if _is_numeric(lt.category) and _is_numeric(rt.category):
                        res_t = _make_intrinsic_type(IntrinsicCategory.LOGICAL, None)
                elif op in (".AND.", ".OR.", ".EQV.", ".NEQV."):
                    if lt.category is IntrinsicCategory.LOGICAL and rt.category is IntrinsicCategory.LOGICAL:
                        res_t = _make_intrinsic_type(IntrinsicCategory.LOGICAL, None)
                if res_t is None:
                    _emit_conf(
                        CellKey(node_id, "R2", "bin_type"),
                        "E_TYPE",
                        f"incompatible operand types for operator '{op}'",
                        node_id=node_id,
                    )
                    return None
                builder.set_solved_expr(SolvedExprFact(node_id, guard, res_t))
                return res_t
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
                        bt = solve_expr_type(bid)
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
                    lt = solve_expr_type(tgt.node_id)
                    rt = solve_expr_type(val.node_id)
                    if lt is not None and rt is not None:
                        ok = (
                            (lt.category is IntrinsicCategory.LOGICAL)
                            == (rt.category is IntrinsicCategory.LOGICAL)
                        )
                        if not ok:
                            _emit_conf(
                                CellKey(child_id, "R2", "assign_type"),
                                "E_TYPE",
                                "incompatible LOGICAL/numeric assignment",
                                node_id=child_id,
                            )
            elif tag == "IoStatement":
                for item in source_field(stmt, "io_list"):
                    if isinstance(item, SourceChild):
                        solve_expr_type(item.node_id)
            elif tag == "IfBlock":
                cond = source_single_field(stmt, "condition")
                if isinstance(cond, SourceChild):
                    ct = solve_expr_type(cond.node_id)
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
                        wt = solve_expr_type(wcond.node_id)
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
                            bt = solve_expr_type(bfld.node_id)
                            if bt is not None and not _is_numeric(bt.category):
                                _emit_conf(
                                    CellKey(child_id, "R2", f"do_{bfld_name}_type"),
                                    "E_TYPE",
                                    f"DO loop {bfld_name} must be numeric",
                                    node_id=child_id,
                                )
                for item in source_field(stmt, "body"):
                    solve_stmt_field_value(scope_id, item, seen_stmts)
            elif tag == "SelectCase":
                expr_f = source_single_field(stmt, "expression")
                sel_t = solve_expr_type(expr_f.node_id) if isinstance(expr_f, SourceChild) else None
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
                    et = solve_expr_type(expr_f.node_id)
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
                    et = solve_expr_type(expr_f.node_id)
                    if et is not None and not _is_numeric(et.category):
                        _emit_conf(
                            CellKey(child_id, "R2", "arith_if_type"),
                            "E_TYPE",
                            "arithmetic IF expression must be numeric",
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
