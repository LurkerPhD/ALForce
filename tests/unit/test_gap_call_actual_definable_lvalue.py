"""Tests for preserving lvalue reference return on definable call actual IIFEs.

Provenance:
  - benchmark/016-json-fortran/json-fortran/test/jf_test_12.F90 (get_3D_from_array)

Root cause:
  _call_slot._eval_actual_expression() calls lower_bound_expr() without
  forwarding is_lhs for definable non-section by-reference call actuals.
  When an array element actual has macro-guarded subscripts (e.g. INT8/16/32/64
  parameters), _expr_call wraps the reference in CppIifeExpr with no return type,
  which deduces by value in C++17. f2c_arg() then passes the address of a
  temporary copy to the INTENT(OUT) callee, leaving the caller's array unchanged.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_source_file

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_definable_call_actual_with_guarded_subscripts_keeps_lvalue_ref(
    tmp_path: Path,
) -> None:
    src = tmp_path / "gap_call_actual_definable_lvalue.F90"
    src.write_text(
        "module m_kinds_and_set\n"
        "  use, intrinsic :: iso_fortran_env\n"
        "  implicit none\n"
        "#ifdef INT8\n"
        "  integer, parameter :: IK = int8\n"
        "#elif INT16\n"
        "  integer, parameter :: IK = int16\n"
        "#elif INT32\n"
        "  integer, parameter :: IK = int32\n"
        "#elif INT64\n"
        "  integer, parameter :: IK = int64\n"
        "#else\n"
        "  integer, parameter :: IK = int32\n"
        "#endif\n"
        "#ifdef REAL32\n"
        "  integer, parameter :: RK = real32\n"
        "#elif REAL64\n"
        "  integer, parameter :: RK = real64\n"
        "#else\n"
        "  integer, parameter :: RK = real64\n"
        "#endif\n"
        "contains\n"
        "  subroutine set_val(v)\n"
        "    real(RK), intent(out) :: v\n"
        "    v = 42.0_RK\n"
        "  end subroutine set_val\n"
        "end module m_kinds_and_set\n"
        "program main\n"
        "  use m_kinds_and_set\n"
        "  implicit none\n"
        "  integer(IK), parameter :: n = 4\n"
        "  real(RK) :: arr(n)\n"
        "  integer(IK) :: i\n"
        "  arr = 0.0_RK\n"
        "  do i = 1_IK, n\n"
        "    call set_val(arr(mod(i - 1_IK, n) + 1_IK))\n"
        "  end do\n"
        "  if (.not. all(arr == 42.0_RK)) error stop 1\n"
        "end program main\n",
        encoding="utf-8",
    )

    parsed = parse_source_file(src)
    assert parsed["status"] == "ok", parsed.get("errors")
    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
    assert res.ok, [(d.code, d.message) for d in res.diagnostics.errors()]

    emitted = ctx._emitted[str(src)]
    h_text = emitted["h"]
    cpp_text = emitted["cpp"]
    (tmp_path / f"{src.stem}.h").write_text(h_text, encoding="utf-8")
    cpp = tmp_path / f"{src.stem}.cpp"
    cpp.write_text(cpp_text, encoding="utf-8")

    # Any IIFE lambda wrapping the definable arr(...) call actual must return decltype(auto).
    main_text = cpp_text.split("void MAIN__()", 1)[1]
    if "f2c_arg([&]()" in main_text or "f2c_arg([&](" in main_text:
        assert "f2c_arg([&]() -> decltype(auto)" in main_text, main_text

    for defines in ([], ["-DINT64"], ["-DREAL32"]):
        tag = "_".join(d.lstrip("-") for d in defines) or "default"
        exe = tmp_path / f"gap_call_actual_definable_lvalue_{tag}"
        compile_res = subprocess.run(
            [
                "g++", "-std=c++17",
                f"-I{tmp_path}",
                f"-I{REPO_ROOT / 'src' / 'alforce'}",
                *defines,
                str(cpp),
                "-o", str(exe),
            ],
            capture_output=True,
            text=True,
        )
        assert compile_res.returncode == 0, (
            f"g++ failed for {defines}:\n{compile_res.stderr}\n{cpp_text}"
        )
        run_res = subprocess.run([str(exe)], capture_output=True, text=True)
        assert run_res.returncode == 0, (
            f"binary failed for {defines} (rc={run_res.returncode}):\n{run_res.stderr}"
        )
