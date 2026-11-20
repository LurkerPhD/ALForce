"""M2 gate tests enforcing BoundProgram sealing, guard soundness, and no legacy fallback."""

from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

from src.hir.guards import GuardArena, Proof
from src.hir.semantic_values import (
    CompilationID,
    EntityID,
    EntityKind,
    ExpansionID,
    FileID,
    NodeID,
    OriginID,
    PlanFamily,
    PlanID,
    ReferenceID,
    ScopeID,
    ScopeKind,
    SourceSpan,
    StorageID,
    StorageKind,
)
from src.passes.infrastructure import PassContext, PassResult
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker


REPO_ROOT = Path(__file__).resolve().parents[2]


def _run_bound_pipeline(
    source_path: Path,
    *,
    fail_fast: bool = False,
) -> tuple[PassContext, PassResult, dict]:
    from src.passes.pipeline_def import create_full_pipeline

    preproc = _build_preproc_file_record(
        {"id": source_path.stem, "path": str(source_path), "flags": {}},
        [str(source_path.parent)],
        "gfortran",
    )
    parsed = _parse_file_worker(preproc)
    assert parsed["status"] == "ok", parsed.get("errors")
    parse_result = {"step": "parse", "files": [parsed]}
    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })
    pipeline = create_full_pipeline()
    result = pipeline.run(ctx, parse_result, fail_fast=fail_fast)
    return ctx, result, parse_result


def test_default_pipeline_excludes_legacy_passes_and_keeps_ast_purge_at_8() -> None:
    from src.passes.pipeline_def import create_full_pipeline

    pipeline = create_full_pipeline()
    assert pipeline.purge_ast_after_n_passes == 8
    pass_classes = [type(pass_obj).__name__ for pass_obj in pipeline.passes]
    expected_prefix = [
        "FortranASTToHIRPass",
        "SourceValidationPass",
        "ScopeCollectPass",
        "DeclarationCollectPass",
        "AssociationClosurePass",
        "ImplicitEntityPass",
        "ReferenceInventoryPass",
        "CollectionValidationPass",
        "SemanticSolvePass",
        "OperationPlanPass",
        "StorageLifecyclePlanPass",
        "NameExportPlanPass",
        "SemanticSealPass",
        "BoundValidationPass",
        "BoundLoweringPass",
    ]
    assert pass_classes[:len(expected_prefix)] == expected_prefix
    assert pass_classes[-1] == "EmitPass"
    legacy_names = {
        "SymbolCollectorPass",
        "DeclResolutionPass",
        "ExprTypeResolutionPass",
        "LowerToCppIRPass",
        "ImplicitResolverPass",
    }
    assert legacy_names.isdisjoint(pass_classes)


def test_post_seal_builder_rejects_all_reads_and_writes_while_pipeline_succeeds() -> None:
    from src.hir.semantic_builder import CellKey, PhaseOrderViolation

    scalar_path = REPO_ROOT / "tests" / "e2e_single" / "branch_rebuild_scalar.f90"
    ctx, result, _parse_result = _run_bound_pipeline(scalar_path)

    assert result.ok, [d.message for d in result.diagnostics.errors()]
    assert ctx.bound_program is not None
    assert ctx.semantic_builder is not None
    assert ctx.semantic_builder.is_sealed is True

    builder = ctx.semantic_builder
    entity_id = ctx.bound_program.entities[0].entity_id
    node_id = ctx.bound_program.nodes[0].node_id
    probe_key = CellKey(entity_id, "R2", "type")

    with pytest.raises(PhaseOrderViolation):
        builder.get_cell(probe_key)
    with pytest.raises(PhaseOrderViolation):
        builder.solve_cell(probe_key, None)
    with pytest.raises(PhaseOrderViolation):
        builder.add_dependency(probe_key, probe_key)
    with pytest.raises(PhaseOrderViolation):
        builder.entities()
    with pytest.raises(PhaseOrderViolation):
        builder.mark_unsupported(probe_key, "R2", "post-seal write probe", node_id)


def test_injected_legacy_table_read_in_post_seal_consumer_is_rejected() -> None:
    from src.hir.semantic_builder import BoundValidationError
    from src.passes.bound_validation import assert_no_legacy_post_seal_access

    lowering_files = [
        REPO_ROOT / "src" / "passes" / "bound_lowering.py",
        REPO_ROOT / "src" / "lowering" / "bound_unit.py",
        REPO_ROOT / "src" / "lowering" / "bound_stmt.py",
        REPO_ROOT / "src" / "lowering" / "bound_expr.py",
    ]
    for path in lowering_files:
        assert path.is_file(), f"missing post-seal lowering module {path}"
        assert_no_legacy_post_seal_access(path.read_text(encoding="utf-8"))

    for forbidden_snippet in (
        "def bad(ctx):\n    return ctx.global_symbols\n",
        "from src.symbol_table import ScopedSymbolTable\n",
        "from src.lowering.expr_hir import LowerContext\n",
        "def bad(ctx):\n    return ctx.hir_units\n",
    ):
        with pytest.raises(BoundValidationError):
            assert_no_legacy_post_seal_access(forbidden_snippet)


def test_missing_reference_or_plan_id_and_foreign_compilation_id_raise_missing_bound_record() -> None:
    from src.hir.bound_program import MissingBoundRecord
    from src.passes.bound_validation import validate_bound_program

    scalar_path = REPO_ROOT / "tests" / "e2e_single" / "branch_rebuild_scalar.f90"
    ctx, result, _parse_result = _run_bound_pipeline(scalar_path)
    assert result.ok
    program = ctx.bound_program
    assert program is not None

    foreign_origin = OriginID(
        FileID(("foreign",)), SourceSpan(999, 1, 999, 2), ExpansionID(None, (), 0))
    foreign_node = NodeID(foreign_origin, ("foreign",))
    foreign_scope = ScopeID(FileID(("foreign",)), None, ScopeKind.PROGRAM, foreign_node)
    unknown_entity = EntityID(EntityKind.DATA, foreign_scope, foreign_node, 0)
    unknown_ref = ReferenceID(foreign_scope, foreign_node, ("missing",))
    unknown_plan = PlanID(unknown_entity, PlanFamily.NAME)
    unknown_storage = StorageID(foreign_scope, StorageKind.LOCAL, foreign_node)

    with pytest.raises(MissingBoundRecord):
        program.entity(unknown_entity)
    with pytest.raises(MissingBoundRecord):
        program.reference(unknown_ref)
    with pytest.raises(MissingBoundRecord):
        program.operation(unknown_plan)
    with pytest.raises(MissingBoundRecord):
        program.storage_plan(unknown_storage)
    with pytest.raises(MissingBoundRecord):
        program.names_for(unknown_entity)

    target_index = next(
        idx for idx, node in enumerate(program.nodes)
        if isinstance(node.records, tuple)
    )
    bad_ref_node = dataclasses.replace(program.nodes[target_index], records=(unknown_ref,))
    bad_ref_nodes = (
        *program.nodes[:target_index], bad_ref_node, *program.nodes[target_index + 1:])
    with pytest.raises(MissingBoundRecord):
        validate_bound_program(dataclasses.replace(program, nodes=bad_ref_nodes))

    bad_plan_node = dataclasses.replace(program.nodes[target_index], records=(unknown_plan,))
    bad_plan_nodes = (
        *program.nodes[:target_index], bad_plan_node, *program.nodes[target_index + 1:])
    with pytest.raises(MissingBoundRecord):
        validate_bound_program(dataclasses.replace(program, nodes=bad_plan_nodes))

    wrong_compilation = CompilationID("foreign", (), (), "foreign")
    with pytest.raises(MissingBoundRecord):
        validate_bound_program(program, expected_compilation_id=wrong_compilation)


def test_mutating_builder_input_containers_does_not_affect_sealed_bound_program() -> None:
    scalar_path = REPO_ROOT / "tests" / "e2e_single" / "branch_rebuild_scalar.f90"
    ctx, result, parse_result = _run_bound_pipeline(scalar_path)
    assert result.ok
    program = ctx.bound_program
    assert program is not None

    snapshot = repr(program)
    assert isinstance(program.entities, tuple)
    assert isinstance(program.nodes, tuple)
    assert isinstance(program.references, tuple)
    assert isinstance(program.operations, tuple)
    assert isinstance(program.storage, tuple)
    assert isinstance(program.names, tuple)

    parse_result["files"].clear()
    ctx._cpp_units.clear()

    assert repr(program) == snapshot


def test_out_of_scope_array_declaration_reports_family_tagged_unsupported(tmp_path: Path) -> None:
    from src.hir.semantic_builder import UnsupportedConstructError

    err = UnsupportedConstructError("R3", "array declarations are not supported in M2")
    assert err.family == "R3"

    src = tmp_path / "array_unsupported.f90"
    src.write_text(
        "program arr_unsup\n"
        "  implicit none\n"
        "  integer :: a(4)\n"
        "end program arr_unsup\n",
        encoding="utf-8",
    )
    ctx, result, _ = _run_bound_pipeline(src, fail_fast=False)
    assert not result.ok
    errors = result.diagnostics.errors()
    assert errors
    assert any("[R3]" in d.message for d in errors)
    assert not ctx._emitted


def test_reference_not_covered_by_conditional_declaration_guard_is_rejected(tmp_path: Path) -> None:
    from src.hir.semantic_builder import UnboundReferenceError

    assert issubclass(UnboundReferenceError, Exception)

    src = tmp_path / "uncovered_ref.F90"
    src.write_text(
        "program uncovered\n"
        "  implicit none\n"
        "#ifdef HAVE_X\n"
        "  integer(4) :: x\n"
        "#endif\n"
        "  x = 1\n"
        "end program uncovered\n",
        encoding="utf-8",
    )
    ctx, result, _ = _run_bound_pipeline(src, fail_fast=False)
    assert not result.ok
    errors = result.diagnostics.errors()
    assert errors
    assert any(
        "guard" in d.message.lower()
        or "cover" in d.message.lower()
        or "unbound" in d.message.lower()
        for d in errors
    )
    assert not ctx._emitted


def test_mutually_exclusive_declarations_bind_per_arm_and_overlapping_incompatible_declarations_fail(
    tmp_path: Path,
) -> None:
    exclusive_src = tmp_path / "exclusive_decls.F90"
    exclusive_src.write_text(
        "program excl\n"
        "  implicit none\n"
        "#ifdef USE_WIDE\n"
        "  integer, parameter :: k = 8\n"
        "  real(8) :: x\n"
        "#else\n"
        "  integer, parameter :: k = 4\n"
        "  real(4) :: x\n"
        "#endif\n"
        "  x = 1.0\n"
        "  print *, k, x\n"
        "end program excl\n",
        encoding="utf-8",
    )
    ctx, result, _ = _run_bound_pipeline(exclusive_src, fail_fast=False)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    assert ctx.bound_program is not None
    cpp_text = ctx._emitted[str(exclusive_src)]["cpp"]
    assert "#ifdef USE_WIDE" in cpp_text
    assert "#else" in cpp_text
    assert "#endif" in cpp_text

    overlap_src = tmp_path / "overlapping_decls.F90"
    overlap_src.write_text(
        "program overlap\n"
        "  implicit none\n"
        "#ifdef A\n"
        "  integer(4) :: x\n"
        "#endif\n"
        "#ifdef B\n"
        "  real(8) :: x\n"
        "#endif\n"
        "  x = 1\n"
        "end program overlap\n",
        encoding="utf-8",
    )
    overlap_ctx, overlap_result, _ = _run_bound_pipeline(overlap_src, fail_fast=False)
    assert not overlap_result.ok
    assert any("conflict" in d.message.lower() for d in overlap_result.diagnostics.errors())
    assert not overlap_ctx._emitted


def test_bound_program_guards_trace_through_lowering_and_emit_all_arms() -> None:
    arms_path = REPO_ROOT / "tests" / "e2e_single" / "branch_rebuild_scalar_arms.F90"
    ctx, result, _ = _run_bound_pipeline(arms_path, fail_fast=False)

    assert result.ok, [d.message for d in result.diagnostics.errors()]
    program = ctx.bound_program
    assert program is not None
    arena = GuardArena.from_snapshot(ctx.guard_domain)
    decl_guards = [
        case.guard
        for entity in program.entities
        for decl in entity.declarations
        for case in decl.type.cases
    ]
    assert len({g for g in decl_guards if g != arena.true()}) >= 2
    assert any(
        arena.disjoint(g1, g2) is Proof.YES
        for i, g1 in enumerate(decl_guards)
        for g2 in decl_guards[i + 1:]
        if g1 != g2
    )

    cpp_text = ctx._emitted[str(arms_path)]["cpp"]
    assert "#ifdef USE_WIDE_ARM" in cpp_text
    assert "#ifdef EXTRA_STEP" in cpp_text
    assert "#else" in cpp_text
    assert "#endif" in cpp_text
    assert "400" in cpp_text
    assert "100" in cpp_text
    assert "25" in cpp_text
    assert "5" in cpp_text
