"""NetCDF-Fortran nf_test/test_get.F F2C_FAIL in step3_parse.

Provenance:
  - benchmark/029-netcdf-fortran/netcdf-fortran/nf_test/test_get.F
    (test_nf_get_var1_text, lines 9-97)
  - benchmark/029-netcdf-fortran/netcdf-fortran/nf_test/tests.inc
    (lines 9-10, 97-99: ``#ifndef UD_TESTS_INC`` /
    ``#define NFT_TEXT 16`` / ``#endif``, then ``#include "netcdf.inc"``)

Root cause:
  A guarded macro definition (a single-arm ``#ifndef``/``#ifdef`` wrapping a
  ``#define``) followed by a top-level expression that references that macro
  inside a function-call argument list makes the guarded token-DAG keep a
  syntax choice in the expression position.  ``project_guarded_syntax`` is
  then asked to project that choice without splitting it, and fails with
  ``GuardedParseError: a guarded syntax choice must be split before ordinary
  AST projection (under guard ('bool', 1))``.
"""

from __future__ import annotations

from tests.unit._helpers import parse_source_file


def test_guarded_macro_used_in_call_expression_parses(tmp_path):
    src = tmp_path / "gap_guarded_macro_call_expr.f"
    src.write_text("""\
      subroutine s()
      implicit none
#ifndef UD_TESTS_INC
#define NFT_TEXT 16
#endif
      x = equal(val, expect, NFT_TEXT)
      end
""")
    parsed = parse_source_file(src)
    assert parsed["status"] == "ok", parsed.get("errors")
