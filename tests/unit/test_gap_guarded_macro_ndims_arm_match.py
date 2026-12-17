"""NetCDF-Fortran nf_test/test_get.F F2C_FAIL in step3_parse.

Provenance:
  - benchmark/029-netcdf-fortran/netcdf-fortran/nf_test/test_get.F
    (three consecutive procedures each doing ``#include "tests.inc"``,
    one of them wrapped in ``#ifdef NF_INT1_T``, the last body using
    ``MAX_NELS`` twice)
  - benchmark/029-netcdf-fortran/netcdf-fortran/nf_test/tests.inc
    (lines 9-39 and 142: ``#ifndef UD_TESTS_INC`` guard defines
    ``NDIMS 5`` / ``MAX_NELS 64``, then after ``#endif`` declares
    ``CHARACTER*2 DIM_NAME(NDIMS)``)

Root cause:
  A header that defines a macro inside an include guard and uses it in a
  declaration outside the guard is included by three procedures: a plain
  one, one inside an ``#ifdef`` block, and a third whose body references
  another guarded macro twice (in an assignment and in an ``if`` header).
  The guarded token-DAG then produces macro-expansion syntax arms
  ``(atom AND NOT atom)`` / ``(atom AND atom)`` for the ``NDIMS`` choice
  that cannot be matched to a unique source choice, so ``item_to_root`` in
  ``src/alforce/hir/source_program_builder.py`` raises ``guarded syntax
  choice has no unique exact token-DAG arm match`` for continuation
  ``NDIMS``.
"""

from __future__ import annotations

from tests.unit._helpers import parse_source_file


_HEADER = """\
#ifndef UD_TESTS_INC
#define UD_TESTS_INC
#define NDIMS 5
#define MAX_NELS 64
#endif
      CHARACTER*2               DIM_NAME(NDIMS)
"""

_SOURCE = """\
        subroutine a()
        implicit none
#include "tests.inc"
        end
#ifdef NF_INT1_T
        subroutine b()
        implicit none
#include "tests.inc"
        end
#endif
        subroutine c()
        implicit none
#include "tests.inc"
            x = MAX_NELS
            if (f(a,b,MAX_NELS)) then
            end if
        end
"""


def test_guarded_macro_ndims_choice_after_include_parses(tmp_path):
    (tmp_path / "tests.inc").write_text(_HEADER)
    src = tmp_path / "gap_guarded_macro_ndims_arm_match.F"
    src.write_text(_SOURCE)
    parsed = parse_source_file(src, include_dirs=[str(tmp_path)])
    assert parsed["status"] == "ok", parsed.get("errors")
