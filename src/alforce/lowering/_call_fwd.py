"""Forward-declaration lowering for unresolved external contracts."""

from __future__ import annotations


from alforce.cpp_ir.cpp_types import CppType
from alforce.cpp_ir.nodes import CppFunction, CppParam
from alforce.hir.bound_program import BoundProgram
from alforce.hir.guards import Proof
from alforce.hir.semantic_values import EntityID, EntityKind, GuardedValue
from alforce.lowering._call_slot import _cpp_type

def build_external_contract_fwd_decl(
    program: BoundProgram,
    plan: object,
    int_width: int,
    real_width: int,
    valid_guard: object | None = None,
) -> str | None:
    """Build a private translation-unit prototype for an unresolved external."""
    from alforce.abi.calling import param_void_ptr_name
    from alforce.cpp_ir.emitter import emit_fwd_decl
    from alforce.hir.semantic_plans import CallPlan
    from alforce.hir.semantic_values import GuardID
    from alforce.lowering.bound_guards import guarded_function

    assert isinstance(plan, CallPlan)
    arena = program.guard_arena()
    eff_domain = valid_guard if isinstance(valid_guard, GuardID) else plan.guard
    cases: list[tuple[GuardID, CppFunction | None]] = []
    for case in plan.variant.cases:
        case_guard = (
            arena.and_(case.guard, eff_domain)
            if eff_domain != plan.guard
            else case.guard
        )
        if arena.satisfiable(case_guard) is Proof.NO:
            continue
        cases.append(
            (
                case_guard,
                _external_contract_fwd_function(
                    program, plan, case.value, case_guard, int_width, real_width
                ),
            )
        )
    if not cases:
        return None
    function = guarded_function(program, arena, eff_domain, cases)
    return emit_fwd_decl(function, param_void_ptr_name) if function is not None else None


def _external_contract_fwd_function(
    program: BoundProgram,
    plan: object,
    variant: object,
    domain: object,
    int_width: int,
    real_width: int,
) -> CppFunction | None:
    from alforce.abi.calling import hidden_len_param_name, hidden_present_param_name
    from alforce.abi.names import default_int_type_name
    from alforce.cpp_ir.cpp_types import CppFundamentalType, CppNamedType
    from alforce.hir.semantic_plans import (AlternateReturnContinuation, CallPlan, CallVariant, ExternalContract,
                                        FallbackSlotBudget, LinkageKind, NoKnownProcedure, NoTypeExpr, PassingKind,
                                        ResultKind, ResultProtocol)
    from alforce.hir.semantic_values import GuardID, IntentMode, OperationID
    from alforce.lowering.bound_guards import guarded_case_value, guarded_case_value_or_none, guarded_parameter
    from alforce.type_mapping import bind_c_const_pointee, f2c_len_type_name

    assert (isinstance(plan, CallPlan) and isinstance(plan.plan_id.owner, OperationID)
            and isinstance(variant, CallVariant) and isinstance(domain, GuardID))
    if not isinstance(variant.target, ExternalContract) or not isinstance(variant.target.known_procedure, NoKnownProcedure):
        return None
    abi_name = variant.target.fixed_abi_name
    from alforce.abi.target import CLIB_GLOBAL_FUNCTION_NAMES
    if variant.target.linkage is LinkageKind.BIND_C and abi_name in CLIB_GLOBAL_FUNCTION_NAMES:
        return None
    name = (abi_name[:-1] if variant.target.linkage is LinkageKind.FORTRAN_ABI and abi_name.endswith("_")
            else abi_name)
    result = variant.result
    arena = program.guard_arena()
    return_type: CppType = CppFundamentalType("void", 0)
    guarded_return_type: CppParam | None = None
    params: list[CppParam] = []
    if isinstance(variant.continuation, AlternateReturnContinuation):
        return_type = CppFundamentalType(default_int_type_name(4), 4)
    if isinstance(result, ResultProtocol):
        if result.kind is ResultKind.VALUE:
            active_types = [case for case in result.type.cases
                            if arena.satisfiable(arena.and_(domain, case.guard)) is not Proof.NO]
            if not active_types:
                raise ValueError("external result has no type under its variant guard")
            from alforce.hir.semantic_plans import ExternalContract, NoShape as _NS_fc
            from alforce.lowering.bound_array import decl_cpp_type as _dct_fc
            r_decls_fc = (
                program.entity(result.entity).declarations
                if program.has_entity(result.entity)
                else ()
            )
            r_role_fc = guarded_case_value_or_none(r_decls_fc[0].role, domain, arena) if r_decls_fc else None
            r_shape_fc = guarded_case_value_or_none(r_decls_fc[0].shape, domain, arena) if r_decls_fc else _NS_fc()
            if r_shape_fc is None:
                r_shape_fc = _NS_fc()
            r_is_proc_fc = bool(isinstance(result.entity, EntityID) and result.entity.kind is EntityKind.PROCEDURE)
            r_is_proc_ptr_fc = bool(r_is_proc_fc and r_role_fc and r_role_fc.result and r_role_fc.pointer)
            r_is_dyn_fc = bool(
                r_is_proc_ptr_fc
                or (not r_is_proc_fc and r_role_fc and (r_role_fc.allocatable or r_role_fc.pointer or r_role_fc.polymorphic))
            )
            from alforce.hir.semantic_values import TypeExpr as _TE_fc
            def _ret_cpp(tex: _TE_fc) -> CppType:
                return (
                    _dct_fc(tex, r_shape_fc, r_role_fc, int_width, real_width, program=program)
                    if r_is_dyn_fc
                    else _cpp_type(tex, int_width, real_width, program=program)
                )
            return_type = _ret_cpp(active_types[0].value)
            return_cases = [(case.guard, _ret_cpp(case.value)) for case in active_types]
            if any(typ != return_type for _, typ in return_cases):
                guarded_return_type = guarded_parameter(program, arena, domain,
                    [(guard, CppParam(type=typ, is_void_ptr=False)) for guard, typ in return_cases])
        elif result.kind is ResultKind.CHARACTER_BUFFER:
            params.extend([CppParam(name="_ret", type=CppFundamentalType("void", 0), is_void_ptr=True),
                           CppParam(name=hidden_len_param_name("_ret"), type=CppNamedType(f2c_len_type_name()),
                                    is_void_ptr=False)])
        elif result.kind is ResultKind.ARRAY_BUFFER:
            params.append(CppParam(name="_array_result", type=CppFundamentalType("void", 0), is_void_ptr=True))
        elif result.kind is ResultKind.ALLOC_ARRAY_DESCRIPTOR:
            params.append(CppParam(name="_f2c_array_result_", type=CppFundamentalType("void", 0), is_void_ptr=True))
        elif result.kind is ResultKind.DESCRIPTOR:
            params.append(
                CppParam(
                    name="_ret",
                    type=CppFundamentalType("void", 0),
                    is_void_ptr=True,
                    alloc_char_len_name=hidden_len_param_name("_ret"),
                )
            )
    flags: list[CppParam] = []
    lengths: list[CppParam] = []
    for position, slot in enumerate(plan.argument_slots):
        pname = f"arg_{position}"
        visible_cases = []
        presence_cases = []
        length_cases = []
        for case in slot.cases:
            arg = case.value
            arg_dt_fc = arg.dummy_type if not isinstance(arg.dummy_type, NoTypeExpr) else arg.actual_type
            arg_cpp_fc = _cpp_type(arg_dt_fc, int_width, real_width, program=program)
            is_bindc_fc = variant.target.linkage is LinkageKind.BIND_C
            c_abi_fc = None
            if is_bindc_fc and arg.representation is not PassingKind.BY_VALUE and arg.dummy_rank == 0:
                from alforce.type_mapping import bind_c_interop_element_type as _bc_iet
                d_roles_fc = (
                    program.entity(arg.actual_binding.dummy_entity).declarations[0].role.cases
                    if isinstance(arg.actual_binding.dummy_entity, EntityID)
                    and program.has_entity(arg.actual_binding.dummy_entity)
                    and program.entity(arg.actual_binding.dummy_entity).declarations
                    else ()
                )
                is_desc_fc = arg.dummy_is_assumed_rank or any(
                    rc.value.allocatable or rc.value.pointer for rc in d_roles_fc
                )
                if not is_desc_fc:
                    c_abi_fc = _bc_iet(arg_cpp_fc)
            visible_cases.append((case.guard, CppParam(
                name=pname, cpp_name=pname,
                type=arg_cpp_fc if arg.representation is PassingKind.BY_VALUE else CppFundamentalType("void", 0),
                is_void_ptr=arg.representation is not PassingKind.BY_VALUE,
                is_bind_c_byaddr=is_bindc_fc and arg.representation is not PassingKind.BY_VALUE,
                is_const=bind_c_const_pointee(
                    arg_cpp_fc if c_abi_fc is not None else None,
                    scalar=arg.dummy_rank == 0, intent_in=arg.dummy_intent is IntentMode.IN),
                bind_c_abi_type=c_abi_fc)))
            presence_cases.append((case.guard, CppParam(
                name=hidden_present_param_name(pname), type=CppFundamentalType("bool", 1), is_void_ptr=False)
                if arg.hidden_presence_needed else None))
            length_cases.append((case.guard, CppParam(
                name=hidden_len_param_name(pname), type=CppNamedType(f2c_len_type_name()), is_void_ptr=False)
                if arg.hidden_char_len_needed else None))
        visible = guarded_parameter(program, arena, domain, visible_cases)
        presence = guarded_parameter(program, arena, domain, presence_cases)
        length = guarded_parameter(program, arena, domain, length_cases)
        if visible is None:
            raise ValueError("external call argument lacks a visible ABI slot")
        params.append(visible)
        if presence is not None:
            flags.append(presence)
        if length is not None:
            lengths.append(length)
    fb = variant.target.fallback_budget
    if isinstance(fb, GuardedValue):
        budget = guarded_case_value(fb, domain, arena)
        if isinstance(budget, FallbackSlotBudget):
            while len(params) < budget.max_visible_slots:
                pad_name = f"_f2c_pad_{len(params)}"
                params.append(CppParam(name=pad_name, cpp_name=pad_name,
                                       type=CppFundamentalType("void", 0), is_void_ptr=True))
            while len(lengths) < budget.max_hidden_char_len_slots:
                lengths.append(CppParam(name=hidden_len_param_name(f"_f2c_pad_{len(lengths)}"),
                                        type=CppNamedType(f2c_len_type_name()), is_void_ptr=False))
    fn = CppFunction(name=name, return_type=return_type, guarded_return_type=guarded_return_type,
                     params=[*params, *flags, *lengths],
                     is_bind_c=(variant.target.linkage is LinkageKind.BIND_C))
    if guarded_return_type is not None:
        from alforce.lowering.bound_guards import guard_function_if_partial_return
        fn = guard_function_if_partial_return(program, arena, domain, fn, return_cases)
    return fn
