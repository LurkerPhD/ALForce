"""An elemental intrinsic applied to a WHOLE ARRAY must scalarize element-wise.

Source: `benchmarks/lapack/BLAS/TESTING/dblat1.f:781` (and its 11 siblings)::

    CALL TESTDSDOT(REAL(DSDOT(N,REAL(SX),INCX,REAL(SY),INCY)),
         $             REAL(DT7(KN,KI)),REAL(SSIZE1(KN)), .3125E-1)

`DSDOT`'s dummies `SX`/`SY` are arrays, so `REAL(SX)` is an elemental intrinsic
applied to a whole array: Fortran applies it to every element and the result is
an array.  gfortran accepts it.  The generated code called the SCALAR overload
on the array view::

    dblat1.cpp:1269: error: no matching function for call to
      'real(f2c::arr<double, 1>&)'

(4 lines; `REAL(DT7(KN,KI))` and `REAL(SSIZE1(KN))` on the same line are scalar
ELEMENTS and were emitted correctly — so this is not "REAL is mapped wrong", it
is "an ARRAY actual never reached the element-wise path".)

The lowering keeps two sets: `ELEMENTAL_ARRAY_DIRECT` for intrinsics that HAVE
a runtime array overload (the ABS family), and `ELEMENTAL_ARRAY_IMPLIED_DO` for
those that must be applied element-wise through `f2c::ido`.  REAL/DBLE/SNGL are
in NEITHER, so an array actual fell through to the scalar call.  The runtime
has scalar overloads only for all three (`intrinsics.h:276` onward), which is
what makes them implied-DO members.

The fixture mirrors that shape: a subroutine whose dummy is an array, passed to
an elemental conversion intrinsic, then used as a scalar.  It asserts the
compiled PROGRAM's output against gfortran — an element-wise expansion that
produced the wrong number (e.g. applying the conversion to only the first
element) would still compile, and would be the same defect one step further on.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

PROG = """\
      PROGRAM ELTCAST
      INTEGER N
      PARAMETER ( N = 4 )
      REAL SX( N )
      DOUBLE PRECISION DX( N )
      INTEGER I
      DOUBLE PRECISION R
      DOUBLE PRECISION DSUMR, DSUMD
      EXTERNAL DSUMR, DSUMD
      DO 10 I = 1, N
         SX( I ) = I
         DX( I ) = 10 * I
   10 CONTINUE
*     REAL/DBLE of a whole array, passed as a CALL ARGUMENT — the shape
*     dblat1.f:781 uses (`DSDOT(N, REAL(SX), INCX, ...)`).  The callee takes
*     the array, so a one-element-only expansion gives a wrong answer.
*     Two callees so each conversion lands on a dummy of its own width
*     (Fortran rejects passing a REAL(8) array to a REAL(4) dummy).
      R = DSUMR( N, REAL( SX ) )
      R = R + DSUMD( N, DBLE( SX ) )
*     ... and the narrowing direction, REAL of a DOUBLE array.
      R = R + DSUMR( N, REAL( DX ) )
*     A scalar ELEMENT on the same footing stays scalar (the control case
*     that must not be affected by the array path).
      R = R + REAL( DX( 1 ) )
      WRITE(*,'(F12.4)') R
      END

      DOUBLE PRECISION FUNCTION DSUMR( N, A )
      INTEGER N
      REAL A( N )
      INTEGER I
      DSUMR = 0.0D0
      DO 20 I = 1, N
         DSUMR = DSUMR + A( I )
   20 CONTINUE
      END

      DOUBLE PRECISION FUNCTION DSUMD( N, A )
      INTEGER N
      DOUBLE PRECISION A( N )
      INTEGER I
      DSUMD = 0.0D0
      DO 30 I = 1, N
         DSUMD = DSUMD + A( I )
   30 CONTINUE
      END
"""


def _run(cmd, **kw):
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    kw.setdefault("timeout", 300)
    return subprocess.run(cmd, **kw)


@pytest.mark.xfail(
    strict=True,
    reason="unfixed, blocked on R17: adding REAL/DBLE/SNGL to the element-wise "
           "path makes the corpus' `DSDOT(N, REAL(SX), ...)` COMPILE — but the "
           "expansion is f2c::ido, and f2c_arg(implied_do) hands the callee the "
           "address of the GENERATOR object (implied_do has no data()), so the "
           "call silently computes garbage.  Measured with the existing SQRT "
           "path: gfortran prints 10.0000, the generated program prints 0.0000.  "
           "A compile error is the better failure until impl-ied-DO can be "
           "materialized into an f2c::arr at the call site.")
@pytest.mark.skipif(shutil.which("gfortran") is None or shutil.which("g++") is None,
                    reason="gfortran pins the reference and g++ compiles the output")
def test_elemental_conversion_intrinsic_on_a_whole_array(tmp_path):
    """``REAL(array)`` must apply element-wise, and print what gfortran prints."""
    f = tmp_path / "eltcast.f"
    f.write_text(PROG)

    ref = tmp_path / "ref"
    r = _run(["gfortran", "-o", str(ref), str(f)])
    assert r.returncode == 0, (
        f"gfortran rejected the fixture:\n{r.stderr[:1500]}")
    expected = _run([str(ref)]).stdout

    out = tmp_path / "out"
    r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
              str(f), "-o", str(out)])
    cpp = list(out.glob("*.cpp"))
    assert cpp, ("no .cpp emitted:\n"
                 + (r.stdout or "")[-1500:] + (r.stderr or "")[-500:])

    exe = tmp_path / "gen"
    r = _run(["g++", "-std=c++17", "-O1", "-I", str(out),
              "-I", str(out / "runtime"), "-o", str(exe)]
             + [str(p) for p in cpp])
    assert r.returncode == 0, (
        "the generated C++ did not compile — an elemental conversion "
        "intrinsic (REAL/DBLE/SNGL) applied to a whole array must apply to "
        "every element, like SQRT/SIN already do, not call the scalar "
        "overload on the array view:\n" + r.stderr[:2500])

    got = _run([str(exe)]).stdout
    assert got.split() == expected.split(), (
        f"the generated program printed {got.split()!r} where gfortran "
        f"printed {expected.split()!r}")


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))


# ── R17: the blocker itself, independent of which intrinsic expands ──

# SQRT is ALREADY in ELEMENTAL_ARRAY_IMPLIED_DO, so this needs no change to the
# intrinsic sets: it is the implied-DO expansion handed to a callee that is
# broken.  Keeping it separate from the REAL case above is the point — it shows
# the defect is in the expansion's ABI, not in REAL's classification.
PROG_IDO_ARG = """\
      PROGRAM IDOARG
      INTEGER N
      PARAMETER ( N = 4 )
      REAL SX( N )
      INTEGER I
      DOUBLE PRECISION R, FSUM
      EXTERNAL FSUM
      DO 10 I = 1, N
         SX( I ) = I * I
   10 CONTINUE
*     SQRT of a whole array, passed as a CALL ARGUMENT.  The callee reads it
*     as an array, so the generator object must have been materialized first.
      R = FSUM( N, SQRT( SX ) )
      WRITE(*,'(F12.4)') R
      END

      DOUBLE PRECISION FUNCTION FSUM( N, A )
      INTEGER N
      REAL A( N )
      INTEGER I
      FSUM = 0.0D0
      DO 20 I = 1, N
         FSUM = FSUM + A( I )
   20 CONTINUE
      END
"""


@pytest.mark.xfail(
    strict=True,
    reason="unfixed (R17): f2c_arg(f2c::ido(...)) passes the ADDRESS OF THE "
           "GENERATOR, not an array — implied_do has no data(), so f2c_arg "
           "takes &val.  gfortran prints 10.0000; the generated program prints "
           "0.0000.  Needs the implied-DO materialized into an f2c::arr at the "
           "call site (the to_arr() precedent used for bounded slices).")
@pytest.mark.skipif(shutil.which("gfortran") is None or shutil.which("g++") is None,
                    reason="gfortran pins the reference and g++ compiles the output")
def test_an_elemental_expansion_passed_as_a_call_argument(tmp_path):
    """An array-valued elemental call must reach the callee as an array."""
    f = tmp_path / "idoarg.f"
    f.write_text(PROG_IDO_ARG)

    ref = tmp_path / "ref"
    r = _run(["gfortran", "-o", str(ref), str(f)])
    assert r.returncode == 0, f"gfortran rejected the fixture:\n{r.stderr[:1200]}"
    expected = _run([str(ref)]).stdout

    out = tmp_path / "out"
    _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
          str(f), "-o", str(out)])
    cpp = list(out.glob("*.cpp"))
    assert cpp, "no .cpp emitted"

    exe = tmp_path / "gen"
    r = _run(["g++", "-std=c++17", "-O1", "-I", str(out),
              "-I", str(out / "runtime"), "-o", str(exe)]
             + [str(p) for p in cpp])
    assert r.returncode == 0, r.stderr[:2000]

    got = _run([str(exe)]).stdout
    assert got.split() == expected.split(), (
        f"printed {got.split()!r} where gfortran printed {expected.split()!r} "
        "— the element-wise expansion did not reach the callee as an array")
