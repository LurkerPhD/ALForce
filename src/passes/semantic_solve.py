"""WP2.6 Pass 1: solve PARAMETER SCCs, guarded types, and reference bindings."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from typing import Any

from src.hir.bound_program import BoundEntity
from src.hir.associations import AssociationStepKind
from src.hir.guards import GuardArena, Proof
from src.hir.semantic_builder import (
    CellKey,
    CollectedDeclArm,
    CollectedDerivedTypeRecord,
    CollectedEntryRecord,
    CollectedInterfaceProcedure,
    CollectedTypeBindingRecord,
    CollectedUnitRecord,
    ProcedureActualType,
    ResolvedCallOverride,
    SemanticBuilder,
    SolvedExprFact,
    SourceDimSpec,
    StageToken,
    extract_call_via_step_subscripts_from_tokens,
    interface_type_str_to_expr,
    is_assignment_shaped_data_stmt,
    make_guarded_value,
    normalize_derived_type_spelling,
    source_actual_nodes,
    source_actual_variants,
    source_has_guarded_actuals,
    source_array_subscripts,
    source_field,
    source_implied_do_all_parts,
    source_scalar_bool,
    source_scalar_int,
    source_scalar_str,
    source_single_field,
    source_substring_parts,
    unwrap_percent_val_node,
)
from src.hir.semantic_plans import (
    BoundDeclaration,
    BoundExpression,
    ConstructTokenHeader,
    DimensionPlan,
    Initializer,
    NoBoundExpression,
    NoInitializer,
    NoShape,
    NoTypeExpr,
    NoStorage,
    ShapeForm,
    ShapeSpec,
    ShapeState,
    StorageBinding,
)
from src.hir.semantic_values import (
    AssumedCharacterLength,
    AssumedTypeExpr,
    BoundReference,
    ConfigDomainStatus,
    ConstArrayValue,
    CoverageEvidenceKind,
    DefaultKind,
    DeferredCharacterLength,
    DerivedTypeExpr,
    EntityID,
    EntityKind,
    ExplicitCharacterLength,
    ExplicitKind,
    FileID,
    GuardedCase,
    GuardedValue,
    GuardID,
    IntegerLiteral,
    IntentMode,
    IntrinsicCategory,
    IntrinsicTypeExpr,
    InvalidSubdomainRecord,
    SpecificationCharacterLength,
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
    ScopeKind,
    StorageID,
    StorageKind,
    TypeExpr,
    TypeID,
    UnlimitedPolymorphicTypeExpr,
)
from src.hir.source_model import (
    ActualKeywordToken,
    GuardedExpressionActual,
    SourceActual,
    SourceChild,
    SourceChoice,
    SourceFieldValueChoice,
    SourceLiteralKindForm,
    SourceLiteralKindSite,
    SourceLiteralKindSyntax,
    SourceMappingValue,
    SourceScalarValue,
    SourceNameSyntax,
    SourceNode,
    SourceNodeKind,
    SourceSequenceValue,
    SourceTypeSelectorSyntax,
    SourceUnitBodyPhase,
)
from src.intrinsics import (
    ARRAY_TRANSFORM_DUMMY_NAMES,
    ELEMENTAL_INTRINSICS,
    KEYWORD_DUMMY_ORDER,
    KIND_SELECTOR_VALUE_ARITY,
    TYPE_ONLY_INQUIRY_INTRINSICS,
)
from src.kind_defaults import KIND_DOUBLE
from src.lexer.lexer import operator_name as operator_interface_name
from src.passes.infrastructure import (
    DiagnosticCollector,
    Pass,
    PassContext,
    PassResult,
)
from src.passes.scope_collect import iter_unit_body_nodes
from src.passes.solve_array_const import coerce_const_for_decl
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


def _split_iface_ret_spec(raw_spec: str) -> tuple[str, int, str]:
    """Parse an interface return/entity type string into ``(base_type, kind_value, kind_name)``."""
    raw_u = raw_spec.strip().upper()
    if raw_u == "DOUBLE PRECISION":
        return "REAL", 8, ""
    if raw_u == "DOUBLE COMPLEX":
        return "COMPLEX", 8, ""
    if (raw_u.startswith("TYPE(") or raw_u.startswith("CLASS(")) and raw_u.endswith(")"):
        return raw_u, 0, ""
    if "*" in raw_u:
        p_base, p_k = raw_u.split("*", 1)
        vt = p_base.strip()
        kw = int(p_k.strip()) if p_k.strip().isdigit() else 0
        if vt == "COMPLEX" and kw in (8, 16, 32):
            kw //= 2
        return vt, kw, ""
    if "(" in raw_u and raw_u.endswith(")"):
        vt, inner_rt = raw_u.split("(", 1)
        vt = vt.strip()
        inner_rt = inner_rt[:-1].strip()
        if inner_rt.startswith("KIND="):
            inner_rt = inner_rt[5:].strip()
        if inner_rt.isdigit():
            return vt, int(inner_rt), ""
        if inner_rt and vt != "CHARACTER":
            return vt, 0, inner_rt.lower()
        return vt, 0, ""
    return raw_u, 0, ""


def _implicit_spec_for_name(
    builder: SemanticBuilder,
    arena: GuardArena,
    scope_id: ScopeID,
    name: str,
    guard: GuardID,
) -> tuple[str, int, int, str, bool, NodeID | None]:
    """Return ``(var_type, kind_value, char_len_value, char_len_name, char_len_inquiry, char_len_expr_node)`` from IMPLICIT rules."""
    first_ch = name[:1].lower()
    imp_rule = next(
        (
            r
            for r in reversed(builder.implicit_rules_for_scope(scope_id))
            if r.letter == first_ch
            and arena.satisfiable(arena.and_(guard, r.guard)) is not Proof.NO
        ),
        None,
    )
    if imp_rule is not None:
        vt = imp_rule.var_type.strip().upper()
        if vt == "CHARACTER":
            has_expr = bool(imp_rule.length_name or imp_rule.length_expr_node is not None)
            clen = imp_rule.kind_or_len if imp_rule.kind_or_len > 0 else (0 if has_expr else 1)
            return vt, 0, clen, imp_rule.length_name, imp_rule.length_inquiry, imp_rule.length_expr_node
        kw = imp_rule.kind_or_len if imp_rule.kind_or_len > 0 else 0
        return vt, kw, 0, "", False, None
    return ("INTEGER" if first_ch in "ijklmn" else "REAL"), 0, 0, "", False, None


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

        input_missing_by_scope: dict[ScopeID, list[GuardID]] = {}
        for _im_rec in builder.invalid_subdomains():
            if _im_rec.status is ConfigDomainStatus.INPUT_MISSING:
                input_missing_by_scope.setdefault(_im_rec.scope_id, []).append(_im_rec.guard)

        def _scope_invalid_guard(sc: ScopeID) -> GuardID:
            guards_inv: list[GuardID] = []
            for rec in builder.invalid_subdomains():
                cur: ScopeID | None = sc
                while cur is not None:
                    if cur == rec.scope_id:
                        guards_inv.append(rec.guard)
                        break
                    cur = builder.parent_scope_of(cur) or cur.parent
            return arena.or_(*guards_inv) if guards_inv else arena.false()

        def _guard_in_input_missing_subdomain(sc: ScopeID, g: GuardID) -> bool:
            if g == arena.true() or not input_missing_by_scope:
                return False
            guards_im: list[GuardID] = []
            cur: ScopeID | None = sc
            while cur is not None:
                guards_im.extend(input_missing_by_scope.get(cur, ()))
                cur = builder.parent_scope_of(cur) or cur.parent
            if not guards_im:
                return False
            return arena.implies(g, arena.or_(*guards_im)) is Proof.YES

        def _narrow_conflict_to_valid_domain(
            gv: Any,
            domain: GuardID,
            eid: EntityID,
            label: str,
            var_name: str,
        ) -> tuple[Any, bool]:
            if gv.conflict == arena.false():
                return gv, True
            if label == "type":
                file_im_guards = [
                    g_im
                    for sc_im, gs_im in input_missing_by_scope.items()
                    if sc_im.file_id == eid.scope.file_id
                    for g_im in gs_im
                ]
                if not file_im_guards or arena.implies(gv.conflict, arena.or_(*file_im_guards)) is not Proof.YES:
                    return gv, False
            valid_domain = arena.and_(domain, arena.not_(gv.conflict))
            if arena.satisfiable(valid_domain) is not Proof.YES:
                return gv, False
            narrowed_cases = []
            for c in gv.cases:
                ng = arena.and_(c.guard, arena.not_(gv.conflict))
                if arena.satisfiable(ng) is not Proof.NO:
                    narrowed_cases.append(GuardedCase(ng, c.value, c.provenance))
            if not narrowed_cases:
                return gv, False
            builder.add_invalid_subdomain(
                InvalidSubdomainRecord(
                    guard=gv.conflict,
                    node_id=eid.declaration_node,
                    scope_id=eid.scope,
                    status=ConfigDomainStatus.SOURCE_INVALID,
                    reason=f"conflicting {label} declarations for '{var_name}' across overlapping guards",
                    candidate_entities=(eid,),
                )
            )
            narrowed_gv = make_guarded_value(
                arena,
                valid_domain,
                tuple(narrowed_cases),
                kind=CoverageEvidenceKind.SCOPE_RESOLUTION,
                input_ids=(eid,),
            )
            return narrowed_gv, True

        raw_decls_by_key = builder.scope_decls_by_key()
        for (scope_id, name), raw_arms in raw_decls_by_key.items():
            param_arms = [a for a in raw_arms if a.var_type == "PARAMETER"]
            dim_arms = [a for a in raw_arms if a.var_type == "DIMENSION"]
            type_arms = [a for a in raw_arms if a.var_type not in ("PARAMETER", "DIMENSION") and not a.is_attr_only]

            eid_d = raw_arms[0].entity_id
            all_dim_arms = [a for a in raw_arms if a.dim_specs]
            has_dim_overlap = False
            for idx1, a1 in enumerate(all_dim_arms):
                for a2 in all_dim_arms[idx1 + 1 :]:
                    inter_d = arena.and_(a1.guard, a2.guard)
                    if arena.satisfiable(inter_d) is not Proof.NO:
                        has_dim_overlap = True
                        cell_d = builder.mark_conflict(
                            CellKey(eid_d, "R3", "dim_overlap"),
                            f"conflicting DIMENSION declarations for '{name}' across overlapping guards",
                            subject=eid_d,
                            guard=inter_d,
                            node_id=a2.decl_node_id,
                        )
                        if cell_d.error is not None:
                            dc.error("E_CONFLICT", str(cell_d.error))

            covered_type_only = (
                arena.or_(*(ta.guard for ta in type_arms))
                if type_arms
                else arena.false()
            )
            unbound_dim = False
            for da in dim_arms:
                if arena.implies(da.guard, covered_type_only) is not Proof.YES:
                    unbound_dim = True
                    msg_ud = f"DIMENSION '{name}' has no explicit or implicit type covering its guard"
                    builder.record_unbound_reference(
                        ReferenceID(scope_id, da.decl_node_id, ("dimension",)),
                        da.guard,
                        msg_ud,
                        node_id=da.decl_node_id,
                    )
                    dc.error("E_UNBOUND", msg_ud)

            if dim_arms and type_arms and not has_dim_overlap and not unbound_dim:
                covered_dim = arena.or_(*(da.guard for da in dim_arms))
                merged_dim_type_arms: list[CollectedDeclArm] = []
                for ta in type_arms:
                    for da in dim_arms:
                        inter_td = arena.and_(ta.guard, da.guard)
                        if arena.satisfiable(inter_td) is not Proof.NO:
                            merged_dim_type_arms.append(
                                replace(ta, guard=inter_td, dim_specs=da.dim_specs)
                            )
                    rem_td = arena.and_(ta.guard, arena.not_(covered_dim))
                    if arena.satisfiable(rem_td) is not Proof.NO:
                        merged_dim_type_arms.append(replace(ta, guard=rem_td))
                type_arms = merged_dim_type_arms
                if not param_arms:
                    builder.replace_decl_arms(scope_id, name, type_arms)
            elif dim_arms and not param_arms:
                builder.replace_decl_arms(scope_id, name, type_arms)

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
                                        dim_specs=ta.dim_specs or pa.dim_specs,
                                    )
                                )
                        rem = arena.and_(ta.guard, arena.not_(covered_param))
                        if arena.satisfiable(rem) is not Proof.NO:
                            merged_arms.append(replace(ta, guard=rem))
                    builder.replace_decl_arms(scope_id, name, merged_arms)
                else:
                    builder.replace_decl_arms(scope_id, name, type_arms)

        # Attribute-only declarations refine typed arms over their guard intersection.
        for (scope_id, name), original in raw_decls_by_key.items():
            has_non_attr = any(not a.is_attr_only for a in original)
            proc_guards = [x.guard for x in original if x.is_procedure]
            proc_guard = arena.or_(*proc_guards) if proc_guards else arena.false()
            promoted_original: list[CollectedDeclArm] = []
            for a in original:
                if a.is_procedure or (
                    a.is_external
                    and not has_non_attr
                    and arena.implies(a.guard, proc_guard) is not Proof.YES
                ):
                    if a.procedure_interface:
                        fopts_a = builder.file_compile_options(scope_id.file_id)
                        vt = "INTEGER"
                        kw = fopts_a.int_width
                        kn = ""
                        if a.procedure_interface.startswith("__type__:"):
                            vt, kw, kn = _split_iface_ret_spec(a.procedure_interface[len("__type__:"):])
                            promoted_original.append(
                                replace(a, var_type=vt, kind_value=kw, kind_name=kn, is_attr_only=False, is_external=True)
                            )
                            continue
                        ip = builder.find_interface_proc(scope_id, a.procedure_interface)
                        if ip is not None and ip.return_type:
                            vt, kw, kn = _split_iface_ret_spec(ip.return_type)
                        elif ip is not None:
                            raw_sub_rt = ip.param_types.get(a.var_name.lower(), "")
                            if raw_sub_rt:
                                vt, kw, kn = _split_iface_ret_spec(raw_sub_rt)
                            else:
                                first_ch = name[:1].lower()
                                vt = "INTEGER" if first_ch in "ijklmn" else "REAL"
                                kw = 0
                        else:
                            tu = builder.resolve_contained_or_external_procedure(scope_id, a.procedure_interface)
                            res_arm: CollectedDeclArm | None = None
                            if tu is not None and tu.unit_kind == "Function":
                                res_key = (tu.result_name or tu.name).lower()
                                res_arms = raw_decls_by_key.get((tu.unit_scope, res_key), ())
                                res_arm = next((ra for ra in res_arms if not ra.is_attr_only), res_arms[0] if res_arms else None)
                            if res_arm is not None and res_arm.var_type and res_arm.var_type.upper() != "PROCEDURE":
                                promoted_original.append(
                                    replace(
                                        a,
                                        var_type=res_arm.var_type,
                                        kind_value=res_arm.kind_value,
                                        kind_name=res_arm.kind_name,
                                        kind_selector_node=res_arm.kind_selector_node,
                                        kind_selector_token=res_arm.kind_selector_token,
                                        char_len_value=res_arm.char_len_value,
                                        char_len_name=res_arm.char_len_name,
                                        char_len_inquiry=res_arm.char_len_inquiry,
                                        char_len_expr_node=res_arm.char_len_expr_node,
                                        char_len_is_assumed=res_arm.char_len_is_assumed,
                                        char_len_deferred=res_arm.char_len_deferred,
                                        is_attr_only=False,
                                        is_external=True,
                                    )
                                )
                                continue
                            if tu is not None and tu.prefix_return_type:
                                vt = tu.prefix_return_type.strip().upper()
                                kw = 0
                        promoted_original.append(
                            replace(a, var_type=vt, kind_value=kw, kind_name=kn, is_attr_only=False, is_external=True)
                        )
                        continue
                    elif a.is_external and not a.is_procedure:
                        vt, kw, clen_imp, clen_name_imp, clen_inq_imp, clen_en_imp = _implicit_spec_for_name(
                            builder, arena, scope_id, name, a.guard
                        )
                        if vt == "CHARACTER":
                            promoted_original.append(
                                replace(
                                    a,
                                    var_type=vt,
                                    kind_value=0,
                                    char_len_value=clen_imp,
                                    char_len_name=clen_name_imp,
                                    char_len_inquiry=clen_inq_imp,
                                    char_len_expr_node=clen_en_imp,
                                    char_len_is_assumed=False,
                                    is_attr_only=False,
                                    is_external=True,
                                )
                            )
                            continue
                    elif a.var_type and a.var_type.upper() != "PROCEDURE":
                        vt = a.var_type
                        kw = a.kind_value
                        kn = a.kind_name
                    else:
                        fopts_ext = builder.file_compile_options(scope_id.file_id)
                        vt = "INTEGER"
                        kw = fopts_ext.int_width
                    promoted_original.append(
                        replace(a, var_type=vt, kind_value=kw, is_attr_only=False, is_external=True)
                    )
                else:
                    promoted_original.append(a)
            if promoted_original != list(original):
                builder.replace_decl_arms(scope_id, name, promoted_original)
                original = tuple(promoted_original)
            attrs = [arm for arm in original if arm.is_attr_only]
            if not attrs:
                continue
            typed = list(builder.decl_arms_for_key(scope_id, name))
            typed = [arm for arm in typed if not arm.is_attr_only]
            covered = arena.or_(*(arm.guard for arm in typed)) if typed else arena.false()
            for attr in attrs:
                if arena.implies(attr.guard, covered) is not Proof.YES:
                    if attr.is_intrinsic or attr.is_external or attr.is_procedure:
                        typed.append(attr)
                        continue
                    uncov = arena.and_(attr.guard, arena.not_(covered))
                    imp_none_g = builder.implicit_none_guard(scope_id)
                    imp_ok_g = arena.and_(uncov, arena.not_(imp_none_g))
                    imp_bad_g = arena.and_(uncov, imp_none_g)
                    if arena.satisfiable(imp_bad_g) is not Proof.NO:
                        dc.error("E_UNBOUND", f"attributes of '{name}' have no type covering their guard")
                    if arena.satisfiable(imp_ok_g) is not Proof.NO:
                        vt, kw, clen_imp, clen_name_imp, clen_inq_imp, clen_en_imp = _implicit_spec_for_name(
                            builder, arena, scope_id, name, imp_ok_g
                        )
                        typed.append(
                            replace(
                                attr,
                                guard=imp_ok_g,
                                var_type=vt,
                                kind_value=kw,
                                char_len_value=clen_imp,
                                char_len_name=clen_name_imp,
                                char_len_inquiry=clen_inq_imp,
                                char_len_expr_node=clen_en_imp,
                                char_len_is_assumed=False,
                                is_attr_only=False,
                            )
                        )
                    if arena.satisfiable(arena.and_(attr.guard, covered)) is Proof.NO:
                        continue
                refined: list[CollectedDeclArm] = []
                for arm in typed:
                    inter = arena.and_(arm.guard, attr.guard)
                    rest = arena.and_(arm.guard, arena.not_(attr.guard))
                    if arena.satisfiable(rest) is not Proof.NO:
                        refined.append(replace(arm, guard=rest))
                    if arena.satisfiable(inter) is not Proof.NO:
                        if arm.intent and attr.intent and arm.intent != attr.intent:
                            dc.error("E_CONFLICT", f"conflicting INTENT declarations for '{name}'")
                        refined.append(replace(
                            arm, guard=inter, intent=attr.intent or arm.intent,
                            is_optional=arm.is_optional or attr.is_optional,
                            is_value=arm.is_value or attr.is_value,
                            is_external=arm.is_external or attr.is_external,
                            is_pointer=arm.is_pointer or attr.is_pointer,
                            is_allocatable=arm.is_allocatable or attr.is_allocatable,
                            is_target=arm.is_target or attr.is_target,
                            is_contiguous=arm.is_contiguous or attr.is_contiguous,
                            is_save=arm.is_save or attr.is_save,
                            dim_specs=attr.dim_specs or arm.dim_specs))
                typed = refined
            builder.replace_decl_arms(scope_id, name, typed)

        decls_by_key = builder.scope_decls_by_key()
        units_by_scope = {unit.unit_scope: unit for unit in builder.units()}
        calls_by_node_scope = {(call.node_id, call.scope_id): call for call in builder.calls()}
        proc_units_by_eid = {
            u.proc_entity_id: u for u in builder.units() if u.proc_entity_id is not None
        }
        proc_units_by_parent_name: dict[tuple[ScopeID | None, str], Any] = {}
        for _cand_u in builder.units():
            if _cand_u.proc_entity_id is not None:
                proc_units_by_parent_name.setdefault((_cand_u.parent_scope, _cand_u.name), _cand_u)
        entry_by_name: dict[str, tuple[CollectedUnitRecord, CollectedEntryRecord]] = {}
        for _cand_u in builder.units():
            for _cand_e in _cand_u.entries:
                entry_by_name.setdefault(_cand_e.name, (_cand_u, _cand_e))
        for unit in builder.units():
            names = list(unit.dummy_names)
            if unit.unit_kind == "Function" and unit.result_name:
                names.append(unit.result_name)
            for name in names:
                arms = decls_by_key.get((unit.unit_scope, name), ())
                covered = arena.or_(*(arm.guard for arm in arms)) if arms else arena.false()
                if arena.implies(builder.node_guard(unit.unit_node_id), covered) is not Proof.YES:
                    dc.error("E_UNBOUND", f"dummy or result '{name}' has no type covering its unit")
            if unit.unit_kind == "Function" and unit.prefix_return_type:
                result_arms = decls_by_key.get((unit.unit_scope, unit.result_name), ())
                for i, first in enumerate(result_arms):
                    for second in result_arms[i + 1:]:
                        if (first.is_from_function_header != second.is_from_function_header
                                and arena.satisfiable(arena.and_(first.guard, second.guard)) is not Proof.NO):
                            dc.error("E_CONFLICT", f"duplicate result type declaration for '{unit.result_name}'")
        for (_scope_id, _name), check_arms in decls_by_key.items():
            decl_unit = units_by_scope.get(_scope_id)
            is_dummy = decl_unit is not None and (
                _name in decl_unit.dummy_names
                or any(_name in e.dummy_names for e in decl_unit.entries)
            )
            is_result = (
                decl_unit is not None
                and decl_unit.unit_kind == "Function"
                and (
                    _name == decl_unit.result_name
                    or any(_name == e.result_name for e in decl_unit.entries)
                )
            )
            for check_arm in check_arms:
                if not is_dummy and (check_arm.intent or check_arm.is_optional or check_arm.is_value):
                    dc.error("E_CONFLICT", f"dummy-only attributes on non-dummy '{_name}'")
                if check_arm.is_value and check_arm.intent.upper() in ("OUT", "INOUT"):
                    dc.error("E_CONFLICT", f"VALUE conflicts with INTENT({check_arm.intent}) for '{_name}'")
                if check_arm.is_value and any(
                        dim.form_hint in ("assumed_size", "assumed_shape", "deferred")
                        for dim in check_arm.dim_specs):
                    dc.error("E_CONFLICT", f"VALUE conflicts with assumed shape for '{_name}'")
                if check_arm.char_len_is_assumed and not (any(a.is_parameter for a in check_arms) or is_dummy or is_result):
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

        def _collect_dim_spec_refs(dspec: SourceDimSpec, target_set: set[str]) -> None:
            for bnode in (dspec.lower_node, dspec.upper_node):
                if bnode is not None:
                    collect_node_ref_names(builder, bnode, target_set)
            for bsc in (dspec.lower_scalar, dspec.upper_scalar):
                if isinstance(bsc, str) and bsc.strip():
                    target_set.add(bsc.strip().lower())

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
                        for ds in d_arm.dim_specs:
                            dim_refs: set[str] = set()
                            _collect_dim_spec_refs(ds, dim_refs)
                            pending.extend(dim_refs)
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
                for ds in arm.dim_specs:
                    _collect_dim_spec_refs(ds, raw_deps)
            for dep_name in _expand_dep_names(scope_id, raw_deps):
                dep_eid = param_entities_by_key.get((scope_id, dep_name))
                if dep_eid is not None and dep_eid != eid:
                    builder.add_dependency(
                        CellKey(eid, "R2", "param_value"),
                        CellKey(dep_eid, "R2", "param_value"),
                    )
                elif dep_eid is None:
                    res = builder.resolve_name_in_scope(scope_id, dep_name, builder.node_guard(eid.declaration_node))
                    for rc in res.cases:
                        if rc.entity_id != eid and CellKey(rc.entity_id, "R2", "param_value") in builder._cells:
                            builder.add_dependency(
                                CellKey(eid, "R2", "param_value"),
                                CellKey(rc.entity_id, "R2", "param_value"),
                            )

        block_assoc_types: dict[ScopeID, dict[str, IntrinsicTypeExpr]] = {}
        dynamic_rank_locals: set[str] = set()
        blocks_by_node_id = {b.block_node_id: b for b in builder.blocks()}

        def _collect_assoc_in_field_val(
            val: object,
            cur_scope: ScopeID,
            cur_guard: GuardID,
            cur_assoc: dict[str, IntrinsicTypeExpr],
            seen_nodes: set[NodeID],
        ) -> None:
            if isinstance(val, SourceChild):
                _collect_assoc_in_node(val.node_id, cur_scope, cur_guard, cur_assoc, seen_nodes)
            elif isinstance(val, SourceSequenceValue):
                for item in val.items:
                    _collect_assoc_in_field_val(item, cur_scope, cur_guard, cur_assoc, seen_nodes)
            elif isinstance(val, SourceMappingValue):
                for entry in val.entries:
                    _collect_assoc_in_field_val(entry.value, cur_scope, cur_guard, cur_assoc, seen_nodes)
            elif isinstance(val, SourceChoice):
                for alt in val.alternatives:
                    for item in alt.items:
                        _collect_assoc_in_field_val(item, cur_scope, cur_guard, cur_assoc, seen_nodes)

        def _collect_assoc_in_node(
            nid: NodeID,
            cur_scope: ScopeID,
            cur_guard: GuardID,
            cur_assoc: dict[str, IntrinsicTypeExpr],
            seen_nodes: set[NodeID],
        ) -> None:
            if nid in seen_nodes or not builder.has_source_node(nid):
                return
            seen_nodes.add(nid)
            snode = builder.source_node(nid)
            sp = snode.node_id.structural_path
            stag = str(sp[1]) if len(sp) > 1 else ""
            if stag == "AssociateConstruct":
                nxt_assoc = dict(cur_assoc)
                for assoc_item in source_field(snode, "associations"):
                    if isinstance(assoc_item, SourceChild) and builder.has_source_node(assoc_item.node_id):
                        anode = builder.source_node(assoc_item.node_id)
                        aname = source_scalar_str(anode, "name").strip().lower()
                        tgt_f = source_single_field(anode, "target")
                        if aname and isinstance(tgt_f, SourceChild):
                            tcases = evaluator.infer_expr_type_under_guard(
                                tgt_f.node_id, cur_scope, cur_guard, local_types=cur_assoc or None
                            )
                            if tcases:
                                nxt_assoc[aname] = tcases[0][1]
                for bitem in source_field(snode, "body"):
                    _collect_assoc_in_field_val(bitem, cur_scope, cur_guard, nxt_assoc, seen_nodes)
                return
            if stag == "BlockConstruct":
                blk_rec = blocks_by_node_id.get(nid)
                nxt_scope = blk_rec.block_scope if blk_rec is not None else cur_scope
                if blk_rec is not None and cur_assoc:
                    block_assoc_types[nxt_scope] = dict(cur_assoc)
                ub_items = source_field(snode, "unit_body")
                for bitem in ub_items if ub_items else source_field(snode, "body"):
                    _collect_assoc_in_field_val(bitem, nxt_scope, cur_guard, cur_assoc, seen_nodes)
                return
            if stag in ("IfBlock", "DoLoop", "SelectCase", "SelectType", "WhereConstruct", "ForallConstruct"):
                for fld in snode.fields:
                    for item in fld.items:
                        _collect_assoc_in_field_val(item, cur_scope, cur_guard, cur_assoc, seen_nodes)

        _seen_assoc_walk: set[NodeID] = set()
        for unit in builder.units():
            if builder.has_source_node(unit.unit_node_id):
                unode = builder.source_node(unit.unit_node_id)
                u_guard = builder.node_guard(unit.unit_node_id)
                for _ph_a, bchild_id in iter_unit_body_nodes(builder, unode):
                    _collect_assoc_in_node(bchild_id, unit.unit_scope, u_guard, {}, _seen_assoc_walk)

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

        def _eval_dim_bound_cases(
            bnode: NodeID | None,
            bsc: int | str | None,
            arm: CollectedDeclArm,
            active_g: GuardID,
        ) -> list[tuple[GuardID, int | None, tuple[OriginID, ...]]]:
            unit = units_by_scope.get(arm.scope_id)
            is_dummy = unit is not None and arm.var_name in unit.dummy_names
            dim_local_types = block_assoc_types.get(arm.scope_id)
            if bnode is not None:
                tcases = evaluator.infer_expr_type_under_guard(
                    bnode, arm.scope_id, active_g, local_types=dim_local_types
                )
                for _tg, tt, _tp in tcases:
                    if tt.category is not IntrinsicCategory.INTEGER:
                        _emit_conf(
                            CellKey(bnode, "R3", "dim_bound_type"),
                            "E_TYPE",
                            f"array dimension bound for '{arm.var_name}' must have INTEGER type",
                            node_id=bnode,
                        )
                        return []
                vals = evaluator.eval_const_under_guard(
                    bnode, arm.scope_id, active_g, local_types=dim_local_types
                )
                int_vals: list[tuple[GuardID, int | None, tuple[OriginID, ...]]] = [
                    (vg, vv, vp)
                    for vg, vv, vp in vals
                    if isinstance(vv, int) and not isinstance(vv, bool)
                ]
                cov = arena.or_(*(vg for vg, _vv, _vp in int_vals)) if int_vals else arena.false()
                if arena.implies(active_g, cov) is not Proof.YES:
                    if (is_dummy or arm.scope_id.kind in (ScopeKind.PROCEDURE, ScopeKind.BLOCK)) and tcases:
                        remaining = arena.and_(active_g, arena.not_(cov))
                        return [*int_vals, (remaining, None, (arm.origin,))]
                    if _guard_in_input_missing_subdomain(arm.scope_id, active_g):
                        return []
                    _emit_unsup(
                        CellKey(bnode, "R3", "dim_bound"),
                        "R3",
                        f"array dimension bound for '{arm.var_name}' is not a constant INTEGER expression in M5.d",
                        bnode,
                    )
                    return []
                return int_vals
            if isinstance(bsc, int) and not isinstance(bsc, bool):
                return [(active_g, bsc, (arm.origin,))]
            if isinstance(bsc, str) and bsc.strip():
                low_b = bsc.strip().lower()
                if (arm.scope_id, low_b) in param_entities_by_key:
                    nk = evaluator.named_kind_cases(low_b, arm.scope_id, active_g)
                    cov = arena.or_(*(vg for vg, _vv, _vp in nk)) if nk else arena.false()
                    if arena.implies(active_g, cov) is Proof.YES:
                        return [(g, value, provenance) for g, value, provenance in nk]
                if (arm.scope_id, low_b) in decls_by_key:
                    if is_dummy or arm.scope_id.kind in (ScopeKind.PROCEDURE, ScopeKind.BLOCK):
                        return [(active_g, None, (arm.origin,))]
                    _emit_unsup(
                        CellKey(arm.decl_node_id, "R3", "dim_bound"),
                        "R3",
                        f"non-constant array dimension bound '{bsc}' for '{arm.var_name}' is not supported in M5.d",
                        arm.decl_node_id,
                    )
                    return []
                msg_b = f"unbound array dimension bound '{bsc}' for '{arm.var_name}'"
                builder.record_unbound_reference(
                    ReferenceID(arm.scope_id, arm.decl_node_id, ("dimension",)),
                    active_g,
                    msg_b,
                    node_id=arm.decl_node_id,
                )
                dc.error("E_UNBOUND", msg_b)
                return []
            return []

        def _solve_entity_shape(
            eid: EntityID,
            var_name: str,
            arms: list[CollectedDeclArm],
        ) -> GuardedValue[ShapeState]:
            domain = arena.or_(*(arm.guard for arm in arms))
            if not any(arm.dim_specs for arm in arms):
                return make_guarded_value(
                    arena,
                    domain,
                    (GuardedCase(domain, NoShape(), (arms[0].origin,)),),
                    kind=CoverageEvidenceKind.SCOPE_RESOLUTION,
                    input_ids=(eid,),
                )
            shape_cases: list[GuardedCase[ShapeState]] = []
            for arm in arms:
                if not arm.dim_specs:
                    shape_cases.append(GuardedCase(arm.guard, NoShape(), (arm.origin,)))
                    continue
                unit = units_by_scope.get(arm.scope_id)
                is_dyn_attr = arm.is_allocatable or arm.is_pointer
                is_cray_ptee = (arm.scope_id, arm.var_name) in cray_pointee_by_key
                if (any(
                        dim.form_hint in ("assumed_shape", "assumed_size")
                        or (dim.form_hint == "deferred" and not is_dyn_attr)
                        for dim in arm.dim_specs)
                        and not arm.is_parameter
                        and not is_cray_ptee
                        and (
                            unit is None
                            or (
                                arm.var_name not in unit.dummy_names
                                and not any(arm.var_name in e.dummy_names for e in unit.entries)
                            )
                        )):
                    _emit_unsup(CellKey(arm.decl_node_id, "R3", "shape_form"), "R3",
                                f"assumed shape requires a dummy argument: '{var_name}'",
                                arm.decl_node_id)
                    continue
                dim_combos: list[
                    tuple[
                        GuardID,
                        tuple[tuple[NodeID | None, NodeID | None, int | None, int | None], ...],
                        tuple[OriginID, ...],
                    ]
                ] = [(arm.guard, (), (arm.origin,))]
                failed_arm = False
                implied_param_shape: tuple[int, ...] | None = None
                if (
                    arm.is_parameter
                    and arm.initializer_node is not None
                    and any(d.form_hint == "assumed_size" for d in arm.dim_specs)
                ):
                    p_consts = evaluator.eval_const_under_guard(arm.initializer_node, arm.scope_id, arm.guard)
                    if p_consts and isinstance(p_consts[0][1], ConstArrayValue):
                        implied_param_shape = p_consts[0][1].shape

                for d_idx, dspec in enumerate(arm.dim_specs):
                    lower_scalar = dspec.lower_scalar
                    if dspec.form_hint in ("assumed_shape", "deferred", "assumed_size", "assumed_rank") and dspec.lower_node is None and lower_scalar is None:
                        lower_scalar = 1
                    lbs = _eval_dim_bound_cases(dspec.lower_node, lower_scalar, arm, arm.guard)
                    ubs: list[tuple[GuardID, int | None, tuple[OriginID, ...]]]
                    if (
                        arm.is_parameter
                        and dspec.form_hint == "assumed_size"
                        and implied_param_shape is not None
                        and d_idx < len(implied_param_shape)
                    ):
                        ext_d = implied_param_shape[d_idx]
                        ubs = [
                            (lg, (lv + ext_d - 1) if lv is not None else None, lp)
                            for lg, lv, lp in lbs
                        ]
                    elif dspec.form_hint in ("assumed_shape", "deferred", "assumed_size", "assumed_rank"):
                        ubs = [(arm.guard, None, (arm.origin,))]
                    else:
                        ubs = _eval_dim_bound_cases(dspec.upper_node, dspec.upper_scalar, arm, arm.guard)
                    if not lbs or not ubs:
                        failed_arm = True
                        break
                    nxt_combos: list[
                        tuple[
                            GuardID,
                            tuple[tuple[NodeID | None, NodeID | None, int | None, int | None], ...],
                            tuple[OriginID, ...],
                        ]
                    ] = []
                    for cg, cur_dims, cp in dim_combos:
                        for lg, lv, lp in lbs:
                            for ug, uv, up in ubs:
                                ig = arena.and_(cg, lg, ug)
                                if arena.satisfiable(ig) is not Proof.NO:
                                    nxt_combos.append(
                                        (ig, (*cur_dims, (dspec.lower_node, dspec.upper_node, lv, uv)), (*cp, *lp, *up))
                                    )
                    dim_combos = nxt_combos
                    if not dim_combos:
                        failed_arm = True
                        break
                if failed_arm:
                    continue
                for cg, dim_tuples, cp in dim_combos:
                    d_plans: list[DimensionPlan] = []
                    for lnode, unode, lv, uv in dim_tuples:
                        d_plans.append(
                            DimensionPlan(
                                lower_expression=BoundExpression(lnode) if lnode is not None else NoBoundExpression(),
                                upper_expression=BoundExpression(unode) if unode is not None else NoBoundExpression(),
                                lower_value=make_guarded_value(
                                    arena, cg, (GuardedCase(cg, lv, cp),) if lv is not None else (),
                                    kind=CoverageEvidenceKind.SCOPE_RESOLUTION, input_ids=(eid,),
                                ),
                                upper_value=make_guarded_value(
                                    arena, cg, (GuardedCase(cg, uv, cp),) if uv is not None else (),
                                    kind=CoverageEvidenceKind.SCOPE_RESOLUTION, input_ids=(eid,),
                                ),
                            )
                        )
                    hints = {dim.form_hint for dim in arm.dim_specs}
                    shape_form = (ShapeForm.EXPLICIT_SHAPE if arm.is_parameter else
                                  ShapeForm.ASSUMED_SIZE if "assumed_size" in hints else
                                  ShapeForm.ASSUMED_RANK if "assumed_rank" in hints else
                                  ShapeForm.DEFERRED_SHAPE if ("deferred" in hints and (arm.is_allocatable or arm.is_pointer)) else
                                  ShapeForm.ASSUMED_SHAPE if hints & {"assumed_shape", "deferred"} else
                                  ShapeForm.EXPLICIT_SHAPE)
                    spec = ShapeSpec(
                        form=make_guarded_value(
                            arena, cg, (GuardedCase(cg, shape_form, cp),),
                            kind=CoverageEvidenceKind.SCOPE_RESOLUTION, input_ids=(eid,),
                        ),
                        rank=make_guarded_value(
                            arena, cg, (GuardedCase(cg, len(d_plans), cp),),
                            kind=CoverageEvidenceKind.SCOPE_RESOLUTION, input_ids=(eid,),
                        ),
                        dimensions=tuple(d_plans),
                        codimensions=(),
                    )
                    shape_cases.append(GuardedCase(cg, spec, cp))
            if not shape_cases:
                return make_guarded_value(
                    arena,
                    domain,
                    (GuardedCase(domain, NoShape(), (arms[0].origin,)),),
                    kind=CoverageEvidenceKind.SCOPE_RESOLUTION,
                    input_ids=(eid,),
                )
            gv_s = make_guarded_value(
                arena,
                domain,
                tuple(shape_cases),
                kind=CoverageEvidenceKind.SCOPE_RESOLUTION,
                input_ids=(eid,),
            )
            if gv_s.conflict != arena.false():
                _emit_conf(
                    CellKey(eid, "R3", "shape"),
                    "E_CONFLICT",
                    f"conflicting array shapes for '{var_name}' across overlapping guards",
                    subject=eid,
                    guard=gv_s.conflict,
                    node_id=eid.declaration_node,
                )
            return gv_s

        cray_pointee_by_key: dict[tuple[ScopeID, str], list[object]] = {}
        cray_pointer_by_key: dict[tuple[ScopeID, str], list[object]] = {}
        for cprec in builder.cray_pointers():
            cray_pointee_by_key.setdefault((cprec.scope_id, cprec.pointee_name), []).append(cprec)
            cray_pointer_by_key.setdefault((cprec.scope_id, cprec.pointer_name), []).append(cprec)
        for pk, recs in cray_pointee_by_key.items():
            if len(recs) > 1:
                dc.error("E_STORAGE_CONFLICT", f"Cray pointee '{pk[1]}' declared in multiple POINTER statements")
            if pk in cray_pointer_by_key:
                dc.error("E_STORAGE_CONFLICT", f"'{pk[1]}' cannot be both a Cray pointer and a Cray pointee")

        def _param_arm_type_cases(arm: CollectedDeclArm) -> list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]]:
            cat = intrinsic_category(arm.var_type)
            kcases = evaluator.resolve_arm_kind_cases(arm, arm.scope_id, arm.guard)
            if cat is IntrinsicCategory.CHARACTER and not arm.char_len_is_assumed:
                lcases = evaluator.resolve_arm_char_len_cases(arm, arm.scope_id, arm.guard)
                out_c: list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]] = []
                for kg, kw, kp in kcases:
                    for lg, lw, lp in lcases:
                        ig = arena.and_(kg, lg)
                        if arena.satisfiable(ig) is not Proof.NO:
                            out_c.append((ig, make_intrinsic_type(cat, kw, lw), (*kp, *lp)))
                return out_c
            return [(kg, make_intrinsic_type(cat, kw), kp) for kg, kw, kp in kcases]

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
            shape_gv = _solve_entity_shape(eid, arms[0].var_name, arms)
            evaluator.entity_shapes[eid] = shape_gv

            cases: list[GuardedCase[CONST_VALUE]] = []
            for arm in arms:
                if not arm.is_parameter or arm.initializer_node is None:
                    continue
                if normalize_derived_type_spelling(arm.var_type).upper().startswith("TYPE("):
                    continue
                folded = evaluator.eval_const_under_guard(arm.initializer_node, arm.scope_id, arm.guard)
                covered_arm = arena.or_(*(g for g, _v, _p in folded)) if folded else arena.false()
                eff_covered_arm = arena.or_(covered_arm, _scope_invalid_guard(arm.scope_id))
                if arena.implies(arm.guard, eff_covered_arm) is not Proof.YES:
                    _emit_unsup(
                        key,
                        "R2",
                        f"PARAMETER '{arm.var_name}' initializer is not constant across its guard",
                        arm.decl_node_id,
                    )
                    return
                arm_tcases = _param_arm_type_cases(arm)
                for fg, fval, fprov in folded:
                    matched_shapes = [
                        sc
                        for sc in shape_gv.cases
                        if arena.satisfiable(arena.and_(fg, sc.guard)) is not Proof.NO
                    ]
                    for sc in matched_shapes:
                        sg = arena.and_(fg, sc.guard)
                        shape_tuple: tuple[int, ...] | None = None
                        lbs_tuple: tuple[int, ...] = ()
                        if isinstance(sc.value, ShapeSpec):
                            lbs_tuple = tuple(
                                next(
                                    (
                                        c.value for c in dim.lower_value.cases
                                        if arena.satisfiable(arena.and_(sg, c.guard)) is not Proof.NO
                                    ),
                                    1,
                                )
                                for dim in sc.value.dimensions
                            )
                            shape_tuple = tuple(
                                max(
                                    0,
                                    next(
                                        (
                                            c.value for c in dim.upper_value.cases
                                            if arena.satisfiable(arena.and_(sg, c.guard)) is not Proof.NO
                                        ),
                                        0,
                                    )
                                    - lb_v
                                    + 1,
                                )
                                for dim, lb_v in zip(sc.value.dimensions, lbs_tuple)
                            )
                        for tg, tt, tp in arm_tcases:
                            ig = arena.and_(sg, tg)
                            if arena.satisfiable(ig) is Proof.NO:
                                continue
                            coerced = coerce_const_for_decl(fval, tt, shape_tuple, lbs_tuple)
                            if (
                                coerced is None
                                and shape_tuple is None
                                and isinstance(fval, str)
                                and tt.category is IntrinsicCategory.INTEGER
                                and arm.initializer_node is not None
                                and builder.has_source_node(arm.initializer_node)
                                and source_scalar_str(builder.source_node(arm.initializer_node), "lit_type").strip().upper() == "HOLLERITH"
                            ):
                                bw = effective_width(
                                    tt,
                                    builder.file_compile_options(arm.scope_id.file_id).int_width,
                                    builder.file_compile_options(arm.scope_id.file_id).real_width,
                                )
                                coerced = int.from_bytes(
                                    fval.encode("latin-1", errors="replace").ljust(bw, b" ")[:bw],
                                    "little",
                                    signed=True,
                                )
                            if coerced is None:
                                _emit_conf(
                                    key,
                                    "E_TYPE",
                                    f"PARAMETER '{arm.var_name}' initializer type/shape is incompatible with declaration",
                                    subject=eid,
                                    guard=ig,
                                    node_id=arm.decl_node_id,
                                )
                                return
                            cases.append(GuardedCase(guard=ig, value=coerced, provenance=(*fprov, *sc.provenance, *tp)))
            if len(cases) > 1:
                grouped: dict[tuple[type, Any], list[GuardedCase[CONST_VALUE]]] = {}
                unhashable: list[GuardedCase[CONST_VALUE]] = []
                for c in cases:
                    try:
                        vkey = (type(c.value), c.value)
                        hash(vkey)
                    except TypeError:
                        unhashable.append(c)
                        continue
                    grouped.setdefault(vkey, []).append(c)
                if len(grouped) < len(cases) - len(unhashable):
                    merged_cases: list[GuardedCase[CONST_VALUE]] = []
                    for group in grouped.values():
                        if len(group) == 1:
                            merged_cases.append(group[0])
                        else:
                            mg = arena.or_(*(g.guard for g in group))
                            if arena.implies(arena.true(), mg) is Proof.YES:
                                mg = arena.true()
                            prov_seen: list[OriginID] = []
                            prov_set: set[OriginID] = set()
                            for g in group:
                                for p in g.provenance:
                                    if p not in prov_set:
                                        prov_set.add(p)
                                        prov_seen.append(p)
                            merged_cases.append(
                                GuardedCase(guard=mg, value=group[0].value, provenance=tuple(prov_seen))
                            )
                    merged_cases.extend(unhashable)
                    cases = merged_cases
            domain = arena.or_(*(c.guard for c in cases)) if cases else arena.false()
            gv = make_guarded_value(
                arena,
                domain,
                tuple(cases),
                kind=CoverageEvidenceKind.SCOPE_RESOLUTION,
                input_ids=(eid,),
            )
            if gv.conflict != arena.false():
                gv, ok_narrow = _narrow_conflict_to_valid_domain(
                    gv, domain, eid, "PARAMETER", arms[0].var_name
                )
                if not ok_narrow:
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

        for im_spec in builder.intrinsic_module_entities():
            if (
                im_spec.const_value is not None
                and (not im_spec.is_width_only or im_spec.entity_name.upper() == "C_LONG_DOUBLE")
                and builder.param_value(im_spec.entity_id) is None
            ):
                im_val = im_spec.const_value
                if im_spec.entity_name.upper() == "C_LONG_DOUBLE":
                    compilers = {
                        builder.compiler_for_file(sf.file_id).lower()
                        for prog in builder._source_programs
                        for sf in prog.files
                    }
                    im_val = 16 if compilers & {"ifort", "ifx"} else 10
                im_gv = make_guarded_value(
                    arena,
                    arena.true(),
                    (GuardedCase(arena.true(), im_val, ()),),
                    kind=CoverageEvidenceKind.SCOPE_RESOLUTION,
                    input_ids=(im_spec.entity_id,),
                )
                builder.set_param_value(im_spec.entity_id, im_gv)

        for eqrec in builder.equivalence_groups():
            eq_nodes: list[NodeID] = []
            for eq_it in eqrec.items:
                for iv in eq_it.index_values:
                    if isinstance(iv, NodeID):
                        eq_nodes.append(iv)
                if isinstance(eq_it.substr_start, NodeID):
                    eq_nodes.append(eq_it.substr_start)
                if isinstance(eq_it.substr_end, NodeID):
                    eq_nodes.append(eq_it.substr_end)
            for nid in eq_nodes:
                if builder.solved_expr(nid) is not None or not builder.has_source_node(nid):
                    continue
                eval_cases = evaluator.eval_const_under_guard(nid, eqrec.scope_id, eqrec.guard)
                for eg, eval_val, _eprov in eval_cases:
                    if isinstance(eval_val, int) and not isinstance(eval_val, bool):
                        builder.set_solved_expr(
                            SolvedExprFact(nid, eg, make_intrinsic_type(IntrinsicCategory.INTEGER, None), eval_val, rank=0)
                        )
                        break

        entity_type_gvs: dict[EntityID, GuardedValue[TypeExpr]] = {}
        stmt_funcs_all = builder.stmt_funcs()
        stmt_func_entities = {sf.entity_id for sf in stmt_funcs_all}
        stmt_func_dummies = {entity for sf in stmt_funcs_all for entity in sf.dummy_entities}
        stmt_func_by_scope_name: dict[tuple[ScopeID, str], Any] = {}
        stmt_func_stmt_nodes: set[NodeID] = set()
        stmt_func_dummy_by_scope_name: dict[tuple[ScopeID, str], EntityID] = {}
        for _sf in stmt_funcs_all:
            stmt_func_by_scope_name.setdefault((_sf.scope_id, _sf.name), _sf)
            stmt_func_stmt_nodes.add(_sf.stmt_node_id)
            for _dname, _dentity in zip(_sf.dummy_names, _sf.dummy_entities):
                stmt_func_dummy_by_scope_name.setdefault((_dentity.scope, _dname), _dentity)

        def _resolve_derived_type_expr(
            scope_id: ScopeID,
            var_type: str,
            guard: GuardID,
            node_id: NodeID,
        ) -> TypeExpr | None:
            norm = normalize_derived_type_spelling(var_type)
            upper = norm.upper()
            if upper == "TYPE(*)":
                return AssumedTypeExpr()
            if upper == "CLASS(*)":
                return UnlimitedPolymorphicTypeExpr()
            is_poly = upper.startswith("CLASS(")
            if (upper.startswith("TYPE(") or is_poly) and norm.endswith(")"):
                inner = norm[5:-1].strip() if upper.startswith("TYPE(") else norm[6:-1].strip()
                if not is_poly:
                    res_ct = builder.resolve_name_in_scope(scope_id, inner.lower(), guard)
                    for rc in res_ct.cases:
                        im_ct = builder.intrinsic_module_entity(rc.entity_id)
                        if im_ct is not None and im_ct.kind_category == "intrinsic_type":
                            return DerivedTypeExpr(
                                type_id=TypeID(defining_entity=rc.entity_id, declaration_node=rc.entity_id.declaration_node),
                                polymorphic=False,
                                parameters=(),
                            )
                dt_rec = builder.resolve_derived_type_in_scope(scope_id, inner, guard)
                if dt_rec is not None:
                    return DerivedTypeExpr(
                        type_id=dt_rec.type_id,
                        polymorphic=is_poly,
                        parameters=(),
                    )
            if _guard_in_input_missing_subdomain(scope_id, guard):
                return None
            _emit_conf(
                CellKey(node_id, "R2", "derived_type"),
                "E_UNBOUND",
                f"derived type '{var_type}' could not be resolved",
                guard=guard,
                node_id=node_id,
            )
            return None

        def _spec_expr_is_resolvable(expr_nid: NodeID, scope_id: ScopeID, guard: GuardID) -> bool:
            if not builder.has_source_node(expr_nid):
                return False
            sn = builder.source_node(expr_nid)
            st = sn.node_id.structural_path
            stag = str(st[1]) if len(st) > 1 else ""
            if stag == "Identifier":
                rname = (source_scalar_str(sn, "name") or source_scalar_str(sn, "base_name")).strip().lower()
                if not rname:
                    return False
                if rname in (block_assoc_types.get(scope_id) or ()):
                    return True
                return bool(builder.resolve_name_in_scope(scope_id, rname, guard).cases)
            if stag == "FunctionCall":
                from src.intrinsics import FORTRAN_INTRINSIC_TO_C
                fn_n = (source_scalar_str(sn, "name") or source_scalar_str(sn, "base_name")).strip().upper()
                if not fn_n:
                    return False
                is_known = (
                    fn_n in FORTRAN_INTRINSIC_TO_C
                    or bool(builder.resolve_name_in_scope(scope_id, fn_n.lower(), guard).cases)
                    or builder.resolve_procedure_unit(scope_id, fn_n.lower()) is not None
                    or builder.find_interface_proc(scope_id, fn_n.lower()) is not None
                    or bool(builder.visible_generics_in_scope(scope_id, fn_n.lower()))
                )
                if not is_known:
                    return False
                for _kw, aid in extract_call_actuals(sn):
                    if not _spec_expr_is_resolvable(aid, scope_id, guard):
                        return False
                return True
            if stag in ("Literal", "IntLiteral", "RealLiteral", "CharLiteral", "LogicalLiteral"):
                return True
            def _walk_val(v: object) -> bool:
                if isinstance(v, SourceChild):
                    return _spec_expr_is_resolvable(v.node_id, scope_id, guard)
                if isinstance(v, SourceActual):
                    if isinstance(v.value, GuardedExpressionActual):
                        return _walk_val(v.value.choice)
                    return _spec_expr_is_resolvable(v.value.expression_node, scope_id, guard)
                if isinstance(v, SourceSequenceValue):
                    return all(_walk_val(item) for item in v.items)
                if isinstance(v, SourceMappingValue):
                    return all(_walk_val(entry.value) for entry in v.entries)
                if isinstance(v, SourceChoice):
                    return all(_walk_val(item) for alt in v.alternatives for item in alt.items)
                return True

            for fld in sn.fields:
                for v in fld.items:
                    if not _walk_val(v):
                        return False
            return True

        def _solve_arm_type_cases(
            arm: CollectedDeclArm,
            scope_id: ScopeID,
            var_name: str,
            allow_assumed_char: bool,
        ) -> list[GuardedCase[TypeExpr]]:
            norm_vt = normalize_derived_type_spelling(arm.var_type)
            if norm_vt.upper().startswith(("TYPE(", "CLASS(")):
                is_arm_poly = getattr(arm, "is_polymorphic", False)
                if is_arm_poly and norm_vt.upper() in ("TYPE(*)", "CLASS(*)"):
                    return [GuardedCase(arm.guard, UnlimitedPolymorphicTypeExpr(), (arm.origin,))]
                dt_expr = _resolve_derived_type_expr(scope_id, norm_vt, arm.guard, arm.decl_node_id)
                if dt_expr is not None:
                    if is_arm_poly and isinstance(dt_expr, DerivedTypeExpr) and not dt_expr.polymorphic:
                        dt_expr = replace(dt_expr, polymorphic=True)
                    return [GuardedCase(arm.guard, dt_expr, (arm.origin,))]
                return []
            cat = intrinsic_category(arm.var_type)
            kind_cases: list[tuple[GuardID, int | None, tuple[OriginID, ...]]] = []
            if arm.var_type == "DOUBLE PRECISION":
                kind_cases.append((arm.guard, KIND_DOUBLE, (arm.origin,)))
            elif arm.var_type == "DOUBLE COMPLEX":
                kind_cases.append((arm.guard, KIND_DOUBLE, (arm.origin,)))
            elif arm.kind_selector_node is not None:
                kvals = evaluator.eval_const_under_guard(
                    arm.kind_selector_node,
                    scope_id,
                    arm.guard,
                    local_types=block_assoc_types.get(scope_id),
                )
                covered_k = arena.or_(*(kg for kg, _kv, _kp in kvals)) if kvals else arena.false()
                eff_covered_k = arena.or_(covered_k, _scope_invalid_guard(scope_id))
                if arena.implies(arm.guard, eff_covered_k) is not Proof.YES:
                    msg = f"kind selector for '{var_name}' is not covered/constant across guard"
                    builder.record_unbound_reference(
                        ReferenceID(scope_id, arm.kind_selector_node, ("kind_selector",)),
                        arm.guard,
                        msg,
                        node_id=arm.kind_selector_node,
                    )
                    dc.error("E_UNBOUND", msg)
                    return []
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
                    return []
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
                    return []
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
                    return []
                kind_cases.append((arm.guard, kw, (arm.origin,)))
            elif arm.kind_value > 0:
                if arm.kind_value not in ALLOWED_KINDS[cat]:
                    _emit_unsup(
                        CellKey(arm.decl_node_id, "R2", "kind"),
                        "R2",
                        f"unsupported kind value {arm.kind_value} for {cat.name}",
                        arm.decl_node_id,
                    )
                    return []
                kind_cases.append((arm.guard, arm.kind_value, (arm.origin,)))
            else:
                kind_cases.append((arm.guard, None, (arm.origin,)))

            out_cases: list[GuardedCase[TypeExpr]] = []
            if cat is IntrinsicCategory.CHARACTER and arm.char_len_deferred:
                for kg, k_val, kp in kind_cases:
                    typ = replace(make_intrinsic_type(cat, k_val), character_length=DeferredCharacterLength())
                    out_cases.append(GuardedCase(kg, typ, kp))
            elif cat is IntrinsicCategory.CHARACTER and arm.char_len_is_assumed and allow_assumed_char:
                for kg, k_val, kp in kind_cases:
                    typ = replace(make_intrinsic_type(cat, k_val), character_length=AssumedCharacterLength())
                    out_cases.append(GuardedCase(kg, typ, kp))
            elif cat is IntrinsicCategory.CHARACTER:
                len_cases = evaluator.resolve_arm_char_len_cases(
                    arm, scope_id, arm.guard, local_types=block_assoc_types.get(scope_id)
                )
                covered_l = arena.or_(*(lg for lg, _lv, _lp in len_cases)) if len_cases else arena.false()
                if arena.implies(arm.guard, covered_l) is not Proof.YES:
                    if (
                        arm.char_len_expr_node is not None
                        and not arm.is_parameter
                        and scope_id.kind in (ScopeKind.PROCEDURE, ScopeKind.BLOCK)
                        and _spec_expr_is_resolvable(arm.char_len_expr_node, scope_id, arm.guard)
                    ):
                        for kg, k_val, kp in kind_cases:
                            typ = replace(
                                make_intrinsic_type(cat, k_val),
                                character_length=SpecificationCharacterLength(arm.char_len_expr_node),
                            )
                            out_cases.append(GuardedCase(kg, typ, kp))
                        return out_cases
                    msg = f"CHARACTER length for '{var_name}' is unbound or non-constant"
                    builder.record_unbound_reference(
                        ReferenceID(scope_id, arm.char_len_expr_node or arm.decl_node_id, ("char_len",)),
                        arm.guard,
                        msg,
                        node_id=arm.char_len_expr_node or arm.decl_node_id,
                    )
                    dc.error("E_UNBOUND", msg)
                    return []
                for kg, k_val, kp in kind_cases:
                    for lg, clen, lp in len_cases:
                        ig = arena.and_(kg, lg)
                        if arena.satisfiable(ig) is not Proof.NO:
                            out_cases.append(
                                GuardedCase(ig, make_intrinsic_type(cat, k_val, clen), (*kp, *lp))
                            )
            else:
                for kg, k_val, kp in kind_cases:
                    out_cases.append(GuardedCase(kg, make_intrinsic_type(cat, k_val), kp))
            return out_cases

        for dt in builder.derived_types():
            builder.add_entity(BoundEntity(entity_id=dt.entity_id, declarations=()))
            for mem in dt.members:
                mem_origin = mem.origin or dt.origin
                m_vt = mem.var_type
                m_kw = mem.kind_value
                m_kn = mem.kind_name
                m_ks_node = mem.kind_selector_node
                m_ks_tok = mem.kind_selector_token
                m_clen_v = mem.char_len_value
                m_clen_n = mem.char_len_name
                m_clen_inq: str | bool = mem.char_len_inquiry
                m_clen_en = mem.char_len_expr_node
                m_clen_as = mem.char_len_assumed
                m_clen_df = mem.char_len_deferred
                m_poly = mem.is_polymorphic
                m_type_cases: list[GuardedCase[TypeExpr]] = []
                if mem.is_procedure:
                    m_vt = "INTEGER"
                    m_kw = 0
                    if mem.procedure_interface.startswith("__type__:"):
                        m_vt, m_kw, m_kn = _split_iface_ret_spec(mem.procedure_interface[len("__type__:"):])
                    elif mem.procedure_interface:
                        m_ip = builder.find_interface_proc(dt.scope_id, mem.procedure_interface)
                        if m_ip is not None and m_ip.return_type:
                            m_it = interface_type_str_to_expr(
                                m_ip.return_type, builder=builder, scope_id=m_ip.scope_id, guard=mem.guard,
                            )
                            if m_it is not None:
                                m_type_cases = [GuardedCase(mem.guard, m_it, (mem_origin,))]
                        elif m_ip is None:
                            m_tu = builder.resolve_contained_or_external_procedure(dt.scope_id, mem.procedure_interface)
                            if m_tu is not None and m_tu.unit_kind == "Function":
                                m_rk = (m_tu.result_name or m_tu.name).lower()
                                m_ra = next(
                                    (ra for ra in decls_by_key.get((m_tu.unit_scope, m_rk), ()) if not ra.is_attr_only),
                                    None,
                                )
                                if m_ra is not None and m_ra.var_type and m_ra.var_type.upper() != "PROCEDURE":
                                    m_vt = m_ra.var_type
                                    m_kw = m_ra.kind_value
                                    m_kn = m_ra.kind_name
                                    m_ks_node = m_ra.kind_selector_node
                                    m_ks_tok = m_ra.kind_selector_token
                                    m_clen_v = m_ra.char_len_value
                                    m_clen_n = m_ra.char_len_name
                                    m_clen_inq = m_ra.char_len_inquiry
                                    m_clen_en = m_ra.char_len_expr_node
                                    m_clen_as = m_ra.char_len_is_assumed
                                    m_clen_df = m_ra.char_len_deferred
                                elif m_tu.prefix_return_type:
                                    m_vt = m_tu.prefix_return_type.strip().upper()
                mem_arm = CollectedDeclArm(
                    entity_id=mem.entity_id,
                    scope_id=dt.scope_id,
                    var_name=mem.name,
                    guard=mem.guard,
                    var_type=m_vt,
                    kind_value=m_kw,
                    kind_name=m_kn,
                    kind_selector_node=m_ks_node,
                    kind_selector_token=m_ks_tok,
                    is_parameter=False,
                    initializer_node=mem.initializer_node,
                    decl_node_id=mem.node_id,
                    origin=mem_origin,
                    char_len_value=m_clen_v,
                    char_len_name=m_clen_n,
                    char_len_inquiry=bool(m_clen_inq),
                    char_len_expr_node=m_clen_en,
                    char_len_is_assumed=m_clen_as,
                    dim_specs=mem.dim_specs,
                    is_pointer=mem.is_pointer,
                    is_allocatable=mem.is_allocatable,
                    is_external=mem.is_procedure,
                    is_procedure=mem.is_procedure,
                    procedure_interface=mem.procedure_interface,
                    char_len_deferred=m_clen_df,
                )
                if not m_type_cases:
                    m_type_cases = _solve_arm_type_cases(mem_arm, dt.scope_id, mem.name, False)
                if m_poly:
                    m_type_cases = [
                        GuardedCase(
                            c.guard,
                            replace(c.value, polymorphic=True) if isinstance(c.value, DerivedTypeExpr) else c.value,
                            c.provenance,
                        )
                        for c in m_type_cases
                    ]
                m_type_gv = make_guarded_value(
                    arena, mem.guard, tuple(m_type_cases),
                    kind=CoverageEvidenceKind.SCOPE_RESOLUTION, input_ids=(mem.entity_id,),
                )
                m_shape_gv = _solve_entity_shape(mem.entity_id, mem.name, [mem_arm])
                evaluator.entity_shapes[mem.entity_id] = m_shape_gv
                m_role = Role(
                    entity_kind=EntityKind.PROCEDURE if mem.is_procedure else EntityKind.DATA,
                    parameter=False,
                    statement_function=False,
                    dummy=False,
                    result=False,
                    component=True,
                    optional=False,
                    value=False,
                    intent=IntentMode.UNSPECIFIED,
                    allocatable=mem.is_allocatable,
                    pointer=mem.is_pointer,
                    target=False,
                    polymorphic=m_poly,
                    save=False,
                    external=mem.is_procedure,
                    intrinsic=False,
                    contiguous=False,
                    volatile=False,
                    asynchronous=False,
                )
                m_role_gv = make_guarded_value(
                    arena, mem.guard, (GuardedCase(mem.guard, m_role, (mem_origin,)),),
                    kind=CoverageEvidenceKind.SCOPE_RESOLUTION, input_ids=(mem.entity_id,),
                )
                m_init_val: Initializer | NoInitializer = (
                    Initializer((mem.initializer_node,))
                    if mem.initializer_node is not None
                    else NoInitializer()
                )
                m_init_gv = make_guarded_value(
                    arena, mem.guard, (GuardedCase(mem.guard, m_init_val, (mem_origin,)),),
                    kind=CoverageEvidenceKind.SCOPE_RESOLUTION, input_ids=(mem.entity_id,),
                )
                m_storage_gv = make_guarded_value(
                    arena, mem.guard, (GuardedCase(mem.guard, NoStorage(), (mem_origin,)),),
                    kind=CoverageEvidenceKind.SCOPE_RESOLUTION, input_ids=(mem.entity_id,),
                )
                entity_type_gvs[mem.entity_id] = m_type_gv
                m_bdecl = BoundDeclaration(
                    entity=mem.entity_id,
                    guard=mem.guard,
                    type=m_type_gv,
                    shape=m_shape_gv,
                    role=m_role_gv,
                    owner=dt.scope_id,
                    initializer=m_init_gv,
                    storage=m_storage_gv,
                    name_plan_id=PlanID(mem.entity_id, PlanFamily.NAME),
                )
                builder.add_bound_declaration(mem.entity_id, m_bdecl)
                builder.add_entity(BoundEntity(entity_id=mem.entity_id, declarations=builder.bound_declarations(mem.entity_id)))
                builder.solve_cell(CellKey(mem.entity_id, "R2", "type"), m_type_gv, domain="types")

        from src.hir.semantic_plans import SaveEvidenceKind
        from src.passes.solve_data import collect_data_target_base_names, solve_scope_data_statements

        save_stmt_var_guards: dict[tuple[ScopeID, str], list[GuardID]] = {}
        bare_save_guards: dict[ScopeID, list[GuardID]] = {}
        for srec in builder.save_stmt_records():
            if srec.is_bare:
                bare_save_guards.setdefault(srec.scope_id, []).append(srec.guard)
            for s_vn in srec.var_names:
                save_stmt_var_guards.setdefault((srec.scope_id, s_vn), []).append(srec.guard)

        data_target_var_guards: dict[tuple[ScopeID, str], list[GuardID]] = {}
        for drec in builder.data_stmt_records():
            if builder.has_source_node(drec.node_id):
                dnode = builder.source_node(drec.node_id)
                for d_vn in collect_data_target_base_names(builder, dnode):
                    data_target_var_guards.setdefault((drec.scope_id, d_vn), []).append(drec.guard)

        # Precompute StorageID assignment for COMMON, EQUIVALENCE, and ENTRY_SHARED
        # so BoundDeclaration.storage matches StorageLifecyclePlanPass's StorageIDs.
        scope_common_first_node: dict[tuple[ScopeID, str], NodeID] = {}
        scope_var_common: dict[tuple[ScopeID, str], str] = {}
        for cbrec in builder.common_blocks():
            cb_key = (cbrec.scope_id, cbrec.block_name)
            if cb_key not in scope_common_first_node:
                scope_common_first_node[cb_key] = cbrec.node_id
            for mname in cbrec.member_names:
                scope_var_common.setdefault((cbrec.scope_id, mname), cbrec.block_name)

        equiv_parent: dict[tuple[ScopeID, str], tuple[ScopeID, str]] = {}

        def _eq_find(k: tuple[ScopeID, str]) -> tuple[ScopeID, str]:
            while equiv_parent.get(k, k) != k:
                equiv_parent[k] = equiv_parent.get(equiv_parent[k], equiv_parent[k])
                k = equiv_parent[k]
            return k

        def _eq_union(a: tuple[ScopeID, str], b: tuple[ScopeID, str]) -> None:
            ra, rb = _eq_find(a), _eq_find(b)
            if ra != rb:
                equiv_parent[rb] = ra

        equiv_members_by_scope: dict[ScopeID, set[str]] = {}
        for eqrec in builder.equivalence_groups():
            if not eqrec.items:
                continue
            base_k = (eqrec.scope_id, eqrec.items[0].var_name)
            equiv_members_by_scope.setdefault(eqrec.scope_id, set()).add(eqrec.items[0].var_name)
            for eqit in eqrec.items[1:]:
                equiv_members_by_scope.setdefault(eqrec.scope_id, set()).add(eqit.var_name)
                _eq_union(base_k, (eqrec.scope_id, eqit.var_name))

        comp_common: dict[tuple[ScopeID, str], str] = {}
        for (sc_id, vname), bname in scope_var_common.items():
            root = _eq_find((sc_id, vname))
            comp_common.setdefault(root, bname)

        comp_anchor: dict[tuple[ScopeID, str], tuple[NodeID, int]] = {}
        for (sc_id, vname), arms in decls_by_key.items():
            if not arms:
                continue
            root = _eq_find((sc_id, vname))
            if root not in comp_anchor:
                comp_anchor[root] = (arms[0].entity_id.declaration_node, arms[0].entity_id.item_position)

        entry_res_anchor_by_scope: dict[ScopeID, NodeID] = {}
        for u in builder.units():
            if u.unit_kind == "Function" and u.entries:
                res_arms = decls_by_key.get((u.unit_scope, u.result_name), ())
                if res_arms:
                    entry_res_anchor_by_scope[u.unit_scope] = res_arms[0].entity_id.declaration_node

        # Reject DATA or explicit initialization of blank COMMON members (F2023 8.10.2.5).
        for (sc_id, vname) in list(scope_var_common.keys()):
            root = _eq_find((sc_id, vname))
            if comp_common.get(root) == "":
                if (sc_id, vname) in data_target_var_guards:
                    dc.error(
                        "E_STORAGE_CONFLICT",
                        f"blank COMMON member '{vname}' cannot be initialized by DATA",
                    )

        fno_auto_scopes: set[ScopeID] = set()
        for unit in builder.units():
            if unit.unit_kind in ("Subroutine", "Function") and not unit.is_recursive:
                if builder.file_compile_options(unit.unit_scope.file_id).fno_automatic:
                    fno_auto_scopes.add(unit.unit_scope)

        for (scope_id, var_name), arms in decls_by_key.items():
            if not arms:
                continue
            eid = arms[0].entity_id
            decl_unit = units_by_scope.get(scope_id)
            is_dummy = (
                decl_unit is not None
                and (
                    var_name in decl_unit.dummy_names
                    or any(var_name in e.dummy_names for e in decl_unit.entries)
                )
            ) or eid in stmt_func_dummies
            is_result = (
                decl_unit is not None
                and decl_unit.unit_kind == "Function"
                and (
                    var_name == decl_unit.result_name
                    or any(var_name == e.result_name for e in decl_unit.entries)
                )
            )
            type_cases: list[GuardedCase[TypeExpr]] = []
            role_cases: list[GuardedCase[Role]] = []
            init_cases: list[GuardedCase[Initializer | NoInitializer]] = []
            storage_cases: list[GuardedCase[StorageBinding]] = []
            save_ev_cases: list[GuardedCase[SaveEvidenceKind]] = []
            arm_guards: list[GuardID] = []

            shape_gv = evaluator.entity_shapes.get(eid)
            if shape_gv is None:
                shape_gv = _solve_entity_shape(eid, var_name, list(arms))
                evaluator.entity_shapes[eid] = shape_gv

            has_auto_shape = any(
                isinstance(sc.value, ShapeSpec)
                and any(not d.lower_value.cases or not d.upper_value.cases for d in sc.value.dimensions)
                for sc in shape_gv.cases
            )
            arm_type_lists: list[list[GuardedCase[TypeExpr]]] = []
            for arm in arms:
                tcs = _solve_arm_type_cases(arm, scope_id, var_name, is_dummy or is_result)
                arm_type_lists.append(tcs)
                type_cases.extend(tcs)
            has_auto_char = any(
                isinstance(tc.value, IntrinsicTypeExpr)
                and tc.value.category is IntrinsicCategory.CHARACTER
                and isinstance(tc.value.character_length, SpecificationCharacterLength)
                for tc in type_cases
            )
            is_auto_obj = has_auto_shape or has_auto_char
            is_mod_or_sub = scope_id.kind in (ScopeKind.MODULE, ScopeKind.SUBMODULE)
            st_kind = StorageKind.MODULE if is_mod_or_sub else StorageKind.LOCAL

            for arm in arms:
                arm_guards.append(arm.guard)
                eligible_save = not (
                    arm.is_parameter
                    or is_dummy
                    or is_result
                    or (arm.is_external and not (arm.is_procedure and arm.is_pointer))
                    or is_mod_or_sub
                    or eid in stmt_func_entities
                )
                ev_guards: list[tuple[GuardID, SaveEvidenceKind]] = []
                if eligible_save:
                    if arm.is_save:
                        ev_guards.append((arm.guard, SaveEvidenceKind.EXPLICIT_ATTR))
                    if arm.initializer_node is not None:
                        ev_guards.append((arm.guard, SaveEvidenceKind.DECL_INITIALIZER))
                    for sg in save_stmt_var_guards.get((scope_id, var_name), ()):
                        ig = arena.and_(arm.guard, sg)
                        if arena.satisfiable(ig) is not Proof.NO:
                            ev_guards.append((ig, SaveEvidenceKind.EXPLICIT_STMT))
                    for dg in data_target_var_guards.get((scope_id, var_name), ()):
                        ig = arena.and_(arm.guard, dg)
                        if arena.satisfiable(ig) is not Proof.NO:
                            ev_guards.append((ig, SaveEvidenceKind.DATA_INITIALIZER))
                    if not is_auto_obj:
                        for bg in bare_save_guards.get(scope_id, ()):
                            ig = arena.and_(arm.guard, bg)
                            if arena.satisfiable(ig) is not Proof.NO:
                                ev_guards.append((ig, SaveEvidenceKind.BARE_SAVE))
                        if scope_id in fno_auto_scopes:
                            ev_guards.append((arm.guard, SaveEvidenceKind.FNO_AUTOMATIC))

                saved_guard = (
                    arena.and_(arm.guard, arena.or_(*(eg for eg, _ek in ev_guards)))
                    if ev_guards
                    else arena.false()
                )
                unsaved_guard = arena.and_(arm.guard, arena.not_(saved_guard))

                def _make_role(is_saved_flag: bool) -> Role:
                    role_ek = (
                        EntityKind.PROCEDURE
                        if (
                            eid.kind is EntityKind.PROCEDURE
                            or arm.is_procedure
                            or (arm.is_external and arm.is_pointer)
                        )
                        else eid.kind
                    )
                    return Role(
                        entity_kind=role_ek,
                        parameter=arm.is_parameter,
                        statement_function=eid in stmt_func_entities,
                        dummy=is_dummy,
                        result=is_result,
                        component=False,
                        optional=arm.is_optional,
                        value=arm.is_value,
                        intent=IntentMode(arm.intent.lower()) if arm.intent else IntentMode.UNSPECIFIED,
                        allocatable=arm.is_allocatable,
                        pointer=arm.is_pointer,
                        target=arm.is_target,
                        polymorphic=normalize_derived_type_spelling(arm.var_type).upper().startswith("CLASS("),
                        save=is_saved_flag,
                        external=arm.is_external,
                        intrinsic=arm.is_intrinsic,
                        contiguous=arm.is_contiguous,
                        volatile=False,
                        asynchronous=False,
                    )

                if arena.satisfiable(saved_guard) is not Proof.NO:
                    role_cases.append(GuardedCase(saved_guard, _make_role(True), (arm.origin,)))
                    for eg, ek in ev_guards:
                        save_ev_cases.append(GuardedCase(eg, ek, (arm.origin,)))
                if arena.satisfiable(unsaved_guard) is not Proof.NO:
                    role_cases.append(GuardedCase(unsaved_guard, _make_role(False), (arm.origin,)))

                if arm.initializer_node is not None and comp_common.get(_eq_find((scope_id, var_name))) == "":
                    dc.error(
                        "E_STORAGE_CONFLICT",
                        f"blank COMMON member '{var_name}' cannot have an explicit initializer",
                    )
                init_val: Initializer | NoInitializer = (
                    Initializer((arm.initializer_node,))
                    if arm.initializer_node is not None
                    else NoInitializer()
                )
                init_cases.append(GuardedCase(arm.guard, init_val, (arm.origin,)))
                eq_root = _eq_find((scope_id, var_name))
                if (
                    arm.is_parameter
                    or is_dummy
                    or eid.kind in (EntityKind.SYNTHETIC, EntityKind.DERIVED_TYPE)
                ):
                    storage_val: StorageBinding = NoStorage()
                elif (scope_id, var_name) in cray_pointee_by_key:
                    if (
                        arm.is_allocatable
                        or arm.is_pointer
                        or arm.is_target
                        or arm.is_save
                        or (scope_id, var_name) in save_stmt_var_guards
                        or arm.initializer_node is not None
                    ):
                        dc.error(
                            "E_STORAGE_CONFLICT",
                            f"Cray pointee '{var_name}' cannot have SAVE, ALLOCATABLE, POINTER, TARGET, or initializer",
                        )
                    if (scope_id, var_name) in scope_var_common or var_name in equiv_members_by_scope.get(scope_id, ()):
                        dc.error(
                            "E_STORAGE_CONFLICT",
                            f"Cray pointee '{var_name}' cannot be in COMMON or EQUIVALENCE",
                        )
                    if (scope_id, var_name) in data_target_var_guards:
                        dc.error(
                            "E_STORAGE_CONFLICT",
                            f"Cray pointee '{var_name}' cannot be initialized by DATA",
                        )
                    storage_val = StorageID(scope_id, StorageKind.CRAY_POINTEE, eid.declaration_node)
                elif eid.kind is EntityKind.PROCEDURE:
                    storage_val = NoStorage()
                elif eq_root in comp_common:
                    cb_name = comp_common[eq_root]
                    cb_nid = scope_common_first_node[(scope_id, cb_name)]
                    storage_val = StorageID(scope_id, StorageKind.COMMON, cb_nid)
                elif var_name in equiv_members_by_scope.get(scope_id, ()):
                    anc_nid, anc_slot = comp_anchor.get(eq_root, (eid.declaration_node, eid.item_position))
                    storage_val = StorageID(scope_id, StorageKind.EQUIVALENCE, anc_nid, anc_slot)
                elif (
                    is_result
                    and scope_id in entry_res_anchor_by_scope
                ):
                    storage_val = StorageID(scope_id, StorageKind.ENTRY_SHARED, entry_res_anchor_by_scope[scope_id])
                elif (
                    unit is not None
                    and bool(unit.entries)
                    and arena.satisfiable(saved_guard) is not Proof.NO
                ):
                    storage_val = StorageID(scope_id, StorageKind.ENTRY_SHARED, eid.declaration_node)
                else:
                    storage_val = StorageID(scope_id, st_kind, eid.declaration_node)
                storage_cases.append(GuardedCase(arm.guard, storage_val, (arm.origin,)))

            if save_ev_cases:
                ev_domain = arena.or_(*(c.guard for c in save_ev_cases))
                builder.set_save_evidence(
                    eid,
                    (
                        make_guarded_value(
                            arena,
                            ev_domain,
                            (save_ev_cases[0],),
                            kind=CoverageEvidenceKind.SCOPE_RESOLUTION,
                            input_ids=(eid,),
                        ),
                    ),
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
            init_gv = make_guarded_value(
                arena, domain, tuple(init_cases),
                kind=CoverageEvidenceKind.SCOPE_RESOLUTION, input_ids=(eid,),
            )
            storage_gv = make_guarded_value(
                arena, domain, tuple(storage_cases),
                kind=CoverageEvidenceKind.SCOPE_RESOLUTION, input_ids=(eid,),
            )

            if (scope_id, var_name) in cray_pointer_by_key:
                if any(isinstance(sc.value, ShapeSpec) for sc in shape_gv.cases):
                    dc.error("E_STORAGE_CONFLICT", f"Cray pointer '{var_name}' must be scalar")
                ptr_is_int = all(
                    isinstance(tc.value, IntrinsicTypeExpr) and tc.value.category is IntrinsicCategory.INTEGER
                    for tc in type_gv.cases
                )
                if not ptr_is_int:
                    dc.error("E_STORAGE_CONFLICT", f"Cray pointer '{var_name}' must have INTEGER type")
                # Force default-kind or implicit Cray pointers to INTEGER(8) (pointer width)
                if all(arm.var_type == "" for arm in arms) or any(
                    isinstance(tc.value, IntrinsicTypeExpr)
                    and tc.value.category is IntrinsicCategory.INTEGER
                    and isinstance(tc.value.kind, DefaultKind)
                    for tc in type_gv.cases
                ):
                    ptr_i8 = make_intrinsic_type(IntrinsicCategory.INTEGER, 8)
                    type_gv = make_guarded_value(
                        arena,
                        domain,
                        (GuardedCase(domain, ptr_i8, (arms[0].origin,)),),
                        kind=CoverageEvidenceKind.SCOPE_RESOLUTION,
                        input_ids=(eid,),
                    )

            narrowed_gvs: dict[str, Any] = {}
            for label, gv in (("type", type_gv), ("role", role_gv), ("init", init_gv)):
                if gv.conflict != arena.false():
                    ngv, ok_narrow = _narrow_conflict_to_valid_domain(
                        gv, domain, eid, label, var_name
                    )
                    if ok_narrow:
                        narrowed_gvs[label] = ngv
                    else:
                        _emit_conf(
                            CellKey(eid, "R2", label),
                            "E_CONFLICT",
                            f"conflicting {label} declarations for '{var_name}' across overlapping guards",
                            subject=eid,
                            guard=gv.conflict,
                            node_id=eid.declaration_node,
                        )
            type_gv = narrowed_gvs.get("type", type_gv)
            role_gv = narrowed_gvs.get("role", role_gv)
            init_gv = narrowed_gvs.get("init", init_gv)
            for tc in type_gv.cases:
                if (
                    isinstance(tc.value, IntrinsicTypeExpr)
                    and tc.value.category is IntrinsicCategory.CHARACTER
                    and isinstance(tc.value.character_length, DeferredCharacterLength)
                ):
                    for rc in role_gv.cases:
                        overlap = arena.and_(tc.guard, rc.guard)
                        if (
                            arena.satisfiable(overlap) is not Proof.NO
                            and not rc.value.allocatable
                            and not rc.value.pointer
                        ):
                            _emit_conf(
                                CellKey(eid, "R2", "deferred_char_role"),
                                "E_CONFLICT",
                                f"deferred-length CHARACTER '{var_name}' requires ALLOCATABLE or POINTER",
                                subject=eid,
                                guard=overlap,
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
            res = builder.resolve_name_in_scope(ref.scope_id, ref.name, ref.guard)
            if arena.satisfiable(res.ambiguous_guard) is not Proof.NO:
                _emit_conf(
                    CellKey(ref.node_id, "R3", "use_ambiguous"),
                    "E_USE_AMBIGUOUS",
                    f"ambiguous USE reference to '{ref.name}'",
                    guard=res.ambiguous_guard,
                    node_id=ref.node_id,
                )
            if not res.cases:
                continue
            target_cases: list[GuardedCase[EntityID]] = []
            ref_type_cases: list[GuardedCase[TypeExpr]] = []
            assoc_path: tuple[EntityID, ...] = ()
            for rc in res.cases:
                eid = rc.entity_id
                if rc.edge is not None:
                    if not assoc_path and rc.edge.path:
                        assoc_path = rc.edge.path
                    if rc.edge.kind is AssociationStepKind.HOST_ASSOCIATION:
                        builder.record_host_capture(ref.scope_id, eid, rc.guard)
                target_cases.append(GuardedCase(rc.guard, eid, (ref.origin,)))
                ent_arms = arms_by_entity.get(eid, ())
                if ref.is_write and any(arm.is_parameter for arm in ent_arms):
                    inter_p = arena.and_(
                        rc.guard,
                        arena.or_(*(arm.guard for arm in ent_arms if arm.is_parameter)),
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
                if ref.is_write:
                    in_guards = [
                        arm.guard
                        for arm in ent_arms
                        if arm.intent.upper() == "IN" and not arm.is_pointer
                    ]
                    if in_guards:
                        overlap = arena.and_(rc.guard, arena.or_(*in_guards))
                        if arena.satisfiable(overlap) is not Proof.NO:
                            _emit_conf(
                                CellKey(ref.node_id, "R4", "intent_in_write"),
                                "E_CONFLICT",
                                f"cannot assign to INTENT(IN) dummy '{ref.name}'",
                                subject=eid,
                                guard=overlap,
                                node_id=ref.node_id,
                            )
                ent_type_gv = entity_type_gvs.get(eid)
                if ent_type_gv is None:
                    spec = builder.intrinsic_module_entity(eid)
                    if spec is not None:
                        if spec.is_width_only and spec.entity_name.upper() != "C_LONG_DOUBLE":
                            _emit_unsup(
                                CellKey(ref.node_id, "R3", "width_only_intrinsic_const"),
                                "R3",
                                f"intrinsic module kind '{spec.entity_name}' cannot be used as a value",
                                ref.node_id,
                            )
                        ref_type_cases.append(GuardedCase(rc.guard, spec.fortran_type, (ref.origin,)))
                else:
                    for c in ent_type_gv.cases:
                        inter_t = arena.and_(rc.guard, c.guard)
                        if arena.satisfiable(inter_t) is not Proof.NO:
                            ref_type_cases.append(GuardedCase(inter_t, c.value, c.provenance))

            eid = next(iter(res.cases)).entity_id
            target_gv = make_guarded_value(
                arena,
                ref.guard,
                tuple(target_cases),
                kind=CoverageEvidenceKind.SCOPE_RESOLUTION,
                input_ids=(ref.reference_id, eid),
            )
            val_type_gv = make_guarded_value(
                arena,
                ref.guard,
                tuple(ref_type_cases),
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
                association_path=assoc_path,
                access_plan_id=access_plan_id if ref.node_id else NoPlan(PlanFamily.ACCESS),
                value_type=val_type_gv,
                object_type=val_type_gv,
            )
            builder.add_reference(ref.reference_id, bref)
            resolved_refs[ref.reference_id] = bref
            builder.associate_node_record(ref.node_id, access_plan_id)
            first_type = ref_type_cases[0].value if ref_type_cases else None
            ref_src = builder.source_node(ref.node_id)
            ref_st = ref_src.node_id.structural_path
            ref_tag = str(ref_st[1]) if len(ref_st) > 1 else ""
            if isinstance(first_type, (IntrinsicTypeExpr, DerivedTypeExpr, UnlimitedPolymorphicTypeExpr, AssumedTypeExpr)) and ref_tag == "Identifier":
                ent_sgv = evaluator.entity_shapes.get(eid)
                ent_r = 0
                if ent_sgv is not None:
                    for sc in ent_sgv.cases:
                        if (
                            isinstance(sc.value, ShapeSpec)
                            and arena.satisfiable(arena.and_(ref.guard, sc.guard)) is not Proof.NO
                        ):
                            ent_r = len(sc.value.dimensions)
                            break
                builder.set_solved_expr(
                    SolvedExprFact(ref.node_id, ref.guard, first_type, rank=ent_r)
                )

        _NON_FOLDED_ARRAY_INTRINSICS = frozenset({
            "SIZE",
            "SHAPE",
            "LBOUND",
            "UBOUND",
            "SUM",
            "PRODUCT",
            "MINVAL",
            "MAXVAL",
            "ANY",
            "ALL",
            "COUNT",
            "DOT_PRODUCT",
            "MATMUL",
            "TRANSPOSE",
            "MERGE",
            "PACK",
            "UNPACK",
            "CSHIFT",
            "EOSHIFT",
            "SPREAD",
            "RESHAPE",
            "MAXLOC",
            "MINLOC",
        })

        def _entity_rank_under_guard(eid: EntityID, guard: GuardID) -> int:
            sgv = evaluator.entity_shapes.get(eid)
            if sgv is None:
                return 0
            for sc in sgv.cases:
                if (
                    isinstance(sc.value, ShapeSpec)
                    and arena.satisfiable(arena.and_(guard, sc.guard)) is not Proof.NO
                ):
                    return len(sc.value.dimensions)
            return 0

        def _shape_arg_extent(
            shape_nid: NodeID,
            scope_id: ScopeID,
            guard: GuardID,
            local_types: dict[str, tuple[IntrinsicTypeExpr, int]] | None,
        ) -> int | None:
            sc_cases = evaluator.eval_const_under_guard(shape_nid, scope_id, guard)
            if sc_cases and isinstance(sc_cases[0][1], ConstArrayValue):
                return len(sc_cases[0][1].elements)
            s_node = builder.source_node(shape_nid)
            s_st = s_node.node_id.structural_path
            s_tag = str(s_st[1]) if len(s_st) > 1 else ""
            if s_tag == "ArrayConstructor":
                vals = [it for it in source_field(s_node, "values") if isinstance(it, SourceChild)]
                if all(
                    str(builder.source_node(v.node_id).node_id.structural_path[1]) != "ImpliedDo"
                    for v in vals
                    if len(builder.source_node(v.node_id).node_id.structural_path) > 1
                ):
                    total = 0
                    for v in vals:
                        vt_r = solve_expr_fact(v.node_id, scope_id, local_types)
                        if vt_r is None:
                            return None
                        if vt_r[1] == 0:
                            total += 1
                        elif vt_r[1] == 1:
                            sub_ext = _shape_arg_extent(v.node_id, scope_id, guard, local_types)
                            if sub_ext is None:
                                return None
                            total += sub_ext
                        else:
                            return None
                    return total
            if s_tag == "Identifier":
                ref_id = builder.ref_id_for_node(shape_nid)
                bref = resolved_refs.get(ref_id) if ref_id is not None else None
                seid: EntityID | None = None
                if bref is not None and bref.targets.cases:
                    seid = next(
                        (
                            tc.value for tc in bref.targets.cases
                            if arena.satisfiable(arena.and_(guard, tc.guard)) is not Proof.NO
                        ),
                        None,
                    )
                if seid is None:
                    raw_sn = (source_scalar_str(s_node, "name") or source_scalar_str(s_node, "base_name")).strip().lower()
                    res_sn = builder.resolve_name_in_scope(scope_id, raw_sn, guard)
                    seid = next(
                        (
                            rc.entity_id for rc in res_sn.cases
                            if arena.satisfiable(arena.and_(guard, rc.guard)) is not Proof.NO
                        ),
                        None,
                    )
                ssgv = evaluator.entity_shapes.get(seid) if seid is not None else None
                if ssgv is not None:
                    for sc in ssgv.cases:
                        if isinstance(sc.value, ShapeSpec) and len(sc.value.dimensions) == 1:
                            dim0 = sc.value.dimensions[0]
                            lb0 = next(
                                (c.value for c in dim0.lower_value.cases if arena.satisfiable(arena.and_(guard, c.guard)) is not Proof.NO),
                                1,
                            )
                            ub0 = next(
                                (c.value for c in dim0.upper_value.cases if arena.satisfiable(arena.and_(guard, c.guard)) is not Proof.NO),
                                0,
                            )
                            return max(0, ub0 - lb0 + 1)
            if s_tag == "FunctionCall":
                fn_s = (source_scalar_str(s_node, "name") or source_scalar_str(s_node, "base_name")).strip().upper()
                if fn_s == "SHAPE":
                    acts = extract_call_actuals(s_node)
                    if acts:
                        arg_fr = solve_expr_fact(acts[0][1], scope_id, local_types)
                        if arg_fr is not None:
                            return arg_fr[1]
            return None

        def _solve_substring_fact(
            node: SourceNode,
            node_id: NodeID,
            scope_id: ScopeID,
            guard: GuardID,
            local_types: dict[str, tuple[IntrinsicTypeExpr, int]] | None,
        ) -> tuple[IntrinsicTypeExpr, int] | None:
            sub_parts = source_substring_parts(node)
            if sub_parts is None:
                return None
            base_name, base_target_id, lo_id, hi_id = sub_parts
            for bid in (lo_id, hi_id):
                if bid is not None:
                    bf = solve_expr_fact(bid, scope_id, local_types)
                    if bf is None:
                        return None
                    if bf[0].category is not IntrinsicCategory.INTEGER or bf[1] != 0:
                        _emit_conf(
                            CellKey(bid, "R3", "substr_bound_type"),
                            "E_TYPE",
                            "substring bound must be scalar INTEGER",
                            node_id=bid,
                        )
                        return None
            base_t: IntrinsicTypeExpr | None = None
            base_r = 0
            if base_name is not None:
                ref_id = builder.ref_id_for_node(node_id)
                bref = resolved_refs.get(ref_id) if ref_id is not None else None
                if bref is not None and bref.targets.cases:
                    teid = next(
                        (
                            tc.value for tc in bref.targets.cases
                            if arena.satisfiable(arena.and_(guard, tc.guard)) is not Proof.NO
                        ),
                        None,
                    )
                    t_gv = entity_type_gvs.get(teid) if teid is not None else None
                    if t_gv is not None:
                        base_t = next(
                            (
                                tc.value for tc in t_gv.cases
                                if isinstance(tc.value, IntrinsicTypeExpr)
                                and arena.satisfiable(arena.and_(guard, tc.guard)) is not Proof.NO
                            ),
                            None,
                        )
                    if teid is not None:
                        base_r = _entity_rank_under_guard(teid, guard)
            elif base_target_id is not None:
                bf_t = solve_expr_fact(base_target_id, scope_id, local_types)
                if bf_t is not None:
                    base_t, base_r = bf_t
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
            sub_const_val = unique_const_if_covered(arena, guard, sub_const_cases) if base_r == 0 else None
            builder.set_solved_expr(SolvedExprFact(node_id, guard, res_sub, sub_const_val, rank=base_r))
            return res_sub, base_r

        def _solve_array_subscript(
            node: SourceNode,
            node_id: NodeID,
            scope_id: ScopeID,
            guard: GuardID,
            sub_items: tuple[tuple[bool, NodeID | None, NodeID | None, NodeID | None, NodeID | None], ...],
            local_types: dict[str, tuple[IntrinsicTypeExpr, int]] | None,
        ) -> tuple[IntrinsicTypeExpr, int] | None:
            arr_raw_name = source_scalar_str(node, "name").strip().lower()
            lt_entry = local_types.get(arr_raw_name) if (local_types is not None and arr_raw_name) else None
            ref_id = builder.ref_id_for_node(node_id)
            bref = resolved_refs.get(ref_id) if ref_id is not None else None
            ent_type: TypeExpr | None
            if lt_entry is not None and isinstance(lt_entry, tuple):
                ent_type, ent_rank = lt_entry[0], lt_entry[1]
            else:
                if bref is None or not bref.targets.cases:
                    return None
                eid = next(
                    (
                        tc.value for tc in bref.targets.cases
                        if arena.satisfiable(arena.and_(guard, tc.guard)) is not Proof.NO
                    ),
                    None,
                )
                if eid is None:
                    return None
                im_spec_sub = builder.intrinsic_module_entity(eid)
                sub_arms = arms_by_entity.get(eid, ())
                is_intr_entity = bool(
                    sub_arms
                    and any(a.is_intrinsic for a in sub_arms)
                    and not any(a.is_external or a.dim_specs for a in sub_arms)
                )
                if (im_spec_sub is not None and im_spec_sub.kind_category == "intrinsic_proc") or is_intr_entity:
                    return _solve_call_expr(
                        node,
                        node_id,
                        scope_id,
                        guard,
                        local_types,
                        actuals_override=tuple((None, s[1]) for s in sub_items if s[1] is not None),
                    )
                if lt_entry is not None:
                    ent_type = lt_entry
                    ent_rank = _entity_rank_under_guard(eid, guard)
                else:
                    ent_rank = _entity_rank_under_guard(eid, guard)
                    t_gv = entity_type_gvs.get(eid)
                    ent_type_cases = (
                        [
                            GuardedCase(arena.and_(guard, tc.guard), tc.value, (node.origin,))
                            for tc in t_gv.cases
                            if isinstance(tc.value, (IntrinsicTypeExpr, DerivedTypeExpr, UnlimitedPolymorphicTypeExpr, AssumedTypeExpr))
                            and arena.satisfiable(arena.and_(guard, tc.guard)) is not Proof.NO
                        ]
                        if t_gv is not None
                        else []
                    )
                    ent_type = ent_type_cases[0].value if ent_type_cases else None
            if ent_type is None:
                return None
            if ent_rank == 0:
                if (
                    isinstance(ent_type, IntrinsicTypeExpr)
                    and ent_type.category is IntrinsicCategory.CHARACTER
                    and str(node.node_id.structural_path[1]) == "ArrayRef"
                    and len(sub_items) == 1
                    and sub_items[0][0]
                    and sub_items[0][4] is None
                ):
                    return _solve_substring_fact(node, node_id, scope_id, guard, local_types)
                _emit_conf(
                    CellKey(node_id, "R3", "subscript_scalar"),
                    "E_TYPE",
                    "cannot apply array subscript to scalar variable",
                    node_id=node_id,
                )
                return None
            if len(sub_items) != ent_rank:
                _emit_conf(
                    CellKey(node_id, "R3", "subscript_count"),
                    "E_TYPE",
                    f"expected {ent_rank} subscript(s), got {len(sub_items)}",
                    node_id=node_id,
                )
                return None
            res_rank = 0
            for is_rng, expr_id, lo_id, hi_id, step_id in sub_items:
                if is_rng:
                    for bid in (lo_id, hi_id, step_id):
                        if bid is not None:
                            bf = solve_expr_fact(bid, scope_id, local_types)
                            if bf is None:
                                return None
                            if bf[0].category is not IntrinsicCategory.INTEGER or bf[1] != 0:
                                _emit_conf(
                                    CellKey(bid, "R3", "section_bound_type"),
                                    "E_TYPE",
                                    "array section bound/stride must be scalar INTEGER",
                                    node_id=bid,
                                )
                                return None
                    res_rank += 1
                else:
                    if expr_id is None:
                        return None
                    ef = solve_expr_fact(expr_id, scope_id, local_types)
                    if ef is None:
                        return None
                    if (ef[0].category is not IntrinsicCategory.INTEGER or ef[1] > 1) and not (
                        ef[0].category is IntrinsicCategory.REAL and ef[1] == 0
                    ):
                        _emit_conf(
                            CellKey(expr_id, "R3", "subscript_type"),
                            "E_TYPE",
                            "array subscript must have INTEGER type and rank <= 1",
                            node_id=expr_id,
                        )
                        return None
                    res_rank += ef[1]
            sub_t_cases: list[GuardedCase[Any]] = list(ent_type_cases) if (lt_entry is None and ent_type_cases) else [GuardedCase(guard, ent_type, (node.origin,))]
            rem_sub_g = arena.and_(guard, arena.not_(arena.or_(*(c.guard for c in sub_t_cases))))
            if arena.satisfiable(rem_sub_g) is not Proof.NO:
                sub_t_cases.append(GuardedCase(rem_sub_g, ent_type, (node.origin,)))
            guarded_sub_t = make_guarded_value(
                arena,
                guard,
                tuple(sub_t_cases),
                input_ids=(node_id,),
            )
            guarded_sub_r = make_guarded_value(
                arena,
                guard,
                (GuardedCase(guard, res_rank, (node.origin,)),),
                input_ids=(node_id,),
            )
            builder.set_solved_expr(
                SolvedExprFact(
                    node_id,
                    guard,
                    ent_type,
                    None,
                    rank=res_rank,
                    guarded_type=guarded_sub_t,
                    guarded_rank=guarded_sub_r,
                )
            )
            return ent_type, res_rank  # type: ignore[return-value]

        def _solve_call_expr(
            node: SourceNode,
            node_id: NodeID,
            scope_id: ScopeID,
            guard: GuardID,
            local_types: dict[str, tuple[IntrinsicTypeExpr, int]] | None = None,
            *,
            actuals_override: tuple[tuple[str | None, NodeID], ...] | None = None,
            fact_overrides: dict[NodeID, tuple[IntrinsicTypeExpr, int]] | None = None,
        ) -> tuple[IntrinsicTypeExpr, int] | None:
            raw_fn = (
                source_scalar_str(node, "name") or source_scalar_str(node, "base_name")
            ).strip()
            low_fn = raw_fn.lower()
            inner_pct_val = unwrap_percent_val_node(builder, node_id, guard)
            if inner_pct_val is not None:
                val_res = solve_expr_fact(inner_pct_val, scope_id, local_types)
                if val_res is None:
                    return None
                val_fact = builder.solved_expr(inner_pct_val)
                if val_fact is not None:
                    builder.set_solved_expr(
                        SolvedExprFact(
                            node_id, guard, val_fact.type_expr, val_fact.const_value,
                            rank=val_fact.rank, guarded_type=val_fact.guarded_type,
                            guarded_rank=val_fact.guarded_rank, guarded_constant=val_fact.guarded_constant,
                        )
                    )
                else:
                    builder.set_solved_expr(SolvedExprFact(node_id, guard, val_res[0], None, rank=val_res[1]))
                return val_res
            actuals = list(actuals_override) if actuals_override is not None else extract_call_actuals(node)
            if local_types is not None and low_fn in local_types and (scope_id, low_fn) not in stmt_func_by_scope_name:
                lt_type, lt_rank = local_types[low_fn]
                if lt_rank > 0:
                    sec_rank = 0
                    for _akw, aid in actuals:
                        a_sp = builder.source_node(aid).node_id.structural_path
                        a_tag = str(a_sp[1]) if len(a_sp) > 1 else ""
                        if a_tag == "ArrayTriplet":
                            sec_rank += 1
                        else:
                            af = solve_expr_fact(aid, scope_id, local_types)
                            if af is not None:
                                sec_rank += af[1]
                    guarded_lt_t = make_guarded_value(
                        arena, guard, (GuardedCase(guard, lt_type, (node.origin,)),), input_ids=(node_id,)
                    )
                    guarded_lt_r = make_guarded_value(
                        arena, guard, (GuardedCase(guard, sec_rank, (node.origin,)),), input_ids=(node_id,)
                    )
                    builder.set_solved_expr(
                        SolvedExprFact(
                            node_id, guard, lt_type, None, rank=sec_rank,
                            guarded_type=guarded_lt_t, guarded_rank=guarded_lt_r,
                        )
                    )
                    return lt_type, sec_rank  # type: ignore[return-value]
            dt_ctor = builder.resolve_derived_type_in_scope(scope_id, low_fn, guard)
            if dt_ctor is not None and (scope_id, low_fn) not in stmt_func_by_scope_name:
                for _kw, aid in actuals:
                    if _is_proc_designator_actual(aid, scope_id, guard, local_types):
                        continue
                    if solve_expr_fact(aid, scope_id, local_types) is None:
                        return None
                dt_expr = DerivedTypeExpr(
                    type_id=dt_ctor.type_id,
                    polymorphic=False,
                    parameters=(),
                )
                guarded_dt = make_guarded_value(
                    arena, guard, (GuardedCase(guard, dt_expr, (node.origin,)),), input_ids=(node_id,)
                )
                guarded_r0 = make_guarded_value(
                    arena, guard, (GuardedCase(guard, 0, (node.origin,)),), input_ids=(node_id,)
                )
                builder.set_solved_expr(
                    SolvedExprFact(
                        node_id,
                        guard,
                        dt_expr,
                        None,
                        rank=0,
                        guarded_type=guarded_dt,
                        guarded_rank=guarded_r0,
                    )
                )
                return dt_expr, 0  # type: ignore[return-value]
            collected_call = calls_by_node_scope.get((node_id, scope_id))
            if collected_call is not None:
                res_im = builder.resolve_name_in_scope(scope_id, low_fn, guard)
                if any(
                    (im := builder.intrinsic_module_entity(rc.entity_id)) is not None
                    and im.kind_category == "intrinsic_proc"
                    for rc in res_im.cases
                ):
                    collected_call = None
            if collected_call is not None:
                grouped_actuals: list[tuple[str | None, list[NodeID]]] = []
                act_stack: list[object] = list(reversed(source_field(node, "actuals")))
                while act_stack:
                    actual_item = act_stack.pop()
                    if isinstance(actual_item, SourceActual):
                        keyword = actual_item.keyword.spelling.lower() if isinstance(actual_item.keyword, ActualKeywordToken) else None
                        grouped_actuals.append((keyword, list(source_actual_nodes(actual_item))))
                    elif isinstance(actual_item, SourceSequenceValue):
                        act_stack.extend(reversed(actual_item.items))
                stmt_func = stmt_func_by_scope_name.get((scope_id, low_fn))
                if stmt_func is not None and (len(grouped_actuals) != len(stmt_func.dummy_entities)
                                              or any(kw is not None for kw, _ in grouped_actuals)):
                    _emit_conf(CellKey(node_id, "R4", "stmt_func_arguments"), "E_CONFLICT",
                               "statement function requires positional arguments matching its dummies",
                               node_id=node_id)
                    return None
                for position, (_kw, actual_nodes) in enumerate(grouped_actuals):
                    for actual_id in actual_nodes:
                        actual_source = builder.source_node(actual_id)
                        actual_path = actual_source.node_id.structural_path
                        actual_name = source_scalar_str(actual_source, "name").strip().lower()
                        if (len(actual_path) > 1 and actual_path[1] == "Identifier"
                                and (scope_id, actual_name) in stmt_func_by_scope_name):
                            _emit_conf(CellKey(actual_id, "R4", "stmt_func_actual"), "E_CONFLICT",
                                       "statement function cannot be passed as an actual argument",
                                       node_id=actual_id)
                            return None
                        if stmt_func is None and _is_proc_designator_actual(actual_id, scope_id, guard, local_types):
                            continue
                        actual_fact = solve_expr_fact(actual_id, scope_id, local_types)
                        if actual_fact is None:
                            return None
                        if stmt_func is not None:
                            solved_actual = builder.solved_expr(actual_id)
                            rank_cases = (solved_actual.guarded_rank.cases
                                          if solved_actual and solved_actual.guarded_rank else
                                          (GuardedCase(builder.node_guard(actual_id), actual_fact[1], (actual_source.origin,)),))
                            if any(case.value != 0 and arena.satisfiable(
                                    arena.and_(guard, case.guard)) is not Proof.NO for case in rank_cases):
                                _emit_conf(CellKey(node_id, "R4", "stmt_func_actual_rank"), "E_TYPE",
                                           "statement-function actual must be scalar", node_id=actual_id)
                                return None
                            dummy_types = entity_type_gvs.get(stmt_func.dummy_entities[position])
                            actual_types: tuple[GuardedCase[TypeExpr], ...] = (
                                solved_actual.guarded_type.cases if solved_actual and solved_actual.guarded_type else
                                (GuardedCase(builder.node_guard(actual_id), actual_fact[0], (actual_source.origin,)),))
                            if dummy_types and any(
                                (not isinstance(dummy_case.value, IntrinsicTypeExpr)
                                 or not isinstance(actual_case.value, IntrinsicTypeExpr)
                                 or (dummy_case.value.category is IntrinsicCategory.CHARACTER)
                                    != (actual_case.value.category is IntrinsicCategory.CHARACTER)
                                 or (dummy_case.value.category is IntrinsicCategory.LOGICAL)
                                    != (actual_case.value.category is IntrinsicCategory.LOGICAL))
                                and arena.satisfiable(arena.and_(guard, dummy_case.guard, actual_case.guard)) is not Proof.NO
                                for dummy_case in dummy_types.cases for actual_case in actual_types):
                                _emit_conf(CellKey(node_id, "R4", "stmt_func_actual_type"), "E_TYPE",
                                           "statement-function actual has incompatible type", node_id=actual_id)
                                return None
                target = None
                iface_proc = None
                if stmt_func is None and local_types is not None and low_fn in local_types:
                    lt_type, lt_rank = local_types[low_fn]
                    if lt_rank > 0:
                        sec_rank = 0
                        for _akw, aid in actuals:
                            a_sp = builder.source_node(aid).node_id.structural_path
                            a_tag = str(a_sp[1]) if len(a_sp) > 1 else ""
                            if a_tag == "ArrayTriplet":
                                sec_rank += 1
                            else:
                                af = solve_expr_fact(aid, scope_id, local_types)
                                if af is not None:
                                    sec_rank += af[1]
                        builder.set_solved_expr(SolvedExprFact(node_id, guard, lt_type, None, rank=sec_rank))
                        return lt_type, sec_rank  # type: ignore[return-value]
                if stmt_func is None:
                    actual_facts_gen: list[tuple[str | None, Any, int]] = []
                    for g_kw, g_nodes in grouped_actuals:
                        if g_nodes and _is_proc_designator_actual(g_nodes[0], scope_id, guard, local_types):
                            actual_facts_gen.append((g_kw, ProcedureActualType(), 0))
                        else:
                            g_fact = builder.solved_expr(g_nodes[0]) if g_nodes else None
                            g_t = g_fact.type_expr if g_fact is not None else None
                            g_r = g_fact.rank if g_fact is not None else 0
                            actual_facts_gen.append((g_kw, g_t, g_r))
                    gen_match = builder.resolve_generic_specific(
                        scope_id, low_fn, actual_facts_gen, False, guard,
                        entity_type_gvs=entity_type_gvs, entity_shapes=evaluator.entity_shapes,
                    )
                    if gen_match is not None:
                        _sp_name, target, iface_proc = gen_match
                        matched_entry = entry_by_name[_sp_name][1] if _sp_name in entry_by_name else None
                    else:
                        target = proc_units_by_parent_name.get((scope_id, low_fn))
                        if target is None:
                            res_fn = builder.resolve_name_in_scope(scope_id, low_fn, guard)
                            for rc in res_fn.cases:
                                if rc.entity_id in proc_units_by_eid:
                                    target = proc_units_by_eid[rc.entity_id]
                                    break
                        if target is None:
                            walk_s: ScopeID | None = builder.parent_scope_of(scope_id)
                            while walk_s is not None:
                                target = proc_units_by_parent_name.get((walk_s, low_fn))
                                if target is not None:
                                    break
                                walk_s = builder.parent_scope_of(walk_s)
                        if target is None:
                            cand_iface = builder.find_interface_proc(scope_id, low_fn)
                            cand_ext = builder.resolve_procedure_unit(scope_id, low_fn)
                            if cand_iface is not None and cand_ext is not None:
                                iface_lbl = (cand_iface.bind_c_name or cand_iface.proc_name).lower() if cand_iface.is_bind_c else ""
                                ext_lbl = (cand_ext.bind_c_name or cand_ext.name).lower() if cand_ext.is_bind_c else ""
                                if (cand_iface.is_bind_c != cand_ext.is_bind_c) or (cand_iface.is_bind_c and iface_lbl != ext_lbl) or (len(cand_iface.param_names) != len(cand_ext.dummy_names)):
                                    iface_proc = cand_iface
                                    cand_ext = None
                            target = cand_ext
                        matched_entry = None
                        if target is None and iface_proc is None:
                            entry_hit = entry_by_name.get(low_fn)
                            if entry_hit is not None:
                                target, matched_entry = entry_hit
                        if target is None and iface_proc is None:
                            iface_proc = builder.find_interface_proc(scope_id, low_fn)
                            if iface_proc is None:
                                cand_arms_fn = decls_by_key.get((scope_id, low_fn), ())
                                if not cand_arms_fn:
                                    res_ca = builder.resolve_name_in_scope(scope_id, low_fn, guard)
                                    for rc in res_ca.cases:
                                        if rc.entity_id in arms_by_entity:
                                            cand_arms_fn = tuple(arms_by_entity[rc.entity_id])
                                            break
                                for ca in cand_arms_fn:
                                    if ca.is_procedure and ca.procedure_interface:
                                        iface_proc = (
                                            builder.find_interface_proc(scope_id, ca.procedure_interface)
                                            or builder.find_interface_proc(ca.scope_id, ca.procedure_interface)
                                        )
                                        if iface_proc is None:
                                            target = (
                                                builder.resolve_contained_or_external_procedure(scope_id, ca.procedure_interface)
                                                or builder.resolve_contained_or_external_procedure(ca.scope_id, ca.procedure_interface)
                                            )
                                        break
                if target is not None and target.unit_kind != "Function":
                    if target.file_id != scope_id.file_id and not target.is_module_procedure:
                        caller_arms_sub = decls_by_key.get((scope_id, low_fn), ())
                        caller_t_gv = (
                            entity_type_gvs.get(caller_arms_sub[0].entity_id)
                            if caller_arms_sub
                            else None
                        )
                        sub_fn_t = (
                            next(
                                (
                                    c.value
                                    for c in caller_t_gv.cases
                                    if arena.satisfiable(arena.and_(guard, c.guard)) is not Proof.NO
                                ),
                                None,
                            )
                            if caller_t_gv is not None
                            else None
                        )
                        if sub_fn_t is None:
                            first_c = low_fn[:1]
                            sub_fn_t = make_intrinsic_type(
                                IntrinsicCategory.INTEGER if first_c in "ijklmn" else IntrinsicCategory.REAL,
                                None,
                            )
                        guarded_sub_t = make_guarded_value(
                            arena, guard, (GuardedCase(guard, sub_fn_t, (node.origin,)),), input_ids=(node_id,)
                        )
                        guarded_sub_r = make_guarded_value(
                            arena, guard, (GuardedCase(guard, 0, (node.origin,)),), input_ids=(node_id,)
                        )
                        builder.set_solved_expr(
                            SolvedExprFact(
                                node_id, guard, sub_fn_t, None, rank=0,
                                guarded_type=guarded_sub_t, guarded_rank=guarded_sub_r,
                            )
                        )
                        return sub_fn_t, 0  # type: ignore[return-value]
                    _emit_conf(CellKey(node_id, "R4", "call_kind"), "E_CONFLICT",
                               f"SUBROUTINE '{raw_fn}' cannot be used as a function", node_id=node_id)
                    return None
                target_res_key = (
                    (matched_entry.result_name or target.result_name)
                    if target is not None and "matched_entry" in locals() and matched_entry is not None
                    else target.result_name if target is not None else low_fn
                )
                result_arms = (
                    (decls_by_key.get((target.unit_scope, target_res_key), ())
                     or decls_by_key.get((target.unit_scope, target.result_name), ()))
                    if target is not None else decls_by_key.get((scope_id, low_fn), ())
                )
                if not result_arms and target is None:
                    res_fn_arms = builder.resolve_name_in_scope(scope_id, low_fn, guard)
                    for rc in res_fn_arms.cases:
                        if rc.entity_id in arms_by_entity:
                            result_arms = tuple(arms_by_entity[rc.entity_id])
                            break
                if target is None and iface_proc is not None and iface_proc.return_type:
                    iface_res_t = interface_type_str_to_expr(
                        iface_proc.return_type,
                        builder=builder,
                        scope_id=iface_proc.scope_id,
                        guard=guard,
                    )
                    if iface_res_t is not None:
                        iface_rk = len(iface_proc.result_dims) if iface_proc.result_dims else 0
                        guarded_iface_t = make_guarded_value(
                            arena, guard, (GuardedCase(guard, iface_res_t, (node.origin,)),), input_ids=(node_id,)
                        )
                        guarded_iface_r = make_guarded_value(
                            arena, guard, (GuardedCase(guard, iface_rk, (node.origin,)),), input_ids=(node_id,)
                        )
                        builder.set_solved_expr(
                            SolvedExprFact(node_id, guard, iface_res_t, None, rank=iface_rk,
                                           guarded_type=guarded_iface_t, guarded_rank=guarded_iface_r)
                        )
                        return iface_res_t, iface_rk  # type: ignore[return-value]
                if target is None and iface_proc is None:
                    dt_ctor = builder.resolve_derived_type_in_scope(scope_id, low_fn, guard)
                    if dt_ctor is not None:
                        dt_expr = DerivedTypeExpr(
                            type_id=dt_ctor.type_id,
                            polymorphic=False,
                            parameters=(),
                        )
                        guarded_dt = make_guarded_value(
                            arena, guard, (GuardedCase(guard, dt_expr, (node.origin,)),), input_ids=(node_id,)
                        )
                        guarded_r0 = make_guarded_value(
                            arena, guard, (GuardedCase(guard, 0, (node.origin,)),), input_ids=(node_id,)
                        )
                        builder.set_solved_expr(
                            SolvedExprFact(
                                node_id,
                                guard,
                                dt_expr,
                                None,
                                rank=0,
                                guarded_type=guarded_dt,
                                guarded_rank=guarded_r0,
                            )
                        )
                        return dt_expr, 0  # type: ignore[return-value]
                from src.intrinsics import FORTRAN_INTRINSIC_TO_C as _FITC_gen
                _generic_intr_fallthrough = bool(
                    not result_arms
                    and target is None
                    and iface_proc is None
                    and stmt_func is None
                    and builder.visible_generics_in_scope(scope_id, low_fn)
                    and raw_fn.upper() in _FITC_gen
                    and not any(
                        a.is_external or a.is_procedure
                        for a in decls_by_key.get((scope_id, low_fn), ())
                    )
                )
                if not result_arms and not _generic_intr_fallthrough:
                    imp_none_g = builder.implicit_none_guard(scope_id)
                    implicit_none_on_guard = (
                        arena.satisfiable(arena.and_(guard, arena.not_(imp_none_g))) is Proof.NO
                    )
                    missing_use_nodes = {
                        uc.node_id for uc in builder.unsupported_constructs() if uc.node_id is not None
                    }
                    has_missing_use = any(
                        ur.node_id in missing_use_nodes for ur in builder.use_records(scope_id)
                    )
                    unit_rec = units_by_scope.get(scope_id)
                    unit_g = builder.node_guard(unit_rec.unit_node_id) if unit_rec is not None else arena.true()
                    has_valid_sibling = arena.satisfiable(arena.and_(unit_g, arena.not_(guard))) is Proof.YES
                    if implicit_none_on_guard and not has_missing_use and has_valid_sibling:
                        builder.add_invalid_subdomain(
                            InvalidSubdomainRecord(
                                guard=guard,
                                node_id=node_id,
                                scope_id=scope_id,
                                status=ConfigDomainStatus.SOURCE_INVALID,
                                reason=f"undeclared function '{raw_fn.lower()}' under IMPLICIT NONE",
                                candidate_entities=(),
                            )
                        )
                        return None
                    _emit_conf(CellKey(node_id, "R4", "call_result"), "E_UNBOUND",
                               f"function '{raw_fn}' has no known result type", node_id=node_id)
                    return None
                if result_arms:
                    result_entity = result_arms[0].entity_id
                    result_types = entity_type_gvs.get(result_entity)
                    if result_types is None or not result_types.cases:
                        return None
                    active_results = [case for case in result_types.cases
                                      if arena.satisfiable(arena.and_(guard, case.guard)) is not Proof.NO]
                    if not active_results:
                        return None
                    result_type = active_results[0].value
                    if not isinstance(result_type, (IntrinsicTypeExpr, DerivedTypeExpr, UnlimitedPolymorphicTypeExpr, AssumedTypeExpr)):
                        return None
                    if target is not None:
                        caller_arms = decls_by_key.get((scope_id, low_fn), ())
                        explicitly_typed = [arm for arm in caller_arms
                                            if builder.has_source_node(arm.decl_node_id)
                                            and builder.source_node(arm.decl_node_id).kind is SourceNodeKind.DECLARATION]
                        caller_types = entity_type_gvs.get(explicitly_typed[0].entity_id) if explicitly_typed else None
                        if caller_types is not None:
                            for caller_case in caller_types.cases:
                                for result_case in result_types.cases:
                                    if arena.satisfiable(arena.and_(guard, caller_case.guard, result_case.guard)) is Proof.NO:
                                        continue
                                    left, right = caller_case.value, result_case.value
                                    if isinstance(left, IntrinsicTypeExpr) and isinstance(right, IntrinsicTypeExpr):
                                        call_fopts = builder.file_compile_options(scope_id.file_id)
                                        def _eff_k(tp: IntrinsicTypeExpr) -> int:
                                            if isinstance(tp.kind, ExplicitKind) and isinstance(tp.kind.expression, IntegerLiteral):
                                                return tp.kind.expression.value
                                            if tp.category is IntrinsicCategory.INTEGER:
                                                return call_fopts.int_width
                                            if tp.category in (IntrinsicCategory.REAL, IntrinsicCategory.COMPLEX):
                                                return call_fopts.real_width
                                            return call_fopts.int_width if tp.category is IntrinsicCategory.LOGICAL else 1
                                        if left.category is not right.category or _eff_k(left) != _eff_k(right):
                                            _emit_conf(CellKey(node_id, "R4", "call_result_type"), "E_CONFLICT",
                                                       f"caller declaration of '{raw_fn}' conflicts with its result type",
                                                       node_id=node_id)
                    explicit_cases: list[GuardedCase[TypeExpr]] = []
                    if target is not None and any(isinstance(case.value, IntrinsicTypeExpr)
                            and case.value.category is IntrinsicCategory.CHARACTER
                            and isinstance(case.value.character_length, AssumedCharacterLength)
                            for case in active_results):
                        caller_arms = decls_by_key.get((scope_id, low_fn), ())
                        caller_types = entity_type_gvs.get(caller_arms[0].entity_id) if caller_arms else None
                        assumed_domain = arena.or_(*(arena.and_(guard, case.guard) for case in active_results
                            if isinstance(case.value, IntrinsicTypeExpr)
                            and case.value.category is IntrinsicCategory.CHARACTER
                            and isinstance(case.value.character_length, AssumedCharacterLength)))
                        explicit_cases = [case for case in caller_types.cases
                                          if isinstance(case.value, IntrinsicTypeExpr)
                                          and case.value.category is IntrinsicCategory.CHARACTER
                                          and isinstance(case.value.character_length, ExplicitCharacterLength)] if caller_types else []
                        covered = arena.or_(*(case.guard for case in explicit_cases)) if explicit_cases else arena.false()
                        if arena.implies(assumed_domain, covered) is not Proof.YES:
                            _emit_conf(CellKey(node_id, "R4", "assumed_char_result"), "E_UNBOUND",
                                       f"assumed-length function '{raw_fn}' requires a caller result length",
                                       node_id=node_id)
                            return None
                        if (isinstance(result_type, IntrinsicTypeExpr)
                                and result_type.category is IntrinsicCategory.CHARACTER
                                and isinstance(result_type.character_length, AssumedCharacterLength)):
                            matching = next((case.value for case in explicit_cases
                                             if arena.satisfiable(arena.and_(active_results[0].guard, case.guard))
                                             is not Proof.NO), None)
                            if not isinstance(matching, IntrinsicTypeExpr):
                                return None
                            result_type = matching
                    shape = evaluator.entity_shapes.get(result_entity)
                    type_cases: list[GuardedCase[TypeExpr]] = []
                    for result_case in active_results:
                        active = arena.and_(guard, result_case.guard)
                        if (isinstance(result_case.value, IntrinsicTypeExpr)
                                and isinstance(result_case.value.character_length, AssumedCharacterLength)
                                and target is not None):
                            for caller_case in explicit_cases:
                                overlap = arena.and_(active, caller_case.guard)
                                if arena.satisfiable(overlap) is not Proof.NO:
                                    type_cases.append(GuardedCase(overlap, caller_case.value,
                                                                  (*result_case.provenance, *caller_case.provenance)))
                        else:
                            type_cases.append(GuardedCase(active, result_case.value, result_case.provenance))
                    res_rank_cases: list[GuardedCase[int]] = ([GuardedCase(arena.and_(guard, case.guard),
                        len(case.value.dimensions) if isinstance(case.value, ShapeSpec) else 0, case.provenance)
                        for case in shape.cases if arena.satisfiable(arena.and_(guard, case.guard)) is not Proof.NO]
                        if shape else [GuardedCase(guard, 0, (node.origin,))])
                    if target is not None and target.is_elemental:
                        elem_rank = max((gf[2] for gf in actual_facts_gen), default=0)
                        if elem_rank > 0:
                            res_rank_cases = [GuardedCase(guard, elem_rank, (node.origin,))]
                    guarded_type = make_guarded_value(arena, guard, tuple(type_cases), input_ids=(node_id,))
                    guarded_rank = make_guarded_value(arena, guard, tuple(res_rank_cases), input_ids=(node_id,))
                    if (arena.satisfiable(guarded_type.missing) is not Proof.NO
                            or arena.satisfiable(guarded_type.conflict) is not Proof.NO
                            or arena.satisfiable(guarded_rank.missing) is not Proof.NO
                            or arena.satisfiable(guarded_rank.conflict) is not Proof.NO):
                        _emit_conf(CellKey(node_id, "R4", "call_result_coverage"), "E_UNBOUND",
                                   f"function '{raw_fn}' has incomplete or conflicting result facts", node_id=node_id)
                        return None
                    result_rank = res_rank_cases[0].value
                    builder.set_solved_expr(SolvedExprFact(node_id, guard, result_type, None, rank=result_rank,
                                                           guarded_type=guarded_type, guarded_rank=guarded_rank))
                    return result_type, result_rank  # type: ignore[return-value]
            if actuals_override is None and source_has_guarded_actuals(node):
                variant_types: list[GuardedCase[TypeExpr]] = []
                variant_ranks: list[GuardedCase[int]] = []
                for active, selected in source_actual_variants(node, arena, guard, builder.node_guard):
                    solved = _solve_call_expr(node, node_id, scope_id, active, local_types,
                                              actuals_override=selected)
                    if solved is None:
                        return None
                    branch_fact = builder.solved_expr(node_id)
                    if branch_fact is not None and branch_fact.guarded_type is not None:
                        variant_types.extend(GuardedCase(arena.and_(active, case.guard), case.value, case.provenance)
                                             for case in branch_fact.guarded_type.cases
                                             if arena.satisfiable(arena.and_(active, case.guard)) is not Proof.NO)
                    else:
                        variant_types.append(GuardedCase(active, solved[0], (node.origin,)))
                    if branch_fact is not None and branch_fact.guarded_rank is not None:
                        variant_ranks.extend(GuardedCase(arena.and_(active, case.guard), case.value, case.provenance)
                                             for case in branch_fact.guarded_rank.cases
                                             if arena.satisfiable(arena.and_(active, case.guard)) is not Proof.NO)
                    else:
                        variant_ranks.append(GuardedCase(active, solved[1], (node.origin,)))
                types = make_guarded_value(arena, guard, tuple(variant_types), input_ids=(node_id,))
                ranks = make_guarded_value(arena, guard, tuple(variant_ranks), input_ids=(node_id,))
                if (not variant_types or not variant_ranks or arena.satisfiable(types.missing) is not Proof.NO
                        or arena.satisfiable(types.conflict) is not Proof.NO
                        or arena.satisfiable(ranks.missing) is not Proof.NO
                        or arena.satisfiable(ranks.conflict) is not Proof.NO):
                    _emit_conf(CellKey(node_id, "R3", "guarded_actual_coverage"), "E_UNBOUND",
                               f"conditional arguments of '{raw_fn}' are incomplete", node_id=node_id)
                    return None
                first_type, first_rank = variant_types[0].value, variant_ranks[0].value
                assert isinstance(first_type, IntrinsicTypeExpr)
                builder.set_solved_expr(SolvedExprFact(node_id, guard, first_type, rank=first_rank,
                                                       guarded_type=types, guarded_rank=ranks))
                return first_type, first_rank
            ref_id_sub = builder.ref_id_for_node(node_id)
            is_intr_mod_proc = False
            canon_intr_name: str | None = None
            if ref_id_sub is not None and ref_id_sub in resolved_refs:
                for tc_sub in resolved_refs[ref_id_sub].targets.cases:
                    im_spec = builder.intrinsic_module_entity(tc_sub.value)
                    if im_spec is not None and im_spec.kind_category == "intrinsic_proc":
                        is_intr_mod_proc = True
                        break
                    sub_e_arms = arms_by_entity.get(tc_sub.value, ())
                    if (
                        sub_e_arms
                        and any(a.is_intrinsic for a in sub_e_arms)
                        and not any(a.is_external or a.dim_specs for a in sub_e_arms)
                    ):
                        is_intr_mod_proc = True
                        canon_intr_name = builder.entity_name(tc_sub.value).strip().upper()
                        break
            if not is_intr_mod_proc:
                cand_arms = decls_by_key.get((scope_id, low_fn), ())
                if (
                    cand_arms
                    and any(a.is_intrinsic for a in cand_arms)
                    and not any(a.is_external or a.dim_specs for a in cand_arms)
                ):
                    is_intr_mod_proc = True
            if (
                not is_intr_mod_proc
                and not builder.visible_generics_in_scope(scope_id, low_fn)
                and (local_types is None or low_fn not in local_types)
                and (
                    bool(decls_by_key.get((scope_id, low_fn)))
                    or (ref_id_sub is not None and ref_id_sub in resolved_refs)
                )
            ):
                if any(kw is not None for kw, _aid in actuals):
                    _emit_conf(
                        CellKey(node_id, "R3", "subscript_keyword"),
                        "E_TYPE",
                        f"keyword argument not allowed in subscript of '{raw_fn}'",
                        node_id=node_id,
                    )
                    return None
                sub_items = tuple((False, aid, None, None, None) for _kw, aid in actuals)
                return _solve_array_subscript(node, node_id, scope_id, guard, sub_items, local_types)

            fn_name = canon_intr_name or raw_fn.upper()
            if fn_name in ("ALLOCATED", "ASSOCIATED", "SAME_TYPE_AS", "EXTENDS_TYPE_OF"):
                for _kw, aid in actuals:
                    solve_expr_fact(aid, scope_id, local_types)
                res_l = make_intrinsic_type(IntrinsicCategory.LOGICAL, None)
                builder.set_solved_expr(SolvedExprFact(node_id, guard, res_l, rank=0))
                return res_l, 0
            if fn_name == "NULL":
                if actuals:
                    mf = solve_expr_fact(actuals[0][1], scope_id, local_types)
                    if mf is not None:
                        builder.set_solved_expr(SolvedExprFact(node_id, guard, mf[0], rank=mf[1]))
                        return mf[0], mf[1]
                res_n = make_intrinsic_type(IntrinsicCategory.INTEGER, None)
                builder.set_solved_expr(SolvedExprFact(node_id, guard, res_n, rank=0))
                return res_n, 0
            if fn_name == "PRESENT":
                arg_node = builder.source_node(actuals[0][1]) if len(actuals) == 1 else None
                arg_path = tuple(str(part) for part in arg_node.node_id.structural_path) if arg_node is not None else ()
                name = source_scalar_str(arg_node, "name").lower() if arg_node is not None else ""
                covered = arena.false()
                if len(arg_path) >= 2 and arg_path[1] == "Identifier" and name:
                    res_pr = builder.resolve_name_in_scope(scope_id, name, guard)
                    opt_g_list: list[GuardID] = []
                    for rc in res_pr.cases:
                        owner_u = units_by_scope.get(rc.entity_id.scope)
                        if owner_u is None:
                            continue
                        owner_dummies = {d.lower() for d in owner_u.dummy_names}
                        for ent_u in owner_u.entries:
                            owner_dummies.update(d.lower() for d in ent_u.dummy_names)
                        ent_low = builder.entity_name(rc.entity_id).lower()
                        if ent_low not in owner_dummies:
                            continue
                        for arm in arms_by_entity.get(rc.entity_id, ()):
                            if arm.is_optional:
                                opt_g_list.append(arena.and_(rc.guard, arm.guard))
                    if opt_g_list:
                        covered = arena.or_(*opt_g_list)
                if len(arg_path) < 2 or arg_path[1] != "Identifier" or arena.implies(guard, covered) is not Proof.YES:
                    _emit_conf(CellKey(node_id, "R4", "present_argument"), "E_CONFLICT",
                               "PRESENT requires an OPTIONAL dummy argument", node_id=node_id)
                    return None
            _POLYMORPHIC_ARG_INTRINSICS = frozenset({
                "SIZE", "LBOUND", "UBOUND", "SHAPE", "RANK", "PRESENT",
                "ALLOCATED", "ASSOCIATED", "C_ASSOCIATED", "IS_CONTIGUOUS", "TRANSFER",
                "PACK", "UNPACK", "RESHAPE", "CSHIFT", "EOSHIFT",
                "TRANSPOSE", "MERGE", "SPREAD", "LOC", "STORAGE_SIZE",
                "C_SIZEOF", "SIZEOF", "C_LOC", "C_FUNLOC",
                "SAME_TYPE_AS", "EXTENDS_TYPE_OF", "REDUCE",
            })
            red_op_nid: NodeID | None = None
            if fn_name == "REDUCE":
                _b_red_pre, _ = bind_intrinsic_args(actuals, KEYWORD_DUMMY_ORDER["REDUCE"][0])
                red_op_nid = _b_red_pre.get("operation")
            if fact_overrides is None:
                states: list[tuple[GuardID, dict[NodeID, tuple[IntrinsicTypeExpr, int]]]] = [(guard, {})]
                local_type_map = ({name: value[0] for name, value in local_types.items()}
                                  if local_types is not None else None)
                for _kw, argument_id in actuals:
                    if argument_id == red_op_nid or (
                        fn_name == "C_FUNLOC"
                        and _is_proc_designator_actual(argument_id, scope_id, guard, local_types)
                    ):
                        continue
                    argument = solve_expr_fact(argument_id, scope_id, local_types)
                    if argument is None:
                        return None
                    fact = builder.solved_expr(argument_id)
                    if fact is not None and fact.guarded_type is not None:
                        type_options = [(case.guard, case.value) for case in fact.guarded_type.cases]
                    elif fact is not None and fact.type_expr is not None and not isinstance(fact.type_expr, IntrinsicTypeExpr):
                        type_options = [(fact.guard, fact.type_expr)]
                    else:
                        inferred = evaluator.infer_expr_type_under_guard(
                            argument_id, scope_id, guard, local_types=local_type_map)
                        type_options = ([(case_guard, typ) for case_guard, typ, _ in inferred]
                                        if inferred else [(guard, argument[0])])
                    rank_options = ([(case.guard, case.value) for case in fact.guarded_rank.cases]
                                    if fact is not None and fact.guarded_rank is not None else [(guard, argument[1])])
                    next_states: list[tuple[GuardID, dict[NodeID, tuple[IntrinsicTypeExpr, int]]]] = []
                    for state_guard, selected_facts in states:
                        for type_guard, selected_type in type_options:
                            for rank_guard, selected_rank in rank_options:
                                active = arena.and_(state_guard, type_guard, rank_guard)
                                if arena.satisfiable(active) is Proof.NO:
                                    continue
                                if not isinstance(selected_type, IntrinsicTypeExpr) and fn_name not in _POLYMORPHIC_ARG_INTRINSICS:
                                    _emit_conf(CellKey(node_id, "R5", "intrinsic_argument_type"), "E_TYPE",
                                               f"unsupported argument type for intrinsic '{fn_name}'",
                                               guard=active, node_id=argument_id)
                                    return None
                                facts = dict(selected_facts)
                                facts[argument_id] = (selected_type, selected_rank)  # type: ignore[assignment]
                                next_states.append((active, facts))
                    states = next_states
                if len(states) > 1:
                    type_cases_intrinsic: list[GuardedCase[TypeExpr]] = []
                    rank_cases_intrinsic: list[GuardedCase[int]] = []
                    for active, selected_facts in states:
                        selected_result = _solve_call_expr(node, node_id, scope_id, active, local_types,
                            actuals_override=tuple(actuals), fact_overrides=selected_facts)
                        if selected_result is None:
                            return None
                        type_cases_intrinsic.append(GuardedCase(active, selected_result[0], (node.origin,)))
                        rank_cases_intrinsic.append(GuardedCase(active, selected_result[1], (node.origin,)))
                    types = make_guarded_value(arena, guard, tuple(type_cases_intrinsic), input_ids=(node_id,))
                    ranks = make_guarded_value(arena, guard, tuple(rank_cases_intrinsic), input_ids=(node_id,))
                    if (arena.satisfiable(types.missing) is not Proof.NO or arena.satisfiable(types.conflict) is not Proof.NO
                            or arena.satisfiable(ranks.missing) is not Proof.NO
                            or arena.satisfiable(ranks.conflict) is not Proof.NO):
                        _emit_conf(CellKey(node_id, "R5", "intrinsic_guard_coverage"), "E_UNBOUND",
                                   f"conditional argument facts for '{fn_name}' are incomplete", node_id=node_id)
                        return None
                    first_type, first_rank = type_cases_intrinsic[0].value, rank_cases_intrinsic[0].value
                    if fn_name not in _POLYMORPHIC_ARG_INTRINSICS:
                        assert isinstance(first_type, IntrinsicTypeExpr)
                    builder.set_solved_expr(SolvedExprFact(node_id, guard, first_type, rank=first_rank,
                                                           guarded_type=types, guarded_rank=ranks))
                    return first_type, first_rank  # type: ignore[return-value]
                if states:
                    fact_overrides = states[0][1]
            arg_facts: list[tuple[str | None, NodeID, IntrinsicTypeExpr, int]] = []
            for kw, aid in actuals:
                if aid == red_op_nid or (
                    fn_name == "C_FUNLOC"
                    and _is_proc_designator_actual(aid, scope_id, guard, local_types)
                ):
                    continue
                af = (fact_overrides or {}).get(aid) or solve_expr_fact(aid, scope_id, local_types)
                if af is None:
                    return None
                arg_facts.append((kw, aid, af[0], af[1]))

            arg_map_t = {aid: at for _kw, aid, at, _ar in arg_facts}
            arg_map_r = {aid: ar for _kw, aid, _at, ar in arg_facts}
            val_types = [(aid, at) for kw, aid, at, _ar in arg_facts if kw != "kind"]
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
                if (
                    arg_map_t[bound_isv["string"]].category is not IntrinsicCategory.CHARACTER
                    or arg_map_t[bound_isv[sec_key]].category is not IntrinsicCategory.CHARACTER
                ):
                    _emit_conf(
                        CellKey(node_id, "R2", "call_type"),
                        "E_TYPE",
                        f"intrinsic '{fn_name}' requires CHARACTER operands",
                        node_id=node_id,
                    )
                    return None
                if "back" in bound_isv and arg_map_t[bound_isv["back"]].category is not IntrinsicCategory.LOGICAL:
                    _emit_conf(
                        CellKey(node_id, "R2", "call_type"),
                        "E_TYPE",
                        f"intrinsic '{fn_name}' BACK argument must have LOGICAL type",
                        node_id=node_id,
                    )
                    return None
                if "kind" in bound_isv and arg_map_t[bound_isv["kind"]].category is not IntrinsicCategory.INTEGER:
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
            elif fn_name in ("ANY", "ALL", "COUNT"):
                kw_m = KEYWORD_DUMMY_ORDER[fn_name][0]
                bm, _ = bind_intrinsic_args(actuals, kw_m)
                if "mask" not in bm or arg_map_t[bm["mask"]].category is not IntrinsicCategory.LOGICAL or arg_map_r[bm["mask"]] < 1:
                    _emit_conf(
                        CellKey(node_id, "R3", "call_type"),
                        "E_TYPE",
                        f"intrinsic '{fn_name}' requires a LOGICAL array MASK",
                        node_id=node_id,
                    )
                    return None
            elif fn_name in ("DOT_PRODUCT", "MATMUL"):
                if len(actuals) < 2:
                    _emit_conf(
                        CellKey(node_id, "R3", "call_type"),
                        "E_TYPE",
                        f"intrinsic '{fn_name}' requires two array arguments",
                        node_id=node_id,
                    )
                    return None
                t0, r0 = arg_map_t[actuals[0][1]], arg_map_r[actuals[0][1]]
                t1, r1 = arg_map_t[actuals[1][1]], arg_map_r[actuals[1][1]]
                both_ok = (
                    (t0.category is IntrinsicCategory.LOGICAL and t1.category is IntrinsicCategory.LOGICAL)
                    or (is_numeric(t0.category) and is_numeric(t1.category))
                )
                if not both_ok:
                    _emit_conf(
                        CellKey(node_id, "R3", "call_type"),
                        "E_TYPE",
                        f"intrinsic '{fn_name}' incompatible operand types",
                        node_id=node_id,
                    )
                    return None
                if fn_name == "DOT_PRODUCT" and (r0 != 1 or r1 != 1):
                    _emit_conf(
                        CellKey(node_id, "R3", "call_type"),
                        "E_TYPE",
                        "DOT_PRODUCT requires two rank-1 vectors",
                        node_id=node_id,
                    )
                    return None
                if fn_name == "MATMUL" and (r0 not in (1, 2) or r1 not in (1, 2) or (r0 == 1 and r1 == 1)):
                    _emit_conf(
                        CellKey(node_id, "R3", "call_type"),
                        "E_TYPE",
                        f"invalid ranks ({r0}, {r1}) for MATMUL",
                        node_id=node_id,
                    )
                    return None

            def _bind_call_with_mask(fn_n: str, acts: list[tuple[str | None, NodeID]], pnames: tuple[str, ...]) -> dict[str, NodeID]:
                b_res, _ = bind_intrinsic_args(acts, pnames)
                mask_fns = {"SUM", "PRODUCT", "MINVAL", "MAXVAL", "MINLOC", "MAXLOC", "IALL", "IANY", "IPARITY", "FINDLOC"}
                dim_pos = 2 if fn_n == "FINDLOC" else 1
                if (
                    fn_n in mask_fns
                    and "dim" in b_res
                    and "mask" not in b_res
                    and not any(kw == "dim" for kw, _ in acts)
                    and dim_pos < len(acts)
                    and acts[dim_pos][0] is None
                    and arg_map_t[b_res["dim"]].category is IntrinsicCategory.LOGICAL
                ):
                    b_res["mask"] = b_res["dim"]
                    del b_res["dim"]
                return b_res

            kind_param_node: NodeID | None = None
            if fn_name in ("INDEX", "SCAN", "VERIFY"):
                sec_key2 = "substring" if fn_name == "INDEX" else "set"
                bound_isv2, _ = bind_intrinsic_args(actuals, ("string", sec_key2, "back", "kind"))
                kind_param_node = bound_isv2.get("kind")
            elif fn_name in ("SIZE", "LBOUND", "UBOUND", "COUNT", "SHAPE"):
                pnames = (
                    ("array", "dim", "kind")
                    if fn_name in ("SIZE", "LBOUND", "UBOUND")
                    else ("mask", "dim", "kind")
                    if fn_name == "COUNT"
                    else ("source", "kind")
                )
                bound_aq, _ = bind_intrinsic_args(actuals, pnames)
                kind_param_node = bound_aq.get("kind")
            elif fn_name in ("MAXLOC", "MINLOC", "FINDLOC", "SUM", "PRODUCT", "MINVAL", "MAXVAL"):
                pnames_m = KEYWORD_DUMMY_ORDER[fn_name][0]
                bound_m = _bind_call_with_mask(fn_name, actuals, pnames_m)
                kind_param_node = bound_m.get("kind")
            elif fn_name in KIND_SELECTOR_VALUE_ARITY:
                arity_k = KIND_SELECTOR_VALUE_ARITY[fn_name]
                kw_k = next((aid for kw, aid in actuals if kw == "kind"), None)
                if kw_k is not None:
                    kind_param_node = kw_k
                elif len(actuals) > arity_k:
                    kind_param_node = actuals[arity_k][1]
            else:
                bound_k, _ = bind_intrinsic_args(actuals, ("a", "kind"))
                if "kind" in bound_k and fn_name in ("INT", "REAL"):
                    kind_param_node = bound_k["kind"]

            local_elem_types = (
                {k: v[0] for k, v in local_types.items()}
                if local_types is not None
                else None
            )
            tcases: list[tuple[GuardID, IntrinsicTypeExpr, tuple[OriginID, ...]]] = []
            res_t: TypeExpr | None = None
            if fn_name == "REDUCE":
                b_red_t, _ = bind_intrinsic_args(actuals, KEYWORD_DUMMY_ORDER["REDUCE"][0])
                red_arr_nid = b_red_t.get("array")
                if red_arr_nid is not None and red_arr_nid in arg_map_t:
                    res_t = arg_map_t[red_arr_nid]
            elif (
                fn_name in ("PACK", "UNPACK", "RESHAPE", "CSHIFT", "EOSHIFT", "TRANSPOSE", "MERGE", "SPREAD")
                and arg_facts
                and not isinstance(arg_facts[0][2], IntrinsicTypeExpr)
            ):
                res_t = arg_facts[0][2]
            elif (
                fn_name == "TRANSFER"
                and len(arg_facts) >= 2
                and not isinstance(arg_facts[1][2], IntrinsicTypeExpr)
            ):
                res_t = arg_facts[1][2]
            elif fn_name in ("C_LOC", "C_FUNLOC"):
                target_cptr = "c_ptr" if fn_name == "C_LOC" else "c_funptr"
                im_cptr = next(
                    (
                        s
                        for s in builder.intrinsic_module_entities()
                        if getattr(s, "module_name", "") == "ISO_C_BINDING"
                        and getattr(s, "entity_name", "").lower() == target_cptr
                    ),
                    None,
                )
                if im_cptr is None:
                    from src.hir.associations import build_intrinsic_module_specs

                    im_cptr = build_intrinsic_module_specs().get("ISO_C_BINDING", {}).get(target_cptr)
                if im_cptr is not None:
                    res_t = DerivedTypeExpr(
                        type_id=TypeID(
                            defining_entity=im_cptr.entity_id,
                            declaration_node=im_cptr.entity_id.declaration_node,
                        ),
                        polymorphic=False,
                        parameters=(),
                    )
                else:
                    res_t = make_intrinsic_type(IntrinsicCategory.INTEGER, 8)
            else:
                tcases = list(
                    evaluator.infer_call_type_cases(
                        fn_name, actuals, scope_id, guard, node.origin, local_types=local_elem_types
                    )
                )
                res_t = tcases[0][1] if tcases else None
            if res_t is None:
                mod_res = builder.resolve_name_in_scope(scope_id, fn_name.lower(), guard)
                for mc in mod_res.cases:
                    spec = builder.intrinsic_module_entity(mc.entity_id)
                    if spec is not None and spec.kind_category == "intrinsic_proc" and spec.fortran_type is not None:
                        cg = arena.and_(guard, mc.guard)
                        if arena.satisfiable(cg) is not Proof.NO:
                            tcases.append((cg, spec.fortran_type, (node.origin,)))
                            if res_t is None:
                                res_t = spec.fortran_type
            if res_t is None:
                if fn_name in ("IEEE_VALUE", "IEEE_COPY_SIGN") and arg_facts:
                    res_t = arg_facts[0][2]
                elif fn_name in (
                    "IEEE_IS_NAN",
                    "IEEE_IS_FINITE",
                    "IEEE_SUPPORT_INF",
                    "IEEE_SUPPORT_NAN",
                    "IEEE_IS_NORMAL",
                    "IEEE_SUPPORT_DATATYPE",
                    "C_ASSOCIATED",
                ):
                    res_t = make_intrinsic_type(IntrinsicCategory.LOGICAL, None)
                elif fn_name in ("C_SIZEOF", "LOC", "MALLOC"):
                    res_t = make_intrinsic_type(IntrinsicCategory.INTEGER, 8)
            if res_t is None and fn_name in _POLYMORPHIC_ARG_INTRINSICS:
                if fn_name in ("PACK", "UNPACK", "RESHAPE", "CSHIFT", "EOSHIFT", "TRANSPOSE", "MERGE", "SPREAD") and arg_facts:
                    res_t = arg_facts[0][2]
                elif fn_name == "TRANSFER" and len(arg_facts) >= 2:
                    res_t = arg_facts[1][2]
                elif fn_name in ("SIZE", "LBOUND", "UBOUND", "SHAPE", "RANK", "STORAGE_SIZE", "C_SIZEOF", "SIZEOF", "LOC"):
                    res_t = make_intrinsic_type(IntrinsicCategory.INTEGER, None)
                elif fn_name in ("PRESENT", "ALLOCATED", "ASSOCIATED", "IS_CONTIGUOUS", "SAME_TYPE_AS", "EXTENDS_TYPE_OF"):
                    res_t = make_intrinsic_type(IntrinsicCategory.LOGICAL, None)
            if res_t is None:
                _emit_unsup(
                    CellKey(node_id, "R5", "call_type"),
                    "R5",
                    f"unable to resolve return type for intrinsic '{fn_name}'",
                    node_id,
                )
                return None

            if (
                kind_param_node is not None
                and isinstance(res_t, IntrinsicTypeExpr)
                and isinstance(res_t.kind, ExplicitKind)
                and isinstance(res_t.kind.expression, IntegerLiteral)
            ):
                kw_val = res_t.kind.expression.value
                if kw_val not in ALLOWED_KINDS[res_t.category]:
                    _emit_unsup(
                        CellKey(node_id, "R2", "call_kind"),
                        "R2",
                        f"unsupported kind {kw_val} for intrinsic '{fn_name}'",
                        node_id,
                    )
                    return None

            res_rank = 0
            if fn_name in (
                "SIZE",
                "RANK",
                "KIND",
                "DOT_PRODUCT",
                "LEN",
                "PRESENT",
                "ETIME",
                "SECOND",
                "DSECND",
                "C_SIZEOF",
                "SIZEOF",
                "STORAGE_SIZE",
                "C_LOC",
                "C_FUNLOC",
                "LOC",
                "MALLOC",
                "NEW_LINE",
                "COMMAND_ARGUMENT_COUNT",
                "IARGC",
                "MCLOCK",
                "MCLOCK8",
                "TIME",
                "RAND",
                "RAN",
                "IRAND",
                "IS_CONTIGUOUS",
                "IS_IOSTAT_END",
                "IS_IOSTAT_EOR",
                *TYPE_ONLY_INQUIRY_INTRINSICS,
            ):
                res_rank = 0
            elif fn_name == "TRANSFER":
                bound_tr, _ = bind_intrinsic_args(actuals, ("source", "mold", "size"))
                res_rank = (
                    1
                    if "size" in bound_tr
                    or ("mold" in bound_tr and arg_map_r.get(bound_tr["mold"], 0) > 0)
                    else 0
                )
            elif fn_name in ("BESSEL_JN", "BESSEL_YN") and len(actuals) >= 3:
                res_rank = 1
            elif fn_name in ("IEEE_IS_NAN", "IEEE_IS_FINITE", "IEEE_IS_NORMAL", "IEEE_VALUE", "IEEE_COPY_SIGN"):
                res_rank = max((ar for _kw, _aid, _at, ar in arg_facts), default=0)
            elif fn_name in ("IEEE_SUPPORT_INF", "IEEE_SUPPORT_NAN", "IEEE_SUPPORT_DATATYPE", "C_ASSOCIATED"):
                res_rank = 0
            elif fn_name in ("SHAPE", "PACK"):
                res_rank = 1
            elif fn_name == "TRANSPOSE":
                res_rank = 2
            elif fn_name in ("LBOUND", "UBOUND"):
                biq, _ = bind_intrinsic_args(actuals, ("array", "dim", "kind"))
                res_rank = 0 if "dim" in biq else 1
            elif fn_name in (
                "SUM", "PRODUCT", "MINVAL", "MAXVAL", "ANY", "ALL", "COUNT",
                "MAXLOC", "MINLOC", "IALL", "IANY", "IPARITY", "PARITY", "NORM2", "FINDLOC",
            ):
                rd_names = (
                    ("mask", "dim")
                    if fn_name == "PARITY"
                    else ("array", "dim")
                    if fn_name == "NORM2"
                    else KEYWORD_DUMMY_ORDER[fn_name][0]
                )
                b_rd = _bind_call_with_mask(fn_name, actuals, rd_names)
                ak = "mask" if fn_name in ("ANY", "ALL", "COUNT", "PARITY") else "array"
                src_r = arg_map_r[b_rd[ak]] if ak in b_rd else 0
                if "dim" in b_rd:
                    res_rank = max(0, src_r - 1)
                else:
                    res_rank = 1 if fn_name in ("MAXLOC", "MINLOC", "FINDLOC") else 0
            elif fn_name == "REDUCE":
                b_red_r, _ = bind_intrinsic_args(actuals, KEYWORD_DUMMY_ORDER["REDUCE"][0])
                src_r = arg_map_r[b_red_r["array"]] if "array" in b_red_r else 0
                res_rank = max(0, src_r - 1) if "dim" in b_red_r else 0
            elif fn_name == "MATMUL":
                r0, r1 = arg_map_r[actuals[0][1]], arg_map_r[actuals[1][1]]
                res_rank = 2 if (r0 == 2 and r1 == 2) else 1
            elif fn_name == "UNPACK":
                bu, _ = bind_intrinsic_args(actuals, ("vector", "mask", "field"))
                res_rank = arg_map_r[bu["mask"]] if "mask" in bu else 0
            elif fn_name in ("CSHIFT", "EOSHIFT"):
                bsh, _ = bind_intrinsic_args(
                    actuals, tuple(d.lower() for d in ARRAY_TRANSFORM_DUMMY_NAMES[fn_name])
                )
                res_rank = arg_map_r[bsh["array"]] if "array" in bsh else 0
            elif fn_name == "SPREAD":
                bsp, _ = bind_intrinsic_args(actuals, ("source", "dim", "ncopies"))
                res_rank = (arg_map_r[bsp["source"]] + 1) if "source" in bsp else 1
                if res_rank > 7:
                    _emit_unsup(
                        CellKey(node_id, "R3", "rank"),
                        "R3",
                        "SPREAD result rank > 7 is not supported",
                        node_id,
                    )
                    return None
            elif fn_name == "RESHAPE":
                brs, _ = bind_intrinsic_args(actuals, ("source", "shape", "pad", "order"))
                sh_ext = (
                    _shape_arg_extent(brs["shape"], scope_id, guard, local_types)
                    if "shape" in brs
                    else None
                )
                if sh_ext is None or not (1 <= sh_ext <= 7):
                    _emit_unsup(
                        CellKey(node_id, "R3", "reshape_rank"),
                        "R3",
                        "RESHAPE requires a constant-rank 1..7 SHAPE argument in M5.d",
                        node_id,
                    )
                    return None
                res_rank = sh_ext
            elif fn_name == "MERGE":
                res_rank = max((ar for _k, _id, _t, ar in arg_facts), default=0)
            elif fn_name in KIND_SELECTOR_VALUE_ARITY:
                arity_k = KIND_SELECTOR_VALUE_ARITY[fn_name]
                val_facts = [
                    ar
                    for idx_k, (kw_k, _id, _t, ar) in enumerate(arg_facts)
                    if idx_k < arity_k and kw_k != "kind"
                ]
                res_rank = max(val_facts, default=0)
            elif fn_name in ELEMENTAL_INTRINSICS or any(ar > 0 for _k, _id, _t, ar in arg_facts):
                res_rank = max((ar for kw, _id, _t, ar in arg_facts if kw != "kind"), default=0)

            def _subtree_has_call(root_nid: NodeID, target_upper: str) -> bool:
                stack_c: list[object] = [SourceChild(root_nid)]
                seen_c: set[NodeID] = set()
                while stack_c:
                    it_c = stack_c.pop()
                    if isinstance(it_c, SourceChild):
                        cnid = it_c.node_id
                        if cnid in seen_c or not builder.has_source_node(cnid):
                            continue
                        seen_c.add(cnid)
                        csn = builder.source_node(cnid)
                        ctag = str(csn.node_id.structural_path[1]) if len(csn.node_id.structural_path) > 1 else ""
                        if ctag == "FunctionCall":
                            cname_c = (source_scalar_str(csn, "name") or source_scalar_str(csn, "base_name")).strip().upper()
                            if cname_c == target_upper:
                                return True
                        for cf in csn.fields:
                            stack_c.extend(cf.items)
                    elif isinstance(it_c, SourceActual):
                        for aid_c in source_actual_nodes(it_c):
                            stack_c.append(SourceChild(aid_c))
                    elif isinstance(it_c, SourceSequenceValue):
                        stack_c.extend(it_c.items)
                    elif isinstance(it_c, SourceChoice):
                        for alt_c in it_c.alternatives:
                            stack_c.extend(alt_c.items)
                return False

            const_val: CONST_VALUE | None = None
            if fn_name == "RANK" and actuals:
                rk_nid = actuals[0][1]
                rk_node = builder.source_node(rk_nid)
                rk_tag = str(rk_node.node_id.structural_path[1]) if len(rk_node.node_id.structural_path) > 1 else ""
                rk_name = source_scalar_str(rk_node, "name").strip().lower() if rk_tag == "Identifier" else ""
                is_assumed_rank_arg = rk_tag == "Identifier" and rk_name in dynamic_rank_locals
                if (
                    not is_assumed_rank_arg
                    and rk_tag == "Identifier"
                    and not (local_types is not None and rk_name in local_types)
                ):
                    rk_ref_id = builder.ref_id_for_node(rk_nid)
                    rk_bref = resolved_refs.get(rk_ref_id) if rk_ref_id is not None else None
                    if rk_bref is not None:
                        for tc in rk_bref.targets.cases:
                            if arena.satisfiable(arena.and_(guard, tc.guard)) is not Proof.NO:
                                for bd in builder.bound_declarations(tc.value):
                                    for sc in bd.shape.cases:
                                        if (
                                            isinstance(sc.value, ShapeSpec)
                                            and arena.satisfiable(arena.and_(guard, tc.guard, sc.guard)) is not Proof.NO
                                            and any(
                                                fc.value is ShapeForm.ASSUMED_RANK
                                                and arena.satisfiable(arena.and_(guard, tc.guard, sc.guard, fc.guard)) is not Proof.NO
                                                for fc in sc.value.form.cases
                                            )
                                        ):
                                            is_assumed_rank_arg = True
                                            break
                if not is_assumed_rank_arg:
                    const_val = arg_map_r[rk_nid]
            elif (res_rank == 0 and fn_name != "PRESENT"
                  and fn_name != "REDUCE"
                  and fn_name not in _NON_FOLDED_ARRAY_INTRINSICS
                  and not _subtree_has_call(node_id, "C_SIZEOF")
                  and not (fn_name == "LEN" and any(
                      isinstance(
                          t.character_length,
                          (AssumedCharacterLength, DeferredCharacterLength, SpecificationCharacterLength),
                      )
                      for _kw, _id, t, _rank in arg_facts))):
                const_cases = evaluator.eval_const_under_guard(node_id, scope_id, guard)
                const_val = unique_const_if_covered(arena, guard, const_cases)
                if (
                    isinstance(res_t, IntrinsicTypeExpr)
                    and res_t.category is IntrinsicCategory.CHARACTER
                    and isinstance(const_val, str)
                    and not isinstance(res_t.character_length, ExplicitCharacterLength)
                ):
                    res_t = make_intrinsic_type(
                        IntrinsicCategory.CHARACTER,
                        res_t.kind.expression.value if isinstance(res_t.kind, ExplicitKind) and isinstance(res_t.kind.expression, IntegerLiteral) else None,
                        len(const_val),
                    )
            guarded_result: GuardedValue[TypeExpr] | None = None
            if actuals_override is not None or any(
                    (fact := builder.solved_expr(aid)) is not None and fact.guarded_type is not None
                    for _keyword, aid in actuals):
                result_cases: tuple[GuardedCase[TypeExpr], ...] = (
                    tuple(GuardedCase(case_guard, typ, provenance) for case_guard, typ, provenance in tcases)
                    if tcases
                    else (GuardedCase(guard, res_t, (node.origin,)),)
                )
                guarded_result = make_guarded_value(arena, guard, result_cases, input_ids=(node_id,))
                if (arena.satisfiable(guarded_result.missing) is not Proof.NO
                        or arena.satisfiable(guarded_result.conflict) is not Proof.NO):
                    _emit_conf(CellKey(node_id, "R5", "guarded_intrinsic_type"), "E_UNBOUND",
                               f"conditional result type for '{fn_name}' is incomplete", node_id=node_id)
                    return None
            builder.set_solved_expr(SolvedExprFact(node_id, guard, res_t, const_val, rank=res_rank,
                                                   guarded_type=guarded_result))
            return res_t, res_rank  # type: ignore[return-value]

        def _resolve_proc_in_dt_scope(
            scope_id: ScopeID,
            dt_rec: CollectedDerivedTypeRecord,
            proc_name: str,
        ) -> tuple[CollectedUnitRecord | None, CollectedInterfaceProcedure | None]:
            u = builder.resolve_contained_or_external_procedure(dt_rec.scope_id, proc_name)
            if u is None:
                u = builder.resolve_contained_or_external_procedure(scope_id, proc_name)
            ip = builder.find_interface_proc(dt_rec.scope_id, proc_name) if u is None else None
            if u is None and ip is None:
                ip = builder.find_interface_proc(scope_id, proc_name)
            return u, ip

        def _unit_result_type_rank(
            guard: GuardID,
            u: CollectedUnitRecord | None,
            ip: CollectedInterfaceProcedure | None,
            specific_name: str = "",
        ) -> tuple[TypeExpr | None, int]:
            if u is not None:
                ent_r = (
                    next((e for e in u.entries if e.name == specific_name.lower()), None)
                    if specific_name
                    else None
                )
                rkey = (ent_r.result_name or ent_r.name) if ent_r is not None else (u.result_name or u.name)
                rarms = decls_by_key.get((u.unit_scope, rkey), ()) or decls_by_key.get((u.unit_scope, u.name), ())
                if rarms:
                    rt_gv = entity_type_gvs.get(rarms[0].entity_id)
                    r_t = (
                        next(
                            (c.value for c in rt_gv.cases if arena.satisfiable(arena.and_(guard, c.guard)) is not Proof.NO),
                            None,
                        )
                        if rt_gv is not None
                        else None
                    )
                    r_r = _entity_rank_under_guard(rarms[0].entity_id, guard)
                    return r_t, r_r
                if u.prefix_return_type:
                    p_spec = u.prefix_return_type.strip().upper()
                    if u.prefix_return_kind > 0 and "(" not in p_spec:
                        p_spec = f"{p_spec}({u.prefix_return_kind})"
                    elif u.prefix_return_kind_name and "(" not in p_spec:
                        p_spec = f"{p_spec}({u.prefix_return_kind_name})"
                    return interface_type_str_to_expr(
                        p_spec, u.prefix_return_len, builder=builder, scope_id=u.unit_scope, guard=guard
                    ), 0
            if ip is not None and ip.return_type:
                return interface_type_str_to_expr(
                    ip.return_type, builder=builder, scope_id=ip.scope_id, guard=guard
                ), 0
            return None, 0

        def _passed_dummy_index(
            binding: CollectedTypeBindingRecord,
            u: CollectedUnitRecord | None,
            ip: CollectedInterfaceProcedure | None = None,
        ) -> int | None:
            if binding.nopass:
                return None
            if binding.pass_arg:
                dnames = u.dummy_names if u is not None else (ip.param_names if ip is not None else ())
                for idx_d, dname in enumerate(dnames):
                    if dname == binding.pass_arg:
                        return idx_d
            return 0

        def _is_proc_designator_actual(
            aid: NodeID,
            scope_id: ScopeID,
            guard: GuardID,
            ltypes: dict[str, tuple[IntrinsicTypeExpr, int]] | None = None,
        ) -> bool:
            if not builder.has_source_node(aid):
                return False
            asn = builder.source_node(aid)
            atag = str(asn.node_id.structural_path[1]) if len(asn.node_id.structural_path) > 1 else ""
            if atag != "Identifier":
                return False
            aname = (source_scalar_str(asn, "name") or source_scalar_str(asn, "base_name")).strip().lower()
            if not aname or (ltypes is not None and aname in ltypes):
                return False
            ref_a = builder.ref_id_for_node(aid)
            bref_a = resolved_refs.get(ref_a) if ref_a is not None else None
            if bref_a is not None:
                for tc in bref_a.targets.cases:
                    if arena.satisfiable(arena.and_(guard, tc.guard)) is Proof.NO:
                        continue
                    if tc.value.kind is EntityKind.PROCEDURE or tc.value in proc_units_by_eid:
                        return True
                    if any(a.is_procedure or a.is_external for a in arms_by_entity.get(tc.value, ())):
                        return True
            if (scope_id, aname) in proc_units_by_parent_name:
                return True
            if (
                builder.find_interface_proc(scope_id, aname) is not None
                or builder.resolve_procedure_unit(scope_id, aname) is not None
            ):
                return True
            return any(a.is_procedure or a.is_external for a in decls_by_key.get((scope_id, aname), ()))

        def _types_match_dummy(
            guard: GuardID,
            actual_t: Any,
            actual_r: int,
            dummy_t: TypeExpr | None,
            dummy_r: int,
            dum_is_proc: bool = False,
            actual_file_id: FileID | None = None,
            dummy_file_id: FileID | None = None,
            *,
            allow_elemental: bool = False,
        ) -> bool:
            if isinstance(actual_t, ProcedureActualType):
                return dum_is_proc
            if dum_is_proc:
                return False
            if dummy_t is None:
                return False
            if actual_r != dummy_r and not (allow_elemental and dummy_r == 0 and actual_r > 0):
                return False
            if isinstance(dummy_t, UnlimitedPolymorphicTypeExpr):
                return True
            if isinstance(dummy_t, DerivedTypeExpr) and isinstance(actual_t, DerivedTypeExpr):
                if dummy_t.type_id == actual_t.type_id:
                    return True
                if dummy_t.polymorphic:
                    return any(
                        anc_dt.type_id == dummy_t.type_id
                        for _ag, anc_dt in builder.derived_type_ancestors(actual_t.type_id, guard)
                    )
                return False
            if isinstance(dummy_t, IntrinsicTypeExpr) and isinstance(actual_t, IntrinsicTypeExpr):
                if dummy_t.category is not actual_t.category:
                    return False
                if actual_file_id is not None and dummy_file_id is not None:
                    a_fo = builder.file_compile_options(actual_file_id)
                    d_fo = builder.file_compile_options(dummy_file_id)
                    return effective_width(actual_t, a_fo.int_width, a_fo.real_width) == effective_width(
                        dummy_t, d_fo.int_width, d_fo.real_width
                    )
                return True
            return False

        def _resolve_tbp_target(
            scope_id: ScopeID,
            guard: GuardID,
            dt_rec: CollectedDerivedTypeRecord,
            binding: CollectedTypeBindingRecord,
            arg_facts: Sequence[tuple[str | None, Any, int]],
            *,
            receiver_type_id: TypeID | None = None,
            expected_pass_idx: int | None = None,
            arg_nodes: Sequence[NodeID | None] | None = None,
        ) -> tuple[CollectedTypeBindingRecord, CollectedDerivedTypeRecord, CollectedUnitRecord | None, CollectedInterfaceProcedure | None] | None:
            lookup_tid = receiver_type_id or dt_rec.type_id
            if binding.generics:
                def _guard_default_true(gid: GuardID) -> bool:
                    ek = gid.expression_key
                    if ek[0] == "bool":
                        return bool(ek[1])
                    if ek[0] == "atom":
                        return False
                    if ek[0] == "not":
                        return isinstance(ek[1], tuple) and not _guard_default_true(GuardID(ek[1]))
                    if ek[0] == "and":
                        return all(isinstance(x, tuple) and _guard_default_true(GuardID(x)) for x in ek[1:])
                    if ek[0] == "or":
                        return any(isinstance(x, tuple) and _guard_default_true(GuardID(x)) for x in ek[1:])
                    return True

                best_tbp: tuple[
                    tuple[int, int, int],
                    tuple[CollectedTypeBindingRecord, CollectedDerivedTypeRecord, CollectedUnitRecord | None, CollectedInterfaceProcedure | None],
                ] | None = None
                for spec_name in binding.generics:
                    spec_res = builder.resolve_type_binding(lookup_tid, spec_name, guard)
                    if spec_res is None:
                        continue
                    spec_b, spec_dt = spec_res
                    spec_guard = arena.and_(guard, spec_b.guard)
                    if arena.satisfiable(spec_guard) is Proof.NO:
                        continue
                    spec_lookup_name = (
                        spec_b.iface
                        if spec_b.deferred and spec_b.iface
                        else (spec_b.target or spec_b.name)
                    )
                    u, ip = _resolve_proc_in_dt_scope(scope_id, spec_dt, spec_lookup_name)
                    if u is None and ip is None:
                        continue
                    pidx = _passed_dummy_index(spec_b, u, ip)
                    if expected_pass_idx is not None and (spec_b.nopass or pidx != expected_pass_idx):
                        continue
                    all_dummies = u.dummy_names if u is not None else ip.param_names  # type: ignore[union-attr]
                    spec_is_elem = u.is_elemental if u is not None else ip.is_elemental  # type: ignore[union-attr]
                    non_passed_dummies = [
                        dn for di, dn in enumerate(all_dummies) if pidx is None or di != pidx
                    ]
                    if len(non_passed_dummies) < len(arg_facts):
                        continue
                    bound_slots: dict[int, tuple[Any, int]] = {}
                    bound_gvs: dict[int, Any] = {}
                    pos_idx = 0
                    saw_kw = False
                    match_ok = True
                    for arg_i, (kw, at, ar) in enumerate(arg_facts):
                        arg_nid_i = arg_nodes[arg_i] if arg_nodes is not None and arg_i < len(arg_nodes) else None
                        arg_se_i = builder.solved_expr(arg_nid_i) if arg_nid_i is not None else None
                        arg_gv_i = arg_se_i.guarded_type if arg_se_i is not None else None
                        if arg_gv_i is None and arg_nid_i is not None and not isinstance(at, ProcedureActualType):
                            arg_ref_i = builder.ref_id_for_node(arg_nid_i)
                            arg_bref_i = resolved_refs.get(arg_ref_i) if arg_ref_i is not None else None
                            if arg_bref_i is not None and any(
                                not isinstance(tc.value, NoTypeExpr) for tc in arg_bref_i.value_type.cases
                            ):
                                arg_gv_i = arg_bref_i.value_type
                        if kw is None:
                            if saw_kw or pos_idx >= len(non_passed_dummies):
                                match_ok = False
                                break
                            bound_slots[pos_idx] = (at, ar)
                            if arg_gv_i is not None:
                                bound_gvs[pos_idx] = arg_gv_i
                            pos_idx += 1
                        else:
                            saw_kw = True
                            klow = kw.lower()
                            try:
                                k_i = non_passed_dummies.index(klow)
                            except ValueError:
                                match_ok = False
                                break
                            if k_i in bound_slots:
                                match_ok = False
                                break
                            bound_slots[k_i] = (at, ar)
                            if arg_gv_i is not None:
                                bound_gvs[k_i] = arg_gv_i
                    if not match_ok:
                        continue
                    ok = True
                    spec_full_cov = True
                    spec_default_cov = _guard_default_true(spec_guard)
                    for s_i, dn in enumerate(non_passed_dummies):
                        if u is not None:
                            darms = decls_by_key.get((u.unit_scope, dn), ())
                            if not darms:
                                ok = False
                                break
                            if s_i not in bound_slots:
                                if not any(a.is_optional for a in darms):
                                    ok = False
                                    break
                                continue
                            at, ar = bound_slots[s_i]
                            dt_gv = entity_type_gvs.get(darms[0].entity_id)
                            dt_candidates: list[tuple[GuardID, Any]] = (
                                [
                                    (c.guard, c.value)
                                    for c in dt_gv.cases
                                    if arena.satisfiable(arena.and_(spec_guard, c.guard)) is not Proof.NO
                                ]
                                if dt_gv is not None
                                else []
                            )
                            dum_is_proc = (
                                darms[0].entity_id.kind is EntityKind.PROCEDURE
                                or any(a.is_procedure or a.is_external for a in darms)
                            )
                            dr = _entity_rank_under_guard(darms[0].entity_id, guard)
                            dummy_fid = darms[0].entity_id.scope.file_id
                        else:
                            assert ip is not None
                            if s_i not in bound_slots:
                                if "OPTIONAL" not in ip.param_attrs.get(dn, ()):
                                    ok = False
                                    break
                                continue
                            at, ar = bound_slots[s_i]
                            dt_v = interface_type_str_to_expr(
                                ip.param_types.get(dn, ""),
                                ip.param_lengths.get(dn, 0),
                                builder=builder,
                                scope_id=ip.scope_id,
                                guard=guard,
                            )
                            dt_candidates = [(spec_guard, dt_v)] if dt_v is not None else []
                            dum_is_proc = (
                                "EXTERNAL" in ip.param_attrs.get(dn, ())
                                or any(pa.upper().startswith("PROCEDURE") for pa in ip.param_attrs.get(dn, ()))
                            )
                            dr = ip.param_ranks.get(dn, 0)
                            dummy_fid = ip.scope_id.file_id
                        at_gv_s = bound_gvs.get(s_i)
                        at_candidates: list[tuple[GuardID, Any]] = (
                            [
                                (c.guard, c.value)
                                for c in at_gv_s.cases
                                if not isinstance(c.value, NoTypeExpr)
                                and arena.satisfiable(arena.and_(spec_guard, c.guard)) is not Proof.NO
                            ]
                            if at_gv_s is not None and at_gv_s.cases
                            else [(spec_guard, at)]
                        )
                        if not at_candidates:
                            at_candidates = [(spec_guard, at)]
                        matched_guards = [
                            arena.and_(spec_guard, at_g, dt_g)
                            for at_g, at_v in at_candidates
                            for dt_g, dt_v in (dt_candidates or ((spec_guard, None),))
                            if arena.satisfiable(arena.and_(spec_guard, at_g, dt_g)) is not Proof.NO
                            and _types_match_dummy(
                                arena.and_(spec_guard, at_g, dt_g),
                                at_v,
                                ar,
                                dt_v,
                                dr,
                                dum_is_proc,
                                actual_file_id=scope_id.file_id,
                                dummy_file_id=dummy_fid,
                                allow_elemental=spec_is_elem,
                            )
                        ]
                        if (not dt_candidates and not dum_is_proc) or not matched_guards:
                            ok = False
                            break
                        if arena.satisfiable(arena.and_(spec_guard, arena.not_(arena.or_(*matched_guards)))) is not Proof.NO:
                            spec_full_cov = False
                        if not any(_guard_default_true(mg) for mg in matched_guards):
                            spec_default_cov = False
                    if ok:
                        score = (
                            0 if not spec_is_elem else 1,
                            0 if spec_default_cov else 1,
                            0 if spec_full_cov else 1,
                        )
                        if score == (0, 0, 0):
                            return spec_b, spec_dt, u, ip
                        if best_tbp is None or score < best_tbp[0]:
                            best_tbp = (score, (spec_b, spec_dt, u, ip))
                return best_tbp[1] if best_tbp is not None else None
            proc_lookup_name = (
                binding.iface
                if binding.deferred and binding.iface
                else (binding.target or binding.name)
            )
            u, ip = _resolve_proc_in_dt_scope(scope_id, dt_rec, proc_lookup_name)
            return binding, dt_rec, u, ip

        def _resolve_defined_op_or_assign(
            scope_id: ScopeID,
            guard: GuardID,
            gen_name: str,
            operands: list[tuple[NodeID, TypeExpr, int]],
        ) -> tuple[CollectedUnitRecord | None, CollectedInterfaceProcedure | None, CollectedTypeBindingRecord | None, CollectedDerivedTypeRecord | None, int | None, str] | None:
            gen_facts = [(None, ot, orank) for _nid, ot, orank in operands]
            gm = builder.resolve_generic_specific(
                scope_id, gen_name, gen_facts, gen_name == "assignment(=)", guard,
                entity_type_gvs=entity_type_gvs, entity_shapes=evaluator.entity_shapes,
            )
            if gm is not None:
                return gm[1], gm[2], None, None, None, gm[0]
            for idx_op, (_nid, ot, _orank) in enumerate(operands):
                if isinstance(ot, DerivedTypeExpr):
                    tb = builder.resolve_type_binding(ot.type_id, gen_name, guard)
                    if tb is not None:
                        tb_b, tb_dt = tb
                        other_facts = [
                            (None, ot2, or2) for j, (_n2, ot2, or2) in enumerate(operands) if j != idx_op
                        ]
                        res_tb = _resolve_tbp_target(
                            scope_id, guard, tb_dt, tb_b, other_facts,
                            receiver_type_id=ot.type_id,
                            expected_pass_idx=idx_op,
                        )
                        if res_tb is not None:
                            sp_b, sp_dt, u, ip = res_tb
                            return u, ip, sp_b, sp_dt, idx_op, ""
            return None

        def solve_expr_fact(
            node_id: NodeID,
            scope_id: ScopeID,
            local_types: dict[str, tuple[IntrinsicTypeExpr, int]] | None = None,
        ) -> tuple[IntrinsicTypeExpr, int] | None:
            node = builder.source_node(node_id)
            guard = builder.node_guard(node_id)
            st = node.node_id.structural_path
            tag = str(st[1]) if len(st) > 1 else ""
            if tag == "Identifier":
                raw = (source_scalar_str(node, "name") or source_scalar_str(node, "base_name")).strip().lower()
                if local_types is not None and raw in local_types:
                    lt_info = local_types[raw]
                    ref_id = builder.ref_id_for_node(node_id)
                    dummy = stmt_func_dummy_by_scope_name.get((ref_id.owner, raw)) if ref_id is not None else None
                    dummy_types = entity_type_gvs.get(dummy) if dummy is not None else None
                    guarded_type: GuardedValue[TypeExpr] | None = None
                    if dummy is not None and dummy_types is not None:
                        guarded_type = make_guarded_value(arena, guard, tuple(
                            GuardedCase(arena.and_(guard, case.guard), case.value, case.provenance)
                            for case in dummy_types.cases
                            if arena.satisfiable(arena.and_(guard, case.guard)) is not Proof.NO),
                            input_ids=(node_id, dummy))
                    if guarded_type is None:
                        guarded_type = make_guarded_value(
                            arena, guard, (GuardedCase(guard, lt_info[0], (node.origin,)),),
                            input_ids=(node_id,),
                        )
                    guarded_rank_lt = make_guarded_value(
                        arena, guard, (GuardedCase(guard, lt_info[1], (node.origin,)),),
                        input_ids=(node_id,),
                    )
                    builder.set_solved_expr(SolvedExprFact(node_id, guard, lt_info[0], rank=lt_info[1],
                                                           guarded_type=guarded_type,
                                                           guarded_rank=guarded_rank_lt))
                    return lt_info
            existing_fact = builder.solved_expr(node_id)
            if existing_fact is not None and existing_fact.type_expr is not None:
                return existing_fact.type_expr, existing_fact.rank  # type: ignore[return-value]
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
                nk_cases_for_lit: list[tuple[GuardID, int, tuple[OriginID, ...]]] = []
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
                        nk_cases_for_lit = list(nk_cases)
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
                    cf0 = solve_expr_fact(comp_nodes[0], scope_id, local_types)
                    cf1 = solve_expr_fact(comp_nodes[1], scope_id, local_types)
                    if cf0 is None or cf1 is None:
                        return None
                    ccases = evaluator.eval_const_under_guard(node_id, scope_id, guard)
                    cval = unique_const_if_covered(arena, guard, ccases)
                    if "io_list" in node_id.structural_path and cval is None:
                        builder.set_solved_expr(SolvedExprFact(node_id, guard, cf0[0], None, rank=0))
                        return cf0[0], 0
                    ct0, ct1 = cf0[0], cf1[0]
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
                            expr_fopts = builder.file_compile_options(scope_id.file_id)
                            w0 = effective_width(ct0, expr_fopts.int_width, expr_fopts.real_width) if ct0.category is IntrinsicCategory.REAL else expr_fopts.real_width
                            w1 = effective_width(ct1, expr_fopts.int_width, expr_fopts.real_width) if ct1.category is IntrinsicCategory.REAL else expr_fopts.real_width
                            both_def = (
                                (ct0.category is IntrinsicCategory.INTEGER or isinstance(ct0.kind, DefaultKind))
                                and (ct1.category is IntrinsicCategory.INTEGER or isinstance(ct1.kind, DefaultKind))
                            )
                            kw = None if both_def else max(w0, w1)
                    texpr = make_intrinsic_type(IntrinsicCategory.COMPLEX, kw)
                    builder.set_solved_expr(SolvedExprFact(node_id, guard, texpr, cval, rank=0))
                    return texpr, 0

                val, _lt = eval_literal_value(node)
                clen_lit: int | None = len(val.encode("utf-8", errors="surrogateescape")) if lit_type in ("CHARACTER", "STRING", "HOLLERITH") and isinstance(val, str) else None
                if lit_type == "LOGICAL":
                    texpr = make_intrinsic_type(IntrinsicCategory.LOGICAL, kw)
                elif lit_type in ("DOUBLE", "DOUBLE PRECISION"):
                    texpr = make_intrinsic_type(IntrinsicCategory.REAL, kw or KIND_DOUBLE)
                elif lit_type == "REAL":
                    texpr = make_intrinsic_type(IntrinsicCategory.REAL, kw)
                elif lit_type in ("CHARACTER", "STRING", "HOLLERITH"):
                    texpr = make_intrinsic_type(IntrinsicCategory.CHARACTER, kw, clen_lit)
                else:
                    texpr = make_intrinsic_type(IntrinsicCategory.INTEGER, kw)
                lit_guarded_t = None
                if len(nk_cases_for_lit) > 1:
                    lit_guarded_t = make_guarded_value(
                        arena,
                        guard,
                        tuple(
                            GuardedCase(
                                kg,
                                make_intrinsic_type(texpr.category, kv, clen_lit),
                                kp,
                            )
                            for kg, kv, kp in nk_cases_for_lit
                        ),
                        input_ids=(node_id,),
                    )
                builder.set_solved_expr(
                    SolvedExprFact(node_id, guard, texpr, val, rank=0, guarded_type=lit_guarded_t)
                )
                return texpr, 0
            if tag == "ArrayConstructor":
                ts = source_single_field(node, "type_spec")
                ts_type: TypeExpr | None = None
                ts_cases_ac: list[tuple[GuardID, TypeExpr]] = []
                if isinstance(ts, SourceChild):
                    ts_cases = evaluator.resolve_type_spec_under_guard(ts.node_id, scope_id, guard)
                    if ts_cases:
                        ts_type = ts_cases[0][1]
                        ts_cases_ac = [(arena.and_(guard, tg), tv) for tg, tv, _ in ts_cases if arena.satisfiable(arena.and_(guard, tg)) is not Proof.NO]
                    elif builder.has_source_node(ts.node_id):
                        ts_node = builder.source_node(ts.node_id)
                        dname = source_scalar_str(ts_node, "derived_name").strip().lower()
                        if not dname:
                            vt = source_scalar_str(ts_node, "var_type").strip()
                            if vt.upper().startswith("TYPE(") and vt.endswith(")"):
                                dname = vt[5:-1].strip().lower()
                        if dname:
                            dt_res = builder.resolve_derived_type_in_scope(scope_id, dname, guard)
                            if dt_res is not None:
                                ts_type = DerivedTypeExpr(type_id=dt_res.type_id, polymorphic=False, parameters=())
                elem_types: list[TypeExpr] = []
                elem_type_case_lists: list[list[tuple[GuardID, TypeExpr]]] = []
                for val_item in source_field(node, "values"):
                    if isinstance(val_item, SourceChild):
                        vf = solve_expr_fact(val_item.node_id, scope_id, local_types)
                        if vf is None:
                            return None
                        elem_types.append(vf[0])
                        v_se = builder.solved_expr(val_item.node_id)
                        if v_se is not None and v_se.guarded_type is not None and len(v_se.guarded_type.cases) > 1:
                            elem_type_case_lists.append(
                                [(arena.and_(guard, vc.guard), vc.value) for vc in v_se.guarded_type.cases if arena.satisfiable(arena.and_(guard, vc.guard)) is not Proof.NO]
                            )
                        else:
                            elem_type_case_lists.append([(guard, vf[0])])
                res_ac_t = ts_type
                ac_fopts = builder.file_compile_options(scope_id.file_id)
                if res_ac_t is None and elem_types:
                    cur_t = elem_types[0]
                    for nt in elem_types[1:]:
                        if (
                            isinstance(cur_t, IntrinsicTypeExpr)
                            and isinstance(nt, IntrinsicTypeExpr)
                            and is_numeric(cur_t.category)
                            and is_numeric(nt.category)
                        ):
                            pt = promote_numeric(cur_t, nt, ac_fopts.int_width, ac_fopts.real_width)
                            if pt is not None:
                                cur_t = pt
                    res_ac_t = cur_t
                if res_ac_t is None:
                    return None
                ac_guarded_t = None
                if len(ts_cases_ac) > 1:
                    ac_gc = [GuardedCase(tg, tv, (node.origin,)) for tg, tv in ts_cases_ac]
                    rem_ac = arena.and_(guard, arena.not_(arena.or_(*(c.guard for c in ac_gc))))
                    if arena.satisfiable(rem_ac) is not Proof.NO:
                        ac_gc.append(GuardedCase(rem_ac, res_ac_t, (node.origin,)))
                    ac_guarded_t = make_guarded_value(arena, guard, tuple(ac_gc), input_ids=(node_id,))
                elif ts_type is None and any(len(cl) > 1 for cl in elem_type_case_lists):
                    cur_cases = elem_type_case_lists[0]
                    for next_cases in elem_type_case_lists[1:]:
                        if len(next_cases) == 1 and next_cases[0][0] == guard:
                            nt0 = next_cases[0][1]
                            new_cases: list[tuple[GuardID, TypeExpr]] = []
                            for cg, ct in cur_cases:
                                if isinstance(ct, IntrinsicTypeExpr) and isinstance(nt0, IntrinsicTypeExpr) and is_numeric(ct.category) and is_numeric(nt0.category):
                                    pt = promote_numeric(ct, nt0, ac_fopts.int_width, ac_fopts.real_width)
                                    new_cases.append((cg, pt if pt is not None else ct))
                                else:
                                    new_cases.append((cg, ct))
                            cur_cases = new_cases
                        else:
                            new_cases_ac: list[tuple[GuardID, TypeExpr]] = []
                            for ac_cg1, ac_ct1 in cur_cases:
                                for ac_cg2, ac_ct2 in next_cases:
                                    ig = arena.and_(ac_cg1, ac_cg2)
                                    if arena.satisfiable(ig) is Proof.NO:
                                        continue
                                    if isinstance(ac_ct1, IntrinsicTypeExpr) and isinstance(ac_ct2, IntrinsicTypeExpr) and is_numeric(ac_ct1.category) and is_numeric(ac_ct2.category):
                                        pt = promote_numeric(ac_ct1, ac_ct2, ac_fopts.int_width, ac_fopts.real_width)
                                        new_cases_ac.append((ig, pt if pt is not None else ac_ct1))
                                    else:
                                        new_cases_ac.append((ig, ac_ct1))
                            cur_cases = new_cases_ac
                    if len(cur_cases) > 1:
                        ac_gc = [GuardedCase(cg, ct, (node.origin,)) for cg, ct in cur_cases]
                        rem_ac = arena.and_(guard, arena.not_(arena.or_(*(c.guard for c in ac_gc))))
                        if arena.satisfiable(rem_ac) is not Proof.NO:
                            ac_gc.append(GuardedCase(rem_ac, res_ac_t, (node.origin,)))
                        ac_guarded_t = make_guarded_value(arena, guard, tuple(ac_gc), input_ids=(node_id,))
                builder.set_solved_expr(SolvedExprFact(node_id, guard, res_ac_t, None, rank=1, guarded_type=ac_guarded_t))
                return res_ac_t, 1  # type: ignore[return-value]
            if tag == "ImpliedDo":
                ido_all = source_implied_do_all_parts(node)
                if ido_all is None:
                    return None
                var_name, body_ids, start_id, end_id, step_id = ido_all
                for b_id in (start_id, end_id, step_id):
                    if b_id is not None:
                        bf = solve_expr_fact(b_id, scope_id, local_types)
                        if bf is None:
                            return None
                        if bf[0].category is not IntrinsicCategory.INTEGER or bf[1] != 0:
                            _emit_conf(
                                CellKey(b_id, "R3", "implied_do_bound"),
                                "E_TYPE",
                                "implied-DO start/end/step must be scalar INTEGER",
                                node_id=b_id,
                            )
                            return None
                ref_id = builder.ref_id_for_node(node_id)
                nxt_locals: dict[str, tuple[IntrinsicTypeExpr, int]] | None
                if ref_id is None:
                    nxt_locals = dict(local_types) if local_types else {}
                    ido_var_type = make_intrinsic_type(IntrinsicCategory.INTEGER, None)
                    for rcase in builder.resolve_name_in_scope(scope_id, var_name.lower(), guard).cases:
                        tv_gv = entity_type_gvs.get(rcase.entity_id)
                        if tv_gv is None:
                            continue
                        for tc in tv_gv.cases:
                            if (
                                isinstance(tc.value, IntrinsicTypeExpr)
                                and tc.value.category is IntrinsicCategory.INTEGER
                                and arena.satisfiable(arena.and_(guard, rcase.guard, tc.guard)) is not Proof.NO
                            ):
                                ido_var_type = tc.value
                                break
                    nxt_locals[var_name.lower()] = (ido_var_type, 0)
                else:
                    nxt_locals = local_types
                body_fs: list[tuple[IntrinsicTypeExpr, int]] = []
                for body_id in body_ids:
                    bf_item = solve_expr_fact(body_id, scope_id, nxt_locals)
                    if bf_item is None:
                        return None
                    body_fs.append(bf_item)
                res_ido_t = body_fs[0][0]
                for bt_item, _br_item in body_fs[1:]:
                    if (
                        isinstance(res_ido_t, IntrinsicTypeExpr)
                        and isinstance(bt_item, IntrinsicTypeExpr)
                        and is_numeric(res_ido_t.category)
                        and is_numeric(bt_item.category)
                    ):
                        ido_fopts = builder.file_compile_options(scope_id.file_id)
                        pt_ido = promote_numeric(res_ido_t, bt_item, ido_fopts.int_width, ido_fopts.real_width)
                        if pt_ido is not None:
                            res_ido_t = pt_ido
                res_ido_r = 1 if (len(body_fs) > 1 or body_fs[0][1] == 0) else body_fs[0][1]
                builder.set_solved_expr(SolvedExprFact(node_id, guard, res_ido_t, None, rank=res_ido_r))
                return res_ido_t, res_ido_r
            if tag == "UnaryOp":
                op = source_scalar_str(node, "op").strip().upper()
                op_child = source_single_field(node, "operand")
                if not isinstance(op_child, SourceChild):
                    return None
                inner_f = solve_expr_fact(op_child.node_id, scope_id, local_types)
                if inner_f is None:
                    return None
                inner, inner_r = inner_f
                op_gen = operator_interface_name(op)
                if not isinstance(inner, IntrinsicTypeExpr) or (op not in (".NOT.", "+", "-")):
                    ov = _resolve_defined_op_or_assign(scope_id, guard, op_gen, [(op_child.node_id, inner, inner_r)])
                    if ov is not None:
                        u, ip, sp_b, sp_dt, pobj_idx, sp_name = ov
                        res_ot, res_or = _unit_result_type_rank(guard, u, ip, specific_name=sp_name)
                        if res_ot is not None:
                            if ((u is not None and u.is_elemental) or (ip is not None and ip.is_elemental)) and inner_r > 0:
                                res_or = inner_r
                            builder.set_call_override(
                                ResolvedCallOverride(
                                    node_id=node_id,
                                    target_unit=u,
                                    iface_proc=ip,
                                    passed_obj_node=op_child.node_id if sp_b is not None else None,
                                    passed_obj_type=inner if sp_b is not None else None,
                                    binding=sp_b,
                                    owner_type=sp_dt,
                                    arg_nodes=() if sp_b is not None else (op_child.node_id,),
                                    is_dynamic=bool(sp_b and (sp_b.deferred or (isinstance(inner, DerivedTypeExpr) and inner.polymorphic))),
                                    specific_name=sp_name,
                                )
                            )
                            guarded_u_t = make_guarded_value(
                                arena, guard, (GuardedCase(guard, res_ot, (node.origin,)),), input_ids=(node_id,)
                            )
                            guarded_u_r = make_guarded_value(
                                arena, guard, (GuardedCase(guard, res_or, (node.origin,)),), input_ids=(node_id,)
                            )
                            builder.set_solved_expr(
                                SolvedExprFact(
                                    node_id, guard, res_ot, None, rank=res_or,
                                    guarded_type=guarded_u_t, guarded_rank=guarded_u_r,
                                )
                            )
                            return res_ot, res_or  # type: ignore[return-value]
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
                u_val: CONST_VALUE | None = None
                if inner_r == 0:
                    u_cases = evaluator.eval_const_under_guard(node_id, scope_id, guard)
                    u_val = unique_const_if_covered(arena, guard, u_cases)
                operand_fact = builder.solved_expr(op_child.node_id)
                guarded_type = operand_fact.guarded_type if operand_fact is not None else None
                guarded_rank = operand_fact.guarded_rank if operand_fact is not None else None
                if guarded_type is not None:
                    for type_case in guarded_type.cases:
                        typ = type_case.value
                        invalid = (not isinstance(typ, IntrinsicTypeExpr)
                                   or (op == ".NOT." and typ.category is not IntrinsicCategory.LOGICAL)
                                   or (op in ("+", "-") and not is_numeric(typ.category)))
                        if invalid and arena.satisfiable(arena.and_(guard, type_case.guard)) is not Proof.NO:
                            _emit_conf(CellKey(node_id, "R2", "unary_guard_type"), "E_TYPE",
                                       f"incompatible operand type for unary '{op}'", node_id=node_id,
                                       guard=type_case.guard)
                            return None
                builder.set_solved_expr(SolvedExprFact(node_id, guard, inner, u_val, rank=inner_r,
                                                       guarded_type=guarded_type, guarded_rank=guarded_rank))
                return inner, inner_r
            if tag == "BinaryOp":
                op = source_scalar_str(node, "op").strip().upper()
                lc = source_single_field(node, "left")
                rc = source_single_field(node, "right")
                if not (isinstance(lc, SourceChild) and isinstance(rc, SourceChild)):
                    return None
                lf = solve_expr_fact(lc.node_id, scope_id, local_types)
                rf = solve_expr_fact(rc.node_id, scope_id, local_types)
                if lf is None or rf is None:
                    return None
                lt, lr = lf
                rt, rr = rf
                op_gen = operator_interface_name(op)
                _non_conform_ranks = lr > 0 and rr > 0 and lr != rr
                _char_kind_mismatch = (
                    op == "//"
                    and isinstance(lt, IntrinsicTypeExpr)
                    and lt.category is IntrinsicCategory.CHARACTER
                    and isinstance(rt, IntrinsicTypeExpr)
                    and rt.category is IntrinsicCategory.CHARACTER
                    and (
                        (lt.kind.expression.value if isinstance(lt.kind, ExplicitKind) and isinstance(lt.kind.expression, IntegerLiteral) else 1)
                        != (rt.kind.expression.value if isinstance(rt.kind, ExplicitKind) and isinstance(rt.kind.expression, IntegerLiteral) else 1)
                    )
                )
                if (
                    not isinstance(lt, IntrinsicTypeExpr)
                    or not isinstance(rt, IntrinsicTypeExpr)
                    or op_gen.startswith("operator(.")
                    or ((_non_conform_ranks or _char_kind_mismatch) and bool(builder.visible_generics_in_scope(scope_id, op_gen)))
                ):
                    ov_g = _resolve_defined_op_or_assign(
                        scope_id, guard, op_gen, [(lc.node_id, lt, lr), (rc.node_id, rt, rr)]
                    )
                    if ov_g is not None:
                        u, ip, sp_b, sp_dt, pobj_idx, sp_name = ov_g
                        res_ot, res_or = _unit_result_type_rank(guard, u, ip, specific_name=sp_name)
                        if res_ot is not None:
                            if ((u is not None and u.is_elemental) or (ip is not None and ip.is_elemental)) and max(lr, rr) > 0:
                                res_or = max(lr, rr)
                            p_node = (lc.node_id if pobj_idx == 0 else rc.node_id) if (sp_b is not None and pobj_idx is not None) else None
                            p_type = (lt if pobj_idx == 0 else rt) if (sp_b is not None and pobj_idx is not None) else None
                            rem_args = (
                                tuple(n for j, n in enumerate((lc.node_id, rc.node_id)) if j != pobj_idx)
                                if (sp_b is not None and pobj_idx is not None)
                                else (lc.node_id, rc.node_id)
                            )
                            builder.set_call_override(
                                ResolvedCallOverride(
                                    node_id=node_id,
                                    target_unit=u,
                                    iface_proc=ip,
                                    passed_obj_node=p_node,
                                    passed_obj_type=p_type,
                                    binding=sp_b,
                                    owner_type=sp_dt,
                                    arg_nodes=rem_args,
                                    is_dynamic=bool(sp_b and (sp_b.deferred or (isinstance(p_type, DerivedTypeExpr) and p_type.polymorphic))),
                                    specific_name=sp_name,
                                )
                            )
                            guarded_u_t = make_guarded_value(
                                arena, guard, (GuardedCase(guard, res_ot, (node.origin,)),), input_ids=(node_id,)
                            )
                            guarded_u_r = make_guarded_value(
                                arena, guard, (GuardedCase(guard, res_or, (node.origin,)),), input_ids=(node_id,)
                            )
                            builder.set_solved_expr(
                                SolvedExprFact(
                                    node_id, guard, res_ot, None, rank=res_or,
                                    guarded_type=guarded_u_t, guarded_rank=guarded_u_r,
                                )
                            )
                            return res_ot, res_or  # type: ignore[return-value]
                def _is_hollerith_lit(nid: NodeID) -> bool:
                    if not builder.has_source_node(nid):
                        return False
                    sn = builder.source_node(nid)
                    sp = sn.node_id.structural_path
                    return (
                        len(sp) > 1
                        and str(sp[1]) == "Literal"
                        and source_scalar_str(sn, "lit_type").strip().upper() in ("HOLLERITH", "CHARACTER", "STRING")
                    )

                left_fact = builder.solved_expr(lc.node_id)
                right_fact = builder.solved_expr(rc.node_id)
                guarded_operands = any(fact is not None and (fact.guarded_type is not None
                                       or fact.guarded_rank is not None) for fact in (left_fact, right_fact))
                if guarded_operands:
                    local_type_map = ({name: value[0] for name, value in local_types.items()}
                                      if local_types is not None else None)

                    def operand_types(operand: NodeID, representative: IntrinsicTypeExpr) -> list[GuardedCase[TypeExpr]]:
                        fact = builder.solved_expr(operand)
                        if fact is not None and fact.guarded_type is not None:
                            return list(fact.guarded_type.cases)
                        if fact is not None and fact.type_expr is not None and not isinstance(fact.type_expr, IntrinsicTypeExpr):
                            return [GuardedCase(fact.guard, fact.type_expr, (node.origin,))]
                        inferred = evaluator.infer_expr_type_under_guard(
                            operand, scope_id, guard, local_types=local_type_map)
                        return ([GuardedCase(case_guard, typ, provenance) for case_guard, typ, provenance in inferred]
                                if inferred else [GuardedCase(guard, representative, (node.origin,))])

                    def operand_ranks(operand: NodeID, representative: int) -> list[GuardedCase[int]]:
                        fact = builder.solved_expr(operand)
                        return (list(fact.guarded_rank.cases) if fact is not None and fact.guarded_rank is not None
                                else [GuardedCase(guard, representative, (node.origin,))])

                    output_types: list[GuardedCase[TypeExpr]] = []
                    for left_case in operand_types(lc.node_id, lt):
                        for right_case in operand_types(rc.node_id, rt):
                            active = arena.and_(guard, left_case.guard, right_case.guard)
                            if arena.satisfiable(active) is Proof.NO:
                                continue
                            left_type, right_type = left_case.value, right_case.value
                            selected: IntrinsicTypeExpr | None = None
                            if isinstance(left_type, IntrinsicTypeExpr) and isinstance(right_type, IntrinsicTypeExpr):
                                if op == "//" and left_type.category is IntrinsicCategory.CHARACTER and right_type.category is IntrinsicCategory.CHARACTER:
                                    left_len, right_len = char_len_value(left_type), char_len_value(right_type)
                                    selected = make_intrinsic_type(IntrinsicCategory.CHARACTER, None,
                                        left_len + right_len if left_len is not None and right_len is not None else None)
                                elif op in ("+", "-", "*", "/", "**"):
                                    bin_fopts = builder.file_compile_options(scope_id.file_id)
                                    selected = promote_numeric(
                                        left_type, right_type, bin_fopts.int_width, bin_fopts.real_width
                                    )
                                elif op in ("==", "/=", ".EQ.", ".NE.") and (
                                        (left_type.category is IntrinsicCategory.CHARACTER and right_type.category is IntrinsicCategory.CHARACTER)
                                        or (is_numeric(left_type.category) and is_numeric(right_type.category))
                                        or (_is_hollerith_lit(lc.node_id) and right_type.category in (IntrinsicCategory.INTEGER, IntrinsicCategory.REAL, IntrinsicCategory.LOGICAL))
                                        or (_is_hollerith_lit(rc.node_id) and left_type.category in (IntrinsicCategory.INTEGER, IntrinsicCategory.REAL, IntrinsicCategory.LOGICAL))):
                                    selected = make_intrinsic_type(IntrinsicCategory.LOGICAL, None)
                                elif op in ("<", "<=", ">", ">=", ".LT.", ".LE.", ".GT.", ".GE.") and (
                                        left_type.category is IntrinsicCategory.CHARACTER and right_type.category is IntrinsicCategory.CHARACTER
                                        or is_numeric(left_type.category) and is_numeric(right_type.category)
                                        and left_type.category is not IntrinsicCategory.COMPLEX
                                        and right_type.category is not IntrinsicCategory.COMPLEX):
                                    selected = make_intrinsic_type(IntrinsicCategory.LOGICAL, None)
                                elif op in (".AND.", ".OR.", ".EQV.", ".NEQV.") and (
                                        left_type.category is IntrinsicCategory.LOGICAL and right_type.category is IntrinsicCategory.LOGICAL):
                                    selected = make_intrinsic_type(IntrinsicCategory.LOGICAL, None)
                            if selected is None:
                                _emit_conf(CellKey(node_id, "R2", "bin_guard_type"), "E_TYPE",
                                           f"incompatible operand types for operator '{op}'", guard=active, node_id=node_id)
                                return None
                            output_types.append(GuardedCase(active, selected,
                                (*left_case.provenance, *right_case.provenance, node.origin)))
                    output_ranks: list[GuardedCase[int]] = []
                    for left_rank_case in operand_ranks(lc.node_id, lr):
                        for right_rank_case in operand_ranks(rc.node_id, rr):
                            active = arena.and_(guard, left_rank_case.guard, right_rank_case.guard)
                            if arena.satisfiable(active) is Proof.NO:
                                continue
                            if (left_rank_case.value > 0 and right_rank_case.value > 0
                                    and left_rank_case.value != right_rank_case.value):
                                _emit_conf(CellKey(node_id, "R3", "bin_guard_rank"), "E_TYPE",
                                           f"non-conformable array ranks for operator '{op}'", guard=active, node_id=node_id)
                                return None
                            output_ranks.append(GuardedCase(active, max(left_rank_case.value, right_rank_case.value),
                                (*left_rank_case.provenance, *right_rank_case.provenance, node.origin)))
                    guarded_types = make_guarded_value(arena, guard, tuple(output_types), input_ids=(node_id,))
                    guarded_ranks = make_guarded_value(arena, guard, tuple(output_ranks), input_ids=(node_id,))
                    if (not output_types or not output_ranks
                            or arena.satisfiable(guarded_types.missing) is not Proof.NO
                            or arena.satisfiable(guarded_types.conflict) is not Proof.NO
                            or arena.satisfiable(guarded_ranks.missing) is not Proof.NO
                            or arena.satisfiable(guarded_ranks.conflict) is not Proof.NO):
                        _emit_conf(CellKey(node_id, "R2", "bin_guard_coverage"), "E_UNBOUND",
                                   f"incomplete operand facts for operator '{op}'", node_id=node_id)
                        return None
                    first_type, first_rank = output_types[0].value, output_ranks[0].value
                    assert isinstance(first_type, IntrinsicTypeExpr)
                    builder.set_solved_expr(SolvedExprFact(node_id, guard, first_type, rank=first_rank,
                        guarded_type=guarded_types, guarded_rank=guarded_ranks))
                    return first_type, first_rank
                if lr > 0 and rr > 0 and lr != rr:
                    _emit_conf(
                        CellKey(node_id, "R3", "bin_rank"),
                        "E_TYPE",
                        f"non-conformable array ranks ({lr} vs {rr}) for operator '{op}'",
                        node_id=node_id,
                    )
                    return None
                res_r = max(lr, rr)
                res_t: IntrinsicTypeExpr | None = None
                def _is_hollerith_lit(nid: NodeID) -> bool:
                    if not builder.has_source_node(nid):
                        return False
                    sn = builder.source_node(nid)
                    sp = sn.node_id.structural_path
                    return (
                        len(sp) > 1
                        and str(sp[1]) == "Literal"
                        and source_scalar_str(sn, "lit_type").strip().upper() in ("HOLLERITH", "CHARACTER", "STRING")
                    )
                if isinstance(lt, IntrinsicTypeExpr) and isinstance(rt, IntrinsicTypeExpr):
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
                        bin_fopts2 = builder.file_compile_options(scope_id.file_id)
                        res_t = promote_numeric(lt, rt, bin_fopts2.int_width, bin_fopts2.real_width)
                    elif op in ("==", "/=", ".EQ.", ".NE."):
                        if (
                            (
                                lt.category is IntrinsicCategory.CHARACTER
                                and rt.category is IntrinsicCategory.CHARACTER
                            )
                            or (is_numeric(lt.category) and is_numeric(rt.category))
                            or (
                                _is_hollerith_lit(lc.node_id)
                                and rt.category in (IntrinsicCategory.INTEGER, IntrinsicCategory.REAL, IntrinsicCategory.LOGICAL)
                            )
                            or (
                                _is_hollerith_lit(rc.node_id)
                                and lt.category in (IntrinsicCategory.INTEGER, IntrinsicCategory.REAL, IntrinsicCategory.LOGICAL)
                            )
                        ):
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
                    op_gen = operator_interface_name(op)
                    ov = _resolve_defined_op_or_assign(scope_id, guard, op_gen, [(lc.node_id, lt, lr), (rc.node_id, rt, rr)])
                    if ov is not None:
                        u, ip, sp_b, sp_dt, pobj_idx, sp_name = ov
                        res_ot, res_or = _unit_result_type_rank(guard, u, ip, specific_name=sp_name)
                        if res_ot is not None:
                            p_node = (lc.node_id if pobj_idx == 0 else rc.node_id) if (sp_b is not None and pobj_idx is not None) else None
                            p_type = (lt if pobj_idx == 0 else rt) if (sp_b is not None and pobj_idx is not None) else None
                            rem_args = (
                                tuple(n for j, n in enumerate((lc.node_id, rc.node_id)) if j != pobj_idx)
                                if (sp_b is not None and pobj_idx is not None)
                                else (lc.node_id, rc.node_id)
                            )
                            builder.set_call_override(
                                ResolvedCallOverride(
                                    node_id=node_id,
                                    target_unit=u,
                                    iface_proc=ip,
                                    passed_obj_node=p_node,
                                    passed_obj_type=p_type,
                                    binding=sp_b,
                                    owner_type=sp_dt,
                                    arg_nodes=rem_args,
                                    is_dynamic=bool(sp_b and (sp_b.deferred or (isinstance(p_type, DerivedTypeExpr) and p_type.polymorphic))),
                                    specific_name=sp_name,
                                )
                            )
                            guarded_u_t = make_guarded_value(
                                arena, guard, (GuardedCase(guard, res_ot, (node.origin,)),), input_ids=(node_id,)
                            )
                            guarded_u_r = make_guarded_value(
                                arena, guard, (GuardedCase(guard, res_or, (node.origin,)),), input_ids=(node_id,)
                            )
                            builder.set_solved_expr(
                                SolvedExprFact(
                                    node_id, guard, res_ot, None, rank=res_or,
                                    guarded_type=guarded_u_t, guarded_rank=guarded_u_r,
                                )
                            )
                            return res_ot, res_or  # type: ignore[return-value]
                    _emit_conf(
                        CellKey(node_id, "R2", "bin_type"),
                        "E_TYPE",
                        f"incompatible operand types for operator '{op}'",
                        node_id=node_id,
                    )
                    return None
                b_val: CONST_VALUE | None = None
                if res_r == 0:
                    b_cases = evaluator.eval_const_under_guard(node_id, scope_id, guard)
                    b_val = unique_const_if_covered(arena, guard, b_cases)
                builder.set_solved_expr(SolvedExprFact(node_id, guard, res_t, b_val, rank=res_r))
                return res_t, res_r
            if tag in ("MemberAccess", "MemberArrayRef"):
                tgt_field = source_single_field(node, "target")
                if not isinstance(tgt_field, SourceChild):
                    return None
                tgt_fact = solve_expr_fact(tgt_field.node_id, scope_id, local_types)
                if tgt_fact is None:
                    return None
                tgt_type, tgt_rank = tgt_fact
                member_name = source_scalar_str(node, "member").strip().lower()
                comp_type: TypeExpr | None = None
                res_rank = tgt_rank
                if isinstance(tgt_type, IntrinsicTypeExpr):
                    if member_name in ("kind", "len"):
                        comp_type = make_intrinsic_type(IntrinsicCategory.INTEGER, None)
                        res_rank = 0
                    elif member_name in ("re", "im") and tgt_type.category is IntrinsicCategory.COMPLEX:
                        kw_r = (
                            tgt_type.kind.expression.value
                            if isinstance(tgt_type.kind, ExplicitKind)
                            and isinstance(tgt_type.kind.expression, IntegerLiteral)
                            else None
                        )
                        comp_type = make_intrinsic_type(IntrinsicCategory.REAL, kw_r)
                        res_rank = tgt_rank
                elif isinstance(tgt_type, DerivedTypeExpr):
                    dt_rec = builder.derived_type_for_id(tgt_type.type_id)
                    if dt_rec is not None:
                        def _pick_member(members: Any) -> Any:
                            cands = [
                                m for m in members
                                if m.name == member_name
                                and arena.satisfiable(arena.and_(guard, m.guard)) is not Proof.NO
                            ]
                            for m in cands:
                                tgv = entity_type_gvs.get(m.entity_id)
                                if tgv is not None and any(
                                    arena.satisfiable(arena.and_(guard, c.guard)) is not Proof.NO
                                    for c in tgv.cases
                                ):
                                    return m
                            return cands[0] if cands else None

                        matched_m = _pick_member(dt_rec.members)
                        if matched_m is None:
                            for _anc_g, anc_dt in builder.derived_type_ancestors(tgt_type.type_id, guard):
                                if anc_dt.name == member_name:
                                    comp_type = DerivedTypeExpr(
                                        type_id=anc_dt.type_id,
                                        polymorphic=False,
                                        parameters=(),
                                    )
                                    res_rank = tgt_rank
                                    break
                                matched_m = _pick_member(anc_dt.members)
                                if matched_m is not None:
                                    break
                        if matched_m is not None:
                            m_tgv = entity_type_gvs.get(matched_m.entity_id)
                            if m_tgv is not None:
                                comp_type = next(
                                    (c.value for c in m_tgv.cases if arena.satisfiable(arena.and_(guard, c.guard)) is not Proof.NO),
                                    comp_type,
                                )
                            comp_rank = _entity_rank_under_guard(matched_m.entity_id, guard)
                            if tag == "MemberArrayRef" and matched_m.is_procedure:
                                ppc_arg_nids: list[NodeID] = []
                                ppc_kw_pairs: list[tuple[str | None, NodeID]] = []
                                ppc_arr_parts = source_array_subscripts(node)
                                ppc_kw_items = list(source_field(node, "keyword_args"))
                                if ppc_arr_parts is not None and not ppc_kw_items and ppc_arr_parts[1]:
                                    for sub in ppc_arr_parts[1]:
                                        if sub.expr_node is not None:
                                            solve_expr_fact(sub.expr_node, scope_id, local_types)
                                            ppc_arg_nids.append(sub.expr_node)
                                            ppc_kw_pairs.append((None, sub.expr_node))
                                else:
                                    ppc_stack: list[object] = list(reversed(ppc_kw_items)) + list(reversed(source_field(node, "indices")))
                                    while ppc_stack:
                                        idx_item = ppc_stack.pop()
                                        if isinstance(idx_item, SourceActual):
                                            pkw = (
                                                idx_item.keyword.spelling.lower()
                                                if isinstance(idx_item.keyword, ActualKeywordToken)
                                                else None
                                            )
                                            for an_id in source_actual_nodes(idx_item):
                                                solve_expr_fact(an_id, scope_id, local_types)
                                                ppc_arg_nids.append(an_id)
                                                ppc_kw_pairs.append((pkw, an_id))
                                        elif isinstance(idx_item, SourceSequenceValue):
                                            ppc_stack.extend(reversed(idx_item.items))
                                        elif isinstance(idx_item, SourceChoice):
                                            for alt in reversed(idx_item.alternatives):
                                                ppc_stack.extend(reversed(alt.items))
                                        elif isinstance(idx_item, SourceChild):
                                            solve_expr_fact(idx_item.node_id, scope_id, local_types)
                                            ppc_arg_nids.append(idx_item.node_id)
                                            ppc_kw_pairs.append((None, idx_item.node_id))
                                ppc_dt_owner = dt_rec
                                if matched_m not in dt_rec.members:
                                    for _anc_g, anc_dt in builder.derived_type_ancestors(tgt_type.type_id, guard):
                                        if matched_m in anc_dt.members:
                                            ppc_dt_owner = anc_dt
                                            break
                                ppc_u: CollectedUnitRecord | None = None
                                ppc_ip: CollectedInterfaceProcedure | None = None
                                if matched_m.procedure_interface and not matched_m.procedure_interface.startswith("__type__:"):
                                    ppc_ip = (
                                        builder.find_interface_proc(scope_id, matched_m.procedure_interface)
                                        or builder.find_interface_proc(ppc_dt_owner.scope_id, matched_m.procedure_interface)
                                    )
                                    if ppc_ip is None:
                                        ppc_u = (
                                            builder.resolve_contained_or_external_procedure(scope_id, matched_m.procedure_interface)
                                            or builder.resolve_contained_or_external_procedure(ppc_dt_owner.scope_id, matched_m.procedure_interface)
                                        )
                                ppc_res_t, ppc_res_r = _unit_result_type_rank(guard, ppc_u, ppc_ip)
                                if ppc_res_t is not None:
                                    comp_type = ppc_res_t
                                    res_rank = ppc_res_r
                                else:
                                    res_rank = 0
                                builder.set_call_override(
                                    ResolvedCallOverride(
                                        node_id=node_id,
                                        target_unit=ppc_u,
                                        iface_proc=ppc_ip,
                                        passed_obj_node=None if matched_m.nopass else tgt_field.node_id,
                                        passed_obj_type=None if matched_m.nopass else tgt_type,
                                        binding=None,
                                        owner_type=ppc_dt_owner,
                                        arg_nodes=tuple(ppc_arg_nids),
                                        keyword_args=tuple(ppc_kw_pairs),
                                        is_dynamic=False,
                                        ppc_member=matched_m,
                                        ppc_expr_node=node_id,
                                    )
                                )
                            elif tag == "MemberArrayRef":
                                sec_rank = 0
                                arr_parts = source_array_subscripts(node)
                                is_scalar_char_comp = (
                                    comp_rank == 0
                                    and isinstance(comp_type, IntrinsicTypeExpr)
                                    and comp_type.category is IntrinsicCategory.CHARACTER
                                )
                                if arr_parts is not None:
                                    for sub in arr_parts[1]:
                                        if sub.is_range:
                                            for bid in (sub.lower_node, sub.upper_node, sub.step_node):
                                                if bid is not None:
                                                    solve_expr_fact(bid, scope_id, local_types)
                                            if not is_scalar_char_comp:
                                                sec_rank += 1
                                        elif sub.expr_node is not None:
                                            ef = solve_expr_fact(sub.expr_node, scope_id, local_types)
                                            if ef is not None:
                                                sec_rank += ef[1]
                                else:
                                    for idx_item in source_field(node, "indices"):
                                        if isinstance(idx_item, SourceChild):
                                            ef = solve_expr_fact(idx_item.node_id, scope_id, local_types)
                                            if ef is not None:
                                                sec_rank += ef[1]
                                res_rank = tgt_rank + sec_rank
                            else:
                                res_rank = tgt_rank + comp_rank
                        elif comp_type is None:
                            tb_res = builder.resolve_type_binding(tgt_type.type_id, member_name, guard)
                            if tb_res is not None:
                                tb_b, tb_dt = tb_res
                                arg_nids: list[NodeID] = []
                                kw_pairs_tb: list[tuple[str | None, NodeID]] = []
                                arg_facts_tb: list[tuple[str | None, Any, int]] = []
                                tb_stack: list[object] = list(reversed(source_field(node, "keyword_args"))) + list(reversed(source_field(node, "indices")))
                                while tb_stack:
                                    idx_item = tb_stack.pop()
                                    if isinstance(idx_item, SourceActual):
                                        akw = (
                                            idx_item.keyword.spelling.lower()
                                            if isinstance(idx_item.keyword, ActualKeywordToken)
                                            else None
                                        )
                                        for an_id in source_actual_nodes(idx_item):
                                            arg_nids.append(an_id)
                                            kw_pairs_tb.append((akw, an_id))
                                            if _is_proc_designator_actual(an_id, scope_id, guard, local_types):
                                                arg_facts_tb.append((akw, ProcedureActualType(), 0))
                                            else:
                                                af = solve_expr_fact(an_id, scope_id, local_types)
                                                if af is not None:
                                                    arg_facts_tb.append((akw, af[0], af[1]))
                                    elif isinstance(idx_item, SourceSequenceValue):
                                        tb_stack.extend(reversed(idx_item.items))
                                    elif isinstance(idx_item, SourceChoice):
                                        for alt in reversed(idx_item.alternatives):
                                            tb_stack.extend(reversed(alt.items))
                                    elif isinstance(idx_item, SourceChild):
                                        arg_nids.append(idx_item.node_id)
                                        kw_pairs_tb.append((None, idx_item.node_id))
                                        if _is_proc_designator_actual(idx_item.node_id, scope_id, guard, local_types):
                                            arg_facts_tb.append((None, ProcedureActualType(), 0))
                                        else:
                                            af = solve_expr_fact(idx_item.node_id, scope_id, local_types)
                                            if af is not None:
                                                arg_facts_tb.append((None, af[0], af[1]))
                                resolved_tb = _resolve_tbp_target(
                                    scope_id, guard, tb_dt, tb_b, arg_facts_tb,
                                    receiver_type_id=tgt_type.type_id,
                                    arg_nodes=tuple(arg_nids),
                                )
                                if resolved_tb is not None:
                                    sp_b, sp_dt, u, ip = resolved_tb
                                    res_tb_t, res_tb_r = _unit_result_type_rank(guard, u, ip)
                                    if res_tb_t is not None:
                                        comp_type = res_tb_t
                                        res_rank = res_tb_r
                                        builder.set_call_override(
                                            ResolvedCallOverride(
                                                node_id=node_id,
                                                target_unit=u,
                                                iface_proc=ip,
                                                passed_obj_node=tgt_field.node_id,
                                                passed_obj_type=tgt_type,
                                                binding=sp_b,
                                                owner_type=sp_dt,
                                                arg_nodes=tuple(arg_nids),
                                                keyword_args=tuple(kw_pairs_tb),
                                                is_dynamic=bool(sp_b.deferred or tgt_type.polymorphic),
                                            )
                                        )
                if comp_type is None:
                    if _guard_in_input_missing_subdomain(scope_id, guard):
                        return None
                    if guard != arena.true() and arena.satisfiable(arena.not_(guard)) is Proof.YES:
                        builder.add_invalid_subdomain(
                            InvalidSubdomainRecord(
                                guard=guard,
                                node_id=node_id,
                                scope_id=scope_id,
                                status=ConfigDomainStatus.SOURCE_INVALID,
                                reason=f"unknown member '{member_name}' in derived-type access",
                                candidate_entities=(),
                            )
                        )
                        return None
                    _emit_conf(
                        CellKey(node_id, "R2", "member_access"),
                        "E_UNBOUND",
                        f"unknown member '{member_name}' in derived-type access",
                        node_id=node_id,
                    )
                    return None
                ref_id = ReferenceID(scope_id, node_id, ("name",))
                bref = resolved_refs.get(ref_id)
                if bref is not None:
                    comp_gv = make_guarded_value(
                        arena,
                        guard,
                        (GuardedCase(guard, comp_type, (node.origin,)),),
                        kind=CoverageEvidenceKind.SCOPE_RESOLUTION,
                        input_ids=(ref_id,),
                    )
                    updated_bref = replace(bref, value_type=comp_gv, object_type=comp_gv)
                    builder.add_reference(ref_id, updated_bref)
                    resolved_refs[ref_id] = updated_bref
                guarded_mt = make_guarded_value(
                    arena,
                    guard,
                    (GuardedCase(guard, comp_type, (node.origin,)),),
                    input_ids=(node_id,),
                )
                guarded_mr = make_guarded_value(
                    arena,
                    guard,
                    (GuardedCase(guard, res_rank, (node.origin,)),),
                    input_ids=(node_id,),
                )
                builder.set_solved_expr(
                    SolvedExprFact(
                        node_id,
                        guard,
                        comp_type,
                        None,
                        rank=res_rank,
                        guarded_type=guarded_mt,
                        guarded_rank=guarded_mr,
                    )
                )
                return comp_type, res_rank  # type: ignore[return-value]
            if tag == "ArrayRef":
                arr_parts = source_array_subscripts(node)
                if arr_parts is not None:
                    sub_items = tuple(
                        (s.is_range, s.expr_node, s.lower_node, s.upper_node, s.step_node)
                        for s in arr_parts[1]
                    )
                    return _solve_array_subscript(
                        node, node_id, scope_id, guard, sub_items, local_types
                    )
                return _solve_substring_fact(node, node_id, scope_id, guard, local_types)
            if tag == "SubstringRef":
                return _solve_substring_fact(node, node_id, scope_id, guard, local_types)
            if tag == "FunctionCall":
                return _solve_call_expr(node, node_id, scope_id, guard, local_types)
            return None

        def solve_expr_type(
            node_id: NodeID,
            scope_id: ScopeID,
            local_types: dict[str, tuple[IntrinsicTypeExpr, int]] | None = None,
        ) -> IntrinsicTypeExpr | None:
            res_f = solve_expr_fact(node_id, scope_id, local_types)
            return res_f[0] if res_f is not None else None

        def solve_select_case_item(
            scope_id: ScopeID,
            case_item: object,
            sel_t: IntrinsicTypeExpr | None,
            seen_stmts: set[NodeID],
            local_types: dict[str, tuple[IntrinsicTypeExpr, int]] | None = None,
        ) -> None:
            if isinstance(case_item, SourceChoice):
                for alt in case_item.alternatives:
                    for sub in alt.items:
                        solve_select_case_item(scope_id, sub, sel_t, seen_stmts, local_types)
                return
            if isinstance(case_item, SourceFieldValueChoice):
                for val_alt in case_item.alternatives:
                    solve_select_case_item(scope_id, val_alt.value, sel_t, seen_stmts, local_types)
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
                        bt = solve_expr_type(bid, scope_id, local_types)
                        if sel_t is not None and bt is not None and sel_t.category is not bt.category:
                            _emit_conf(
                                CellKey(bid, "R2", "select_case_bound_type"),
                                "E_TYPE",
                                f"SELECT CASE bound type {bt.category.value} does not match selector type {sel_t.category.value}",
                                node_id=bid,
                            )
            solve_stmt_field_value(scope_id, body_val, seen_stmts, local_types)

        def solve_stmt_field_value(
            scope_id: ScopeID,
            val: object,
            seen_stmts: set[NodeID],
            local_types: dict[str, tuple[IntrinsicTypeExpr, int]] | None = None,
        ) -> None:
            if isinstance(val, SourceChild):
                solve_stmt_node(scope_id, val.node_id, seen_stmts, local_types)
            elif isinstance(val, SourceChoice):
                for alt in val.alternatives:
                    for sub in alt.items:
                        solve_stmt_field_value(scope_id, sub, seen_stmts, local_types)
            elif isinstance(val, SourceFieldValueChoice):
                for val_alt in val.alternatives:
                    solve_stmt_field_value(scope_id, val_alt.value, seen_stmts, local_types)
            elif isinstance(val, SourceSequenceValue):
                for seq_sub in val.items:
                    solve_stmt_field_value(scope_id, seq_sub, seen_stmts, local_types)

        file_logical_stmts_cache: dict[FileID, list[tuple[int, int, tuple[str, ...]]]] = {}

        def _get_file_logical_stmts(file_id: FileID) -> list[tuple[int, int, tuple[str, ...]]]:
            cached_ls = file_logical_stmts_cache.get(file_id)
            if cached_ls is not None:
                return cached_ls
            line_map: dict[int, list[str]] = {}
            _starts, text_items = builder.text_events_for_file(file_id)
            for _sl, _el, toks in text_items:
                for tok in toks:
                    t_s = tok.spelling.strip()
                    if not t_s or t_s.startswith("!"):
                        continue
                    line_map.setdefault(tok.origin.source_span.start_line, []).append(t_s)
            stmts_out: list[tuple[int, int, tuple[str, ...]]] = []
            cur_toks: list[str] = []
            cur_start = 0
            cur_end = 0
            for lno in sorted(line_map):
                ltoks = line_map[lno]
                if not ltoks:
                    continue
                if cur_start == 0:
                    cur_start = lno
                has_cont = ltoks[-1] == "&"
                if ltoks[0] == "&" and cur_toks:
                    ltoks = ltoks[1:]
                if has_cont:
                    ltoks = ltoks[:-1]
                cur_toks.extend(ltoks)
                cur_end = lno
                if not has_cont and cur_toks:
                    seg: list[str] = []
                    for t_i in cur_toks:
                        if t_i == ";":
                            if seg:
                                stmts_out.append((cur_start, cur_end, tuple(seg)))
                                seg = []
                        else:
                            seg.append(t_i)
                    if seg:
                        stmts_out.append((cur_start, cur_end, tuple(seg)))
                    cur_toks = []
                    cur_start = 0
            if cur_toks:
                stmts_out.append((cur_start, cur_end, tuple(cur_toks)))
            file_logical_stmts_cache[file_id] = stmts_out
            return stmts_out

        def _extract_balanced_parens(toks: Sequence[str], lp_idx: int) -> tuple[list[str], int]:
            d = 0
            for idx_p in range(lp_idx, len(toks)):
                if toks[idx_p] == "(":
                    d += 1
                elif toks[idx_p] == ")":
                    d -= 1
                    if d == 0:
                        return list(toks[lp_idx + 1:idx_p]), idx_p + 1
            return list(toks[lp_idx + 1:]), len(toks)

        def _split_top_level(toks: Sequence[str], sep: str) -> list[list[str]]:
            parts: list[list[str]] = [[]]
            d = 0
            for t in toks:
                if t == "(":
                    d += 1
                elif t == ")":
                    d = max(0, d - 1)
                if t == sep and d == 0:
                    parts.append([])
                else:
                    parts[-1].append(t)
            return parts

        def _parse_control_triplet(
            seg: Sequence[str],
        ) -> tuple[str, tuple[str, ...], tuple[str, ...], tuple[str, ...]] | None:
            eq_idx = -1
            d = 0
            for idx_s, tok in enumerate(seg):
                if tok == "(":
                    d += 1
                elif tok == ")":
                    d = max(0, d - 1)
                elif tok == "=" and d == 0:
                    eq_idx = idx_s
                    break
            if eq_idx <= 0:
                return None
            vname = "".join(seg[:eq_idx]).strip().lower()
            rhs = seg[eq_idx + 1:]
            bounds = _split_top_level(rhs, ":")
            if len(bounds) < 2:
                return None
            return vname, tuple(bounds[0]), tuple(bounds[1]), (tuple(bounds[2]) if len(bounds) >= 3 else ())

        def _maybe_record_where_header(nid_w: NodeID, stmt_w: Any) -> None:
            from bisect import bisect_left
            fid_w = stmt_w.origin.file_id
            s_line_w = stmt_w.origin.source_span.start_line
            lstms = _get_file_logical_stmts(fid_w)
            starts = [x[0] for x in lstms]
            i_w = bisect_left(starts, s_line_w)
            if i_w >= len(lstms):
                return
            _, _, head_toks = lstms[i_w]
            hlow = [t.lower() for t in head_toks]
            pos_w = 2 if (len(hlow) >= 2 and hlow[1] == ":") else 0
            if pos_w >= len(hlow) or hlow[pos_w] != "where" or pos_w + 1 >= len(hlow) or hlow[pos_w + 1] != "(":
                return
            _, after_p = _extract_balanced_parens(head_toks, pos_w + 1)
            if after_p < len(head_toks):
                return
            depth_w = 1
            ew_headers: list[tuple[int, tuple[str, ...]]] = []
            for ln_s, _ln_e, toks_s in lstms[i_w + 1:]:
                low_s = [t.lower() for t in toks_s]
                p_s = 2 if (len(low_s) >= 2 and low_s[1] == ":") else 0
                if p_s >= len(low_s):
                    continue
                if low_s[p_s] == "where" and p_s + 1 < len(low_s) and low_s[p_s + 1] == "(":
                    _, end_wp = _extract_balanced_parens(low_s, p_s + 1)
                    if end_wp >= len(low_s):
                        depth_w += 1
                elif (p_s + 1 < len(low_s) and low_s[p_s] == "end" and low_s[p_s + 1] == "where") or low_s[p_s] == "endwhere":
                    depth_w -= 1
                    if depth_w == 0:
                        break
                elif depth_w == 1 and (low_s[p_s] == "elsewhere" or (p_s + 1 < len(low_s) and low_s[p_s] == "else" and low_s[p_s + 1] == "where")):
                    after_kw = p_s + (2 if low_s[p_s] == "else" else 1)
                    mask_toks: tuple[str, ...] = ()
                    if after_kw < len(toks_s) and toks_s[after_kw] == "(":
                        m_list, _ = _extract_balanced_parens(toks_s, after_kw)
                        mask_toks = tuple(m_list)
                    ew_headers.append((ln_s, mask_toks))
            if ew_headers and any(bool(mk) for _ln, mk in ew_headers):
                builder.set_construct_header(nid_w, ConstructTokenHeader(where_elsewhere_headers=tuple(ew_headers)))

        def _maybe_record_forall_header(nid_f: NodeID, stmt_f: Any) -> None:
            from bisect import bisect_left
            fid_f = stmt_f.origin.file_id
            s_line_f = stmt_f.origin.source_span.start_line
            lstms = _get_file_logical_stmts(fid_f)
            starts = [x[0] for x in lstms]
            i_f = bisect_left(starts, s_line_f)
            if i_f >= len(lstms):
                return
            _, _, head_toks = lstms[i_f]
            hlow = [t.lower() for t in head_toks]
            pos_f = 2 if (len(hlow) >= 2 and hlow[1] == ":") else 0
            if pos_f >= len(hlow) or hlow[pos_f] != "forall" or pos_f + 1 >= len(hlow) or hlow[pos_f + 1] != "(":
                return
            inner_f, _ = _extract_balanced_parens(head_toks, pos_f + 1)
            d_c = 0
            for ci, ct in enumerate(inner_f):
                if ct == "(":
                    d_c += 1
                elif ct == ")":
                    d_c = max(0, d_c - 1)
                elif ct == "::" and d_c == 0:
                    inner_f = inner_f[ci + 1:]
                    break
            ctrls_f = []
            for seg_f in _split_top_level(inner_f, ","):
                parsed_f = _parse_control_triplet(seg_f)
                if parsed_f is not None:
                    ctrls_f.append(parsed_f)
            if any(st for _vn, _s, _e, st in ctrls_f) or len(ctrls_f) > len(source_field(stmt_f, "indices")):
                builder.set_construct_header(nid_f, ConstructTokenHeader(forall_controls=tuple(ctrls_f)))

        def _maybe_record_do_concurrent_header(nid_d: NodeID, stmt_d: Any) -> None:
            from bisect import bisect_left
            fid_d = stmt_d.origin.file_id
            s_line_d = stmt_d.origin.source_span.start_line
            lstms = _get_file_logical_stmts(fid_d)
            starts = [x[0] for x in lstms]
            i_d = bisect_left(starts, s_line_d)
            if i_d >= len(lstms):
                return
            _, _, head_toks = lstms[i_d]
            hlow = [t.lower() for t in head_toks]
            pos_d = 0
            if hlow and hlow[0].isdigit():
                pos_d += 1
            if pos_d + 1 < len(hlow) and hlow[pos_d + 1] == ":":
                pos_d += 2
            if pos_d + 2 >= len(hlow) or hlow[pos_d] != "do" or hlow[pos_d + 1] != "concurrent" or hlow[pos_d + 2] != "(":
                return
            inner_d, _ = _extract_balanced_parens(head_toks, pos_d + 2)
            d_c = 0
            for ci, ct in enumerate(inner_d):
                if ct == "(":
                    d_c += 1
                elif ct == ")":
                    d_c = max(0, d_c - 1)
                elif ct == "::" and d_c == 0:
                    inner_d = inner_d[ci + 1:]
                    break
            ctrls_d = []
            mask_d: tuple[str, ...] = ()
            segs_d = _split_top_level(inner_d, ",")
            for idx_sd, seg_d in enumerate(segs_d):
                parsed_d = _parse_control_triplet(seg_d)
                if parsed_d is not None:
                    ctrls_d.append(parsed_d)
                elif idx_sd == len(segs_d) - 1 and seg_d:
                    mask_d = tuple(seg_d)
            if ctrls_d:
                builder.set_construct_header(
                    nid_d,
                    ConstructTokenHeader(do_concurrent_controls=tuple(ctrls_d), do_concurrent_mask=mask_d),
                )

        def solve_stmt_node(
            scope_id: ScopeID,
            child_id: NodeID,
            seen_stmts: set[NodeID],
            local_types: dict[str, tuple[IntrinsicTypeExpr, int]] | None = None,
        ) -> None:
            if child_id in seen_stmts or not builder.has_source_node(child_id):
                return
            seen_stmts.add(child_id)
            stmt = builder.source_node(child_id)
            st = stmt.node_id.structural_path
            tag = str(st[1]) if len(st) > 1 else ""
            if tag == "Return":
                alt_index = source_scalar_int(stmt, "alternate_index", 0)
                alt_var = source_scalar_str(stmt, "alternate_var").strip()
                unit = units_by_scope.get(scope_id)
                if (alt_index or alt_var) and (
                    unit is None
                    or unit.unit_kind != "Subroutine"
                    or (not unit.alt_return_count and not any(e.alt_return_count for e in unit.entries))
                ):
                    _emit_conf(CellKey(child_id, "R4", "alternate_return"), "E_CONFLICT",
                               "alternate RETURN requires a SUBROUTINE with alternate-return dummies",
                               node_id=child_id)
                if alt_var:
                    ref_id = ReferenceID(scope_id, child_id, ("alternate_var",))
                    ref = resolved_refs.get(ref_id)
                    if ref is not None:
                        stmt_guard = builder.node_guard(child_id)
                        invalid_type = any(
                            (not isinstance(case.value, IntrinsicTypeExpr)
                             or case.value.category is not IntrinsicCategory.INTEGER)
                            and arena.satisfiable(arena.and_(stmt_guard, case.guard)) is not Proof.NO
                            for case in ref.value_type.cases)
                        invalid_rank = any(
                            isinstance(shape_case.value, ShapeSpec)
                            for target in ref.targets.cases
                            for decl in builder.bound_declarations(target.value)
                            for shape_case in decl.shape.cases
                            if arena.satisfiable(arena.and_(stmt_guard, target.guard, shape_case.guard)) is not Proof.NO)
                        if invalid_type or invalid_rank:
                            _emit_conf(CellKey(child_id, "R4", "alternate_return_type"), "E_TYPE",
                                       "alternate RETURN selector must be scalar INTEGER",
                                       node_id=child_id)
            elif tag == "Call":
                call = calls_by_node_scope.get((child_id, scope_id))
                if call is not None:
                    target_unit = builder.resolve_procedure_unit(scope_id, call.callee_name)
                    allow_call_to_external_fn = (
                        target_unit is not None
                        and target_unit.unit_kind == "Function"
                        and not target_unit.is_internal_procedure
                        and not target_unit.is_module_procedure
                        and (
                            target_unit.unit_scope.file_id != scope_id.file_id
                            or str(getattr(ctx, "fortran_compiler", "gfortran") or "gfortran").strip().lower() in ("ifort", "ifx")
                        )
                    )
                    if target_unit is not None and target_unit.unit_kind == "Function" and not allow_call_to_external_fn:
                        _emit_conf(CellKey(child_id, "R4", "call_kind"), "E_CONFLICT",
                                   f"FUNCTION '{call.callee_name}' cannot be invoked by CALL",
                                   node_id=child_id)
                    local_arms = decls_by_key.get((scope_id, call.callee_name), ())
                    external_guard = arena.or_(*(arm.guard for arm in local_arms if arm.is_external)) if local_arms else arena.false()
                    data_guard = arena.or_(*(arm.guard for arm in local_arms
                                             if not arm.is_external and not arm.is_attr_only)) if local_arms else arena.false()
                    invalid_data_guard = arena.and_(builder.node_guard(child_id), data_guard,
                                                    arena.not_(external_guard))
                    if arena.satisfiable(invalid_data_guard) is not Proof.NO:
                        _emit_conf(CellKey(child_id, "R4", "call_data"), "E_CONFLICT",
                                   f"data entity '{call.callee_name}' cannot be invoked by CALL",
                                   guard=invalid_data_guard, node_id=child_id)
                    if (scope_id, call.callee_name) in stmt_func_by_scope_name:
                        _emit_conf(CellKey(child_id, "R4", "stmt_func_call"), "E_CONFLICT",
                                   "statement function cannot be invoked by CALL", node_id=child_id)
                act_solve_stack: list[object] = list(reversed(source_field(stmt, "actuals")))
                while act_solve_stack:
                    item = act_solve_stack.pop()
                    if isinstance(item, SourceActual):
                        if isinstance(item.value, GuardedExpressionActual):
                            act_solve_stack.append(item.value.choice)
                        else:
                            act_solve_stack.append(SourceChild(item.value.expression_node))
                    elif isinstance(item, SourceChild):
                        actual_source = builder.source_node(item.node_id)
                        actual_path = actual_source.node_id.structural_path
                        actual_name = source_scalar_str(actual_source, "name").strip().lower()
                        if (len(actual_path) > 1 and actual_path[1] == "Identifier"
                                and (scope_id, actual_name) in stmt_func_by_scope_name):
                            _emit_conf(CellKey(item.node_id, "R4", "stmt_func_actual"), "E_CONFLICT",
                                       "statement function cannot be passed as an actual argument",
                                       node_id=item.node_id)
                            continue
                        solve_expr_fact(item.node_id, scope_id, local_types)
                    elif isinstance(item, SourceChoice):
                        for alternative in reversed(item.alternatives):
                            act_solve_stack.extend(reversed(alternative.items))
                    elif isinstance(item, SourceSequenceValue):
                        act_solve_stack.extend(reversed(item.items))
                called_via_fld = source_single_field(stmt, "called_via")
                if isinstance(called_via_fld, SourceChild):
                    from src.passes.declaration_collect import _event_tokens_for_span as _etfs_cv
                    cv_subs = extract_call_via_step_subscripts_from_tokens(_etfs_cv(builder, stmt.origin))
                    sub_name = source_scalar_str(stmt, "name").strip().lower()
                    passed_nid = called_via_fld.node_id
                    if builder.has_source_node(passed_nid):
                        via_sn = builder.source_node(passed_nid)
                        if (
                            len(via_sn.node_id.structural_path) > 1
                            and via_sn.node_id.structural_path[1] == "MemberAccess"
                            and source_scalar_str(via_sn, "member").strip().lower() == sub_name
                        ):
                            inner_tgt = source_single_field(via_sn, "target")
                            if isinstance(inner_tgt, SourceChild):
                                passed_nid = inner_tgt.node_id
                    via_f = solve_expr_fact(passed_nid, scope_id, local_types)
                    if via_f is not None and isinstance(via_f[0], DerivedTypeExpr) and sub_name:
                        call_acts = extract_call_actuals(stmt)
                        act_facts_tb: list[tuple[str | None, Any, int]] = []
                        for kw, aid in call_acts:
                            if _is_proc_designator_actual(aid, scope_id, builder.node_guard(child_id), local_types):
                                act_facts_tb.append((kw, ProcedureActualType(), 0))
                                continue
                            af = builder.solved_expr(aid)
                            if af is not None:
                                act_facts_tb.append((kw, af.type_expr, af.rank))
                            else:
                                af_l = solve_expr_fact(aid, scope_id, local_types)
                                if af_l is not None:
                                    act_facts_tb.append((kw, af_l[0], af_l[1]))
                        c_guard = builder.node_guard(child_id)
                        tb_res = builder.resolve_type_binding(via_f[0].type_id, sub_name, c_guard)
                        if tb_res is not None:
                            tb_b, tb_dt = tb_res
                            resolved_tb = _resolve_tbp_target(
                                scope_id, c_guard, tb_dt, tb_b, act_facts_tb,
                                receiver_type_id=via_f[0].type_id,
                                arg_nodes=tuple(aid for _kw, aid in call_acts),
                            )
                            if resolved_tb is not None:
                                sp_b, sp_dt, u, ip = resolved_tb
                                builder.set_call_override(
                                    ResolvedCallOverride(
                                        node_id=child_id,
                                        target_unit=u,
                                        iface_proc=ip,
                                        passed_obj_node=passed_nid,
                                        passed_obj_type=via_f[0],
                                        binding=sp_b,
                                        owner_type=sp_dt,
                                        arg_nodes=tuple(aid for _kw, aid in call_acts),
                                        keyword_args=tuple(call_acts),
                                        is_dynamic=bool(sp_b.deferred or via_f[0].polymorphic),
                                        called_via_subscripts=cv_subs,
                                    )
                                )
                        else:
                            ppc_dt_rec = builder.derived_type_for_id(via_f[0].type_id)
                            ppc_owner = ppc_dt_rec
                            matched_ppc = (
                                next((m for m in ppc_dt_rec.members if m.name == sub_name and m.is_procedure), None)
                                if ppc_dt_rec is not None
                                else None
                            )
                            if matched_ppc is None:
                                for _anc_g, anc_dt in builder.derived_type_ancestors(via_f[0].type_id, c_guard):
                                    matched_ppc = next(
                                        (m for m in anc_dt.members if m.name == sub_name and m.is_procedure),
                                        None,
                                    )
                                    if matched_ppc is not None:
                                        ppc_owner = anc_dt
                                        break
                            if matched_ppc is not None:
                                ppc_u_c: CollectedUnitRecord | None = None
                                ppc_ip_c: CollectedInterfaceProcedure | None = None
                                if matched_ppc.procedure_interface and not matched_ppc.procedure_interface.startswith("__type__:"):
                                    ppc_ip_c = (
                                        builder.find_interface_proc(scope_id, matched_ppc.procedure_interface)
                                        or (builder.find_interface_proc(ppc_owner.scope_id, matched_ppc.procedure_interface) if ppc_owner is not None else None)
                                    )
                                    if ppc_ip_c is None:
                                        ppc_u_c = (
                                            builder.resolve_contained_or_external_procedure(scope_id, matched_ppc.procedure_interface)
                                            or (builder.resolve_contained_or_external_procedure(ppc_owner.scope_id, matched_ppc.procedure_interface) if ppc_owner is not None else None)
                                        )
                                builder.set_call_override(
                                    ResolvedCallOverride(
                                        node_id=child_id,
                                        target_unit=ppc_u_c,
                                        iface_proc=ppc_ip_c,
                                        passed_obj_node=None if matched_ppc.nopass else passed_nid,
                                        passed_obj_type=None if matched_ppc.nopass else via_f[0],
                                        binding=None,
                                        owner_type=ppc_owner,
                                        arg_nodes=tuple(aid for _kw, aid in call_acts),
                                        keyword_args=tuple(call_acts),
                                        is_dynamic=False,
                                        ppc_member=matched_ppc,
                                        ppc_expr_node=called_via_fld.node_id,
                                        called_via_subscripts=cv_subs,
                                    )
                                )
            elif tag == "Assignment" or (tag == "DataStmt" and is_assignment_shaped_data_stmt(stmt)):
                if tag == "Assignment" and child_id in stmt_func_stmt_nodes:
                    return
                if tag == "DataStmt":
                    data_tgt_items = source_field(stmt, "targets")
                    tgt = data_tgt_items[0]
                    val = data_tgt_items[2]
                else:
                    tgt = source_single_field(stmt, "target")
                    val = source_single_field(stmt, "value")
                if isinstance(tgt, SourceChild) and isinstance(val, SourceChild):
                    lf = solve_expr_fact(tgt.node_id, scope_id, local_types)
                    rf = solve_expr_fact(val.node_id, scope_id, local_types)
                    if lf is not None and rf is not None:
                        lt, lr = lf
                        rt, rr = rf
                        stmt_guard = builder.node_guard(child_id)
                        ov_asn = _resolve_defined_op_or_assign(
                            scope_id, stmt_guard, "assignment(=)", [(tgt.node_id, lt, lr), (val.node_id, rt, rr)]
                        )
                        if ov_asn is not None:
                            u_a, ip_a, sp_b_a, sp_dt_a, pobj_idx_a, sp_name_a = ov_asn
                            p_node_a = (tgt.node_id if pobj_idx_a == 0 else val.node_id) if (sp_b_a is not None and pobj_idx_a is not None) else None
                            p_type_a = (lt if pobj_idx_a == 0 else rt) if (sp_b_a is not None and pobj_idx_a is not None) else None
                            rem_args_a = (
                                tuple(n for j, n in enumerate((tgt.node_id, val.node_id)) if j != pobj_idx_a)
                                if (sp_b_a is not None and pobj_idx_a is not None)
                                else (tgt.node_id, val.node_id)
                            )
                            builder.set_call_override(
                                ResolvedCallOverride(
                                    node_id=child_id,
                                    target_unit=u_a,
                                    iface_proc=ip_a,
                                    passed_obj_node=p_node_a,
                                    passed_obj_type=p_type_a,
                                    binding=sp_b_a,
                                    owner_type=sp_dt_a,
                                    arg_nodes=rem_args_a,
                                    keyword_args=tuple((None, n) for n in rem_args_a),
                                    is_dynamic=bool(
                                        sp_b_a is not None
                                        and isinstance(p_type_a, DerivedTypeExpr)
                                        and (sp_b_a.deferred or p_type_a.polymorphic)
                                    ),
                                    specific_name=sp_name_a,
                                )
                            )
                            return
                        _rhs_lit_t = (
                            source_scalar_str(builder.source_node(val.node_id), "lit_type").strip().upper()
                            if builder.has_source_node(val.node_id)
                            else ""
                        )
                        rhs_is_hollerith = _rhs_lit_t == "HOLLERITH"
                        rhs_is_char_lit_to_num = (
                            _rhs_lit_t in ("CHARACTER", "STRING")
                            and not str(scope_id.file_id.key[0]).lower().endswith((".f90", ".f95", ".f03", ".f08"))
                        )
                        left_solved = builder.solved_expr(tgt.node_id)
                        right_solved = builder.solved_expr(val.node_id)
                        if any(fact is not None and (fact.guarded_type is not None or fact.guarded_rank is not None)
                               for fact in (left_solved, right_solved)):

                            def assignment_types(node_id: NodeID, fallback: IntrinsicTypeExpr) -> list[tuple[GuardID, TypeExpr]]:
                                fact = builder.solved_expr(node_id)
                                if fact is not None and fact.guarded_type is not None:
                                    return [(case.guard, case.value) for case in fact.guarded_type.cases]
                                if fact is not None and fact.type_expr is not None and not isinstance(fact.type_expr, IntrinsicTypeExpr):
                                    return [(fact.guard, fact.type_expr)]
                                inferred = evaluator.infer_expr_type_under_guard(node_id, scope_id, stmt_guard)
                                return ([(case_guard, typ) for case_guard, typ, _ in inferred]
                                        if inferred else [(stmt_guard, fallback)])

                            def assignment_ranks(node_id: NodeID, fallback: int) -> list[tuple[GuardID, int]]:
                                fact = builder.solved_expr(node_id)
                                return ([(case.guard, case.value) for case in fact.guarded_rank.cases]
                                        if fact is not None and fact.guarded_rank is not None else [(stmt_guard, fallback)])

                            for left_guard, left_type in assignment_types(tgt.node_id, lt):
                                for right_guard, right_type in assignment_types(val.node_id, rt):
                                    active = arena.and_(stmt_guard, left_guard, right_guard)
                                    if arena.satisfiable(active) is Proof.NO:
                                        continue
                                    if (
                                        isinstance(left_type, IntrinsicTypeExpr)
                                        and isinstance(right_type, IntrinsicTypeExpr)
                                    ):
                                        if (rhs_is_hollerith or rhs_is_char_lit_to_num) and left_type.category in (
                                            IntrinsicCategory.INTEGER,
                                            IntrinsicCategory.REAL,
                                            IntrinsicCategory.LOGICAL,
                                            IntrinsicCategory.CHARACTER,
                                        ):
                                            continue
                                        if (
                                            (left_type.category is IntrinsicCategory.CHARACTER)
                                            != (right_type.category is IntrinsicCategory.CHARACTER)
                                            or (
                                                (left_type.category is IntrinsicCategory.LOGICAL)
                                                != (right_type.category is IntrinsicCategory.LOGICAL)
                                                and not (
                                                    {left_type.category, right_type.category}
                                                    == {IntrinsicCategory.LOGICAL, IntrinsicCategory.INTEGER}
                                                )
                                            )
                                        ):
                                            _emit_conf(CellKey(child_id, "R2", "assign_guard_type"), "E_TYPE",
                                                       "incompatible assignment types", guard=active, node_id=child_id)
                                    elif not (
                                        isinstance(left_type, UnlimitedPolymorphicTypeExpr)
                                        or (
                                            isinstance(left_type, DerivedTypeExpr)
                                            and isinstance(right_type, DerivedTypeExpr)
                                            and (
                                                left_type.type_id == right_type.type_id
                                                or any(
                                                    anc_dt.type_id == left_type.type_id
                                                    for _ag, anc_dt in builder.derived_type_ancestors(right_type.type_id, active)
                                                )
                                            )
                                        )
                                    ):
                                        _emit_conf(CellKey(child_id, "R2", "assign_guard_type"), "E_TYPE",
                                                   "incompatible assignment types", guard=active, node_id=child_id)
                            for left_guard, left_rank in assignment_ranks(tgt.node_id, lr):
                                for right_guard, right_rank in assignment_ranks(val.node_id, rr):
                                    active = arena.and_(stmt_guard, left_guard, right_guard)
                                    if (right_rank > 0 and left_rank != right_rank
                                            and arena.satisfiable(active) is not Proof.NO):
                                        _emit_conf(CellKey(child_id, "R3", "assign_guard_rank"), "E_TYPE",
                                                   "incompatible assignment array ranks", guard=active, node_id=child_id)
                            return
                        elif isinstance(lt, IntrinsicTypeExpr) and isinstance(rt, IntrinsicTypeExpr):
                            if (rhs_is_hollerith or rhs_is_char_lit_to_num) and lt.category in (
                                IntrinsicCategory.INTEGER,
                                IntrinsicCategory.REAL,
                                IntrinsicCategory.LOGICAL,
                                IntrinsicCategory.CHARACTER,
                            ):
                                pass
                            else:
                                ok_log = (
                                    (lt.category is IntrinsicCategory.LOGICAL)
                                    == (rt.category is IntrinsicCategory.LOGICAL)
                                    or {lt.category, rt.category}
                                    == {IntrinsicCategory.LOGICAL, IntrinsicCategory.INTEGER}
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
                                elif rr > 0 and lr != rr:
                                    _emit_conf(
                                        CellKey(child_id, "R3", "assign_rank"),
                                        "E_TYPE",
                                        f"incompatible assignment array ranks ({lr} = {rr})",
                                        node_id=child_id,
                                    )
                        elif not (
                            isinstance(lt, UnlimitedPolymorphicTypeExpr)
                            or (
                                isinstance(lt, DerivedTypeExpr)
                                and lt.type_id.defining_entity.kind is EntityKind.SYNTHETIC
                            )
                            or (
                                isinstance(lt, DerivedTypeExpr)
                                and isinstance(rt, DerivedTypeExpr)
                                and (
                                    lt.type_id == rt.type_id
                                    or any(
                                        anc_dt.type_id == lt.type_id
                                        for _ag, anc_dt in builder.derived_type_ancestors(rt.type_id, stmt_guard)
                                    )
                                )
                            )
                        ):
                            _emit_conf(
                                CellKey(child_id, "R2", "assign_type"),
                                "E_TYPE",
                                "incompatible derived-type assignment",
                                node_id=child_id,
                            )
                        elif rr > 0 and lr != rr:
                            _emit_conf(
                                CellKey(child_id, "R3", "assign_rank"),
                                "E_TYPE",
                                f"incompatible assignment array ranks ({lr} = {rr})",
                                node_id=child_id,
                            )
            elif tag == "IoStatement":
                for fld in stmt.fields:
                    for item in fld.items:
                        if isinstance(item, SourceChild):
                            solve_expr_fact(item.node_id, scope_id, local_types)
                        elif isinstance(item, SourceMappingValue):
                            for me in item.entries:
                                if isinstance(me.value, SourceChild):
                                    solve_expr_fact(me.value.node_id, scope_id, local_types)
            elif tag in ("Allocate", "Deallocate"):
                for item in source_field(stmt, "allocations"):
                    if isinstance(item, SourceMappingValue):
                        entries = {e.key: e.value for e in item.entries}
                        for key_n in ("target", "char_len"):
                            v = entries.get(key_n)
                            if isinstance(v, SourceChild):
                                solve_expr_fact(v.node_id, scope_id, local_types)
                        shp = entries.get("shape")
                        if isinstance(shp, SourceSequenceValue):
                            for sp in shp.items:
                                if isinstance(sp, SourceChild):
                                    solve_expr_fact(sp.node_id, scope_id, local_types)
                                elif isinstance(sp, SourceSequenceValue):
                                    for bd in sp.items:
                                        if isinstance(bd, SourceChild):
                                            solve_expr_fact(bd.node_id, scope_id, local_types)
                for fld_n in ("source", "mold", "length_selector"):
                    fv = source_single_field(stmt, fld_n)
                    if isinstance(fv, SourceChild):
                        solve_expr_fact(fv.node_id, scope_id, local_types)
                    elif isinstance(fv, SourceTypeSelectorSyntax):
                        ex = fv.expression
                        if isinstance(ex, SourceChild):
                            solve_expr_fact(ex.node_id, scope_id, local_types)
                        elif isinstance(ex, SourceSequenceValue) and ex.items and isinstance(ex.items[0], SourceChild):
                            solve_expr_fact(ex.items[0].node_id, scope_id, local_types)
            elif tag == "NullifyStmt":
                for item in source_field(stmt, "targets"):
                    if isinstance(item, SourceChild):
                        solve_expr_fact(item.node_id, scope_id, local_types)
            elif tag == "PointerAssignment":
                for fld_n in ("target", "value", "pointer_lower_bound"):
                    fv = source_single_field(stmt, fld_n)
                    if isinstance(fv, SourceChild):
                        solve_expr_fact(fv.node_id, scope_id, local_types)
            elif tag == "IfBlock":
                cond = source_single_field(stmt, "condition")
                if isinstance(cond, SourceChild):
                    ct = solve_expr_type(cond.node_id, scope_id, local_types)
                    condition_fact = builder.solved_expr(cond.node_id)
                    condition_types: tuple[GuardedCase[TypeExpr], ...] = (
                        condition_fact.guarded_type.cases if condition_fact and condition_fact.guarded_type else
                        (GuardedCase(builder.node_guard(child_id), ct, (stmt.origin,)),) if ct is not None else ())
                    if any((not isinstance(case.value, IntrinsicTypeExpr)
                            or case.value.category is not IntrinsicCategory.LOGICAL)
                           and arena.satisfiable(arena.and_(builder.node_guard(child_id), case.guard)) is not Proof.NO
                           for case in condition_types):
                        _emit_conf(
                            CellKey(child_id, "R2", "if_cond_type"),
                            "E_TYPE",
                            "IF condition must have LOGICAL type",
                            node_id=child_id,
                        )
                for item in source_field(stmt, "then_body"):
                    solve_stmt_field_value(scope_id, item, seen_stmts, local_types)
                for item in source_field(stmt, "else_if_blocks"):
                    solve_stmt_field_value(scope_id, item, seen_stmts, local_types)
                for item in source_field(stmt, "else_body"):
                    solve_stmt_field_value(scope_id, item, seen_stmts, local_types)
            elif tag == "DoLoop":
                if source_scalar_bool(stmt, "is_do_while", False):
                    wcond = source_single_field(stmt, "while_condition")
                    if isinstance(wcond, SourceChild):
                        wt = solve_expr_type(wcond.node_id, scope_id, local_types)
                        if wt is not None and wt.category is not IntrinsicCategory.LOGICAL:
                            _emit_conf(
                                CellKey(child_id, "R2", "do_while_cond"),
                                "E_TYPE",
                                "DO WHILE condition must have LOGICAL type",
                                node_id=child_id,
                            )
                else:
                    _maybe_record_do_concurrent_header(child_id, stmt)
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
                            bt = solve_expr_type(bfld.node_id, scope_id, local_types)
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
                    solve_stmt_field_value(scope_id, item, seen_stmts, local_types)
            elif tag == "SelectCase":
                expr_f = source_single_field(stmt, "expression")
                sel_t = solve_expr_type(expr_f.node_id, scope_id, local_types) if isinstance(expr_f, SourceChild) else None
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
                    solve_select_case_item(scope_id, case_item, sel_t, seen_stmts, local_types)
                for item in source_field(stmt, "default_body"):
                    solve_stmt_field_value(scope_id, item, seen_stmts, local_types)
            elif tag == "SelectType":
                sel_f = source_single_field(stmt, "selector")
                sel_fact = solve_expr_fact(sel_f.node_id, scope_id, local_types) if isinstance(sel_f, SourceChild) else None
                sel_rank_st = sel_fact[1] if sel_fact is not None else 0
                assoc_name_st = source_scalar_str(stmt, "name").strip().lower()
                if not assoc_name_st and isinstance(sel_f, SourceChild) and builder.has_source_node(sel_f.node_id):
                    snode_st = builder.source_node(sel_f.node_id)
                    if len(snode_st.node_id.structural_path) > 1 and snode_st.node_id.structural_path[1] == "Identifier":
                        assoc_name_st = source_scalar_str(snode_st, "name").strip().lower()
                sel_is_assumed_rank_st = False
                if isinstance(sel_f, SourceChild) and builder.has_source_node(sel_f.node_id):
                    sel_node_st = builder.source_node(sel_f.node_id)
                    sel_tag_st = (
                        str(sel_node_st.node_id.structural_path[1])
                        if len(sel_node_st.node_id.structural_path) > 1
                        else ""
                    )
                    if sel_tag_st == "Identifier":
                        sel_id_name = source_scalar_str(sel_node_st, "name").strip().lower()
                        if sel_id_name in dynamic_rank_locals:
                            sel_is_assumed_rank_st = True
                        else:
                            sel_ref_st = builder.ref_id_for_node(sel_f.node_id)
                            sel_bref_st = resolved_refs.get(sel_ref_st) if sel_ref_st is not None else None
                            if sel_bref_st is not None:
                                g_sel_st = builder.node_guard(sel_f.node_id)
                                for tc_st in sel_bref_st.targets.cases:
                                    if arena.satisfiable(arena.and_(g_sel_st, tc_st.guard)) is not Proof.NO:
                                        for bd_st in builder.bound_declarations(tc_st.value):
                                            for sc_st in bd_st.shape.cases:
                                                if (
                                                    isinstance(sc_st.value, ShapeSpec)
                                                    and any(fc.value is ShapeForm.ASSUMED_RANK for fc in sc_st.value.form.cases)
                                                ):
                                                    sel_is_assumed_rank_st = True
                                                    break

                def _solve_select_type_branch(item: object) -> None:
                    if isinstance(item, SourceMappingValue):
                        entries = {e.key: e.value for e in item.entries}
                        g_val = entries.get("guard")
                        b_val = entries.get("body")
                        br_locals = dict(local_types) if local_types is not None else {}
                        br_is_fixed_rank = False
                        br_keeps_assumed_rank = False
                        if isinstance(g_val, SourceMappingValue) and assoc_name_st:
                            g_entries = {ge.key: ge.value for ge in g_val.entries}
                            kind_v = g_entries.get("kind")
                            spec_v = g_entries.get("spec")
                            g_kind = (
                                str(kind_v.value).strip().lower()
                                if isinstance(kind_v, SourceScalarValue)
                                else ""
                            )
                            g_spec = (
                                str(spec_v.value).strip()
                                if isinstance(spec_v, SourceScalarValue) and spec_v.value
                                else ""
                            )
                            if g_kind in ("type_is", "class_is") and g_spec:
                                br_keeps_assumed_rank = sel_is_assumed_rank_st
                                br_t: TypeExpr | None = interface_type_str_to_expr(g_spec)
                                if br_t is None:
                                    dt_br = builder.resolve_derived_type_in_scope(
                                        scope_id, g_spec, builder.node_guard(child_id)
                                    )
                                    if dt_br is not None:
                                        br_t = DerivedTypeExpr(
                                            type_id=dt_br.type_id,
                                            polymorphic=(g_kind == "class_is"),
                                            parameters=(),
                                        )
                                if br_t is not None:
                                    br_locals[assoc_name_st] = (br_t, sel_rank_st)  # type: ignore[assignment]
                            elif g_kind == "rank" and sel_fact is not None:
                                br_is_fixed_rank = True
                                rank_v = g_entries.get("rank")
                                rank_i = (
                                    rank_v.value
                                    if isinstance(rank_v, SourceScalarValue) and isinstance(rank_v.value, int)
                                    else -1
                                )
                                br_locals[assoc_name_st] = (sel_fact[0], rank_i if rank_i >= 0 else 1)  # type: ignore[assignment]
                        if b_val is not None:
                            was_dyn_br = assoc_name_st in dynamic_rank_locals
                            if assoc_name_st and br_is_fixed_rank:
                                dynamic_rank_locals.discard(assoc_name_st)
                            elif assoc_name_st and br_keeps_assumed_rank:
                                dynamic_rank_locals.add(assoc_name_st)
                            try:
                                solve_stmt_field_value(scope_id, b_val, seen_stmts, br_locals or local_types)
                            finally:
                                if assoc_name_st:
                                    if was_dyn_br:
                                        dynamic_rank_locals.add(assoc_name_st)
                                    else:
                                        dynamic_rank_locals.discard(assoc_name_st)
                    elif isinstance(item, SourceSequenceValue):
                        for s in item.items:
                            _solve_select_type_branch(s)
                    elif isinstance(item, SourceChoice):
                        for alt in item.alternatives:
                            for s in alt.items:
                                _solve_select_type_branch(s)

                for br_item in source_field(stmt, "branches"):
                    _solve_select_type_branch(br_item)
                def_locals = dict(local_types) if local_types is not None else {}
                if assoc_name_st and sel_fact is not None and assoc_name_st not in def_locals:
                    def_locals[assoc_name_st] = sel_fact  # type: ignore[assignment]
                was_dyn_def = assoc_name_st in dynamic_rank_locals
                if assoc_name_st and sel_is_assumed_rank_st:
                    dynamic_rank_locals.add(assoc_name_st)
                try:
                    for def_item in source_field(stmt, "default_body"):
                        solve_stmt_field_value(scope_id, def_item, seen_stmts, def_locals or local_types)
                finally:
                    if assoc_name_st:
                        if was_dyn_def:
                            dynamic_rank_locals.add(assoc_name_st)
                        else:
                            dynamic_rank_locals.discard(assoc_name_st)
            elif tag == "WhereConstruct":
                _maybe_record_where_header(child_id, stmt)
                mask_f = source_single_field(stmt, "mask_expr")
                if isinstance(mask_f, SourceChild):
                    solve_expr_fact(mask_f.node_id, scope_id, local_types)
                for item in source_field(stmt, "body"):
                    solve_stmt_field_value(scope_id, item, seen_stmts, local_types)
                for ew_item in source_field(stmt, "elsewhere_body"):
                    if isinstance(ew_item, SourceSequenceValue) and len(ew_item.items) >= 2:
                        cond_v, body_v = ew_item.items[0], ew_item.items[1]
                        if isinstance(cond_v, SourceChild):
                            solve_expr_fact(cond_v.node_id, scope_id, local_types)
                        solve_stmt_field_value(scope_id, body_v, seen_stmts, local_types)
                    else:
                        solve_stmt_field_value(scope_id, ew_item, seen_stmts, local_types)
            elif tag == "ForallConstruct":
                _maybe_record_forall_header(child_id, stmt)
                fa_locals = dict(local_types) if local_types is not None else {}
                for idx_item in source_field(stmt, "indices"):
                    if isinstance(idx_item, SourceSequenceValue):
                        parts = idx_item.items
                        for part in parts[1:]:
                            if isinstance(part, SourceChild):
                                solve_expr_fact(part.node_id, scope_id, local_types)
                        if parts and isinstance(parts[0], SourceScalarValue) and isinstance(parts[0].value, str):
                            vname = parts[0].value.strip().lower()
                            if vname:
                                fa_locals[vname] = (make_intrinsic_type(IntrinsicCategory.INTEGER, None), 0)
                mask_f = source_single_field(stmt, "mask")
                if isinstance(mask_f, SourceChild):
                    solve_expr_fact(mask_f.node_id, scope_id, fa_locals)
                for item in source_field(stmt, "body"):
                    solve_stmt_field_value(scope_id, item, seen_stmts, fa_locals)
            elif tag == "AssociateConstruct":
                assoc_locals = dict(local_types) if local_types is not None else {}
                for assoc_item in source_field(stmt, "associations"):
                    if isinstance(assoc_item, SourceChild) and builder.has_source_node(assoc_item.node_id):
                        anode = builder.source_node(assoc_item.node_id)
                        aname = source_scalar_str(anode, "name").strip().lower()
                        tgt_f = source_single_field(anode, "target")
                        if aname and isinstance(tgt_f, SourceChild):
                            tf = solve_expr_fact(tgt_f.node_id, scope_id, local_types)
                            if tf is not None:
                                assoc_locals[aname] = tf  # type: ignore[assignment]
                for item in source_field(stmt, "body"):
                    solve_stmt_field_value(scope_id, item, seen_stmts, assoc_locals)
            elif tag == "BlockConstruct":
                blk_rec = next((b for b in builder.blocks() if b.block_node_id == child_id), None)
                blk_scope = blk_rec.block_scope if blk_rec is not None else scope_id
                for _b_sc_eid, b_arms in decls_by_key.items():
                    if _b_sc_eid[0] == blk_scope:
                        for b_arm in b_arms:
                            if not b_arm.is_parameter:
                                if b_arm.kind_selector_node is not None:
                                    solve_expr_fact(b_arm.kind_selector_node, blk_scope, local_types)
                                if b_arm.char_len_expr_node is not None:
                                    solve_expr_fact(b_arm.char_len_expr_node, blk_scope, local_types)
                                if b_arm.initializer_node is not None:
                                    solve_expr_type(b_arm.initializer_node, blk_scope, local_types)
                ub_items_blk = source_field(stmt, "unit_body")
                b_items_blk = ub_items_blk if ub_items_blk else source_field(stmt, "body")
                for b_item_blk in b_items_blk:
                    solve_stmt_field_value(blk_scope, b_item_blk, seen_stmts, local_types)
            elif tag == "OmpDirective":
                pass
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

        entities_by_scope: dict[ScopeID, list[BoundEntity]] = {}
        for _ent in builder.entities():
            if _ent.declarations:
                entities_by_scope.setdefault(_ent.entity_id.scope, []).append(_ent)
        for unit in builder.units():
            for decl_ent in entities_by_scope.get(unit.unit_scope, ()):
                d0 = decl_ent.declarations[0]
                for tc in d0.type.cases:
                    if (
                        isinstance(tc.value, IntrinsicTypeExpr)
                        and tc.value.category is IntrinsicCategory.CHARACTER
                        and isinstance(tc.value.character_length, SpecificationCharacterLength)
                    ):
                        solve_expr_fact(tc.value.character_length.expression_node, unit.unit_scope)
                for sc in d0.shape.cases:
                    if isinstance(sc.value, ShapeSpec):
                        for dim in sc.value.dimensions:
                            for dim_b in (dim.lower_expression, dim.upper_expression):
                                if isinstance(dim_b, BoundExpression):
                                    b_nid = (
                                        dim_b.source.node_id
                                        if hasattr(dim_b.source, "node_id")
                                        else dim_b.source
                                    )
                                    solve_expr_fact(b_nid, unit.unit_scope)
                if (
                    any(isinstance(tc.value, DerivedTypeExpr) for tc in d0.type.cases)
                    and any(rc.value.parameter for rc in d0.role.cases)
                ):
                    for ic in d0.initializer.cases:
                        if isinstance(ic.value, Initializer):
                            for init_n in ic.value.source_nodes:
                                solve_expr_fact(init_n, unit.unit_scope)

        for sf in builder.stmt_funcs():
            result_types = entity_type_gvs.get(sf.entity_id)
            if result_types is None or not result_types.cases:
                _emit_conf(CellKey(sf.stmt_node_id, "R4", "stmt_func_result"), "E_UNBOUND",
                           f"statement function '{sf.name}' has no result type", node_id=sf.stmt_node_id)
                continue
            shape = evaluator.entity_shapes.get(sf.entity_id)
            if shape and any(isinstance(case.value, ShapeSpec)
                             and arena.satisfiable(arena.and_(sf.guard, case.guard)) is not Proof.NO
                             for case in shape.cases):
                _emit_conf(CellKey(sf.stmt_node_id, "R4", "stmt_func_result_shape"), "E_CONFLICT",
                           "statement-function result must be scalar", node_id=sf.stmt_node_id)
                continue
            local_types: dict[str, tuple[IntrinsicTypeExpr, int]] = {}
            for dummy_name, dummy_entity in zip(sf.dummy_names, sf.dummy_entities):
                dummy_types = entity_type_gvs.get(dummy_entity)
                if dummy_types is None or not dummy_types.cases:
                    _emit_conf(CellKey(sf.stmt_node_id, "R4", "stmt_func_dummy"), "E_UNBOUND",
                               f"statement-function dummy '{dummy_name}' has no type", node_id=sf.stmt_node_id)
                    continue
                dummy_type = next(
                    (c.value for c in dummy_types.cases if arena.satisfiable(arena.and_(sf.guard, c.guard)) is not Proof.NO),
                    None,
                )
                if isinstance(dummy_type, IntrinsicTypeExpr):
                    local_types[dummy_name] = (dummy_type, 0)
            body_fact = solve_expr_fact(sf.body_node_id, sf.scope_id, local_types)
            if body_fact is None:
                continue
            body_type, body_rank = body_fact
            solved_body = builder.solved_expr(sf.body_node_id)
            body_types: tuple[GuardedCase[TypeExpr], ...] = (
                solved_body.guarded_type.cases if solved_body and solved_body.guarded_type else
                (GuardedCase(sf.guard, body_type, (sf.origin,)),))
            body_ranks = (solved_body.guarded_rank.cases if solved_body and solved_body.guarded_rank else
                          (GuardedCase(sf.guard, body_rank, (sf.origin,)),))
            for rank_case in body_ranks:
                if rank_case.value and arena.satisfiable(arena.and_(sf.guard, rank_case.guard)) is not Proof.NO:
                    _emit_conf(CellKey(sf.stmt_node_id, "R4", "stmt_func_body_rank"), "E_TYPE",
                               "statement-function body must be scalar", guard=rank_case.guard,
                               node_id=sf.body_node_id)
            for body_case in body_types:
                for result_case in result_types.cases:
                    active = arena.and_(sf.guard, body_case.guard, result_case.guard)
                    if arena.satisfiable(active) is Proof.NO:
                        continue
                    left, right = body_case.value, result_case.value
                    compatible = (isinstance(left, IntrinsicTypeExpr) and isinstance(right, IntrinsicTypeExpr)
                                  and (left.category is IntrinsicCategory.CHARACTER)
                                  == (right.category is IntrinsicCategory.CHARACTER)
                                  and (left.category is IntrinsicCategory.LOGICAL)
                                  == (right.category is IntrinsicCategory.LOGICAL))
                    if not compatible:
                        _emit_conf(CellKey(sf.stmt_node_id, "R4", "stmt_func_body_type"), "E_TYPE",
                                   "statement-function body must be compatible with its result",
                                   guard=active, node_id=sf.body_node_id)

        for arms in decls_by_key.values():
            for arm in arms:
                arm_unit = units_by_scope.get(arm.scope_id)
                if arm_unit is not None and arm.var_name in arm_unit.dummy_names:
                    for dim_spec in arm.dim_specs:
                        for bound in (dim_spec.lower_node, dim_spec.upper_node):
                            if bound is None:
                                continue
                            fact = solve_expr_fact(bound, arm.scope_id)
                            if fact is not None and (fact[0].category is not IntrinsicCategory.INTEGER
                                                     or fact[1] != 0):
                                _emit_conf(
                                    CellKey(bound, "R3", "dim_bound_rank"), "E_TYPE",
                                    f"array dimension bound for '{arm.var_name}' must be scalar INTEGER",
                                    node_id=bound,
                                )
                if arm.initializer_node is not None and (
                    not arm.is_parameter
                    or (
                        builder.has_source_node(arm.initializer_node)
                        and source_scalar_str(builder.source_node(arm.initializer_node), "base_name").strip().upper() == "TRANSFER"
                    )
                ):
                    solve_expr_type(arm.initializer_node, arm.scope_id)

        for dt in builder.derived_types():
            for mem in dt.members:
                if mem.initializer_node is not None:
                    mf = solve_expr_fact(mem.initializer_node, dt.scope_id)
                    if mf is not None and (
                        mf[1] == 0
                        or (
                            builder.has_source_node(mem.initializer_node)
                            and source_scalar_str(builder.source_node(mem.initializer_node), "base_name").strip().upper() == "TRANSFER"
                        )
                    ):
                        m_const_cases = evaluator.eval_const_under_guard(
                            mem.initializer_node, dt.scope_id, mem.guard
                        )
                        m_cval = unique_const_if_covered(arena, mem.guard, m_const_cases)
                        if m_cval is not None:
                            builder.set_solved_expr(
                                SolvedExprFact(
                                    mem.initializer_node,
                                    mem.guard,
                                    mf[0],
                                    m_cval,
                                    rank=mf[1],
                                )
                            )

        for unit in builder.units():
            if builder.is_external_file(unit.unit_node_id.origin.file_id):
                continue
            unit_node = builder.source_node(unit.unit_node_id)
            seen_stmts: set[NodeID] = set()
            for phase, child_id in iter_unit_body_nodes(builder, unit_node):
                if phase not in (SourceUnitBodyPhase.EXECUTION, SourceUnitBodyPhase.GUARDED):
                    if phase is SourceUnitBodyPhase.SPECIFICATION and builder.has_source_node(child_id):
                        spec_node = builder.source_node(child_id)
                        spec_sp = spec_node.node_id.structural_path
                        if not (
                            len(spec_sp) > 1
                            and str(spec_sp[1]) == "DataStmt"
                            and is_assignment_shaped_data_stmt(spec_node)
                        ):
                            continue
                    else:
                        continue
                solve_stmt_node(unit.unit_scope, child_id, seen_stmts)

        for unit in builder.units():
            if unit.proc_entity_id is not None:
                builder.add_entity(BoundEntity(entity_id=unit.proc_entity_id, declarations=()))
            for ent in unit.entries:
                builder.add_entity(BoundEntity(entity_id=ent.proc_entity_id, declarations=()))

        known_entities = {entity.entity_id for entity in builder.entities()}
        for spec in builder.intrinsic_module_entities():
            if spec.entity_id not in known_entities:
                builder.add_entity(BoundEntity(entity_id=spec.entity_id, declarations=()))
                known_entities.add(spec.entity_id)

        # An untyped EXTERNAL used only as a subroutine has identity and
        # linkage but no data type or storage declaration.
        for arms in raw_decls_by_key.values():
            for arm in arms:
                if (arm.is_external or arm.is_intrinsic or arm.is_procedure) and arm.entity_id not in known_entities:
                    builder.add_entity(BoundEntity(entity_id=arm.entity_id, declarations=()))
                    known_entities.add(arm.entity_id)

        for eqrec in builder.equivalence_groups():
            for eqit in eqrec.items:
                eq_nids: list[NodeID] = [
                    iv for iv in eqit.index_values if isinstance(iv, NodeID)
                ]
                if isinstance(eqit.substr_start, NodeID):
                    eq_nids.append(eqit.substr_start)
                if isinstance(eqit.substr_end, NodeID):
                    eq_nids.append(eqit.substr_end)
                for eq_nid in eq_nids:
                    eq_fact = solve_expr_fact(eq_nid, eqrec.scope_id)
                    if eq_fact is not None and eq_fact[1] == 0:
                        eq_const_cases = evaluator.eval_const_under_guard(
                            eq_nid, eqrec.scope_id, eqrec.guard
                        )
                        eq_cval = unique_const_if_covered(arena, eqrec.guard, eq_const_cases)
                        if eq_cval is not None:
                            builder.set_solved_expr(
                                SolvedExprFact(
                                    eq_nid,
                                    eqrec.guard,
                                    eq_fact[0],
                                    eq_cval,
                                    rank=0,
                                )
                            )

        for scope_id in builder.scopes():
            solve_scope_data_statements(builder, arena, scope_id, evaluator, dc)

        for domain_name in ("entities", "references", "types", "values"):
            builder.freeze_domain(domain_name, stage_name="semantic-solve", completed_pass=self.name)
        ctx.solved_program = StageToken(
            "semantic-solve", self.name, ("entities", "references", "types", "values")
        )
        if dc.has_errors:
            return PassResult.failure(dc, partial_output=input_data)
        return PassResult.success(input_data, diagnostics=dc)
