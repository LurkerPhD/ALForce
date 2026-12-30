"""Unit tests for Phase 4.2b-1 module/USE, CHARACTER buffer, and array contracts."""

from __future__ import annotations

from pathlib import Path

from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_file_entry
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
        parsed = parse_file_entry(
            {"id": src.stem, "path": str(src), "flags": {}},
            [str(tmp_path)],
            "gfortran",
        )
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


def test_intrinsic_module_kind_array_and_scalar_seeding(tmp_path: Path) -> None:
    """Intrinsic module kind arrays and scalar parameters fold cleanly without runtime symbol leaks."""
    ok, errs, cpps = _convert_sources(
        tmp_path,
        [
            (
                "kind_arr.f90",
                """\
program p
  use iso_fortran_env, only: ik => int64, lk => logical_kinds
  implicit none
  integer, parameter :: n = size(lk)
  integer, parameter :: k0 = lk(1)
  integer :: m
  m = ik + 8
  if (n < 1 .or. k0 < 1 .or. m /= 16) stop 1
end program p
""",
            )
        ],
    )
    assert ok, errs
    cpp = cpps["kind_arr.f90"]
    assert "logical_kinds" not in cpp
    assert "m = 8 + 8" in cpp or "m = 16" in cpp


def test_block_construct_single_pass_decl(tmp_path: Path) -> None:
    """BLOCK constructs collect inner DIMENSION declarations once without spurious overlap."""
    ok, errs, _cpps = _convert_sources(
        tmp_path,
        [
            (
                "blk_dim.f90",
                """\
program p
  implicit none
  integer :: n
  n = 3
  block
    integer, dimension(n) :: v
    v = [1, 2, 3]
    if (sum(v) /= 6) stop 1
  end block
end program p
""",
            )
        ],
    )
    assert ok, errs


def test_use_proc_shadows_host_contains_and_intrinsic_rename(tmp_path: Path) -> None:
    """USE procedure beats host sibling, and renamed INTRINSIC procedures resolve to canonical op."""
    ok, errs, cpps = _convert_sources(
        tmp_path,
        [
            (
                "use_shadow.f90",
                """\
module m_ext
  intrinsic min, max
contains
  integer function f(x)
    integer, intent(in) :: x
    f = x + 100
  end function f
end module m_ext

program p
  implicit none
  call sub()
contains
  integer function f(x)
    integer, intent(in) :: x
    f = x + 1
  end function f
  subroutine sub()
    use m_ext, only: f, min => max, max => min
    integer :: a, b, c
    a = f(5)
    b = max(1, 5)
    c = min(1, 5)
    if (a /= 105 .or. b /= 1 .or. c /= 5) stop 1
  end subroutine sub
end program p
""",
            )
        ],
    )
    assert ok, errs
    cpp = cpps["use_shadow.f90"]
    assert "m_ext" in cpp
    assert "b = 1;" in cpp
    assert "c = 5;" in cpp


def test_implicit_character_star_parameter_and_dummy(tmp_path: Path) -> None:
    """IMPLICIT CHARACTER(LEN=*) types exported PARAMETERs and assumed-length dummies."""
    ok, errs, cpps = _convert_sources(
        tmp_path,
        [
            (
                "imp_char.f90",
                """\
module imp_m
  implicit character(len=*) (q)
  parameter(q1 = 'abcd')
contains
  subroutine check_q(q3)
    if (len(q3) /= 5) stop 1
  end subroutine check_q
end module imp_m

program p
  use imp_m
  implicit none
  if (len(q1) /= 4) stop 2
  call check_q('hello')
end program p
""",
            )
        ],
    )
    assert ok, errs
    assert 'len("hello")' in cpps["imp_char.f90"] or 'check_q("hello"' in cpps["imp_char.f90"] or "fstring_view" in cpps["imp_char.f90"]


def test_host_optional_dummy_in_contains_present(tmp_path: Path) -> None:
    """CONTAINS children inherit parent OptionalBindings and allow PRESENT on host OPTIONAL dummies."""
    ok, errs, cpps = _convert_sources(
        tmp_path,
        [
            (
                "host_opt.f90",
                """\
module opt_m
  implicit none
contains
  subroutine outer(n, y)
    integer, intent(in) :: n
    integer, intent(out), optional :: y
    call inner()
  contains
    subroutine inner()
      if (present(y)) y = n * 2
    end subroutine inner
  end subroutine outer
end module opt_m
""",
            )
        ],
    )
    assert ok, errs
    assert "present_(_p_y)" in cpps["host_opt.f90"]


def test_char_spec_result_buffer_per_slot_length_and_spec_loc(tmp_path: Path) -> None:
    """Spec char result buffers track per-slot hidden lengths and use non-allocating spec-local views."""
    ok, errs, cpps = _convert_sources(
        tmp_path,
        [
            (
                "spec_len.f90",
                """\
module spec_m
  implicit none
contains
  pure function join2(a, b) result(r)
    character(len=*), intent(in) :: a, b
    character(len=len(a)+len(b)) :: r
    r = a // b
  end function join2

  function sizing_local(x) result(res)
    integer :: i
    real, intent(in) :: x(:)
    character(0) :: h(1:minval([(1, i=1,0)], 1))
    character(len=size(x) + lbound(h, 1)) :: res
    res = 'ok'
  end function sizing_local

  subroutine sink(t)
    character(len=*), intent(in) :: t
  end subroutine sink

  subroutine caller(p, q, x)
    character(len=*), intent(in) :: p, q
    real, intent(in) :: x(:)
    call sink(join2(p, q))
    call sink(sizing_local(x))
  end subroutine caller
end module spec_m
""",
            )
        ],
    )
    assert ok, errs
    cpp = cpps["spec_len.f90"]
    assert "f2c::retbuf(" in cpp
    assert "f2c::abi_call(F2C_ABI_MODULE(spec_m, sink), _f2c_arg_0_value)" in cpp
    assert "static_cast<f2c::fstring<0>*>(nullptr)" in cpp


def test_assumed_size_to_descriptor_final_extent_minus_one(tmp_path: Path) -> None:
    """Passing an unsectioned ASSUMED_SIZE array to a descriptor dummy sets final extent to -1."""
    ok, errs, cpps = _convert_sources(
        tmp_path,
        [
            (
                "assumed_sz.f90",
                """\
module asz_m
  implicit none
contains
  subroutine si(this)
    real :: this(4, *)
    call sa(this)
  end subroutine si
  subroutine sa(this)
    real :: this(..)
  end subroutine sa
end module asz_m
""",
            )
        ],
    )
    assert ok, errs
    assert "-1" in cpps["assumed_sz.f90"]


def test_wave1_spec_expr_slots_internal_value_and_logical_inline(tmp_path: Path) -> None:
    """Wave 1 redline: no dangling _f2c_slot_ rvalue, internal CONTAINS value results, and typed logical inline."""
    import re

    ok, errs, cpps = _convert_sources(
        tmp_path,
        [
            (
                "wave1_redline.f90",
                """\
module w1_ext_m
  implicit none
contains
  function ext_arr(a) result(res)
    integer, intent(in) :: a(:)
    integer :: res(size(a))
    res = a + 1
  end function ext_arr

  function ext_str(a) result(res)
    integer, intent(in) :: a(:)
    character(len=size(a)) :: res
    res = 'ok'
  end function ext_str

  subroutine take_log(flag)
    logical, intent(in) :: flag
  end subroutine take_log
end module w1_ext_m

program wave1_main
  use w1_ext_m
  implicit none
  integer :: arr(3), out_arr(3)
  character(len=3) :: out_s
  arr = [1, 2, 3]
  out_arr = ext_arr(arr)
  out_s = ext_str(arr)
  out_s = int_str(4)
  out_arr = int_arr(3)
  call take_log(.false.)
contains
  function int_str(k) result(r)
    integer, intent(in) :: k
    character(len=k) :: r
    r = 'abcd'
  end function int_str

  function int_arr(k) result(r)
    integer, intent(in) :: k
    integer :: r(k)
    r = 7
  end function int_arr
end program wave1_main
""",
            )
        ],
    )
    assert ok, errs
    cpp = cpps["wave1_redline.f90"]
    assert not re.search(r"auto _f2c_slot_\d+\s*=\s*f2c_arg\((?:f2c_[ircl]\d+\(|f2c::)", cpp)
    assert "f2c::result_slot<" in cpp
    assert "f2c::retbuf(" in cpp
    assert "int_str(f2c_arg(static_cast<f2c_i4>(4)))" in cpp
    assert "int_arr(f2c_arg(static_cast<f2c_i4>(3)))" in cpp
    assert "F2C_FALSE4" in cpp


def test_wave2_local_farrs_finit_local_zero_direct_fstrs_and_ido(tmp_path: Path) -> None:
    """Wave 2: local farrs vs whole-array arr, -finit-local-zero, direct fstrs_view, typed ido."""
    src = tmp_path / "wave2_chk.f90"
    src.write_text(
        """\
module w2_m
  implicit none
  type :: pt
    real :: x
  end type pt
contains
  subroutine take_whole(a, n)
    integer, intent(in) :: n
    real, intent(inout) :: a(n)
    a(1) = 1.0
  end subroutine take_whole

  subroutine take_chars(s, n)
    integer, intent(in) :: n
    character(len=*), intent(inout) :: s(n)
    s(1) = 'ok'
  end subroutine take_chars

  subroutine work(n)
    integer, intent(in) :: n
    real :: elem_only(2, 3)
    real :: whole_used(200)
    real :: small_whole(4)
    type(pt) :: dt_arr(3)
    integer :: i, vals(2)
    elem_only(1, 2) = 5.0
    call take_whole(whole_used, 200)
    call take_whole(small_whole, 4)
    dt_arr(1)%x = elem_only(1, 2)
    vals = [(i * 2, i = 1, 2)]
  end subroutine work
end module w2_m
""",
        encoding="utf-8",
    )
    from alforce.passes.infrastructure import PassContext
    from alforce.passes.pipeline_def import create_full_pipeline
    from tests.unit._helpers import parse_file_entry
    parsed = parse_file_entry({"id": "wave2_chk", "path": str(src), "flags": {}}, [str(tmp_path)], "gfortran")
    assert parsed["status"] == "ok"

    def _emit_with_flz(flz: bool) -> str:
        ctx = PassContext.from_config(
            {
                "int_width": 4,
                "real_width": 4,
                "name_suffix": "_",
                "fortran_compiler": "gfortran",
                "finit_local_zero": flz,
            }
        )
        res = create_full_pipeline().run(ctx, {"files": [parsed]})
        assert res.ok, [d.message for d in res.diagnostics.errors()]
        return ctx._emitted[str(src)]["cpp"]

    cpp_on = _emit_with_flz(True)
    cpp_off = _emit_with_flz(False)
    for cpp in (cpp_on, cpp_off):
        assert "f2c::array<pt> dt_arr(3);" in cpp
        assert "f2c_i4 i = {0};" in cpp
        assert "f2c::fstrs_view s(static_cast<char*>(_p_s), _f2c_len_s," in cpp
        assert "f2c::ido(1, 2, [=](f2c_i4 i){ return i * 2; })" in cpp
    assert "f2c::array<f2c_r4, 2, f2c::ext<2, 3, 1, 1>, f2c::own> elem_only = {};" in cpp_on
    assert "f2c::array<f2c_r4, 1, f2c::ext<4, 1>, f2c::own> small_whole = {};" in cpp_on
    assert "f2c::array<f2c_r4, 2, f2c::ext<2, 3, 1, 1>, f2c::own> elem_only;" in cpp_off
    assert "f2c::array<f2c_r4, 1, f2c::ext<4, 1>, f2c::own> small_whole;" in cpp_off
    assert "f2c::array<f2c_r4> whole_used({200}, f2c_r4{});" in cpp_on
    assert "f2c::array<f2c_r4> whole_used(200);" in cpp_off


