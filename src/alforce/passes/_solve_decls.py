"""Declaration, shape, parameter SCC, derived-type, and reference solving."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from alforce.hir.bound_program import BoundEntity
from alforce.hir.associations import AssociationStepKind
from alforce.hir.guards import Proof
from alforce.hir.semantic_builder import (
    CellKey,
    CollectedDeclArm,
    CollectedDerivedTypeRecord,
    SolvedExprFact,
    SourceDimSpec,
    interface_type_str_to_expr,
    make_guarded_value,
    normalize_derived_type_spelling,
    source_field,
    source_scalar_str,
    source_single_field,
)
from alforce.hir.semantic_plans import (
    BoundDeclaration,
    BoundExpression,
    DimensionPlan,
    Initializer,
    NoBoundExpression,
    NoInitializer,
    NoShape,
    NoStorage,
    ShapeForm,
    ShapeSpec,
    ShapeState,
    StorageBinding,
)
from alforce.hir.semantic_values import (
    AssumedCharacterLength,
    AssumedTypeExpr,
    BoundReference,
    ConfigDomainStatus,
    BuildConstantExpression,
    CoverageEvidenceKind,
    DefaultKind,
    DeferredCharacterLength,
    DerivedTypeExpr,
    EntityID,
    EntityKind,
    GuardedCase,
    GuardedValue,
    GuardID,
    IntentMode,
    IntrinsicCategory,
    IntrinsicTypeExpr,
    SpecificationCharacterLength,
    NoPlan,
    NodeID,
    OperationID,
    OperationKind,
    OriginID,
    ParameterValue,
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
from alforce.hir.source_model import (
    SOURCE_CONSTRUCT_BODY_FIELDS,
    GuardedExpressionActual,
    SourceActual,
    SourceChild,
    SourceChoice,
    SourceMappingValue,
    SourceSequenceValue,
)
from alforce.kind_defaults import KIND_DOUBLE
from alforce.passes.scope_collect import iter_unit_body_nodes
from alforce.passes.solve_array_const import coerce_const_for_decl
from alforce.passes.solve_const import (
    ALLOWED_KINDS,
    GuardConstEvaluator,
    collect_node_ref_names,
    effective_width,
    extract_call_actuals,
    intrinsic_category,
    make_intrinsic_type,
    unique_const_if_covered,
)
from alforce.passes._solve_state import (
    SemanticSolveState,
    _implicit_spec_for_name,
    _split_iface_ret_spec,
)


def solve_declarations_and_refs(state: SemanticSolveState) -> None:
    """Solve declarations, shapes, parameter SCCs, derived types, and references."""
    dc = state.dc
    builder = state.builder
    arena = state.arena
    int_w = state.int_w
    real_w = state.real_w
    _scope_invalid_guard = state.scope_invalid_guard
    _guard_in_input_missing_subdomain = state.guard_in_input_missing_subdomain
    _narrow_conflict_to_valid_domain = state.narrow_conflict_to_valid_domain
    _emit_unsup = state.emit_unsup
    _emit_conf = state.emit_conf
    _accept_invalid_guard = state.accept_invalid_guard
    input_missing_by_scope = state.input_missing_by_scope
    for _im_rec in builder.invalid_subdomains():
        if _im_rec.status is ConfigDomainStatus.INPUT_MISSING:
            input_missing_by_scope.setdefault(_im_rec.scope_id, []).append(_im_rec.guard)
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
                    (
                        vt,
                        kw,
                        clen_imp,
                        clen_name_imp,
                        clen_inq_imp,
                        clen_en_imp,
                        clen_assumed_imp,
                    ) = _implicit_spec_for_name(builder, scope_id, name, a.guard)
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
                                char_len_is_assumed=clen_assumed_imp,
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
                imp_none_g = builder.implicit_none_guard(scope_id, name)
                imp_ok_g = arena.and_(uncov, arena.not_(imp_none_g))
                imp_bad_g = arena.and_(uncov, imp_none_g)
                if arena.satisfiable(imp_bad_g) is not Proof.NO:
                    dc.error("E_UNBOUND", f"attributes of '{name}' have no type covering their guard")
                if arena.satisfiable(imp_ok_g) is not Proof.NO:
                    (
                        vt,
                        kw,
                        clen_imp,
                        clen_name_imp,
                        clen_inq_imp,
                        clen_en_imp,
                        clen_assumed_imp,
                    ) = _implicit_spec_for_name(builder, scope_id, name, imp_ok_g)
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
                            char_len_is_assumed=clen_assumed_imp,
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

    def _collect_arm_ref_names(
        target_set: set[str],
        *,
        initializer_node: NodeID | None,
        kind_selector_node: NodeID | None,
        kind_name: str,
        char_len_name: str,
        char_len_expr_node: NodeID | None,
        dim_specs: tuple[SourceDimSpec, ...],
    ) -> None:
        if initializer_node is not None:
            collect_node_ref_names(builder, initializer_node, target_set)
        if kind_selector_node is not None:
            collect_node_ref_names(builder, kind_selector_node, target_set)
        if kind_name:
            target_set.add(kind_name)
        if char_len_name:
            target_set.add(char_len_name)
        if char_len_expr_node is not None:
            collect_node_ref_names(builder, char_len_expr_node, target_set)
        for ds in dim_specs:
            _collect_dim_spec_refs(ds, target_set)

    def _derived_type_name_from_var_type(var_type: str) -> str:
        norm = normalize_derived_type_spelling(var_type or "")
        upper = norm.upper()
        if upper.startswith(("TYPE(", "CLASS(")) and norm.endswith(")"):
            return norm[norm.find("(") + 1 : norm.rfind(")")].strip()
        return ""

    for (scope_id, _name), eid in param_entities_by_key.items():
        raw_deps: set[str] = set()
        for arm in arms_by_entity[eid]:
            _collect_arm_ref_names(
                raw_deps,
                initializer_node=arm.initializer_node,
                kind_selector_node=arm.kind_selector_node,
                kind_name=arm.kind_name,
                char_len_name=arm.char_len_name,
                char_len_expr_node=arm.char_len_expr_node,
                dim_specs=arm.dim_specs,
            )
        eid_guard = arena.or_(*(a.guard for a in arms_by_entity[eid]))
        dep_key = CellKey(eid, "R2", "param_value")

        # A constant expression may reach a parameter indirectly: through a
        # derived-type constant or constructor, whose component default
        # initializers are evaluated in the type's defining scope.  Collect
        # those parameter references transitively so evaluation order does not
        # depend on the order the source files are handed to the compiler.
        pending_refs: list[tuple[ScopeID, GuardID, frozenset[str]]] = [
            (scope_id, eid_guard, frozenset(_expand_dep_names(scope_id, raw_deps)))
        ]
        pending_types: list[tuple[CollectedDerivedTypeRecord, GuardID]] = []
        seen_refs: set[tuple[ScopeID, str, GuardID]] = set()
        seen_types: set[tuple[TypeID, GuardID]] = set()

        def _enqueue_derived_type(dt: CollectedDerivedTypeRecord, guard: GuardID) -> None:
            if (dt.type_id, guard) in seen_types or arena.satisfiable(guard) is Proof.NO:
                return
            seen_types.add((dt.type_id, guard))
            pending_types.append((dt, guard))

        while pending_refs or pending_types:
            while pending_refs:
                cur_scope, cur_guard, dep_names = pending_refs.pop()
                for dep_name in dep_names:
                    if (cur_scope, dep_name, cur_guard) in seen_refs:
                        continue
                    seen_refs.add((cur_scope, dep_name, cur_guard))
                    res = builder.resolve_name_in_scope(cur_scope, dep_name, cur_guard)
                    for rc in res.cases:
                        if rc.entity_id != eid and CellKey(rc.entity_id, "R2", "param_value") in builder._cells:
                            builder.add_dependency(dep_key, CellKey(rc.entity_id, "R2", "param_value"))
                        dt_direct = builder.derived_type_for_entity(rc.entity_id)
                        if dt_direct is not None:
                            _enqueue_derived_type(dt_direct, arena.and_(cur_guard, rc.guard))
                            continue
                        ent_scope = rc.entity_id.scope
                        ent_name = builder.entity_name(rc.entity_id).lower()
                        for ent_arm in builder.decl_arms_for_key(ent_scope, ent_name):
                            dt_inner = _derived_type_name_from_var_type(ent_arm.var_type)
                            if not dt_inner:
                                continue
                            dt_matches = builder.resolve_derived_types_in_scope(
                                ent_scope, dt_inner, arena.and_(cur_guard, ent_arm.guard)
                            )
                            if not dt_matches:
                                dt_matches = builder.resolve_derived_types_in_scope(cur_scope, dt_inner, cur_guard)
                            for dt_g, dt_ent in dt_matches:
                                _enqueue_derived_type(dt_ent, dt_g)
            while pending_types:
                dt, dt_guard = pending_types.pop()
                dt_chain: list[tuple[GuardID, CollectedDerivedTypeRecord]] = [(dt_guard, dt)]
                dt_chain.extend(builder.derived_type_ancestors(dt.type_id, dt_guard))
                for chain_guard, rec in dt_chain:
                    for mem in rec.members:
                        if mem.is_procedure:
                            continue
                        mem_guard = arena.and_(chain_guard, mem.guard)
                        member_refs: set[str] = set()
                        _collect_arm_ref_names(
                            member_refs,
                            initializer_node=mem.initializer_node,
                            kind_selector_node=mem.kind_selector_node,
                            kind_name=mem.kind_name,
                            char_len_name=mem.char_len_name,
                            char_len_expr_node=mem.char_len_expr_node,
                            dim_specs=mem.dim_specs,
                        )
                        if member_refs:
                            pending_refs.append(
                                (rec.scope_id, mem_guard, frozenset(_expand_dep_names(rec.scope_id, member_refs)))
                            )
                        mem_dt_inner = _derived_type_name_from_var_type(mem.var_type)
                        if mem_dt_inner:
                            for nested_g, nested_dt in builder.resolve_derived_types_in_scope(rec.scope_id, mem_dt_inner, mem_guard):
                                _enqueue_derived_type(nested_dt, nested_g)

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
        if stag in SOURCE_CONSTRUCT_BODY_FIELDS:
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

    def _eval_dim_bound_cases(
        bnode: NodeID | None,
        bsc: int | str | None,
        arm: CollectedDeclArm,
        active_g: GuardID,
        *,
        requires_static_shape: bool = False,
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
            scope_inv = _scope_invalid_guard(arm.scope_id)

            def _eval_macro_vals(rem_g: GuardID) -> list[tuple[GuardID, tuple[OriginID, ...]]]:
                return [
                    (vg, vp)
                    for vg, vv, vp in evaluator.eval_parameter_initializer(
                        bnode, arm.scope_id, rem_g, allow_macro_operand=True
                    )
                    if isinstance(vv, BuildConstantExpression)
                ]

            if requires_static_shape:
                eff_cov = arena.or_(cov, scope_inv)
                if arena.implies(active_g, eff_cov) is Proof.YES:
                    return int_vals
                remaining = arena.and_(active_g, arena.not_(eff_cov))
                macro_vals = _eval_macro_vals(remaining)
                if macro_vals:
                    macro_cov = arena.or_(eff_cov, *(vg for vg, _vp in macro_vals))
                    macro_g = arena.or_(*(vg for vg, _vp in macro_vals))
                    if arena.implies(active_g, macro_cov) is Proof.YES and _accept_invalid_guard(
                        arm.scope_id,
                        arm.entity_id.declaration_node,
                        macro_g,
                        f"array dimension bound for '{arm.var_name}' has unexpanded macro operand in static-storage declaration",
                    ):
                        return int_vals
                if _guard_in_input_missing_subdomain(arm.scope_id, active_g):
                    return []
                _emit_unsup(
                    CellKey(bnode, "R3", "dim_bound"),
                    "R3",
                    f"array dimension bound for '{arm.var_name}' is not a constant INTEGER expression in M5.d",
                    bnode,
                )
                return []

            if arena.implies(active_g, cov) is Proof.YES:
                return int_vals
            remaining = arena.and_(active_g, arena.not_(cov))
            macro_vals = _eval_macro_vals(remaining)
            if macro_vals:
                macro_cov = arena.or_(cov, *(vg for vg, _vp in macro_vals))
                if arena.implies(active_g, macro_cov) is Proof.YES:
                    return [*int_vals, *((vg, None, vp) for vg, vp in macro_vals)]
                remaining = arena.and_(active_g, arena.not_(macro_cov))
            if (is_dummy or arm.scope_id.kind in (ScopeKind.PROCEDURE, ScopeKind.BLOCK)) and tcases:
                t_cov = arena.or_(*(tg for tg, _tt, _tp in tcases))
                dyn_g = arena.and_(remaining, t_cov)
                uncov_after_dyn = arena.and_(remaining, arena.not_(t_cov))
                if (
                    arena.satisfiable(uncov_after_dyn) is Proof.NO
                    or arena.implies(uncov_after_dyn, scope_inv) is Proof.YES
                ):
                    out_cases = [*int_vals, *((vg, None, vp) for vg, vp in macro_vals)]
                    if arena.satisfiable(dyn_g) is not Proof.NO:
                        out_cases.append((dyn_g, None, (arm.origin,)))
                    return out_cases
                return [
                    *int_vals,
                    *((vg, None, vp) for vg, vp in macro_vals),
                    (remaining, None, (arm.origin,)),
                ]
            if arena.implies(remaining, scope_inv) is Proof.YES:
                return [*int_vals, *((vg, None, vp) for vg, vp in macro_vals)]
            if _guard_in_input_missing_subdomain(arm.scope_id, active_g):
                return []
            _emit_unsup(
                CellKey(bnode, "R3", "dim_bound"),
                "R3",
                f"array dimension bound for '{arm.var_name}' is not a constant INTEGER expression in M5.d",
                bnode,
            )
            return []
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
        *,
        requires_static_shape: bool = False,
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
                p_shapes = evaluator.eval_const_array_shape_under_guard(arm.initializer_node, arm.scope_id, arm.guard)
                if p_shapes:
                    implied_param_shape = p_shapes[0][1]

            for d_idx, dspec in enumerate(arm.dim_specs):
                lower_scalar = dspec.lower_scalar
                if dspec.form_hint in ("assumed_shape", "deferred", "assumed_size", "assumed_rank") and dspec.lower_node is None and lower_scalar is None:
                    lower_scalar = 1
                arm_static_shape = requires_static_shape and not (arm.is_allocatable or arm.is_pointer)
                lbs = _eval_dim_bound_cases(
                    dspec.lower_node, lower_scalar, arm, arm.guard,
                    requires_static_shape=arm_static_shape,
                )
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
                    ubs = _eval_dim_bound_cases(
                        dspec.upper_node, dspec.upper_scalar, arm, arm.guard,
                        requires_static_shape=arm_static_shape,
                    )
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
                    node_id=key.subject.declaration_node if isinstance(key.subject, EntityID) else None,
                )
            return
        key = scc_group[0]
        eid = key.subject
        if not isinstance(eid, EntityID):
            return
        arms = arms_by_entity[eid]
        # A build-supplied macro literal is representable when exactly one arm
        # is the externally-supplied side and at least one sibling arm was
        # spelled by the source and therefore folds.  That covers both the
        # two-way ``#if !defined M / #define M v / #endif`` choice and the
        # three-way ppf.h idiom (inner ``#if defined C / #define M 1 / #else /
        # #define M 0 / #endif`` under an outer ``#if !defined M``); lowering
        # emits the latter through the source ``#if``/``#else`` group its
        # guard already belongs to.  An initializer whose every arm spells a
        # macro (a compound expression over two macros) has no source side to
        # fold, so it stays unsupported exactly as before the macro-arm
        # exemption existed.
        macro_arms = [a for a in arms if a.macro_arm_name]
        macro_initializer_supported = (
            sum(1 for a in macro_arms if a.macro_arm_external) == 1
            and sum(1 for a in macro_arms if not a.macro_arm_external) >= 1
        )
        shape_gv = _solve_entity_shape(eid, arms[0].var_name, arms, requires_static_shape=True)
        evaluator.entity_shapes[eid] = shape_gv

        cases: list[GuardedCase[ParameterValue]] = []
        for arm in arms:
            if not arm.is_parameter or arm.initializer_node is None:
                continue
            if normalize_derived_type_spelling(arm.var_type).upper().startswith("TYPE("):
                continue
            values = evaluator.eval_parameter_initializer(
                arm.initializer_node, arm.scope_id, arm.guard,
                allow_macro_operand=arm.macro_arm_external and macro_initializer_supported,
            )
            covered_arm = arena.or_(*(g for g, _v, _p in values))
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
            for fg, fval, fprov in values:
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
                        if isinstance(fval, BuildConstantExpression):
                            cases.append(GuardedCase(ig, fval, (*fprov, *sc.provenance, *tp)))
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
            grouped: dict[tuple[type, Any], list[GuardedCase[ParameterValue]]] = {}
            unhashable: list[GuardedCase[ParameterValue]] = []
            for c in cases:
                try:
                    vkey = (type(c.value), c.value)
                    hash(vkey)
                except TypeError:
                    unhashable.append(c)
                    continue
                grouped.setdefault(vkey, []).append(c)
            if len(grouped) < len(cases) - len(unhashable):
                merged_cases: list[GuardedCase[ParameterValue]] = []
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
                    node_id=eid.declaration_node,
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

    def _fold_bind_name(expr_node: NodeID, scope_id: ScopeID, active_guard: GuardID) -> str | None:
        if not builder.has_source_node(expr_node):
            return None
        expr_guard = arena.and_(active_guard, builder.node_guard(expr_node))
        if arena.satisfiable(expr_guard) is Proof.NO:
            return None
        cases = evaluator.eval_const_under_guard(expr_node, scope_id, expr_guard)
        str_cases = [(g, v, p) for g, v, p in cases if isinstance(v, str)]
        val = unique_const_if_covered(arena, expr_guard, str_cases)
        return val if isinstance(val, str) else None

    for unit in builder.units():
        expr_node = unit.bind_c_name_expr_node
        if expr_node is None:
            continue
        label = _fold_bind_name(expr_node, unit.unit_scope, builder.node_guard(unit.unit_node_id))
        if label is None or label == unit.bind_c_name:
            continue
        new_unit = replace(unit, bind_c_name=label)
        builder.replace_unit(new_unit)
        if units_by_scope.get(unit.unit_scope) is unit:
            units_by_scope[unit.unit_scope] = new_unit
        if unit.proc_entity_id is not None:
            if proc_units_by_eid.get(unit.proc_entity_id) is unit:
                proc_units_by_eid[unit.proc_entity_id] = new_unit
            parent_key = (unit.parent_scope, unit.name)
            if proc_units_by_parent_name.get(parent_key) is unit:
                proc_units_by_parent_name[parent_key] = new_unit

    for iface_rec in builder.all_interfaces():
        changed = False
        new_entries = []
        for iface_ent in iface_rec.entries:
            ent_expr = iface_ent.bind_c_name_expr_node
            if ent_expr is None:
                new_entries.append(iface_ent)
                continue
            label = _fold_bind_name(ent_expr, iface_ent.scope_id, iface_ent.guard)
            if label is not None and label != iface_ent.bind_c_name:
                new_entries.append(replace(iface_ent, bind_c_name=label))
                changed = True
            else:
                new_entries.append(iface_ent)
        if changed:
            builder.replace_interface_record(replace(iface_rec, entries=tuple(new_entries)))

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

    def _resolve_derived_type_expr_cases(
        scope_id: ScopeID,
        var_type: str,
        guard: GuardID,
        node_id: NodeID,
    ) -> list[tuple[GuardID, TypeExpr]]:
        norm = normalize_derived_type_spelling(var_type)
        upper = norm.upper()
        if upper == "TYPE(*)":
            return [(guard, AssumedTypeExpr())]
        if upper == "CLASS(*)":
            return [(guard, UnlimitedPolymorphicTypeExpr())]
        is_poly = upper.startswith("CLASS(")
        cases: list[tuple[GuardID, TypeExpr]] = []
        covered = arena.false()
        if (upper.startswith("TYPE(") or is_poly) and norm.endswith(")"):
            inner = norm[5:-1].strip() if upper.startswith("TYPE(") else norm[6:-1].strip()
            if not is_poly:
                res_ct = builder.resolve_name_in_scope(scope_id, inner.lower(), guard)
                for rc in res_ct.cases:
                    im_ct = builder.intrinsic_module_entity(rc.entity_id)
                    if im_ct is not None and im_ct.kind_category == "intrinsic_type":
                        cg = arena.and_(guard, rc.guard)
                        if arena.satisfiable(cg) is not Proof.NO:
                            cases.append((
                                cg,
                                DerivedTypeExpr(
                                    type_id=TypeID(defining_entity=rc.entity_id, declaration_node=rc.entity_id.declaration_node),
                                    polymorphic=False,
                                    parameters=(),
                                ),
                            ))
                            covered = arena.or_(covered, cg)
            rem_dt = arena.and_(guard, arena.not_(covered)) if covered != arena.false() else guard
            if arena.satisfiable(rem_dt) is not Proof.NO:
                for dt_g, dt_rec in builder.resolve_derived_types_in_scope(scope_id, inner, rem_dt):
                    cases.append((
                        dt_g,
                        DerivedTypeExpr(
                            type_id=dt_rec.type_id,
                            polymorphic=is_poly,
                            parameters=(),
                        ),
                    ))
                    covered = arena.or_(covered, dt_g)
        rem = arena.and_(guard, arena.not_(covered)) if covered != arena.false() else guard
        if arena.satisfiable(rem) is not Proof.NO and not _guard_in_input_missing_subdomain(scope_id, rem):
            if cases and _accept_invalid_guard(
                scope_id,
                node_id,
                rem,
                f"derived type '{var_type}' is unavailable in uncovered configuration branch",
            ):
                return cases
            _emit_conf(
                CellKey(node_id, "R2", "derived_type"),
                "E_UNBOUND",
                f"derived type '{var_type}' could not be resolved",
                guard=rem,
                node_id=node_id,
            )
        return cases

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
            from alforce.intrinsics import FORTRAN_INTRINSIC_TO_C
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
        if (
            arm.is_procedure
            and arm.procedure_interface
            and not arm.procedure_interface.startswith("__type__:")
        ):
            from alforce.hir.semantic_builder import interface_type_str_to_expr_cases

            ip_matches = builder.find_interface_procs_with_guards(
                scope_id, arm.procedure_interface, arm.guard, include_module_procedures=True
            )
            ip_match = ip_matches[0][1] if ip_matches else builder.find_interface_proc(scope_id, arm.procedure_interface)
            if ip_match is not None and ip_match.return_type:
                ip_ret_cases = interface_type_str_to_expr_cases(
                    ip_match.return_type,
                    char_len=ip_match.return_length,
                    builder=builder,
                    scope_id=ip_match.scope_id,
                    guard=arm.guard,
                    iface_uses=ip_match.uses,
                )
                if ip_ret_cases:
                    return [GuardedCase(g, t, (arm.origin,)) for g, t in ip_ret_cases]
        norm_vt = normalize_derived_type_spelling(arm.var_type)
        if norm_vt.upper().startswith(("TYPE(", "CLASS(")):
            is_arm_poly = getattr(arm, "is_polymorphic", False)
            if is_arm_poly and norm_vt.upper() in ("TYPE(*)", "CLASS(*)"):
                return [GuardedCase(arm.guard, UnlimitedPolymorphicTypeExpr(), (arm.origin,))]
            dt_cases = _resolve_derived_type_expr_cases(scope_id, norm_vt, arm.guard, arm.decl_node_id)
            if dt_cases:
                return [
                    GuardedCase(
                        cg,
                        (replace(dt_e, polymorphic=True) if is_arm_poly and isinstance(dt_e, DerivedTypeExpr) and not dt_e.polymorphic else dt_e),
                        (arm.origin,),
                    )
                    for cg, dt_e in dt_cases
                ]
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
            # A single selector value applies throughout the declaration
            # when the only remaining builds already invalidate the selector.
            # Check this before kind validation: an unsupported value then
            # invalidates the whole arm, including its storage and ABI plans.
            if len(kvals) == 1:
                kg, uniform_kind, provenance = kvals[0]
                invalid = builder.invalid_guard_for_node(arm.kind_selector_node)
                if invalid != arena.false() and arena.implies(
                    arm.guard, arena.or_(kg, invalid)
                ) is Proof.YES:
                    kvals = [(arm.guard, uniform_kind, provenance)]
            bad_k = False
            for kg, kv, kprov in kvals:
                if not isinstance(kv, int) or isinstance(kv, bool) or kv not in ALLOWED_KINDS[cat]:
                    reason = f"unsupported kind selector value {kv!r} for {cat.name}"
                    if _accept_invalid_guard(
                        arm.scope_id, arm.entity_id.declaration_node, kg, reason
                    ):
                        # Illegal only in this build configuration; the valid
                        # sibling arms still define the entity there.  The
                        # record is anchored on the entity's declaration node
                        # so layout and seal can excuse this arm for *this*
                        # entity, not merely for the selector expression.
                        bad_k = True
                        continue
                    _emit_unsup(
                        CellKey(arm.kind_selector_node, "R2", "kind"),
                        "R2",
                        reason,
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
                    reason = f"unsupported kind value {kv!r} for {cat.name}"
                    if _accept_invalid_guard(
                        arm.scope_id, arm.entity_id.declaration_node, kg, reason
                    ):
                        continue
                    _emit_unsup(
                        CellKey(arm.decl_node_id, "R2", "kind"),
                        "R2",
                        reason,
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
            eff_covered_l = arena.or_(covered_l, _scope_invalid_guard(scope_id))
            if arena.implies(arm.guard, eff_covered_l) is not Proof.YES:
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
                excused_macro_len = False
                if arm.char_len_expr_node is not None:
                    rem_l = arena.and_(arm.guard, arena.not_(eff_covered_l))
                    macro_len_vals = [
                        (vg, vp)
                        for vg, vv, vp in evaluator.eval_parameter_initializer(
                            arm.char_len_expr_node, scope_id, rem_l, allow_macro_operand=True
                        )
                        if isinstance(vv, BuildConstantExpression)
                    ]
                    if macro_len_vals:
                        macro_cov_l = arena.or_(eff_covered_l, *(vg for vg, _vp in macro_len_vals))
                        macro_g_l = arena.or_(*(vg for vg, _vp in macro_len_vals))
                        reason_l = f"CHARACTER length for '{var_name}' has unexpanded macro operand"
                        if arena.implies(arm.guard, macro_cov_l) is Proof.YES and _accept_invalid_guard(
                            arm.scope_id, arm.entity_id.declaration_node, macro_g_l, reason_l
                        ):
                            excused_macro_len = True
                if not excused_macro_len:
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
                            m_ip.return_type, char_len=m_ip.return_length, builder=builder, scope_id=m_ip.scope_id, guard=mem.guard,
                            iface_uses=m_ip.uses,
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
            m_shape_gv = _solve_entity_shape(
                mem.entity_id,
                mem.name,
                [mem_arm],
                requires_static_shape=not (mem.is_allocatable or mem.is_pointer),
            )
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

    from alforce.hir.semantic_plans import SaveEvidenceKind
    from alforce.passes.solve_data import collect_data_target_base_names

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
    for fno_unit in builder.units():
        if fno_unit.unit_kind in ("Subroutine", "Function") and not fno_unit.is_recursive:
            if builder.file_compile_options(fno_unit.unit_scope.file_id).fno_automatic:
                fno_auto_scopes.add(fno_unit.unit_scope)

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
            eq_root_s = _eq_find((scope_id, var_name))
            is_common_or_equiv = eq_root_s in comp_common or var_name in equiv_members_by_scope.get(scope_id, ())
            is_cray_ptee_s = (scope_id, var_name) in cray_pointee_by_key
            is_mod_or_sub_s = scope_id.kind in (ScopeKind.MODULE, ScopeKind.SUBMODULE)
            has_explicit_save_s = (
                any(a.is_save or a.initializer_node is not None for a in arms)
                or bool(save_stmt_var_guards.get((scope_id, var_name)))
                or bool(data_target_var_guards.get((scope_id, var_name)))
            )
            requires_static_shape = (
                not is_dummy
                and not is_cray_ptee_s
                and (
                    is_common_or_equiv
                    or is_mod_or_sub_s
                    or has_explicit_save_s
                    or any(a.is_parameter for a in arms)
                )
            )
            shape_gv = _solve_entity_shape(
                eid, var_name, list(arms), requires_static_shape=requires_static_shape
            )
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
                decl_unit is not None
                and bool(decl_unit.entries)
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
                    if arena.satisfiable(overlap) is Proof.NO:
                        continue
                    if rc.value.entity_kind is EntityKind.PROCEDURE:
                        proc_res_missing_role = False
                        for a_dc in arms:
                            if (
                                a_dc.procedure_interface
                                and arena.satisfiable(arena.and_(overlap, a_dc.guard)) is not Proof.NO
                            ):
                                ip_dc = builder.find_interface_proc(scope_id, a_dc.procedure_interface)
                                if ip_dc is not None and ip_dc.return_length == -2:
                                    r_attrs_dc = {x.upper() for x in ip_dc.result_attrs}
                                    if "ALLOCATABLE" not in r_attrs_dc and "POINTER" not in r_attrs_dc:
                                        proc_res_missing_role = True
                        if proc_res_missing_role:
                            _emit_conf(
                                CellKey(eid, "R2", "deferred_char_role"),
                                "E_CONFLICT",
                                f"deferred-length CHARACTER '{var_name}' requires ALLOCATABLE or POINTER",
                                subject=eid,
                                guard=overlap,
                                node_id=eid.declaration_node,
                            )
                    elif not rc.value.allocatable and not rc.value.pointer:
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

    def _write_dereferences_pointer_component(
        ref_node_id: NodeID,
        root_eid: EntityID,
        eff_guard: GuardID,
        is_pointer_assoc: bool,
    ) -> bool:
        """Return True iff writing *ref_node_id* defines a POINTER component's target (F2018 8.5.10 NOTE 3).

        In a variable definition context (``is_pointer_assoc=False``), any POINTER
        component along the component chain (e.g. ``D%work(i,j,k) = 0.0`` or
        ``D%p%field = 1``) dereferences to its target, which is not a subobject of
        the ``INTENT(IN)`` dummy.  In a pointer association context
        (``is_pointer_assoc=True``, e.g. ``D%work => t`` or ``ALLOCATE(D%work)``),
        only a POINTER strictly *preceding* the final component dereferences out of
        the dummy; the final component itself is being re-associated as a subobject.
        """
        if not builder.has_source_node(ref_node_id):
            return False
        cur_n: Any = builder.source_node(ref_node_id)
        cur_st = cur_n.node_id.structural_path
        cur_tag = str(cur_st[1]) if len(cur_st) > 1 else ""
        if cur_tag == "SubstringRef":
            sub_tgt = source_single_field(cur_n, "target")
            if isinstance(sub_tgt, SourceChild) and builder.has_source_node(sub_tgt.node_id):
                cur_n = builder.source_node(sub_tgt.node_id)
                cur_st = cur_n.node_id.structural_path
                cur_tag = str(cur_st[1]) if len(cur_st) > 1 else ""
        chain: list[str] = []
        while cur_n is not None and cur_tag in ("MemberAccess", "MemberArrayRef"):
            mname = source_scalar_str(cur_n, "member").strip().lower()
            if mname:
                chain.append(mname)
            t_fld = source_single_field(cur_n, "target")
            if isinstance(t_fld, SourceChild) and builder.has_source_node(t_fld.node_id):
                cur_n = builder.source_node(t_fld.node_id)
                cur_st = cur_n.node_id.structural_path
                cur_tag = str(cur_st[1]) if len(cur_st) > 1 else ""
            else:
                break
        if not chain:
            return False
        chain.reverse()
        check_chain = chain[:-1] if is_pointer_assoc else chain
        if not check_chain:
            return False
        root_tgv = entity_type_gvs.get(root_eid)
        if root_tgv is None:
            return False
        sat_root_cases = [
            c for c in root_tgv.cases
            if arena.satisfiable(arena.and_(eff_guard, c.guard)) is not Proof.NO
        ]
        if not sat_root_cases:
            return False
        for rc_t in sat_root_cases:
            cur_g = arena.and_(eff_guard, rc_t.guard)
            cur_t: TypeExpr | None = rc_t.value
            found_ptr = False
            for mname in check_chain:
                if not isinstance(cur_t, DerivedTypeExpr):
                    break
                dt_rec = builder.derived_type_for_id(cur_t.type_id)
                if dt_rec is None:
                    break
                matched_m = next(
                    (
                        m for m in dt_rec.members
                        if m.name == mname
                        and arena.satisfiable(arena.and_(cur_g, m.guard)) is not Proof.NO
                    ),
                    None,
                )
                if matched_m is None:
                    for anc_g, anc_dt in builder.derived_type_ancestors(cur_t.type_id, cur_g):
                        if anc_dt.name == mname:
                            cur_t = DerivedTypeExpr(type_id=anc_dt.type_id, polymorphic=False, parameters=())
                            break
                        anc_eff = arena.and_(cur_g, anc_g)
                        matched_m = next(
                            (
                                m for m in anc_dt.members
                                if m.name == mname
                                and arena.satisfiable(arena.and_(anc_eff, m.guard)) is not Proof.NO
                            ),
                            None,
                        )
                        if matched_m is not None:
                            cur_g = anc_eff
                            break
                    else:
                        break
                    if matched_m is None:
                        continue
                if matched_m.is_pointer:
                    found_ptr = True
                    break
                m_tgv = entity_type_gvs.get(matched_m.entity_id)
                if m_tgv is None:
                    break
                next_t = next(
                    (
                        mc.value for mc in m_tgv.cases
                        if arena.satisfiable(arena.and_(cur_g, matched_m.guard, mc.guard)) is not Proof.NO
                    ),
                    None,
                )
                cur_t = next_t
            if not found_ptr:
                return False
        return True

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
                    if (
                        arena.satisfiable(overlap) is not Proof.NO
                        and not _write_dereferences_pointer_component(
                            ref.node_id, eid, overlap, ref.is_pointer_assoc
                        )
                    ):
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
        is_type_guard_ref = bool(
            ref.reference_id.field_path
            and ref.reference_id.field_path[0] in ("guard", "alloc_type")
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
            access_plan_id=access_plan_id if (ref.node_id and not is_type_guard_ref) else NoPlan(PlanFamily.ACCESS),
            value_type=val_type_gv,
            object_type=val_type_gv,
        )
        builder.add_reference(ref.reference_id, bref)
        resolved_refs[ref.reference_id] = bref
        if not is_type_guard_ref:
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
                SolvedExprFact(
                    ref.node_id,
                    ref.guard,
                    first_type,
                    rank=ent_r,
                    guarded_type=(val_type_gv if len(ref_type_cases) > 1 else None),
                )
            )

    state.raw_decls_by_key = raw_decls_by_key
    state.decls_by_key = decls_by_key
    state.units_by_scope = units_by_scope
    state.proc_units_by_eid = proc_units_by_eid
    state.proc_units_by_parent_name = proc_units_by_parent_name
    state.calls_by_node_scope = calls_by_node_scope
    state.arms_by_entity = arms_by_entity
    state.entity_type_gvs = entity_type_gvs
    state.stmt_func_dummies = stmt_func_dummies
    state.stmt_func_by_scope_name = stmt_func_by_scope_name
    state.stmt_func_dummy_by_scope_name = stmt_func_dummy_by_scope_name
    state.stmt_func_stmt_nodes = stmt_func_stmt_nodes
    state.dynamic_rank_locals = dynamic_rank_locals
    state.resolved_refs = resolved_refs
    state.evaluator = evaluator
