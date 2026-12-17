"""Tests for Fortran 2018 19.5.1.4(6): unrelated external functions must not shadow intrinsics.

Provenance:
  - benchmark/029-netcdf-fortran/netcdf-fortran/nf_test/util.F
    (defines F77 fallback ``function len_trim(string)``) vs all F90 callers
    across the compilation that call intrinsic ``len_trim(s)`` without
    ``EXTERNAL len_trim`` or an explicit interface.

Without an explicit ``EXTERNAL`` attribute or visible interface block (or host/
USE association), a call to a standard intrinsic procedure name like
``len_trim`` must resolve to the intrinsic procedure even when another file in
the compilation defines an external function with the same name.
"""

from __future__ import annotations

from pathlib import Path

from alforce.cpp_ir.emitter import CppEmitter
from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_source_file


def _run_two_file_pipeline(
    tmp_path: Path,
    file1_name: str,
    file1_src: str,
    file2_name: str,
    file2_src: str,
) -> tuple[PassContext, object]:
    p1 = tmp_path / file1_name
    p2 = tmp_path / file2_name
    p1.write_text(file1_src, encoding="utf-8")
    p2.write_text(file2_src, encoding="utf-8")
    parsed1 = parse_source_file(p1, include_dirs=[str(tmp_path)])
    parsed2 = parse_source_file(p2, include_dirs=[str(tmp_path)])
    assert parsed1["status"] == "ok", parsed1.get("errors")
    assert parsed2["status"] == "ok", parsed2.get("errors")
    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed1, parsed2]}, fail_fast=False)
    return ctx, res


def test_other_file_external_len_trim_does_not_shadow_f90_intrinsic(tmp_path: Path) -> None:
    util_src = """\
      integer function len_trim(string)
      implicit none
      character*(*) string
      len_trim = len(string)
      end
"""
    caller_src = """\
program p
  implicit none
  character(len=8) :: s = 'abc     '
  integer :: n
  n = len_trim(s)
  print *, n
end program p
"""
    ctx, res = _run_two_file_pipeline(tmp_path, "util_ext.F", util_src, "caller.F90", caller_src)
    assert res.ok, list(res.diagnostics.errors())
    cpp_units = getattr(ctx, "_cpp_units", None)
    assert cpp_units is not None and len(cpp_units) == 2
    caller_tu = next(tu for tu in cpp_units if tu.source_path.endswith("caller.F90"))
    emitted = CppEmitter().emit_translation_unit(caller_tu)
    assert "F2C_ABI_PROC(len_trim)" not in emitted
    assert "f2c::len_trim" in emitted


def test_explicit_external_still_overrides_intrinsic(tmp_path: Path) -> None:
    util_src = """\
      integer function len_trim(string)
      implicit none
      character*(*) string
      len_trim = len(string)
      end
"""
    caller_src = """\
program p
  implicit none
  character(len=8) :: s = 'abc     '
  integer :: len_trim, n
  external :: len_trim
  n = len_trim(s)
  print *, n
end program p
"""
    ctx, res = _run_two_file_pipeline(tmp_path, "util_ext.F", util_src, "caller_ext.F90", caller_src)
    assert res.ok, list(res.diagnostics.errors())
    cpp_units = getattr(ctx, "_cpp_units", None)
    assert cpp_units is not None
    caller_tu = next(tu for tu in cpp_units if tu.source_path.endswith("caller_ext.F90"))
    emitted = CppEmitter().emit_translation_unit(caller_tu)
    assert "F2C_ABI_PROC(len_trim)" in emitted


def test_explicit_interface_still_overrides_intrinsic(tmp_path: Path) -> None:
    util_src = """\
      integer function len_trim(string)
      implicit none
      character*(*) string
      len_trim = len(string)
      end
"""
    caller_src = """\
program p
  implicit none
  character(len=8) :: s = 'abc     '
  integer :: n
  interface
    integer function len_trim(string)
      character(len=*), intent(in) :: string
    end function len_trim
  end interface
  n = len_trim(s)
  print *, n
end program p
"""
    ctx, res = _run_two_file_pipeline(tmp_path, "util_ext.F", util_src, "caller_iface.F90", caller_src)
    assert res.ok, list(res.diagnostics.errors())
    cpp_units = getattr(ctx, "_cpp_units", None)
    assert cpp_units is not None
    caller_tu = next(tu for tu in cpp_units if tu.source_path.endswith("caller_iface.F90"))
    emitted = CppEmitter().emit_translation_unit(caller_tu)
    assert "F2C_ABI_PROC(len_trim)" in emitted
