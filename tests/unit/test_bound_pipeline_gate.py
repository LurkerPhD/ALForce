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
    int_width: int = 4,
    real_width: int = 4,
    extra_sources: tuple[Path, ...] | list[Path] = (),
) -> tuple[PassContext, PassResult, dict]:
    from src.passes.pipeline_def import create_full_pipeline

    files = []
    for path in (source_path, *extra_sources):
        preproc = _build_preproc_file_record(
            {"id": path.stem, "path": str(path), "flags": {}},
            [str(path.parent)],
            "gfortran",
        )
        parsed = _parse_file_worker(preproc)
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


def test_bound_validation_scans_any_new_bound_lowering_module(tmp_path: Path) -> None:
    from src.hir.semantic_builder import BoundValidationError
    from src.passes.bound_validation import (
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
    added.write_text("from src.lowering.decl_hir import lower_decl\n", encoding="utf-8")

    discovered = iter_post_seal_consumer_paths(tmp_path)
    assert added in discovered
    with pytest.raises(BoundValidationError):
        for rel in discovered:
            assert_no_legacy_post_seal_access(rel.read_text(encoding="utf-8"))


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


def test_control_constructs_and_labels_compile_through_bound_pipeline(tmp_path: Path) -> None:
    src = tmp_path / "control_flow_gate.F90"
    src.write_text(
        "program ctrl\n"
        "  integer :: s, x, idx, n, st\n"
        "  real :: rv\n"
        "  logical :: ok\n"
        "  s = 0\n"
        "  n = 6\n"
        "  st = 2\n"
        "  ok = .true.\n"
        "  if (ok) then\n"
        "#ifdef STEP_BIG\n"
        "    s = s + 10\n"
        "#else\n"
        "    s = s + 1\n"
        "#endif\n"
        "  else if (s > 100) then\n"
        "    s = -1\n"
        "  else\n"
        "    s = -2\n"
        "  end if\n"
        "  outer: do i = 1, 9, 2\n"
        "    if (i == 3) cycle outer\n"
        "    if (i == 7) exit outer\n"
        "    s = s + i\n"
        "  end do outer\n"
        "  do 10 j = n, 1, -st\n"
        "    if (j == 2) goto 10\n"
        "    s = s + j\n"
        "10 continue\n"
        "  do k = 1, n, -1\n"
        "    s = s + 1000\n"
        "  end do\n"
        "  do rv = 0.5, 1.5, 0.5\n"
        "    s = s + 1\n"
        "  end do\n"
        "  do while (s < 50)\n"
        "    s = s + 20\n"
        "  end do\n"
        "  do\n"
        "    s = s + 1\n"
        "    if (s >= 51) exit\n"
        "  end do\n"
        "  select case (s)\n"
        "  case (1, 2:5)\n"
        "    x = 1\n"
        "  case (60:)\n"
        "    x = 2\n"
        "    print *, x\n"
        "  case (:0)\n"
        "    x = 3\n"
        "  case default\n"
        "    x = 4\n"
        "  end select\n"
        "  idx = 2\n"
        "  goto (100, 200), idx\n"
        "100 x = x + 10\n"
        "200 if (x - 4) 300, 310, 310\n"
        "300 x = x + 100\n"
        "310 print *, s, x\n"
        "  return\n"
        "end program ctrl\n",
        encoding="utf-8",
    )
    ctx, result, _ = _run_bound_pipeline(src, fail_fast=False)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    assert ctx.bound_program is not None
    cpp_text = ctx._emitted[str(src)]["cpp"]
    assert "#ifdef STEP_BIG" in cpp_text
    assert "f2c_continue_outer:" in cpp_text
    assert "goto f2c_exit_outer;" in cpp_text
    assert "label_10:;" in cpp_text
    assert "label_310:;" in cpp_text
    assert "arith_if_neg" in cpp_text or "< 0" in cpp_text
    assert "return;" in cpp_text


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


def test_implicit_rules_and_kind_inquiry_parameter_chains_compile(tmp_path: Path) -> None:
    src = tmp_path / "intrinsic_kind_implicit.F90"
    src.write_text(
        "program m5b_kinds\n"
        "#ifdef WIDE_IMPLICIT\n"
        "  implicit double precision (a-b, d-h, o-z), integer(8) (i-n)\n"
        "#else\n"
        "  implicit real(4) (a-b, d-h, o-z), integer(4) (i-n)\n"
        "#endif\n"
        "  implicit character*4 (c)\n"
        "  integer, parameter :: ik = selected_int_kind(12)\n"
        "  integer, parameter :: rk = selected_real_kind(15, 307)\n"
        "  integer, parameter :: ck = selected_char_kind('DEFAULT')\n"
        "  integer, parameter :: qk = kind(1.0d0)\n"
        "  integer, parameter :: k8 = kind(0_8)\n"
        "  character(len=*), parameter :: tag = 'ab' // 'cde'\n"
        "  integer, parameter :: tlen = len(tag)\n"
        "  integer(ik), parameter :: big = 10_ik + int(2.7d0, kind=ik)\n"
        "  real(rk), parameter :: scale = dble(tlen) + merge(1.0d0, 2.0d0, tlen == 5)\n"
        "  ival = big\n"
        "  aval = scale\n"
        "  cval = 'xyzt'\n"
        "  print *, ival, aval, cval, qk, k8, ck\n"
        "end program m5b_kinds\n",
        encoding="utf-8",
    )
    ctx, result, _ = _run_bound_pipeline(src, fail_fast=False)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    assert ctx.bound_program is not None
    cpp_text = ctx._emitted[str(src)]["cpp"]
    assert "f2c_r8" in cpp_text
    assert "f2c_i8" in cpp_text
    assert "f2c::fstring<4>" in cpp_text
    assert "#ifdef WIDE_IMPLICIT" in cpp_text


def test_character_scalar_and_complex_scalar_compile_through_bound_pipeline(tmp_path: Path) -> None:
    src = tmp_path / "char_complex.f90"
    src.write_text(
        "program m5b_cc\n"
        "  implicit none\n"
        "  character(len=*), parameter :: pfx = 'hi'\n"
        "  character(len=*), parameter :: msg = repeat(pfx, 2) // achar(33)\n"
        "  integer, parameter :: mlen = len(msg)\n"
        "  character(len=mlen) :: s1\n"
        "  character*8 :: s2\n"
        "  character :: s3*6, s4\n"
        "  integer, parameter :: code_a = ichar('A')\n"
        "  integer, parameter :: ck = kind(1.0d0)\n"
        "  complex :: z1\n"
        "  complex(8) :: z2\n"
        "  double complex :: z3\n"
        "  z1 = (1.5, -2.5)\n"
        "  z2 = cmplx(1.0d0, 2.0d0, kind=ck)\n"
        "  z3 = (z1 + z2) * conjg(z2)\n"
        "  s1 = msg\n"
        "  s2 = s1 // '!'\n"
        "  s3 = 'abc   '\n"
        "  s4 = 'z'\n"
        "  select case (s4)\n"
        "  case ('a':'y')\n"
        "    s4 = 'L'\n"
        "  case ('z')\n"
        "    s4 = 'Z'\n"
        "  case default\n"
        "    s4 = '?'\n"
        "  end select\n"
        "  write(*, '(A,1X,2F8.2)') s2, aimag(z3), real(z3)\n"
        "  print *, len_trim(s3), code_a\n"
        "end program m5b_cc\n",
        encoding="utf-8",
    )
    ctx, result, _ = _run_bound_pipeline(src, fail_fast=False)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    assert ctx.bound_program is not None
    cpp_text = ctx._emitted[str(src)]["cpp"]
    assert "f2c::fstring<5>" in cpp_text
    assert "f2c::fstring<8>" in cpp_text
    assert "f2c::fstring<6>" in cpp_text
    assert "f2c_c8" in cpp_text
    assert "f2c_c16" in cpp_text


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


def test_m5c_parameter_stmt_pause_substrings_and_char_intrinsics_compile(tmp_path: Path) -> None:
    src = tmp_path / "m5c_spec_substr.F90"
    src.write_text(
        "program m5c_spec_substr\n"
        "  integer :: n\n"
        "  character(len=*) :: msg\n"
        "#ifdef USE_ALT\n"
        "  parameter (n = 5, m = n + 1)\n"
        "#else\n"
        "  parameter (n = 4, m = n + 2)\n"
        "#endif\n"
        "  parameter (msg = '  hello world  ')\n"
        "  character(len=*), parameter :: p_sub = msg(3:7)\n"
        "  character(len=*), parameter :: p_adjl = adjustl(msg)\n"
        "  character(len=*), parameter :: p_adjr = adjustr(msg)\n"
        "  integer, parameter :: p_idx = index(msg, 'world')\n"
        "  integer, parameter :: p_sc = scan(msg, 'ol', back=.true.)\n"
        "  integer, parameter :: p_vf = verify('aaab', 'a')\n"
        "  character(len=10) :: s, t\n"
        "  integer :: k1, k3, k4\n"
        "  integer(8) :: k2\n"
        "  s = 'abcdefghij'\n"
        "  s(2:n) = 'XYZ'\n"
        "  s(:2) = 'AB'\n"
        "  s(8:) = '!'\n"
        "  t = s(2:5)\n"
        "  t = s(:3)\n"
        "  t = s(4:)\n"
        "  t = s(:)\n"
        "  t = 'abcdef'(2:4)\n"
        "  s(:) = '0123456789'\n"
        "  k1 = index(s, '34')\n"
        "  k2 = index(s, '34', .true., kind=8)\n"
        "  k3 = scan(s, '89', back=.true.)\n"
        "  k4 = verify(s, '012')\n"
        "  t = adjustl(s)\n"
        "  t = adjustr(s)\n"
        "  if (m < 0 .and. k1 < 0 .and. k2 < 0 .and. k3 < 0 .and. k4 < 0) then\n"
        "    pause\n"
        "    pause 7\n"
        "    pause 'hold'\n"
        "  end if\n"
        "  print *, p_sub, p_adjl, p_adjr, p_idx, p_sc, p_vf, t\n"
        "end program m5c_spec_substr\n",
        encoding="utf-8",
    )
    ctx, result, _ = _run_bound_pipeline(src, fail_fast=False)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    assert ctx.bound_program is not None
    cpp_text = ctx._emitted[str(src)]["cpp"]
    assert "#ifdef USE_ALT" in cpp_text
    assert "f2c::index<" in cpp_text
    assert "f2c::scan<" in cpp_text
    assert "f2c::verify<" in cpp_text
    assert "f2c::adjustl(" in cpp_text
    assert "f2c::adjstr(" in cpp_text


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


def test_m5d_explicit_shape_arrays_constructors_sections_and_intrinsics_compile() -> None:
    from src.hir.semantic_plans import AccessKind, ShapeForm, ShapeSpec

    src = REPO_ROOT / "tests" / "e2e_single" / "gap_branch_rebuild_arrays.F90"
    ctx, result, _ = _run_bound_pipeline(src, fail_fast=False)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    assert ctx.bound_program is not None

    has_explicit_shape = False
    for entity in ctx.bound_program.entities:
        for case in entity.declarations[0].shape.cases:
            if isinstance(case.value, ShapeSpec) and any(
                fc.value is ShapeForm.EXPLICIT_SHAPE for fc in case.value.form.cases
            ):
                has_explicit_shape = True
    assert has_explicit_shape

    access_kinds = {
        rec.kind
        for _pid, rec in ctx.bound_program.operations
        if hasattr(rec, "kind") and isinstance(rec.kind, AccessKind)
    }
    assert AccessKind.ARRAY in access_kinds
    assert AccessKind.SECTION in access_kinds

    cpp_text = ctx._emitted[str(src)]["cpp"]
    assert "#ifdef USE_ALT" in cpp_text
    assert "f2c::array<" in cpp_text
    assert "f2c::sum(" in cpp_text
    assert "f2c::matmul(" in cpp_text
    assert "f2c::dot_product(" in cpp_text
    assert "f2c::reshape<" in cpp_text
    assert "f2c::ido" in cpp_text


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
    from src.hir.semantic_plans import (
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
    from src.hir.semantic_values import IntentMode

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


def test_m6a_procedure_definitions_match_gfortran_abi_at_runtime(tmp_path: Path) -> None:
    import shutil
    import subprocess

    gfortran = shutil.which("gfortran")
    gxx = shutil.which("g++")
    if gfortran is None or gxx is None:
        pytest.skip("requires gfortran and g++")

    procs_src = tmp_path / "procs.F90"
    procs_src.write_text(
        "subroutine sub_ops(a, b, c, d, s_fix, s_star, arr_p, arr_adj, arr_asz, arr_ash, dv, opt_u)\n"
        "  implicit none\n"
        "#ifdef USE_ALT\n"
        "  integer, parameter :: np = 4\n"
        "  real(8), intent(inout) :: dv\n"
        "#else\n"
        "  integer, parameter :: np = 3\n"
        "  real(4), intent(inout) :: dv\n"
        "#endif\n"
        "  integer, intent(in) :: a\n"
        "  integer, value :: b\n"
        "  integer, intent(inout), optional :: c\n"
        "  integer :: d\n"
        "  intent(out) :: d\n"
        "  character(len=4), intent(in) :: s_fix\n"
        "  character(len=*), intent(in) :: s_star\n"
        "  integer, intent(inout) :: arr_p(0:np-1)\n"
        "  integer, intent(in) :: arr_adj(a)\n"
        "  integer, intent(in) :: arr_asz(2, *)\n"
        "  integer, intent(in) :: arr_ash(:)\n"
        "  integer :: opt_u\n"
        "  optional :: opt_u\n"
        "  b = b + 100\n"
        "  if (a < 0) then\n"
        "    d = -99\n"
        "    return\n"
        "  end if\n"
        "  d = a + b + arr_adj(a) + arr_asz(2, 1) + size(arr_ash) + arr_ash(2) + lbound(arr_ash, 1)\n"
        "  d = d + len(s_fix) * 10 + len(s_star) + ichar(s_fix(2:2)) + ichar(s_star(len(s_star):len(s_star)))\n"
        "  if (present(c)) c = c + b\n"
        "  if (present(opt_u)) opt_u = a + 7\n"
        "  arr_p(np - 1) = arr_p(0) + d\n"
        "  dv = dv * 2 + 1\n"
        "end subroutine sub_ops\n\n"
        "subroutine sub_ash_lb(ash2, out_lb)\n"
        "  implicit none\n"
        "  integer, intent(inout) :: ash2(0:, 2:)\n"
        "  integer, intent(out) :: out_lb\n"
        "  out_lb = lbound(ash2, 1) * 100 + lbound(ash2, 2) * 10 + ubound(ash2, 1) + ubound(ash2, 2)\n"
        "  ash2(0, 2) = ash2(0, 2) + 50\n"
        "end subroutine sub_ash_lb\n\n"
        "subroutine sub_opt_extra(res_code, ov, oa, os)\n"
        "  implicit none\n"
        "  integer, intent(out) :: res_code\n"
        "  integer, value, optional :: ov\n"
        "  integer, intent(inout), optional :: oa(:)\n"
        "  character(len=*), intent(in), optional :: os\n"
        "  res_code = 0\n"
        "  if (present(ov)) then\n"
        "    ov = ov + 50\n"
        "    res_code = res_code + ov\n"
        "  end if\n"
        "  if (present(oa)) then\n"
        "    res_code = res_code + 100 * size(oa) + oa(2)\n"
        "    oa(1) = oa(1) + 5\n"
        "  end if\n"
        "  if (present(os)) then\n"
        "    res_code = res_code + 1000 * len(os) + ichar(os(1:1))\n"
        "  end if\n"
        "end subroutine sub_opt_extra\n\n"
        "subroutine sub_char_arr(sa, sb, tot)\n"
        "  implicit none\n"
        "  character(len=*), intent(in) :: sa(2)\n"
        "  character(len=*), intent(in) :: sb(:)\n"
        "  integer, intent(out) :: tot\n"
        "  tot = len(sa) * 100 + len(sb) * 10 + size(sa) + size(sb) + ichar(sa(2)(1:1)) + ichar(sb(size(sb))(1:1))\n"
        "end subroutine sub_char_arr\n\n"
        "integer(8) function fn_prefix(x) result(res)\n"
        "  implicit none\n"
        "  integer(8), intent(in) :: x\n"
        "  if (x == 0_8) then\n"
        "    res = -1_8\n"
        "    return\n"
        "  end if\n"
        "  res = x + 10_8\n"
        "end function fn_prefix\n\n"
        "double precision function fn_dp(x)\n"
        "  implicit none\n"
        "  double precision, intent(in) :: x\n"
        "  fn_dp = x * 2.5d0\n"
        "end function fn_dp\n\n"
        "double complex function fn_dc(z)\n"
        "  implicit none\n"
        "  double complex, intent(in) :: z\n"
        "  fn_dc = z + (1.5d0, -2.5d0)\n"
        "end function fn_dc\n\n"
        "character(len=4) function cfn_fixed(s)\n"
        "  implicit none\n"
        "  character(len=*), intent(in) :: s\n"
        "  cfn_fixed = s\n"
        "end function cfn_fixed\n\n"
        "character(len=*) function cfn_star(s) result(out_s)\n"
        "  implicit none\n"
        "  character(len=*), intent(in) :: s\n"
        "  out_s = s // '!'\n"
        "end function cfn_star\n\n"
        "function afn_vec(n) result(out_v)\n"
        "  implicit none\n"
        "  integer, intent(in) :: n\n"
        "  integer :: out_v(2)\n"
        "  out_v = [n * 3, n * 4]\n"
        "end function afn_vec\n",
        encoding="utf-8",
    )

    drv_src = tmp_path / "driver.F90"
    drv_src.write_text(
        "program drv\n"
        "  implicit none\n"
        "  interface\n"
        "    subroutine sub_ops(a, b, c, d, s_fix, s_star, arr_p, arr_adj, arr_asz, arr_ash, dv, opt_u)\n"
        "#ifdef USE_ALT\n"
        "      integer, parameter :: np = 4\n"
        "      real(8), intent(inout) :: dv\n"
        "#else\n"
        "      integer, parameter :: np = 3\n"
        "      real(4), intent(inout) :: dv\n"
        "#endif\n"
        "      integer, intent(in) :: a\n"
        "      integer, value :: b\n"
        "      integer, intent(inout), optional :: c\n"
        "      integer, intent(out) :: d\n"
        "      character(len=4), intent(in) :: s_fix\n"
        "      character(len=*), intent(in) :: s_star\n"
        "      integer, intent(inout) :: arr_p(0:np-1)\n"
        "      integer, intent(in) :: arr_adj(a)\n"
        "      integer, intent(in) :: arr_asz(2, *)\n"
        "      integer, intent(in) :: arr_ash(:)\n"
        "      integer, optional :: opt_u\n"
        "    end subroutine sub_ops\n"
        "    subroutine sub_ash_lb(ash2, out_lb)\n"
        "      integer, intent(inout) :: ash2(0:, 2:)\n"
        "      integer, intent(out) :: out_lb\n"
        "    end subroutine sub_ash_lb\n"
        "    subroutine sub_opt_extra(res_code, ov, oa, os)\n"
        "      integer, intent(out) :: res_code\n"
        "      integer, value, optional :: ov\n"
        "      integer, intent(inout), optional :: oa(:)\n"
        "      character(len=*), intent(in), optional :: os\n"
        "    end subroutine sub_opt_extra\n"
        "    subroutine sub_char_arr(sa, sb, tot)\n"
        "      character(len=*), intent(in) :: sa(2), sb(:)\n"
        "      integer, intent(out) :: tot\n"
        "    end subroutine sub_char_arr\n"
        "    integer(8) function fn_prefix(x) result(res)\n"
        "      integer(8), intent(in) :: x\n"
        "    end function fn_prefix\n"
        "    double precision function fn_dp(x)\n"
        "      double precision, intent(in) :: x\n"
        "    end function fn_dp\n"
        "    double complex function fn_dc(z)\n"
        "      double complex, intent(in) :: z\n"
        "    end function fn_dc\n"
        "    function afn_vec(n) result(out_v)\n"
        "      integer, intent(in) :: n\n"
        "      integer :: out_v(2)\n"
        "    end function afn_vec\n"
        "  end interface\n"
        "  character(len=4), external :: cfn_fixed\n"
        "  character(len=5), external :: cfn_star\n"
        "  integer :: b_keep, c_val, d1, d2, opt1, out_lb, r_pres, r_miss, tot_ca, ov_val\n"
        "  integer :: adj(3), asz(2, 2), ash(6), m2(2, 3), oa(3), avec(2)\n"
        "  character(len=3) :: sa(2)\n"
        "  character(len=4) :: sb(3)\n"
        "#ifdef USE_ALT\n"
        "  integer :: arr_p(0:3)\n"
        "  real(8) :: dv\n"
        "#else\n"
        "  integer :: arr_p(0:2)\n"
        "  real(4) :: dv\n"
        "#endif\n"
        "  b_keep = 20\n"
        "  c_val = 5\n"
        "  opt1 = -1\n"
        "  adj = [10, 20, 30]\n"
        "  asz = reshape([1, 2, 3, 4], [2, 2])\n"
        "  ash = [11, 22, 33, 44, 55, 66]\n"
        "  arr_p = 1\n"
        "#ifdef USE_ALT\n"
        "  dv = 3.0d0\n"
        "#else\n"
        "  dv = 3.0\n"
        "#endif\n"
        "  call sub_ops(3, b_keep, c_val, d1, 'wxyz', 'hello', arr_p, adj, asz, ash(1:6:2), dv, opt1)\n"
        "  call sub_ops(-1, b_keep, d=d2, s_fix='abcd', s_star='hi', arr_p=arr_p, arr_adj=adj, arr_asz=asz, arr_ash=ash(1:6:2), dv=dv)\n"
        "  m2 = reshape([1, 2, 3, 4, 5, 6], [2, 3])\n"
        "  call sub_ash_lb(m2, out_lb)\n"
        "  ov_val = 9\n"
        "  oa = [100, 200, 300]\n"
        "  call sub_opt_extra(r_pres, ov_val, oa, 'Z9')\n"
        "  call sub_opt_extra(r_miss)\n"
        "  sa = ['ab ', 'cde']\n"
        "  sb = ['1234', '5678', 'Qrst']\n"
        "  call sub_char_arr(sa, sb(1:3:2), tot_ca)\n"
        "  avec = afn_vec(7)\n"
        "  print *, b_keep, c_val, d1, d2, opt1, arr_p, int(dv)\n"
        "  print *, out_lb, m2(1, 1), ov_val, oa(1), r_pres, r_miss, tot_ca\n"
        "  print *, fn_prefix(0_8), fn_prefix(5_8), fn_dp(4.0d0), fn_dc((2.0d0, 5.0d0))\n"
        "  print *, cfn_fixed('abcdef'), cfn_star('abcd'), avec\n"
        "end program drv\n",
        encoding="utf-8",
    )

    for int_width, fc_extra in ((4, []), (8, ["-fdefault-integer-8"])):
        ctx, result, _ = _run_bound_pipeline(procs_src, fail_fast=False, int_width=int_width)
        assert result.ok, (int_width, [d.message for d in result.diagnostics.errors()])
        assert ctx.mixed_build is True
        cpp_file = tmp_path / f"procs_i{int_width}.cpp"
        cpp_file.write_text(ctx._emitted[str(procs_src)]["cpp"], encoding="utf-8")
        (tmp_path / "procs.h").write_text(ctx._emitted[str(procs_src)]["h"], encoding="utf-8")

        for arm_name, cpp_def in (("base", "-UUSE_ALT"), ("alt", "-DUSE_ALT")):
            tag = f"i{int_width}_{arm_name}"
            ref_exe = tmp_path / f"ref_{tag}"
            r_ref = subprocess.run(
                [gfortran, "-cpp", cpp_def, *fc_extra, str(procs_src), str(drv_src), "-o", str(ref_exe)],
                capture_output=True,
                text=True,
            )
            assert r_ref.returncode == 0, f"gfortran ref failed ({tag}): {r_ref.stderr}"
            ref_out = subprocess.run([str(ref_exe)], capture_output=True, text=True, check=True)

            cpp_obj = tmp_path / f"procs_{tag}.o"
            r_cxx = subprocess.run(
                [
                    gxx,
                    "-std=c++17",
                    "-fno-strict-aliasing",
                    "-DF2C_NO_BLAS",
                    cpp_def,
                    f"-I{REPO_ROOT / 'src'}",
                    "-c",
                    str(cpp_file),
                    "-o",
                    str(cpp_obj),
                ],
                capture_output=True,
                text=True,
            )
            assert r_cxx.returncode == 0, f"g++ failed ({tag}): {r_cxx.stderr}\n{cpp_file.read_text()}"

            drv_obj = tmp_path / f"drv_{tag}.o"
            r_drv = subprocess.run(
                [gfortran, "-cpp", cpp_def, *fc_extra, "-c", str(drv_src), "-o", str(drv_obj)],
                capture_output=True,
                text=True,
            )
            assert r_drv.returncode == 0, f"gfortran driver failed ({tag}): {r_drv.stderr}"

            dut_exe = tmp_path / f"dut_{tag}"
            r_lnk = subprocess.run(
                [gfortran, str(drv_obj), str(cpp_obj), "-lstdc++", "-lm", "-o", str(dut_exe)],
                capture_output=True,
                text=True,
            )
            assert r_lnk.returncode == 0, f"link failed ({tag}): {r_lnk.stderr}"
            dut_out = subprocess.run([str(dut_exe)], capture_output=True, text=True, check=True)
            assert dut_out.stdout == ref_out.stdout, f"ABI parity mismatch ({tag}):\nDUT:\n{dut_out.stdout}\nREF:\n{ref_out.stdout}"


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
    from src.hir.semantic_plans import CallPlan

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
    from src.passes.bound_validation import _FORBIDDEN_LEGACY_MODULE_PREFIXES

    for mod in (
        "src.passes.callee_signature_pass",
        "src.passes.call_abi_classifier",
        "src.passes.call_arg_count",
        "src.passes.forward_decls",
        "src.passes.stmt_func_detect",
    ):
        assert mod in _FORBIDDEN_LEGACY_MODULE_PREFIXES


def test_m6b_calls_match_gfortran_abi_at_runtime(tmp_path: Path) -> None:
    import shutil
    import subprocess

    gfortran = shutil.which("gfortran")
    gxx = shutil.which("g++")
    if gfortran is None or gxx is None:
        pytest.skip("requires gfortran and g++")

    callees_body = (
        "subroutine req_inc(x)\n"
        "  implicit none\n"
        "  integer, intent(inout) :: x\n"
        "  x = x + 7\n"
        "end subroutine req_inc\n\n"
        "subroutine opt_to_req(x)\n"
        "  implicit none\n"
        "  integer, optional, intent(inout) :: x\n"
        "  if (present(x)) call req_inc(x)\n"
        "end subroutine opt_to_req\n\n"
        "subroutine fwd_chain(p_opt, v_opt, ash_opt, exp_opt)\n"
        "  implicit none\n"
        "  integer, optional, intent(inout) :: p_opt\n"
        "  integer, optional, value :: v_opt\n"
        "  integer, optional, intent(inout) :: ash_opt(:)\n"
        "  integer, optional, intent(inout) :: exp_opt(2)\n"
        "  call leaf(a=p_opt, b=v_opt, c=ash_opt, d=exp_opt)\n"
        "end subroutine fwd_chain\n\n"
        "subroutine leaf(a, b, c, d)\n"
        "  implicit none\n"
        "  integer, optional, intent(inout) :: a\n"
        "  integer, optional, value :: b\n"
        "  integer, optional, intent(inout) :: c(2)\n"
        "  integer, optional, intent(inout) :: d(:)\n"
        "  if (present(a)) a = a + 10\n"
        "  if (present(b)) then\n"
        "    if (present(a)) a = a + b\n"
        "  end if\n"
        "  if (present(c)) c(2) = c(2) + 100\n"
        "  if (present(d)) d(1) = d(1) + 200\n"
        "end subroutine leaf\n\n"
        "subroutine str_show(s, out_len)\n"
        "  implicit none\n"
        "  character(len=*), intent(in) :: s\n"
        "  integer, intent(out) :: out_len\n"
        "  out_len = len(s) * 100 + ichar(s(len(s):len(s)))\n"
        "end subroutine str_show\n\n"
        "subroutine strided_io(a, ro)\n"
        "  implicit none\n"
        "  integer, intent(inout) :: a(3)\n"
        "  integer, intent(in) :: ro(3)\n"
        "  a(1) = a(1) + 1\n"
        "  a(2) = a(2) + 2\n"
        "  a(3) = a(3) + ro(2)\n"
        "end subroutine strided_io\n\n"
        "subroutine ext_paren(v)\n"
        "  implicit none\n"
        "  integer :: v\n"
        "  v = v + 999\n"
        "end subroutine ext_paren\n\n"
        "subroutine alt_copy(k, arr, *, *)\n"
        "  implicit none\n"
        "  integer, intent(in) :: k\n"
        "  integer, intent(inout) :: arr(2)\n"
        "  arr(1) = arr(1) + 11\n"
        "  arr(2) = arr(2) + 22\n"
        "  if (k == 1) return 1\n"
        "  if (k == 2) return k\n"
        "end subroutine alt_copy\n\n"
        "character(len=5) function cfn_pair(s)\n"
        "  implicit none\n"
        "  character(len=*), intent(in) :: s\n"
        "  cfn_pair = s // '!'\n"
        "end function cfn_pair\n\n"
        "function afn_add(x) result(r)\n"
        "  implicit none\n"
        "  integer, intent(in) :: x\n"
        "  integer :: r(3)\n"
        "  integer :: i\n"
        "  do i = 1, 3\n"
        "    r(i) = x + i\n"
        "  end do\n"
        "end function afn_add\n"
    )
    callees_src = tmp_path / "callees.F90"
    callees_src.write_text(callees_body, encoding="utf-8")

    callees_gf_src = tmp_path / "callees_gf.F90"
    callees_gf_src.write_text(
        callees_body.replace(
            "  call leaf(a=p_opt, b=v_opt, c=ash_opt, d=exp_opt)\n",
            "  interface\n"
            "    subroutine leaf(a, b, c, d)\n"
            "      integer, optional, intent(inout) :: a\n"
            "      integer, optional, value :: b\n"
            "      integer, optional, intent(inout) :: c(2)\n"
            "      integer, optional, intent(inout) :: d(:)\n"
            "    end subroutine leaf\n"
            "  end interface\n"
            "  call leaf(a=p_opt, b=v_opt, c=ash_opt, d=exp_opt)\n",
        ),
        encoding="utf-8",
    )

    caller_body = (
        "program drv\n"
        "  implicit none\n"
        "  integer :: x, p1, slen, alt_res\n"
        "  integer :: arr(6), ro(6), ash(2), ex(2), av(3)\n"
        "  character(len=8) :: cs\n"
        "  integer :: sf1, y, a\n"
        "  character(len=5) :: cfn_pair\n"
        "  sf1(a) = a * 2 + x\n"
        "  x = 5\n"
        "  y = sf1(3)\n"
        "  p1 = 10\n"
        "  call opt_to_req(p1)\n"
        "  call opt_to_req()\n"
        "  ash = (/1, 2/)\n"
        "  ex = (/3, 4/)\n"
        "  call fwd_chain(p_opt=p1, v_opt=4, ash_opt=ash, exp_opt=ex)\n"
        "  call fwd_chain()\n"
        "  cs = 'abc     '\n"
        "  call str_show(trim(cs), slen)\n"
        "  arr = (/10, 20, 30, 40, 50, 60/)\n"
        "  ro = (/1, 2, 3, 4, 5, 6/)\n"
        "  call strided_io(arr(1:5:2), ro(1:5:2))\n"
        "  call ext_paren((x))\n"
        "  alt_res = 0\n"
        "  call alt_copy(1, arr(2:4:2), *10, *20)\n"
        "  alt_res = 99\n"
        "  goto 30\n"
        "10 alt_res = 10\n"
        "  goto 30\n"
        "20 alt_res = 20\n"
        "30 continue\n"
        "  av = afn_add(10)\n"
        "  print *, y, x, p1, ash, ex, slen, arr, alt_res, av\n"
        "  print *, trim(cfn_pair('hi'))\n"
        "end program drv\n"
    )
    caller_src = tmp_path / "caller.F90"
    caller_src.write_text(caller_body, encoding="utf-8")

    caller_gf_src = tmp_path / "caller_gf.F90"
    caller_gf_src.write_text(
        caller_body.replace(
            "  integer :: x, p1, slen, alt_res\n",
            "  interface\n"
            "    subroutine opt_to_req(x)\n"
            "      integer, optional, intent(inout) :: x\n"
            "    end subroutine opt_to_req\n"
            "    subroutine fwd_chain(p_opt, v_opt, ash_opt, exp_opt)\n"
            "      integer, optional, intent(inout) :: p_opt\n"
            "      integer, optional, value :: v_opt\n"
            "      integer, optional, intent(inout) :: ash_opt(:)\n"
            "      integer, optional, intent(inout) :: exp_opt(2)\n"
            "    end subroutine fwd_chain\n"
            "    subroutine str_show(s, out_len)\n"
            "      character(len=*), intent(in) :: s\n"
            "      integer, intent(out) :: out_len\n"
            "    end subroutine str_show\n"
            "    subroutine strided_io(a, ro)\n"
            "      integer, intent(inout) :: a(3)\n"
            "      integer, intent(in) :: ro(3)\n"
            "    end subroutine strided_io\n"
            "    subroutine ext_paren(v)\n"
            "      integer :: v\n"
            "    end subroutine ext_paren\n"
            "    subroutine alt_copy(k, arr, *, *)\n"
            "      integer, intent(in) :: k\n"
            "      integer, intent(inout) :: arr(2)\n"
            "    end subroutine alt_copy\n"
            "    character(len=5) function cfn_pair(s)\n"
            "      character(len=*), intent(in) :: s\n"
            "    end function cfn_pair\n"
            "    function afn_add(x) result(r)\n"
            "      integer, intent(in) :: x\n"
            "      integer :: r(3)\n"
            "    end function afn_add\n"
            "  end interface\n"
            "  integer :: x, p1, slen, alt_res\n",
        ).replace(
            "  character(len=5) :: cfn_pair\n",
            "",
        ),
        encoding="utf-8",
    )

    for int_width, fc_extra in ((4, []), (8, ["-fdefault-integer-8"])):
        # Compile native reference
        ref_exe = tmp_path / f"ref_i{int_width}"
        r_ref = subprocess.run(
            [gfortran, *fc_extra, str(callees_gf_src), str(caller_gf_src), "-o", str(ref_exe)],
            capture_output=True,
            text=True,
        )
        assert r_ref.returncode == 0, f"gfortran ref failed (i{int_width}): {r_ref.stderr}"
        ref_out = subprocess.run([str(ref_exe)], capture_output=True, text=True, check=True)

        # Transpile both files together
        ctx, res, _ = _run_bound_pipeline(
            caller_src, fail_fast=False, int_width=int_width, extra_sources=[callees_src]
        )
        assert res.ok, (int_width, [d.message for d in res.diagnostics.errors()])

        callees_cpp = tmp_path / f"callees_i{int_width}.cpp"
        caller_cpp = tmp_path / f"caller_i{int_width}.cpp"
        callees_cpp.write_text(ctx._emitted[str(callees_src)]["cpp"], encoding="utf-8")
        caller_cpp.write_text(ctx._emitted[str(caller_src)]["cpp"], encoding="utf-8")
        (tmp_path / "callees.h").write_text(ctx._emitted[str(callees_src)]["h"], encoding="utf-8")
        (tmp_path / "caller.h").write_text(ctx._emitted[str(caller_src)]["h"], encoding="utf-8")

        for mode in ("allcpp", "cpp_caller_gf_callee", "gf_caller_cpp_callee"):
            tag = f"i{int_width}_{mode}"
            if mode == "allcpp":
                objs = []
                for idx, cf in enumerate((callees_cpp, caller_cpp)):
                    obj = tmp_path / f"{tag}_{idx}.o"
                    r = subprocess.run(
                        [gxx, "-std=c++17", "-fno-strict-aliasing", "-DF2C_NO_BLAS",
                         f"-I{tmp_path}", f"-I{REPO_ROOT / 'src'}", "-c", str(cf), "-o", str(obj)],
                        capture_output=True, text=True,
                    )
                    assert r.returncode == 0, f"g++ failed ({tag}): {r.stderr}"
                    objs.append(str(obj))
                exe = tmp_path / f"dut_{tag}"
                r_lnk = subprocess.run([gxx, *objs, "-lm", "-o", str(exe)], capture_output=True, text=True)
                assert r_lnk.returncode == 0, f"link failed ({tag}): {r_lnk.stderr}"
            elif mode == "cpp_caller_gf_callee":
                c_obj = tmp_path / f"{tag}_c.o"
                f_obj = tmp_path / f"{tag}_f.o"
                subprocess.run(
                    [gxx, "-std=c++17", "-fno-strict-aliasing", "-DF2C_NO_BLAS",
                     f"-I{tmp_path}", f"-I{REPO_ROOT / 'src'}", "-c", str(caller_cpp), "-o", str(c_obj)],
                    check=True, capture_output=True, text=True,
                )
                subprocess.run(
                    [gfortran, *fc_extra, "-c", str(callees_gf_src), "-o", str(f_obj)],
                    check=True, capture_output=True, text=True,
                )
                exe = tmp_path / f"dut_{tag}"
                subprocess.run(
                    [gfortran, str(f_obj), str(c_obj), "-lstdc++", "-lm", "-o", str(exe)],
                    check=True, capture_output=True, text=True,
                )
            else:
                c_obj = tmp_path / f"{tag}_c.o"
                f_obj = tmp_path / f"{tag}_f.o"
                subprocess.run(
                    [gxx, "-std=c++17", "-fno-strict-aliasing", "-DF2C_NO_BLAS",
                     f"-I{tmp_path}", f"-I{REPO_ROOT / 'src'}", "-c", str(callees_cpp), "-o", str(c_obj)],
                    check=True, capture_output=True, text=True,
                )
                subprocess.run(
                    [gfortran, *fc_extra, "-c", str(caller_gf_src), "-o", str(f_obj)],
                    check=True, capture_output=True, text=True,
                )
                exe = tmp_path / f"dut_{tag}"
                subprocess.run(
                    [gfortran, str(f_obj), str(c_obj), "-lstdc++", "-lm", "-o", str(exe)],
                    check=True, capture_output=True, text=True,
                )
            dut_out = subprocess.run([str(exe)], capture_output=True, text=True, check=True)
            assert dut_out.stdout == ref_out.stdout, f"ABI parity mismatch ({tag}):\nDUT:\n{dut_out.stdout}\nREF:\n{ref_out.stdout}"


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


def test_m5e_conditional_host_shadowing_runtime(tmp_path: Path) -> None:
    """Verify conditional host shadowing (differing types under -U/-D) compiles
    and produces exact Fortran results in both macro configurations.
    """
    import shutil
    import subprocess

    gxx = shutil.which("g++")
    if not gxx:
        pytest.skip("g++ not available")

    src = tmp_path / "m5e_shadow.F90"
    src.write_text(
        """\
program p
  integer :: k
  real(8) :: r
  k = 10
  call sub(r)
  print *, int(r * 2.0d0)
contains
  subroutine sub(x)
    real(8), intent(out) :: x
#ifdef SHADOW_K
    real(8) :: k
    k = 2.5d0
#endif
    x = k
  end subroutine
end program
""",
        encoding="utf-8",
    )
    ctx, res, _ = _run_bound_pipeline(src, fail_fast=False)
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    cpp = tmp_path / "m5e_shadow.cpp"
    cpp.write_text(ctx._emitted[str(src)]["cpp"], encoding="utf-8")
    (tmp_path / "m5e_shadow.h").write_text(ctx._emitted[str(src)]["h"], encoding="utf-8")

    for defs, expected in (([], "20"), (["-DSHADOW_K"], "5")):
        exe = tmp_path / f"exe_{len(defs)}"
        r = subprocess.run(
            [gxx, "-std=c++17", "-I", str(tmp_path), f"-I{REPO_ROOT / 'src'}", *defs, str(cpp), "-o", str(exe)],
            capture_output=True,
            text=True,
        )
        assert r.returncode == 0, r.stderr
        out = subprocess.run([str(exe)], capture_output=True, text=True, check=True)
        assert out.stdout.strip() == expected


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


def test_m5e_submodule_mutual_recursive_contains_and_block_exit_runtime(tmp_path: Path) -> None:
    """Verify SUBMODULE parent-module inheritance, mutual-recursive CONTAINS
    with host capture, and BLOCK + EXIT execute identically to gfortran.
    """
    import shutil
    import subprocess

    gxx = shutil.which("g++")
    if not gxx:
        pytest.skip("g++ not available")

    src = tmp_path / "m5e_features.f90"
    src.write_text(
        """\
module m_iface
  implicit none
  integer :: scale_factor = 3
contains
  integer function parent_fn(n)
    integer, intent(in) :: n
    parent_fn = n * scale_factor + 1
  end function parent_fn
end module m_iface

submodule (m_iface) sm_impl
  integer :: sm_offset = 10
contains
  integer function sm_helper(n)
    integer, intent(in) :: n
    sm_helper = n * scale_factor + sm_offset
  end function sm_helper
end submodule sm_impl

program p_main
  use m_iface
  implicit none
  integer :: base, r1, r2
  base = 2
  r1 = even_add(4)
  b1: block
    integer :: tmp
    tmp = parent_fn(base)
    if (tmp > 5) then
      r2 = tmp
      exit b1
    end if
    r2 = 0
  end block b1
  print *, r1, r2
contains
  recursive integer function even_add(n) result(res)
    integer, intent(in) :: n
    if (n <= 0) then
      res = base
    else
      res = odd_add(n - 1) + 1
    end if
  end function even_add

  recursive integer function odd_add(n) result(res)
    integer, intent(in) :: n
    if (n <= 0) then
      res = base
    else
      res = even_add(n - 1) + 2
    end if
  end function odd_add
end program p_main
""",
        encoding="utf-8",
    )
    ctx, res, _ = _run_bound_pipeline(src, fail_fast=False)
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    cpp = tmp_path / "m5e_features.cpp"
    cpp.write_text(ctx._emitted[str(src)]["cpp"], encoding="utf-8")
    (tmp_path / "m5e_features.h").write_text(ctx._emitted[str(src)]["h"], encoding="utf-8")
    exe = tmp_path / "m5e_features_exe"
    r = subprocess.run(
        [gxx, "-std=c++17", "-I", str(tmp_path), f"-I{REPO_ROOT / 'src'}", str(cpp), "-o", str(exe)],
        capture_output=True,
        text=True,
    )
    assert r.returncode == 0, r.stderr
    out = subprocess.run([str(exe)], capture_output=True, text=True, check=True)
    nums = [int(tok) for tok in out.stdout.split()]
    # even_add(4): base(2) + 2 + 1 + 2 + 1 = 8; submod_fn(2) = 7
    assert nums == [8, 7], out.stdout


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


def test_m5e_module_abi_parity_with_gfortran(tmp_path: Path) -> None:
    """Verify mixed gfortran <-> ALForce C++ MODULE ABI parity for module scalar,
    explicit-shape module array, and module procedure across -i 4 and -i 8.
    """
    import shutil
    import subprocess

    gfortran = shutil.which("gfortran")
    gxx = shutil.which("g++")
    if not gfortran or not gxx:
        pytest.skip("gfortran or g++ not available")

    mod_src = tmp_path / "m_abi.f90"
    drv_src = tmp_path / "drv_abi.f90"
    mod_src.write_text(
        """\
module m_abi
  implicit none
  integer :: m_scalar = 5
  integer :: m_arr(3) = (/ 10, 20, 30 /)
contains
  subroutine bump(k)
    integer, intent(in) :: k
    m_scalar = m_scalar + k
    m_arr(2) = m_arr(2) + k
  end subroutine bump
end module m_abi
""",
        encoding="utf-8",
    )
    drv_src.write_text(
        """\
program drv_abi
  use m_abi
  implicit none
  call bump(4)
  print *, m_scalar, m_arr(1), m_arr(2), m_arr(3)
end program drv_abi
""",
        encoding="utf-8",
    )

    for int_width, fc_extra in ((4, []), (8, ["-fdefault-integer-8"])):
        gf_mod_dir = tmp_path / f"gf_i{int_width}"
        gf_mod_dir.mkdir(exist_ok=True)
        gf_mod_obj = gf_mod_dir / "m_abi.o"
        gf_drv_obj = gf_mod_dir / "drv_abi.o"
        ref_exe = gf_mod_dir / "ref"
        subprocess.run([gfortran, *fc_extra, "-J", str(gf_mod_dir), "-c", str(mod_src), "-o", str(gf_mod_obj)], check=True)
        subprocess.run([gfortran, *fc_extra, "-I", str(gf_mod_dir), "-c", str(drv_src), "-o", str(gf_drv_obj)], check=True)
        subprocess.run([gfortran, str(gf_mod_obj), str(gf_drv_obj), "-o", str(ref_exe)], check=True)
        ref_out = subprocess.run([str(ref_exe)], capture_output=True, text=True, check=True)

        ctx, res, _ = _run_bound_pipeline(drv_src, fail_fast=False, int_width=int_width, extra_sources=[mod_src])
        assert res.ok, (int_width, [d.message for d in res.diagnostics.errors()])

        cpp_mod = tmp_path / f"m_abi_i{int_width}.cpp"
        cpp_drv = tmp_path / f"drv_abi_i{int_width}.cpp"
        cpp_mod.write_text(ctx._emitted[str(mod_src)]["cpp"], encoding="utf-8")
        cpp_drv.write_text(ctx._emitted[str(drv_src)]["cpp"], encoding="utf-8")
        (tmp_path / "m_abi.h").write_text(ctx._emitted[str(mod_src)]["h"], encoding="utf-8")
        (tmp_path / "drv_abi.h").write_text(ctx._emitted[str(drv_src)]["h"], encoding="utf-8")

        c_mod_obj = gf_mod_dir / "m_abi_cpp.o"
        c_drv_obj = gf_mod_dir / "drv_abi_cpp.o"
        for src_cpp, dst_obj in ((cpp_mod, c_mod_obj), (cpp_drv, c_drv_obj)):
            subprocess.run(
                [gxx, "-std=c++17", "-fno-strict-aliasing", "-DF2C_NO_BLAS", f"-I{tmp_path}", f"-I{REPO_ROOT / 'src'}", "-c", str(src_cpp), "-o", str(dst_obj)],
                check=True,
                capture_output=True,
                text=True,
            )

        for label, objs in (
            ("allcpp", [c_mod_obj, c_drv_obj]),
            ("cpp_caller_gf_callee", [gf_mod_obj, c_drv_obj]),
            ("gf_caller_cpp_callee", [c_mod_obj, gf_drv_obj]),
        ):
            exe = gf_mod_dir / f"dut_{label}"
            subprocess.run([gfortran, *[str(o) for o in objs], "-lstdc++", "-lm", "-o", str(exe)], check=True)
            dut_out = subprocess.run([str(exe)], capture_output=True, text=True, check=True)
            assert dut_out.stdout == ref_out.stdout, (int_width, label, dut_out.stdout, ref_out.stdout)


def test_m6c_interface_bindc_elemental_entry_intrinsic_runtime(tmp_path: Path) -> None:
    """Verify M6.c runtime parity with gfortran for INTRINSIC, INTERFACE,
    PROCEDURE(iface), BIND(C), ELEMENTAL, and ENTRY (subroutine, function, alt return).
    """
    import shutil
    import subprocess

    gfortran = shutil.which("gfortran")
    gxx = shutil.which("g++")
    if not gfortran or not gxx:
        pytest.skip("gfortran or g++ not available")

    src = tmp_path / "m6c_runtime.f90"
    src.write_text(
        """\
module m6c_mod
  use iso_c_binding, only: c_int
  implicit none

  abstract interface
    integer function unary_fn(x)
      integer, intent(in) :: x
    end function unary_fn
  end interface

  interface gen_op
    module procedure op_i, op_r
  end interface gen_op

contains
  integer function op_i(x)
    integer, intent(in) :: x
    op_i = x + 10
  end function op_i

  real function op_r(x)
    real, intent(in) :: x
    op_r = x + 0.5
  end function op_r

  integer function apply_fn(fn, v)
    procedure(unary_fn) :: fn
    integer, intent(in) :: v
    apply_fn = fn(v)
  end function apply_fn

  integer function triple(x)
    integer, intent(in) :: x
    triple = x * 3
  end function triple

  elemental subroutine el_inc(x, delta)
    integer, intent(inout) :: x
    integer, intent(in) :: delta
    x = x + delta
  end subroutine el_inc

  elemental integer function el_dbl(x)
    integer, intent(in) :: x
    el_dbl = x * 2
  end function el_dbl
end module m6c_mod

integer(c_int) function m6c_c_scale(a, b) bind(c, name="m6c_c_scale")
  use iso_c_binding, only: c_int
  implicit none
  integer(c_int), value :: a
  integer(c_int), intent(in) :: b
  m6c_c_scale = a * b
end function m6c_c_scale

integer function fn_entry_base(x)
  implicit none
  integer, intent(in) :: x
  integer :: fn_entry_alt
  fn_entry_base = x + 1
  return
  entry fn_entry_alt(x)
  fn_entry_alt = x + 100
end function fn_entry_base

subroutine sub_alt_entry(x)
  implicit none
  integer, intent(in) :: x
  print *, "base", x
  return
  entry sub_alt_go(*, *, x)
  print *, "alt", x
  return x
end subroutine sub_alt_entry

program m6c_runtime
  use m6c_mod
  use iso_c_binding, only: c_int
  implicit none
  intrinsic :: abs
  interface
    integer(c_int) function m6c_c_scale(a, b) bind(c, name="m6c_c_scale")
      import :: c_int
      integer(c_int), value :: a
      integer(c_int), intent(in) :: b
    end function m6c_c_scale
    integer function fn_entry_base(x)
      integer, intent(in) :: x
    end function fn_entry_base
    integer function fn_entry_alt(x)
      integer, intent(in) :: x
    end function fn_entry_alt
  end interface
  integer :: a(3), s
  integer(c_int) :: bv

  a = (/ 1, 2, 3 /)
  call el_inc(a, 5)
  a = el_dbl(a)
  s = 4
  call el_inc(s, 2)
  bv = 6_c_int

  print *, abs(-7), gen_op(3), gen_op(1.5), apply_fn(triple, 7)
  print *, a(1), a(2), a(3), s, el_dbl(5), m6c_c_scale(7_c_int, bv)
  print *, fn_entry_base(5), fn_entry_alt(5)

  call sub_alt_entry(9)
  call sub_alt_go(*10, *20, 2)
10 continue
  print *, "label10"
  goto 30
20 continue
  print *, "label20"
30 continue
end program m6c_runtime
""",
        encoding="utf-8",
    )

    ref_exe = tmp_path / "ref"
    subprocess.run([gfortran, str(src), "-o", str(ref_exe)], check=True)
    ref_out = subprocess.run([str(ref_exe)], capture_output=True, text=True, check=True)

    ctx, res, _ = _run_bound_pipeline(src, fail_fast=False)
    assert res.ok, [d.message for d in res.diagnostics.errors()]

    cpp_path = tmp_path / "m6c_runtime.cpp"
    h_path = tmp_path / "m6c_runtime.h"
    cpp_path.write_text(ctx._emitted[str(src)]["cpp"], encoding="utf-8")
    h_path.write_text(ctx._emitted[str(src)]["h"], encoding="utf-8")
    dut_exe = tmp_path / "dut"
    subprocess.run(
        [gxx, "-std=c++17", "-fno-strict-aliasing", "-DF2C_NO_BLAS", f"-I{tmp_path}", f"-I{REPO_ROOT / 'src'}", str(cpp_path), "-lm", "-o", str(dut_exe)],
        check=True,
        capture_output=True,
        text=True,
    )
    dut_out = subprocess.run([str(dut_exe)], capture_output=True, text=True, check=True)
    assert dut_out.stdout == ref_out.stdout, (dut_out.stdout, ref_out.stdout)


def test_m7a_derived_type_layout_structure_ctor_vax_and_abi_runtime(tmp_path: Path) -> None:
    import shutil
    import subprocess
    from src.hir.semantic_plans import TypeLayout
    from src.hir.semantic_values import DerivedTypeExpr

    gfortran = shutil.which("gfortran")
    gxx = shutil.which("g++")
    if gfortran is None or gxx is None:
        pytest.skip("requires gfortran and g++")

    src = REPO_ROOT / "tests" / "e2e_single" / "gap_branch_rebuild_derived_types.F90"
    ctx, res, _ = _run_bound_pipeline(src, fail_fast=False)
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    program = ctx.bound_program
    assert program is not None
    assert any(isinstance(ly, TypeLayout) and len(ly.members) >= 2 for ly in program.layouts)
    assert any(
        isinstance(c.value, DerivedTypeExpr)
        for ent in program.entities
        for d in ent.declarations
        for c in d.type.cases
    )

    # Also verify VAX STRUCTURE / RECORD layout and runtime parity
    vax_src = tmp_path / "vax_rec.f90"
    vax_src.write_text(
        "program vax_rec\n"
        "  implicit none\n"
        "  structure /pair_s/\n"
        "    integer :: a\n"
        "    real :: b\n"
        "  end structure\n"
        "  record /pair_s/ p\n"
        "  p.a = 12\n"
        "  p.b = 3.5\n"
        "  print *, p.a, p.b\n"
        "end program vax_rec\n",
        encoding="utf-8",
    )
    vax_ctx, vax_res, _ = _run_bound_pipeline(vax_src, fail_fast=False)
    assert vax_res.ok, [d.message for d in vax_res.diagnostics.errors()]
    assert vax_ctx.bound_program is not None
    assert any(ly.members for ly in vax_ctx.bound_program.layouts)

    ref_exe = tmp_path / "ref"
    subprocess.run([gfortran, str(src), "-o", str(ref_exe)], check=True)
    ref_out = subprocess.run([str(ref_exe)], capture_output=True, text=True, check=True)

    cpp_path = tmp_path / "gap_branch_rebuild_derived_types.cpp"
    h_path = tmp_path / "gap_branch_rebuild_derived_types.h"
    cpp_path.write_text(ctx._emitted[str(src)]["cpp"], encoding="utf-8")
    h_path.write_text(ctx._emitted[str(src)]["h"], encoding="utf-8")
    dut_exe = tmp_path / "dut"
    subprocess.run(
        [
            gxx,
            "-std=c++17",
            "-fno-strict-aliasing",
            "-DF2C_NO_BLAS",
            f"-I{tmp_path}",
            f"-I{REPO_ROOT / 'src'}",
            str(cpp_path),
            "-lm",
            "-o",
            str(dut_exe),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    dut_out = subprocess.run([str(dut_exe)], capture_output=True, text=True, check=True)
    assert dut_out.stdout == ref_out.stdout, (dut_out.stdout, ref_out.stdout)


def test_m7b_allocatable_pointer_dynamic_memory_and_abi_runtime(tmp_path: Path) -> None:
    import shutil
    import subprocess

    gfortran = shutil.which("gfortran")
    gxx = shutil.which("g++")
    assert gfortran is not None and gxx is not None

    src = REPO_ROOT / "tests" / "e2e_single" / "gap_branch_rebuild_alloc_pointer.F90"
    ctx, result, _ = _run_bound_pipeline(src, fail_fast=False)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    assert ctx.bound_program is not None

    ref_exe = tmp_path / "ref"
    subprocess.run([gfortran, str(src), "-o", str(ref_exe)], check=True)
    ref_out = subprocess.run([str(ref_exe)], capture_output=True, text=True, check=True)

    cpp_path = tmp_path / "gap_branch_rebuild_alloc_pointer.cpp"
    h_path = tmp_path / "gap_branch_rebuild_alloc_pointer.h"
    cpp_path.write_text(ctx._emitted[str(src)]["cpp"], encoding="utf-8")
    h_path.write_text(ctx._emitted[str(src)]["h"], encoding="utf-8")
    dut_exe = tmp_path / "dut"
    subprocess.run(
        [
            gxx,
            "-std=c++17",
            "-fno-strict-aliasing",
            "-DF2C_NO_BLAS",
            f"-I{tmp_path}",
            f"-I{REPO_ROOT / 'src'}",
            str(cpp_path),
            "-lm",
            "-o",
            str(dut_exe),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    dut_out = subprocess.run([str(dut_exe)], capture_output=True, text=True, check=True)
    assert dut_out.stdout == ref_out.stdout, (dut_out.stdout, ref_out.stdout)


def test_m7c_extends_polymorphic_select_type_tbp_operator_final_runtime(tmp_path: Path) -> None:
    import shutil
    import subprocess

    gfortran = shutil.which("gfortran")
    gxx = shutil.which("g++")
    assert gfortran is not None and gxx is not None

    src = REPO_ROOT / "tests" / "e2e_single" / "gap_branch_rebuild_oop.F90"
    ctx, result, _ = _run_bound_pipeline(src, fail_fast=False)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    assert ctx.bound_program is not None

    ref_exe = tmp_path / "ref"
    subprocess.run([gfortran, str(src), "-o", str(ref_exe)], check=True)
    ref_out = subprocess.run([str(ref_exe)], capture_output=True, text=True, check=True)

    cpp_path = tmp_path / "gap_branch_rebuild_oop.cpp"
    h_path = tmp_path / "gap_branch_rebuild_oop.h"
    cpp_path.write_text(ctx._emitted[str(src)]["cpp"], encoding="utf-8")
    h_path.write_text(ctx._emitted[str(src)]["h"], encoding="utf-8")
    dut_exe = tmp_path / "dut"
    subprocess.run(
        [
            gxx,
            "-std=c++17",
            "-fno-strict-aliasing",
            "-DF2C_NO_BLAS",
            f"-I{tmp_path}",
            f"-I{REPO_ROOT / 'src'}",
            str(cpp_path),
            "-lm",
            "-o",
            str(dut_exe),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    dut_out = subprocess.run([str(dut_exe)], capture_output=True, text=True, check=True)
    assert dut_out.stdout == ref_out.stdout, (dut_out.stdout, ref_out.stdout)


def test_m8a_save_static_locals_fno_automatic_and_data_storage_plan(tmp_path: Path) -> None:
    import shutil
    import subprocess
    from src.hir.semantic_plans import DynamicByteExtent, StaticByteExtent, StorageLifetime
    from src.passes.pipeline_def import create_full_pipeline

    src = REPO_ROOT / "tests" / "e2e_single" / "gap_branch_rebuild_save_data.F90"
    ctx, result, _ = _run_bound_pipeline(src, fail_fast=False)
    assert result.ok, result.diagnostics.errors()
    program = ctx.bound_program
    assert program is not None

    saved_names = set()
    data_init_names = set()
    for splan in program.storage:
        if not splan.members:
            continue
        eid = splan.members[0].entity
        name = program.names_for(eid)[0].emitted_name.lower()
        if splan.lifetime is StorageLifetime.SAVED:
            saved_names.add(name)
        if splan.initialization:
            data_init_names.add(name)

    assert {"attr_cnt", "init_cnt", "bare_cnt", "acc", "tgt", "k", "cbox"} <= saved_names
    assert {"mod_tbl", "arr", "mat", "cs", "pt1", "pt2", "cbox", "ptr", "bare_cnt", "acc"} <= data_init_names

    # Verify guarded TypeLayout and StoragePlan intersection for wide_box_t / narrow_box_t / cbox.
    from src.hir.guards import GuardArena, Proof
    assert ctx.guard_domain is not None
    arena = GuardArena.from_snapshot(ctx.guard_domain)
    cond_layouts = [
        ly
        for ly in program.layouts
        if ly.members
        and program.names_for(ly.type_id.defining_entity)[0].emitted_name.lower()
        in {"wide_box_t", "narrow_box_t"}
    ]
    assert len(cond_layouts) == 2
    assert {c.value for ly in cond_layouts for c in ly.size.cases} == {
        StaticByteExtent(4),
        StaticByteExtent(16),
    }
    assert {int(c.value) for ly in cond_layouts for c in ly.alignment.cases} == {4, 8}
    for cond_ly in cond_layouts:
        assert arena.satisfiable(cond_ly.size.missing) is Proof.NO
        assert arena.satisfiable(cond_ly.size.conflict) is Proof.NO

    cbox_plans = [
        sp
        for sp in program.storage
        if sp.members and program.names_for(sp.members[0].entity)[0].emitted_name.lower() == "cbox"
    ]
    assert len(cbox_plans) == 1
    assert {c.value for c in cbox_plans[0].byte_size.cases} == {StaticByteExtent(4), StaticByteExtent(16)}
    assert {int(c.value) for c in cbox_plans[0].alignment.cases} == {4, 8}

    # Verify unresolved/cyclic static layout fails cleanly instead of falling back to int_w.
    bad_f90 = tmp_path / "bad_layout.f90"
    bad_f90.write_text(
        """program bad_layout
  implicit none
  type :: self_ref_t
    type(self_ref_t) :: self_field
  end type self_ref_t
  type(self_ref_t) :: x
end program bad_layout
""",
        encoding="utf-8",
    )
    _, res_bad, _ = _run_bound_pipeline(bad_f90, fail_fast=False)
    assert not res_bad.ok, "cyclic static derived type layout must fail instead of falling back to int_w"

    bad_save_f90 = tmp_path / "bad_save_auto.f90"
    bad_save_f90.write_text(
        """subroutine s_bad(n)
  implicit none
  integer, intent(in) :: n
  integer, save :: bad_auto(n)
  bad_auto(1) = 1
end subroutine s_bad
""",
        encoding="utf-8",
    )
    _, res_bad_save, _ = _run_bound_pipeline(bad_save_f90, fail_fast=False)
    assert not res_bad_save.ok, "SAVE automatic array must fail storage layout instead of DynamicByteExtent"

    # Verify -fno-automatic (saveall=True) saves ordinary locals while keeping automatic arrays AUTOMATIC.
    auto_f90 = tmp_path / "auto_fno.f90"
    auto_f90.write_text(
        """subroutine s(n, outv)
  implicit none
  integer, intent(in) :: n
  integer, intent(out) :: outv
  integer :: local_c
  integer :: auto_arr(n)
  local_c = local_c + 1
  auto_arr(n) = local_c
  outv = auto_arr(n)
end subroutine
program p
  implicit none
  integer :: v
  call s(3, v)
  call s(3, v)
  print '(I0)', v
end program
""",
        encoding="utf-8",
    )
    preproc = _build_preproc_file_record(
        {"id": "auto_fno", "path": str(auto_f90), "flags": {}},
        [str(tmp_path)],
        "gfortran",
    )
    parsed = _parse_file_worker(preproc)
    assert parsed["status"] == "ok"
    ctx_auto = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": True,
    })
    res_auto = create_full_pipeline().run(ctx_auto, {"step": "parse", "files": [parsed]}, fail_fast=False)
    assert res_auto.ok, res_auto.diagnostics.errors()
    prog_auto = ctx_auto.bound_program
    assert prog_auto is not None
    lifetimes = {
        prog_auto.names_for(sp.members[0].entity)[0].emitted_name.lower(): sp.lifetime
        for sp in prog_auto.storage
        if sp.members
    }
    byte_sizes = {
        prog_auto.names_for(sp.members[0].entity)[0].emitted_name.lower(): [c.value for c in sp.byte_size.cases]
        for sp in prog_auto.storage
        if sp.members
    }
    assert lifetimes["local_c"] is StorageLifetime.SAVED
    assert lifetimes["auto_arr"] is StorageLifetime.AUTOMATIC
    assert byte_sizes["local_c"] == [StaticByteExtent(4)]
    assert byte_sizes["auto_arr"] == [DynamicByteExtent()]

    # Runtime parity vs gfortran for gap_branch_rebuild_save_data.F90
    gfortran = shutil.which("gfortran")
    gxx = shutil.which("g++")
    if gfortran is None or gxx is None:
        pytest.skip("gfortran or g++ not installed")
    ref_exe = tmp_path / "ref"
    subprocess.run([gfortran, str(src), "-o", str(ref_exe)], check=True, capture_output=True, text=True)
    ref_out = subprocess.run([str(ref_exe)], capture_output=True, text=True, check=True)
    cpp_path = tmp_path / "gap_branch_rebuild_save_data.cpp"
    h_path = tmp_path / "gap_branch_rebuild_save_data.h"
    cpp_path.write_text(ctx._emitted[str(src)]["cpp"], encoding="utf-8")
    h_path.write_text(ctx._emitted[str(src)]["h"], encoding="utf-8")
    dut_exe = tmp_path / "dut"
    subprocess.run(
        [
            gxx,
            "-std=c++17",
            "-O3",
            "-fno-strict-aliasing",
            "-DF2C_NO_BLAS",
            f"-I{tmp_path}",
            f"-I{REPO_ROOT / 'src'}",
            str(cpp_path),
            "-lm",
            "-o",
            str(dut_exe),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    dut_out = subprocess.run([str(dut_exe)], capture_output=True, text=True, check=True)
    assert dut_out.stdout == ref_out.stdout, (dut_out.stdout, ref_out.stdout)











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


def test_m5e_m7_wave3_chained_ptr_member_and_universal_extent(tmp_path: Path) -> None:
    """Verify chained pointer/polymorphic member access and .extent(d) in elemental calls."""
    import shutil
    import subprocess

    gxx = shutil.which("g++")
    if not gxx:
        pytest.skip("g++ not available")

    src = tmp_path / "wave3_gate.f90"
    src.write_text(
        """\
module wave3_mod
  implicit none
  type :: node
    integer :: val
    type(node), pointer :: next => null()
  end type node
contains
  elemental integer function inc1(x)
    integer, intent(in) :: x
    inc1 = x + 1
  end function inc1
end module wave3_mod

program main
  use wave3_mod
  implicit none
  type(node), target :: n1, n2
  integer, allocatable :: a(:), b(:)
  n2%val = 42
  n1%val = 10
  n1%next => n2
  allocate(a(3))
  a = [1, 2, 3]
  b = inc1(a)
  print *, n1%next%val, b(1), b(2), b(3)
end program main
""",
        encoding="utf-8",
    )
    ctx, res, _ = _run_bound_pipeline(src)
    assert res.ok, res.diagnostics.errors()
    cpp = ctx._emitted[str(src)]["cpp"]
    assert "->val" in cpp
    assert ".extent(0)" in cpp
    assert ".dims()" not in cpp

    cpp_path = tmp_path / "wave3_gate.cpp"
    h_path = tmp_path / "wave3_gate.h"
    cpp_path.write_text(cpp, encoding="utf-8")
    h_path.write_text(ctx._emitted[str(src)]["h"], encoding="utf-8")
    exe = tmp_path / "wave3_exe"
    subprocess.run(
        [
            gxx, "-std=c++17", "-O3", "-fno-strict-aliasing", "-DF2C_NO_BLAS",
            f"-I{tmp_path}", f"-I{REPO_ROOT / 'src'}", str(cpp_path), "-lm", "-o", str(exe),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    out = subprocess.run([str(exe)], capture_output=True, text=True, check=True)
    assert out.stdout.strip().split() == ["42", "2", "3", "4"]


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


def test_m8b_common_blockdata_equivalence_and_entry_shared_runtime(tmp_path: Path) -> None:
    """Verify M8.b COMMON, BLOCK DATA, EQUIVALENCE, and ENTRY shared locals against gfortran."""
    import shutil
    import subprocess

    src = tmp_path / "m8b_storage_assoc.f"
    src.write_text(
        """\
      block data bd
      common /cb/ n, x(4), ch
      integer n, k(4)
      real x
      character*4 ch
      equivalence (x(2), k(2))
      data n /7/, k(2) /123/, ch /"ABCD"/
      end

      block data
      common /cb2/ p, q
      integer p, q
      data p /42/, q /99/
      end

      integer function f_i(v)
      real f_r, v
      save acc
      integer acc, arr(2), brr(2)
      equivalence (arr(1), brr(2))
      data acc /10/
      acc = acc + int(v)
      arr(1) = acc
      f_i = brr(2)
      return
      entry f_r(v)
      f_r = v * 2.0
      return
      end

      subroutine bump()
      common /cb/ n2, y(4), s2
      common // z
      integer n2
      real y, z
      character*4 s2
      n2 = n2 + 1
      z = z + 1.0
      end

      program main
      common /cb/ n, x(4), ch
      common /cb2/ p, q
      common // bval
      integer n, k(4), p, q, a(3), b(2), iv, f_i
      real x, bval, rv, f_r
      character*4 ch
      equivalence (x(2), k(2)), (a(2), b(1)), (iv, rv)
      bval = 2.5
      a = (/10, 20, 30/)
      iv = 1065353216
      call bump()
      print *, n, k(2), ch, p, q, bval, b(1), b(2), rv
      print *, f_i(5.0), f_r(3.5), f_i(2.0)
      end
""",
        encoding="utf-8",
    )
    ctx, res, _ = _run_bound_pipeline(src)
    assert res.ok, res.diagnostics.errors()
    cpp_path = tmp_path / "m8b_storage_assoc.cpp"
    h_path = tmp_path / "m8b_storage_assoc.h"
    cpp_path.write_text(ctx._emitted[str(src)]["cpp"], encoding="utf-8")
    h_path.write_text(ctx._emitted[str(src)]["h"], encoding="utf-8")
    cpp_exe = tmp_path / "cpp_out"
    comp = subprocess.run(
        ["g++", "-std=c++17", "-I", str(REPO_ROOT / "src"), "-I", str(tmp_path), str(cpp_path), "-o", str(cpp_exe)],
        capture_output=True,
        text=True,
    )
    assert comp.returncode == 0, comp.stderr
    cpp_run = subprocess.run([str(cpp_exe)], capture_output=True, text=True, check=True)
    cpp_tokens = cpp_run.stdout.split()
    assert cpp_tokens[:9] == ["8", "123", "ABCD", "42", "99", "3.50000000", "20", "30", "1.00000000"]
    assert cpp_tokens[9:] == ["15", "7.00000000", "17"]

    if shutil.which("gfortran"):
        gf_exe = tmp_path / "gf_out"
        subprocess.run(["gfortran", str(src), "-o", str(gf_exe)], check=True)
        gf_run = subprocess.run([str(gf_exe)], capture_output=True, text=True, check=True)
        gf_tokens = gf_run.stdout.split()
        assert len(gf_tokens) == len(cpp_tokens)
        assert cpp_tokens[0:5] == gf_tokens[0:5]
        assert cpp_tokens[6:8] == gf_tokens[6:8]
        assert abs(float(cpp_tokens[5]) - float(gf_tokens[5])) < 1e-6
        assert abs(float(cpp_tokens[8]) - float(gf_tokens[8])) < 1e-6
        assert int(cpp_tokens[9]) == int(gf_tokens[9])
        assert abs(float(cpp_tokens[10]) - float(gf_tokens[10])) < 1e-6
        assert int(cpp_tokens[11]) == int(gf_tokens[11])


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


def test_m8c_cray_pointer_scalar_array_and_rebind_runtime(tmp_path: Path) -> None:
    """Verify M8.c Cray POINTER scalar/array/assumed-size, live rebind, and malloc/loc against gfortran."""
    import shutil
    import subprocess

    src = tmp_path / "m8c_cray.f"
    src.write_text(
        """\
      program main
      integer a(4), b(4), s1, s2
      integer aval(4), bval(*), sv
      integer*8 mp, ap
      integer mval(3)
      pointer (ap, aval)
      pointer (bp, bval)
      pointer (sp, sv)
      pointer (mp, mval)

      a = (/10, 20, 30, 40/)
      b = (/100, 200, 300, 400/)
      s1 = 7
      s2 = 99

      ap = loc(a)
      aval(2) = 25
      ap = loc(b)
      aval(3) = 305

      bp = loc(b)
      sp = loc(s1)
      sv = sv + 1
      sp = loc(s2)

      mp = malloc(12)
      mval(1) = 11
      mval(2) = 22
      mval(3) = 33

      print *, a(2), b(3), bval(4), s1, sv, mval(1), mval(2), mval(3)
      end
""",
        encoding="utf-8",
    )
    ctx, res, _ = _run_bound_pipeline(src)
    assert res.ok, res.diagnostics.errors()
    cpp_path = tmp_path / "m8c_cray.cpp"
    h_path = tmp_path / "m8c_cray.h"
    cpp_path.write_text(ctx._emitted[str(src)]["cpp"], encoding="utf-8")
    h_path.write_text(ctx._emitted[str(src)]["h"], encoding="utf-8")
    cpp_exe = tmp_path / "cpp_out"
    comp = subprocess.run(
        ["g++", "-std=c++17", "-I", str(REPO_ROOT / "src"), "-I", str(tmp_path), str(cpp_path), "-o", str(cpp_exe)],
        capture_output=True,
        text=True,
    )
    assert comp.returncode == 0, comp.stderr
    cpp_run = subprocess.run([str(cpp_exe)], capture_output=True, text=True, check=True)
    cpp_tokens = cpp_run.stdout.split()
    assert cpp_tokens == ["25", "305", "400", "8", "99", "11", "22", "33"]

    if shutil.which("gfortran"):
        gf_exe = tmp_path / "gf_out"
        subprocess.run(["gfortran", "-fcray-pointer", str(src), "-o", str(gf_exe)], check=True)
        gf_run = subprocess.run([str(gf_exe)], capture_output=True, text=True, check=True)
        assert cpp_tokens == gf_run.stdout.split()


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
    from src.hir.semantic_plans import NameKind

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


def test_m9a_full_io_format_internal_file_open_read_write_inquire_runtime(tmp_path: Path) -> None:
    """Verify M9.a FORMAT, internal file, OPEN/CLOSE/INQUIRE/REWIND/BACKSPACE/ENDFILE/FLUSH, and READ unit=5."""
    import shutil
    import subprocess

    src = tmp_path / "m9a_io.f90"
    src.write_text(
        """\
program main
  implicit none
  integer :: a, b, ios, l1, l2, u, iol
  character(len=32) :: buf, dynfmt
  logical :: ex, op
  a = 42
  b = 0
  dynfmt = '(I4)'
100 format('V=', I3)
  write(buf, 100) a
  read(buf(3:5), dynfmt) b
  inquire(iolength=iol) a, b

  open(newunit=u, status='scratch', form='formatted', iostat=ios)
  write(u, '(I5)') 111
  write(u, '(I5)') 222
  flush(u)
  rewind(u)
  read(u, *) l1
  read(u, *) l2
  backspace(u)
  read(u, *) l2
  read(u, *, iostat=ios) l1
  inquire(unit=u, exist=ex, opened=op)
  close(u)
  print *, trim(buf), b, iol, l1, l2, ex, op, (ios /= 0)
end program main
""",
        encoding="utf-8",
    )
    ctx, res, _ = _run_bound_pipeline(src)
    assert res.ok, res.diagnostics.errors()
    cpp_src = ctx._emitted[str(src)]["cpp"]
    cpp_path = tmp_path / "m9a_io.cpp"
    h_path = tmp_path / "m9a_io.h"
    cpp_path.write_text(cpp_src, encoding="utf-8")
    h_path.write_text(ctx._emitted[str(src)]["h"], encoding="utf-8")
    cpp_exe = tmp_path / "cpp_out"
    comp = subprocess.run(
        ["g++", "-std=c++17", "-I", str(REPO_ROOT / "src"), "-I", str(tmp_path), str(cpp_path), "-o", str(cpp_exe)],
        capture_output=True,
        text=True,
    )
    assert comp.returncode == 0, comp.stderr
    cpp_run = subprocess.run([str(cpp_exe)], capture_output=True, text=True, check=True)
    cpp_tokens = cpp_run.stdout.split()
    assert cpp_tokens == ["V=", "42", "42", "8", "111", "222", "T", "T", "T"]

    if shutil.which("gfortran"):
        gf_exe = tmp_path / "gf_out"
        subprocess.run(["gfortran", str(src), "-o", str(gf_exe)], check=True)
        gf_run = subprocess.run([str(gf_exe)], capture_output=True, text=True, check=True)
        assert cpp_tokens == gf_run.stdout.split()


def test_m9b_where_forall_do_concurrent_runtime(tmp_path: Path) -> None:
    """Verify M9.b WHERE/ELSEWHERE/nested WHERE, FORALL self-aliasing, and DO CONCURRENT vs gfortran."""
    import shutil
    import subprocess

    src = tmp_path / "m9b_loops.f90"
    src.write_text(
        """\
program main
  implicit none
  integer :: a(6), b(6), m(3, 3), i, j, s

  a = (/1, -2, 3, -4, 5, 0/)
  b = 0
  where (a > 0)
    b = a * 10
    where (a > 3)
      b = b + 1
    end where
  elsewhere (a < 0)
    b = -a
  elsewhere
    b = 99
  end where

  ! Aliasing RHS inside WHERE
  a = (/10, 20, 30, 40, 50, 60/)
  where (a >= 20)
    a = a(6:1:-1)
  end where

  ! FORALL with self-aliasing and mask
  forall (i = 2:5, b(i) > 0)
    b(i) = b(i - 1) + b(i + 1)
  end forall

  ! Multi-index FORALL + DO CONCURRENT
  m = 0
  forall (i = 1:3, j = 1:3, i == j)
    m(i, j) = i * 10
  end forall

  s = 0
  do concurrent (i = 1:3, j = 1:3, i /= j)
    s = s + i + j
  end do

  print *, b
  print *, a
  print *, m(1, 1), m(2, 2), m(3, 3), s
end program main
""",
        encoding="utf-8",
    )
    ctx, res, _ = _run_bound_pipeline(src)
    assert res.ok, res.diagnostics.errors()
    cpp_path = tmp_path / "m9b_loops.cpp"
    h_path = tmp_path / "m9b_loops.h"
    cpp_path.write_text(ctx._emitted[str(src)]["cpp"], encoding="utf-8")
    h_path.write_text(ctx._emitted[str(src)]["h"], encoding="utf-8")
    cpp_exe = tmp_path / "cpp_out"
    comp = subprocess.run(
        ["g++", "-std=c++17", "-I", str(REPO_ROOT / "src"), "-I", str(tmp_path), str(cpp_path), "-o", str(cpp_exe)],
        capture_output=True,
        text=True,
    )
    assert comp.returncode == 0, comp.stderr
    cpp_run = subprocess.run([str(cpp_exe)], capture_output=True, text=True, check=True)
    cpp_tokens = cpp_run.stdout.split()

    if shutil.which("gfortran"):
        gf_exe = tmp_path / "gf_out"
        subprocess.run(["gfortran", str(src), "-o", str(gf_exe)], check=True)
        gf_run = subprocess.run([str(gf_exe)], capture_output=True, text=True, check=True)
        assert cpp_tokens == gf_run.stdout.split()


def test_m9b_associate_assign_goto_enum_hollerith_runtime(tmp_path: Path) -> None:
    """Verify M9.b ASSOCIATE, ASSIGN/GOTO, ENUM, and Hollerith against gfortran."""
    import shutil
    import subprocess

    src = tmp_path / "m9b_misc.f90"
    src.write_text(
        """\
program main
  implicit none
  enum, bind(c)
    enumerator :: e_zero, e_one, e_ten = 10, e_eleven
  end enum
  integer :: x, arr(3), lbl, h_int, d_int
  real :: h_real
  character(len=4) :: h_chr
  data d_int /4HABCD/

  x = 5
  arr = (/1, 2, 3/)

  associate (ax => x, aval => (x + 1), ael => arr(2))
    ax = ax + aval
    ael = ael + 100
  end associate

  assign 100 to lbl
  goto lbl (100, 200)
100 continue
  assign 200 to lbl
  goto lbl
200 continue

  h_int = 4HWXYZ
  h_real = 4H1234
  h_chr = 4HMNOP
  print *, e_zero, e_one, e_ten, e_eleven
  print *, x, arr(2)
  print *, h_int == d_int, h_chr
end program main
""",
        encoding="utf-8",
    )
    ctx, res, _ = _run_bound_pipeline(src)
    assert res.ok, res.diagnostics.errors()
    cpp_path = tmp_path / "m9b_misc.cpp"
    h_path = tmp_path / "m9b_misc.h"
    cpp_path.write_text(ctx._emitted[str(src)]["cpp"], encoding="utf-8")
    h_path.write_text(ctx._emitted[str(src)]["h"], encoding="utf-8")
    cpp_exe = tmp_path / "cpp_out"
    comp = subprocess.run(
        ["g++", "-std=c++17", "-I", str(REPO_ROOT / "src"), "-I", str(tmp_path), str(cpp_path), "-o", str(cpp_exe)],
        capture_output=True,
        text=True,
    )
    assert comp.returncode == 0, comp.stderr
    cpp_run = subprocess.run([str(cpp_exe)], capture_output=True, text=True, check=True)
    cpp_tokens = cpp_run.stdout.split()

    if shutil.which("gfortran"):
        gf_exe = tmp_path / "gf_out"
        subprocess.run(["gfortran", str(src), "-o", str(gf_exe)], check=True)
        gf_run = subprocess.run([str(gf_exe)], capture_output=True, text=True, check=True)
        assert cpp_tokens == gf_run.stdout.split()


def test_m9b_select_rank_runtime(tmp_path: Path) -> None:
    """Verify M9.b SELECT RANK (rank 0, 1, 2, default) lowering and runtime execution."""
    import subprocess

    src = tmp_path / "m9b_rank.f90"
    src.write_text(
        """\
program main
  implicit none
  integer :: x, arr(3), mat(2, 2)
  x = 11
  arr = (/10, 102, 30/)
  mat = reshape((/10, 20, 30, 40/), (/2, 2/))

  select rank (s => x)
  rank (0)
    print *, 0, s
  rank default
    print *, -1
  end select

  select rank (s => arr)
  rank (1)
    print *, 1, s(2)
  rank (2)
    print *, 2
  rank default
    print *, -1
  end select

  select rank (s => mat)
  rank (1)
    print *, 1
  rank (2)
    print *, 2, s(2, 2)
  rank default
    print *, -1
  end select
end program main
""",
        encoding="utf-8",
    )
    ctx, res, _ = _run_bound_pipeline(src)
    assert res.ok, res.diagnostics.errors()
    cpp_path = tmp_path / "m9b_rank.cpp"
    h_path = tmp_path / "m9b_rank.h"
    cpp_path.write_text(ctx._emitted[str(src)]["cpp"], encoding="utf-8")
    h_path.write_text(ctx._emitted[str(src)]["h"], encoding="utf-8")
    cpp_exe = tmp_path / "cpp_out"
    comp = subprocess.run(
        ["g++", "-std=c++17", "-I", str(REPO_ROOT / "src"), "-I", str(tmp_path), str(cpp_path), "-o", str(cpp_exe)],
        capture_output=True,
        text=True,
    )
    assert comp.returncode == 0, comp.stderr
    cpp_run = subprocess.run([str(cpp_exe)], capture_output=True, text=True, check=True)
    assert cpp_run.stdout.split() == ["0", "11", "1", "102", "2", "40"]


def test_m9b_legacy_isolation() -> None:
    """Verify M9.b legacy passes are banned from post-seal consumers."""
    from src.passes.bound_validation import BoundValidationError, assert_no_legacy_post_seal_access

    for mod in (
        "src.passes.flow_analysis",
        "src.passes.char_to_hollerith",
        "src.passes.hollerith_resolve_pass",
    ):
        with pytest.raises(BoundValidationError):
            assert_no_legacy_post_seal_access(f"import {mod}\n")
