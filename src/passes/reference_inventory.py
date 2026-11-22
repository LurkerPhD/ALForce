"""WP2.5 Pass 6: inventory every identifier reference site in declaration and execution trees."""

from __future__ import annotations

from src.hir.semantic_builder import (
    CollectedRefRecord,
    SemanticBuilder,
    StageToken,
    source_field,
    source_scalar_str,
    source_single_field,
    source_substring_parts,
)
from src.hir.semantic_values import NodeID, ReferenceID, ScopeID
from src.hir.source_model import (
    SourceActual,
    SourceChild,
    SourceChoice,
    SourceFieldValueChoice,
    SourceNode,
    SourceNodeKind,
    SourceSequenceValue,
    SourceTypeSelectorSyntax,
    SourceUnitBodyPhase,
)
from src.passes.infrastructure import (
    DiagnosticCollector,
    Pass,
    PassContext,
    PassResult,
)
from src.passes.scope_collect import iter_unit_body_nodes


def _collect_refs_recursive(
    builder: SemanticBuilder,
    scope_id: ScopeID,
    node_id: NodeID,
    dc: DiagnosticCollector,
    seen: set[NodeID] | None = None,
) -> None:
    if seen is not None:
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

    if tag in ("ArrayRef", "SubstringRef"):
        sub_parts = source_substring_parts(node)
        if sub_parts is not None and sub_parts[0]:
            raw_name = sub_parts[0]
            ref_id = ReferenceID(owner=scope_id, node_id=node_id, field_path=("name",))
            rec = CollectedRefRecord(
                reference_id=ref_id,
                scope_id=scope_id,
                node_id=node_id,
                name=raw_name.lower(),
                guard=builder.node_guard(node_id),
                origin=node.origin,
                is_write=(str(st[-1]) == "target"),
            )
            builder.add_ref_record(rec)
            builder.associate_node_record(node_id, ref_id)
    elif node.kind is SourceNodeKind.DESIGNATOR:
        if source_field(node, "subscripts") or source_field(node, "components"):
            return
        raw_name = source_scalar_str(node, "name").strip()
        if not raw_name:
            raw_name = source_scalar_str(node, "base_name").strip()
        if not raw_name:
            return
        ref_id = ReferenceID(owner=scope_id, node_id=node_id, field_path=("name",))
        rec = CollectedRefRecord(
            reference_id=ref_id,
            scope_id=scope_id,
            node_id=node_id,
            name=raw_name.lower(),
            guard=builder.node_guard(node_id),
            origin=node.origin,
            is_write=(str(st[-1]) == "target"),
        )
        builder.add_ref_record(rec)
        builder.associate_node_record(node_id, ref_id)
        return

    if node.kind is SourceNodeKind.CONSTRUCT and tag == "DoLoop":
        loop_var = source_scalar_str(node, "var_name").strip()
        if loop_var:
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

    def visit(val: object) -> None:
        if isinstance(val, SourceChild):
            _collect_refs_recursive(builder, scope_id, val.node_id, dc, seen)
        elif isinstance(val, SourceActual):
            visit(val.value)
        elif hasattr(val, "expression_node") and isinstance(getattr(val, "expression_node"), NodeID):
            _collect_refs_recursive(builder, scope_id, getattr(val, "expression_node"), dc, seen)
        elif isinstance(val, SourceChoice):
            for alt in val.alternatives:
                for sub in alt.items:
                    visit(sub)
        elif isinstance(val, SourceFieldValueChoice):
            for val_alt in val.alternatives:
                visit(val_alt.value)
        elif hasattr(val, "entries") and isinstance(getattr(val, "entries"), tuple):
            for entry in getattr(val, "entries"):
                if hasattr(entry, "value"):
                    visit(getattr(entry, "value"))
        elif hasattr(val, "items") and isinstance(getattr(val, "items"), tuple):
            for sub in getattr(val, "items"):
                visit(sub)
        elif hasattr(val, "expression"):
            visit(getattr(val, "expression"))

    for fld in node.fields:
        for item in fld.items:
            visit(item)


def _collect_selector_refs(
    builder: SemanticBuilder,
    scope_id: ScopeID,
    sel: object,
    dc: DiagnosticCollector,
    seen: set[NodeID],
) -> None:
    if not isinstance(sel, SourceTypeSelectorSyntax):
        return
    expr = sel.expression
    if isinstance(expr, SourceChild):
        _collect_refs_recursive(builder, scope_id, expr.node_id, dc, seen)
    elif isinstance(expr, SourceSequenceValue):
        for sub in expr.items:
            if isinstance(sub, SourceChild):
                _collect_refs_recursive(builder, scope_id, sub.node_id, dc, seen)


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

        for unit in builder.units():
            unit_node: SourceNode = builder.source_node(unit.unit_node_id)
            seen_nodes: set[NodeID] = set()
            for phase, child_id in iter_unit_body_nodes(builder, unit_node):
                child = builder.source_node(child_id)
                if child.kind is SourceNodeKind.DECLARATION and phase in (
                    SourceUnitBodyPhase.SPECIFICATION,
                    SourceUnitBodyPhase.GUARDED,
                ):
                    _collect_selector_refs(
                        builder, unit.unit_scope, source_single_field(child, "kind_selector"), dc, seen_nodes
                    )
                    _collect_selector_refs(
                        builder, unit.unit_scope, source_single_field(child, "length_selector"), dc, seen_nodes
                    )
                    for var_item in source_field(child, "variables"):
                        if isinstance(var_item, SourceChild):
                            vnode = builder.source_node(var_item.node_id)
                            _collect_selector_refs(
                                builder,
                                unit.unit_scope,
                                source_single_field(vnode, "length_selector"),
                                dc,
                                seen_nodes,
                            )
                            init_v = source_single_field(vnode, "initial_value")
                            if isinstance(init_v, SourceChild):
                                _collect_refs_recursive(
                                    builder,
                                    unit.unit_scope,
                                    init_v.node_id,
                                    dc,
                                    seen_nodes,
                                )
                    continue
                if phase in (SourceUnitBodyPhase.EXECUTION, SourceUnitBodyPhase.GUARDED):
                    _collect_refs_recursive(builder, unit.unit_scope, child_id, dc, seen_nodes)

        ctx.reference_inventory = tuple(rec.reference_id for rec in builder.ref_records())
        if dc.has_errors:
            return PassResult.failure(dc, partial_output=input_data)
        return PassResult.success(input_data, diagnostics=dc)
