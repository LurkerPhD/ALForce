"""NetCDF-Fortran nf_test/test_put.F F2C_FAIL in step3_parse.

Provenance:
  - benchmark/029-netcdf-fortran/netcdf-fortran/nf_test/test_put.F
    (subroutine ``test_nf_put_vars_text`` line 3861:
    ``                if (var_dimid(j,i) .ne. RECDIM) then    ! skip record dim``
    reaches column 73 with its trailing ``!`` comment, uses the include-guarded
    macro ``RECDIM``, and is followed by ``#ifdef NF_INT1_T`` / ``#ifdef
    NF_INT2_T`` procedures that ``#include "tests.inc"`` again)
  - benchmark/029-netcdf-fortran/netcdf-fortran/nf_test/tests.inc
    (``#ifndef UD_TESTS_INC`` guard defines ``RECDIM`` / ``NVARS`` / ``MAX_RANK``
    and the other test macros, followed outside the guard by declarations that
    expand them)

Observed failure:
  A fixed-form source line longer than column 72 whose trailing ``!`` comment
  crosses the column-72 boundary uses a macro defined inside an include guard,
  and the same header is included again inside a later ``#ifdef`` block.
  The guarded token-DAG keeps both arms of the guarded macro, while the parsed
  syntax choice for that macro invocation is duplicated across the
  ``#ifdef`` cross-product, so ``item_to_root`` in
  ``src/alforce/hir/source_program_builder.py`` raises ``guarded syntax choice
  has no unique exact token-DAG arm match``.  Keeping the comment inside
  column 72 parses cleanly.
"""

from __future__ import annotations

from tests.unit._helpers import parse_source_file


_HEADER = """\
#ifndef G
#define G
#define M 6
#endif
      INTEGER HDRARR(M)
"""

_SOURCE = """\
      PROGRAM P
#include "h.inc"
      INTEGER X(M)
      X(1) = M ! trailing comment that goes well beyond fixed-form column 72
#ifdef A
#include "h.inc"
#endif
      PRINT *, X(1)
      END
"""


def test_guarded_macro_col72_comment_trailing_include_parses(tmp_path):
    (tmp_path / "h.inc").write_text(_HEADER)
    src = tmp_path / "gap_guarded_macro_col72_comment_trailing_include.F"
    src.write_text(_SOURCE)
    parsed = parse_source_file(src, include_dirs=[str(tmp_path)])
    assert parsed["status"] == "ok", parsed.get("errors")
