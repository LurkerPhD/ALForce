"""NetCDF-Fortran fortran/module_netcdf4_f03.F90 lost its C++ output in a batch.

Source: benchmark/029-netcdf-fortran/netcdf-fortran/nf_test/ftest.F (lines 60, 77):
    if (ncid .eq. -1) then nfails = nfails + 1

In fixed-form Fortran, blanks are insignificant, so ``then nfails = nfails + 1``
is a logical-IF action statement assigning to ``thennfails`` (verified identical
under gfortran/ifort x i4/i8), not a block ``IF (...) THEN``.

Root cause: ``src/alforce/parser/statement_kernel.py`` treats any ``THEN`` token
after ``)`` as a block ``IF ... THEN`` without verifying end-of-statement, so
``program ftest`` swallows following subroutines (``tncacpy``, ``tncadel``) and
their ``include 'netcdf.inc'`` parameter declarations, triggering ``E_CONFLICT:
conflicting PARAMETER definitions`` across overlapping guards and aborting
whole-program emission for all files in the batch (including ``module_netcdf4_f03``).
"""

import re

from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_source_file


def test_fixed_logical_if_then_spaced_ident_does_not_swallow_next_unit(tmp_path):
    mod = tmp_path / "mod_f03.F90"
    mod.write_text("""\
module mod_f03
  implicit none
  integer, parameter :: ok_flag = 1
end module mod_f03
""")
    ftest = tmp_path / "ftest.F"
    ftest.write_text("""\
      program ftest
      integer nf_byte
      parameter (nf_byte = 1)
      integer ncid, nfails
      real thennfails
      ncid = -1
      nfails = 5
      thennfails = 0.0
      if (ncid .eq. -1) then nfails = nfails + 1
      call tncacpy(nfails)
      print *, nfails, thennfails
      end
      subroutine tncacpy(nfails)
      integer nf_byte
      parameter (nf_byte = 1)
      integer nfails
      nfails = nfails + nf_byte
      end
""")

    parsed_mod = parse_source_file(mod)
    parsed_ftest = parse_source_file(ftest)
    for parsed in (parsed_mod, parsed_ftest):
        assert parsed["status"] == "ok", parsed.get("errors")

    assert [
        (u["__type__"], u["name"]) for u in parsed_ftest["units"]
    ] == [("Program", "ftest"), ("Subroutine", "tncacpy")]

    ctx = PassContext.from_config({
        "fortran_compiler": "gfortran",
        "int_width": 4,
        "real_width": 4,
    })
    result = create_full_pipeline().run(
        ctx, {"step": "parse", "files": [parsed_mod, parsed_ftest]}, fail_fast=False
    )
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    for path in (mod, ftest):
        assert ctx._emitted[str(path)]["cpp"].strip()
    cpp = ctx._emitted[str(ftest)]["cpp"]
    assert "thennfails = nfails + 1;" in cpp
    assert not re.search(r"\bnfails\s*=\s*nfails\s*\+\s*1;", cpp)


def test_fixed_logical_if_then_keyword_as_variable(tmp_path):
    src = tmp_path / "then_var.f"
    src.write_text("""\
      program p
      integer ncid, then
      ncid = -1
      then = 0
      if (ncid .eq. -1) then = 2
      call sub(then)
      end
      subroutine sub(x)
      integer x
      print *, x
      end
""")
    parsed = parse_source_file(src)
    assert parsed["status"] == "ok", parsed.get("errors")
    assert [
        (u["__type__"], u["name"]) for u in parsed["units"]
    ] == [("Program", "p"), ("Subroutine", "sub")]

    ctx = PassContext.from_config({
        "fortran_compiler": "gfortran",
        "int_width": 4,
        "real_width": 4,
    })
    result = create_full_pipeline().run(
        ctx, {"step": "parse", "files": [parsed]}, fail_fast=False
    )
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    cpp = ctx._emitted[str(src)]["cpp"]
    assert cpp.strip()
    assert "= 2;" in cpp
