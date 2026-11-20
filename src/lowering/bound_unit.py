"""Post-seal PROGRAM translation-unit lowering from BoundProgram into CppTranslationUnit."""

from __future__ import annotations

from src.cpp_ir.cpp_types import CppFundamentalType
from src.cpp_ir.nodes import (
    CppExternBlock,
    CppFunction,
    CppPreprocDirective,
    CppStatement,
    CppTranslationUnit,
)
from src.cpp_ir.validation import validate_translation_unit
from src.hir.bound_program import BoundProgram
from src.hir.guards import GuardArena
from src.hir.semantic_builder import source_scalar_str, source_single_field
from src.hir.semantic_values import EntityID, FileID, NodeID
from src.hir.source_model import (
    ArmID,
    SourceChild,
    SourceChoice,
    SourceUnitBodyPhase,
    SourceUnitBodySyntax,
)
from src.lowering.bound_context import EmissionContext
from src.lowering.bound_stmt import lower_bound_implicit_decls, lower_bound_stmt


def _lower_body_item(
    program: BoundProgram,
    arena: GuardArena,
    item: object,
    int_width: int,
    real_width: int,
    emitted_entities: set[EntityID],
    body_stmts: list[CppStatement],
) -> None:
    if isinstance(item, SourceChild):
        body_stmts.extend(
            lower_bound_stmt(
                program,
                arena,
                item.node_id,
                int_width,
                real_width,
                emitted_entities,
            )
        )
        return
    if isinstance(item, SourceChoice):
        if not item.alternatives:
            return
        first_arm = item.alternatives[0].arm_id
        assert isinstance(first_arm, ArmID)
        origin = first_arm.conditional_origin
        for alt in item.alternatives:
            assert isinstance(alt.arm_id, ArmID)
            body_stmts.append(CppPreprocDirective(text=program.arm_directive(alt.arm_id)))
            for sub in alt.items:
                _lower_body_item(
                    program,
                    arena,
                    sub,
                    int_width,
                    real_width,
                    emitted_entities,
                    body_stmts,
                )
        body_stmts.append(CppPreprocDirective(text=program.end_directive(origin)))


def lower_bound_program(
    emit_ctx: EmissionContext,
    *,
    int_width: int,
    real_width: int,
) -> list[CppTranslationUnit]:
    """Lower all root PROGRAM units in a sealed BoundProgram into CppTranslationUnits."""
    program = emit_ctx.bound_program
    arena = GuardArena.from_snapshot(program.guard_domain)
    by_file: dict[FileID, list[NodeID]] = {}
    for root_node in program.root_nodes():
        by_file.setdefault(root_node.node_id.origin.file_id, []).append(root_node.node_id)

    units: list[CppTranslationUnit] = []
    for file_id, root_ids in by_file.items():
        source_path = program.source_path(file_id)
        functions: list[CppFunction] = []
        emitted_entities: set[EntityID] = set()
        for root_id in root_ids:
            bnode = program.node(root_id)
            emit_ctx.emitted_nodes.add(root_id)
            emit_ctx.node_position = root_id
            unit_syntax = bnode.syntax.source
            unit_name = source_scalar_str(unit_syntax, "name", "main").lower()
            spec_stmts: list[CppStatement] = []
            exec_stmts: list[CppStatement] = []

            body = source_single_field(unit_syntax, "unit_body")
            if isinstance(body, SourceUnitBodySyntax):
                for body_item in body.source_order:
                    target = (
                        spec_stmts
                        if body_item.phase is SourceUnitBodyPhase.SPECIFICATION
                        else exec_stmts
                    )
                    _lower_body_item(
                        program,
                        arena,
                        body_item.child,
                        int_width,
                        real_width,
                        emitted_entities,
                        target,
                    )
            else:
                for fname, target in (("specification", spec_stmts), ("execution", exec_stmts)):
                    fld_val = source_single_field(unit_syntax, fname)
                    _lower_body_item(
                        program,
                        arena,
                        fld_val,
                        int_width,
                        real_width,
                        emitted_entities,
                        target,
                    )

            implicit_stmts = lower_bound_implicit_decls(
                program, root_id, int_width, real_width, emitted_entities
            )
            functions.append(
                CppFunction(
                    name=unit_name,
                    return_type=CppFundamentalType(name="void", size=0),
                    params=[],
                    body=[*spec_stmts, *implicit_stmts, *exec_stmts],
                    early_decls=[],
                    is_program=True,
                    source_file=source_path,
                    source_unit=unit_name,
                )
            )
        tu = CppTranslationUnit(
            source_path=source_path,
            header_name="",
            includes=[],
            cpp_includes=[],
            extern_c_blocks=[CppExternBlock(functions=functions)],
            global_vars=[],
            common_blocks=[],
            forward_decls=[],
            constructor_functions=[],
            struct_defs=[],
        )
        diags = validate_translation_unit(tu)
        if diags:
            raise ValueError("; ".join(d.message for d in diags))
        units.append(tu)
    return units
