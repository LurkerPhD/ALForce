"""NetCDF-Fortran nf_test/test_get.F F2C_FAIL in step3_parse.

Provenance:
  - benchmark/029-netcdf-fortran/netcdf-fortran/nf_test/test_get.F
    (subroutines test_nf_get_vara_text and the #ifdef NF_INT1_T block, lines
    1105-1494)
  - benchmark/029-netcdf-fortran/netcdf-fortran/nf_test/tests.inc
    (lines 9-10, 38-39, 121-142: ``#ifndef UD_TESTS_INC`` /
    ``#define NDIMS 5`` / ``#endif``, then ``CHARACTER*2 DIM_NAME(NDIMS)``)

Root cause:
  When a procedure includes a header whose macro definition (NDIMS) sits
  inside an include guard, and the procedure body also contains a conditional
  block (``#ifndef RELAX``) whose statements reference that macro, the
  guarded token-DAG keeps a macro-expansion syntax choice whose arm guards are
  confused with the surrounding conditional atoms.  ``item_to_root`` in
  ``src/alforce/hir/source_program_builder.py`` then fails to match the
  source choice to the syntax choice and raises
  ``guarded syntax choice has no unique exact token-DAG arm match``.
"""

from __future__ import annotations

from tests.unit._helpers import parse_source_file


_HEADER = """\
#ifndef UD_TESTS_INC
#define UD_TESTS_INC
#define NDIMS 5
#endif
"""

_SOURCE = (
    "      subroutine a()\n"
    "      implicit none\n"
    + _HEADER
    + "      CHARACTER*2 DIM_NAME(NDIMS)\n"
    "      end\n"
    "#ifdef NF_INT1_T\n"
    "      subroutine b()\n"
    "      implicit none\n"
    + _HEADER
    + "      CHARACTER*2 DIM_NAME(NDIMS)\n"
    "#ifndef RELAX\n"
    "      print *, NDIMS\n"
    "#endif\n"
    "      end\n"
    "#endif\n"
)


def test_guarded_macro_choice_after_conditional_parses(tmp_path):
    src = tmp_path / "gap_guarded_macro_choice_after_conditional.F"
    src.write_text(_SOURCE)
    parsed = parse_source_file(src)
    assert parsed["status"] == "ok", parsed.get("errors")
