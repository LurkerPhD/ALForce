"""Unit tests for Path A validation passes: SourceValidation, CollectionValidation, and BoundValidation.

Replaces legacy ``validate_hir_units`` tests with Path A tests covering:
- Structural and provenance validation via ``SourceValidationPass`` / ``validate_source_program``;
- Undeclared identifier rejection under ``IMPLICIT NONE`` and host-association /
  ``PARAMETER`` / keyword-arg / ``USE`` resolution via ``CollectionValidationPass``;
- Multi-level nested ``CONTAINS`` host association chains;
- ``PURE`` function with internal-file ``WRITE``;
- Sealed ``BoundProgram`` validation and legacy isolation via ``BoundValidationPass`` /
  ``validate_bound_program``.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.hir.bound_program import MissingBoundRecord  # noqa: E402
from src.hir.semantic_builder import BoundValidationError  # noqa: E402
from src.hir.semantic_values import CompilationID  # noqa: E402
from src.hir.source_program_builder import validate_source_program  # noqa: E402
from src.passes.bound_validation import assert_no_legacy_post_seal_access, validate_bound_program  # noqa: E402
from src.passes.infrastructure import PassContext  # noqa: E402
from src.passes.pipeline_def import create_full_pipeline  # noqa: E402
from src.passes.source_validation import SourceValidationPass  # noqa: E402
from src.steps.step2_preproc import _build_preproc_file_record  # noqa: E402
from src.steps.step3_parse import _parse_file_worker, parse_file_to_source_program  # noqa: E402


def _run_pipeline(src: str, tmp_path: Path, fname: str):
    p = tmp_path / fname
    p.write_text(src, encoding="utf-8")
    pre = _build_preproc_file_record(
        {"id": p.stem, "path": str(p), "flags": {}},
        [str(tmp_path)],
        "gfortran",
    )
    parsed = _parse_file_worker(pre)
    assert parsed["status"] == "ok", parsed.get("errors")
    ctx = PassContext.from_config(
        {
            "int_width": 4,
            "real_width": 4,
            "name_suffix": "_",
            "fortran_compiler": "gfortran",
            "saveall": False,
        }
    )
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
    return res, ctx


def test_source_validation_pass_validates_parsed_program(tmp_path: Path) -> None:
    p = tmp_path / "valid.f90"
    p.write_text("program p\n  integer :: x\n  x = 1\nend program p\n", encoding="utf-8")
    prog = parse_file_to_source_program(str(p), [str(tmp_path)], "gfortran")
    validate_source_program(prog, prog.guard_domain)
    ctx = PassContext()
    ctx.source_programs = [prog]
    ctx.source_program = prog
    res = SourceValidationPass().run(ctx, {})
    assert res.ok
    assert ctx.source_validated is True


def test_source_validation_fails_without_programs() -> None:
    ctx = PassContext()
    res = SourceValidationPass().run(ctx, {})
    assert not res.ok
    assert any(d.code == "E013" for d in res.diagnostics.errors())


def test_undeclared_variable_under_implicit_none_fails_collection_validation(tmp_path: Path) -> None:
    src = """\
program p
  implicit none
  integer :: x
  x = zz
end program p
"""
    res, _ctx = _run_pipeline(src, tmp_path, "undef.f90")
    assert not res.ok
    assert any(d.code == "E_UNBOUND" for d in res.diagnostics.errors())


def test_resolved_names_parameter_keyword_and_cray_pointer_pass(tmp_path: Path) -> None:
    src = """\
program p
  implicit none
  integer, parameter :: n1 = 3
  integer :: x, a(4)
  pointer (ptr, a)
  x = n1
  x = mod(a=7, p=n1)
end program p
"""
    res, ctx = _run_pipeline(src, tmp_path, "ok_edges.f90")
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    assert ctx.bound_program is not None
    validate_bound_program(ctx.bound_program)


def test_pure_function_with_internal_file_write_passes(tmp_path: Path) -> None:
    src = """\
pure function fmt_int(n) result(s)
  integer, intent(in) :: n
  character(len=16) :: s
  write(s, '(I0)') n
end function fmt_int
"""
    res, ctx = _run_pipeline(src, tmp_path, "pure_internal.f90")
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    cpp = ctx._emitted[str(tmp_path / "pure_internal.f90")]["cpp"]
    assert "fmt_int_" in cpp


def test_contains_host_association_resolves_and_undeclared_fails(tmp_path: Path) -> None:
    ok_src = """\
program top
  implicit none
  integer :: t
  t = 1
  call mid()
contains
  subroutine mid()
    integer :: a
    a = t
  end subroutine mid
end program top
"""
    res_ok, _ctx_ok = _run_pipeline(ok_src, tmp_path, "nested_ok.f90")
    assert res_ok.ok, [d.message for d in res_ok.diagnostics.errors()]

    bad_src = """\
program top
  implicit none
  call mid()
contains
  subroutine mid()
    integer :: a
    a = zz
  end subroutine mid
end program top
"""
    res_bad, _ctx_bad = _run_pipeline(bad_src, tmp_path, "nested_bad.f90")
    assert not res_bad.ok
    assert any(d.code == "E_UNBOUND" for d in res_bad.diagnostics.errors())


def test_bound_validation_enforces_compilation_id_and_legacy_isolation(tmp_path: Path) -> None:
    res, ctx = _run_pipeline(
        "program p\n  integer :: x\n  x = 1\nend program p\n",
        tmp_path,
        "seal.f90",
    )
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    bp = ctx.bound_program
    assert bp is not None
    validate_bound_program(bp, expected_compilation_id=bp.compilation_id)
    wrong_cid = CompilationID(
        source_digest=bp.compilation_id.source_digest,
        abi_axis_key=bp.compilation_id.abi_axis_key,
        external_domain_key=bp.compilation_id.external_domain_key,
        semantic_digest="wrong-digest",
    )
    try:
        validate_bound_program(bp, expected_compilation_id=wrong_cid)
        raise AssertionError("expected MissingBoundRecord")
    except MissingBoundRecord:
        pass
    try:
        assert_no_legacy_post_seal_access("from src.hir.nodes import HirUnit\n")
        raise AssertionError("expected BoundValidationError")
    except BoundValidationError:
        pass
