"""A COMPLEX PARAMETER built from a REAL expression must still be complex.

Source: `benchmarks/lapack/BLAS/SRC/crotg.f90` (and `zrotg`, `clartg`,
`zlartg`, `clarnd` …), which open with

    complex(wp), parameter :: czero = 0.0_wp
    complex(wp), parameter :: cone  = 1.0_wp

The converted C++ declared them as a scalar double literal:

    crotg.cpp:16: error: conversion from 'double' to 'f2c_c8' is ambiguous
      candidate: f2c_c8::f2c_c8(f2c_r4, f2c_r4)
      candidate: f2c_c8::f2c_c8(int)

`f2c_c8` has both `(int)` and `(f2c_r4, f2c_r4 = 0)` constructors, and a
`double` converts to either in one standard conversion of equal rank, so the
bare literal is ambiguous — the code does not compile at all.

The root cause is one level up from the ambiguity: Fortran's COMPLEX constant
is a TYPED value, and a real literal in a COMPLEX context is its real part
with an implied zero imaginary part.  Rendering just the scalar loses the type
entirely, and the ambiguity is only how that loss surfaces here — the same
loss would put a `f2c_r4` where a `f2c_c8` was needed anywhere the constructor
happened not to be ambiguous.

The fold already has the declaration's type in hand: `resolve_hir_param_expr`
takes `target_cpp_type` (its `{w}` placeholders resolve from it).  This case
pins that a real initializer for a COMPLEX declaration renders as the
two-component form, and compares the compiled result against gfortran.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

# The initializer reaches the PARAMETER through a named REAL constant as well
# as a bare literal, because the two are separate paths in the fold (a
# HirVariable read from the constant table, and a HirLiteral) and LAPACK uses
# both spellings.  The values are printed so a wrong-but-compiling result
# (the silent half of this defect) cannot pass.
PROG = """\
      PROGRAM TCPARAM
      IMPLICIT NONE
      INTEGER, PARAMETER :: WP = KIND(1.E0)
      COMPLEX(WP), PARAMETER :: CZERO = 0.0_WP
      COMPLEX(WP), PARAMETER :: CONE  = 1.0_WP
      REAL(WP), PARAMETER :: RHALF = 0.5_WP
      COMPLEX(WP), PARAMETER :: CHALF = RHALF
      COMPLEX(WP), PARAMETER :: CTWO  = 2.5_WP
      PRINT *, 'CZERO ', CZERO
      PRINT *, 'CONE  ', CONE
      PRINT *, 'CHALF ', CHALF
      PRINT *, 'CTWO  ', CTWO
      PRINT *, 'R(C)  ', REAL(CONE), AIMAG(CONE)
      PRINT *, 'R(CH) ', REAL(CHALF), AIMAG(CHALF)
      IF (CZERO .EQ. CHALF) PRINT *, 'BAD COMPARE'
      END
"""


def _run(cmd, **kw):
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    kw.setdefault("timeout", 300)
    return subprocess.run(cmd, **kw)


@pytest.mark.skipif(
    shutil.which("gfortran") is None or shutil.which("g++") is None,
    reason="gfortran and g++ are both required to pin the reference side")
def test_a_complex_parameter_from_a_real_initializer(tmp_path):
    """``COMPLEX, PARAMETER :: C = 1.0`` must render as a complex value."""
    f = tmp_path / "cparam.f"
    f.write_text(PROG)

    ref_exe = tmp_path / "ref_cparam"
    r = _run(["gfortran", "-o", str(ref_exe), str(f)])
    assert r.returncode == 0, (
        f"gfortran rejected the fixture:\n{r.stderr[:1500]}")

    out = tmp_path / "out_cparam"
    _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
          str(f), "-o", str(out)])
    cpp = list(out.glob("*.cpp"))
    assert cpp, "no .cpp emitted for the COMPLEX-PARAMETER fixture"

    exe = tmp_path / "gen_cparam"
    r = _run(["g++", "-std=c++17", "-O1", "-I", str(out),
              "-I", str(out / "runtime")] + [str(p) for p in cpp] +
             ["-o", str(exe), "-lpthread"])
    assert r.returncode == 0, (
        "the generated C++ did not compile — a COMPLEX PARAMETER whose "
        "initializer is REAL must render as the complex form, not the bare "
        "scalar (f2c_c8 is ambiguous between (int) and (f2c_r4, f2c_r4)):\n"
        + r.stderr[:2000])

    ref = _run([str(ref_exe)], cwd=str(tmp_path))
    got = _run([str(exe)], cwd=str(tmp_path))
    assert got.returncode == 0, (
        f"the generated program crashed:\n{got.stderr[:800]}")

    def _values(text):
        """The printed complex values, whitespace-normalised for comparison."""
        return [ln.split() for ln in text.splitlines() if ln.strip()]

    assert _values(got.stdout) == _values(ref.stdout), (
        "the COMPLEX PARAMETER differs from gfortran's — the imaginary part "
        "must be zero and the real part must survive\n"
        f"  gfortran  : {ref.stdout.strip()!r}\n"
        f"  generated : {got.stdout.strip()!r}")


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
