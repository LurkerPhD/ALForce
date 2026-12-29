"""WP2.5 Pass 6: inventory every identifier reference site in declaration and execution trees."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from alforce.hir.semantic_builder import (
    CollectedDeclArm,
    CollectedRefRecord,
    SemanticBuilder,
    is_assignment_shaped_data_stmt,
    source_actual_nodes,
    source_array_subscripts,
    source_decl_dimension_arms,
    source_field,
    source_implied_do_all_parts,
    source_scalar_int,
    source_scalar_str,
    source_single_field,
    source_substring_parts,
)
from alforce.hir.semantic_values import EntityID, NodeID, ReferenceID, ScopeID
from alforce.intrinsics import INTRINSIC_FUNCTION_NAMES
from alforce.hir.source_model import (
    SourceActual,
    SourceChild,
    SourceChoice,
    SourceFieldValueChoice,
    SourceMappingValue,
    SourceNode,
    SourceNodeKind,
    SourceScalarValue,
    SourceSequenceValue,
    SourceTypeSelectorSyntax,
    SourceUnitBodyPhase,
)
from alforce.passes.infrastructure import (
    DiagnosticCollector,
    Pass,
    PassContext,
    PassResult,
)
from alforce.passes.scope_collect import iter_unit_body_nodes


def _collect_refs_recursive(
    builder: SemanticBuilder,
    scope_id: ScopeID,
    node_id: NodeID,
    dc: DiagnosticCollector,
    seen: set[NodeID] | None = None,
    *,
    decls_by_key: Mapping[tuple[ScopeID, str], tuple[CollectedDeclArm, ...]] = (),  # type: ignore[assignment]
    local_vars: frozenset[str] = frozenset(),
    in_array_ctor: bool = False,
    is_write_ctx: bool | None = None,
    is_ptr_assoc_ctx: bool = False,
    stmt_func_dummies: Mapping[str, EntityID] | None = None,
    call_keys: frozenset[tuple[NodeID, ScopeID]] | None = None,
) -> None:
    if call_keys is None:
        call_keys = frozenset((call.node_id, call.scope_id) for call in builder.calls())
    if seen is not None and not local_vars and not in_array_ctor:
        if node_id in seen:
            return
        seen.add(node_id)
    if not builder.has_source_node(node_id):
        return
    node = builder.source_node(node_id)
    st = node.node_id.structural_path
    tag = str(st[1]) if len(st) > 1 else ""
    if tag == "VariableInfo":
        return

    if tag == "SelectType":
        sel_fld = source_single_field(node, "selector")
        if isinstance(sel_fld, SourceChild):
            _collect_refs_recursive(
                builder, scope_id, sel_fld.node_id, dc, seen,
                decls_by_key=decls_by_key, call_keys=call_keys, local_vars=local_vars,
                in_array_ctor=False, is_write_ctx=False,
                stmt_func_dummies=stmt_func_dummies,
            )
        assoc_name = source_scalar_str(node, "name").strip().lower()
        branch_local = local_vars | {assoc_name} if assoc_name else local_vars

        from alforce.hir.source_model import SOURCE_CONSTRUCT_BODY_FIELDS
        seen_guards: set[str] = set()
        sel_node_guard = builder.node_guard(node_id)
        sel_stack: list[object] = [
            b_item
            for fld_name in reversed(SOURCE_CONSTRUCT_BODY_FIELDS["SelectType"])
            for b_item in reversed(source_field(node, fld_name))
        ]
        while sel_stack:
            item = sel_stack.pop()
            if isinstance(item, SourceChild):
                _collect_refs_recursive(
                    builder, scope_id, item.node_id, dc, seen,
                    decls_by_key=decls_by_key, call_keys=call_keys, local_vars=branch_local,
                    in_array_ctor=False, is_write_ctx=None,
                    stmt_func_dummies=stmt_func_dummies,
                )
            elif isinstance(item, SourceSequenceValue):
                sel_stack.extend(reversed(item.items))
            elif isinstance(item, SourceChoice):
                for alt in reversed(item.alternatives):
                    sel_stack.extend(reversed(alt.items))
            elif isinstance(item, SourceMappingValue):
                for e in reversed(item.entries):
                    if e.key == "body":
                        sel_stack.append(e.value)
                    elif e.key == "guard" and isinstance(e.value, SourceMappingValue):
                        g_entries = {ge.key: ge.value for ge in e.value.entries}
                        kv = g_entries.get("kind")
                        sv = g_entries.get("spec")
                        g_kind = str(kv.value).strip().lower() if isinstance(kv, SourceScalarValue) else ""
                        g_spec = (
                            str(sv.value).strip().lower()
                            if isinstance(sv, SourceScalarValue) and sv.value
                            else ""
                        )
                        if g_kind in ("type_is", "class_is") and g_spec and g_spec not in seen_guards:
                            res_guard = builder.resolve_name_in_scope(scope_id, g_spec, sel_node_guard)
                            if any(
                                builder.derived_type_for_entity(rc.entity_id) is not None
                                for rc in res_guard.cases
                            ):
                                seen_guards.add(g_spec)
                                guard_ref_id = ReferenceID(
                                    owner=scope_id,
                                    node_id=node_id,
                                    field_path=("guard", g_spec),
                                )
                                builder.add_ref_record(
                                    CollectedRefRecord(
                                        reference_id=guard_ref_id,
                                        scope_id=scope_id,
                                        node_id=node_id,
                                        name=g_spec,
                                        guard=sel_node_guard,
                                        origin=node.origin,
                                        is_write=False,
                                    )
                                )
                                builder.associate_node_record(node_id, guard_ref_id)
        return

    if tag == "DoLoop":
        conc_ctrls = source_field(node, "concurrent_controls")
        if conc_ctrls:
            dc_idx_names: set[str] = set()
            for item in conc_ctrls:
                if isinstance(item, SourceSequenceValue):
                    parts = item.items
                    if parts and isinstance(parts[0], SourceScalarValue) and isinstance(parts[0].value, str):
                        vname = parts[0].value.strip().lower()
                        if vname:
                            dc_idx_names.add(vname)
                    for part in parts[1:]:
                        if isinstance(part, SourceChild):
                            _collect_refs_recursive(
                                builder, scope_id, part.node_id, dc, seen,
                                decls_by_key=decls_by_key, call_keys=call_keys, local_vars=local_vars,
                                in_array_ctor=False, is_write_ctx=False,
                                stmt_func_dummies=stmt_func_dummies,
                            )
            dc_local = local_vars | dc_idx_names
            for fld_name in ("concurrent_mask", "body"):
                for b_item in source_field(node, fld_name):
                    if isinstance(b_item, SourceChild):
                        _collect_refs_recursive(
                            builder, scope_id, b_item.node_id, dc, seen,
                            decls_by_key=decls_by_key, call_keys=call_keys, local_vars=dc_local,
                            in_array_ctor=False, is_write_ctx=None,
                            stmt_func_dummies=stmt_func_dummies,
                        )
            return

    if tag == "ForallConstruct":
        idx_names: set[str] = set()
        for item in source_field(node, "indices"):
            if isinstance(item, SourceSequenceValue):
                parts = item.items
                if parts and isinstance(parts[0], SourceScalarValue) and isinstance(parts[0].value, str):
                    vname = parts[0].value.strip().lower()
                    if vname:
                        idx_names.add(vname)
                for part in parts[1:]:
                    if isinstance(part, SourceChild):
                        _collect_refs_recursive(
                            builder, scope_id, part.node_id, dc, seen,
                            decls_by_key=decls_by_key, call_keys=call_keys, local_vars=local_vars,
                            in_array_ctor=False, is_write_ctx=False,
                            stmt_func_dummies=stmt_func_dummies,
                        )
        fa_local = local_vars | idx_names
        for fld_name in ("mask", "body"):
            for b_item in source_field(node, fld_name):
                if isinstance(b_item, SourceChild):
                    _collect_refs_recursive(
                        builder, scope_id, b_item.node_id, dc, seen,
                        decls_by_key=decls_by_key, call_keys=call_keys, local_vars=fa_local,
                        in_array_ctor=False, is_write_ctx=None,
                        stmt_func_dummies=stmt_func_dummies,
                    )
        return

    if tag == "AssociateConstruct":
        assoc_names: set[str] = set()
        for item in source_field(node, "associations"):
            if isinstance(item, SourceChild) and builder.has_source_node(item.node_id):
                anode = builder.source_node(item.node_id)
                aname = source_scalar_str(anode, "name").strip().lower()
                tgt_f = source_single_field(anode, "target")
                if isinstance(tgt_f, SourceChild):
                    if aname:
                        assoc_names.add(aname)
                    _collect_refs_recursive(
                        builder, scope_id, tgt_f.node_id, dc, seen,
                        decls_by_key=decls_by_key, call_keys=call_keys, local_vars=local_vars,
                        in_array_ctor=False, is_write_ctx=False,
                        stmt_func_dummies=stmt_func_dummies,
                    )
        assoc_local = local_vars | assoc_names
        for b_item in source_field(node, "body"):
            if isinstance(b_item, SourceChild):
                _collect_refs_recursive(
                    builder, scope_id, b_item.node_id, dc, seen,
                    decls_by_key=decls_by_key, call_keys=call_keys, local_vars=assoc_local,
                    in_array_ctor=False, is_write_ctx=None,
                    stmt_func_dummies=stmt_func_dummies,
                )
        return

    if tag == "BlockConstruct":
        blk = builder.block_for_node(node_id)
        target_scope = blk.block_scope if blk is not None else scope_id
        from alforce.hir.source_model import SourceUnitBodySyntax

        def _visit_block_item(item: object) -> None:
            if isinstance(item, SourceChild):
                cnode = builder.source_node(item.node_id)
                if cnode.kind is SourceNodeKind.TYPE_SPECIFICATION:
                    _collect_type_spec_member_refs(
                        builder, target_scope, cnode, dc, seen, decls_by_key,
                        local_vars=local_vars, call_keys=call_keys,
                    )
                    return
                if cnode.kind is SourceNodeKind.DECLARATION:
                    _collect_decl_refs(
                        builder, target_scope, cnode, dc, seen, decls_by_key
                    )
                    return
                if cnode.kind in (
                    SourceNodeKind.USE_STATEMENT,
                    SourceNodeKind.INTERFACE_BLOCK,
                ):
                    return
                _collect_refs_recursive(
                    builder, target_scope, item.node_id, dc, seen,
                    decls_by_key=decls_by_key, call_keys=call_keys, local_vars=local_vars,
                    in_array_ctor=in_array_ctor, is_write_ctx=is_write_ctx,
                    stmt_func_dummies=stmt_func_dummies,
                )
            elif isinstance(item, SourceChoice):
                for alt in item.alternatives:
                    for sub in alt.items:
                        _visit_block_item(sub)
            elif isinstance(item, SourceUnitBodySyntax):
                for bi in item.source_order:
                    _visit_block_item(bi.child)
            elif isinstance(item, SourceSequenceValue):
                for seq_item in item.items:
                    _visit_block_item(seq_item)

        ub_blk = source_field(node, "unit_body")
        for b_item_blk in ub_blk if ub_blk else source_field(node, "body"):
            if isinstance(b_item_blk, SourceChild):
                cnode = builder.source_node(b_item_blk.node_id)
                if cnode.kind is SourceNodeKind.TYPE_SPECIFICATION:
                    _collect_type_spec_member_refs(
                        builder, target_scope, cnode, dc, seen, decls_by_key,
                        local_vars=local_vars, call_keys=call_keys,
                    )
                    continue
                if cnode.kind is SourceNodeKind.DECLARATION:
                    _collect_decl_refs(
                        builder, target_scope, cnode, dc, seen, decls_by_key, local_vars=local_vars
                    )
                    continue
                if cnode.kind in (
                    SourceNodeKind.USE_STATEMENT,
                    SourceNodeKind.INTERFACE_BLOCK,
                ):
                    continue
                _collect_refs_recursive(
                    builder, target_scope, b_item_blk.node_id, dc, seen,
                    decls_by_key=decls_by_key, call_keys=call_keys, local_vars=local_vars,
                    in_array_ctor=in_array_ctor, is_write_ctx=is_write_ctx,
                    stmt_func_dummies=stmt_func_dummies,
                )
            else:
                _visit_block_item(b_item_blk)
        if blk is not None:
            _collect_implicit_rule_refs(
                builder,
                target_scope,
                dc,
                seen,
                decls_by_key,
                local_vars=local_vars,
                call_keys=call_keys,
            )
        return

    if tag == "Return":
        alternate_var = source_scalar_str(node, "alternate_var").strip().lower()
        if alternate_var:
            ref_id = ReferenceID(owner=scope_id, node_id=node_id, field_path=("alternate_var",))
            builder.add_ref_record(CollectedRefRecord(
                reference_id=ref_id, scope_id=scope_id, node_id=node_id,
                name=alternate_var, guard=builder.node_guard(node_id),
                origin=node.origin, is_write=False))
            builder.associate_node_record(node_id, ref_id)

    if tag == "SubstringRef":
        sub_parts = source_substring_parts(node)
        write_here = is_write_ctx if is_write_ctx is not None else (str(st[-1]) == "target")
        ptr_assoc_here = is_ptr_assoc_ctx if write_here else False
        if sub_parts is not None:
            base_name, base_target_id, lo_id, hi_id = sub_parts
            if base_name and base_name.lower() not in local_vars:
                ref_id = ReferenceID(owner=scope_id, node_id=node_id, field_path=("name",))
                rec = CollectedRefRecord(
                    reference_id=ref_id,
                    scope_id=scope_id,
                    node_id=node_id,
                    name=base_name.lower(),
                    guard=builder.node_guard(node_id),
                    origin=node.origin,
                    is_write=write_here,
                    is_pointer_assoc=ptr_assoc_here,
                )
                builder.add_ref_record(rec)
                builder.associate_node_record(node_id, ref_id)
            if base_target_id is not None:
                _collect_refs_recursive(
                    builder, scope_id, base_target_id, dc, seen,
                    decls_by_key=decls_by_key, call_keys=call_keys, local_vars=local_vars,
                    in_array_ctor=in_array_ctor, is_write_ctx=write_here,
                    is_ptr_assoc_ctx=ptr_assoc_here,
                    stmt_func_dummies=stmt_func_dummies,
                )
            for cid in (lo_id, hi_id):
                if cid is not None:
                    _collect_refs_recursive(
                        builder, scope_id, cid, dc, seen,
                        decls_by_key=decls_by_key, call_keys=call_keys, local_vars=local_vars,
                        in_array_ctor=in_array_ctor, is_write_ctx=False,
                        stmt_func_dummies=stmt_func_dummies,
                    )
        return

    if tag == "ArrayRef":
        arr_parts = source_array_subscripts(node)
        write_here = is_write_ctx if is_write_ctx is not None else (str(st[-1]) == "target")
        ptr_assoc_here = is_ptr_assoc_ctx if write_here else False
        if arr_parts is not None:
            base_name, specs = arr_parts
            if base_name and base_name.lower() not in local_vars:
                ref_id = ReferenceID(owner=scope_id, node_id=node_id, field_path=("name",))
                rec = CollectedRefRecord(
                    reference_id=ref_id,
                    scope_id=scope_id,
                    node_id=node_id,
                    name=base_name.lower(),
                    guard=builder.node_guard(node_id),
                    origin=node.origin,
                    is_write=write_here,
                    is_pointer_assoc=ptr_assoc_here,
                )
                builder.add_ref_record(rec)
                builder.associate_node_record(node_id, ref_id)
            for spec in specs:
                for cid in (spec.expr_node, spec.lower_node, spec.upper_node, spec.step_node):
                    if cid is not None:
                        _collect_refs_recursive(
                            builder, scope_id, cid, dc, seen,
                            decls_by_key=decls_by_key, call_keys=call_keys, local_vars=local_vars,
                            in_array_ctor=in_array_ctor, is_write_ctx=False,
                            stmt_func_dummies=stmt_func_dummies,
                        )
        return

    if tag == "DataStmt":
        if is_assignment_shaped_data_stmt(node):
            tgt_items_r = source_field(node, "targets")
            _collect_refs_recursive(
                builder, scope_id, tgt_items_r[0].node_id, dc, seen,  # type: ignore[union-attr]
                decls_by_key=decls_by_key, call_keys=call_keys, local_vars=local_vars,
                in_array_ctor=False, is_write_ctx=True,
                stmt_func_dummies=stmt_func_dummies,
            )
            _collect_refs_recursive(
                builder, scope_id, tgt_items_r[2].node_id, dc, seen,  # type: ignore[union-attr]
                decls_by_key=decls_by_key, call_keys=call_keys, local_vars=local_vars,
                in_array_ctor=False, is_write_ctx=False,
                stmt_func_dummies=stmt_func_dummies,
            )
            return
        from alforce.hir.semantic_builder import source_implied_do_all_parts as _sidap_ri

        def _walk_data_target_refs(tid: NodeID, active_locals: frozenset[str]) -> None:
            tn = builder.source_node(tid)
            ttag = str(tn.node_id.structural_path[1]) if len(tn.node_id.structural_path) > 1 else ""
            if ttag == "ImpliedDo":
                ido_all = _sidap_ri(tn)
                if ido_all is not None:
                    iv_name, body_ids, start_id, end_id, step_id = ido_all
                    for cid in (start_id, end_id, step_id):
                        if cid is not None:
                            _collect_refs_recursive(
                                builder, scope_id, cid, dc, seen,
                                decls_by_key=decls_by_key, call_keys=call_keys, local_vars=active_locals,
                                in_array_ctor=False, is_write_ctx=False,
                                stmt_func_dummies=stmt_func_dummies,
                            )
                    next_locals = active_locals | {iv_name.lower()}
                    for bid in body_ids:
                        _walk_data_target_refs(bid, next_locals)
                    return
            _collect_refs_recursive(
                builder, scope_id, tid, dc, seen,
                decls_by_key=decls_by_key, call_keys=call_keys, local_vars=active_locals,
                in_array_ctor=True, is_write_ctx=True,
                stmt_func_dummies=stmt_func_dummies,
            )

        for item in source_field(node, "targets"):
            if isinstance(item, SourceChild):
                _walk_data_target_refs(item.node_id, local_vars)
        for item in source_field(node, "values"):
            if isinstance(item, SourceChild):
                vn = builder.source_node(item.node_id)
                vtag = str(vn.node_id.structural_path[1]) if len(vn.node_id.structural_path) > 1 else ""
                if vtag == "DataRepeatCount":
                    cname = source_scalar_str(vn, "count_name").strip().lower()
                    if cname and cname not in local_vars:
                        ref_id = ReferenceID(owner=scope_id, node_id=item.node_id, field_path=("count_name",))
                        builder.add_ref_record(
                            CollectedRefRecord(
                                reference_id=ref_id,
                                scope_id=scope_id,
                                node_id=item.node_id,
                                name=cname,
                                guard=builder.node_guard(item.node_id),
                                origin=vn.origin,
                                is_write=False,
                            )
                        )
                        builder.associate_node_record(item.node_id, ref_id)
                    for vf in source_field(vn, "value"):
                        if isinstance(vf, SourceChild):
                            _collect_refs_recursive(
                                builder, scope_id, vf.node_id, dc, seen,
                                decls_by_key=decls_by_key, call_keys=call_keys, local_vars=local_vars,
                                in_array_ctor=False, is_write_ctx=False,
                                stmt_func_dummies=stmt_func_dummies,
                            )
                else:
                    _collect_refs_recursive(
                        builder, scope_id, item.node_id, dc, seen,
                        decls_by_key=decls_by_key, call_keys=call_keys, local_vars=local_vars,
                        in_array_ctor=False, is_write_ctx=False,
                        stmt_func_dummies=stmt_func_dummies,
                    )
        return

    if tag == "ArrayConstructor":
        next_in_ac = True
        next_local = local_vars
    elif tag == "ImpliedDo":
        ido_all = source_implied_do_all_parts(node)
        if ido_all is not None:
            var_name, body_ids, start_id, end_id, step_id = ido_all
            for cid in (start_id, end_id, step_id):
                if cid is not None:
                    _collect_refs_recursive(
                        builder, scope_id, cid, dc, seen,
                        decls_by_key=decls_by_key, call_keys=call_keys, local_vars=local_vars,
                        in_array_ctor=False, is_write_ctx=False,
                        stmt_func_dummies=stmt_func_dummies,
                    )
            if in_array_ctor:
                next_lv_r = local_vars | {var_name.lower()}
                for body_id in body_ids:
                    _collect_refs_recursive(
                        builder, scope_id, body_id, dc, seen,
                        decls_by_key=decls_by_key, call_keys=call_keys,
                        local_vars=next_lv_r,
                        in_array_ctor=True,
                        is_write_ctx=False,
                        stmt_func_dummies=stmt_func_dummies,
                    )
            else:
                if var_name.lower() not in local_vars:
                    ref_id = ReferenceID(owner=scope_id, node_id=node_id, field_path=("var",))
                    rec = CollectedRefRecord(
                        reference_id=ref_id,
                        scope_id=scope_id,
                        node_id=node_id,
                        name=var_name.lower(),
                        guard=builder.node_guard(node_id),
                        origin=node.origin,
                        is_write=True,
                    )
                    builder.add_ref_record(rec)
                    builder.associate_node_record(node_id, ref_id)
                for body_id in body_ids:
                    _collect_refs_recursive(
                        builder, scope_id, body_id, dc, seen,
                        decls_by_key=decls_by_key, call_keys=call_keys, local_vars=local_vars,
                        in_array_ctor=False, is_write_ctx=is_write_ctx,
                        stmt_func_dummies=stmt_func_dummies,
                    )
        return
    elif tag == "FunctionCall":
        next_in_ac = False
        next_local = local_vars
        fn_name = (
            source_scalar_str(node, "name") or source_scalar_str(node, "base_name")
        ).strip()
        is_user_call = (node_id, scope_id) in call_keys
        is_intrinsic_decl = any(
            arm.is_intrinsic for arm in decls_by_key.get((scope_id, fn_name.lower()), ())
        )
        is_type_name = (
            builder.resolve_derived_type_in_scope(
                scope_id, fn_name.lower(), builder.node_guard(node_id)
            ) is not None
        )
        node_guard = builder.node_guard(node_id)
        res_fn = (
            builder.resolve_name_in_scope(scope_id, fn_name.lower(), node_guard)
            if fn_name and not is_intrinsic_decl and not is_type_name
            else None
        )
        has_visible_decl = not is_intrinsic_decl and not is_type_name and (
            (scope_id, fn_name.lower()) in decls_by_key
            or bool(res_fn is not None and res_fn.cases)
        )
        if fn_name and not is_user_call and fn_name.lower() not in local_vars and has_visible_decl:
            ref_guard = node_guard
            if (
                res_fn is not None
                and fn_name.upper() in INTRINSIC_FUNCTION_NAMES
                and res_fn.unresolved_guard != builder.guard_arena().false()
            ):
                arena = builder.guard_arena()
                ref_guard = arena.and_(node_guard, arena.not_(res_fn.unresolved_guard))
            ref_id = ReferenceID(owner=scope_id, node_id=node_id, field_path=("name",))
            rec = CollectedRefRecord(
                reference_id=ref_id,
                scope_id=scope_id,
                node_id=node_id,
                name=fn_name.lower(),
                guard=ref_guard,
                origin=node.origin,
                is_write=is_write_ctx if is_write_ctx is not None else (str(st[-1]) == "target"),
            )
            builder.add_ref_record(rec)
            builder.associate_node_record(node_id, ref_id)
    elif tag in ("Allocate", "Deallocate"):
        seen_alloc_types: set[str] = set()
        alloc_node_guard = builder.node_guard(node_id)
        alloc_read_items: list[object] = []
        for idx_a, item in enumerate(source_field(node, "allocations")):
            if isinstance(item, SourceMappingValue):
                entries = {e.key: e.value for e in item.entries}
                tgt_v = entries.get("target")
                if isinstance(tgt_v, SourceChild):
                    _collect_refs_recursive(
                        builder, scope_id, tgt_v.node_id, dc, seen,
                        decls_by_key=decls_by_key, call_keys=call_keys, local_vars=local_vars,
                        in_array_ctor=False, is_write_ctx=True, is_ptr_assoc_ctx=True,
                        stmt_func_dummies=stmt_func_dummies,
                    )
                else:
                    name_v = entries.get("name")
                    if isinstance(name_v, SourceScalarValue) and isinstance(name_v.value, str):
                        aname = name_v.value.strip().lower()
                        if aname and "%" not in aname and "." not in aname and aname not in local_vars:
                            ref_id = ReferenceID(
                                owner=scope_id,
                                node_id=node_id,
                                field_path=("allocations", str(idx_a), "name"),
                            )
                            builder.add_ref_record(
                                CollectedRefRecord(
                                    reference_id=ref_id,
                                    scope_id=scope_id,
                                    node_id=node_id,
                                    name=aname,
                                    guard=alloc_node_guard,
                                    origin=node.origin,
                                    is_write=True,
                                    is_pointer_assoc=True,
                                )
                            )
                            builder.associate_node_record(node_id, ref_id)
                for e in item.entries:
                    if e.key != "target":
                        alloc_read_items.append(e.value)
                if tag == "Allocate":
                    at_v = entries.get("alloc_type")
                    if isinstance(at_v, SourceScalarValue) and isinstance(at_v.value, str):
                        at_low = at_v.value.strip().lower()
                        if at_low and at_low not in seen_alloc_types:
                            res_at = builder.resolve_name_in_scope(scope_id, at_low, alloc_node_guard)
                            if any(
                                builder.derived_type_for_entity(rc.entity_id) is not None
                                for rc in res_at.cases
                            ):
                                seen_alloc_types.add(at_low)
                                at_ref_id = ReferenceID(
                                    owner=scope_id,
                                    node_id=node_id,
                                    field_path=("alloc_type", at_low),
                                )
                                builder.add_ref_record(
                                    CollectedRefRecord(
                                        reference_id=at_ref_id,
                                        scope_id=scope_id,
                                        node_id=node_id,
                                        name=at_low,
                                        guard=alloc_node_guard,
                                        origin=node.origin,
                                        is_write=False,
                                    )
                                )
                                builder.associate_node_record(node_id, at_ref_id)
            else:
                alloc_read_items.append(item)
        for fname in ("stat_var", "errmsg"):
            sval = source_scalar_str(node, fname).strip().lower()
            if sval and sval not in local_vars:
                ref_id = ReferenceID(owner=scope_id, node_id=node_id, field_path=(fname,))
                builder.add_ref_record(
                    CollectedRefRecord(
                        reference_id=ref_id,
                        scope_id=scope_id,
                        node_id=node_id,
                        name=sval,
                        guard=builder.node_guard(node_id),
                        origin=node.origin,
                        is_write=True,
                    )
                )
                builder.associate_node_record(node_id, ref_id)
        for fld in node.fields:
            if fld.name != "allocations":
                alloc_read_items.extend(fld.items)
        alloc_stack: list[object] = list(reversed(alloc_read_items))
        while alloc_stack:
            av = alloc_stack.pop()
            if isinstance(av, SourceChild):
                _collect_refs_recursive(
                    builder, scope_id, av.node_id, dc, seen,
                    decls_by_key=decls_by_key, call_keys=call_keys, local_vars=local_vars,
                    in_array_ctor=False, is_write_ctx=False,
                    stmt_func_dummies=stmt_func_dummies,
                )
            elif isinstance(av, SourceActual):
                alloc_stack.append(av.value)
            elif hasattr(av, "choice") and isinstance(getattr(av, "choice"), SourceChoice):
                alloc_stack.append(getattr(av, "choice"))
            elif hasattr(av, "expression_node") and isinstance(getattr(av, "expression_node"), NodeID):
                _collect_refs_recursive(
                    builder, scope_id, getattr(av, "expression_node"), dc, seen,
                    decls_by_key=decls_by_key, call_keys=call_keys, local_vars=local_vars,
                    in_array_ctor=False, is_write_ctx=False,
                    stmt_func_dummies=stmt_func_dummies,
                )
            elif isinstance(av, SourceChoice):
                for alt in reversed(av.alternatives):
                    alloc_stack.extend(reversed(alt.items))
            elif isinstance(av, SourceFieldValueChoice):
                for val_alt in reversed(av.alternatives):
                    alloc_stack.append(val_alt.value)
            elif hasattr(av, "entries") and isinstance(getattr(av, "entries"), tuple):
                for entry in reversed(getattr(av, "entries")):
                    if hasattr(entry, "value"):
                        alloc_stack.append(getattr(entry, "value"))
            elif hasattr(av, "items") and isinstance(getattr(av, "items"), tuple):
                alloc_stack.extend(reversed(getattr(av, "items")))
            elif hasattr(av, "expression"):
                alloc_stack.append(getattr(av, "expression"))
        return
    elif tag == "NullifyStmt":
        nullify_stack: list[object] = [
            item for fld in reversed(node.fields) for item in reversed(fld.items)
        ]
        while nullify_stack:
            nv = nullify_stack.pop()
            if isinstance(nv, SourceChild):
                _collect_refs_recursive(
                    builder, scope_id, nv.node_id, dc, seen,
                    decls_by_key=decls_by_key, call_keys=call_keys, local_vars=local_vars,
                    in_array_ctor=False, is_write_ctx=True, is_ptr_assoc_ctx=True,
                    stmt_func_dummies=stmt_func_dummies,
                )
            elif isinstance(nv, SourceChoice):
                for alt in reversed(nv.alternatives):
                    nullify_stack.extend(reversed(alt.items))
            elif isinstance(nv, SourceSequenceValue):
                nullify_stack.extend(reversed(nv.items))
        return
    elif tag == "PointerAssignment":
        next_in_ac = False
        next_local = local_vars
        tgt_f = source_single_field(node, "target")
        if isinstance(tgt_f, SourceChild):
            _collect_refs_recursive(
                builder, scope_id, tgt_f.node_id, dc, seen,
                decls_by_key=decls_by_key, call_keys=call_keys, local_vars=local_vars,
                in_array_ctor=False, is_write_ctx=True, is_ptr_assoc_ctx=True,
                stmt_func_dummies=stmt_func_dummies,
            )
        val_f = source_single_field(node, "value")
        if isinstance(val_f, SourceChild):
            _collect_refs_recursive(
                builder, scope_id, val_f.node_id, dc, seen,
                decls_by_key=decls_by_key, call_keys=call_keys, local_vars=local_vars,
                in_array_ctor=False, is_write_ctx=False,
                stmt_func_dummies=stmt_func_dummies,
            )
        plb_f = source_single_field(node, "pointer_lower_bound")
        if isinstance(plb_f, SourceChild):
            _collect_refs_recursive(
                builder, scope_id, plb_f.node_id, dc, seen,
                decls_by_key=decls_by_key, call_keys=call_keys, local_vars=local_vars,
                in_array_ctor=False, is_write_ctx=False,
                stmt_func_dummies=stmt_func_dummies,
            )
        return
    elif tag in ("MemberAccess", "MemberArrayRef"):
        write_here = is_write_ctx if is_write_ctx is not None else (str(st[-1]) == "target")
        ptr_assoc_here = is_ptr_assoc_ctx if write_here else False
        cur_node: SourceNode | None = node
        root_name = ""
        while cur_node is not None:
            ctag = str(cur_node.node_id.structural_path[1]) if len(cur_node.node_id.structural_path) > 1 else ""
            if ctag in ("MemberAccess", "MemberArrayRef"):
                t_fld = source_single_field(cur_node, "target")
                cur_node = builder.source_node(t_fld.node_id) if isinstance(t_fld, SourceChild) and builder.has_source_node(t_fld.node_id) else None
            else:
                root_name = (
                    source_scalar_str(cur_node, "name")
                    or source_scalar_str(cur_node, "base_name")
                ).strip()
                break
        if root_name and root_name.lower() not in local_vars:
            ref_id = ReferenceID(owner=scope_id, node_id=node_id, field_path=("name",))
            rec = CollectedRefRecord(
                reference_id=ref_id,
                scope_id=scope_id,
                node_id=node_id,
                name=root_name.lower(),
                guard=builder.node_guard(node_id),
                origin=node.origin,
                is_write=write_here,
                is_pointer_assoc=ptr_assoc_here,
            )
            builder.add_ref_record(rec)
            builder.associate_node_record(node_id, ref_id)
        tgt_fld = source_single_field(node, "target")
        if isinstance(tgt_fld, SourceChild):
            _collect_refs_recursive(
                builder, scope_id, tgt_fld.node_id, dc, seen,
                decls_by_key=decls_by_key, call_keys=call_keys, local_vars=local_vars,
                in_array_ctor=in_array_ctor, is_write_ctx=False,
                stmt_func_dummies=stmt_func_dummies,
            )
        if tag == "MemberArrayRef":
            def _visit_member_sub(val: object) -> None:
                if isinstance(val, SourceChild):
                    _collect_refs_recursive(
                        builder, scope_id, val.node_id, dc, seen,
                        decls_by_key=decls_by_key, call_keys=call_keys, local_vars=local_vars,
                        in_array_ctor=in_array_ctor, is_write_ctx=False,
                        stmt_func_dummies=stmt_func_dummies,
                    )
                elif isinstance(val, SourceActual):
                    for an_id in source_actual_nodes(val):
                        _collect_refs_recursive(
                            builder, scope_id, an_id, dc, seen,
                            decls_by_key=decls_by_key, call_keys=call_keys, local_vars=local_vars,
                            in_array_ctor=in_array_ctor, is_write_ctx=False,
                            stmt_func_dummies=stmt_func_dummies,
                        )
                elif isinstance(val, SourceSequenceValue):
                    for seq_sub in val.items:
                        _visit_member_sub(seq_sub)
                elif isinstance(val, SourceMappingValue):
                    for entry in val.entries:
                        _visit_member_sub(entry.value)
                elif isinstance(val, SourceChoice):
                    for alt in val.alternatives:
                        for alt_item in alt.items:
                            _visit_member_sub(alt_item)
            for fld_name in ("indices", "keyword_args"):
                for sub_item in source_field(node, fld_name):
                    _visit_member_sub(sub_item)
        return
    elif node.kind is SourceNodeKind.DESIGNATOR:
        if source_field(node, "subscripts") or source_field(node, "components"):
            return
        raw_name = source_scalar_str(node, "name").strip()
        if not raw_name:
            raw_name = source_scalar_str(node, "base_name").strip()
        if not raw_name or raw_name.lower() in local_vars:
            return
        dummy_entity = (stmt_func_dummies or {}).get(raw_name.lower())
        owner = dummy_entity.scope if dummy_entity is not None else scope_id
        if (
            builder.is_macro_operand(node_id)
            and (owner, raw_name.lower()) not in (decls_by_key or {})
            and not builder.resolve_name_in_scope(
                owner, raw_name.lower(), builder.node_guard(node_id)
            ).cases
        ):
            return
        write_here = is_write_ctx if is_write_ctx is not None else (str(st[-1]) == "target")
        ref_id = ReferenceID(owner=owner, node_id=node_id, field_path=("name",))
        rec = CollectedRefRecord(
            reference_id=ref_id,
            scope_id=owner,
            node_id=node_id,
            name=raw_name.lower(),
            guard=builder.node_guard(node_id),
            origin=node.origin,
            is_write=write_here,
            is_pointer_assoc=is_ptr_assoc_ctx if write_here else False,
        )
        builder.add_ref_record(rec)
        builder.associate_node_record(node_id, ref_id)
        return
    else:
        next_in_ac = in_array_ctor
        next_local = local_vars

    if node.kind is SourceNodeKind.CONSTRUCT and tag == "DoLoop":
        loop_var = source_scalar_str(node, "var_name").strip()
        if loop_var and loop_var.lower() not in local_vars:
            ref_id = ReferenceID(owner=scope_id, node_id=node_id, field_path=("var_name",))
            rec = CollectedRefRecord(
                reference_id=ref_id,
                scope_id=scope_id,
                node_id=node_id,
                name=loop_var.lower(),
                guard=builder.node_guard(node_id),
                origin=node.origin,
                is_write=True,
            )
            builder.add_ref_record(rec)
            builder.associate_node_record(node_id, ref_id)

    if tag == "IoStatement":
        # Check for unquoted variable specifiers (`OPEN(..., FILE=buf)`, `unit`, `iostat_var`, etc.)
        for spec_key, spec_is_write in (
            ("file", False), ("status", False), ("access", False), ("form", False),
            ("action", False), ("position", False), ("delim", False), ("sign", False),
            ("decimal", False), ("pad", False), ("blank", False), ("advance", False),
            ("unit", False), ("internal_file", False), ("recl", False), ("rec", False), ("pos", False),
            ("iostat_var", True), ("iomsg_var", True), ("size_out_var", True),
            ("exist_var", True), ("opened_var", True), ("name_var", True), ("named_var", True),
            ("sequential_var", True), ("direct_var", True), ("number_var", True),
            ("access_var", True), ("blank_var", True), ("recl_var", True), ("nextrec_var", True),
            ("formatted_var", True), ("form_var", True), ("pos_var", True), ("size_var", True),
            ("action_var", True), ("position_var", True), ("delim_var", True), ("pad_var", True),
            ("unformatted_var", True), ("stream_var", True),
            ("newunit_var", True),
        ):
            spec_v = source_single_field(node, spec_key)
            if isinstance(spec_v, SourceScalarValue) and isinstance(spec_v.value, str):
                raw_s = spec_v.value.strip()
                if (
                    raw_s
                    and raw_s != "*"
                    and not raw_s.lstrip("+-").isdigit()
                    and not (len(raw_s) >= 2 and raw_s[0] == raw_s[-1] and raw_s[0] in ("'", '"'))
                ):
                    low_s = raw_s.lower()
                    if low_s not in local_vars and builder.resolve_name_in_scope(
                        scope_id, low_s, builder.node_guard(node_id)
                    ).cases:
                        spec_ref_id = ReferenceID(owner=scope_id, node_id=node_id, field_path=(spec_key,))
                        builder.add_ref_record(
                            CollectedRefRecord(
                                reference_id=spec_ref_id,
                                scope_id=scope_id,
                                node_id=node_id,
                                name=low_s,
                                guard=builder.node_guard(node_id),
                                origin=node.origin,
                                is_write=spec_is_write,
                            )
                        )
                        builder.associate_node_record(node_id, spec_ref_id)

        from alforce.hir.semantic_builder import extract_io_stmt_keyword_specs
        for spec_key, (is_lit, val_text) in extract_io_stmt_keyword_specs(builder, node).items():
            if is_lit or not val_text or val_text in local_vars:
                continue
            if not isinstance(source_single_field(node, spec_key), SourceChild) and not source_scalar_str(node, spec_key).strip():
                if builder.resolve_name_in_scope(scope_id, val_text, builder.node_guard(node_id)).cases:
                    spec_ref_id = ReferenceID(owner=scope_id, node_id=node_id, field_path=(spec_key,))
                    builder.add_ref_record(
                        CollectedRefRecord(
                            reference_id=spec_ref_id,
                            scope_id=scope_id,
                            node_id=node_id,
                            name=val_text,
                            guard=builder.node_guard(node_id),
                            origin=node.origin,
                            is_write=False,
                        )
                    )
                    builder.associate_node_record(node_id, spec_ref_id)

        # In `READ(u, nml)` / `WRITE(u, nml)`, the parser puts the namelist group name
        # in `fmt_expr` as a bare Identifier; do not inventory it as a variable ref.
        skip_fmt_expr_nml = False
        if not source_scalar_str(node, "nml_group").strip() and source_scalar_int(node, "fmt_label", 0) == 0:
            fmt_expr_v = source_single_field(node, "fmt_expr")
            if isinstance(fmt_expr_v, SourceChild) and builder.has_source_node(fmt_expr_v.node_id):
                fn_src = builder.source_node(fmt_expr_v.node_id)
                f_sp = fn_src.node_id.structural_path
                f_tag = str(f_sp[1]) if len(f_sp) > 1 else ""
                if f_tag == "Identifier":
                    cand_nml = (
                        source_scalar_str(fn_src, "name") or source_scalar_str(fn_src, "base_name")
                    ).strip().lower()
                    if cand_nml and cand_nml not in local_vars and builder.visible_namelist_records(scope_id, cand_nml):
                        skip_fmt_expr_nml = True

        for fld in node.fields:
            if skip_fmt_expr_nml and fld.items:
                fmt_expr_v = source_single_field(node, "fmt_expr")
                if isinstance(fmt_expr_v, SourceChild) and any(isinstance(it, SourceChild) and it.node_id == fmt_expr_v.node_id for it in fld.items):
                    continue
            for item in fld.items:
                if isinstance(item, SourceChild):
                    _collect_refs_recursive(
                        builder, scope_id, item.node_id, dc, seen,
                        decls_by_key=decls_by_key, call_keys=call_keys, local_vars=next_local, in_array_ctor=next_in_ac,
                        stmt_func_dummies=stmt_func_dummies,
                    )
                elif isinstance(item, SourceMappingValue):
                    for me in item.entries:
                        if isinstance(me.value, SourceChild):
                            _collect_refs_recursive(
                                builder, scope_id, me.value.node_id, dc, seen,
                                decls_by_key=decls_by_key, call_keys=call_keys, local_vars=next_local, in_array_ctor=next_in_ac,
                                stmt_func_dummies=stmt_func_dummies,
                            )
        return

    visit_stack: list[object] = [
        item for fld in reversed(node.fields) for item in reversed(fld.items)
    ]
    while visit_stack:
        val = visit_stack.pop()
        if isinstance(val, SourceChild):
            _collect_refs_recursive(
                builder, scope_id, val.node_id, dc, seen,
                decls_by_key=decls_by_key, call_keys=call_keys, local_vars=next_local, in_array_ctor=next_in_ac,
                stmt_func_dummies=stmt_func_dummies,
            )
        elif isinstance(val, SourceActual):
            visit_stack.append(val.value)
        elif hasattr(val, "choice") and isinstance(getattr(val, "choice"), SourceChoice):
            visit_stack.append(getattr(val, "choice"))
        elif hasattr(val, "expression_node") and isinstance(getattr(val, "expression_node"), NodeID):
            _collect_refs_recursive(
                builder, scope_id, getattr(val, "expression_node"), dc, seen,
                decls_by_key=decls_by_key, call_keys=call_keys, local_vars=next_local, in_array_ctor=next_in_ac,
                stmt_func_dummies=stmt_func_dummies,
            )
        elif isinstance(val, SourceChoice):
            for alt in reversed(val.alternatives):
                visit_stack.extend(reversed(alt.items))
        elif isinstance(val, SourceFieldValueChoice):
            for val_alt in reversed(val.alternatives):
                visit_stack.append(val_alt.value)
        elif hasattr(val, "entries") and isinstance(getattr(val, "entries"), tuple):
            for entry in reversed(getattr(val, "entries")):
                if hasattr(entry, "value"):
                    visit_stack.append(getattr(entry, "value"))
        elif hasattr(val, "items") and isinstance(getattr(val, "items"), tuple):
            visit_stack.extend(reversed(getattr(val, "items")))
        elif hasattr(val, "expression"):
            visit_stack.append(getattr(val, "expression"))


def _collect_selector_refs(
    builder: SemanticBuilder,
    scope_id: ScopeID,
    sel: object,
    dc: DiagnosticCollector,
    seen: set[NodeID],
    decls_by_key: Mapping[tuple[ScopeID, str], tuple[CollectedDeclArm, ...]],
    local_vars: frozenset[str] = frozenset(),
    call_keys: frozenset[tuple[NodeID, ScopeID]] | None = None,
) -> None:
    if isinstance(sel, SourceFieldValueChoice):
        for alt in sel.alternatives:
            _collect_selector_refs(
                builder, scope_id, alt.value, dc, seen, decls_by_key,
                local_vars=local_vars, call_keys=call_keys,
            )
        return
    if not isinstance(sel, SourceTypeSelectorSyntax):
        return
    expr = sel.expression
    if isinstance(expr, SourceChild):
        _collect_refs_recursive(
            builder, scope_id, expr.node_id, dc, seen, decls_by_key=decls_by_key, call_keys=call_keys, local_vars=local_vars
        )
    elif isinstance(expr, SourceSequenceValue):
        for sub in expr.items:
            if isinstance(sub, SourceChild):
                _collect_refs_recursive(
                    builder, scope_id, sub.node_id, dc, seen, decls_by_key=decls_by_key, call_keys=call_keys, local_vars=local_vars
                )


def _collect_type_spec_member_refs(
    builder: SemanticBuilder,
    scope_id: ScopeID,
    type_node: SourceNode,
    dc: DiagnosticCollector,
    seen: set[NodeID] | None,
    decls_by_key: Mapping[tuple[ScopeID, str], tuple[Any, ...]] | None,
    *,
    local_vars: frozenset[str] = frozenset(),
    call_keys: frozenset[tuple[NodeID, ScopeID]] | None = None,
) -> None:
    """Collect identifier references in derived-type component declarations, including guarded members."""
    eff_seen = seen if seen is not None else set()
    eff_decls = decls_by_key if decls_by_key is not None else {}

    def _visit_expr_item(item: object) -> None:
        if isinstance(item, SourceChild):
            _collect_refs_recursive(
                builder,
                scope_id,
                item.node_id,
                dc,
                eff_seen,
                decls_by_key=eff_decls,
                local_vars=local_vars,
                call_keys=call_keys,
            )
        elif isinstance(item, SourceSequenceValue):
            for sub in item.items:
                _visit_expr_item(sub)
        elif isinstance(item, SourceChoice):
            for alt in item.alternatives:
                for sub in alt.items:
                    _visit_expr_item(sub)
        elif isinstance(item, SourceFieldValueChoice):
            for val_alt in item.alternatives:
                _visit_expr_item(val_alt.value)

    def _visit_member_item(item: object) -> None:
        if isinstance(item, SourceChild):
            if not builder.has_source_node(item.node_id):
                return
            mnode = builder.source_node(item.node_id)
            _collect_selector_refs(
                builder,
                scope_id,
                source_single_field(mnode, "kind_selector"),
                dc,
                eff_seen,
                eff_decls,
                local_vars=local_vars,
                call_keys=call_keys,
            )
            _collect_selector_refs(
                builder,
                scope_id,
                source_single_field(mnode, "length_selector"),
                dc,
                eff_seen,
                eff_decls,
                local_vars=local_vars,
                call_keys=call_keys,
            )
            _visit_expr_item(source_single_field(mnode, "length_expr"))
            for _dim_g, dim_specs_arm in source_decl_dimension_arms(builder, mnode, mnode):
                for dspec in dim_specs_arm:
                    for cid in (dspec.lower_node, dspec.upper_node):
                        if cid is not None:
                            _collect_refs_recursive(
                                builder,
                                scope_id,
                                cid,
                                dc,
                                eff_seen,
                                decls_by_key=eff_decls,
                                local_vars=local_vars,
                                call_keys=call_keys,
                            )
            _visit_expr_item(source_single_field(mnode, "initial_value"))
        elif isinstance(item, SourceSequenceValue):
            for sub in item.items:
                _visit_member_item(sub)
        elif isinstance(item, SourceChoice):
            for alt in item.alternatives:
                for sub in alt.items:
                    _visit_member_item(sub)
        elif isinstance(item, SourceFieldValueChoice):
            for val_alt in item.alternatives:
                _visit_member_item(val_alt.value)

    for mem_item in source_field(type_node, "members"):
        _visit_member_item(mem_item)


def _collect_decl_refs(
    builder: SemanticBuilder,
    scope_id: ScopeID,
    decl_node: SourceNode,
    dc: DiagnosticCollector,
    seen: set[NodeID] | None,
    decls_by_key: Mapping[tuple[ScopeID, str], tuple[Any, ...]] | None,
    *,
    local_vars: frozenset[str] = frozenset(),
    call_keys: frozenset[tuple[NodeID, ScopeID]] | None = None,
) -> None:
    """Collect references in selectors, bounds, and initializers of a Declaration."""
    eff_seen = seen if seen is not None else set()
    eff_decls = decls_by_key if decls_by_key is not None else {}
    _collect_selector_refs(
        builder,
        scope_id,
        source_single_field(decl_node, "kind_selector"),
        dc,
        eff_seen,
        eff_decls,
        local_vars=local_vars,
        call_keys=call_keys,
    )
    _collect_selector_refs(
        builder,
        scope_id,
        source_single_field(decl_node, "length_selector"),
        dc,
        eff_seen,
        eff_decls,
        local_vars=local_vars,
        call_keys=call_keys,
    )
    for var_item in source_field(decl_node, "variables"):
        if isinstance(var_item, SourceChild):
            vnode = builder.source_node(var_item.node_id)
            _collect_selector_refs(
                builder,
                scope_id,
                source_single_field(vnode, "length_selector"),
                dc,
                eff_seen,
                eff_decls,
                local_vars=local_vars,
                call_keys=call_keys,
            )
            for _dim_g, dim_specs_arm in source_decl_dimension_arms(builder, vnode, decl_node):
                for dspec in dim_specs_arm:
                    for cid in (dspec.lower_node, dspec.upper_node):
                        if cid is not None:
                            _collect_refs_recursive(
                                builder,
                                scope_id,
                                cid,
                                dc,
                                eff_seen,
                                decls_by_key=eff_decls,
                                local_vars=local_vars,
                                call_keys=call_keys,
                            )
            init_v = source_single_field(vnode, "initial_value")
            if isinstance(init_v, SourceChild):
                _collect_refs_recursive(
                    builder,
                    scope_id,
                    init_v.node_id,
                    dc,
                    eff_seen,
                    decls_by_key=eff_decls,
                    local_vars=local_vars,
                    call_keys=call_keys,
                )


def _collect_implicit_rule_refs(
    builder: SemanticBuilder,
    scope_id: ScopeID,
    dc: DiagnosticCollector,
    seen: set[NodeID] | None,
    decls_by_key: Mapping[tuple[ScopeID, str], tuple[Any, ...]] | None,
    *,
    local_vars: frozenset[str] = frozenset(),
    call_keys: frozenset[tuple[NodeID, ScopeID]] | None = None,
) -> None:
    """Collect identifier references in non-constant IMPLICIT selector expressions."""
    eff_seen = seen if seen is not None else set()
    eff_decls = decls_by_key if decls_by_key is not None else {}
    for rule in builder.implicit_rules_for_scope(scope_id):
        for expr_node in (rule.length_expr_node, rule.kind_expr_node):
            if expr_node is not None:
                _collect_refs_recursive(
                    builder,
                    scope_id,
                    expr_node,
                    dc,
                    eff_seen,
                    decls_by_key=eff_decls,
                    local_vars=local_vars,
                    is_write_ctx=False,
                    call_keys=call_keys,
                )


class ReferenceInventoryPass(Pass):
    """Build the closed ReferenceID inventory across declarations and statements."""

    name = "reference-inventory"
    description = "Inventory all identifier reference sites per unit scope"
    input_type = dict
    output_type = dict
    requires = {"semantic_builder", "implicit_entities_collected"}
    produces = {"reference_inventory"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        dc = DiagnosticCollector()
        builder: SemanticBuilder | None = ctx.semantic_builder
        if builder is None:
            dc.error("E060", "reference-inventory missing semantic_builder")
            return PassResult.failure(dc, partial_output=input_data)

        decls_by_key = builder.scope_decls_by_key()
        call_keys = frozenset((call.node_id, call.scope_id) for call in builder.calls())
        stmt_func_by_scope_node: dict[tuple[ScopeID, NodeID], Any] = {
            (sf.scope_id, sf.stmt_node_id): sf
            for sf in builder.stmt_funcs()
        }
        for unit in builder.units():
            unit_node: SourceNode = builder.source_node(unit.unit_node_id)
            seen_nodes: set[NodeID] = set()
            hdr_nodes = (
                (unit.prefix_return_kind_node, unit.prefix_return_len_node)
                if unit.unit_kind == "Function" else ()
            )
            for hdr_nid in (*hdr_nodes, unit.bind_c_name_expr_node):
                if hdr_nid is not None:
                    _collect_refs_recursive(
                        builder,
                        unit.unit_scope,
                        hdr_nid,
                        dc,
                        seen_nodes,
                        decls_by_key=decls_by_key, call_keys=call_keys,
                    )
            is_ext_file = builder.is_external_file(unit.unit_node_id.origin.file_id)
            for phase, child_id in iter_unit_body_nodes(builder, unit_node):
                if is_ext_file and phase in (SourceUnitBodyPhase.EXECUTION, SourceUnitBodyPhase.GUARDED):
                    continue
                child = builder.source_node(child_id)
                stmt_func = stmt_func_by_scope_node.get((unit.unit_scope, child_id))
                if stmt_func is not None:
                    dummy_map = dict(zip(stmt_func.dummy_names, stmt_func.dummy_entities))
                    _collect_refs_recursive(builder, unit.unit_scope, stmt_func.body_node_id, dc,
                                            seen_nodes, decls_by_key=decls_by_key, call_keys=call_keys,
                                            stmt_func_dummies=dummy_map)
                    continue
                if child.kind is SourceNodeKind.TYPE_SPECIFICATION and phase in (
                    SourceUnitBodyPhase.SPECIFICATION,
                    SourceUnitBodyPhase.GUARDED,
                ):
                    _collect_type_spec_member_refs(
                        builder,
                        unit.unit_scope,
                        child,
                        dc,
                        seen_nodes,
                        decls_by_key,
                        call_keys=call_keys,
                    )
                    continue
                if child.kind is SourceNodeKind.DECLARATION and phase in (
                    SourceUnitBodyPhase.SPECIFICATION,
                    SourceUnitBodyPhase.GUARDED,
                ):
                    _collect_decl_refs(
                        builder,
                        unit.unit_scope,
                        child,
                        dc,
                        seen_nodes,
                        decls_by_key,
                        call_keys=call_keys,
                    )
                    continue
                child_sp = child.node_id.structural_path
                child_tag = str(child_sp[1]) if len(child_sp) > 1 else ""
                if (
                    phase in (SourceUnitBodyPhase.EXECUTION, SourceUnitBodyPhase.GUARDED)
                    or (phase is SourceUnitBodyPhase.SPECIFICATION and child_tag == "DataStmt")
                ):
                    _collect_refs_recursive(
                        builder,
                        unit.unit_scope,
                        child_id,
                        dc,
                        seen_nodes,
                        decls_by_key=decls_by_key, call_keys=call_keys,
                    )
            for cp in builder.cray_pointers_for_scope(unit.unit_scope):
                for dspec in cp.dim_specs:
                    for cid in (dspec.lower_node, dspec.upper_node):
                        if cid is not None:
                            _collect_refs_recursive(
                                builder,
                                unit.unit_scope,
                                cid,
                                dc,
                                seen_nodes,
                                decls_by_key=decls_by_key, call_keys=call_keys,
                            )
            _collect_implicit_rule_refs(
                builder,
                unit.unit_scope,
                dc,
                seen_nodes,
                decls_by_key,
                call_keys=call_keys,
            )

        ctx.reference_inventory = tuple(rec.reference_id for rec in builder.ref_records())
        if dc.has_errors:
            return PassResult.failure(
                dc, partial_output=input_data, published_outputs=self.produces
            )
        return PassResult.success(input_data, diagnostics=dc)
