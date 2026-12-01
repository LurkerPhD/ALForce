"""Regression unit tests for Stage C Cluster 3 (M7 & M9) fixes."""

from __future__ import annotations

from pathlib import Path

from src.passes.infrastructure import PassContext
from src.passes.pipeline_def import create_full_pipeline
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker


def _convert(
    tmp_path: Path, name: str, source: str, *, fixed: bool = False
) -> tuple[bool, list[tuple[str, str]], str, str]:
    src = tmp_path / name
    src.write_text(source, encoding="utf-8")
    flags = {"fixed": True} if fixed else {}
    pre = _build_preproc_file_record({"id": src.stem, "path": str(src), "flags": flags}, [str(tmp_path)], "gfortran")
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
    errs = [(d.code, d.message) for d in res.diagnostics.errors()]
    em = ctx._emitted.get(str(src), {}) if ctx._emitted else {}
    return res.ok, errs, em.get("h", ""), em.get("cpp", "")


def test_module_named_data_resolves_cleanly(tmp_path: Path) -> None:
    ok, errs, _h, cpp = _convert(
        tmp_path,
        "mod_data.f90",
        """\
module data
  integer :: x = 42
end module data
program p
  use data
  print *, x
end program p
""",
    )
    assert ok, errs
    assert "F2C_ABI_MODULE(data, x)" in cpp


def test_equivalence_internal_write_does_not_emit_dot_ptr(tmp_path: Path) -> None:
    ok, errs, _h, cpp = _convert(
        tmp_path,
        "equiv_internal_write.f",
        """\
      program p
      character*8 word
      character*2 bytes(4)
      equivalence (word, bytes(1))
      integer :: iv = 15
      write(word, '(Z8)') iv
      print *, bytes(4)
      end
""",
        fixed=True,
    )
    assert ok, errs
    assert "._ptr" not in cpp
    assert 'f2c::sprintf(word, "(Z8)")' in cpp


def test_runtime_transfer_to_char_ptr_array_not_collapsed_to_scalar(tmp_path: Path) -> None:
    ok, errs, _h, cpp = _convert(
        tmp_path,
        "transfer_ptr_arr.f90",
        """\
program p
  character, pointer :: ptr(:)
  allocate(ptr(4))
  ptr = transfer('abcd', ptr)
end program p
""",
    )
    assert ok, errs
    assert 'f2c::transfer("abcd", ptr)' in cpp


def test_nested_read_implied_do_captures_outer_loop_var_by_value(tmp_path: Path) -> None:
    ok, errs, _h, cpp = _convert(
        tmp_path,
        "nested_read_ido.f90",
        """\
program p
  integer :: i, j
  integer :: nv(2) = [1, 2]
  real :: a(2, 2)
  open(10, status='scratch', form='unformatted')
  write(10) 1.0, 2.0, 3.0
  rewind(10)
  read(10) ((a(i, j), i=1, nv(j)), j=1, 2)
end program p
""",
    )
    assert ok, errs
    assert "[&, j]" in cpp


def test_spec_char_length_dummy_uses_spec_length_not_actual_length(tmp_path: Path) -> None:
    ok, errs, _h, cpp = _convert(
        tmp_path,
        "spec_char_dummy.f90",
        """\
function f2(s1, s2)
  character(len=*) :: s1
  character(len=len(s1)-20) :: s2
  character(len=len(s1)+len(s2)/2) :: f2
  f2 = ''
end function f2

program p
  interface
    function f2(s1, s2)
      character(len=*) :: s1
      character(len=len(s1)-20) :: s2
      character(len=len(s1)+len(s2)/2) :: f2
    end function f2
  end interface
  character(len=70) :: a
  character(len=80) :: b
  print *, len(f2(a, b))
end program p
""",
    )
    assert ok, errs
    assert "f2c::len<f2c_i4>(b) / 2" not in cpp
