"""WP2.5 Pass 5: synthesize implicit scalar entities on non-IMPLICIT-NONE guards."""

from __future__ import annotations

from src.hir.guards import GuardArena, Proof
from src.hir.semantic_builder import (
    CellKey,
    CollectedDeclArm,
    SemanticBuilder,
    StageToken,
    source_field,
    source_scalar_str,
    source_single_field,
)
from src.hir.semantic_values import EntityID, EntityKind, GuardID, NodeID
from src.hir.source_model import (
    SourceChild,
    SourceChoice,
    SourceNode,
    SourceNodeKind,
    SourceUnitBodyPhase,
)
from src.passes.infrastructure import (
    DiagnosticCollector,
    Pass,
    PassContext,
    PassResult,
)
from src.passes.scope_collect import iter_unit_body_nodes

_SUPPORTED_EXEC_STATEMENTS = frozenset({"Assignment", "IoStatement", "Stop"})
_SUPPORTED_EXPR_TAGS = frozenset({"Literal", "Identifier", "BinaryOp", "UnaryOp"})


def _collect_designators_in_node(
    builder: SemanticBuilder,
    node_id: NodeID,
    dc: DiagnosticCollector,
    out: list[tuple[NodeID, str]],
) -> None:
    if not builder.has_source_node(node_id):
        return
    node = builder.source_node(node_id)
    st = node.node_id.structural_path
    tag = str(st[1]) if len(st) > 1 else ""
    if tag == "VariableInfo":
        return

    if node.kind is SourceNodeKind.CONSTRUCT:
        err = builder.mark_unsupported(
            CellKey(node_id, "R5" if "Call" in tag else "R2", "construct"),
            "R2",
            f"control-flow construct '{tag or node.kind.value}' is not supported in M2",
            node_id,
        ).error
        dc.error("E_UNSUP", str(err))
        return

    if node.kind is SourceNodeKind.DESIGNATOR:
        if source_field(node, "subscripts"):
            err = builder.mark_unsupported(
                CellKey(node_id, "R3", "subscript"),
                "R3",
                "array subscripts are not supported in M2",
                node_id,
            ).error
            dc.error("E_UNSUP", str(err))
            return
        if source_field(node, "components"):
            err = builder.mark_unsupported(
                CellKey(node_id, "R4", "component"),
                "R4",
                "derived-type component references are not supported in M2",
                node_id,
            ).error
            dc.error("E_UNSUP", str(err))
            return
        name = source_scalar_str(node, "name").strip()
        if not name:
            name = source_scalar_str(node, "base_name").strip()
        if name:
            out.append((node_id, name))
        return

    if node.kind is SourceNodeKind.EXPRESSION and tag not in _SUPPORTED_EXPR_TAGS:
        family = "R5" if "Call" in tag else "R3" if "Array" in tag else "R2"
        err = builder.mark_unsupported(
            CellKey(node_id, family, "expr"),
            family,
            f"expression form '{tag or node.kind.value}' is not supported in M2",
            node_id,
        ).error
        dc.error("E_UNSUP", str(err))
        return

    if node.kind is SourceNodeKind.STATEMENT and tag not in _SUPPORTED_EXEC_STATEMENTS:
        if "Call" in tag or tag in ("ExternalStmt", "IntrinsicStmt", "EntryStmt"):
            family = "R5"
        elif tag in (
            "DataStmt",
            "EquivalenceStmt",
            "SaveStmt",
            "CommonStmt",
            "AllocateStmt",
            "DeallocateStmt",
            "NullifyStmt",
            "PointerAssignment",
        ):
            family = "R3"
        elif tag in (
            "FormatStmt",
            "NamelistStmt",
            "OpenStmt",
            "CloseStmt",
            "InquireStmt",
            "RewindStmt",
            "BackspaceStmt",
            "EndfileStmt",
        ):
            family = "R7"
        else:
            family = "R2"
        err = builder.mark_unsupported(
            CellKey(node_id, family, "stmt"),
            family,
            f"statement '{tag or node.kind.value}' is not supported in M2",
            node_id,
        ).error
        dc.error("E_UNSUP", str(err))
        return

    _walk_source_fields(builder, node, dc, out)


def _walk_source_fields(
    builder: SemanticBuilder,
    node: SourceNode,
    dc: DiagnosticCollector,
    out: list[tuple[NodeID, str]],
) -> None:
    def visit(val: object) -> None:
        if isinstance(val, SourceChild):
            _collect_designators_in_node(builder, val.node_id, dc, out)
        elif isinstance(val, SourceChoice):
            for alt in val.alternatives:
                for sub in alt.items:
                    visit(sub)
        elif hasattr(val, "items") and isinstance(getattr(val, "items"), tuple):
            for sub in getattr(val, "items"):
                visit(sub)
        elif hasattr(val, "expression"):
            visit(getattr(val, "expression"))

    for fld in node.fields:
        for item in fld.items:
            visit(item)


def _default_implicit_type(name: str, ctx: PassContext) -> tuple[str, int]:
    first = name[:1].lower()
    if "i" <= first <= "n":
        return "INTEGER", int(ctx.int_width)
    return "REAL", int(ctx.real_width)


class ImplicitEntityPass(Pass):
    """Create implicit scalar entities only where IMPLICIT NONE does not cover a reference."""

    name = "implicit-entity"
    description = "Collect implicit scalar entities using Fortran default implicit rules"
    input_type = dict
    output_type = dict
    requires = {"semantic_builder", "declarations_collected", "associations_closed"}
    produces = {"implicit_entities_collected"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        dc = DiagnosticCollector()
        builder: SemanticBuilder | None = ctx.semantic_builder
        if builder is None:
            dc.error("E060", "implicit-entity missing semantic_builder")
            return PassResult.failure(dc, partial_output=input_data)

        arena: GuardArena = builder.guard_arena()

        for unit in builder.units():
            unit_node = builder.source_node(unit.unit_node_id)
            designators: list[tuple[NodeID, str]] = []
            for phase, child_id in iter_unit_body_nodes(builder, unit_node):
                if phase is SourceUnitBodyPhase.SPECIFICATION:
                    child = builder.source_node(child_id)
                    if child.kind is SourceNodeKind.DECLARATION:
                        ks = source_single_field(child, "kind_selector")
                        if hasattr(ks, "expression") and isinstance(
                            getattr(ks, "expression"), SourceChild
                        ):
                            _collect_designators_in_node(
                                builder, getattr(ks, "expression").node_id, dc, designators
                            )
                        for var_item in source_field(child, "variables"):
                            if isinstance(var_item, SourceChild):
                                vnode = builder.source_node(var_item.node_id)
                                init_v = source_single_field(vnode, "initial_value")
                                if isinstance(init_v, SourceChild):
                                    _collect_designators_in_node(
                                        builder, init_v.node_id, dc, designators
                                    )
                    elif child.kind is not SourceNodeKind.DIRECTIVE:
                        _collect_designators_in_node(builder, child_id, dc, designators)
                    continue
                if phase in (SourceUnitBodyPhase.EXECUTION, SourceUnitBodyPhase.GUARDED):
                    _collect_designators_in_node(builder, child_id, dc, designators)

            existing = builder.decl_arms_for_scope(unit.unit_scope)
            covered_explicit: dict[str, GuardID] = {
                name: arena.or_(*(arm.guard for arm in arms))
                for name, arms in existing.items()
            }
            none_guard = builder.implicit_none_guard(unit.unit_scope)
            implicit_seen: dict[str, tuple[EntityID, str]] = {}

            for desig_id, raw_name in designators:
                key_name = raw_name.lower()
                ref_guard = builder.node_guard(desig_id)
                explicit_guard = covered_explicit.get(key_name, arena.false())
                uncovered = arena.and_(ref_guard, arena.not_(explicit_guard))
                if arena.satisfiable(uncovered) is Proof.NO:
                    continue
                implicit_allowed = arena.and_(uncovered, arena.not_(none_guard))
                if arena.satisfiable(implicit_allowed) is Proof.NO:
                    continue

                if key_name in existing:
                    entity_id = existing[key_name][0].entity_id
                elif key_name in implicit_seen:
                    entity_id = implicit_seen[key_name][0]
                else:
                    entity_id = EntityID(
                        kind=EntityKind.DATA,
                        scope=unit.unit_scope,
                        declaration_node=desig_id,
                        item_position=0,
                    )
                    implicit_seen[key_name] = (entity_id, raw_name)
                    builder.set_entity_name(entity_id, raw_name)

                var_type, kind_w = _default_implicit_type(raw_name, ctx)
                builder.add_decl_arm(
                    CollectedDeclArm(
                        entity_id=entity_id,
                        scope_id=unit.unit_scope,
                        var_name=key_name,
                        guard=implicit_allowed,
                        var_type=var_type,
                        kind_value=kind_w,
                        kind_name="",
                        kind_selector_node=None,
                        kind_selector_token="",
                        is_parameter=False,
                        initializer_node=None,
                        decl_node_id=desig_id,
                        origin=builder.source_node(desig_id).origin,
                    )
                )
                prev = covered_explicit.get(key_name, arena.false())
                covered_explicit[key_name] = arena.or_(prev, implicit_allowed)

        ctx.implicit_entities_collected = StageToken("implicit-entity", self.name, ())
        if dc.has_errors:
            return PassResult.failure(dc, partial_output=input_data)
        return PassResult.success(input_data, diagnostics=dc)
