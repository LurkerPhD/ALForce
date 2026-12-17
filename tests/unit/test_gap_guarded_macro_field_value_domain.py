"""NetCDF-Fortran nf_test/test_get.F F2C_FAIL in step3_parse.

Provenance:
  - benchmark/029-netcdf-fortran/netcdf-fortran/nf_test/test_get.F
    (subroutines such as test_nf_get_vara_text at line 1105 doing
    ``#include "tests.inc"`` and then referencing guarded macros in
    expressions such as line 1136 ``(NFT_TEXT .eq. NFT_TEXT)``)
  - benchmark/029-netcdf-fortran/netcdf-fortran/nf_test/tests.inc
    (lines 9-39 ``#ifndef UD_TESTS_INC`` guard defines ``NDIMS``/``MAX_RANK``/
    ``NVARS``, followed outside the guard by
    ``CHARACTER*(2+MAX_RANK) VAR_NAME(NVARS)`` at lines 123-131)

Observed failure:
  A header guarded by ``#ifndef UD_TESTS_INC`` defines two macros
  (``MAX_RANK`` and ``NVARS``), one used in a ``CHARACTER`` length expression
  and the other in the same declaration's array bound.  A procedure includes
  that header and then references one of those macros in its body.  The
  guarded token-DAG projects a ``macro-expansion`` field-value choice whose
  source guard domain does not match the independent macro invocation domain,
  so ``_validate_field_choice_provenance`` in
  ``src/alforce/hir/source_program_builder.py`` raises
  ``field-value macro domain differs from independent invocation domain``.
"""

from __future__ import annotations

from tests.unit._helpers import parse_source_file


_HEADER = """\
#ifndef UD_TESTS_INC
#define UD_TESTS_INC
#define MAX_RANK 3
#define NVARS 136
#endif
      CHARACTER*(2+MAX_RANK)    VAR_NAME(NVARS)
"""

_SOURCE = """\
      subroutine s()
      implicit none
#include "tests.inc"
      integer i
      i = NVARS
      end
"""


def test_guarded_macro_field_value_domain_parses(tmp_path):
    (tmp_path / "tests.inc").write_text(_HEADER)
    src = tmp_path / "gap_guarded_macro_field_value_domain.F"
    src.write_text(_SOURCE)
    parsed = parse_source_file(src, include_dirs=[str(tmp_path)])
    assert parsed["status"] == "ok", parsed.get("errors")
