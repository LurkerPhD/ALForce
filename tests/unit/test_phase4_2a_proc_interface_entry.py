"""Unit tests for Phase 4.2a procedure, interface, ENTRY, and BIND(C) contracts."""

from __future__ import annotations

from pathlib import Path

from src.passes.infrastructure import PassContext
from src.passes.pipeline_def import create_full_pipeline
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker


def _convert_sources(
    tmp_path: Path,
    files: list[tuple[str, str]],
    *,
    int_width: int = 4,
    real_width: int = 4,
) -> tuple[bool, list[tuple[str, str]], dict[str, str]]:
    parsed_files: list[dict] = []
    paths: list[Path] = []
    for filename, source in files:
        src = tmp_path / filename
        src.write_text(source, encoding="utf-8")
        pre = _build_preproc_file_record(
            {"id": src.stem, "path": str(src), "flags": {}},
            [str(tmp_path)],
            "gfortran",
        )
        parsed = _parse_file_worker(pre)
        assert parsed["status"] == "ok", parsed.get("errors")
        parsed_files.append(parsed)
        paths.append(src)
    ctx = PassContext.from_config(
        {
            "int_width": int_width,
            "real_width": real_width,
            "name_suffix": "_",
            "fortran_compiler": "gfortran",
            "saveall": False,
        }
    )
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": parsed_files}, fail_fast=False)
    errs = [(d.code, d.message) for d in res.diagnostics.errors()]
    cpp_by_name: dict[str, str] = {}
    if ctx._emitted:
        for p in paths:
            if str(p) in ctx._emitted:
                cpp_by_name[p.name] = ctx._emitted[str(p)]["cpp"]
    return res.ok, errs, cpp_by_name


def test_internal_proc_actual_uses_proc_address_and_scope(tmp_path: Path) -> None:
    """Internal procedures passed as arguments use f2c::proc_address with host f2c::proc_scope."""
    ok, errs, cpps = _convert_sources(
        tmp_path,
        [
            (
                "internal_cb.f90",
                """\
subroutine apply_cb(cb, out_v)
  interface
    integer function cb(x)
      integer, intent(in) :: x
    end function cb
  end interface
  integer, intent(out) :: out_v
  out_v = cb(5)
end subroutine apply_cb

program p
  implicit none
  integer :: bias, res
  bias = 10
  call driver(res)
  if (res /= 15) stop 1
contains
  integer function add_bias(x)
    integer, intent(in) :: x
    add_bias = x + bias
  end function add_bias
  subroutine driver(r)
    integer, intent(out) :: r
    call apply_cb(add_bias, r)
  end subroutine driver
end program p
""",
            )
        ],
    )
    assert ok, errs
    cpp = cpps["internal_cb.f90"]
    assert "f2c::proc_scope" in cpp
    assert "f2c::proc_address(add_bias)" in cpp
    assert cpp.index("add_bias = [&]") < cpp.index("driver = [&]")


def test_percent_val_unwrapped_to_by_value(tmp_path: Path) -> None:
    """%VAL(expr) unwraps the value argument and passes by value even for reference interfaces."""
    ok, errs, cpps = _convert_sources(
        tmp_path,
        [
            (
                "pct_val.f90",
                """\
subroutine take_val(nx)
  integer, value :: nx
  if (nx /= 10) stop 1
end subroutine take_val

program p
  implicit none
  interface
    subroutine take_val(nx)
      integer, value :: nx
    end subroutine take_val
  end interface
  integer :: n
  n = 10
  call take_val(%val(n))
end program p
""",
            )
        ],
    )
    assert ok, errs
    cpp = cpps["pct_val.f90"]
    assert "take_val_(void*);" not in cpp
    assert "static_cast<f2c_i4>(n)" in cpp


def test_generic_dummy_array_result_and_spec_locals(tmp_path: Path) -> None:
    """Generic dummy procedure with array result and callee-local automatic arrays in spec exprs."""
    ok, errs, cpps = _convert_sources(
        tmp_path,
        [
            (
                "spec_dummy_arr.f90",
                """\
module m_spec
  implicit none
contains
  function tricky(str, ugly)
    character(*), intent(in) :: str
    integer :: ia_loc(len(str))
    interface yoagly
      function ugly(n)
        integer, intent(in) :: n
        real :: ugly(3*n + 2)
      end function ugly
    end interface yoagly
    logical :: la(size(yoagly(size(ia_loc))))
    character(len(str) + size(la)) :: tricky
    tricky = 'ok'
  end function tricky
end module m_spec

module m_real
  implicit none
contains
  function real_ugly(n)
    integer, intent(in) :: n
    real :: real_ugly(3*n + 2)
    real_ugly = 1.0
  end function real_ugly
end module m_real

program p
  use m_spec
  use m_real
  implicit none
  character(20) :: s
  s = tricky('abcde', real_ugly)
end program p
""",
            )
        ],
    )
    assert ok, errs
    cpp = cpps["spec_dummy_arr.f90"]
    assert "_f2c_spec_loc_ia_loc" in cpp
    assert "_f2c_spec_loc_la" in cpp
    assert "f2c::retbuf(" in cpp


def test_submodule_generic_and_entry_int8_resolution(tmp_path: Path) -> None:
    """Submodule MODULE PROCEDURE resolves generic calls and ENTRY resolves at -i 8."""
    ok, errs, cpps = _convert_sources(
        tmp_path,
        [
            (
                "submod_entry_i8.f90",
                """\
module base_mod
  interface gen_f
    subroutine f_spec(g, k)
      interface
        integer function g(z)
          integer, intent(in) :: z
        end function g
      end interface
      integer, intent(in) :: k
    end subroutine f_spec
    module subroutine mod_sub(i)
      integer, intent(in) :: i
    end subroutine mod_sub
  end interface gen_f
  interface bar
    module procedure k_ent
  end interface bar
contains
  integer function j_ent()
    j_ent = 1
    return
  entry k_ent(n)
    k_ent = n + 1
  end function j_ent
end module base_mod

submodule (base_mod) sub_mod
contains
  module procedure mod_sub
    if (i <= 0) stop 1
  end procedure mod_sub
end submodule sub_mod

subroutine f_spec(g, k)
  interface
    integer function g(z)
      integer, intent(in) :: z
    end function g
  end interface
  integer, intent(in) :: k
  if (g(k) == 0) stop 3
end subroutine f_spec

program p
  use base_mod
  implicit none
  call gen_f(7)
  if (bar(99) /= 100) stop 2
end program p
""",
            )
        ],
        int_width=8,
        real_width=8,
    )
    assert ok, errs
    cpp = cpps["submod_entry_i8.f90"]
    assert "F2C_ABI_MODULE(base_mod, k_ent)(" in cpp
    assert "bar_(" not in cpp


def test_cross_file_subroutine_called_as_function(tmp_path: Path) -> None:
    """Calling a cross-file SUBROUTINE ENTRY as a function lowers via a zero-returning IIFE."""
    ok, errs, cpps = _convert_sources(
        tmp_path,
        [
            (
                "callee_sub.f",
                """\
      subroutine dummy_s
      integer n(1)
      entry facsf_s(i)
      i = i + 1
      return
      end
""",
            ),
            (
                "caller_fn.f",
                """\
      program p
      integer arg, res
      arg = 41
      res = facsf_s(arg)
      end
""",
            ),
        ],
    )
    assert ok, errs
    caller_cpp = cpps["caller_fn.f"]
    assert "F2C_ABI_PROC(facsf_s)(" in caller_cpp
    assert "return static_cast<" in caller_cpp
    assert "(0);" in caller_cpp


def test_module_farrs_implied_do_initializer(tmp_path: Path) -> None:
    """Module farrs explicit-shape array with runtime ImpliedDo initializer initializes in TU init."""
    ok, errs, cpps = _convert_sources(
        tmp_path,
        [
            (
                "mod_farrs_ido.f90",
                """\
module mod_arr_init
  implicit none
  real :: vals(5) = [(real(i), i = 1, 5)]
end module mod_arr_init

program p
  use mod_arr_init
  implicit none
  if (int(vals(5)) /= 5) stop 1
end program p
""",
            )
        ],
    )
    assert ok, errs
    cpp = cpps["mod_farrs_ido.f90"]
    assert "_f2c_tu_data_init_" in cpp
    assert "f2c::ac_values<f2c_r4>" in cpp
