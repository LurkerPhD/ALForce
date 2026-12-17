"""Tests for ensuring resolved local variables are not treated as procedure actuals.

Provenance:
  - benchmark/029-netcdf-fortran/netcdf-fortran/nf_test/util.F
    (defines external ``FUNCTION VARID(VID)``) vs F90 callers across the
    compilation calling ``nf90_def_var(..., varid)`` / ``nf90_put_var(..., varid, ...)``
    where ``varid`` is a local ``INTEGER`` variable.

When an identifier actual argument resolves to a local data variable (no
``PROCEDURE`` / ``EXTERNAL`` attribute), ``_is_proc_designator_actual`` must
return ``False`` instead of falling through to compilation-wide
``resolve_procedure_unit`` and matching an unrelated external function in
another file.
"""

from __future__ import annotations

from pathlib import Path

from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_source_file


def _run_two_files(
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


def test_local_variable_matching_other_file_external_func_not_proc_actual(
    tmp_path: Path,
) -> None:
    util_src = """\
      INTEGER FUNCTION VARID(VID)
      IMPLICIT NONE
      INTEGER VID
      VARID = VID
      END
"""
    caller_src = """\
module m_gen
  implicit none
  interface my_def_var
    module procedure my_def_var_i
  end interface
contains
  integer function my_def_var_i(ncid, varid)
    integer, intent(in) :: ncid
    integer, intent(out) :: varid
    varid = ncid + 1
    my_def_var_i = 0
  end function my_def_var_i
end module m_gen

program p
  use m_gen
  implicit none
  integer :: status, varid
  status = my_def_var(10, varid)
  print *, status, varid
end program p
"""
    ctx, res = _run_two_files(tmp_path, "util_varid.F", util_src, "generic_caller.F90", caller_src)
    assert res.ok, list(res.diagnostics.errors())
    cpp_units = getattr(ctx, "_cpp_units", None)
    assert cpp_units is not None and len(cpp_units) == 2


def test_explicit_external_actual_still_recognized_as_proc_designator(
    tmp_path: Path,
) -> None:
    util_src = """\
      INTEGER FUNCTION VARID(VID)
      IMPLICIT NONE
      INTEGER VID
      VARID = VID + 1
      END
"""
    caller_src = """\
program p
  implicit none
  integer, external :: varid
  integer :: outv
  call invoke_fn(varid, outv)
  print *, outv
contains
  subroutine invoke_fn(f, res)
    interface
      integer function f(x)
        integer, intent(in) :: x
      end function f
    end interface
    integer, intent(out) :: res
    res = f(5)
  end subroutine invoke_fn
end program p
"""
    ctx, res = _run_two_files(tmp_path, "util_varid.F", util_src, "ext_actual.F90", caller_src)
    assert res.ok, list(res.diagnostics.errors())
    assert getattr(ctx, "_cpp_units", None)
