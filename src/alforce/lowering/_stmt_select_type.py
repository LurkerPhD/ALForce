"""SELECT RANK and SELECT TYPE lowering helpers for bound_stmt."""

from __future__ import annotations


from alforce.abi.mangle import safe_ident
from alforce.cpp_ir.cpp_types import (
    CppFundamentalType,
    CppNamedType,
    CppReferenceType,
    CppType,
)
from alforce.cpp_ir.expressions import (
    CppBinaryOp,
    CppExpression,
    CppFunctionCall,
    CppLiteral,
    CppMemberAccess,
    CppMethodCall,
    CppReinterpretCast,
    CppStaticCast,
    CppVariableRef,
)
from alforce.cpp_ir.nodes import (
    CppCompound,
    CppExprStmt,
    CppIf,
    CppStatement,
    CppVarDecl,
)
from alforce.hir.bound_program import BoundProgram
from alforce.lowering.bound_guards import (
    expr_rank_in_domain,
    expr_type_in_domain,
)
from alforce.hir.guards import GuardArena
from alforce.hir.semantic_builder import (
    source_field,
    source_scalar_str,
    source_single_field,
)
from alforce.hir.semantic_plans import (
    ShapeForm,
    ShapeSpec,
)
from alforce.hir.semantic_values import (
    AssumedCharacterLength,
    DerivedTypeExpr,
    EntityID,
    IntrinsicCategory,
    IntrinsicTypeExpr,
    NodeID,
    ReferenceID,
    ScopeID,
    UnlimitedPolymorphicTypeExpr,
)
from alforce.hir.source_model import (
    SourceChild,
    SourceScalarValue,
    SourceChoice,
    SourceMappingValue,
    SourceNode,
    SourceSequenceValue,
)
from alforce.intrinsics import runtime_name
from alforce.lowering.bound_array import (
    type_expr_to_cpp,
)
from alforce.lowering.bound_expr import lower_bound_expr


from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from alforce.lowering.bound_stmt import BoundLoweringState
from alforce.lowering._stmt_constructs import _lower_body_fields

def _lower_select_rank_stmt(
    program: BoundProgram,
    arena: GuardArena,
    syntax: SourceNode,
    int_width: int,
    real_width: int,
    emitted_entities: set[EntityID],
    active_state: BoundLoweringState,
) -> list[CppStatement]:
    """Lower SELECT RANK to CppIR."""
    stmts: list[CppStatement]
    sel_fld = source_single_field(syntax, "selector")
    assert isinstance(sel_fld, SourceChild)
    sel_expr = lower_bound_expr(
        program,
        sel_fld.node_id,
        int_width,
        real_width,
        local_vars=active_state.local_vars or None,
        optional_bindings=active_state.optional_bindings,
    )
    sel_rank = expr_rank_in_domain(program, sel_fld.node_id)
    sel_t = expr_type_in_domain(program, sel_fld.node_id)
    sel_is_assumed_rank = False
    sel_ident_name = ""
    sel_src = program.node(sel_fld.node_id).syntax.source
    if len(sel_src.node_id.structural_path) > 1 and sel_src.node_id.structural_path[1] == "Identifier":
        sel_ident_name = (
            source_scalar_str(sel_src, "name") or source_scalar_str(sel_src, "base_name")
        ).strip().lower()
    if sel_ident_name and sel_ident_name in active_state.assumed_rank_vars:
        sel_is_assumed_rank = True
    sel_bnode = program.node(sel_fld.node_id)
    sel_eid: EntityID | None = None
    if isinstance(sel_bnode.records, tuple):
        for _sr in sel_bnode.records:
            if isinstance(_sr, ReferenceID):
                for _src in program.reference(_sr).targets.cases:
                    if sel_eid is None:
                        sel_eid = _src.value
                    for _sd in program.entity(_src.value).declarations:
                        for _ssc in _sd.shape.cases:
                            if isinstance(_ssc.value, ShapeSpec) and any(
                                _sfc.value is ShapeForm.ASSUMED_RANK for _sfc in _ssc.value.form.cases
                            ):
                                sel_is_assumed_rank = True
    if sel_eid is None and sel_ident_name:
        sel_eid = active_state.select_assoc_entities.get(sel_ident_name)
    explicit_assoc_name = source_scalar_str(syntax, "name").strip().lower()
    assoc_name = explicit_assoc_name if (explicit_assoc_name and explicit_assoc_name != sel_ident_name) else ""
    sr_branches_raw: list[SourceMappingValue] = []

    def _collect_sr_branches(val: object) -> None:
        if isinstance(val, SourceMappingValue):
            sr_branches_raw.append(val)
        elif isinstance(val, SourceSequenceValue):
            for s in val.items:
                _collect_sr_branches(s)
        elif isinstance(val, SourceChoice):
            for alt in val.alternatives:
                for s in alt.items:
                    _collect_sr_branches(s)

    for br_item in source_field(syntax, "branches"):
        _collect_sr_branches(br_item)

    if sel_is_assumed_rank:
        from dataclasses import replace as _dc_replace_sr
        from alforce.abi.names import poly_rank0_sync_fn_name as _r0_sync

        bind_name_sr = explicit_assoc_name or sel_ident_name
        base_ar_vars = set(active_state.assumed_rank_vars)
        def_ar_vars = frozenset(base_ar_vars | ({bind_name_sr} if bind_name_sr else set()))
        case_ar_vars = frozenset(base_ar_vars - ({bind_name_sr} if bind_name_sr else set()))
        sa_entities_sr = (
            {**active_state.select_assoc_entities, bind_name_sr: sel_eid}
            if bind_name_sr and sel_eid is not None
            else active_state.select_assoc_entities
        )
        br_state = active_state
        prelude_sr: list[CppStatement] = []
        if assoc_name:
            br_state = _dc_replace_sr(
                active_state,
                local_vars={**active_state.local_vars, assoc_name: assoc_name},
                select_assoc_entities=sa_entities_sr,
            )
            prelude_sr.append(
                CppVarDecl(
                    name=assoc_name,
                    type=CppReferenceType(pointee_type=CppFundamentalType("auto", 0), is_rvalue=True),
                    is_shadow=True,
                    init_expr=sel_expr,
                )
            )
        elif sa_entities_sr is not active_state.select_assoc_entities:
            br_state = _dc_replace_sr(active_state, select_assoc_entities=sa_entities_sr)
        def_state = _dc_replace_sr(br_state, assumed_rank_vars=def_ar_vars)
        case_state = _dc_replace_sr(br_state, assumed_rank_vars=case_ar_vars)
        sel_var_ref = CppVariableRef(name=assoc_name) if assoc_name else sel_expr
        rank_call = CppFunctionCall(name=runtime_name("RANK"), args=[sel_var_ref], is_intrinsic=True)
        tail_sr: list[CppStatement] = _lower_body_fields(
            program, arena, source_field(syntax, "default_body"),
            int_width, real_width, emitted_entities, def_state,
        )
        sel_is_poly = isinstance(sel_t, UnlimitedPolymorphicTypeExpr) or (
            isinstance(sel_t, DerivedTypeExpr) and sel_t.polymorphic
        )
        for br_map in reversed(sr_branches_raw):
            entries = {e.key: e.value for e in br_map.entries}
            g_val = entries.get("guard")
            b_val = entries.get("body")
            if not isinstance(g_val, SourceMappingValue):
                continue
            g_entries = {ge.key: ge.value for ge in g_val.entries}
            kv = g_entries.get("kind")
            rv = g_entries.get("rank")
            g_kind = str(kv.value).strip().lower() if isinstance(kv, SourceScalarValue) else ""
            g_rank = rv.value if isinstance(rv, SourceScalarValue) and isinstance(rv.value, int) else -99
            if g_kind != "rank" or g_rank < 0:
                continue
            body_case = _lower_body_fields(
                program, arena, (b_val,) if b_val is not None else (),
                int_width, real_width, emitted_entities, case_state,
            )
            if bind_name_sr and g_rank == 0:
                active_state.select_counter += 1
                sc_name = f"_f2c_rank0_{bind_name_sr}_{active_state.select_counter}"
                sc_type: CppType = (
                    CppFundamentalType("auto", 0)
                    if sel_is_poly
                    else CppReferenceType(pointee_type=CppFundamentalType("auto", 0))
                )
                r0_prelude: list[CppStatement] = []
                src_for_scalar: CppExpression = sel_var_ref
                if sel_is_poly:
                    desc_alias = f"{sc_name}_sel"
                    r0_prelude.append(
                        CppVarDecl(
                            name=desc_alias,
                            type=CppReferenceType(pointee_type=CppFundamentalType("auto", 0)),
                            init_expr=sel_var_ref,
                        )
                    )
                    src_for_scalar = CppVariableRef(name=desc_alias)
                r0_prelude.extend([
                    CppVarDecl(
                        name=sc_name,
                        type=sc_type,
                        init_expr=CppMethodCall(target=src_for_scalar, method="scalar", args=[]),
                    ),
                    CppVarDecl(
                        name=bind_name_sr,
                        type=sc_type,
                        is_shadow=True,
                        init_expr=CppVariableRef(name=sc_name),
                    ),
                ])
                body_case = r0_prelude + body_case
                if sel_is_poly:
                    body_case.append(
                        CppExprStmt(
                            expr_obj=CppFunctionCall(
                                name=_r0_sync(),
                                args=[CppVariableRef(name=bind_name_sr), CppVariableRef(name=f"{sc_name}_sel")],
                            )
                        )
                    )
            cond_sr = CppBinaryOp(
                left=rank_call,
                op=" == ",
                right=CppLiteral(value=str(g_rank), lit_type="INTEGER"),
            )
            tail_sr = [CppIf(cond_obj=cond_sr, then_body=body_case, else_body=tail_sr)]
        stmts = [CppCompound(stmts=prelude_sr + tail_sr)] if (prelude_sr or tail_sr) else []
    else:
        matched_body_val: object = None
        star_body_val: object = None
        for br_map in sr_branches_raw:
            entries = {e.key: e.value for e in br_map.entries}
            g_val = entries.get("guard")
            b_val = entries.get("body")
            if isinstance(g_val, SourceMappingValue):
                g_entries = {ge.key: ge.value for ge in g_val.entries}
                kv = g_entries.get("kind")
                rv = g_entries.get("rank")
                g_kind = str(kv.value).strip().lower() if isinstance(kv, SourceScalarValue) else ""
                g_rank = rv.value if isinstance(rv, SourceScalarValue) and isinstance(rv.value, int) else -99
                if g_kind == "rank":
                    if g_rank == sel_rank:
                        matched_body_val = b_val
                        break
                    if g_rank == -1 and star_body_val is None:
                        star_body_val = b_val

        chosen_val = matched_body_val if matched_body_val is not None else (
            star_body_val if (star_body_val is not None and sel_rank > 0) else None
        )
        br_state = active_state
        prelude_sr = []
        if assoc_name:
            from dataclasses import replace as _dc_replace_sr
            br_state = _dc_replace_sr(
                active_state,
                local_vars={**active_state.local_vars, assoc_name: assoc_name},
            )
            prelude_sr.append(
                CppVarDecl(
                    name=assoc_name,
                    type=CppReferenceType(pointee_type=CppFundamentalType("auto", 0), is_rvalue=True),
                    is_shadow=True,
                    init_expr=sel_expr,
                )
            )
        if chosen_val is not None:
            body_sr = _lower_body_fields(
                program, arena, (chosen_val,), int_width, real_width, emitted_entities, br_state
            )
        else:
            body_sr = _lower_body_fields(
                program, arena, source_field(syntax, "default_body"), int_width, real_width, emitted_entities, br_state
            )
        stmts = [CppCompound(stmts=prelude_sr + body_sr)]

    return stmts

def _lower_select_type_stmt(
    program: BoundProgram,
    arena: GuardArena,
    syntax: SourceNode,
    int_width: int,
    real_width: int,
    emitted_entities: set[EntityID],
    active_state: BoundLoweringState,
) -> list[CppStatement]:
    """Lower SELECT TYPE to CppIR."""
    stmts: list[CppStatement]
    sel_fld = source_single_field(syntax, "selector")
    assert isinstance(sel_fld, SourceChild)
    sel_expr = lower_bound_expr(
        program, sel_fld.node_id, int_width, real_width,
        local_vars=active_state.local_vars or None,
        optional_bindings=active_state.optional_bindings,
        non_ptr_shadows=active_state.non_ptr_shadows,
    )
    sel_t = expr_type_in_domain(program, sel_fld.node_id)
    sel_rank = expr_rank_in_domain(program, sel_fld.node_id)
    explicit_assoc_name = source_scalar_str(syntax, "name").strip().lower()
    assoc_name = explicit_assoc_name
    if not assoc_name:
        sel_src = program.node(sel_fld.node_id).syntax.source
        if len(sel_src.node_id.structural_path) > 1 and sel_src.node_id.structural_path[1] == "Identifier":
            assoc_name = source_scalar_str(sel_src, "name").strip().lower()
    from alforce.abi.names import poly_assoc_fn_name, poly_class_is_fn_name, poly_type_is_fn_name
    from alforce.abi.types import type_to_string
    from alforce.cpp_ir.expressions import CppDeref
    from alforce.type_mapping import poly_tag_for_cpp_type

    active_state.select_counter += 1
    sel_tmp = f"_f2c_dynsel_{active_state.select_counter}"
    prelude: list[CppStatement] = [
        CppVarDecl(
            name=sel_tmp,
            type=CppReferenceType(pointee_type=CppFundamentalType("auto", 0), is_rvalue=True),
            init_expr=sel_expr,
        )
    ]
    sel_ref = CppVariableRef(name=sel_tmp)
    safe_assoc = safe_ident(assoc_name) if assoc_name else ""
    sel_scope: ScopeID | None = None

    def _find_sel_scope(nid: NodeID) -> ScopeID | None:
        nd_s = program.node(nid)
        if isinstance(nd_s.records, tuple):
            rid_s = next((r for r in nd_s.records if isinstance(r, ReferenceID)), None)
            if rid_s is not None:
                return rid_s.owner
        for fld_s in nd_s.syntax.source.fields:
            for it_s in fld_s.items:
                if isinstance(it_s, SourceChild):
                    res_s = _find_sel_scope(it_s.node_id)
                    if res_s is not None:
                        return res_s
        return None

    sel_scope = _find_sel_scope(sel_fld.node_id)
    scope_rank_st: dict[ScopeID, int] = {}
    _sc_cur = sel_scope
    _sc_depth = 0
    while _sc_cur is not None:
        scope_rank_st[_sc_cur] = _sc_depth
        _sc_depth += 1
        _sc_cur = _sc_cur.parent

    default_state = active_state
    if assoc_name:
        from dataclasses import replace as _dc_replace_st
        default_state = _dc_replace_st(
            active_state,
            local_vars={**active_state.local_vars, assoc_name: safe_assoc},
        )
    chain: list[CppStatement] = _lower_body_fields(
        program,
        arena,
        source_field(syntax, "default_body"),
        int_width,
        real_width,
        emitted_entities,
        default_state,
    )
    if chain and assoc_name:
        chain = [
            CppVarDecl(
                name=safe_assoc,
                type=CppFundamentalType("auto", 0),
                is_shadow=True,
                init_expr=CppFunctionCall(
                    name=poly_assoc_fn_name(),
                    args=[sel_ref],
                ),
            ),
            *chain,
        ]
    branches_raw: list[SourceMappingValue] = []

    def _collect_st_branches(val: object) -> None:
        if isinstance(val, SourceMappingValue):
            branches_raw.append(val)
        elif isinstance(val, SourceSequenceValue):
            for s in val.items:
                _collect_st_branches(s)
        elif isinstance(val, SourceChoice):
            for alt in val.alternatives:
                for s in alt.items:
                    _collect_st_branches(s)

    for br_item in source_field(syntax, "branches"):
        _collect_st_branches(br_item)

    for br_map in reversed(branches_raw):
        entries = {e.key: e.value for e in br_map.entries}
        g_val = entries.get("guard")
        b_val = entries.get("body")
        g_kind = ""
        g_spec = ""
        if isinstance(g_val, SourceMappingValue):
            g_entries = {ge.key: ge.value for ge in g_val.entries}
            kv = g_entries.get("kind")
            sv = g_entries.get("spec")
            from alforce.hir.source_model import SourceScalarValue as _SSV_st
            g_kind = str(kv.value).strip().lower() if isinstance(kv, _SSV_st) else ""
            g_spec = str(sv.value).strip().lower() if isinstance(sv, _SSV_st) and sv.value else ""
        br_state = active_state
        if assoc_name:
            from dataclasses import replace as _dc_replace
            br_state = _dc_replace(
                br_state,
                local_vars={**br_state.local_vars, assoc_name: safe_assoc},
            )
        if assoc_name and g_kind == "type_is" and sel_rank == 0:
            from dataclasses import replace as _dc_replace
            br_state = _dc_replace(br_state, non_ptr_shadows=br_state.non_ptr_shadows | {assoc_name})
        br_body = (
            _lower_body_fields(
                program, arena, (b_val,), int_width, real_width, emitted_entities, br_state
            )
            if b_val is not None
            else []
        )
        if g_kind in ("type_is", "class_is") and g_spec:
            from alforce.hir.bound_program import MissingBoundRecord as _MBR_at
            from alforce.hir.semantic_builder import interface_type_str_to_expr
            from alforce.hir.semantic_values import DefaultKind
            br_t = interface_type_str_to_expr(g_spec)
            if (
                isinstance(br_t, IntrinsicTypeExpr)
                and isinstance(br_t.kind, DefaultKind)
                and "(" in g_spec
                and assoc_name
                and b_val is not None
            ):
                from alforce.hir.semantic_builder import source_actual_nodes as _san_at
                from alforce.hir.source_model import SourceActual as _SA_at
                br_cat = br_t.category

                def _find_assoc_type(v: object) -> IntrinsicTypeExpr | None:
                    stack_at: list[object] = [v]
                    seen_at: set[NodeID] = set()
                    while stack_at:
                        it_at = stack_at.pop()
                        if isinstance(it_at, SourceChild):
                            nid_at = it_at.node_id
                            if nid_at in seen_at:
                                continue
                            seen_at.add(nid_at)
                            try:
                                sn_at = program.node(nid_at).syntax.source
                            except _MBR_at:
                                continue
                            sp_at = sn_at.node_id.structural_path
                            if (
                                len(sp_at) > 1
                                and str(sp_at[1]) == "Identifier"
                                and source_scalar_str(sn_at, "name").strip().lower() == assoc_name
                            ):
                                cand_t = expr_type_in_domain(program, nid_at)
                                if (
                                    isinstance(cand_t, IntrinsicTypeExpr)
                                    and cand_t.category is br_cat
                                    and not isinstance(cand_t.kind, DefaultKind)
                                ):
                                    return cand_t
                            for fld_at in sn_at.fields:
                                stack_at.extend(fld_at.items)
                        elif isinstance(it_at, _SA_at):
                            for aid_at in _san_at(it_at):
                                stack_at.append(SourceChild(aid_at))
                        elif isinstance(it_at, SourceSequenceValue):
                            stack_at.extend(it_at.items)
                        elif isinstance(it_at, SourceChoice):
                            for alt_at in it_at.alternatives:
                                stack_at.extend(alt_at.items)
                        elif isinstance(it_at, SourceMappingValue):
                            for ent_at in it_at.entries:
                                stack_at.append(ent_at.value)
                    return None

                solved_br_t = _find_assoc_type(b_val)
                if solved_br_t is not None:
                    br_t = solved_br_t
            br_cpp: CppType | None = None
            if br_t is not None:
                br_cpp = type_expr_to_cpp(br_t, int_width, real_width, program=program)
            else:
                from alforce.hir.bound_program import MissingBoundRecord as _MBR_st
                best_ly = None
                try:
                    st_records = program.node(syntax.node_id).records
                except _MBR_st:
                    st_records = ()
                if isinstance(st_records, tuple):
                    guard_rid = next(
                        (
                            r for r in st_records
                            if isinstance(r, ReferenceID) and r.field_path == ("guard", g_spec)
                        ),
                        None,
                    )
                    if guard_rid is not None:
                        guard_bref = program.reference(guard_rid)
                        target_eids = {tc.value for tc in guard_bref.targets.cases}
                        best_ly = next(
                            (ly for ly in program.layouts if ly.type_id.defining_entity in target_eids),
                            None,
                        )
                if best_ly is None:
                    best_rank_ly = (2, 10**9)
                    for ly in program.layouts:
                        emit_tname = program.single_name_for(ly.type_id.defining_entity).emitted_name.lower()
                        try:
                            td_src = program.node(ly.type_id.defining_entity.declaration_node).syntax.source
                            raw_tname = source_scalar_str(td_src, "name").strip().lower()
                        except _MBR_st:
                            raw_tname = emit_tname
                        if raw_tname == g_spec:
                            name_tier = 0
                        elif emit_tname == g_spec:
                            name_tier = 1
                        else:
                            continue
                        dist = scope_rank_st.get(ly.type_id.defining_entity.scope, 10**6)
                        rank_ly = (name_tier, dist)
                        if rank_ly < best_rank_ly:
                            best_rank_ly = rank_ly
                            best_ly = ly
                if best_ly is not None:
                    br_cpp = type_expr_to_cpp(
                        DerivedTypeExpr(type_id=best_ly.type_id, polymorphic=False, parameters=()),
                        int_width, real_width, program=program,
                    )
            if br_cpp is not None:
                gname = type_to_string(br_cpp)
                if assoc_name:
                    if sel_rank > 0:
                        is_char_guard = isinstance(br_t, IntrinsicTypeExpr) and br_t.category is IntrinsicCategory.CHARACTER
                        bind_decl: CppStatement = CppVarDecl(
                            name=safe_assoc,
                            type=CppFundamentalType("auto", 0),
                            is_shadow=True,
                            init_expr=CppMethodCall(
                                target=sel_ref,
                                method="char_view" if is_char_guard else f"view<{gname}, {sel_rank}>",
                                args=[],
                            ),
                        )
                    elif g_kind == "class_is":
                        from alforce.type_mapping import class_desc_type_name
                        cd_name = class_desc_type_name(gname)
                        bind_decl = CppVarDecl(
                            name=safe_assoc,
                            type=CppNamedType(name=cd_name),
                            is_shadow=True,
                            init_expr=CppFunctionCall(
                                name=cd_name,
                                args=[
                                    CppReinterpretCast(
                                        target_type=f"{gname}*",
                                        inner=CppMemberAccess(target=sel_ref, member="data"),
                                    ),
                                    CppMethodCall(target=sel_ref, method="resolved_tag", args=[]),
                                ],
                            ),
                        )
                    else:
                        if (
                            isinstance(br_t, IntrinsicTypeExpr)
                            and br_t.category is IntrinsicCategory.CHARACTER
                            and isinstance(br_t.character_length, AssumedCharacterLength)
                        ):
                            from alforce.type_mapping import fstring_view_type_name
                            fv_name = fstring_view_type_name()
                            bind_decl = CppVarDecl(
                                name=safe_assoc,
                                type=CppNamedType(name=fv_name),
                                is_shadow=True,
                                init_expr=CppFunctionCall(
                                    name=fv_name,
                                    args=[
                                        CppStaticCast(
                                            target_type="char*",
                                            inner=CppMemberAccess(target=sel_ref, member="data"),
                                        ),
                                        CppMemberAccess(target=sel_ref, member="len"),
                                    ],
                                ),
                            )
                        else:
                            cast_cls = (
                                CppReinterpretCast
                                if isinstance(sel_t, (DerivedTypeExpr, UnlimitedPolymorphicTypeExpr))
                                else CppStaticCast
                            )
                            bind_decl = CppVarDecl(
                                name=safe_assoc,
                                type=CppReferenceType(pointee_type=br_cpp),
                                is_shadow=True,
                                init_expr=CppDeref(
                                    inner=cast_cls(
                                        target_type=f"{gname}*",
                                        inner=CppMemberAccess(target=sel_ref, member="data"),
                                    )
                                ),
                            )
                    br_body = [bind_decl, *br_body]
                fn_is = poly_class_is_fn_name() if g_kind == "class_is" else poly_type_is_fn_name()
                tag_info = poly_tag_for_cpp_type(br_cpp)
                tag_expr = tag_info[0] if tag_info is not None else "nullptr"
                tag_kind = str(tag_info[1]) if tag_info is not None else "0"
                cond = CppFunctionCall(
                    name=fn_is,
                    args=[sel_ref, CppLiteral(value=tag_expr), CppLiteral(value=tag_kind)],
                )
                chain = [CppIf(cond_obj=cond, then_body=br_body, else_body=chain)]
            else:
                chain = br_body
        else:
            chain = br_body
    stmts = [CppCompound(stmts=prelude + chain)]

    return stmts
