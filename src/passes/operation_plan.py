"""WP2.6 Pass 2: construct AccessPlan and IOPlan records from solved semantic facts."""

from __future__ import annotations

from typing import Any

from src.abi.target import DEFAULT_TARGET
from src.hir.guards import GuardArena, Proof
from src.hir.semantic_builder import (
    CellKey,
    SemanticBuilder,
    StageToken,
    WritePlanRecord,
    make_guarded_value,
    source_field,
    source_scalar_int,
    source_scalar_str,
    source_substring_parts,
)
from src.hir.semantic_values import (
    CoverageEvidenceKind,
    IntrinsicCategory,
    IntrinsicTypeExpr,
    EntityID,
    GuardID,
    GuardedCase,
    NodeID,
    OperationID,
    OperationKind,
    PlanFamily,
    PlanID,
)
from src.hir.semantic_plans import (
    AccessKind,
    AccessPlan,
    FormalSlot,
    HiddenSlot,
    HiddenSlotKind,
    LinkageKind,
    NoHiddenSource,
    NoResult,
    PassingKind,
    PresenceRule,
    ProcedurePlan,
    ResultKind,
    ResultProtocol,
    ProcedureResult,
    ShapeForm,
    DimensionPlan,
    IOControl,
    IOControlKind,
    IODirection,
    IOItem,
    IOLiteralControl,
    IOPlan,
    ListDirectedFormat,
    LiteralFormat,
    ShapeSpec,
)
from src.hir.source_model import (
    SourceChild,
    SourceChoice,
    SourceFieldValueChoice,
    SourceNodeKind,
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


def _iter_nested_stmt_ids(builder: SemanticBuilder, item: object, out: list[NodeID]) -> None:
    if isinstance(item, SourceChild):
        nid = item.node_id
        if not builder.has_source_node(nid):
            return
        out.append(nid)
        node = builder.source_node(nid)
        st = node.node_id.structural_path
        tag = str(st[1]) if len(st) > 1 else ""
        if tag == "IfBlock":
            for fld_name in ("then_body", "else_if_blocks", "else_body"):
                for sub in source_field(node, fld_name):
                    _iter_nested_stmt_ids(builder, sub, out)
        elif tag == "DoLoop":
            for sub in source_field(node, "body"):
                _iter_nested_stmt_ids(builder, sub, out)
        elif tag == "SelectCase":
            for case_item in source_field(node, "cases"):
                _iter_select_case_bodies(builder, case_item, out)
            for sub in source_field(node, "default_body"):
                _iter_nested_stmt_ids(builder, sub, out)
        return
    if isinstance(item, SourceChoice):
        for alt in item.alternatives:
            for sub in alt.items:
                _iter_nested_stmt_ids(builder, sub, out)
    elif isinstance(item, SourceFieldValueChoice):
        for val_alt in item.alternatives:
            _iter_nested_stmt_ids(builder, val_alt.value, out)
    elif isinstance(item, SourceSequenceValue):
        for seq_sub in item.items:
            _iter_nested_stmt_ids(builder, seq_sub, out)


def _iter_select_case_bodies(builder: SemanticBuilder, item: object, out: list[NodeID]) -> None:
    if isinstance(item, SourceChoice):
        for alt in item.alternatives:
            for sub in alt.items:
                _iter_select_case_bodies(builder, sub, out)
    elif isinstance(item, SourceFieldValueChoice):
        for val_alt in item.alternatives:
            _iter_select_case_bodies(builder, val_alt.value, out)
    elif isinstance(item, SourceSequenceValue) and len(item.items) >= 2:
        _iter_nested_stmt_ids(builder, item.items[1], out)


class OperationPlanPass(Pass):
    """Build AccessPlan and IOPlan records prior to storage/name planning."""

    name = "operation-plan"
    description = "Build AccessPlan and IOPlan records from solved BoundReferences"
    input_type = dict
    output_type = dict
    requires = {"semantic_builder", "solved_program", "abi_target"}
    produces = {
        "operation_plan_index",
        "call_plan_store",
        "write_plan_index",
        "planned_program",
    }

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        dc = DiagnosticCollector()
        builder: SemanticBuilder | None = ctx.semantic_builder
        if builder is None:
            dc.error("E060", "operation-plan missing semantic_builder")
            return PassResult.failure(dc, partial_output=input_data)

        arena: GuardArena = builder.guard_arena()
        decls_by_key = builder.scope_decls_by_key()
        op_index: dict[PlanID, AccessPlan | IOPlan] = {}
        write_index: dict[PlanID, WritePlanRecord] = {}

        for ref in builder.ref_records():
            arms = decls_by_key.get((ref.scope_id, ref.name), ())
            if not arms:
                continue
            eid = arms[0].entity_id
            op_id = OperationID(ref.node_id, OperationKind.EXPRESSION, 0)
            plan_id = PlanID(op_id, PlanFamily.ACCESS)
            eid_gv = make_guarded_value(
                arena,
                ref.guard,
                (GuardedCase(ref.guard, eid, (ref.origin,)),),
                kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                input_ids=(ref.reference_id, plan_id),
            )
            solved_f = builder.solved_expr(ref.node_id)
            ref_rank = solved_f.rank if solved_f is not None else 0
            b_decls = builder.bound_declarations(eid)
            shape_specs = (
                [
                    c.value
                    for c in b_decls[0].shape.cases
                    if isinstance(c.value, ShapeSpec)
                    and arena.satisfiable(arena.and_(ref.guard, c.guard)) is not Proof.NO
                ]
                if b_decls
                else []
            )
            rank_gv = make_guarded_value(
                arena,
                ref.guard,
                (GuardedCase(ref.guard, ref_rank, (ref.origin,)),),
                kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                input_ids=(plan_id,),
            )
            desc_gv = make_guarded_value(
                arena,
                ref.guard,
                (GuardedCase(ref.guard, any(
                    any(form.value is ShapeForm.ASSUMED_SHAPE for form in shape.form.cases)
                    for shape in shape_specs), (ref.origin,)),),
                kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                input_ids=(plan_id,),
            )
            writable_flag = ref.is_write and not any(a.is_parameter for a in arms)
            writ_gv = make_guarded_value(
                arena,
                ref.guard,
                (GuardedCase(ref.guard, writable_flag, (ref.origin,)),),
                kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                input_ids=(plan_id,),
            )
            ref_node = builder.source_node(ref.node_id)
            st = ref_node.node_id.structural_path
            ref_tag = str(st[1]) if len(st) > 1 else ""
            dims: tuple[DimensionPlan, ...] = ()
            if ref_tag == "SubstringRef":
                op_kind = AccessKind.SUBSTRING
            elif ref_tag in ("ArrayRef", "FunctionCall"):
                if shape_specs:
                    op_kind = AccessKind.SECTION if ref_rank > 0 else AccessKind.ARRAY
                    dims = shape_specs[0].dimensions if ref_tag == "Identifier" or ref_rank == 0 else ()
                elif source_substring_parts(ref_node) is not None:
                    op_kind = AccessKind.SUBSTRING
                else:
                    op_kind = AccessKind.SCALAR
            elif shape_specs:
                op_kind = AccessKind.ARRAY
                dims = shape_specs[0].dimensions
            else:
                op_kind = AccessKind.SCALAR
            plan = AccessPlan(
                plan_id=plan_id,
                entity=eid_gv,
                guard=ref.guard,
                kind=op_kind,
                component_path=(),
                rank=rank_gv,
                dimensions=dims,
                descriptor=desc_gv,
                writable=writ_gv,
                aliases=(),
            )
            builder.add_operation(plan_id, plan)
            op_index[plan_id] = plan

        for unit in builder.units():
            if unit.unit_kind not in ("Subroutine", "Function") or unit.proc_entity_id is None:
                continue
            unit_guard = builder.node_guard(unit.unit_node_id)
            origin = builder.source_node(unit.unit_node_id).origin
            proc_id = PlanID(OperationID(unit.unit_node_id, OperationKind.PROCEDURE, 0),
                             PlanFamily.PROCEDURE)

            def guarded(domain: GuardID, cases: Any) -> Any:
                return make_guarded_value(arena, domain, tuple(cases),
                                          kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                                          input_ids=(proc_id,))

            formal_slots = []
            presence_slots = []
            char_slots = []
            for position, name in enumerate(unit.dummy_names):
                arms = decls_by_key.get((unit.unit_scope, name), ())
                if not arms:
                    continue
                eid = arms[0].entity_id
                decls = builder.bound_declarations(eid)
                if not decls:
                    continue
                decl = decls[0]
                slot_cases = []
                optional_cases = []
                char_cases = []
                for role_case in decl.role.cases:
                    for shape_case in decl.shape.cases:
                        active = arena.and_(role_case.guard, shape_case.guard, unit_guard)
                        if arena.satisfiable(active) is Proof.NO:
                            continue
                        role = role_case.value
                        descriptor = (isinstance(shape_case.value, ShapeSpec) and any(
                            form.value is ShapeForm.ASSUMED_SHAPE for form in shape_case.value.form.cases))
                        passing = (PassingKind.BY_VALUE if role.value else
                                   PassingKind.DESCRIPTOR if descriptor else PassingKind.BY_REFERENCE)
                        slot = FormalSlot(eid, position, passing, role.intent, role.optional,
                                          role.value, PresenceRule.OPTIONAL_PRESENCE if role.optional
                                          else PresenceRule.REQUIRED, decl.type, ())
                        slot_cases.append(GuardedCase(active, slot, (origin,)))
                        if role.optional and role.value:
                            optional_cases.append(GuardedCase(active, HiddenSlot(
                                HiddenSlotKind.OPTIONAL_PRESENCE, position, decl.type,
                                unit.dummy_node_ids[position]), (origin,)))
                        for type_case in decl.type.cases:
                            g = arena.and_(active, type_case.guard)
                            if (arena.satisfiable(g) is not Proof.NO
                                    and isinstance(type_case.value, IntrinsicTypeExpr)
                                    and type_case.value.category is IntrinsicCategory.CHARACTER):
                                char_cases.append(GuardedCase(g, HiddenSlot(
                                    HiddenSlotKind.CHARACTER_LENGTH, position, decl.type,
                                    unit.dummy_node_ids[position]), (origin,)))
                formal_slots.append(guarded(unit_guard, slot_cases))
                if optional_cases:
                    presence_slots.append(guarded(arena.or_(*(c.guard for c in optional_cases)), optional_cases))
                if char_cases:
                    char_slots.append(guarded(arena.or_(*(c.guard for c in char_cases)), char_cases))

            result_cases: list[GuardedCase[ProcedureResult]] = []
            result_hidden = []
            if unit.unit_kind == "Subroutine":
                result_cases.append(GuardedCase(unit_guard, NoResult(), (origin,)))
            else:
                arms = decls_by_key.get((unit.unit_scope, unit.result_name), ())
                if arms and builder.bound_declarations(arms[0].entity_id):
                    eid = arms[0].entity_id
                    decl = builder.bound_declarations(eid)[0]
                    signatures = set()
                    for type_case in decl.type.cases:
                        for shape_case in decl.shape.cases:
                            g = arena.and_(type_case.guard, shape_case.guard, unit_guard)
                            if arena.satisfiable(g) is Proof.NO:
                                continue
                            typ = type_case.value
                            kind = (ResultKind.ARRAY_BUFFER if isinstance(shape_case.value, ShapeSpec)
                                    else ResultKind.CHARACTER_BUFFER if isinstance(typ, IntrinsicTypeExpr)
                                    and typ.category is IntrinsicCategory.CHARACTER else ResultKind.VALUE)
                            signatures.add((kind, typ if kind is ResultKind.VALUE else None))
                            hidden: tuple[HiddenSlot, ...] = ()
                            if kind is not ResultKind.VALUE:
                                slot_kind = (HiddenSlotKind.ARRAY_RESULT if kind is ResultKind.ARRAY_BUFFER
                                             else HiddenSlotKind.CHARACTER_LENGTH)
                                hidden = (HiddenSlot(slot_kind, 0, decl.type, NoHiddenSource()),)
                                result_hidden.append(GuardedCase(g, hidden[0], (origin,)))
                            result_cases.append(GuardedCase(g, ResultProtocol(kind, eid, decl.type, hidden), (origin,)))
                    if len(signatures) > 1:
                        err = builder.mark_unsupported(CellKey(unit.unit_node_id, "R4", "result_abi"),
                                                       "R4", "function result ABI varies by guard",
                                                       unit.unit_node_id).error
                        dc.error("E_UNSUP", str(err))
            hidden_slots = []
            if result_hidden:
                hidden_slots.append(guarded(arena.or_(*(c.guard for c in result_hidden)), result_hidden))
            hidden_slots.extend(presence_slots)
            hidden_slots.extend(char_slots)
            proc_plan = ProcedurePlan(proc_id, unit.proc_entity_id, unit.unit_scope, unit_guard, (),
                                 tuple(formal_slots), tuple(hidden_slots), (), guarded(unit_guard, result_cases),
                                 LinkageKind.FORTRAN_ABI, (ctx.abi_target or DEFAULT_TARGET).mangle(unit.name))
            builder.add_operation(proc_id, proc_plan)
            builder.associate_node_record(unit.unit_node_id, proc_id)

        for unit in builder.units():
            unit_node = builder.source_node(unit.unit_node_id)
            stmt_ids: list[NodeID] = []
            for phase, top_child_id in iter_unit_body_nodes(builder, unit_node):
                if phase not in (SourceUnitBodyPhase.EXECUTION, SourceUnitBodyPhase.GUARDED):
                    continue
                _iter_nested_stmt_ids(builder, SourceChild(top_child_id), stmt_ids)
            for child_id in stmt_ids:
                stmt = builder.source_node(child_id)
                if stmt.kind is not SourceNodeKind.IO_STATEMENT:
                    continue
                stmt_guard = builder.node_guard(child_id)
                io_type = source_scalar_str(stmt, "io_type").strip().upper()
                if io_type not in ("PRINT", "WRITE"):
                    err = builder.mark_unsupported(
                        CellKey(child_id, "R7", "io_kind"),
                        "R7",
                        f"I/O statement '{io_type}' is not supported in M2 (only PRINT/WRITE)",
                        child_id,
                    ).error
                    dc.error("E_UNSUP", str(err))
                    continue

                unit_spec = "*" if io_type == "PRINT" else source_scalar_str(stmt, "unit", "*").strip()
                if unit_spec not in ("*", "6", ""):
                    err = builder.mark_unsupported(
                        CellKey(child_id, "R7", "unit"),
                        "R7",
                        f"I/O unit '{unit_spec}' is not supported in M2 (only stdout/*)",
                        child_id,
                    ).error
                    dc.error("E_UNSUP", str(err))
                    continue
                norm_unit = "6"

                for bad_int_fld in ("fmt_label", "end_label", "err_label", "eor_label"):
                    if source_scalar_int(stmt, bad_int_fld, 0) != 0:
                        err = builder.mark_unsupported(
                            CellKey(child_id, "R7", bad_int_fld),
                            "R7",
                            f"I/O specifier '{bad_int_fld}' is not supported in M2",
                            child_id,
                        ).error
                        dc.error("E_UNSUP", str(err))
                for bad_str_fld in ("iostat_var", "iomsg_var", "size_out_var", "file", "nml_group", "advance"):
                    if source_scalar_str(stmt, bad_str_fld):
                        err = builder.mark_unsupported(
                            CellKey(child_id, "R7", bad_str_fld),
                            "R7",
                            f"I/O specifier '{bad_str_fld}' is not supported in M2",
                            child_id,
                        ).error
                        dc.error("E_UNSUP", str(err))

                raw_fmt = source_scalar_str(stmt, "fmt", "*").strip()
                is_list_directed = raw_fmt in ("", "*")
                fmt_src = (
                    ListDirectedFormat()
                    if is_list_directed
                    else LiteralFormat(source_node=child_id)
                )

                item_nodes: list[NodeID] = []
                io_items: list[GuardedCase[IOItem]] = []
                item_op_plans: list[PlanID] = []
                for idx, item in enumerate(source_field(stmt, "io_list")):
                    if not isinstance(item, SourceChild):
                        continue
                    item_nodes.append(item.node_id)
                    item_op = PlanID(
                        OperationID(item.node_id, OperationKind.IO, idx),
                        PlanFamily.ACCESS,
                    )
                    ref_id = builder.ref_id_for_node(item.node_id)
                    if ref_id is not None:
                        item_op_id = PlanID(
                            OperationID(item.node_id, OperationKind.EXPRESSION, 0),
                            PlanFamily.ACCESS,
                        )
                        item_op_plans.append(item_op_id)
                        io_items.append(
                            GuardedCase(
                                stmt_guard,
                                IOItem(reference=ref_id, access_plan=item_op_id, is_input=False),
                                (stmt.origin,),
                            )
                        )
                    else:
                        item_op_plans.append(item_op)

                op_id = OperationID(child_id, OperationKind.IO, 0)
                plan_id = PlanID(op_id, PlanFamily.IO)
                unit_ctrl = IOControl(kind=IOControlKind.UNIT, value=IOLiteralControl(literal=child_id))
                fmt_ctrl = IOControl(kind=IOControlKind.FORMAT, value=IOLiteralControl(literal=child_id))
                ctrl_cases = (
                    GuardedCase(stmt_guard, unit_ctrl, (stmt.origin,)),
                    GuardedCase(stmt_guard, fmt_ctrl, (stmt.origin,)),
                )
                controls_gv = (
                    make_guarded_value(
                        arena,
                        stmt_guard,
                        (ctrl_cases[0],),
                        kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                        input_ids=(plan_id,),
                    ),
                    make_guarded_value(
                        arena,
                        stmt_guard,
                        (ctrl_cases[1],),
                        kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                        input_ids=(plan_id,),
                    ),
                )
                items_gv = tuple(
                    make_guarded_value(
                        arena,
                        stmt_guard,
                        (icase,),
                        kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                        input_ids=(plan_id,),
                    )
                    for icase in io_items
                )
                fmt_gv = make_guarded_value(
                    arena,
                    stmt_guard,
                    (GuardedCase(stmt_guard, fmt_src, (stmt.origin,)),),
                    kind=CoverageEvidenceKind.PLAN_CONSTRUCTION,
                    input_ids=(plan_id,),
                )
                io_plan = IOPlan(
                    plan_id=plan_id,
                    guard=stmt_guard,
                    direction=IODirection.WRITE,
                    controls=controls_gv,
                    items=items_gv,
                    format_source=fmt_gv,
                    namelist_entities=(),
                    operation_plans=tuple(item_op_plans),
                )
                rec = WritePlanRecord(
                    plan_id=plan_id,
                    stmt_node_id=child_id,
                    guard=stmt_guard,
                    unit=norm_unit,
                    fmt=raw_fmt or "*",
                    is_list_directed=is_list_directed,
                    item_nodes=tuple(item_nodes),
                    io_plan=io_plan,
                )
                builder.add_write_plan(rec)
                builder.associate_node_record(child_id, plan_id)
                op_index[plan_id] = io_plan
                write_index[plan_id] = rec

        ctx.operation_plan_index = op_index
        ctx.call_plan_store = {}
        ctx.write_plan_index = write_index
        builder.freeze_domain("operations", stage_name="operation-plan", completed_pass=self.name)
        ctx.planned_program = StageToken("operation-plan", self.name, ("operations",))
        if dc.has_errors:
            return PassResult.failure(dc, partial_output=input_data)
        return PassResult.success(input_data, diagnostics=dc)
