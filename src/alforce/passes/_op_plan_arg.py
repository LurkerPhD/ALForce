"""Single authoritative ArgumentPlan construction for OperationPlanPass."""

from __future__ import annotations

from dataclasses import dataclass

from alforce.hir.guards import GuardID, Proof
from alforce.hir.semantic_builder import (
    SemanticBuilder,
    source_array_subscripts,
    source_scalar_bool,
    source_scalar_str,
    source_single_field,
    source_substring_parts,
)
from alforce.hir.semantic_plans import (
    ActualBinding,
    AdaptationKind,
    ArgumentPlan,
    BoundDeclaration,
    ConversionKind,
    FormalSlot,
    NoProcedureActual,
    NoTypeExpr,
    PassingKind,
    PresenceRule,
    ProcedureActualInfo,
    ProcedurePlan,
    ResultProtocol,
    ShapeForm,
    ShapeSpec,
    ShapeState,
    TemporaryLifetime,
    is_deferred_alloc_char_dummy,
)
from alforce.hir.semantic_values import (
    BoundReference,
    DerivedTypeExpr,
    EntityID,
    EntityKind,
    ExplicitCharacterLength,
    IntegerLiteral,
    IntentMode,
    IntrinsicCategory,
    IntrinsicTypeExpr,
    NoPlan,
    NodeID,
    PlanFamily,
    ReferenceID,
    Role,
    TypeExpr,
    UnlimitedPolymorphicTypeExpr,
)
from alforce.hir.source_model import SourceChild, SourceNode
from alforce.passes._op_plan_state import AssocBinding, OperationPlanState


def resolve_actual_decls(
    builder: SemanticBuilder,
    actual_syntax: SourceNode | None,
    actual_tag: str,
    entity_decls: tuple[BoundDeclaration, ...],
    guard: GuardID,
) -> tuple[BoundDeclaration, ...]:
    """Resolve component declarations when an actual is a derived-type member access."""
    if actual_syntax is None or actual_tag not in ("MemberAccess", "MemberArrayRef"):
        return entity_decls
    tgt_field = source_single_field(actual_syntax, "target")
    member_name = source_scalar_str(actual_syntax, "member").strip().lower()
    if not isinstance(tgt_field, SourceChild) or not member_name:
        return entity_decls
    tgt_fact = builder.solved_expr(tgt_field.node_id)
    if tgt_fact is None or not isinstance(tgt_fact.type_expr, DerivedTypeExpr):
        return entity_decls
    dt_rec = builder.derived_type_for_id(tgt_fact.type_expr.type_id)
    arena = builder.guard_arena()
    comps = (
        [
            m for m in dt_rec.members
            if m.name == member_name and arena.satisfiable(arena.and_(guard, m.guard)) is not Proof.NO
        ]
        if dt_rec is not None
        else []
    )
    if not comps:
        for _anc_g, anc_dt in builder.derived_type_ancestors(tgt_fact.type_expr.type_id, guard):
            anc_eff = arena.and_(guard, _anc_g)
            if anc_dt.name == member_name:
                # F2018 7.5.7.2: An extended type has an implicit scalar,
                # nonpointer, nonallocatable parent/ancestor component named
                # after the ancestor type.  Do not fall back to entity_decls
                # of the base object (which may carry pointer/allocatable/
                # polymorphic attributes that do not apply to the subobject).
                return ()
            comps = [
                m for m in anc_dt.members
                if m.name == member_name and arena.satisfiable(arena.and_(anc_eff, m.guard)) is not Proof.NO
            ]
            if comps:
                break
    if comps:
        comp_decls = tuple(d for m in comps for d in builder.bound_declarations(m.entity_id))
        if comp_decls:
            return comp_decls
    return entity_decls


def _resolve_substring_base_ref(
    builder: SemanticBuilder,
    references: dict[ReferenceID, BoundReference],
    actual_syntax: SourceNode | None,
    bound_ref: BoundReference | None,
    is_substring: bool,
) -> BoundReference | None:
    """Locate the base variable's BoundReference for a substring actual."""
    if not is_substring or bound_ref is not None or actual_syntax is None:
        return bound_ref
    sub_parts = source_substring_parts(actual_syntax)
    if sub_parts is None or sub_parts[1] is None:
        return None
    base_nid: NodeID | None = sub_parts[1]
    while base_nid is not None:
        b_ref_id = builder.ref_id_for_node(base_nid)
        if b_ref_id is not None and b_ref_id in references:
            return references[b_ref_id]
        if builder.has_source_node(base_nid):
            next_f = source_single_field(builder.source_node(base_nid), "target")
            base_nid = next_f.node_id if isinstance(next_f, SourceChild) else None
        else:
            break
    return None


def _solved_rank(builder: SemanticBuilder, node_id: NodeID) -> int:
    """Rank of a solved expression, taking the widest guarded case."""
    fact = builder.solved_expr(node_id)
    if fact is None:
        return 0
    return (
        max((c.value for c in fact.guarded_rank.cases), default=0)
        if fact.guarded_rank is not None
        else fact.rank
    )


def _actual_is_section(
    builder: SemanticBuilder,
    actual_syntax: SourceNode | None,
    actual_tag: str,
    bound_ref: BoundReference | None,
    case_rank: int,
    *,
    is_elem_slot: bool,
    is_substring: bool,
) -> bool:
    """Whether the actual denotes an array section (or substring array section)."""
    if is_elem_slot or case_rank <= 0:
        return False
    tgt_rank_act = 0
    has_section_subscript = False
    if actual_syntax is not None and actual_tag in ("MemberAccess", "MemberArrayRef"):
        tgt_f_act = source_single_field(actual_syntax, "target")
        tgt_fact_act = builder.solved_expr(tgt_f_act.node_id) if isinstance(tgt_f_act, SourceChild) else None
        if tgt_fact_act is not None:
            tgt_rank_act = (
                max((c.value for c in tgt_fact_act.guarded_rank.cases), default=0)
                if tgt_fact_act.guarded_rank is not None
                else tgt_fact_act.rank
            )
        if actual_tag == "MemberArrayRef":
            sub_m = source_array_subscripts(actual_syntax)
            # A member reference is a section when any subscript is a section
            # subscript: a triplet (`x%num(1:2)`) or a vector subscript
            # (`x%num(x%id)`) — F2018 9.4.2.  A vector-subscripted array
            # section is a non-definable value, never an lvalue.
            has_section_subscript = bool(
                sub_m is not None
                and any(
                    s.is_range
                    or (s.expr_node is not None and _solved_rank(builder, s.expr_node) > 0)
                    for s in sub_m[1]
                )
            )
    return bool(
        # Construct associate names (ASSOCIATE / SELECT TYPE / SELECT RANK) have
        # no BoundReference, yet a rank->0 ArrayRef on one is still an array
        # section (lowering to a slice_view rvalue, never a whole-array lvalue).
        # FunctionCall still requires bound_ref to exclude array-returning calls.
        actual_tag == "ArrayRef"
        or (actual_tag == "FunctionCall" and bound_ref is not None)
        or (actual_tag in ("MemberAccess", "MemberArrayRef") and tgt_rank_act > 0)
        or has_section_subscript
        or is_substring
    )


def _actual_is_descriptor(
    *,
    actual_tag: str,
    case_rank: int,
    role: Role | None,
    actual_shape: ShapeState | None,
    actual_is_poly: bool,
    dummy_is_poly: bool,
    formal_alloc_or_ptr: bool,
    actual_is_ptr_func: bool,
    is_passed_object: bool,
) -> bool:
    """Whether the actual argument is already represented by a Fortran descriptor."""
    assumed_shape_actual = isinstance(actual_shape, ShapeSpec) and any(
        f.value is ShapeForm.ASSUMED_SHAPE for f in actual_shape.form.cases
    )
    assumed_rank_actual = isinstance(actual_shape, ShapeSpec) and any(
        f.value is ShapeForm.ASSUMED_RANK for f in actual_shape.form.cases
    )
    is_data_ptr_actual = bool(
        role is not None
        and (role.allocatable or (role.pointer and role.entity_kind is not EntityKind.PROCEDURE))
    )
    return (
        (assumed_shape_actual and case_rank > 0)
        or assumed_rank_actual
        or (is_data_ptr_actual and actual_tag in ("Identifier", "MemberAccess"))
        or actual_is_ptr_func
        or (actual_is_poly and case_rank > 0 and actual_tag == "Identifier")
        or (actual_is_poly and dummy_is_poly and role is not None and role.dummy and actual_tag == "Identifier")
        or (
            is_passed_object
            and (
                (actual_tag in ("Identifier", "MemberAccess") and role is not None and role.polymorphic)
                or actual_is_poly
            )
        )
        or formal_alloc_or_ptr
    ) and not (actual_is_poly and case_rank == 0 and not dummy_is_poly and not formal_alloc_or_ptr)


def _actual_is_pointer_function(
    actual_tag: str,
    bound_ref: BoundReference | None,
    proc_plans_by_eid: dict[EntityID, ProcedurePlan],
) -> bool:
    """Whether *bound_ref* refers to a function returning a POINTER result."""
    if actual_tag != "FunctionCall" or bound_ref is None:
        return False
    for tc_fn in bound_ref.targets.cases:
        pp_fn = proc_plans_by_eid.get(tc_fn.value)
        if pp_fn is not None and isinstance(pp_fn.result, ResultProtocol) and pp_fn.result.is_pointer:
            return True
    return False


def _is_data_bound_ref(bound_ref: BoundReference | None, role: Role | None = None) -> bool:
    """Whether *bound_ref* resolves to a data entity rather than a procedure."""
    return bool(
        bound_ref is not None
        and any(tc.value.kind is EntityKind.DATA for tc in bound_ref.targets.cases)
        and not (
            role is not None
            and (role.entity_kind is EntityKind.PROCEDURE or role.external)
        )
    )


def _actual_is_definable(
    builder: SemanticBuilder,
    *,
    actual_node: NodeID | None,
    actual_tag: str,
    bound_ref: BoundReference | None,
    substr_base_ref: BoundReference | None,
    role: Role | None,
    parenthesized: bool,
    formal_is_ptr: bool,
    actual_is_ptr_func: bool,
    is_passed_object: bool,
    dummy_intent: IntentMode = IntentMode.UNSPECIFIED,
    dummy_is_array: bool = False,
) -> bool:
    """Whether the actual argument denotes a definable Fortran variable/subobject."""
    bound_ref_is_data_obj = _is_data_bound_ref(bound_ref, role)
    actual_is_call = (
        (actual_tag == "FunctionCall" and not bound_ref_is_data_obj and not actual_is_ptr_func)
        or (actual_node is not None and builder.call_override(actual_node) is not None)
    )
    # Whether the argument must be passed by ADDRESS rather than by a value
    # copy.  Two facts force the address:
    #   * the CALLEE writes it (`intent(out)/inout` dummy) — a value copy's
    #     writes vanish;
    #   * the dummy is an ARRAY (`dummy_rank >= 1`) and the actual is a scalar
    #     element (`wsave(iw1)`, `a(k)`) — SEQUENCE ASSOCIATION (F2018 C.10.5)
    #     hands the callee the element's ADDRESS so it can walk `a(k), a(k+1),
    #     ...`; a one-element value copy cannot serve an array dummy.
    # Both are measured on 025-fftpack: `dsint` passed `wsave(iw1)` to
    # `sint1`'s `intent(out)` assumed-size dummy and the suite crashed;
    # `sum3` read `a(k),a(k+1),a(k+2)` from an `intent(in)` assumed-size dummy
    # and the value copy gave garbage past element 1.
    #
    # A PARAMETER (named constant) or literal is NEVER definable, whatever the
    # callee needs — `call s(c)` with `integer, parameter :: c` and an
    # `intent(out)` dummy is illegal Fortran and must still be rejected.  Only
    # the caller-`intent(in)` suppression is what these two facts relax; a
    # variable is writable storage even when this unit only reads it.
    callee_writes = dummy_intent in (IntentMode.OUT, IntentMode.INOUT)
    needs_address = callee_writes or dummy_is_array
    is_parameter = role is not None and role.parameter
    return bool(
        (
            substr_base_ref is not None
            or bound_ref is not None
            or (is_passed_object and actual_tag == "Identifier")
        )
        and not actual_is_call
        and not parenthesized
        and not is_parameter
        and not (
            not actual_is_ptr_func
            and not needs_address
            and role is not None
            and role.intent is IntentMode.IN
            and (not role.pointer or formal_is_ptr)
        )
    )


@dataclass(frozen=True, slots=True)
class _CharFlags:
    is_char_array: bool
    hidden_char_len_needed: bool
    needs_pad: bool


def _compute_char_flags(
    *,
    actual_syntax: SourceNode | None,
    actual_tag: str,
    bound_ref: BoundReference | None,
    dummy_type: TypeExpr | NoTypeExpr,
    actual_type: TypeExpr | NoTypeExpr,
    actual_rank: int,
    formal: FormalSlot | None,
    has_iface_dummy_type: bool,
    callee_is_bind_c: bool,
    deferred_alloc_char_dummy: bool = False,
) -> _CharFlags:
    """Compute character-specific ArgumentPlan flags (array, hidden length, padding)."""
    is_hollerith_actual = (
        actual_syntax is not None
        and actual_tag == "Literal"
        and source_scalar_str(actual_syntax, "lit_type").strip().upper() == "HOLLERITH"
    )
    char_dummy = isinstance(dummy_type, IntrinsicTypeExpr) and dummy_type.category is IntrinsicCategory.CHARACTER
    char_actual = (
        isinstance(actual_type, IntrinsicTypeExpr)
        and actual_type.category is IntrinsicCategory.CHARACTER
        and not (is_hollerith_actual and formal is not None and not char_dummy)
    )
    actual_len = actual_type.character_length if isinstance(actual_type, IntrinsicTypeExpr) else None
    dummy_len = dummy_type.character_length if isinstance(dummy_type, IntrinsicTypeExpr) else None
    is_array_elem_actual = actual_rank == 0 and (
        actual_tag in ("ArrayRef", "MemberArrayRef")
        or (actual_tag == "FunctionCall" and bound_ref is not None)
    )
    needs_pad = (
        actual_rank == 0
        and not is_array_elem_actual
        and isinstance(actual_len, ExplicitCharacterLength)
        and isinstance(actual_len.expression, IntegerLiteral)
        and isinstance(dummy_len, ExplicitCharacterLength)
        and isinstance(dummy_len.expression, IntegerLiteral)
        and actual_len.expression.value < dummy_len.expression.value
    )
    hidden_char_len_needed = (
        False
        if callee_is_bind_c or deferred_alloc_char_dummy
        else (
            char_dummy
            if (formal is not None or has_iface_dummy_type)
            else (char_actual and not is_hollerith_actual)
        )
    )
    return _CharFlags(
        is_char_array=char_actual and actual_rank > 0,
        hidden_char_len_needed=hidden_char_len_needed,
        needs_pad=needs_pad,
    )


def _is_poly_type(typ: TypeExpr | NoTypeExpr) -> bool:
    return isinstance(typ, UnlimitedPolymorphicTypeExpr) or (
        isinstance(typ, DerivedTypeExpr) and typ.polymorphic
    )


def intent_from_iface_attrs(iface_attrs: tuple[str, ...]) -> IntentMode:
    """Extract dummy INTENT mode from explicit INTERFACE parameter attributes."""
    for pa in iface_attrs:
        if pa.startswith("INTENT(") and pa.endswith(")"):
            mode = pa[7:-1].strip().lower()
            if mode in ("in", "out", "inout"):
                return IntentMode(mode)
    return IntentMode.UNSPECIFIED


def _designator_root_name(
    builder: SemanticBuilder,
    syntax: SourceNode | None,
    tag: str,
) -> str:
    """Return the lowercased root identifier name of a variable designator."""
    cur_syn = syntax
    cur_tag = tag
    while cur_syn is not None:
        if cur_tag == "SubstringRef":
            sub_parts = source_substring_parts(cur_syn)
            if sub_parts is None or sub_parts[1] is None or not builder.has_source_node(sub_parts[1]):
                return ""
            cur_syn = builder.source_node(sub_parts[1])
            sp = cur_syn.node_id.structural_path
            cur_tag = str(sp[1]) if len(sp) > 1 else ""
            continue
        if cur_tag in ("MemberAccess", "MemberArrayRef"):
            tgt_f = source_single_field(cur_syn, "target")
            if not isinstance(tgt_f, SourceChild) or not builder.has_source_node(tgt_f.node_id):
                return ""
            cur_syn = builder.source_node(tgt_f.node_id)
            sp = cur_syn.node_id.structural_path
            cur_tag = str(sp[1]) if len(sp) > 1 else ""
            continue
        if cur_tag in ("Identifier", "ArrayRef"):
            return (
                source_scalar_str(cur_syn, "name")
                or source_scalar_str(cur_syn, "base_name")
            ).strip().lower()
        return ""
    return ""


@dataclass(frozen=True, slots=True)
class _AssocSelectorInfo:
    selector_tag: str
    role: Role | None
    shape: ShapeState | None
    is_section: bool
    is_data_designator: bool
    via_select_construct: bool


def _resolve_assoc_selector(
    state: OperationPlanState,
    *,
    actual_syntax: SourceNode | None,
    actual_tag: str,
    assoc_env: AssocBinding,
    guard: GuardID,
    actual_rank: int,
    is_elem_slot: bool,
) -> _AssocSelectorInfo | None:
    """Resolve an ASSOCIATE / SELECT TYPE identifier actual to its underlying selector."""
    if actual_syntax is None or actual_tag != "Identifier" or actual_rank <= 0:
        return None
    builder = state.builder
    arena = state.arena
    cur_name = _designator_root_name(builder, actual_syntax, actual_tag)
    if not cur_name:
        return None
    cur_env: AssocBinding | None = assoc_env
    seen_nodes: set[NodeID] = {actual_syntax.node_id}
    via_select_construct = False
    while cur_env is not None:
        matched: AssocBinding | None = None
        cursor: AssocBinding | None = cur_env
        while cursor is not None:
            if cursor.name == cur_name:
                matched = cursor
                break
            cursor = cursor.prev
        if matched is None or matched.parenthesized:
            return None
        via_select_construct = via_select_construct or matched.is_select_construct
        sel_nid = matched.selector_node
        if sel_nid in seen_nodes or not builder.has_source_node(sel_nid):
            return None
        seen_nodes.add(sel_nid)
        sel_syntax = builder.source_node(sel_nid)
        if source_scalar_bool(sel_syntax, "parenthesized", False):
            return None
        sel_sp = sel_syntax.node_id.structural_path
        sel_tag = str(sel_sp[1]) if len(sel_sp) > 1 else ""
        sel_ref_id = builder.ref_id_for_node(sel_nid)
        sel_bref = state.references.get(sel_ref_id) if sel_ref_id is not None else None
        if sel_tag == "Identifier" and sel_bref is None:
            next_name = _designator_root_name(builder, sel_syntax, sel_tag)
            if not next_name:
                return None
            cur_name = next_name
            cur_env = matched.selector_env
            continue
        sel_is_substring = sel_tag == "SubstringRef"
        sel_substr_base_ref = _resolve_substring_base_ref(
            builder, state.references, sel_syntax, sel_bref, sel_is_substring
        )
        sel_role: Role | None = None
        sel_shape: ShapeState | None = None
        effective_bref = sel_bref or sel_substr_base_ref
        if effective_bref is not None and effective_bref.targets.cases:
            sel_eid = next(
                (
                    tc.value
                    for tc in effective_bref.targets.cases
                    if arena.satisfiable(arena.and_(guard, tc.guard)) is not Proof.NO
                ),
                None,
            )
            if sel_eid is not None:
                sel_decls = resolve_actual_decls(
                    builder,
                    sel_syntax,
                    sel_tag,
                    state.get_b_decls(sel_eid),
                    guard,
                )
                sel_role = next(
                    (
                        rc.value
                        for sd in sel_decls
                        for rc in sd.role.cases
                        if arena.satisfiable(arena.and_(guard, rc.guard)) is not Proof.NO
                    ),
                    None,
                )
                sel_shape = next(
                    (
                        sc.value
                        for sd in sel_decls
                        for sc in sd.shape.cases
                        if arena.satisfiable(arena.and_(guard, sc.guard)) is not Proof.NO
                    ),
                    None,
                )
        is_data_ref = _is_data_bound_ref(sel_bref, sel_role)
        section_bref = (
            sel_bref
            if sel_tag != "FunctionCall" or (is_data_ref and builder.call_override(sel_nid) is None)
            else None
        )
        sel_is_section = _actual_is_section(
            builder,
            sel_syntax,
            sel_tag,
            section_bref,
            actual_rank,
            is_elem_slot=is_elem_slot,
            is_substring=sel_is_substring,
        )
        return _AssocSelectorInfo(
            selector_tag=sel_tag,
            role=sel_role,
            shape=sel_shape,
            is_section=sel_is_section,
            is_data_designator=sel_tag in ("Identifier", "MemberAccess") and is_data_ref,
            via_select_construct=via_select_construct,
        )
    return None


def _assoc_selector_is_definable(
    state: OperationPlanState,
    *,
    actual_syntax: SourceNode | None,
    actual_tag: str,
    assoc_env: AssocBinding,
    guard: GuardID,
    formal_is_ptr: bool,
    dummy_intent: IntentMode,
    dummy_is_array: bool,
) -> bool:
    """Return whether an ASSOCIATE / SELECT TYPE designator resolves to a definable selector."""
    builder = state.builder
    arena = state.arena
    cur_syntax = actual_syntax
    cur_tag = actual_tag
    cur_env: AssocBinding | None = assoc_env
    seen_nodes: set[NodeID] = set()
    while cur_env is not None and cur_syntax is not None:
        if cur_syntax.node_id in seen_nodes:
            return False
        seen_nodes.add(cur_syntax.node_id)
        if source_scalar_bool(cur_syntax, "parenthesized", False):
            return False
        root_name = _designator_root_name(builder, cur_syntax, cur_tag)
        if not root_name:
            return False
        matched: AssocBinding | None = None
        cursor: AssocBinding | None = cur_env
        while cursor is not None:
            if cursor.name == root_name:
                matched = cursor
                break
            cursor = cursor.prev
        if matched is None or matched.parenthesized:
            return False
        sel_nid = matched.selector_node
        if not builder.has_source_node(sel_nid):
            return False
        sel_syntax = builder.source_node(sel_nid)
        sel_sp = sel_syntax.node_id.structural_path
        sel_tag = str(sel_sp[1]) if len(sel_sp) > 1 else ""
        if source_scalar_bool(sel_syntax, "parenthesized", False):
            return False
        sel_ref_id = builder.ref_id_for_node(sel_nid)
        sel_bref = state.references.get(sel_ref_id) if sel_ref_id is not None else None
        sel_substr_base_ref = _resolve_substring_base_ref(
            builder, state.references, sel_syntax, sel_bref, sel_tag == "SubstringRef"
        )
        if sel_bref is not None or sel_substr_base_ref is not None:
            sel_role: Role | None = None
            effective_bref = sel_bref or sel_substr_base_ref
            if effective_bref is not None and effective_bref.targets.cases:
                sel_eid = next(
                    (
                        tc.value
                        for tc in effective_bref.targets.cases
                        if arena.satisfiable(arena.and_(guard, tc.guard)) is not Proof.NO
                    ),
                    None,
                )
                if sel_eid is not None:
                    sel_decls = resolve_actual_decls(
                        builder,
                        sel_syntax,
                        sel_tag,
                        state.get_b_decls(sel_eid),
                        guard,
                    )
                    sel_role = next(
                        (
                            rc.value
                            for sd in sel_decls
                            for rc in sd.role.cases
                            if arena.satisfiable(arena.and_(guard, rc.guard)) is not Proof.NO
                        ),
                        None,
                    )
            sel_is_ptr_func = _actual_is_pointer_function(sel_tag, sel_bref, state.proc_plans_by_eid)
            return _actual_is_definable(
                builder,
                actual_node=sel_nid,
                actual_tag=sel_tag,
                bound_ref=sel_bref,
                substr_base_ref=sel_substr_base_ref,
                role=sel_role,
                parenthesized=False,
                formal_is_ptr=formal_is_ptr,
                actual_is_ptr_func=sel_is_ptr_func,
                is_passed_object=False,
                dummy_intent=dummy_intent,
                dummy_is_array=dummy_is_array,
            )
        cur_syntax = sel_syntax
        cur_tag = sel_tag
        cur_env = matched.selector_env
    return False


def build_argument_plan(
    state: OperationPlanState,
    binding: ActualBinding,
    *,
    actual_node: NodeID | None,
    actual_syntax: SourceNode | None,
    actual_tag: str,
    bound_ref: BoundReference | None,
    form: PassingKind,
    conversion: ConversionKind,
    presence: PresenceRule,
    dummy_type: TypeExpr | NoTypeExpr,
    actual_type: TypeExpr | NoTypeExpr,
    dummy_rank: int,
    actual_rank: int,
    dummy_intent: IntentMode,
    role: Role | None,
    actual_shape: ShapeState | None,
    dummy_shape: ShapeState | None,
    formal: FormalSlot | None,
    formal_decls: tuple[BoundDeclaration, ...],
    iface_attrs: tuple[str, ...],
    iface_dims: tuple[str, ...],
    callee_is_elemental: bool,
    callee_is_bind_c: bool,
    hidden_presence_needed: bool,
    proc_actual: ProcedureActualInfo | NoProcedureActual,
    has_iface_dummy_type: bool = False,
    is_passed_object: bool = False,
    assoc_env: AssocBinding | None = None,
    guard: GuardID | None = None,
) -> ArgumentPlan:
    """Construct an authoritative ``ArgumentPlan`` for both regular and override calls."""
    builder = state.builder
    is_substring = actual_tag == "SubstringRef"
    substr_base_ref = _resolve_substring_base_ref(
        builder, state.references, actual_syntax, bound_ref, is_substring
    )
    formal_is_ptr = bool(
        (formal_decls and any(rc.value.pointer for fd in formal_decls for rc in fd.role.cases))
        or ("POINTER" in iface_attrs)
    )
    formal_alloc_or_ptr = bool(
        (formal_decls and any(rc.value.allocatable or rc.value.pointer for fd in formal_decls for rc in fd.role.cases))
        or ("POINTER" in iface_attrs or "ALLOCATABLE" in iface_attrs)
    )
    formal_is_allocatable = bool(
        (formal_decls and any(rc.value.allocatable for fd in formal_decls for rc in fd.role.cases))
        or ("ALLOCATABLE" in iface_attrs)
    )
    actual_is_ptr_func = _actual_is_pointer_function(actual_tag, bound_ref, state.proc_plans_by_eid)
    definable = _actual_is_definable(
        builder,
        actual_node=actual_node,
        actual_tag=actual_tag,
        bound_ref=bound_ref,
        substr_base_ref=substr_base_ref,
        role=role,
        parenthesized=binding.parenthesized,
        formal_is_ptr=formal_is_ptr,
        actual_is_ptr_func=actual_is_ptr_func,
        is_passed_object=is_passed_object,
        dummy_intent=dummy_intent,
        # Sequence association applies only when the actual is a scalar ELEMENT
        # (`actual_rank == 0`) passed to an ARRAY dummy.  A whole array actual
        # (actual_rank >= 1) to an array dummy is normal array passing, handled
        # by the descriptor/pack paths — NOT an address-required element.
        dummy_is_array=dummy_rank >= 1 and actual_rank == 0,
    )
    eff_guard = guard if guard is not None else state.true_guard
    if (
        not definable
        and not binding.parenthesized
        and assoc_env is not None
        and bound_ref is None
        and substr_base_ref is None
    ):
        definable = _assoc_selector_is_definable(
            state,
            actual_syntax=actual_syntax,
            actual_tag=actual_tag,
            assoc_env=assoc_env,
            guard=eff_guard,
            formal_is_ptr=formal_is_ptr,
            dummy_intent=dummy_intent,
            dummy_is_array=dummy_rank >= 1 and actual_rank == 0,
        )
    is_elem_slot = bool(callee_is_elemental and actual_rank > 0)
    assoc_info = (
        _resolve_assoc_selector(
            state,
            actual_syntax=actual_syntax,
            actual_tag=actual_tag,
            assoc_env=assoc_env,
            guard=eff_guard,
            actual_rank=actual_rank,
            is_elem_slot=is_elem_slot,
        )
        if (
            actual_tag == "Identifier"
            and bound_ref is None
            and not binding.parenthesized
            and assoc_env is not None
            and actual_rank > 0
        )
        else None
    )
    inherit_assoc_storage = bool(
        assoc_info is not None
        and not assoc_info.is_section
        and not assoc_info.via_select_construct
        and assoc_info.is_data_designator
    )
    eff_role = assoc_info.role if (inherit_assoc_storage and assoc_info is not None and role is None) else role
    eff_shape = assoc_info.shape if (inherit_assoc_storage and assoc_info is not None and actual_shape is None) else actual_shape
    eff_tag = assoc_info.selector_tag if (inherit_assoc_storage and assoc_info is not None) else actual_tag
    assumed_shape_actual = isinstance(eff_shape, ShapeSpec) and any(
        f.value is ShapeForm.ASSUMED_SHAPE for f in eff_shape.form.cases
    )
    actual_is_assumed_size_val = (
        eff_tag == "Identifier"
        and not binding.parenthesized
        and isinstance(eff_shape, ShapeSpec)
        and any(f.value is ShapeForm.ASSUMED_SIZE for f in eff_shape.form.cases)
    )
    dummy_is_assumed_rank_val = (
        isinstance(dummy_shape, ShapeSpec)
        and any(f.value is ShapeForm.ASSUMED_RANK for f in dummy_shape.form.cases)
    ) or any(d.strip() == ".." for d in iface_dims)
    descriptor = _actual_is_descriptor(
        actual_tag=eff_tag,
        case_rank=actual_rank,
        role=eff_role,
        actual_shape=eff_shape,
        actual_is_poly=_is_poly_type(actual_type),
        dummy_is_poly=_is_poly_type(dummy_type),
        formal_alloc_or_ptr=formal_alloc_or_ptr,
        actual_is_ptr_func=actual_is_ptr_func,
        is_passed_object=is_passed_object,
    )
    is_section = _actual_is_section(
        builder,
        actual_syntax,
        actual_tag,
        bound_ref,
        actual_rank,
        is_elem_slot=is_elem_slot,
        is_substring=is_substring,
    ) or bool(assoc_info is not None and assoc_info.is_section)
    needs_pack = not is_elem_slot and (
        ((is_section or (assumed_shape_actual and actual_rank > 0)) and form is PassingKind.BY_REFERENCE)
        or (eff_role is not None and eff_role.pointer and not eff_role.contiguous and actual_rank > 0 and form is PassingKind.BY_REFERENCE)
        or (is_substring and actual_rank > 0)
    )
    copy_out = bool(needs_pack and definable and dummy_intent is not IntentMode.IN)
    steps: tuple[AdaptationKind, ...] = (
        (AdaptationKind.COPY_IN, AdaptationKind.COPY_OUT)
        if copy_out
        else (AdaptationKind.COPY_IN,)
        if needs_pack or binding.parenthesized
        else ()
    )
    deferred_alloc_char_dummy = is_deferred_alloc_char_dummy(
        dummy_type,
        allocatable=formal_is_allocatable,
        pointer=formal_is_ptr,
        optional=bool((formal is not None and formal.optional) or "OPTIONAL" in iface_attrs),
        by_value=form is PassingKind.BY_VALUE,
        bind_c=callee_is_bind_c,
        rank=dummy_rank,
    )
    char_flags = _compute_char_flags(
        actual_syntax=actual_syntax,
        actual_tag=actual_tag,
        bound_ref=bound_ref,
        dummy_type=dummy_type,
        actual_type=actual_type,
        actual_rank=actual_rank,
        formal=formal,
        has_iface_dummy_type=has_iface_dummy_type,
        callee_is_bind_c=callee_is_bind_c,
        deferred_alloc_char_dummy=deferred_alloc_char_dummy,
    )
    copyback: tuple[AdaptationKind, ...] = (
        (AdaptationKind.COPY_OUT,)
        if copy_out or (char_flags.needs_pad and definable and dummy_intent is not IntentMode.IN)
        else ()
    )
    return ArgumentPlan(
        actual_binding=binding,
        representation=form,
        conversion=conversion,
        adaptation_steps=steps,
        prefix_actions=(),
        expression_access=bound_ref.access_plan_id if bound_ref is not None else NoPlan(PlanFamily.ACCESS),
        suffix_copyback=copyback,
        temporary_lifetime=TemporaryLifetime.THROUGH_POST_CALL_ACTIONS if copyback else TemporaryLifetime.CALL,
        presence=presence,
        dummy_type=dummy_type,
        actual_type=actual_type,
        dummy_rank=dummy_rank,
        actual_rank=actual_rank,
        dummy_intent=dummy_intent,
        actual_is_definable=definable,
        actual_is_noncontiguous=needs_pack,
        actual_is_descriptor=descriptor,
        actual_is_char_array=char_flags.is_char_array,
        actual_is_substring=is_substring,
        hidden_presence_needed=hidden_presence_needed,
        hidden_char_len_needed=char_flags.hidden_char_len_needed,
        needs_char_pad_temp=char_flags.needs_pad,
        actual_is_section=is_section,
        dummy_is_assumed_rank=dummy_is_assumed_rank_val,
        actual_is_assumed_size=actual_is_assumed_size_val,
        dummy_is_alloc_or_ptr=formal_alloc_or_ptr,
        dummy_is_allocatable=formal_is_allocatable,
        dummy_is_deferred_alloc_char=deferred_alloc_char_dummy,
        dummy_requires_contiguous_descriptor=(
            form is PassingKind.DESCRIPTOR
            and actual_rank > 0
            and not is_elem_slot
            and not formal_alloc_or_ptr
            and not _is_poly_type(dummy_type)
            and (
                "CONTIGUOUS" in iface_attrs
                or any(rc.value.contiguous for fd in formal_decls for rc in fd.role.cases)
            )
        ),
        procedure_actual=proc_actual,
    )


__all__ = ["build_argument_plan", "intent_from_iface_attrs", "resolve_actual_decls"]
