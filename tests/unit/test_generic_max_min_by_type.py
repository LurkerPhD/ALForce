"""Generic MAX/MIN must pick the runtime helper by operand TYPE.

Round-25 audit, finding F2 (🔴).  Fortran's ``MAX``/``MIN`` are generic: the
result type follows the arguments.  alforce routes the name through a flat
``name -> runtime name`` table::

    "MAX": "f2c::max_double",
    "MIN": "f2c::min_double",

with no type channel, so an INTEGER ``MAX(i, j)`` also becomes
``f2c::max_double``.  Measured against gfortran::

    I = 3; J = 7
    WRITE(*,*) MAX(I, J)
    gfortran  : 7
    generated : 7.0000000000000000

That is a silent wrong answer — list-directed output prints the whole double,
so an integer result is written in real format.

The corpus reaches it too.  ``WRITE_EDAT.f90`` declares::

    CHARACTER(16*BYTE) :: EDAT_DESCR(0:MAX(2*LGUSERIN+LSUSERIN+6,25),METYPE)

which emits ``f2c::max_double(...)`` as an ``f2c::arr`` extent.  There the
truncation through the ``int`` constructor happens to land on the right size,
so nothing failed — the defect was invisible in the one place it is live.

The intent is already written down in ``expr_hir.py``::

    The generic MAX/MIN intrinsics resolve to the double-returning runtime
    functions WHEN ANY ARGUMENT IS DOUBLE

— the table simply does not implement the qualifier.  These tests pin the
behaviour the comment describes.

Which variants exist matters: ``MAX0``/``MAX1``/``AMAX0``/``AMAX1``/``DMAX1``
(and the MIN family) are the explicit-kind forms and stay as they are; only
the bare generic ``MAX``/``MIN`` are type-directed.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def _run(src: str, tmp_path: Path) -> str:
    """Run the real pipeline and return the emitted C++."""
    import subprocess
    f = tmp_path / "u.f"
    f.write_text(src)
    out = tmp_path / "out"
    r = subprocess.run(
        [sys.executable,
         str(Path(__file__).resolve().parents[2] / "scripts_v2" / "run_pipeline.py"),
         str(f), "-o", str(out)],
        capture_output=True, text=True, timeout=300)
    cpp = list(out.glob("*.cpp"))
    assert cpp, f"no .cpp emitted (rc={r.returncode})\n{r.stdout[-1500:]}"
    return cpp[0].read_text()


INTEGER_MAX = """\
      PROGRAM GAPMAX_I
      INTEGER I, J
      I = 3
      J = 7
      WRITE(*,*) MAX(I, J)
      END
"""

REAL_MAX = """\
      PROGRAM GAPMAX_R
      REAL X, Y
      X = 3.0
      Y = 7.0
      WRITE(*,*) MAX(X, Y)
      END
"""

DOUBLE_MAX = """\
      PROGRAM GAPMAX_D
      DOUBLE PRECISION X, Y
      X = 3.0D0
      Y = 7.0D0
      WRITE(*,*) MAX(X, Y)
      END
"""
def test_the_type_directed_table_covers_every_runtime_helper_it_names():
    """Each helper the table names must exist in the runtime.

    A typo here would emit a call to a function that does not compile, and
    the failure would surface as a corpus CPP_BUILD_FAIL rather than as a
    unit failure — so pin the linkage against the header.
    """
    from alforce.intrinsics import TYPE_DIRECTED_INTRINSICS
    # The whole header set, not one file: a helper lives in the header that
    # owns its operand types (a CHARACTER comparison is in
    # ``fortran_string.h``, a numeric one in ``intrinsics.h``), and the
    # question here is whether the name exists in the RUNTIME at all.
    runtime = (Path(__file__).resolve().parents[2]
               / "src" / "alforce" / "runtime")
    header = "\n".join(p.read_text() for p in sorted(runtime.rglob("*.h")))
    missing = []
    for _intr, _by_key in TYPE_DIRECTED_INTRINSICS.items():
        for _key, _rt in _by_key.items():
            _fn = _rt.split("::")[-1]
            if f"{_fn}(" not in header:
                missing.append(f"{_intr}[{_key}] -> {_rt}")
    assert not missing, f"table names runtime helpers that do not exist: {missing}"


def test_explicit_kind_max_variants_are_not_type_directed():
    """(留在 unit —— 与另一条一样 import `src.intrinsics`, 查的是类型导向表这个
    Python 权威。前四条按值的判据已迁: tests/e2e_single/{integer,double,real}_max_by_type.f
    与 integer_max_in_a_dimension_bound.f。)

    MAX0/MAX1/AMAX0/AMAX1/DMAX1 (and MIN*) fix their result type in
    Fortran, so they must stay on the flat table — re-routing them would
    change a correct call.

    Pins the boundary of this fix: only the bare generic names are
    type-directed.
    """
    from alforce.intrinsics import TYPE_DIRECTED_INTRINSICS
    for _explicit in ("MAX0", "MAX1", "AMAX0", "AMAX1", "DMAX1",
                      "MIN0", "MIN1", "AMIN0", "AMIN1", "DMIN1"):
        assert _explicit not in TYPE_DIRECTED_INTRINSICS, (
            f"{_explicit} has a Fortran-fixed result type and must not be "
            f"type-directed")


# ── the mixed-width overloads (a regression my F2 fix exposed) ────────────

MAX_IN_DIM = """\
      PROGRAM GAPMAXDIM
      IMPLICIT NONE
      INTEGER I, J
      CHARACTER(16) :: A(0:MAX(2*2+6,25), 23)
      DO I = 0, MAX(2*2+6,25)
         DO J = 1, 23
            A(I,J) = ' '
         ENDDO
      ENDDO
      A(0,1) = 'BAR'
      WRITE(*,*) A(0,1)
      END PROGRAM GAPMAXDIM
"""
