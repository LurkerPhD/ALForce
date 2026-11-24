"""``ETIME`` must be usable in its FUNCTION form, not only as a CALL.

Source: benchmarks/lapack/INSTALL/dsecnd_INT_ETIME.f (and the seven sibling
timing variants beside it) — the stem the LAPACK EDD loop stops on:

      REAL               TARRAY( 2 )
      INTRINSIC          ETIME
      T1 = ETIME( TARRAY )
      DSECND = TARRAY( 1 )

GNU Fortran provides ``ETIME`` two ways, and this file uses the second::

    CALL ETIME(ARRAY, TOTIM)   ! subroutine: writes ARRAY(1)=user, (2)=system,
                               ! and TOTIM = the total
    T = ETIME(ARRAY)           ! function:   writes the same ARRAY slots and
                               ! RETURNS the total

The overlay's converted ``dsecnd_INT_ETIME.cpp`` emitted::

    t1 = f2c::etime(tarray);

against a runtime holding only the two-argument subroutine, and the mixed
build died on it (``build_lapack/f2c_log/INSTALL/dsecnd_INT_ETIME.log``)::

    INSTALL/dsecnd_INT_ETIME.cpp:16:21: error: cannot convert
      'f2c::arr<float>' to 'f2c_r4*' {aka 'float*'}
       16 |     t1 = f2c::etime(tarray);
    src/runtime/intrinsics.h:975: note: initializing argument 1 of
      'void f2c::etime(f2c_r4*, f2c_r4*)'

Two independent gaps produced that one line, and this case pins both:

1. The runtime has no function-form overload.  gfortran's own two shapes are
   one measurement, so the function form is the subroutine plus a return of
   the total — not a second computation.

2. The lowering never applied the ABI the intrinsic is registered with.
   ``BUILTIN_ARG_STRATEGY`` (src/intrinsics.py) records
   ``"etime": "addr_for_scalar"`` — an ARRAY actual must be passed as its data
   pointer, not as the ``f2c::arr`` object.  The STATEMENT path honoured it
   (``call_hir._wrap_arg_addr_for_scalar``); the EXPRESSION path
   (``expr_hir._lower_intrinsic_call``) built its argument list straight from
   ``lower_expr`` and passed the object.  One ABI decision, two paths, only one
   of them following it — which is why the gap survived a runtime that
   documents the array convention.

The failure is at COMPILE time, so a text assertion on the emitted call would
be a proxy for the symptom; this case compiles the generated C++ instead, and
then checks the semantics against gfortran.  The comparison is made
timing-independent — an ETIME result differs every run — by having the Fortran
assert the invariant and print a fixed word: the total equals
ARRAY(1) + ARRAY(2) and neither slot is negative, which is true of gfortran's
answer and must be true of ours.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]

# A busy loop first, so the user-time slot is genuinely non-zero: without it
# ARRAY(1) is 0.0 and the invariant "total == user + system" holds trivially
# for any implementation, including one that fills nothing.
PROG = """\
      PROGRAM GAPETIME
      REAL TARRAY(2), T1, S
      INTEGER I, J
      INTRINSIC ETIME
      J = 0
      DO 10 I = 1, 300000
        J = J + I
   10 CONTINUE
      T1 = ETIME(TARRAY)
      S = TARRAY(1) + TARRAY(2)
      IF (J .LE. 0) THEN
        PRINT *, 'LOOP ELIDED'
      ELSE IF (ABS(T1 - S) .LT. 1.0E-4) THEN
        PRINT *, 'ETIME TOTAL IS USER PLUS SYSTEM'
      ELSE
        PRINT *, 'ETIME TOTAL DISAGREES'
      END IF
      IF (TARRAY(1) .GE. 0.0 .AND. TARRAY(2) .GE. 0.0) THEN
        PRINT *, 'SLOTS NON-NEGATIVE'
      ELSE
        PRINT *, 'SLOTS NEGATIVE'
      END IF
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
def test_etime_function_form_compiles_and_agrees_with_gfortran(tmp_path):
    """``T1 = ETIME(TARRAY)`` must compile and return the total.

    留在 unit, 不迁 e2e —— 判据 `ABS(T1 - TARRAY(1) - TARRAY(2)) < 1e-4`
    对**计时器分辨率**敏感, 而 e2e 恒用 `-O3 -DNDEBUG` 编参考侧:
    实测同一份源码 `-O0` 6/6 印 `IS USER PLUS SYSTEM`, `-O3` 6/6 印
    `DISAGREES`(去掉计算循环后结论不变, 故不是循环被折衷)。裸 `gfortran`
    (本文件用的)默认 `-O0`, 这正是这条判据成立的前提。

    另: `INTRINSIC ETIME` 语句也必须去掉 —— ETIME 不是标准内建, ifort 直接
    `error #6407` 拒绝, 带着它连参考侧都编不出来。
    """
    f = tmp_path / "etime.f"
    f.write_text(PROG)

    ref_exe = tmp_path / "ref_etime"
    r = _run(["gfortran", "-o", str(ref_exe), str(f)])
    assert r.returncode == 0, (
        f"gfortran rejected the fixture:\n{r.stderr[:1500]}")

    out = tmp_path / "out_etime"
    _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
          str(f), "-o", str(out)])
    cpp = list(out.glob("*.cpp"))
    assert cpp, "no .cpp emitted for the ETIME fixture"

    exe = tmp_path / "gen_etime"
    r = _run(["g++", "-std=c++17", "-O1", "-I", str(out),
              "-I", str(out / "runtime")] + [str(p) for p in cpp] +
             ["-o", str(exe), "-lpthread"])
    assert r.returncode == 0, (
        "the generated C++ for ETIME's function form did not compile — the "
        "intrinsic is registered `addr_for_scalar`, so an array actual must be "
        "passed as its data pointer:\n" + r.stderr[:2000])

    ref = _run([str(ref_exe)], cwd=str(tmp_path))
    got = _run([str(exe)], cwd=str(tmp_path))
    assert got.returncode == 0, (
        f"the generated ETIME program crashed:\n{got.stderr[:800]}")
    assert got.stdout == ref.stdout, (
        "ETIME semantics differ from gfortran — gfortran returns the total "
        "and fills ARRAY(1)/ARRAY(2) with user/system time\n"
        f"  gfortran  : {ref.stdout.strip()!r}\n"
        f"  generated : {got.stdout.strip()!r}")


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
