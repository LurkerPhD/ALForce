"""Targeted regression unit tests for fixes surfaced during json-fortran conversion."""

from __future__ import annotations

from pathlib import Path

from src.passes.infrastructure import PassContext
from src.passes.pipeline_def import create_full_pipeline
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker


def _transpile_f90(tmp_path: Path, stem: str, src: str) -> tuple[str, str]:
    p = tmp_path / f"{stem}.F90"
    p.write_text(src, encoding="utf-8")
    pre = _build_preproc_file_record(
        {"id": stem, "path": str(p), "flags": {}},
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
    emitted = ctx._emitted[str(p)]
    return str(emitted["cpp"]), str(emitted.get("hpp") or emitted.get("h") or "")


def test_guarded_integer_binary_op_does_not_truncate_default_arm(tmp_path: Path) -> None:
    src = """\
module m_int_guard
  use iso_fortran_env, only: int8, int16, int32
  implicit none
#ifdef INT8
  integer, parameter :: IK = int8
#elif INT16
  integer, parameter :: IK = int16
#else
  integer, parameter :: IK = int32
#endif
contains
  function add_ik(a, b) result(r)
    integer(IK), intent(in) :: a, b
    integer(IK) :: r
    r = a + b
  end function add_ik
end module m_int_guard
"""
    cpp, _ = _transpile_f90(tmp_path, "m_int_guard", src)
    assert "return a + b;" in cpp
    assert "r = [&]()" in cpp or "#ifdef INT8" in cpp


def test_non_definable_char_view_no_copy_vs_fortran_char(tmp_path: Path) -> None:
    src = """\
module m_char_copy
  implicit none
  type :: t_box
  contains
    procedure :: accept
  end type t_box
contains
  subroutine accept(me, x)
    class(t_box), intent(in) :: me
    character(len=*), intent(in) :: x
  end subroutine accept

  subroutine caller(me, s_view, s_alloc)
    class(t_box), intent(in) :: me
    character(len=*), intent(in) :: s_view
    character(len=:), allocatable, intent(in) :: s_alloc
    call me%accept(s_view)
    call me%accept(s_alloc)
  end subroutine caller
end module m_char_copy
"""
    cpp, _ = _transpile_f90(tmp_path, "m_char_copy", src)
    assert "f2c::fstring_dyn _f2c_arg_1_value = f2c::fstring_dyn(f2c::char_value(s_view))" not in cpp
    assert "f2c_arg(s_view)" in cpp
    assert "f2c::target_object(s_alloc)" in cpp


def test_c_escape_string_literal_length_in_spec_arg(tmp_path: Path) -> None:
    src = """\
module m_esc_len
  implicit none
contains
  subroutine sink(s)
    character(len=*), intent(in) :: s
  end subroutine sink

  subroutine test_nl()
    call sink(achar(10))
  end subroutine test_nl
end module m_esc_len
"""
    cpp, _ = _transpile_f90(tmp_path, "m_esc_len", src)
    assert 'f2c::abi_call(F2C_ABI_MODULE(m_esc_len, sink), "\\012")' in cpp or "static_cast<f2c_i4>(1)" in cpp
    assert "f2c::fstring<4>" not in cpp


def test_allocatable_char_array_without_colon_keeps_len_1(tmp_path: Path) -> None:
    src = """\
module m_char_arr
  implicit none
  type :: t_buf
    character, dimension(:), allocatable :: chunk
  end type t_buf
end module m_char_arr
"""
    _, hdr = _transpile_f90(tmp_path, "m_char_arr", src)
    assert "f2c::fstring<1>" in hdr
    assert "f2c::fstring<0>" not in hdr


def test_multiple_generic_tbp_bindings_with_extends(tmp_path: Path) -> None:
    src = """\
module m_tbp_ext
  implicit none
  type :: base_t
  contains
    procedure :: set_i
    generic :: set => set_i
  end type base_t

  type, extends(base_t) :: child_t
  contains
    procedure :: set_c
    generic :: set => set_c
  end type child_t
contains
  subroutine set_i(me, i)
    class(base_t), intent(inout) :: me
    integer, intent(in) :: i
  end subroutine set_i

  subroutine set_c(me, c)
    class(child_t), intent(inout) :: me
    character(len=*), intent(in) :: c
  end subroutine set_c

  subroutine use_it(obj)
    type(child_t), intent(inout) :: obj
    call obj%set(42)
    call obj%set("ok")
  end subroutine use_it
end module m_tbp_ext
"""
    cpp, _ = _transpile_f90(tmp_path, "m_tbp_ext", src)
    assert "set_i" in cpp
    assert "set_c" in cpp


def test_pointer_component_struct_assign_and_copy_ctor(tmp_path: Path) -> None:
    src = """\
module m_ptr_comp
  implicit none
  type :: node_t
    integer :: val = 0
    type(node_t), pointer :: next => null()
  end type node_t
end module m_ptr_comp
"""
    _, hdr = _transpile_f90(tmp_path, "m_ptr_comp", src)
    assert "operator=(const node_t& _f2c_rhs)" in hdr
    assert "next.bind_ptr(_f2c_rhs.next)" in hdr
