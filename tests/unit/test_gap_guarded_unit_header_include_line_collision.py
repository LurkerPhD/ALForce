"""Regression test for unit header token origin colliding with an included line.

Provenance:
  - benchmark/029-netcdf-fortran/netcdf-fortran/nf_test/util.F
    (``SUBROUTINE PRINT_NOK`` includes ``tests.inc`` which includes
    ``netcdf.inc``; later ``FUNCTION INRANGE(VALUE, DATATYPE)`` starts at
    line 17 col 7, colliding on line/column with an ``INTEGER`` declaration at
    line 17 col 7 inside ``netcdf.inc``.)

Observed failure:
  ``UnitKernel`` stamps unit nodes with a non-zero column (7), so
  ``origin_for`` skipped its ``col == 0`` unit-header token matcher and
  matched the included declaration origin at ``(line=17, col=7)`` once
  ``token_cursor`` was past earlier tokens or reordered by a choice.
  ``source_dummy_params`` then raised ``procedure header has no exact
  SourceToken identity``.
"""

from __future__ import annotations

from tests.unit._helpers import parse_source_file


_INNER_INC = "\n".join(f"      INTEGER PAD_{i}" for i in range(1, 17)) + "\n      INTEGER COLLIDE_AT_17\n"

_OUTER_INC = """\
#ifndef H_GUARD
#define H_GUARD
#define N_SZ 4
#endif
      INTEGER ARR(N_SZ)
#include "inner.inc"
"""

_SOURCE = """\
      SUBROUTINE S1(X)
      INTEGER X
#include "outer.inc"
      ARR = X
      END
      SUBROUTINE PAD6()
      END
      SUBROUTINE PAD8()
      END
      SUBROUTINE PAD10()
      END
      SUBROUTINE PAD12()
      END
      SUBROUTINE PAD14()
      PRINT *, 'PAD14'
      END
      FUNCTION INRANGE(VALUE, DATATYPE)
      DOUBLEPRECISION VALUE
      INTEGER DATATYPE
      INRANGE = VALUE + DATATYPE
      END
      INTEGER FUNCTION PROD(A, B)
      INTEGER A, B
      PROD = A * B
      END
#ifdef FLAG_A
      SUBROUTINE S2()
#include "outer.inc"
      ARR = 1
      END
#else
      SUBROUTINE S2()
#include "outer.inc"
      ARR = 2
      END
#endif
"""


def test_unit_header_token_origin_ignores_included_line_collision(tmp_path):
    (tmp_path / "inner.inc").write_text(_INNER_INC, encoding="utf-8")
    (tmp_path / "outer.inc").write_text(_OUTER_INC, encoding="utf-8")
    src = tmp_path / "unit_header_collision.F"
    src.write_text(_SOURCE, encoding="utf-8")

    inrange_line = next(
        idx for idx, ln in enumerate(_SOURCE.splitlines(), start=1)
        if "FUNCTION INRANGE" in ln
    )
    assert inrange_line == 17
    parsed = parse_source_file(src, include_dirs=[str(tmp_path)])
    assert parsed["status"] == "ok", parsed.get("errors")
