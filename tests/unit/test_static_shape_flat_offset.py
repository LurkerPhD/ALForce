"""Statically-shaped array element access must emit a flat offset.

R29-2.  perf record on the largest MYSTRAN deck, both binaries: the MITC
shell-element family costs 5.43% of Fortran's instructions and 10.85% of
ours (+5.4 points) against a total gap of 5.6% — that family is
essentially the whole remaining difference, at identical IPC (4.06 vs
4.02), so it is extra work rather than stalls.

Mechanism, read off the generated code: ``EMG4/MITC_ADD_TO_B.cpp`` is six
statements, each touching ``b(k, col, point)`` twice.  Every access runs
the variadic ``operator()`` whose offset is computed by a loop over the
rank with ``_lb[d]``/``_dims[d]`` member loads, while gfortran folds the
same access to ``(k-1) + (col-1)*6 + (point-1)*36`` with immediate
constants.  ``_dims``/``_lb`` are runtime members, so g++ cannot fold
them.

Measured on the real shape (B(6,48,4) dummy + TENSOR(3,3), the six
statements of MITC_ADD_TO_B):

    form A (variadic operator())   2.177B instructions  0.391B cycles
    form B (flat data()[base+k])   0.796B instructions  0.161B cycles

2.7x / 2.4x, matching the 2.4x seen on mitc8_b_.  The flat form is
provably identical when the extents are compile-time constants and every
lower bound is 1: no index can go negative, so ``operator()``'s
owning-only negative-index sink is unreachable, and its view path is
exactly ``_p[idx]``.  Dummies (non-owning ``arr(T*, dims)`` views) are the
common shape here.

Pinned here:
  1. a statically-shaped element access emits the flat form;
  2. the flat and operator() forms agree on a real compiled program;
  3. runtime-shaped arrays (extent depends on a variable) keep operator().
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def _run(cmd, **kw):
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    kw.setdefault("timeout", 600)
    return subprocess.run(cmd, **kw)


# A statically-shaped dummy with unit lower bounds — the MITC kernel shape
# (B(6,48,4) and TENSOR(3,3) are the real MYSTRAN declarations), plus a
# runtime-shaped array that must NOT take the flat path.
CASE = """\
      SUBROUTINE ADDT(B, POINT, COL, SCALAR, TENSOR, N, WORK)
      IMPLICIT NONE
      INTEGER N
      REAL*8, INTENT(INOUT) :: B(6,48,4)
      REAL*8, INTENT(IN)    :: TENSOR(3,3)
      REAL*8, INTENT(IN)    :: SCALAR
      REAL*8                :: WORK(N)
      INTEGER, INTENT(IN)   :: POINT, COL
      B(1,COL,POINT) = B(1,COL,POINT) + SCALAR*TENSOR(1,1)
      B(2,COL,POINT) = B(2,COL,POINT) + SCALAR*TENSOR(2,2)
      B(3,COL,POINT) = B(3,COL,POINT) + SCALAR*TENSOR(3,3)
      B(4,COL,POINT) = B(4,COL,POINT) + SCALAR*TENSOR(1,2)
      B(5,COL,POINT) = B(5,COL,POINT) + SCALAR*TENSOR(2,3)
      B(6,COL,POINT) = B(6,COL,POINT) + SCALAR*TENSOR(1,3)
      WORK(COL) = B(1,COL,POINT)
      END
"""


def _generate(tmp: Path, tag: str = "flat") -> str:
    f = tmp / f"{tag}.f"
    f.write_text(CASE)
    out = tmp / f"out_{tag}"
    r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
              str(f), "-o", str(out)])
    assert r.returncode == 0, r.stderr[-2000:]
    cpps = list(out.rglob("*.cpp"))
    assert cpps, f"no .cpp emitted for {tag}"
    return out, "\n".join(p.read_text() for p in cpps)


def test_static_shape_emits_flat_offset(tmp_path):
    """A compile-time-shaped element access must fold to a flat offset.

    The flat form is what lets g++ compute ``(k-1) + (col-1)*6 +
    (point-1)*36`` once, with immediate constants, instead of running the
    variadic offset loop and loading ``_lb``/``_dims`` per access.
    """
    out, code = _generate(tmp_path)
    # The 3-D accesses must fold to a flat, constant-stride address:
    #   b.data()[(point-1)*288 + (col-1)*6 + (1-1)]
    # Every factor in that address has to be a literal, or g++ is back to
    # loading _lb/_dims per access.
    flat = [ln for ln in code.splitlines()
            if re.search(r"\.data\(\)\[[^\]]*\+[^\]]*\]", ln)]
    assert flat, (
        "statically-shaped 3-D access did not fold to a flat subscript — "
        "the variadic operator() loop is still emitted:\n"
        + "\n".join(ln for ln in code.splitlines()
                    if "b(" in ln or "tensor(" in ln))
    assert any(re.search(r"\* *\(*48\)*", ln) for ln in flat), (
        "the folded address lacks the outermost constant stride (48) — "
        "an extent is still a runtime value:\n" + "\n".join(flat))
    bad = [ln for ln in code.splitlines()
           if re.search(r"\bB\d*\s*\(\s*1\s*,", ln)]
    assert not bad, (
        "3-D access still goes through operator() (offset loop + _lb/_dims "
        "loads per access); the MITC kernels are 2.4x Fortran's cost "
        "because of exactly this:\n" + "\n".join(bad))


def test_flat_and_operator_forms_agree(tmp_path):
    """The folded access must compute the same element as operator().

    Compiles the generated unit and runs it against a small driver, so a
    wrong stride constant cannot pass by looking right.
    """
    out, code = _generate(tmp_path, "agree")
    drv = tmp_path / "drv.cpp"
    drv.write_text("""\
#include <cstdio>
#include <cmath>
#include <cstdint>
#define F2C_COMPILER_GFORTRAN
#define F2C_ABI_GFORTRAN
#define F2C_FC_GFORTRAN
#include "runtime/common.h"
#include "runtime/abi_mangle.h"
#include "agree.h"
int main() {
    double b[6*48*4], t[9], work[10];
    for (int i = 0; i < 6*48*4; ++i) b[i] = 0.25 + i;
    for (int i = 0; i < 9; ++i) t[i] = 1.0 + i;
    f2c_i4 point = 3, col = 7, n = 10;
    double scalar = 2.0;
    F2C_ABI_PROC(addt)(b, &point, &col, &scalar, t, &n, work);
    // B(6,48,4): strides are 1, 6, 288, so B(1,7,3) is
    // (1-1) + (7-1)*6 + (3-1)*288 = 612.
    printf("%.6f %.6f\\n", b[612], work[6]);
    return 0;
}
""")
    exe = tmp_path / "agree"
    r = _run(["g++", "-std=c++17", "-O1", "-I", str(out),
              "-I", str(out / "runtime")] + [str(p) for p in out.rglob("*.cpp")]
             + [str(drv), "-o", str(exe), "-lpthread"])
    assert r.returncode == 0, f"generated C++ did not compile:\n{r.stderr[:1200]}"
    r = _run([str(exe)])
    assert r.returncode == 0, r.stderr[:400]
    got = r.stdout.split()
    # b[612] = 0.25 + 612 = 612.25, plus scalar*t(1,1) = 2.0*1.0 -> 614.25
    assert abs(float(got[0]) - 614.25) < 1e-9, (
        f"folded access read the wrong element: {r.stdout!r} "
        "(expected 614.250000 at flat index 612)")
    assert abs(float(got[1]) - 614.25) < 1e-9


def test_runtime_extent_keeps_operator(tmp_path):
    """A runtime extent must keep operator() — folding it REGRESSED.

    Relaxing the gate to "the extents before the last must be constant" is
    arithmetically sound (a trailing runtime extent enters only the bounds,
    never the addressing) and the synthetic microbenchmark confirmed the
    flat form is 28% cheaper on that shape.  At corpus scale it still lost:

        interleaved A/B, MYSTRAN 485 decks, CPU seconds
            all_pass (c10a733e)   46.543   47.529
            strict fold (R29-2)   45.916   47.226
            relaxed fold (R29-2b) 46.895   48.785

    So the strict condition stands and this test pins it: only a fully
    known shape folds, and anything reading a non-PARAMETER symbol keeps
    operator() (which also carries the runtime bounds).
    """
    src = tmp_path / "rtext.f90"
    src.write_text("""\
      SUBROUTINE RTE(B, N)
      IMPLICIT NONE
      INTEGER N
      REAL*8, INTENT(INOUT) :: B(6,N)
      INTEGER I, J
      DO J = 1, N
        DO I = 1, 6
          B(I,J) = 0.0D0
        ENDDO
      ENDDO
      END
""")
    out = tmp_path / "o_rtext"
    r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
              str(src), "-o", str(out)])
    assert r.returncode == 0, r.stderr[-1500:]
    code = "\n".join(p.read_text() for p in out.rglob("*.cpp"))
    assert [ln for ln in code.splitlines() if re.search(r"\bb\(i, j\)", ln)], (
        "B(6,N) with a runtime extent was folded; that relaxation measured "
        "as a regression at corpus scale (see the docstring):\n"
        + "\n".join(ln for ln in code.splitlines() if "b(" in ln.lower()))


def test_double_index_keeps_operator(tmp_path):
    """A double-valued MAX/MIN index must keep operator().

    operator() takes int, so it truncates the fraction; a raw [] on
    data() would not, and would address a different element
    (gap_arpack_lanczos_mij).
    """
    src = tmp_path / "dbl.f90"
    src.write_text("""\
      SUBROUTINE DBLIDX(A, X, Y)
      IMPLICIT NONE
      REAL*8, INTENT(INOUT) :: A(2,2)
      REAL*8, INTENT(IN)    :: X, Y
      A(MAX(1,X), MIN(2,Y)) = 1.0D0
      END
""")
    out = tmp_path / "o_dbl"
    r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
              str(src), "-o", str(out)])
    assert r.returncode == 0, r.stderr[-1500:]
    code = "\n".join(p.read_text() for p in out.rglob("*.cpp"))
    lines = [ln for ln in code.splitlines() if "a(" in ln.lower()]
    assert lines and not [ln for ln in lines if ".data()" in ln], (
        "a double-valued MAX/MIN index was folded to a raw [] on data(), "
        "which does not truncate the way operator()'s int parameter does:\n"
        + "\n".join(lines))
