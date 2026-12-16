"""NetCDF-Fortran nf_test/util.F F2C_FAIL in step3_parse.

Provenance:
  - benchmark/029-netcdf-fortran/netcdf-fortran/nf_test/util.F
    (procedures all ``#include "tests.inc"``; line 275 in
    ``indexes2index`` and lines 288-519: the ``#ifdef USE_EXTREME_NUMBERS`` /
    ``#else`` / ``#endif`` conditional block whose both branches include the
    same header again)
  - benchmark/029-netcdf-fortran/netcdf-fortran/nf_test/tests.inc
    (``#ifndef UD_TESTS_INC`` guard defines ``NGATTS`` etc., then declares
    ``INTEGER GATT_LEN(NGATTS)`` outside the guard)

Observed failure:
  A header whose macro definition sits inside an include guard and is used in
  a declaration outside the guard is included unconditionally once, then again
  in both branches of an ``#ifdef`` / ``#else`` / ``#endif`` block.  The
  guarded token-DAG then yields two candidate source choices for the
  ``NGATTS`` macro-expansion whose arm guards (``not atom`` vs ``atom``) never
  both match the syntax projection, so ``item_to_root`` in
  ``src/alforce/hir/source_program_builder.py`` raises ``guarded syntax choice
  has no unique exact token-DAG arm match`` for continuation
  ``('macro-expansion', ..., 'NGATTS')``.  Removing the ``#else`` branch (so
  the header is included once in a conditional body) parses cleanly.
"""

from __future__ import annotations

from tests.unit._helpers import parse_source_file


_HEADER = """\
#ifndef H_GUARD
#define H_GUARD
#define NGATTS 6
#endif
      INTEGER GATT_LEN(NGATTS)
"""

_SOURCE = """\
      PROGRAM P
      CALL S1()
      PRINT *, 'OK'
      END
      SUBROUTINE S1()
#include "h.inc"
      GATT_LEN = 1
      END
#ifdef A
      SUBROUTINE S2()
#include "h.inc"
      GATT_LEN = 2
      END
#else
      SUBROUTINE S2()
#include "h.inc"
      GATT_LEN = 3
      END
#endif
"""


def test_guarded_macro_else_branch_repeat_arm_match(tmp_path):
    (tmp_path / "h.inc").write_text(_HEADER)
    src = tmp_path / "gap_guarded_macro_else_branch_repeat_arm.F"
    src.write_text(_SOURCE)
    parsed = parse_source_file(src, include_dirs=[str(tmp_path)])
    assert parsed["status"] == "ok", parsed.get("errors")
