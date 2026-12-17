"""NetCDF-Fortran nf_test/test_get.F F2C_FAIL in step3_parse.

Provenance:
  - benchmark/029-netcdf-fortran/netcdf-fortran/nf_test/test_get.F
    (top-level ``#include "tests.inc"`` followed by macro-using statements
    such as line 1136 ``(NFT_TEXT .eq. NFT_TEXT)`` and then the
    ``#ifdef NF_INT1_T`` / ``#include "tests.inc"`` block at lines 1299-1302)
  - benchmark/029-netcdf-fortran/netcdf-fortran/nf_test/tests.inc
    (lines 9-10 and 39-46: ``#ifndef UD_TESTS_INC`` / ``#define UD_TESTS_INC``
    / ``#define MAX_NELS 64`` / ``#endif``, followed by
    ``INTEGER VAR_NELS(NVARS)``-style declarations expanded from the guarded
    macro)

Observed failure:
  A source file includes a header whose macro definition sits inside an
  include guard and whose declaration expands that macro, then uses the
  macro in a statement, then includes the same header again inside a trailing
  ``#ifdef`` block.  The parser completes four branches (the two include-guard
  arms crossed with the ``#ifdef`` arms), so the guarded syntax choice for
  the macro expansion carries four conjunction arms.  The token-DAG source
  choice for that macro has only its two include-guard arms, so
  ``item_to_root`` in ``src/alforce/hir/source_program_builder.py`` finds no
  unique exact arm match and raises
  ``guarded syntax choice has no unique exact token-DAG arm match``.
"""

from __future__ import annotations

from tests.unit._helpers import parse_source_file


_HEADER = """\
#ifndef G
#define G
#define MAX_NELS 64
#endif
      INTEGER A(MAX_NELS)
"""

_SOURCE = """\
#include "tests.inc"
      x = MAX_NELS
#ifdef NF_INT1_T
#include "tests.inc"
#endif
"""


def test_guarded_macro_trailing_conditional_include_parses(tmp_path):
    (tmp_path / "tests.inc").write_text(_HEADER)
    src = tmp_path / "gap_guarded_macro_trailing_conditional_include.F"
    src.write_text(_SOURCE)
    parsed = parse_source_file(src, include_dirs=[str(tmp_path)])
    assert parsed["status"] == "ok", parsed.get("errors")
