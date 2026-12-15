"""NetCDF-Fortran nf_test/test_get.F F2C_FAIL in step3_parse.

Provenance:
  - benchmark/029-netcdf-fortran/netcdf-fortran/nf_test/test_get.F
    (procedures such as test_nf_get_vara_text at line 1105 and the
    ``#ifdef NF_INT1_T`` block around test_nf_get_vara_int1 at line 1299,
    each doing ``#include "tests.inc"`` and then using guarded macros
    ``MAX_RANK``/``MAX_NELS``/``NFT_TEXT`` in declarations and statements)
  - benchmark/029-netcdf-fortran/netcdf-fortran/nf_test/tests.inc
    (``#ifndef UD_TESTS_INC`` guard defining ``NDIMS 5`` / ``MAX_RANK 3``,
    followed outside the guard by declarations ``CHARACTER*2 DIM_NAME(NDIMS)``
    and ``INTEGER ... VAR_DIMID(MAX_RANK, NVARS)``)

Observed failure:
  The same guarded header is included once inside an ``#ifdef`` block and once
  unconditionally.  The guarded token-DAG produces a ``macro-expansion`` syntax
  choice for the header's guarded macro declaration whose guard domains do not
  project-match the single source choice, so ``item_to_root`` in
  ``src/alforce/hir/source_program_builder.py`` raises
  ``guarded syntax choice has no unique exact token-DAG arm match`` for
  continuation ``('macro-expansion', ..., 'NDIMS')``.
"""

from __future__ import annotations

from tests.unit._helpers import parse_source_file


_HEADER = """\
#ifndef UD_TESTS_INC
#define UD_TESTS_INC
#define NDIMS 5
#define MAX_RANK 3
#endif
      INTEGER A(NDIMS)
      INTEGER B(MAX_RANK)
"""

_SOURCE = """\
        subroutine s()
#ifdef NF_INT1_T
#include "tests.inc"
#endif
#include "tests.inc"
        x = MAX_RANK
        end
"""


def test_guarded_macro_conditional_include_arm_domain_parses(tmp_path):
    (tmp_path / "tests.inc").write_text(_HEADER)
    src = tmp_path / "gap_guarded_macro_conditional_include_arm_domain.F"
    src.write_text(_SOURCE)
    parsed = parse_source_file(src, include_dirs=[str(tmp_path)])
    assert parsed["status"] == "ok", parsed.get("errors")
