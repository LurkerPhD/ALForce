"""WP2.7 Pass 2: validate sealed BoundProgram and enforce post-seal legacy isolation."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

from src.hir.bound_program import BoundProgram, MissingBoundRecord
from src.hir.guards import GuardArena, Proof
from src.hir.semantic_plans import ProcedurePlan
from src.hir.semantic_builder import BoundValidationError
from src.hir.semantic_values import (
    CompilationID,
    EntityID,
    GuardedValue,
    NoPlan,
    PlanFamily,
    PlanID,
    ReferenceID,
    StorageID,
    TypeID,
)
from src.passes.infrastructure import (
    DiagnosticCollector,
    Pass,
    PassContext,
    PassResult,
)

_FORBIDDEN_CTX_ATTRS = frozenset({
    "global_symbols",
    "hir_units",
    "implicit_types",
    "param_values",
    "common_layouts",
    "equiv_groups",
    "callee_signatures",
    "type_decls",
    "struct_defs",
    "interface_map",
    "entry_info",
})

_FORBIDDEN_LEGACY_MODULE_PREFIXES = (
    "src.symbol_table",
    "src.lowering.call_hir",
    "src.lowering.common_hir",
    "src.lowering.decl_hir",
    "src.lowering.entry_hir",
    "src.lowering.equiv_hir",
    "src.lowering.expr_hir",
    "src.lowering.final_hir",
    "src.lowering.intent_hir",
    "src.lowering.io_hir",
    "src.lowering.stmt_hir",
    "src.lowering.unit_hir",
)


def assert_no_legacy_post_seal_access(target: str) -> None:
    """Verify post-seal consumer code does not reference legacy AST/symbol-table state."""
    try:
        tree = ast.parse(target)
    except SyntaxError as exc:
        raise BoundValidationError(f"invalid Python syntax in post-seal consumer: {exc}") from exc

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                for prefix in _FORBIDDEN_LEGACY_MODULE_PREFIXES:
                    if alias.name == prefix or alias.name.startswith(prefix + "."):
                        raise BoundValidationError(
                            f"forbidden legacy post-seal import: {alias.name}"
                        )
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            for prefix in _FORBIDDEN_LEGACY_MODULE_PREFIXES:
                if mod == prefix or mod.startswith(prefix + "."):
                    raise BoundValidationError(
                        f"forbidden legacy post-seal import from {mod}"
                    )
        elif isinstance(node, ast.Attribute):
            if (
                isinstance(node.value, ast.Name)
                and node.value.id == "ctx"
                and node.attr in _FORBIDDEN_CTX_ATTRS
            ):
                raise BoundValidationError(
                    f"forbidden legacy post-seal context access: ctx.{node.attr}"
                )


def validate_bound_program(
    program: BoundProgram,
    *,
    expected_compilation_id: CompilationID | None = None,
) -> None:
    """Verify every ID, GuardedValue coverage invariant, and reference in BoundProgram."""
    if expected_compilation_id is not None and program.compilation_id != expected_compilation_id:
        raise MissingBoundRecord(expected_compilation_id)

    for root_id in program.root_node_ids:
        program.node(root_id)

    for node in program.nodes:
        if not isinstance(node.records, tuple):
            continue
        for rec_id in node.records:
            if isinstance(rec_id, EntityID):
                program.entity(rec_id)
            elif isinstance(rec_id, ReferenceID):
                program.reference(rec_id)
            elif isinstance(rec_id, TypeID):
                program.type_layout(rec_id)
            elif isinstance(rec_id, StorageID):
                program.storage_plan(rec_id)
            elif isinstance(rec_id, PlanID):
                if rec_id.family is PlanFamily.EXPORT:
                    program.export_plan(rec_id)
                elif rec_id.family is PlanFamily.NAME:
                    if isinstance(rec_id.owner, EntityID):
                        program.names_for(rec_id.owner)
                    else:
                        raise MissingBoundRecord(rec_id)
                else:
                    program.operation(rec_id)

    arena = GuardArena.from_snapshot(program.guard_domain)
    for _plan_id, plan in program.operations:
        if not isinstance(plan, ProcedurePlan):
            continue
        program.entity(plan.procedure)
        values: tuple[GuardedValue[Any], ...] = (plan.result, *plan.formal_slots, *plan.hidden_slots)
        for value in values:
            if (arena.satisfiable(value.missing) is not Proof.NO
                    or arena.satisfiable(value.conflict) is not Proof.NO):
                raise BoundValidationError(f"incomplete or conflicting procedure plan {plan.plan_id}")
    for _plan_id, export in program.exports:
        for prototype in export.prototypes:
            if not isinstance(program.operation(prototype), ProcedurePlan):
                raise BoundValidationError(f"prototype is not a procedure plan: {prototype}")
    for entity in program.entities:
        program.names_for(entity.entity_id)
        for decl in entity.declarations:
            if not decl.type.cases:
                raise BoundValidationError(f"entity {entity.entity_id} has empty type cases")
            if arena.satisfiable(decl.type.conflict) is not Proof.NO:
                raise BoundValidationError(f"entity {entity.entity_id} has conflicting types")
            if arena.satisfiable(decl.type.missing) is not Proof.NO:
                raise BoundValidationError(f"entity {entity.entity_id} has uncovered type domain")
            if not decl.shape.cases:
                raise BoundValidationError(f"entity {entity.entity_id} has empty shape cases")
            if arena.satisfiable(decl.shape.conflict) is not Proof.NO:
                raise BoundValidationError(f"entity {entity.entity_id} has conflicting shapes")
            if arena.satisfiable(decl.shape.missing) is not Proof.NO:
                raise BoundValidationError(f"entity {entity.entity_id} has uncovered shape domain")

    for _ref_id, bref in program.references:
        if not isinstance(bref.access_plan_id, NoPlan):
            program.operation(bref.access_plan_id)
        if arena.satisfiable(bref.targets.missing) is not Proof.NO:
            raise BoundValidationError(
                f"unbound reference {bref.reference_id}: missing target coverage"
            )
        for case in bref.targets.cases:
            program.entity(case.value)


def iter_post_seal_consumer_paths(src_root: Path) -> list[Path]:
    """Return every post-seal consumer Python module that must obey legacy isolation."""
    paths = [src_root / "passes" / "bound_lowering.py"]
    lowering_dir = src_root / "lowering"
    if lowering_dir.is_dir():
        paths.extend(sorted(lowering_dir.glob("bound_*.py")))
    return paths


class BoundValidationPass(Pass):
    """Validate sealed BoundProgram invariants before post-seal BoundLoweringPass."""

    name = "bound-validation"
    description = "Validate sealed BoundProgram completeness and guard coverage"
    input_type = dict
    output_type = dict
    requires = {"semantic_builder", "bound_program", "guard_domain"}
    produces = {"bound_validated"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        dc = DiagnosticCollector()
        builder = ctx.semantic_builder
        program: BoundProgram | None = ctx.bound_program
        if builder is None or program is None or not getattr(builder, "is_sealed", False):
            ctx.bound_validated = False
            dc.error("E_BOUND", "bound-validation requires a sealed BoundProgram")
            return PassResult.failure(dc, partial_output=input_data)

        try:
            validate_bound_program(program, expected_compilation_id=builder.compilation_id)
            repo_src = Path(__file__).resolve().parents[1]
            for rel in iter_post_seal_consumer_paths(repo_src):
                if rel.is_file():
                    assert_no_legacy_post_seal_access(rel.read_text(encoding="utf-8"))
        except (MissingBoundRecord, BoundValidationError) as exc:
            ctx.bound_validated = False
            dc.error("E_BOUND", str(exc))
            return PassResult.failure(dc, partial_output=input_data)

        ctx.bound_validated = True
        return PassResult.success(input_data, diagnostics=dc)
