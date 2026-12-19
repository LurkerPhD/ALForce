"""M2 gate tests enforcing BoundProgram sealing, guard soundness, and no legacy fallback."""

from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

from alforce.hir.guards import GuardArena, Proof
from alforce.hir.semantic_values import (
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
from alforce.passes.infrastructure import PassContext, PassResult
from tests.unit._helpers import parse_file_entry
REPO_ROOT = Path(__file__).resolve().parents[2]


def _run_bound_pipeline(
    source_path: Path,
    *,
    fail_fast: bool = False,
    int_width: int = 4,
    real_width: int = 4,
    extra_sources: tuple[Path, ...] | list[Path] = (),
) -> tuple[PassContext, PassResult, dict]:
    from alforce.passes.pipeline_def import create_full_pipeline

    files = []
    for path in (source_path, *extra_sources):
        parsed = parse_file_entry(
            {"id": path.stem, "path": str(path), "flags": {}},
            [str(path.parent)],
            "gfortran",
        )
        assert parsed["status"] == "ok", parsed.get("errors")
        files.append(parsed)
    parse_result = {"step": "parse", "files": files}
    ctx = PassContext.from_config({
        "int_width": int_width,
        "real_width": real_width,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })
    pipeline = create_full_pipeline()
    result = pipeline.run(ctx, parse_result, fail_fast=fail_fast)
    return ctx, result, parse_result

def test_default_pipeline_excludes_legacy_passes_and_keeps_ast_purge_at_8() -> None:
    from alforce.passes.pipeline_def import create_full_pipeline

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
    from alforce.hir.semantic_builder import CellKey, PhaseOrderViolation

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
    from alforce.hir.semantic_builder import BoundValidationError
    from alforce.passes.bound_validation import assert_no_legacy_post_seal_access

    lowering_files = [
        REPO_ROOT / "src" / "alforce" / "passes" / "bound_lowering.py",
        REPO_ROOT / "src" / "alforce" / "lowering" / "bound_unit.py",
        REPO_ROOT / "src" / "alforce" / "lowering" / "bound_stmt.py",
        REPO_ROOT / "src" / "alforce" / "lowering" / "bound_expr.py",
    ]
    for path in lowering_files:
        assert path.is_file(), f"missing post-seal lowering module {path}"
        assert_no_legacy_post_seal_access(path.read_text(encoding="utf-8"))

    for forbidden_snippet in (
        "def bad(ctx):\n    return ctx.global_symbols\n",
        "from alforce.symbol_table import ScopedSymbolTable\n",
        "from alforce.lowering.expr_hir import LowerContext\n",
        "def bad(ctx):\n    return ctx.hir_units\n",
    ):
        with pytest.raises(BoundValidationError):
            assert_no_legacy_post_seal_access(forbidden_snippet)


def test_bound_validation_scans_any_new_bound_lowering_module(tmp_path: Path) -> None:
    from alforce.hir.semantic_builder import BoundValidationError
    from alforce.passes.bound_validation import (
        assert_no_legacy_post_seal_access,
        iter_post_seal_consumer_paths,
    )

    passes_dir = tmp_path / "passes"
    lowering_dir = tmp_path / "lowering"
    passes_dir.mkdir()
    lowering_dir.mkdir()
    (passes_dir / "bound_lowering.py").write_text("# clean\n", encoding="utf-8")
    (lowering_dir / "bound_unit.py").write_text("# clean\n", encoding="utf-8")
    added = lowering_dir / "bound_array.py"
    added.write_text("from alforce.lowering.decl_hir import lower_decl\n", encoding="utf-8")

    discovered = iter_post_seal_consumer_paths(tmp_path)
    assert added in discovered
    with pytest.raises(BoundValidationError):
        for rel in discovered:
            assert_no_legacy_post_seal_access(rel.read_text(encoding="utf-8"))


def test_missing_reference_or_plan_id_and_foreign_compilation_id_raise_missing_bound_record() -> None:
    from alforce.hir.bound_program import MissingBoundRecord
    from alforce.passes.bound_validation import validate_bound_program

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
    from alforce.hir.semantic_builder import UnsupportedConstructError

    err = UnsupportedConstructError("R3", "array declarations are not supported in M2")
    assert err.family == "R3"

    src = tmp_path / "array_unsupported.f90"
    src.write_text(
        "program arr_unsup\n"
        "  implicit none\n"
        "  integer :: a(1, 1, 1, 1, 1, 1, 1, 1)\n"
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
    from alforce.hir.semantic_builder import UnboundReferenceError
    from alforce.hir.semantic_values import ConfigDomainStatus

    assert issubclass(UnboundReferenceError, Exception)

    sparse_src = tmp_path / "sparse_ref.F90"
    sparse_src.write_text(
        "program uncovered\n"
        "  implicit none\n"
        "#ifdef HAVE_X\n"
        "  integer(4) :: x\n"
        "#endif\n"
        "  x = 1\n"
        "end program uncovered\n",
        encoding="utf-8",
    )
    ctx_s, result_s, _ = _run_bound_pipeline(sparse_src, fail_fast=False)
    assert result_s.ok
    assert ctx_s.bound_program is not None
    assert any(
        rec.status is ConfigDomainStatus.SOURCE_INVALID
        for rec in ctx_s.bound_program.invalid_subdomains
    )

    src = tmp_path / "uncovered_ref.F90"
    src.write_text(
        "program uncovered\n"
        "  implicit none\n"
        "#ifdef HAVE_X\n"
        "  integer(4) :: x\n"
        "#endif\n"
        "  y = 1\n"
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


def test_control_constructs_semantic_rejections_and_implicit_do_var(tmp_path: Path) -> None:
    bad_if = tmp_path / "bad_if_cond.f90"
    bad_if.write_text(
        "program bad_if\n"
        "  implicit none\n"
        "  integer :: x\n"
        "  x = 1\n"
        "  if (x) then\n"
        "    x = 2\n"
        "  end if\n"
        "end program bad_if\n",
        encoding="utf-8",
    )
    _ctx1, res1, _ = _run_bound_pipeline(bad_if, fail_fast=False)
    assert not res1.ok
    assert res1.diagnostics.errors()

    bad_do_param = tmp_path / "bad_do_param.f90"
    bad_do_param.write_text(
        "program bad_param_do\n"
        "  implicit none\n"
        "  integer, parameter :: k = 1\n"
        "  do k = 1, 3\n"
        "  end do\n"
        "end program bad_param_do\n",
        encoding="utf-8",
    )
    _ctx2, res2, _ = _run_bound_pipeline(bad_do_param, fail_fast=False)
    assert not res2.ok
    assert any("parameter" in d.message.lower() for d in res2.diagnostics.errors())

    undecl_do = tmp_path / "undecl_do.f90"
    undecl_do.write_text(
        "program undecl_do\n"
        "  implicit none\n"
        "  do i = 1, 3\n"
        "  end do\n"
        "end program undecl_do\n",
        encoding="utf-8",
    )
    _ctx3, res3, _ = _run_bound_pipeline(undecl_do, fail_fast=False)
    assert not res3.ok
    assert any("undeclared" in d.message.lower() or "i" in d.message.lower() for d in res3.diagnostics.errors())

    bad_while = tmp_path / "bad_while_cond.f90"
    bad_while.write_text(
        "program bad_while\n"
        "  implicit none\n"
        "  integer :: x\n"
        "  x = 1\n"
        "  do while (x)\n"
        "    x = 0\n"
        "  end do\n"
        "end program bad_while\n",
        encoding="utf-8",
    )
    _ctx4, res4, _ = _run_bound_pipeline(bad_while, fail_fast=False)
    assert not res4.ok
    assert res4.diagnostics.errors()


def test_character_complex_rejections(tmp_path: Path) -> None:
    bad_assign = tmp_path / "bad_char_assign.f90"
    bad_assign.write_text(
        "program bad_ca\n"
        "  implicit none\n"
        "  integer :: n\n"
        "  n = 'abc'\n"
        "end program bad_ca\n",
        encoding="utf-8",
    )
    _c1, r1, _ = _run_bound_pipeline(bad_assign, fail_fast=False)
    assert not r1.ok
    assert r1.diagnostics.errors()

    bad_deferred = tmp_path / "bad_deferred_char.f90"
    bad_deferred.write_text(
        "program bad_dc\n"
        "  implicit none\n"
        "  character(len=:) :: s\n"
        "end program bad_dc\n",
        encoding="utf-8",
    )
    _c2, r2, _ = _run_bound_pipeline(bad_deferred, fail_fast=False)
    assert not r2.ok
    assert r2.diagnostics.errors()


def test_m5c_semantic_rejections(tmp_path: Path) -> None:
    unbound_param = tmp_path / "unbound_param.f90"
    unbound_param.write_text(
        "program p_unbound\n"
        "  implicit none\n"
        "  parameter (m = 4)\n"
        "end program p_unbound\n",
        encoding="utf-8",
    )
    _c1, r1, _ = _run_bound_pipeline(unbound_param, fail_fast=False)
    assert not r1.ok
    assert any("E_UNBOUND" in d.code for d in r1.diagnostics.errors())

    overlap_param = tmp_path / "overlap_param.f90"
    overlap_param.write_text(
        "program p_overlap\n"
        "  integer :: n\n"
        "  parameter (n = 4)\n"
        "  parameter (n = 5)\n"
        "end program p_overlap\n",
        encoding="utf-8",
    )
    _c2, r2, _ = _run_bound_pipeline(overlap_param, fail_fast=False)
    assert not r2.ok
    assert any("E_CONFLICT" in d.code for d in r2.diagnostics.errors())

    write_param = tmp_path / "write_param.f90"
    write_param.write_text(
        "program p_write\n"
        "  character(len=4) :: msg\n"
        "  parameter (msg = 'abcd')\n"
        "  msg(1:2) = 'xy'\n"
        "end program p_write\n",
        encoding="utf-8",
    )
    _c3, r3, _ = _run_bound_pipeline(write_param, fail_fast=False)
    assert not r3.ok
    assert any("E_CONFLICT" in d.code for d in r3.diagnostics.errors())

    bad_bound = tmp_path / "bad_bound.f90"
    bad_bound.write_text(
        "program p_bound\n"
        "  character(len=4) :: s\n"
        "  character(len=2) :: t\n"
        "  s = 'abcd'\n"
        "  t = s(.true.:3)\n"
        "end program p_bound\n",
        encoding="utf-8",
    )
    _c4, r4, _ = _run_bound_pipeline(bad_bound, fail_fast=False)
    assert not r4.ok
    assert any("E_TYPE" in d.code for d in r4.diagnostics.errors())

    scalar_substr = tmp_path / "scalar_substr.f90"
    scalar_substr.write_text(
        "program p_scalar_sub\n"
        "  integer :: n, m\n"
        "  n = 1\n"
        "  m = n(1:2)\n"
        "end program p_scalar_sub\n",
        encoding="utf-8",
    )
    _c5, r5, _ = _run_bound_pipeline(scalar_substr, fail_fast=False)
    assert not r5.ok
    assert any(
        ("E_TYPE" in d.code) or ("[R3]" in d.message)
        for d in r5.diagnostics.errors()
    )


def test_repeated_macro_divergent_parameter_and_converged_stop_parse(tmp_path: Path) -> None:
    src = tmp_path / "repeated_macro_param_stop.F90"
    src.write_text(
        "program repeated_macro_param_stop\n"
        "  implicit none\n"
        "  integer :: n, m\n"
        "#ifdef USE_ALT\n"
        "  parameter (n = 5, m = n + 2)\n"
        "#else\n"
        "  parameter (n = 4, m = n + 2)\n"
        "#endif\n"
        "  character(len=8) :: s\n"
        "#ifdef USE_ALT\n"
        "  if (n /= 5 .or. m /= 7) stop 1\n"
        "#else\n"
        "  if (n /= 4 .or. m /= 6) stop 1\n"
        "#endif\n"
        "  s = 'abcdefgh'\n"
        "  if (len_trim(s) /= 8) stop 'len'\n"
        "#ifdef USE_ALT\n"
        "  if (s(1:2) /= 'ab') stop 2\n"
        "#else\n"
        "  if (s(1:2) /= 'ab') stop 2\n"
        "#endif\n"
        "  print *, n, m, s\n"
        "end program repeated_macro_param_stop\n",
        encoding="utf-8",
    )
    ctx, result, _ = _run_bound_pipeline(src, fail_fast=False)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    assert ctx.bound_program is not None
    cpp_text = ctx._emitted[str(src)]["cpp"]
    assert "#ifdef USE_ALT" in cpp_text


def test_m5d_array_semantic_rejections(tmp_path: Path) -> None:
    cases: list[tuple[str, str, tuple[str, ...]]] = [
        (
            "bad_subscript_type.f90",
            "program bad_sub\n"
            "  integer :: a(3)\n"
            "  a = 1\n"
            "  print *, a(.true.)\n"
            "end program bad_sub\n",
            ("E_TYPE",),
        ),
        (
            "rank_mismatch.f90",
            "program rank_mm\n"
            "  integer :: a1d(4), b2d(2, 2)\n"
            "  b2d = 1\n"
            "  a1d = b2d\n"
            "end program rank_mm\n",
            ("E_TYPE",),
        ),
        (
            "wrong_subscript_count.f90",
            "program wrong_sc\n"
            "  integer :: a1d(4)\n"
            "  a1d = 0\n"
            "  a1d(1, 2) = 3\n"
            "end program wrong_sc\n",
            ("E_TYPE",),
        ),
        (
            "write_param_array.f90",
            "program wr_pa\n"
            "  integer, parameter :: p(2) = [1, 2]\n"
            "  p(1) = 3\n"
            "end program wr_pa\n",
            ("E_CONFLICT",),
        ),
        (
            "dup_dimension.f90",
            "program dup_dim\n"
            "  integer :: a(3)\n"
            "  dimension :: a(3)\n"
            "end program dup_dim\n",
            ("E_CONFLICT",),
        ),
        (
            "unbound_dimension.f90",
            "program unb_dim\n"
            "  implicit none\n"
            "  dimension :: u(3)\n"
            "end program unb_dim\n",
            ("E_UNBOUND",),
        ),
        (
            "deferred_shape.f90",
            "program def_sh\n"
            "  integer :: a(:)\n"
            "end program def_sh\n",
            ("[R3]",),
        ),
        (
            "assumed_size.f90",
            "program asm_sz\n"
            "  integer :: a(*)\n"
            "end program asm_sz\n",
            ("[R3]",),
        ),
        (
            "nonconst_bound.f90",
            "program nc_bd\n"
            "  integer :: n\n"
            "  integer :: a(n)\n"
            "end program nc_bd\n",
            ("[R3]",),
        ),
    ]
    for fname, body, expected_tokens in cases:
        fp = tmp_path / fname
        fp.write_text(body, encoding="utf-8")
        _ctx, res, _ = _run_bound_pipeline(fp, fail_fast=False)
        assert not res.ok, f"expected failure for {fname}"
        msgs = [f"{d.code}:{d.message}" for d in res.diagnostics.errors()]
        assert any(
            any(tok in m for tok in expected_tokens)
            for m in msgs
        ), f"{fname} expected one of {expected_tokens}, got {msgs}"


def test_m6a_procedure_definitions_publish_procedure_plans_and_headers() -> None:
    from alforce.hir.semantic_plans import (
        HiddenSlotKind,
        LinkageKind,
        NameKind,
        NoResult,
        PassingKind,
        PresenceRule,
        ProcedurePlan,
        ResultKind,
        ResultProtocol,
        Visibility,
    )
    from alforce.hir.semantic_values import IntentMode

    src = REPO_ROOT / "tests" / "e2e_single" / "gap_branch_rebuild_proc_def.F90"
    ctx, result, _ = _run_bound_pipeline(src, fail_fast=False)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    program = ctx.bound_program
    assert program is not None

    proc_plans = {
        plan.fixed_abi_name: plan
        for _pid, plan in program.operations
        if isinstance(plan, ProcedurePlan)
    }
    expected_abis = {
        "sub_all_",
        "sub_ash2_",
        "sub_imp_",
        "sub_pure_",
        "sub_char_arr_",
        "fn_prefix_",
        "fn_body_",
        "fn_imp_",
        "fn_dp_",
        "fn_dc_",
        "cfn_fixed_",
        "cfn_star_",
        "afn_vec_",
        "afn_lb_",
        "fn_rec_",
    }
    assert expected_abis <= set(proc_plans)

    sub_all = proc_plans["sub_all_"]
    assert sub_all.linkage is LinkageKind.FORTRAN_ABI
    assert any(isinstance(c.value, NoResult) for c in sub_all.result.cases)
    slots_by_pos = {
        c.value.source_position: c.value
        for fs in sub_all.formal_slots
        for c in fs.cases
    }
    assert slots_by_pos[0].intent is IntentMode.IN
    assert slots_by_pos[1].value_mode is True
    assert slots_by_pos[1].representation is PassingKind.BY_VALUE
    assert slots_by_pos[2].optional is True
    assert slots_by_pos[2].intent is IntentMode.INOUT
    assert slots_by_pos[2].presence_rule is PresenceRule.OPTIONAL_PRESENCE
    assert slots_by_pos[3].intent is IntentMode.OUT
    assert slots_by_pos[4].optional is True
    assert slots_by_pos[10].representation is PassingKind.DESCRIPTOR
    assert any(
        c.value.kind is HiddenSlotKind.CHARACTER_LENGTH
        for hs in sub_all.hidden_slots
        for c in hs.cases
    )

    fn_prefix = proc_plans["fn_prefix_"]
    assert any(
        isinstance(c.value, ResultProtocol) and c.value.kind is ResultKind.VALUE
        for c in fn_prefix.result.cases
    )
    for cname in ("cfn_fixed_", "cfn_star_"):
        assert any(
            isinstance(c.value, ResultProtocol) and c.value.kind is ResultKind.CHARACTER_BUFFER
            for c in proc_plans[cname].result.cases
        )
    afn_vec = proc_plans["afn_vec_"]
    assert any(
        isinstance(c.value, ResultProtocol) and c.value.kind is ResultKind.ARRAY_BUFFER
        for c in afn_vec.result.cases
    )

    for plan in proc_plans.values():
        nplans = program.names_for(plan.procedure)
        assert nplans
        assert nplans[0].name_kind is NameKind.FIXED_ABI
        assert nplans[0].emitted_name == plan.fixed_abi_name
        assert all(vc.value is Visibility.EXPORTED for vc in nplans[0].visibility.cases)
        ep = program.export_plan(
            next(
                pid
                for pid, exp in program.exports
                if exp.owner == plan.owner
            )
        )
        assert plan.plan_id in ep.prototypes
        assert plan.plan_id in ep.definitions

    emitted_h = ctx._emitted[str(src)]["h"]
    assert 'extern "C"' in emitted_h
    assert "F2C_ABI_PROC(sub_all)(" in emitted_h
    assert "F2C_ABI_PROC(fn_prefix)(" in emitted_h


def test_m6a_procedure_semantic_rejections(tmp_path: Path) -> None:
    cases: list[tuple[str, str, tuple[str, ...]]] = [
        (
            "intent_local.f90",
            "program p\n  integer, intent(in) :: x\nend program p\n",
            ("E_CONFLICT",),
        ),
        (
            "write_intent_in.f90",
            "subroutine s(x)\n  integer, intent(in) :: x\n  x = 1\nend subroutine s\n",
            ("E_CONFLICT",),
        ),
        (
            "optional_local.f90",
            "program p\n  integer, optional :: x\nend program p\n",
            ("E_CONFLICT",),
        ),
        (
            "value_local.f90",
            "program p\n  integer, value :: x\nend program p\n",
            ("E_CONFLICT",),
        ),
        (
            "value_intent_out.f90",
            "subroutine s(x)\n  integer, value, intent(out) :: x\nend subroutine s\n",
            ("E_CONFLICT",),
        ),
        (
            "value_assumed_size.f90",
            "subroutine s(a)\n  integer, value :: a(*)\nend subroutine s\n",
            ("E_CONFLICT",),
        ),
        (
            "present_non_opt.f90",
            "subroutine s(x)\n  integer :: x\n  logical :: ok\n  ok = present(x)\nend subroutine s\n",
            ("E_TYPE", "E_CONFLICT"),
        ),
        (
            "result_same_name.f90",
            "function f(x) result(f)\n  integer :: x, f\n  f = x\nend function f\n",
            ("E_CONFLICT",),
        ),
        (
            "result_shadow_decl.f90",
            "function f(x) result(r)\n  integer :: x, r, f\n  r = x\nend function f\n",
            ("E_CONFLICT",),
        ),
        (
            "dup_prefix_body_ret.f90",
            "integer function f(x)\n  integer :: x, f\n  f = x\nend function f\n",
            ("E_CONFLICT",),
        ),
        (
            "unbound_dummy.f90",
            "subroutine s(x)\n  implicit none\nend subroutine s\n",
            ("E_UNBOUND",),
        ),
        (
            "unbound_result.f90",
            "function f(x)\n  implicit none\n  integer :: x\n  f = x\nend function f\n",
            ("E_UNBOUND",),
        ),
    ]
    for fname, body, expected_tokens in cases:
        fp = tmp_path / fname
        fp.write_text(body, encoding="utf-8")
        _ctx, res, _ = _run_bound_pipeline(fp, fail_fast=False)
        assert not res.ok, f"expected failure for {fname}"
        msgs = [f"{d.code}:{d.message}" for d in res.diagnostics.errors()]
        assert any(
            any(tok in m for tok in expected_tokens)
            for m in msgs
        ), f"{fname} expected one of {expected_tokens}, got {msgs}"


def test_m6b_call_semantic_rejections(tmp_path: Path) -> None:
    cases: list[tuple[str, str, tuple[str, ...]]] = [
        (
            "alt_ret_in_function.f90",
            "integer function f(x)\n  integer :: x\n  f = x\n  return 1\nend function f\n",
            ("E_CONFLICT",),
        ),
        (
            "alt_ret_in_sub_without_star.f90",
            "subroutine s()\n  return 1\nend subroutine s\n",
            ("E_CONFLICT",),
        ),
        (
            "alt_ret_in_program.f90",
            "program p\n  return 1\nend program p\n",
            ("E_CONFLICT",),
        ),
        (
            "alt_ret_non_int_var.f90",
            "subroutine s(*)\n  real :: r\n  r = 1.0\n  return r\nend subroutine s\n",
            ("E_TYPE",),
        ),
        (
            "unknown_keyword.f90",
            "subroutine s(a)\n  integer :: a\nend subroutine s\n"
            "program p\n  call s(bad=1)\nend program p\n",
            ("E_CONFLICT",),
        ),
        (
            "dup_keyword.f90",
            "subroutine s(a, b)\n  integer :: a, b\nend subroutine s\n"
            "program p\n  call s(a=1, a=2)\nend program p\n",
            ("E_CONFLICT",),
        ),
        (
            "pos_after_keyword.f90",
            "subroutine s(a, b)\n  integer :: a, b\nend subroutine s\n"
            "program p\n  call s(a=1, 2)\nend program p\n",
            ("E_CONFLICT",),
        ),
        (
            "missing_required.f90",
            "subroutine s(a, b)\n  integer :: a, b\nend subroutine s\n"
            "program p\n  call s(1)\nend program p\n",
            ("E_CONFLICT",),
        ),
        (
            "extra_actual.f90",
            "subroutine s(a)\n  integer :: a\nend subroutine s\n"
            "program p\n  call s(1, 2)\nend program p\n",
            ("E_CONFLICT",),
        ),
        (
            "param_to_intent_out.f90",
            "subroutine s(a)\n  integer, intent(out) :: a\n  a = 1\nend subroutine s\n"
            "program p\n  integer, parameter :: c = 5\n  call s(c)\nend program p\n",
            ("E_CONFLICT",),
        ),
        (
            "literal_to_intent_inout.f90",
            "subroutine s(a)\n  integer, intent(inout) :: a\n  a = a + 1\nend subroutine s\n"
            "program p\n  call s(5)\nend program p\n",
            ("E_CONFLICT",),
        ),
        (
            "unbound_external_fn_implicit_none.f90",
            "program p\n  implicit none\n  integer :: x\n  x = extfn(1)\nend program p\n",
            ("E_UNBOUND",),
        ),
        (
            "stmt_func_dup_dummy.f90",
            "program p\n  sf(a, a) = a + 1\nend program p\n",
            ("E_CONFLICT",),
        ),
        (
            "stmt_func_array_dummy.f90",
            "program p\n  integer :: a(3)\n  sf(a) = 1\nend program p\n",
            ("E_CONFLICT",),
        ),
        (
            "stmt_func_as_actual.f90",
            "subroutine s(f)\n  external :: f\nend subroutine s\n"
            "program p\n  sf(x) = x + 1.0\n  call s(sf)\nend program p\n",
            ("E_CONFLICT",),
        ),
    ]
    for fname, body, expected_tokens in cases:
        fp = tmp_path / fname
        fp.write_text(body, encoding="utf-8")
        _ctx, res, _ = _run_bound_pipeline(fp, fail_fast=False)
        assert not res.ok, f"expected failure for {fname}"
        msgs = [f"{d.code}:{d.message}" for d in res.diagnostics.errors()]
        assert any(
            any(tok in m for tok in expected_tokens)
            for m in msgs
        ), f"{fname} expected one of {expected_tokens}, got {msgs}"


def test_m6b_call_plan_no_cartesian_product(tmp_path: Path) -> None:
    from alforce.hir.semantic_plans import CallPlan

    src = tmp_path / "linear_slots.F90"
    decls: list[str] = []
    args: list[str] = []
    for k in range(1, 9):
        decls.append(f"  integer :: x{k}(4)")
        args.extend([
            f"#ifdef M{k}",
            f"  x{k}(1:4:2), &",
            "#else",
            f"  x{k}, &",
            "#endif",
        ])
    src.write_text(
        "program p\n"
        "  implicit none\n"
        "  integer :: tail\n"
        + "\n".join(decls) + "\n"
        "  tail = 0\n"
        "  call target( &\n"
        + "\n".join(args) + "\n"
        "  tail)\n"
        "end program p\n",
        encoding="utf-8",
    )
    ctx, res, _ = _run_bound_pipeline(src, fail_fast=False)
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    bp = ctx.bound_program
    call_plans = [p for _, p in bp.operations if isinstance(p, CallPlan)]
    assert len(call_plans) == 1
    cp = call_plans[0]
    assert len(cp.variant.cases) == 1
    assert sum(len(slot.cases) for slot in cp.argument_slots) == 17
    cpp_text = ctx._emitted[str(src)]["cpp"]
    assert len(cpp_text.splitlines()) < 150


def test_m6b_bound_validation_rejects_legacy_call_passes() -> None:
    from alforce.passes.bound_validation import _FORBIDDEN_LEGACY_MODULE_PREFIXES

    for mod in (
        "alforce.passes.callee_signature_pass",
        "alforce.passes.call_abi_classifier",
        "alforce.passes.call_arg_count",
        "alforce.passes.forward_decls",
        "alforce.passes.stmt_func_detect",
    ):
        assert mod in _FORBIDDEN_LEGACY_MODULE_PREFIXES


def test_m5e_parser_gaps_p1_to_p4(tmp_path: Path) -> None:
    """Verify M5.e parser/SourceProgram gaps P1-P4: unguarded #ifdef fallthrough
    inside unit body, USE, INTRINSIC :: iso_fortran_env, PUBLIC/PRIVATE statements,
    and named BLOCK + IMPORT forms.
    """
    src = tmp_path / "m5e_p1_p4.F90"
    src.write_text(
        """\
module m_p14
  use, intrinsic :: iso_fortran_env, only: int32
  implicit none
  private
  public :: add_k
  integer(int32), public :: val = 7
contains
  subroutine add_k(res)
    integer(int32), intent(out) :: res
    integer :: x
    x = 10
#ifdef ADD_FIVE
    x = x + 5
#endif
    b1: block
      integer :: loc
      loc = x + val
      if (loc > 0) then
        res = loc
        exit b1
      end if
      res = -1
    end block b1
  end subroutine add_k
end module m_p14

program p_p14
  use m_p14
  implicit none
  integer :: r
  call add_k(r)
  print *, r
end program p_p14
""",
        encoding="utf-8",
    )
    ctx, res, _ = _run_bound_pipeline(src, fail_fast=False)
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    cpp_text = ctx._emitted[str(src)]["cpp"]
    assert "#ifdef ADD_FIVE" in cpp_text
    assert "f2c_exit_b1" in cpp_text


def test_m5e_use_diamond_vs_ambiguous_and_guarded_visibility(tmp_path: Path) -> None:
    """Verify diamond USE of the same entity succeeds, unreferenced ambiguous USE
    succeeds, referenced ambiguous USE emits E_USE_AMBIGUOUS, and guarded
    PUBLIC/PRIVATE re-exports resolve per branch guard.
    """
    diamond_src = tmp_path / "diamond.F90"
    diamond_src.write_text(
        """\
module m_base
  integer, parameter :: c = 42
end module m_base

module m_left
  use m_base
  public :: c
end module m_left

module m_right
  use m_base
  public :: c
end module m_right

program p_diamond
  use m_left
  use m_right
  print *, c
end program p_diamond
""",
        encoding="utf-8",
    )
    _ctx_d, res_d, _ = _run_bound_pipeline(diamond_src, fail_fast=False)
    assert res_d.ok, [d.message for d in res_d.diagnostics.errors()]

    ambig_unref = tmp_path / "ambig_unref.F90"
    ambig_unref.write_text(
        """\
module m1
  integer :: x = 1
end module m1
module m2
  integer :: x = 2
end module m2
program p_unref
  use m1
  use m2
  integer :: y
  y = 5
  print *, y
end program p_unref
""",
        encoding="utf-8",
    )
    _ctx_u, res_u, _ = _run_bound_pipeline(ambig_unref, fail_fast=False)
    assert res_u.ok, [d.message for d in res_u.diagnostics.errors()]

    ambig_ref = tmp_path / "ambig_ref.F90"
    ambig_ref.write_text(
        """\
module m1
  integer :: x = 1
end module m1
module m2
  integer :: x = 2
end module m2
program p_ref
  use m1
  use m2
  print *, x
end program p_ref
""",
        encoding="utf-8",
    )
    _ctx_r, res_r, _ = _run_bound_pipeline(ambig_ref, fail_fast=False)
    assert not res_r.ok
    assert any(d.code == "E_USE_AMBIGUOUS" for d in res_r.diagnostics.errors())


def test_m5e_same_named_program_isolation_across_sibling_files(tmp_path: Path) -> None:
    """Verify two sibling files each defining `program p` do not collide in
    ScopeCollectPass / BoundProgram (Appendix A #1 scoping property; #1 itself
    still awaits M7.b ALLOCATABLE/ALLOCATE).
    """
    f1 = tmp_path / "prog_a.f90"
    f2 = tmp_path / "prog_b.f90"
    f1.write_text("program p\n  integer :: x\n  x = 11\n  print *, x\nend program p\n", encoding="utf-8")
    f2.write_text("program p\n  integer :: x\n  x = 22\n  print *, x\nend program p\n", encoding="utf-8")
    ctx, res, _ = _run_bound_pipeline(f1, fail_fast=False, extra_sources=[f2])
    assert res.ok, [d.message for d in res.diagnostics.errors()]


def test_m5e_m7_wave1_spec_expr_derived_array_ctor_and_internal_array_result(tmp_path: Path) -> None:
    """Verify spec-expr SourceField.items, derived ArrayConstructor, and internal ARRAY_BUFFER calls."""
    src = tmp_path / "wave1_gate.f90"
    src.write_text(
        """\
program main
  implicit none
  type :: box_t
    integer :: v
  end type box_t
  type(box_t) :: arr(2)
  integer :: out_arr(2)
  arr = [box_t(10), box_t(20)]
  out_arr = make_pair(arr(1)%v, arr(2)%v)
  print *, out_arr(1), out_arr(2), trim(dup_str('ab'))
contains
  function make_pair(a, b) result(r)
    integer, intent(in) :: a, b
    integer :: r(2)
    r(1) = a + 1
    r(2) = b + 2
  end function make_pair
  function dup_str(s) result(res)
    character(len=*), intent(in) :: s
    character(len=len(s)) :: res
    res = s
  end function dup_str
end program main
""",
        encoding="utf-8",
    )
    ctx, res, _ = _run_bound_pipeline(src)
    assert res.ok, res.diagnostics.errors()
    cpp = ctx._emitted[str(src)]["cpp"]
    assert "make_pair" in cpp
    assert "dup_str" in cpp


def test_m5e_m7_wave2_intrinsic_subs_char_star_func_and_poly_intrinsics(tmp_path: Path) -> None:
    """Verify intrinsic subroutines, CHARACTER*(*) header return length, and derived-arg intrinsics."""
    src = tmp_path / "wave2_gate.f90"
    src.write_text(
        """\
character*(*) function maknam()
  maknam = 'MAKNAM'
end function maknam

program main
  implicit none
  type :: box_t
    integer :: v
  end type box_t
  character*8 :: maknam, s
  type(box_t) :: arr(2)
  type(box_t), allocatable :: packed(:)
  real :: r, t
  arr = [box_t(1), box_t(2)]
  call random_number(r)
  call cpu_time(t)
  s = maknam()
  packed = pack(arr, [ .true., .false. ])
  print *, size(arr), size(packed), s
end program main
""",
        encoding="utf-8",
    )
    ctx, res, _ = _run_bound_pipeline(src)
    assert res.ok, res.diagnostics.errors()
    cpp = ctx._emitted[str(src)]["cpp"]
    assert "f2c::random_number" in cpp
    assert "f2c::cpu_time" in cpp
    assert "f2c::fstring<8>" in cpp
    assert "_f2c_len__ret_maknam_" in cpp


def test_wave4a_external_unconverted_module_resolution(tmp_path: Path) -> None:
    """Verify Path A discovers and lowers externs/structs/procs for unconverted USEd modules."""
    ext_mod = tmp_path / "ext_mod.f90"
    ext_mod.write_text(
        """\
module ext_mod
  implicit none
  integer, parameter :: k_ext = 7
  integer :: counter = 0
  type :: ext_box
    integer :: v
  end type ext_box
contains
  subroutine bump(x)
    integer, intent(inout) :: x
    x = x + k_ext
  end subroutine bump
end module ext_mod
""",
        encoding="utf-8",
    )
    caller = tmp_path / "caller.f90"
    caller.write_text(
        """\
subroutine run_caller()
  use ext_mod, only: k_ext, counter, ext_box, bump
  implicit none
  type(ext_box) :: b
  b%v = k_ext
  call bump(b%v)
  counter = b%v
end subroutine run_caller
""",
        encoding="utf-8",
    )
    ctx, res, _ = _run_bound_pipeline(caller)
    assert res.ok, res.diagnostics.errors()
    assert str(ext_mod) not in ctx._emitted
    cpp = ctx._emitted[str(caller)]["cpp"]
    hdr = ctx._emitted[str(caller)]["h"]
    assert '#include "ext_mod.h"' not in cpp
    assert '#include "ext_mod.h"' not in hdr
    assert "F2C_ABI_MODULE(ext_mod, counter)" in hdr
    assert "struct ext_box" in hdr
    assert "F2C_ABI_MODULE(ext_mod, bump)" in cpp


def test_wave4b_ext_mod_auto_bound_intrinsic_mods_and_implied_shape_param(tmp_path: Path) -> None:
    """Verify external module auto-array bounds, intrinsic module procs, and PARAMETER implied-shape."""
    bound_mod = tmp_path / "bound_mod.f90"
    bound_mod.write_text(
        """\
module bound_mod
  implicit none
  integer :: n = 4
end module bound_mod
""",
        encoding="utf-8",
    )
    sub = tmp_path / "sub_wave4b.f90"
    sub.write_text(
        """\
subroutine sub_wave4b(x)
  use bound_mod, only: n
  use ieee_arithmetic, only: ieee_is_nan, ieee_is_finite, ieee_support_inf
  use iso_c_binding, only: c_sizeof
  implicit none
  real, intent(in) :: x
  integer :: arr(n)
  integer, parameter :: a(2, 3) = 0
  integer, parameter :: p(11:*, 12:*) = a
  arr(1) = lbound(p, 1) + ubound(p, 2) + int(c_sizeof(x))
  if (ieee_support_inf(x) .and. ieee_is_finite(x) .and. .not. ieee_is_nan(x)) then
    print *, arr(1)
  end if
end subroutine sub_wave4b
""",
        encoding="utf-8",
    )
    ctx, res, _ = _run_bound_pipeline(sub)
    assert res.ok, res.diagnostics.errors()
    cpp = ctx._emitted[str(sub)]["cpp"]
    assert "f2c::ieee_is_nan" in cpp
    assert "f2c::ieee_is_finite" in cpp
    assert "f2c::ieee_support_inf" in cpp
    assert "f2c::c_sizeof" in cpp


def test_wave4c_iso_c_ptr_type_and_proc_ptr_component_call(tmp_path: Path) -> None:
    """Verify iso_c_binding c_ptr/c_funptr types and procedure-pointer component CALLs."""
    src = tmp_path / "wave4c_gate.f90"
    src.write_text(
        """\
module wave4c_mod
  implicit none
  type :: box_t
    procedure(sub_i), pointer, nopass :: ppc => null()
  end type box_t
contains
  subroutine sub_i(v)
    integer, intent(in) :: v
    print *, v
  end subroutine sub_i
end module wave4c_mod

program main
  use wave4c_mod
  use iso_c_binding, only: c_ptr, c_funptr, c_null_ptr, c_loc, c_associated
  implicit none
  type(c_ptr) :: p
  type(c_funptr) :: fp
  integer, target :: x
  type(box_t) :: b
  x = 7
  p = c_null_ptr
  p = c_loc(x)
  print *, c_associated(p)
  b%ppc => sub_i
  call b%ppc(x)
end program main
""",
        encoding="utf-8",
    )
    ctx, res, _ = _run_bound_pipeline(src)
    assert res.ok, res.diagnostics.errors()
    cpp = ctx._emitted[str(src)]["cpp"]
    assert "void*" in cpp
    assert "b.ppc" in cpp


@pytest.mark.parametrize(
    "fortran_src",
    [
        # Blank COMMON cannot be initialized by DATA (F2023 8.10.2.5)
        "      program p\n      common // x\n      data x /1.0/\n      end\n",
        # Contradictory EQUIVALENCE offsets
        "      program p\n      integer a(2), b(2)\n      equivalence (a(1), b(1)), (a(2), b(1))\n      end\n",
        # EQUIVALENCE extending COMMON before start
        "      program p\n      common /c/ a(2)\n      integer a, b(3)\n      equivalence (a(1), b(2))\n      end\n",
        # EQUIVALENCE associating two different COMMON blocks
        "      program p\n      common /c1/ a\n      common /c2/ b\n      equivalence (a, b)\n      end\n",
    ],
)
def test_m8b_storage_association_negative_rejections(tmp_path: Path, fortran_src: str) -> None:
    """Verify M8.b rejects invalid blank COMMON init and illegal EQUIVALENCE constraints pre-seal."""
    src = tmp_path / "m8b_neg.f"
    src.write_text(fortran_src, encoding="utf-8")
    _ctx, res, _ = _run_bound_pipeline(src, fail_fast=False)
    assert not res.ok


@pytest.mark.parametrize(
    "fortran_src",
    [
        # Non-INTEGER Cray pointer
        "      program p\n      real ptr\n      integer val\n      pointer (ptr, val)\n      end\n",
        # Cray pointee in COMMON
        "      program p\n      common /c/ val\n      integer val\n      pointer (ptr, val)\n      end\n",
        # Cray pointee with SAVE
        "      program p\n      integer val\n      save val\n      pointer (ptr, val)\n      end\n",
        # Cray pointee initialized by DATA
        "      program p\n      integer val\n      pointer (ptr, val)\n      data val /5/\n      end\n",
        # Duplicate Cray pointee
        "      program p\n      integer val\n      pointer (p1, val)\n      pointer (p2, val)\n      end\n",
    ],
)
def test_m8c_cray_pointer_negative_rejections(tmp_path: Path, fortran_src: str) -> None:
    """Verify M8.c rejects illegal Cray pointer/pointee declarations pre-seal."""
    src = tmp_path / "m8c_neg.f"
    src.write_text(fortran_src, encoding="utf-8")
    _ctx, res, _ = _run_bound_pipeline(src, fail_fast=False)
    assert not res.ok


def test_m8c_name_plan_deterministic_and_collision_safe(tmp_path: Path) -> None:
    """Verify NamePlan preserves fixed ABI names, escapes C++ keywords, and avoids collisions."""
    from alforce.hir.semantic_plans import NameKind

    src = tmp_path / "m8c_names.f90"
    src.write_text(
        """\
module my_mod
  implicit none
  integer :: class = 3
end module my_mod

subroutine ext_sub(int, return)
  use my_mod
  implicit none
  integer, intent(in) :: int
  integer, intent(out) :: return
  return = int + class
end subroutine ext_sub
""",
        encoding="utf-8",
    )
    ctx, res, _ = _run_bound_pipeline(src)
    assert res.ok, res.diagnostics.errors()
    program = ctx.bound_program
    assert program is not None
    fixed_names = {np.emitted_name for np in program.names if np.name_kind is NameKind.FIXED_ABI}
    assert "ext_sub_" in fixed_names
    alloc_names = [np.emitted_name for np in program.names if np.name_kind is NameKind.ALLOCATED]
    assert "int_" in alloc_names
    assert "return_" in alloc_names


def test_m9b_legacy_isolation() -> None:
    """Verify M9.b legacy passes are banned from post-seal consumers."""
    from alforce.passes.bound_validation import BoundValidationError, assert_no_legacy_post_seal_access

    for mod in (
        "alforce.passes.flow_analysis",
        "alforce.passes.char_to_hollerith",
        "alforce.passes.hollerith_resolve_pass",
    ):
        with pytest.raises(BoundValidationError):
            assert_no_legacy_post_seal_access(f"import {mod}\n")


def test_bound_validation_scans_emit_pass_and_cpp_ir_and_rejects_mutable_state(
    tmp_path: Path,
) -> None:
    """Verify hardened Phase 5 validation gates on post-seal consumers and BoundProgram."""
    from alforce.hir.bound_program import MissingBoundRecord
    from alforce.hir.semantic_builder import BoundValidationError
    from alforce.hir.semantic_plans import StatementFunctionPlan
    from alforce.hir.semantic_values import SourceSpan
    from alforce.passes.bound_validation import (
        iter_post_seal_consumer_paths,
        validate_bound_program,
    )

    passes_dir = tmp_path / "passes"
    cpp_ir_dir = tmp_path / "cpp_ir"
    passes_dir.mkdir()
    cpp_ir_dir.mkdir()
    emit_file = passes_dir / "emit_pass.py"
    emit_file.write_text("# clean\n", encoding="utf-8")
    transform_file = cpp_ir_dir / "transform.py"
    transform_file.write_text("# clean\n", encoding="utf-8")

    discovered = iter_post_seal_consumer_paths(tmp_path)
    assert emit_file in discovered
    assert transform_file in discovered

    real_discovered = iter_post_seal_consumer_paths(REPO_ROOT / "src" / "alforce")
    assert REPO_ROOT / "src" / "alforce" / "passes" / "emit_pass.py" in real_discovered
    assert REPO_ROOT / "src" / "alforce" / "cpp_ir" / "transform.py" in real_discovered
    assert REPO_ROOT / "src" / "alforce" / "lowering" / "_stmt_constructs.py" in real_discovered
    assert REPO_ROOT / "src" / "alforce" / "lowering" / "_call_slot.py" in real_discovered
    assert REPO_ROOT / "src" / "alforce" / "lowering" / "_expr_call.py" in real_discovered

    scalar_path = REPO_ROOT / "tests" / "e2e_single" / "branch_rebuild_scalar.f90"
    ctx, res, _ = _run_bound_pipeline(scalar_path)
    assert res.ok
    program = ctx.bound_program
    assert program is not None

    mut_invalid = dataclasses.replace(program, invalid_subdomains=["mut"])  # type: ignore[arg-type]
    with pytest.raises(BoundValidationError, match="mutable state"):
        validate_bound_program(mut_invalid)

    bad_nid = NodeID(
        OriginID(FileID(("foreign",)), SourceSpan(1, 1, 1, 2), ExpansionID(None, (), 0)),
        ("dangling",),
    )
    ent = program.entities[0]
    scope_id = ent.entity_id.scope
    dom = ent.declarations[0].role.domain
    sf_plan_id = PlanID(ent.entity_id, PlanFamily.PROCEDURE)
    bad_sf = StatementFunctionPlan(
        plan_id=sf_plan_id,
        entity=ent.entity_id,
        owner=scope_id,
        guard=dom,
        stmt_node_id=bad_nid,
        body_node_id=bad_nid,
        dummy_entities=(),
        dummy_types=(),
        return_type=ent.declarations[0].type,
    )
    with pytest.raises(MissingBoundRecord):
        validate_bound_program(
            dataclasses.replace(program, operations=(*program.operations, (sf_plan_id, bad_sf)))
        )


def test_bound_validation_accepts_synthetic_format_labels_and_rejects_dangling(
    tmp_path: Path,
) -> None:
    """Verify LabelFormat synthetic EntityIDs validate against Format SourceNodes."""
    from alforce.hir.bound_program import MissingBoundRecord
    from alforce.hir.semantic_plans import IOPlan, LabelFormat
    from alforce.hir.semantic_values import GuardedCase, GuardedValue, SourceSpan
    from alforce.passes.bound_validation import validate_bound_program

    fmt_src = tmp_path / "fmt_label.f"
    fmt_src.write_text(
        "      program p\n"
        "      integer i\n"
        "      i = 42\n"
        "      write(*, 100) i\n"
        "  100 format(i5)\n"
        "      end program p\n",
        encoding="utf-8",
    )
    ctx, res, _ = _run_bound_pipeline(fmt_src)
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    program = ctx.bound_program
    assert program is not None
    validate_bound_program(program)

    bad_nid = NodeID(
        OriginID(FileID(("foreign",)), SourceSpan(1, 1, 1, 2), ExpansionID(None, (), 0)),
        ("ast", "Format", 99),
    )
    io_pair = next((pid, op) for pid, op in program.operations if isinstance(op, IOPlan))
    io_pid, io_plan = io_pair
    bad_label = EntityID(EntityKind.SYNTHETIC, program.entities[0].entity_id.scope, bad_nid, 0)
    dom = io_plan.guard
    bad_fmt = GuardedValue(
        domain=dom,
        cases=(GuardedCase(dom, LabelFormat(label=bad_label), (bad_nid.origin,)),),
        missing=program.entities[0].declarations[0].role.missing,
        conflict=program.entities[0].declarations[0].role.conflict,
        unknown=program.entities[0].declarations[0].role.unknown,
        evidence=(),
    )
    bad_io = dataclasses.replace(io_plan, format_source=bad_fmt)
    new_ops = tuple((pid, bad_io if pid == io_pid else op) for pid, op in program.operations)
    with pytest.raises(MissingBoundRecord):
        validate_bound_program(dataclasses.replace(program, operations=new_ops))
