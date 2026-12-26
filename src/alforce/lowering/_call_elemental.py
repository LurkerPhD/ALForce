"""Elemental loop call lowering."""

from __future__ import annotations

from collections.abc import Mapping

from alforce.cpp_ir.cpp_types import CppType
from alforce.cpp_ir.expressions import (
    CppExpression,
    CppStaticCast,
)
from alforce.cpp_ir.nodes import CppStatement
from alforce.hir.bound_program import BoundProgram
from alforce.hir.guards import GuardArena, GuardID
from alforce.hir.semantic_plans import ArgumentPlan
from alforce.hir.semantic_values import EntityID, IntentMode, IntrinsicTypeExpr, NodeID
from alforce.lowering.bound_context import OptionalBindings
from alforce.lowering._call_slot import (
    _absent_by_value_expr,
    _actual_is_alloc_or_ptr,
    _cast_by_value_expr,
    _cpp_type,
    _first_live_arg_plan,
    _length,
    _slot_tag,
)

def _lower_elemental_loop_call(
    program: BoundProgram,
    arena: GuardArena,
    plan: object,
    variant: object,
    domain: object,
    int_width: int,
    real_width: int,
    local_vars: Mapping[str, str] | None,
    optional: OptionalBindings | None,
    *,
    is_function: bool,
    elem_cpp_type: CppType | None = None,
    non_ptr_shadows: frozenset[str] = frozenset(),
) -> tuple[list[CppStatement], CppExpression | None]:
    """Lower a user ELEMENTAL call with array actuals into a 1-based Fortran loop nest."""
    from alforce.abi.names import (
        char_value_fn_name,
        copy_array_value_fn_name,
        default_int_type_name,
        default_real_type_name,
        elem_extent_of_fn_name,
        target_object_fn_name,
    )
    from alforce.cpp_ir.cpp_types import CppFundamentalType, CppNamedType, CppReferenceType
    from alforce.cpp_ir.expressions import (
        CppBinaryOp,
        CppConditional,
        CppF2CAbiCall,
        CppF2CArg,
        CppFunctionCall,
        CppLiteral,
        CppMethodCall,
        CppPtrDeref,
        CppTemplateInstantiation,
        CppVariableRef,
    )
    from alforce.cpp_ir.nodes import CppExprStmt, CppFor, CppVarDecl
    from alforce.hir.semantic_plans import (
        AbsentActual,
        BoundProcedureTarget,
        CallPlan,
        CallVariant,
        DispatchKind,
        ExternalContract,
        FormalSlot,
        LinkageKind,
        PassingKind,
        PresenceRule,
        ProcedurePlan,
        ResultKind,
        ResultProtocol,
    )
    from alforce.hir.semantic_values import (
        DefaultCharacterLength,
        DerivedTypeExpr,
        EntityID,
        ExplicitCharacterLength,
        GuardID,
        IntegerLiteral,
        IntrinsicCategory,
        NodeID,
        ReferenceID,
        SpecificationCharacterLength,
        UnlimitedPolymorphicTypeExpr,
    )
    from alforce.lowering.bound_expr import lower_bound_expr
    from alforce.type_mapping import (
        ARR_TEMPLATE,
        f2c_len_type_name,
        fstring_dyn_type_name,
        fstring_type_name,
        fstring_view_type_name,
    )

    assert isinstance(plan, CallPlan) and isinstance(variant, CallVariant)
    assert isinstance(domain, GuardID)
    from alforce.cpp_ir.emitter import emit_type

    target_is_bind_c = False
    target_proc_plan: ProcedurePlan | None = None
    if isinstance(variant.target, BoundProcedureTarget):
        t_proc = program.operation(variant.target.procedure_plan)
        if isinstance(t_proc, ProcedurePlan):
            target_proc_plan = t_proc
            target_is_bind_c = t_proc.linkage is LinkageKind.BIND_C
    elif hasattr(variant.target, "linkage"):
        target_is_bind_c = variant.target.linkage is LinkageKind.BIND_C

    setup: list[CppStatement] = []
    has_writable_arr = (
        not is_function
        and any(
            ap.actual_rank > 0
            and ap.dummy_intent is not IntentMode.IN
            and ap.representation is not PassingKind.BY_VALUE
            for g in plan.argument_slots
            for ap in (_first_live_arg_plan(g, domain, arena),)
        )
    )
    lead_rank = 1
    lead_var = ""
    lead_is_opt = False
    slot_info: list[
        tuple[ArgumentPlan, str, bool, bool, CppExpression | None, CppExpression | None, CppExpression | None, bool]
    ] = []
    for number, group in enumerate(plan.argument_slots):
        active = _first_live_arg_plan(group, domain, arena)
        binding = active.actual_binding
        act = binding.actual
        source = binding.optional_source_entity
        ptr_name = (
            optional.optional_ptr_names.get(source)
            if optional and isinstance(source, EntityID) and not binding.optional_source_is_value
            else None
        )
        value_flag = (
            optional.optional_value_flags.get(source)
            if optional and isinstance(source, EntityID) and binding.optional_source_is_value
            else None
        )
        opt_cond: CppExpression | None = (
            CppVariableRef(name=ptr_name or value_flag or "")
            if active.presence is PresenceRule.OPTIONAL_FORWARD and (ptr_name or value_flag)
            else None
        )
        if isinstance(act, AbsentActual):
            slot_info.append((active, "", False, True, None, None, None, False))
            continue
        if not isinstance(act, NodeID):
            val_expr: CppExpression = CppLiteral(value="0", lit_type="INTEGER")
            act_tag = ""
        else:
            act_sp = program.node(act).syntax.source.node_id.structural_path
            act_tag = str(act_sp[1]) if len(act_sp) > 1 else ""
            if (
                opt_cond is not None
                and ptr_name
                and active.actual_rank == 0
                and active.representation is PassingKind.BY_REFERENCE
                and not active.hidden_char_len_needed
            ):
                slot_info.append((active, "", False, False, opt_cond, CppVariableRef(name=ptr_name), None, False))
                continue
            if opt_cond is not None and ptr_name and active.actual_rank == 0 and active.representation is PassingKind.BY_VALUE:
                dummy_cpp = _cpp_type(active.dummy_type, int_width, real_width, program=program)
                empty = _absent_by_value_expr(dummy_cpp)
                sname_val = f"_f2c_el_s{number}"
                setup.append(
                    CppVarDecl(
                        name=sname_val,
                        type=dummy_cpp,
                        init_expr=CppConditional(
                            condition=opt_cond,
                            when_true=_cast_by_value_expr(
                                dummy_cpp,
                                CppPtrDeref(ptr_name=ptr_name, target_type=emit_type(dummy_cpp)),
                                active.actual_type,
                            ),
                            when_false=empty,
                        ),
                    )
                )
                slot_info.append((active, sname_val, False, False, opt_cond, None, None, False))
                continue
            val_expr = lower_bound_expr(
                program, act, int_width, real_width, local_vars,
                optional_bindings=optional, non_ptr_shadows=non_ptr_shadows,
            )
        if active.actual_rank > 0:
            vname = f"_f2c_el_a{number}"
            is_poly_arr_el = (
                isinstance(active.actual_type, UnlimitedPolymorphicTypeExpr)
                or (isinstance(active.actual_type, DerivedTypeExpr) and active.actual_type.polymorphic)
            )
            should_materialize = (
                opt_cond is None
                and not is_poly_arr_el
                and not active.actual_is_char_array
                and (is_function or active.dummy_intent is IntentMode.IN or not active.actual_is_definable)
                and (has_writable_arr or active.actual_is_section)
            )
            if should_materialize:
                # Materialize read-only section or potentially aliased input arrays into
                # an owning 1-based array before the elemental loop (F2018 15.8.3).
                if act_tag == "Identifier" and active.actual_is_definable and not active.actual_is_section:
                    raw_ref: CppExpression = val_expr
                else:
                    raw_vname = f"_f2c_el_raw_{number}"
                    setup.append(CppVarDecl(name=raw_vname, type=CppFundamentalType("auto", 0), init_expr=val_expr))
                    raw_ref = CppVariableRef(name=raw_vname)
                mat_extents = CppTemplateInstantiation(
                    template_name="std::array",
                    template_args=["int", str(active.actual_rank)],
                    ctor_args=[
                        CppStaticCast(
                            target_type="int",
                            inner=CppFunctionCall(
                                name=elem_extent_of_fn_name(),
                                args=[raw_ref, CppLiteral(value=str(dim), lit_type="INTEGER")],
                            ),
                        )
                        for dim in range(active.actual_rank)
                    ],
                    is_aggregate=True,
                )
                setup.append(
                    CppVarDecl(
                        name=vname,
                        type=CppFundamentalType("auto", 0),
                        init_expr=CppFunctionCall(
                            name=copy_array_value_fn_name(active.actual_rank),
                            args=[raw_ref, mat_extents],
                        ),
                    )
                )
            else:
                arr_t: CppType = (
                    CppReferenceType(pointee_type=CppFundamentalType("auto", 0))
                    if act_tag == "Identifier" and (active.actual_is_definable or opt_cond is not None) and not active.actual_is_section
                    else CppFundamentalType("auto", 0)
                )
                setup.append(CppVarDecl(name=vname, type=arr_t, init_expr=val_expr))
            if not lead_var or (lead_is_opt and opt_cond is None):
                lead_var = vname
                lead_rank = active.actual_rank
                lead_is_opt = opt_cond is not None
            arr_len_expr: CppExpression | None = None
            if active.hidden_char_len_needed and active.actual_is_char_array:
                raw_len = _length(CppVariableRef(name=vname), active)
                if opt_cond is not None:
                    raw_len = CppConditional(
                        condition=opt_cond,
                        when_true=raw_len,
                        when_false=CppStaticCast(target_type=f2c_len_type_name(), inner=CppLiteral(value="0")),
                    )
                lname = f"_f2c_el_len_{number}"
                setup.append(CppVarDecl(name=lname, type=CppNamedType(name=f2c_len_type_name()), init_expr=raw_len))
                arr_len_expr = CppVariableRef(name=lname)
            slot_info.append((active, vname, True, False, opt_cond, None, arr_len_expr, False))
        else:
            sname_val = f"_f2c_el_s{number}"
            is_char_scalar = (
                isinstance(active.actual_type, IntrinsicTypeExpr)
                and active.actual_type.category is IntrinsicCategory.CHARACTER
            )
            is_poly_el_dum_sc = isinstance(active.dummy_type, UnlimitedPolymorphicTypeExpr) or (
                isinstance(active.dummy_type, DerivedTypeExpr) and active.dummy_type.polymorphic
            )
            formal_is_alloc_or_ptr_sc = (
                isinstance(binding.dummy_entity, EntityID)
                and program.has_entity(binding.dummy_entity)
                and any(
                    rc.value.allocatable or rc.value.pointer
                    for fd in program.entity(binding.dummy_entity).declarations
                    for rc in fd.role.cases
                )
            )
            is_scalar_desc_to_non_desc = (
                active.actual_is_descriptor
                and not is_poly_el_dum_sc
                and not formal_is_alloc_or_ptr_sc
                and not binding.parenthesized
                and active.representation is PassingKind.BY_REFERENCE
            )
            actual_alloc_or_ptr_sc = (
                opt_cond is None
                and not formal_is_alloc_or_ptr_sc
                and active.hidden_presence_needed
                and _actual_is_alloc_or_ptr(program, binding, active)
            )
            sc_t: CppType
            init_sc: CppExpression
            if actual_alloc_or_ptr_sc:
                opt_cond = CppBinaryOp(
                    left=CppFunctionCall(
                        name=target_object_fn_name(),
                        args=[CppVariableRef(name=sname_val)],
                        is_intrinsic=True,
                    ),
                    op=" != ",
                    right=CppLiteral(value="nullptr"),
                )
                sc_t = (
                    CppReferenceType(pointee_type=CppFundamentalType("auto", 0))
                    if act_tag == "Identifier" and active.actual_is_definable and not active.actual_is_section
                    else CppFundamentalType("auto", 0)
                )
                init_sc = val_expr
            elif is_char_scalar and not active.actual_is_definable:
                cv_arg = (
                    val_expr.args[0]
                    if isinstance(val_expr, CppFunctionCall)
                    and val_expr.name == target_object_fn_name()
                    and len(val_expr.args) == 1
                    else val_expr
                )
                sc_t = CppNamedType(name=fstring_dyn_type_name())
                init_sc = CppFunctionCall(
                    name=fstring_dyn_type_name(),
                    args=[CppFunctionCall(name=char_value_fn_name(), args=[cv_arg])],
                )
            elif is_scalar_desc_to_non_desc:
                # Keep the scalar descriptor (scalar_ptr/scalar_alloc) un-dereferenced so
                # unassociated/unallocated actuals lower to nullptr for OPTIONAL checks.
                sc_t = (
                    CppReferenceType(pointee_type=CppFundamentalType("auto", 0))
                    if act_tag == "Identifier" and active.actual_is_definable and not active.actual_is_section
                    else CppFundamentalType("auto", 0)
                )
                init_sc = val_expr
            else:
                val_cpp: CppType
                if (
                    isinstance(active.actual_type, UnlimitedPolymorphicTypeExpr)
                    or (isinstance(active.actual_type, DerivedTypeExpr) and active.actual_type.polymorphic)
                ):
                    val_cpp = CppFundamentalType("auto", 0)
                else:
                    val_cpp = _cpp_type(active.actual_type, int_width, real_width, program=program)
                    if val_cpp == CppFundamentalType("void", 0):
                        val_cpp = _cpp_type(active.dummy_type, int_width, real_width, program=program)
                # A scalar derived-type variable bound to a non-definable dummy is
                # associated by reference (F2018 15.5.2.4), never copied.
                bind_derived_by_ref = (
                    isinstance(val_expr, CppVariableRef)
                    and isinstance(active.actual_type, DerivedTypeExpr)
                    and not active.actual_type.polymorphic
                    and not has_writable_arr
                    and not binding.parenthesized
                    and active.representation is PassingKind.BY_REFERENCE
                )
                sc_t = (
                    CppReferenceType(pointee_type=CppFundamentalType("auto", 0))
                    if act_tag == "Identifier"
                    and not active.actual_is_section
                    and (active.actual_is_definable or bind_derived_by_ref)
                    else CppFundamentalType("auto", 0)
                    if val_cpp == CppFundamentalType("void", 0)
                    else val_cpp
                )
                init_sc = val_expr
            if opt_cond is not None and value_flag and active.representation is PassingKind.BY_VALUE:
                dummy_cpp = _cpp_type(active.dummy_type, int_width, real_width, program=program)
                sc_t = dummy_cpp
                empty = _absent_by_value_expr(dummy_cpp)
                init_sc = CppConditional(
                    condition=opt_cond,
                    when_true=_cast_by_value_expr(dummy_cpp, init_sc, active.actual_type),
                    when_false=empty,
                )
            setup.append(CppVarDecl(name=sname_val, type=sc_t, init_expr=init_sc))
            slot_info.append((active, sname_val, False, False, opt_cond, None, None, is_scalar_desc_to_non_desc))

    char_res_dyn = False
    char_res_len_expr: CppExpression | None = None
    char_res_elem_t_str: str | None = None
    if is_function and isinstance(variant.result, ResultProtocol) and variant.result.kind is ResultKind.CHARACTER_BUFFER:
        from alforce.lowering.bound_guards import guarded_comp_type_or_none as _gct_cbuf
        sel_res_type = _gct_cbuf(variant.result.type, domain, arena)
        char_len = getattr(sel_res_type, "character_length", None)
        if isinstance(char_len, ExplicitCharacterLength) and isinstance(char_len.expression, IntegerLiteral):
            char_res_elem_t_str = fstring_type_name(char_len.expression.value)
            char_res_len_expr = CppLiteral(value=str(char_len.expression.value))
        elif isinstance(char_len, DefaultCharacterLength):
            char_res_elem_t_str = fstring_type_name(1)
            char_res_len_expr = CppLiteral(value="1")
        elif isinstance(char_len, SpecificationCharacterLength):
            from alforce.abi.names import char_array_elem_len_fn_name
            from alforce.hir.semantic_builder import source_scalar_str
            from alforce.hir.source_model import (
                GuardedExpressionActual,
                SourceActual,
                SourceChild,
                SourceChoice,
                SourceMappingValue,
                SourceSequenceValue,
            )

            formal_map_el: dict[EntityID, list[tuple[GuardID, int, FormalSlot]]] = {}
            if target_proc_plan is not None:
                for index_c, formal_group_c in enumerate(target_proc_plan.formal_slots):
                    for formal_case_c in formal_group_c.cases:
                        formal_map_el.setdefault(formal_case_c.value.dummy_entity, []).append(
                            (formal_case_c.guard, index_c, formal_case_c.value)
                        )
            aliases_el: dict[str, str] = {}
            seen_el: set[NodeID] = set()

            def _collect_el_char_refs(nid_c: NodeID) -> None:
                if nid_c in seen_el:
                    return
                seen_el.add(nid_c)
                bnd_c = program.node(nid_c)
                if isinstance(bnd_c.records, tuple):
                    for rec_c in bnd_c.records:
                        if not isinstance(rec_c, ReferenceID):
                            continue
                        ref_c = program.reference(rec_c)
                        for tc_c in ref_c.targets.cases:
                            ent_c = formal_map_el.get(tc_c.value)
                            if ent_c is None:
                                continue
                            idx_c = ent_c[0][1]
                            rname_c = source_scalar_str(bnd_c.syntax.source, "name").lower()
                            if not rname_c or rname_c in aliases_el:
                                continue
                            s_act, s_vtext, s_is_arr, s_abs, _, _, s_arr_len, _s_desc_nd = slot_info[idx_c]
                            if s_abs:
                                continue
                            al_c = f"_f2c_el_rb_{idx_c}"
                            if s_is_arr and s_act.actual_is_char_array:
                                len_init = s_arr_len or CppStaticCast(
                                    target_type=f2c_len_type_name(),
                                    inner=CppFunctionCall(
                                        name=char_array_elem_len_fn_name(),
                                        args=[CppVariableRef(name=s_vtext)],
                                    ),
                                )
                                setup.append(
                                    CppVarDecl(
                                        name=al_c,
                                        type=CppNamedType(name=fstring_view_type_name()),
                                        init_expr=CppFunctionCall(
                                            name=fstring_view_type_name(),
                                            args=[
                                                CppStaticCast(target_type="char*", inner=CppLiteral(value="nullptr")),
                                                len_init,
                                            ],
                                        ),
                                    )
                                )
                                aliases_el[rname_c] = al_c
                            elif s_vtext:
                                aliases_el[rname_c] = s_vtext

                def _walk_el(it_c: object) -> None:
                    if isinstance(it_c, SourceChild):
                        _collect_el_char_refs(it_c.node_id)
                    elif isinstance(it_c, SourceActual):
                        if isinstance(it_c.value, GuardedExpressionActual):
                            _walk_el(it_c.value.choice)
                        else:
                            _collect_el_char_refs(it_c.value.expression_node)
                    elif isinstance(it_c, SourceSequenceValue):
                        for sub_c in it_c.items:
                            _walk_el(sub_c)
                    elif isinstance(it_c, SourceMappingValue):
                        for ent_c_m in it_c.entries:
                            _walk_el(ent_c_m.value)
                    elif isinstance(it_c, SourceChoice):
                        for alt_c in it_c.alternatives:
                            for sub_c in alt_c.items:
                                _walk_el(sub_c)

                for fld_c in bnd_c.syntax.source.fields:
                    for it_c in fld_c.items:
                        _walk_el(it_c)

            _collect_el_char_refs(char_len.expression_node)
            el_len_init = lower_bound_expr(
                program, char_len.expression_node, int_width, real_width, aliases_el, optional_bindings=optional
            )
            setup.append(
                CppVarDecl(
                    name="_f2c_el_res_len",
                    type=CppNamedType(name=f2c_len_type_name()),
                    init_expr=CppStaticCast(target_type=f2c_len_type_name(), inner=el_len_init),
                )
            )
            char_res_elem_t_str = fstring_dyn_type_name()
            char_res_len_expr = CppVariableRef(name="_f2c_el_res_len")
            char_res_dyn = True
        else:
            raise ValueError("elemental character function result has no sealed length")

    idx_vars = [f"_f2c_el_i{d}" for d in range(lead_rank)]
    idx_args: list[CppExpression] = [CppVariableRef(name=iv) for iv in idx_vars]
    per_elem_stmts: list[CppStatement] = []
    arg_exprs: list[CppExpression] = []
    flag_exprs: list[CppExpression] = []
    len_exprs: list[CppExpression] = []
    for number, (act_slot, vtext, is_arr, is_absent, opt_cond, opt_ptr_direct, arr_len_expr, is_scalar_desc_to_non_desc) in enumerate(slot_info):
        if is_absent:
            dummy_cpp = _cpp_type(act_slot.dummy_type, int_width, real_width, program=program)
            arg_exprs.append(
                _absent_by_value_expr(dummy_cpp)
                if act_slot.representation is PassingKind.BY_VALUE
                else CppLiteral(value="nullptr")
            )
            if act_slot.hidden_presence_needed:
                flag_exprs.append(CppLiteral(value="false"))
            if act_slot.hidden_char_len_needed:
                len_exprs.append(CppStaticCast(target_type=f2c_len_type_name(), inner=CppLiteral(value="0")))
            continue
        if opt_ptr_direct is not None:
            arg_exprs.append(opt_ptr_direct)
            if act_slot.hidden_presence_needed:
                flag_exprs.append(opt_cond or opt_ptr_direct)
            continue

        sname = f"_f2c_slot_{_slot_tag(number)}"
        from alforce.hir.semantic_values import DerivedTypeExpr as _DTE_el, UnlimitedPolymorphicTypeExpr as _UPTE_el
        from alforce.cpp_ir.expressions import CppUnaryOp as _CUO_el
        is_poly_el_act = isinstance(act_slot.actual_type, _DTE_el) and act_slot.actual_type.polymorphic
        is_poly_el_dum = isinstance(act_slot.dummy_type, _UPTE_el) or (
            isinstance(act_slot.dummy_type, _DTE_el) and act_slot.dummy_type.polymorphic
        )
        if is_arr:
            raw_el: CppExpression = CppFunctionCall(name=vtext, args=idx_args)
            if is_poly_el_act and not is_poly_el_dum:
                raw_el = _CUO_el(op="*", operand=CppMethodCall(target=raw_el, method="ptr", args=[]))
        else:
            raw_el = CppVariableRef(name=vtext)
            if is_poly_el_act and not is_poly_el_dum and not is_scalar_desc_to_non_desc:
                raw_el = _CUO_el(op="*", operand=CppMethodCall(target=raw_el, method="ptr", args=[]))
        if is_poly_el_dum:
            from alforce.abi.call_lowering import class_descriptor_arg, poly_descriptor_arg
            from alforce.cpp_ir.cpp_types import CppTemplateType as _CTT_el, KIND_CLASS_DESC as _KCD_el
            from alforce.abi.types import type_to_string as _tts_el
            from alforce.type_mapping import (
                class_desc_type_name as _cdtn_el,
                unlimited_polymorphic_cpp_type as _upct_el,
            )
            if isinstance(act_slot.actual_type, _UPTE_el):
                el_cpp: CppType = _upct_el()
            else:
                el_cpp = _cpp_type(act_slot.actual_type, int_width, real_width, program=program)
                if is_poly_el_act:
                    el_cpp = _CTT_el(kind=_KCD_el, name=_cdtn_el(_tts_el(el_cpp)), element_type=el_cpp)
            if isinstance(act_slot.dummy_type, _UPTE_el):
                el_wrapped = poly_descriptor_arg(raw_el, el_cpp, int_width, real_width)
            else:
                el_wrapped = class_descriptor_arg(
                    raw_el, int_width, real_width, tagged=True, actual_cpp_type=el_cpp
                )
            if isinstance(el_wrapped, CppF2CArg) and (el_wrapped.inner != raw_el or is_arr):
                el_desc_name = f"_f2c_el_desc_{number}"
                per_elem_stmts.append(
                    CppVarDecl(
                        name=el_desc_name,
                        type=CppFundamentalType("auto", 0),
                        init_expr=el_wrapped.inner,
                    )
                )
                el_wrapped = CppF2CArg(
                    inner=CppVariableRef(name=el_desc_name),
                    int_width=int_width,
                    real_width=real_width,
                )
            per_elem_stmts.append(
                CppVarDecl(
                    name=sname,
                    type=CppFundamentalType("auto", 0),
                    init_expr=el_wrapped,
                )
            )
            arg_exprs.append(CppVariableRef(name=sname))
        elif act_slot.representation is PassingKind.BY_VALUE:
            dummy_cpp = _cpp_type(act_slot.dummy_type, int_width, real_width, program=program)
            if target_is_bind_c and (
                (isinstance(raw_el, CppLiteral) and raw_el.value == "nullptr")
                or (isinstance(raw_el, CppVariableRef) and raw_el.safe_name == "nullptr")
            ):
                val_arg_init: CppExpression = CppLiteral(value="nullptr")
            else:
                converted_el = _cast_by_value_expr(dummy_cpp, raw_el, act_slot.actual_type)
                val_arg_init = (
                    CppConditional(
                        condition=opt_cond,
                        when_true=converted_el,
                        when_false=_absent_by_value_expr(dummy_cpp),
                    )
                    if opt_cond is not None
                    else converted_el
                )
            per_elem_stmts.append(
                CppVarDecl(name=sname, type=CppFundamentalType("auto", 0), init_expr=val_arg_init)
            )
            arg_exprs.append(CppVariableRef(name=sname))
        elif is_scalar_desc_to_non_desc:
            tobj = CppFunctionCall(name=target_object_fn_name(), args=[raw_el], is_intrinsic=True)
            slot_init: CppExpression = (
                CppConditional(condition=opt_cond, when_true=tobj, when_false=CppLiteral(value="nullptr"))
                if opt_cond is not None
                else tobj
            )
            per_elem_stmts.append(CppVarDecl(name=sname, type=CppFundamentalType("auto", 0), init_expr=slot_init))
            arg_exprs.append(CppVariableRef(name=sname))
        elif opt_cond is not None:
            # Keep ``f2c_arg(raw_el)`` inside the call's full-expression so any
            # prvalue returned by a lazy element expression (``_ew_*::operator()``)
            # stays alive until the elemental callee returns (runtime/common.h).
            arg_exprs.append(
                CppConditional(
                    condition=opt_cond,
                    when_true=CppF2CArg(inner=raw_el, int_width=int_width, real_width=real_width),
                    when_false=CppLiteral(value="nullptr"),
                )
            )
        else:
            # Same full-expression lifetime contract as ``bound_call.py``.
            arg_exprs.append(CppF2CArg(inner=raw_el, int_width=int_width, real_width=real_width))
        if act_slot.hidden_presence_needed:
            if is_scalar_desc_to_non_desc:
                flag_exprs.append(
                    CppBinaryOp(left=CppVariableRef(name=sname), op=" != ", right=CppLiteral(value="nullptr"))
                )
            else:
                flag_exprs.append(opt_cond if opt_cond is not None else CppLiteral(value="true"))
        if act_slot.hidden_char_len_needed:
            if arr_len_expr is not None:
                len_exprs.append(arr_len_expr)
            else:
                sc_len = _length(raw_el, act_slot)
                if opt_cond is not None:
                    sc_len = CppConditional(
                        condition=opt_cond,
                        when_true=sc_len,
                        when_false=CppStaticCast(target_type=f2c_len_type_name(), inner=CppLiteral(value="0")),
                    )
                len_exprs.append(sc_len)

    res_name = "_f2c_el_res"
    res_prefix_args: list[CppExpression] = []
    if is_function:
        if (
            char_res_elem_t_str is None
            and isinstance(variant.result, ResultProtocol)
            and variant.result.kind is ResultKind.VALUE
        ):
            from alforce.hir.semantic_values import SpecificationCharacterLength as _SCL_el_val
            from alforce.lowering.bound_guards import guarded_comp_type_or_none as _gct_el_val
            sel_val_t = _gct_el_val(variant.result.type, domain, arena)
            if (
                isinstance(sel_val_t, IntrinsicTypeExpr)
                and sel_val_t.category is IntrinsicCategory.CHARACTER
                and isinstance(sel_val_t.character_length, _SCL_el_val)
            ):
                char_res_elem_t_str = fstring_dyn_type_name()
        elem_t_str = (
            char_res_elem_t_str
            if char_res_elem_t_str is not None
            else (emit_type(elem_cpp_type) if elem_cpp_type is not None else default_real_type_name(real_width))
        )
        setup.append(
            CppVarDecl(
                name=res_name,
                type=CppFundamentalType("auto", 0),
                init_expr=CppTemplateInstantiation(
                    template_name=ARR_TEMPLATE,
                    template_args=[elem_t_str, str(lead_rank)],
                    ctor_args=[
                        CppTemplateInstantiation(
                            template_name="std::array",
                            template_args=["int", str(lead_rank)],
                            ctor_args=[
                                CppStaticCast(
                                    target_type="int",
                                    inner=CppFunctionCall(
                                        name=elem_extent_of_fn_name(),
                                        args=[
                                            CppVariableRef(name=lead_var),
                                            CppLiteral(value=str(d), lit_type="INTEGER"),
                                        ],
                                    ),
                                )
                                for d in range(lead_rank)
                            ],
                            is_aggregate=True,
                        )
                    ],
                ),
            )
        )
        if char_res_len_expr is not None:
            el_cell = CppFunctionCall(name=res_name, args=idx_args)
            if char_res_dyn:
                per_elem_stmts.append(
                    CppExprStmt(expr_obj=CppMethodCall(target=el_cell, method="resize", args=[char_res_len_expr]))
                )
            res_prefix_args = [
                CppStaticCast(target_type="void*", inner=CppMethodCall(target=el_cell, method="data")),
                CppStaticCast(target_type=f2c_len_type_name(), inner=char_res_len_expr),
            ]

    call_args: list[CppExpression] = [*res_prefix_args, *arg_exprs, *flag_exprs, *len_exprs]
    if variant.dispatch is DispatchKind.DYNAMIC:
        from alforce.lowering.bound_call import _build_dynamic_binding_fn_ptr
        dyn_fn_expr = _build_dynamic_binding_fn_ptr(
            program, arena, plan, variant, domain, int_width, real_width,
            local_vars, optional, non_ptr_shadows, len(flag_exprs),
        )
        setup.append(
            CppVarDecl(
                name="_f2c_el_fn",
                type=CppFundamentalType("auto", 0),
                init_expr=dyn_fn_expr,
            )
        )
        inv: CppExpression = CppFunctionCall(name="_f2c_el_fn", args=call_args)
    elif isinstance(variant.target, BoundProcedureTarget):
        proc_plan = program.operation(variant.target.procedure_plan)
        assert isinstance(proc_plan, ProcedurePlan)
        if proc_plan.linkage is LinkageKind.INTERNAL:
            inv = CppFunctionCall(
                name=program.name_for(variant.target.entity, domain, arena).emitted_name, args=call_args
            )
        else:
            inv = CppF2CAbiCall(name="", symbol=proc_plan.fixed_abi_name, args=call_args)
    else:
        assert isinstance(variant.target, ExternalContract)
        inv = CppF2CAbiCall(name="", symbol=variant.target.fixed_abi_name, args=call_args)

    if is_function:
        if char_res_len_expr is not None:
            per_elem_stmts.append(CppExprStmt(expr_obj=inv))
        else:
            per_elem_stmts.append(
                CppExprStmt(
                    expr_obj=CppBinaryOp(
                        left=CppFunctionCall(name=res_name, args=idx_args),
                        op=" = ",
                        right=inv,
                    )
                )
            )
    else:
        per_elem_stmts.append(CppExprStmt(expr_obj=inv))

    loop_body: list[CppStatement] = per_elem_stmts
    for d in reversed(range(lead_rank)):
        iv = idx_vars[d]
        int_t = default_int_type_name(4)
        cond_hi = CppStaticCast(
            target_type="int",
            inner=CppFunctionCall(
                name=elem_extent_of_fn_name(),
                args=[CppVariableRef(name=lead_var), CppLiteral(value=str(d), lit_type="INTEGER")],
            ),
        )
        loop_body = [
            CppFor(
                init=f"{int_t} {iv} = 1",
                cond_obj=CppBinaryOp(left=CppVariableRef(name=iv), op=" <= ", right=cond_hi),
                incr=f"++{iv}",
                body=loop_body,
            )
        ]

    if is_function:
        return [*setup, *loop_body], CppVariableRef(name=res_name)
    return [*setup, *loop_body], None
