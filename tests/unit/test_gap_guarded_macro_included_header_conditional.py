"""NetCDF-Fortran nf_test/test_get.F F2C_FAIL in step3_parse.

Provenance:
  - benchmark/029-netcdf-fortran/netcdf-fortran/nf_test/test_get.F
    (subroutines test_nf_get_vara_text, the #ifdef NF_INT1_T block around
    test_nf_get_vara_int1, and the following test_nf_get_vara_int2, lines
    1105-1690)
  - benchmark/029-netcdf-fortran/netcdf-fortran/nf_test/tests.inc
    (lines 9-39 and 121-142: ``#ifndef UD_TESTS_INC`` guard defines
    ``NDIMS 5``, then after ``#endif`` declares ``DIM_NAME(NDIMS)``)

Root cause:
  A header that defines a macro inside an include guard and uses that macro
  in a declaration outside the guard is ``#include``d by a guarded
  procedure.  That procedure also has a macro-named type declaration and a
  nested conditional block.  The guarded token-DAG produces a
  ``macro-expansion`` syntax choice for the header declaration whose arm
  guards do not match the single source choice produced for the include
  expansion, so ``item_to_root`` in
  ``src/alforce/hir/source_program_builder.py`` raises
  ``guarded syntax choice has no unique exact token-DAG arm match``.
"""

from __future__ import annotations

from tests.unit._helpers import parse_source_file


_HEADER = """\
#ifndef UD_TESTS_INC
#define UD_TESTS_INC
#define NDIMS 5
#endif
      INTEGER DIM_NAME(NDIMS)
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
        NF_INT1_T y
#ifndef NF_RELAX_COORD_BOUND
        x = 1
#endif
        end
#endif
        subroutine c()
        implicit none
        end
"""


def test_guarded_macro_included_header_in_conditional_parses(tmp_path):
    (tmp_path / "tests.inc").write_text(_HEADER)
    src = tmp_path / "gap_guarded_macro_included_header_conditional.F"
    src.write_text(_SOURCE)
    parsed = parse_source_file(src, include_dirs=[str(tmp_path)])
    assert parsed["status"] == "ok", parsed.get("errors")
