"""DFTD4 src/dftd4/api.f90 — BIND(C, NAME=namespace//"...") and V005.

Provenance:
  - benchmark/027-dftd4/dftd4/src/dftd4/api.f90 (``character(len=*),
    parameter :: namespace = "dftd4_"`` and 22 procedures declared with
    ``bind(C, name=namespace//"get_version")`` etc.)
  - build_dftd4/pipeline.log (full 143-file corpus aborts in transpile with
    ``ValueError: Duplicate function name: namespace`` repeated 22 times)

Observed failure:
  The parser leaves ``is_bind_c`` / ``bind_c_name`` unset for these headers,
  so ``scope_collect.extract_unit_bind_c_from_source`` recovers them from the
  raw token stream via ``_parse_bind_c_suffix``.  That helper only recognises
  a string literal after ``NAME=`` and takes ``btoks[k+2]`` verbatim otherwise:
  for ``NAME=namespace//"get_version"`` the first token ``namespace`` becomes
  the C symbol name for every procedure in the module, so CppIR validation
  reports ``V005: Duplicate function name: namespace`` for the second and all
  later BIND(C) procedures.
"""

from __future__ import annotations

from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_file_entry


_SOURCE = """\
module gap_bind_c_name_concat_mod
   implicit none
   private
   public :: first_api, second_api
   character(len=*), parameter :: namespace = "gap_"
contains
   function first_api() result(v) bind(C, name=namespace//"first")
      integer :: v
      v = 1
   end function first_api
   function second_api() result(v) bind(C, name=namespace//"second")
      integer :: v
      v = 2
   end function second_api
end module gap_bind_c_name_concat_mod
"""


def test_bind_c_name_concatenation_duplicate_symbol(tmp_path):
    src = tmp_path / "gap_bind_c_name_concat.F90"
    src.write_text(_SOURCE)
    parsed = parse_file_entry(
        {"id": src.stem, "path": str(src), "flags": {}},
        [str(tmp_path)],
        "gfortran",
    )
    assert parsed["status"] == "ok", parsed.get("errors")

    ctx = PassContext.from_config({
        "fortran_compiler": "gfortran",
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
    })
    result = create_full_pipeline().run(
        ctx, {"step": "parse", "files": [parsed]}, fail_fast=False
    )
    errors = [(d.code, d.message) for d in result.diagnostics.errors()]
    assert result.ok, errors
