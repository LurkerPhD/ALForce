"""Regression test for deferred type-bound GENERIC resolution on abstract types."""

from __future__ import annotations

from pathlib import Path

from src.passes.infrastructure import PassContext
from src.passes.pipeline_def import create_full_pipeline
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker


def test_deferred_tbp_generic_dispatches_to_matching_abstract_interface(tmp_path: Path) -> None:
    src = """\
module abc_m
  implicit none
  type, abstract :: abstract_lexer
  contains
    generic :: extract => extract_str, extract_int
    procedure(extract_str), deferred :: extract_str
    procedure(extract_int), deferred :: extract_int
  end type abstract_lexer

  abstract interface
    subroutine extract_str(self, s)
      import :: abstract_lexer
      class(abstract_lexer), intent(in) :: self
      character(:), allocatable, intent(out) :: s
    end subroutine extract_str

    subroutine extract_int(self, val)
      import :: abstract_lexer
      class(abstract_lexer), intent(in) :: self
      integer, intent(out) :: val
    end subroutine extract_int
  end interface
end module abc_m

module use_m
  use abc_m, only : abstract_lexer
  implicit none
contains
  subroutine run(lexer)
    class(abstract_lexer), intent(inout) :: lexer
    character(:), allocatable :: s
    integer :: n
    call lexer%extract(s)
    call lexer%extract(n)
  end subroutine run
end module use_m
"""
    p = tmp_path / "abc_m.f90"
    p.write_text(src, encoding="utf-8")
    pre = _build_preproc_file_record(
        {"id": p.stem, "path": str(p), "flags": {}},
        [str(tmp_path)],
        "gfortran",
    )
    parsed = _parse_file_worker(pre)
    assert parsed["status"] == "ok", parsed.get("errors")

    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
    })
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
    assert res.ok, [(d.code, d.message) for d in res.diagnostics.errors()]
    cpp = ctx._emitted[str(p)]["cpp"]
    assert "extract_str" in cpp
    assert "extract_int" in cpp


def test_select_type_binds_selector_by_reference(tmp_path: Path) -> None:
    src = """\
module sel_m
  implicit none
  type :: base_t
  end type base_t
  type, extends(base_t) :: int_t
    integer :: raw = 0
  end type int_t
contains
  function get_ptr(val) result(ptr)
    class(base_t), target, intent(in) :: val
    integer, pointer :: ptr
    nullify(ptr)
    select type (val)
    type is (int_t)
      ptr => val%raw
    end select
  end function get_ptr
end module sel_m
"""
    p = tmp_path / "sel_m.f90"
    p.write_text(src, encoding="utf-8")
    pre = _build_preproc_file_record(
        {"id": p.stem, "path": str(p), "flags": {}},
        [str(tmp_path)],
        "gfortran",
    )
    parsed = _parse_file_worker(pre)
    assert parsed["status"] == "ok", parsed.get("errors")

    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
    })
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
    assert res.ok, [(d.code, d.message) for d in res.diagnostics.errors()]
    cpp = ctx._emitted[str(p)]["cpp"]
    assert "auto &&_f2c_dynsel_" in cpp
    assert "auto _f2c_dynsel_" not in cpp


def test_select_type_pointer_assign_respects_non_ptr_shadows(tmp_path: Path) -> None:
    src = """\
module sel_ptr_m
  implicit none
  type :: base_t
  end type base_t
  type, extends(base_t) :: sub_t
    integer :: raw = 0
  end type sub_t
contains
  function cast_sub(tmp) result(ptr)
    class(base_t), pointer, intent(in) :: tmp
    type(sub_t), pointer :: ptr
    nullify(ptr)
    select type (tmp)
    type is (sub_t)
      ptr => tmp
    end select
  end function cast_sub
end module sel_ptr_m
"""
    p = tmp_path / "sel_ptr_m.f90"
    p.write_text(src, encoding="utf-8")
    pre = _build_preproc_file_record(
        {"id": p.stem, "path": str(p), "flags": {}},
        [str(tmp_path)],
        "gfortran",
    )
    parsed = _parse_file_worker(pre)
    assert parsed["status"] == "ok", parsed.get("errors")

    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
    })
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
    assert res.ok, [(d.code, d.message) for d in res.diagnostics.errors()]
    cpp = ctx._emitted[str(p)]["cpp"]
    assert "ptr = &tmp;" in cpp
    assert "ptr.bind_ptr(tmp);" not in cpp


def test_elemental_call_unwraps_scalar_poly_actual_for_non_poly_dummy(tmp_path: Path) -> None:
    src = """\
module elem_poly_m
  implicit none
  type :: t
    integer :: x = 1
  end type t
contains
  elemental logical function match(obj, ch)
    type(t), intent(in) :: obj
    character(len=1), intent(in) :: ch
    match = (obj%x > 0 .and. ch == "a")
  end function match

  logical function check(obj)
    class(t), intent(in) :: obj
    check = any(match(obj, ["a", "b"]))
  end function check
end module elem_poly_m
"""
    p = tmp_path / "elem_poly_m.f90"
    p.write_text(src, encoding="utf-8")
    pre = _build_preproc_file_record(
        {"id": p.stem, "path": str(p), "flags": {}},
        [str(tmp_path)],
        "gfortran",
    )
    parsed = _parse_file_worker(pre)
    assert parsed["status"] == "ok", parsed.get("errors")

    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
    })
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
    assert res.ok, [(d.code, d.message) for d in res.diagnostics.errors()]
    cpp = ctx._emitted[str(p)]["cpp"]
    assert "*(_f2c_el_s0.ptr())" in cpp


def test_utf8_character_literal_passes_byte_length(tmp_path: Path) -> None:
    src = """\
module utf8_lit_m
  implicit none
contains
  subroutine sink(s)
    character(len=*), intent(in) :: s
  end subroutine sink

  subroutine caller()
    call sink("δ")
  end subroutine caller
end module utf8_lit_m
"""
    p = tmp_path / "utf8_lit_m.f90"
    p.write_text(src, encoding="utf-8")
    pre = _build_preproc_file_record(
        {"id": p.stem, "path": str(p), "flags": {}},
        [str(tmp_path)],
        "gfortran",
    )
    parsed = _parse_file_worker(pre)
    assert parsed["status"] == "ok", parsed.get("errors")

    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
    })
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
    assert res.ok, [(d.code, d.message) for d in res.diagnostics.errors()]
    cpp = ctx._emitted[str(p)]["cpp"]
    assert 'f2c::abi_call(F2C_ABI_MODULE(utf8_lit_m, sink), "δ")' in cpp
