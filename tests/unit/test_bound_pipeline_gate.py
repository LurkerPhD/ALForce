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
    assert any("[R3]" in d.message for d in r2.diagnostics.errors())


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
        (
            "allocatable_attr.f90",
            "program alloc_p\n"
            "  integer, allocatable :: a(:)\n"
            "end program alloc_p\n",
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





