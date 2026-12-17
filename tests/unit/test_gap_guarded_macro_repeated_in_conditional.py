"""NetCDF-Fortran nf_test/test_get.F F2C_FAIL in step3_parse.

Provenance:
  - benchmark/029-netcdf-fortran/netcdf-fortran/nf_test/test_get.F
    (top-level #ifdef NF_INT1_T blocks around `test_nf_get_var1_int1`,
    `test_nf_get_var_int1`, `test_nf_get_vara_int1`, ...)
  - benchmark/029-netcdf-fortran/netcdf-fortran/nf_test/tests.inc
    (lines 9-10: ``#ifndef UD_TESTS_INC`` / ``#define UD_TESTS_INC``;
    line 39: ``#define NDIMS 5``; line 142:
    ``CHARACTER*2 DIM_NAME(NDIMS)`` inside the include guard, closed at
    line 121)

Root cause:
  A macro defined inside an include guard (so its binding is guarded) is
  used both in a declaration dimension and twice as a value reference inside
  a single ``#ifdef`` conditional block.  ``item_to_root`` in
  ``src/alforce/hir/source_program_builder.py`` then fails to match the
  source choice to the syntax choice and raises
  ``guarded syntax choice has no unique exact token-DAG arm match``.
"""

from __future__ import annotations

from tests.unit._helpers import parse_source_file


_SOURCE = """\
#ifndef UD_TESTS_INC
#define UD_TESTS_INC
#define N 5
#endif
      INTEGER DIM_NAME(N)
#ifdef NF_INT1_T
      x = N
      y = N
#endif
"""


def test_guarded_macro_choice_repeated_in_conditional_parses(tmp_path):
    src = tmp_path / "gap_guarded_macro_repeated_in_conditional.F"
    src.write_text(_SOURCE)
    parsed = parse_source_file(src)
    assert parsed["status"] == "ok", parsed.get("errors")
