"""A typed FUNCTION's ``*N`` suffix must mean the same thing as a variable's.

``COMPLEX*N`` counts TOTAL storage bytes; REAL and INTEGER ``*N`` count the
element's own width.  For COMPLEX those differ by the component count, so the
parser normalises a COMPLEX ``*N`` to a component kind (N/2) — and it does so
in exactly one of its two ``*N`` suffix parsers::

    _parse_kind_suffix       (a variable declaration)  -> kind = kind // 2
    _parse_return_type_suffix(a FUNCTION header)       -> (no such line)

Source: `benchmarks/lapack/BLAS/TESTING/zblat2.f`, which declares its
in-file helper as a typed function::

    COMPLEX*16         ZBEG                                  ! line 2891
    EXTERNAL           ZBEG
    A( I, J ) = ZBEG( RESET ) + TRANSL                       ! line 2911
    COMPLEX*16 FUNCTION ZBEG( RESET )                        ! line 3271

The header therefore carried ``return_kind = 16`` where 16 is a byte count,
while the value consumer reads a kind; `type_mapping` answers a COMPLEX kind of
16 with ``f2c_c32`` (its 32-byte quad complex), so the generated call had the
wrong type on one side of every operator::

    zblat2.cpp:2588: error: no match for 'operator+' (operand types are
      'f2c_c32' and 'f2c_c16')

``ZDOTC``/``ZDOTU`` (zblat1.f:389) hit it through the same path, as
``f2c_c16 = f2c_c32``.

The fixture pins the disagreement at its source instead of restating the rule:
it declares the SAME type twice — once as a variable, once as a function
result — and requires the two to agree, because Fortran gives them one meaning.
REAL*8 rides along because its bytes and its component width coincide: a fix
that divided unconditionally would break it, and this test would say so.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

# COMPLEX*16 as a variable and as a function result (must agree), plus REAL*8
# in both roles (whose `*N` needs no normalisation — the regression pin).
PROG = """\
      PROGRAM CXRT
      COMPLEX*16 Z
      COMPLEX*16 ZBEG
      REAL*8     R
      REAL*8     RBEG
      EXTERNAL   ZBEG, RBEG
      Z = ZBEG( 2 )
      R = RBEG( 2 )
      WRITE(*,'(2F12.4)') DBLE(Z), R
      END
      COMPLEX*16 FUNCTION ZBEG( N )
      INTEGER N
      ZBEG = DCMPLX( 1.5D0*N, -2.5D0*N )
      END
      REAL*8 FUNCTION RBEG( N )
      INTEGER N
      RBEG = 3.5D0*N
      END
"""


def _run(cmd, **kw):
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    kw.setdefault("timeout", 300)
    return subprocess.run(cmd, **kw)


@pytest.mark.skipif(shutil.which("gfortran") is None or shutil.which("g++") is None,
                    reason="gfortran and g++ are both required to pin both sides")
def test_a_typed_function_suffix_means_what_a_variable_suffix_means(tmp_path):
    """``COMPLEX*16 FUNCTION`` and ``COMPLEX*16 ::`` must give one C++ type."""
    f = tmp_path / "cxrt.f"
    f.write_text(PROG)

    ref = tmp_path / "ref"
    r = _run(["gfortran", "-o", str(ref), str(f)])
    assert r.returncode == 0, f"gfortran rejected the fixture:\n{r.stderr[:1200]}"
    expected = _run([str(ref)]).stdout

    out = tmp_path / "out"
    r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
              str(f), "-o", str(out)])
    cpp = list(out.glob("*.cpp"))
    assert cpp, ("no .cpp emitted:\n"
                 + (r.stdout or "")[-1200:] + (r.stderr or "")[-500:])

    exe = tmp_path / "gen"
    r = _run(["g++", "-std=c++17", "-O1", "-I", str(out),
              "-I", str(out / "runtime"), "-o", str(exe)]
             + [str(p) for p in cpp])
    assert r.returncode == 0, (
        "the generated C++ did not compile — a typed function's `*N` suffix "
        "must resolve to the same C++ type as the same suffix on a variable "
        "(COMPLEX*16 is 16 storage bytes = two 8-byte components, i.e. "
        "f2c_c16, not the 32-byte quad type):\n" + r.stderr[:2500])

    got = _run([str(exe)]).stdout
    assert got.split() == expected.split(), (
        f"the generated program printed {got.split()!r} where gfortran "
        f"printed {expected.split()!r}")


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
