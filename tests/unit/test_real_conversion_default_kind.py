"""``REAL(x)`` must convert to the operand's DEFAULT kind, width included.

Source: `benchmarks/lapack/BLAS/TESTING/dblat1.f:781` —::

    CALL TESTDSDOT(REAL(DSDOT(N,REAL(SX),INCX,REAL(SY),INCY)),
         $             REAL(DT7(KN,KI)),REAL(SSIZE1(KN)), .3125E-1)

``TESTDSDOT`` declares ``SCOMP,STRUE,SSIZE,SFAC`` all ``REAL``, and the file
is compiled WITHOUT ``-r8`` — so every ``REAL(...)`` above is a conversion to
4-byte reals, and the well-known ``REAL(large DP expression)`` idiom is a
NARROWING.

The runtime's ``REAL`` is kind-unaware: ``f2c::real(f2c_r8)`` returns
``f2c_r8`` (the identity — correct only as an expression's VALUE).  As a CALL
ARGUMENT the width IS the ABI, so the callee read a 4-byte float out of the
first half of an 8-byte double and printed

    0.0000        where gfortran prints 1.5000

— a silent wrong value in code that COMPILES, which is why the fixture asserts
the printed number and not merely that it builds.

The second test pins the other half of the rule (F2018 16.9.163): ``REAL`` of
a COMPLEX takes its COMPONENT kind, so ``REAL(COMPLEX*16)`` must stay 8-byte.
A blanket ``static_cast<f2c_r4>`` would pass a ``DOUBLE PRECISION`` result to
a caller expecting full precision — the first fix attempt did exactly that and
narrowed 1/3 to 0.33333334326744080.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

# REAL(dp expression) → a REAL dummy.  `R` (assigned the same conversion) is
# the control: it must hold the SAME narrowed value the callee received.
PROG_NARROW = """\
      PROGRAM NARROW
      DOUBLE PRECISION D
      REAL R
      D = 3.0D0 / 2.0D0
      R = REAL( D )
      CALL SUBR( REAL( D ) )
      WRITE(*,'(F12.4)') R
      END

      SUBROUTINE SUBR( A )
      REAL A
      WRITE(*,'(F12.4)') A
      END
"""

# REAL(COMPLEX*16) → DOUBLE PRECISION.  DCMPLX makes the operand a true
# COMPLEX*16 (the plain CMPLX would be kind 4 and prove nothing).
PROG_COMPLEX = """\
      PROGRAM CXKIND
      DOUBLE PRECISION T8, R8
      COMPLEX*16 Z16
      REAL T4, R4
      COMPLEX*8 Z8
      T8 = 1.0D0 / 3.0D0
      T4 = 1.0E0 / 3.0E0
      Z16 = DCMPLX( T8, 0.0D0 )
      Z8  = CMPLX( T4, 0.0E0 )
      R8 = REAL( Z16 )
      R4 = REAL( Z8 )
      WRITE(*,'(F25.17)') R8
      WRITE(*,'(F25.17)') R4
      END
"""


def _run(cmd, **kw):
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    kw.setdefault("timeout", 300)
    return subprocess.run(cmd, **kw)


def _generate_and_run(tmp_path, prog, stem):
    f = tmp_path / f"{stem}.f"
    f.write_text(prog)

    ref = tmp_path / "ref"
    r = _run(["gfortran", "-o", str(ref), str(f)])
    assert r.returncode == 0, f"gfortran rejected the fixture:\n{r.stderr[:1200]}"
    expected = _run([str(ref)]).stdout

    out = tmp_path / "out"
    r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
              str(f), "-o", str(out)])
    cpp = list(out.glob("*.cpp"))
    assert cpp, ("no .cpp emitted:\n"
                 + (r.stdout or "")[-1500:] + (r.stderr or "")[-500:])
    exe = tmp_path / "gen"
    r = _run(["g++", "-std=c++17", "-O1", "-I", str(out),
              "-I", str(out / "runtime"), "-o", str(exe)] + [str(p) for p in cpp])
    assert r.returncode == 0, (
        "the generated C++ did not compile:\n" + r.stderr[:2500])
    return _run([str(exe)]).stdout, expected, cpp[0].read_text()


@pytest.mark.skipif(shutil.which("gfortran") is None or shutil.which("g++") is None,
                    reason="gfortran pins the reference and g++ compiles the output")
def test_real_of_a_double_argument_narrows_to_the_default_kind(tmp_path):
    """``REAL(dp)`` must arrive at a ``REAL`` dummy as the 4-byte value."""
    got, expected, text = _generate_and_run(tmp_path, PROG_NARROW, "narrow")
    assert got.split() == expected.split(), (
        f"the generated program printed {got.split()!r} where gfortran printed "
        f"{expected.split()!r} — REAL(double) must convert to the default real "
        "kind (4 bytes here), not pass the 8-byte double through:\n"
        + "\n".join(ln for ln in text.splitlines() if "real" in ln.lower())[:800])


@pytest.mark.skipif(shutil.which("gfortran") is None or shutil.which("g++") is None,
                    reason="gfortran pins the reference and g++ compiles the output")
def test_real_of_a_complex_takes_the_component_kind(tmp_path):
    """``REAL(COMPLEX*16)`` must stay DOUBLE PRECISION (a component kind)."""
    got, expected, text = _generate_and_run(tmp_path, PROG_COMPLEX, "cxkind")
    assert got.split() == expected.split(), (
        f"the generated program printed {got.split()!r} where gfortran printed "
        f"{expected.split()!r} — REAL of a COMPLEX result takes the COMPONENT "
        "kind, so REAL(COMPLEX*16) is a DOUBLE PRECISION result and must not be "
        "narrowed to the file's default real:\n"
        + "\n".join(ln for ln in text.splitlines() if "real" in ln.lower())[:800])


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
