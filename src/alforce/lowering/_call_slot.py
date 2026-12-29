"""Slot-level ABI argument, length, and called-via designator lowering.

Orchestrates the orthogonal ``SlotState`` pipeline across four focused
submodules while re-exporting the slot helpers consumed by ``bound_call.py``,
``_call_elemental.py``, ``_call_fwd.py``, and ``_call_user_func.py``:

- ``_call_slot_state``: orthogonal ``SlotState`` / ``SlotHandles`` model,
  context setup, unified actual alloc/ptr inspection, and shared helpers.
- ``_call_slot_optional``: absent slots, ``OPTIONAL_FORWARD``, optional
  alloc/ptr presence guards, and contiguous descriptor packing.
- ``_call_slot_adapt``: actual expression evaluation, ``BY_VALUE``, Cray
  pointees, scalar substrings, copy-in/copy-out, materialization, descriptors,
  and character pad temporaries.
- ``_call_slot_abi``: formal POINTER, deferred allocatable CHARACTER, BIND(C),
  polymorphic, and Fortran ABI lowering plus subscript-token parsing.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace

from alforce.cpp_ir.expressions import CppSubstringRef
from alforce.hir.bound_program import BoundProgram
from alforce.hir.guards import GuardArena, GuardID
from alforce.hir.semantic_plans import (
    AbsentActual,
    ArgumentPlan,
    LinkageKind,
    PassingKind,
    PresenceRule,
    ProcedureActualInfo,
)
from alforce.hir.semantic_values import DerivedTypeExpr, EntityID, NodeID, UnlimitedPolymorphicTypeExpr
from alforce.lowering._call_slot_abi import (
    _adapt_alloc_char_abi_arg,
    _adapt_bind_c_arg,
    _adapt_fortran_abi_arg,
    _adapt_poly_dummy_arg,
    _build_intent_out_dealloc,
    _lower_formal_pointer_slot,
    _lower_subscript_tokens,
)
from alforce.lowering._call_slot_adapt import (
    _adapt_section_or_copy_in,
    _apply_char_pad_temp,
    _build_descriptor_actual,
    _eval_actual_state,
    _lower_by_value_slot,
    _lower_cray_pointee_slot,
    _lower_procedure_actual_slot,
    _lower_scalar_substring_slot,
    _materialize_non_definable_actual,
)
from alforce.lowering._call_slot_optional import (
    _lower_absent_slot,
    _lower_optional_forward_slot,
    _pack_contiguous_descriptor,
    _wrap_optional_alloc_ptr_presence,
)
from alforce.lowering._call_slot_state import (
    CharLenKind,
    ContiguityKind,
    OwnershipKind,
    PresenceState,
    ShapeKind,
    SlotHandles,
    SlotState,
    StorageForm,
    _absent_by_value_expr,
    _actual_is_alloc_or_ptr,
    _build_slot_context,
    _cast_by_value_expr,
    _cpp_type,
    _detect_formal_pointer_kind,
    _first_live_arg_plan,
    _IntentOutDealloc,
    _length,
    _next_retbuf_idx,
    _SlotResult,
    _slot_tag,
    call_slot_scope,
    reset_retbuf_counter,
    retbuf_scope,
)
from alforce.lowering.bound_context import OptionalBindings


def _slot_parts(
    program: BoundProgram,
    arg: object,
    number: int,
    int_width: int,
    real_width: int,
    local_vars: Mapping[str, str] | None,
    optional: OptionalBindings | None,
    *,
    target_is_bind_c: bool = False,
    non_ptr_shadows: frozenset[str] = frozenset(),
    bind_c_formal_type: object | None = None,
    inline_value: bool = False,
    is_subroutine_call: bool = False,
    active_guard: GuardID | None = None,
    arena: GuardArena | None = None,
) -> _SlotResult:
    """Materialize one independent actual, with its own lifetime and copy-back.

    ``inline_value`` means the returned expression is consumed inside the one
    full expression of the call, so a scalar rvalue needs no named local.
    """
    assert isinstance(arg, ArgumentPlan)
    ctx = _build_slot_context(
        program, arg, number, int_width, real_width, local_vars, optional,
        target_is_bind_c=target_is_bind_c,
        non_ptr_shadows=non_ptr_shadows,
        bind_c_formal_type=bind_c_formal_type,
        inline_value=inline_value,
        is_subroutine_call=is_subroutine_call,
        active_guard=active_guard,
        arena=arena,
    )
    binding = arg.actual_binding

    # Stage 0: terminal absent / procedure actual slots.
    if isinstance(binding.actual, AbsentActual):
        return _lower_absent_slot(ctx)
    if not isinstance(binding.actual, NodeID):
        raise ValueError("call actual must carry its source node identity")
    if isinstance(arg.procedure_actual, ProcedureActualInfo):
        return _lower_procedure_actual_slot(ctx)

    # Stage 1: evaluate actual expression into immutable SlotState & early paths.
    state = _eval_actual_state(ctx)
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

    if ctx.presence_rule is PresenceRule.OPTIONAL_FORWARD:
        return _lower_optional_forward_slot(
            ctx, state, ptr_name=ptr_name, value_flag=value_flag
        )
    if ctx.passing is PassingKind.BY_VALUE:
        return _lower_by_value_slot(ctx, state)
    cray_res = _lower_cray_pointee_slot(ctx, state)
    if cray_res is not None:
        return cray_res
    if (
        arg.actual_is_substring
        and arg.actual_rank == 0
        and not binding.parenthesized
        and not arg.needs_char_pad_temp
        and isinstance(state.expr, CppSubstringRef)
    ):
        return _lower_scalar_substring_slot(ctx, state)

    # Stage 2: section/copy-in adaptation, materialization, and representation bridging.
    interface_only_descriptor = (
        not isinstance(binding.dummy_entity, EntityID)
        and not ctx.formal_is_alloc_or_ptr
        and ctx.passing is PassingKind.DESCRIPTOR
        and not (
            isinstance(arg.dummy_type, UnlimitedPolymorphicTypeExpr)
            or (isinstance(arg.dummy_type, DerivedTypeExpr) and arg.dummy_type.polymorphic)
        )
    )
    state = _adapt_section_or_copy_in(ctx, state)
    formal_is_ptr_arr, formal_is_scalar_ptr = _detect_formal_pointer_kind(ctx)
    state = _materialize_non_definable_actual(
        ctx, state,
        formal_is_scalar_ptr=formal_is_scalar_ptr,
        formal_is_ptr_arr=formal_is_ptr_arr,
    )
    if arg.hidden_char_len_needed:
        state = replace(
            state,
            length=_length(
                state.expr, arg,
                program=program,
                actual_node=binding.actual,
                int_width=int_width,
                real_width=real_width,
            ),
        )
    if formal_is_ptr_arr or formal_is_scalar_ptr:
        return _lower_formal_pointer_slot(
            ctx, state,
            formal_is_ptr_arr=formal_is_ptr_arr,
            formal_is_scalar_ptr=formal_is_scalar_ptr,
        )

    state = _build_descriptor_actual(
        ctx, state, interface_only_descriptor=interface_only_descriptor
    )
    state = _apply_char_pad_temp(ctx, state)

    alloc_char_abi = arg.dummy_is_deferred_alloc_char and ctx.linkage is not LinkageKind.BIND_C
    if alloc_char_abi:
        state, out_arg = _adapt_alloc_char_abi_arg(ctx, state)
    elif ctx.linkage is LinkageKind.BIND_C:
        out_arg = _adapt_bind_c_arg(ctx, state)
    elif ctx.is_poly_dummy:
        state, out_arg = _adapt_poly_dummy_arg(ctx, state)
    else:
        state, out_arg = _adapt_fortran_abi_arg(ctx, state)

    # Stage 3 & 4: optional presence guard, deallocation metadata, and contiguous packing.
    state, out_arg = _wrap_optional_alloc_ptr_presence(ctx, state, out_arg)
    dealloc_info = _build_intent_out_dealloc(ctx, state, alloc_char_abi=alloc_char_abi)
    before = list(state.handles.before_stmts)
    after = list(state.handles.cleanup_plan)
    out_arg = _pack_contiguous_descriptor(ctx, out_arg, before, after)
    return before, out_arg, state.flag, state.length, after, dealloc_info


__all__ = [
    "CharLenKind",
    "ContiguityKind",
    "OwnershipKind",
    "PresenceState",
    "ShapeKind",
    "SlotHandles",
    "SlotState",
    "StorageForm",
    "_IntentOutDealloc",
    "_absent_by_value_expr",
    "_actual_is_alloc_or_ptr",
    "_cast_by_value_expr",
    "_cpp_type",
    "_first_live_arg_plan",
    "_length",
    "_lower_subscript_tokens",
    "_next_retbuf_idx",
    "_slot_parts",
    "_slot_tag",
    "call_slot_scope",
    "reset_retbuf_counter",
    "retbuf_scope",
]
