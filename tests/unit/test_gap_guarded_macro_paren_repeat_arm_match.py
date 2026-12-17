"""NetCDF-Fortran nf_test/test_get.F F2C_FAIL in step3_parse.

Provenance:
  - benchmark/029-netcdf-fortran/netcdf-fortran/nf_test/test_get.F
    (line 29-30 ``canConvert = (var_type(i) .eq. NF_CHAR) .eqv.
    (NFT_TEXT .eq. NFT_TEXT)`` in the first subroutine, plus the many
    ``#ifdef NF_INT1_T`` / ``#ifdef NF_INT2_T`` procedures that include
    ``tests.inc`` again)
  - benchmark/029-netcdf-fortran/netcdf-fortran/nf_test/tests.inc
    (``#ifndef UD_TESTS_INC`` guard defining ``NFT_TEXT 16``, followed
    outside the guard by declarations such as ``CHARACTER*2 DIM_NAME(NDIMS)``)

Observed failure:
  A procedure includes a header whose macro definition sits inside an include
  guard and whose declaration outside the guard expands that macro.  The
  procedure uses the macro twice inside one parenthesized expression
  (``(M + M)``), and a second procedure guarded by ``#ifdef A`` includes the
  same header.  The guarded token-DAG then produces a macro-expansion syntax
  choice whose arm guards are duplicated across the ``#ifdef`` cross-product
  (here 5 conjunction arms over the two include-guard atoms), which cannot be
  projected onto the single 2-arm token-DAG source choice.  ``item_to_root`` in
  ``src/alforce/hir/source_program_builder.py`` raises ``guarded syntax choice
  has no unique exact token-DAG arm match`` for continuation
  ``('macro-expansion', ..., 'M')``.
"""

from __future__ import annotations

from tests.unit._helpers import parse_source_file


_HEADER = """\
#ifndef G
#define G
#define M 16
#endif
      INTEGER X(M)
"""

_SOURCE = """\
      subroutine a()
#include "h.inc"
      y = (M + M)
      end
#ifdef A
      subroutine b()
#include "h.inc"
      end
#endif
"""


def test_guarded_macro_repeated_in_paren_expression_parses(tmp_path):
    (tmp_path / "h.inc").write_text(_HEADER)
    src = tmp_path / "gap_guarded_macro_paren_repeat_arm_match.F"
    src.write_text(_SOURCE)
    parsed = parse_source_file(src, include_dirs=[str(tmp_path)])
    assert parsed["status"] == "ok", parsed.get("errors")
