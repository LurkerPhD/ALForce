"""Unit tests for bounded choice segments in type, interface, and program files."""

from __future__ import annotations

import subprocess
from pathlib import Path

from src.passes.infrastructure import PassContext
from src.passes.pipeline_def import create_full_pipeline
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker

REPO_ROOT = Path(__file__).resolve().parents[2]


def _run_pipeline(paths: list[Path]) -> tuple[PassContext, object]:
    files = []
    for path in paths:
        preproc = _build_preproc_file_record(
            {"id": path.stem, "path": str(path), "flags": {}},
            [str(path.parent)],
            "gfortran",
        )
        parsed = _parse_file_worker(preproc)
        assert parsed["status"] == "ok", parsed.get("errors")
        files.append(parsed)
    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": files}, fail_fast=False)
    return ctx, res


def _syntax_check(tmp_path: Path, cpp_path: Path) -> None:
    proc = subprocess.run(
        [
            "g++",
            "-fsyntax-only",
            "-std=c++17",
            f"-I{tmp_path}",
            f"-I{REPO_ROOT / 'src'}",
            str(cpp_path),
        ],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr


def test_guarded_type_final_consecutive_interface_choices_and_nested_1arm_unit(tmp_path: Path) -> None:
    src = tmp_path / "m_mod.F90"
    src.write_text(
        "module m_mod\n"
        "  implicit none\n"
        "  type :: err_t\n"
        "    integer :: stat = 0\n"
        "#ifdef EXTRA_COMP\n"
        "    integer :: extra = 1\n"
        "#endif\n"
        "  contains\n"
        "#ifndef BROKEN_FINAL\n"
        "    final :: destroy_t\n"
        "#endif\n"
        "  end type err_t\n"
        "  interface check\n"
        "    module procedure :: check_i\n"
        "#if WITH_XDP\n"
        "    module procedure :: check_xdp\n"
        "#endif\n"
        "#if WITH_QP\n"
        "    module procedure :: check_qp\n"
        "#endif\n"
        "  end interface check\n"
        "contains\n"
        "  subroutine destroy_t(self)\n"
        "    type(err_t), intent(inout) :: self\n"
        "    self%stat = 0\n"
        "  end subroutine destroy_t\n"
        "  subroutine check_i(x)\n"
        "    integer, intent(in) :: x\n"
        "  end subroutine check_i\n"
        "#if WITH_XDP\n"
        "  elemental function check_xdp(val) result(res)\n"
        "#if WITH_IEEE_IS_NAN\n"
        "    use, intrinsic :: ieee_arithmetic, only : ieee_is_nan\n"
        "#endif\n"
        "    real(8), intent(in) :: val\n"
        "    logical :: res\n"
        "#if WITH_IEEE_IS_NAN\n"
        "    res = ieee_is_nan(val)\n"
        "#else\n"
        "    res = (val /= val)\n"
        "#endif\n"
        "  end function check_xdp\n"
        "#endif\n"
        "#if WITH_QP\n"
        "  subroutine check_qp(x)\n"
        "    real(8), intent(in) :: x\n"
        "  end subroutine check_qp\n"
        "#endif\n"
        "  subroutine use_err()\n"
        "    type(err_t) :: e\n"
        "    e%stat = 2\n"
        "  end subroutine use_err\n"
        "end module m_mod\n",
        encoding="utf-8",
    )
    ctx, res = _run_pipeline([src])
    assert res.ok, [f"{d.code}:{d.message}" for d in res.diagnostics.errors()]
    emitted = ctx._emitted[str(src)]
    if emitted.get("h"):
        (tmp_path / "m_mod.h").write_text(emitted["h"], encoding="utf-8")
    cpp_text = emitted["cpp"]
    assert "BROKEN_FINAL" in cpp_text
    assert "f2c_i4 extra = 1;" in emitted.get("h", "")
    cpp_path = tmp_path / "m_mod.cpp"
    cpp_path.write_text(cpp_text, encoding="utf-8")
    _syntax_check(tmp_path, cpp_path)


def test_interface_followed_by_ifdef_interface_and_guarded_bind_c_proc(tmp_path: Path) -> None:
    src = tmp_path / "m_str.F90"
    src.write_text(
        "module m_str\n"
        "  use, intrinsic :: iso_c_binding, only: c_float, c_double, c_ptr\n"
        "#ifdef REAL128\n"
        "  use, intrinsic :: iso_c_binding, only: c_long_double\n"
        "#endif\n"
        "  implicit none\n"
        "  interface to_uni\n"
        "    module procedure a_proc\n"
        "  end interface\n"
        "#ifdef USE_UCS4\n"
        "  interface operator(//)\n"
        "    module procedure join_a\n"
        "  end interface\n"
        "  public :: operator(//)\n"
        "#endif\n"
        "contains\n"
        "  subroutine a_proc()\n"
        "  end subroutine a_proc\n"
        "  function join_a(a, b) result(r)\n"
        "    integer, intent(in) :: a, b\n"
        "    integer :: r\n"
        "    r = a + b\n"
        "  end function join_a\n"
        "  subroutine wrap_c(x)\n"
        "    real(c_double), intent(out) :: x\n"
        "    interface\n"
        "      function c_f(p) result(d) bind(C, name=\"c_f\")\n"
        "        import\n"
        "        type(c_ptr), intent(inout) :: p\n"
        "        real(c_float) :: d\n"
        "      end function c_f\n"
        "#ifdef REAL128\n"
        "      function c_ld(p) result(d) bind(C, name=\"c_ld\")\n"
        "        import\n"
        "        type(c_ptr), intent(inout) :: p\n"
        "        real(c_long_double) :: d\n"
        "      end function c_ld\n"
        "#endif\n"
        "    end interface\n"
        "    x = 0.0_c_double\n"
        "  end subroutine wrap_c\n"
        "end module m_str\n"
        "#ifndef INTEGRATED_TESTS\n"
        "program p_driver\n"
        "  use m_str\n"
        "  call a_proc()\n"
        "end program p_driver\n"
        "#endif\n",
        encoding="utf-8",
    )
    ctx, res = _run_pipeline([src])
    assert res.ok, [f"{d.code}:{d.message}" for d in res.diagnostics.errors()]
    emitted = ctx._emitted[str(src)]
    if emitted.get("h"):
        (tmp_path / "m_str.h").write_text(emitted["h"], encoding="utf-8")
    cpp_path = tmp_path / "m_str.cpp"
    cpp_path.write_text(emitted["cpp"], encoding="utf-8")
    _syntax_check(tmp_path, cpp_path)
