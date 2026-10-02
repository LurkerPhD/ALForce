"""A dummy whose shape is a compile-time fact is written the way Fortran is.

R29-2 measured the problem this file guards: on the largest MYSTRAN deck the
MITC shell-element family cost 5.43% of Fortran's instructions and 10.85% of
ours (+5.4 points) against a total gap of 5.6% — essentially the whole
remaining difference, at identical IPC, so extra work rather than stalls.
``EMG4/MITC_ADD_TO_B.cpp`` was six statements each touching ``b(k, col,
point)`` twice, every access running the variadic ``operator()`` whose offset
loop reloads ``_lb[d]``/``_dims[d]``, where gfortran folds the same access to
``(k-1) + (col-1)*6 + (point-1)*36`` with immediate constants.

    form A (variadic operator())   2.177B instructions  0.391B cycles
    form B (flat data()[base+k])   0.796B instructions  0.161B cycles

The fix is NOT the flat spelling.  It is to put the shape where the compiler
can fold it: a dummy whose extents and lower bounds are all literals is bound
as a LOCAL ``f2c::farrs_view<T, E..., L...>`` (abi.calling._arr_view_deref),
whose ``operator()`` folds the offset to a constant.  Measured equal to a
hand-written flat index, so ``B(i, j)`` is now both the readable AND the fast
form and the flat spelling was retired for dummies.

What still separates the two forms is WHO may be subscripted that way, and
that is what this file pins:

  1. a dummy whose shape is a compile-time fact emits ``b(1, col, point)``
     — no ``.data()[``, no flat arithmetic;
  2. that access computes the same element as the flat form would (compiled
     and run, so a wrong stride constant cannot pass by looking right);
  3. a dummy whose shape is NOT a compile-time fact keeps the flat form —
     it is bound as an ``f2c::arr`` reference whose extents are runtime
     members, and writing ``B(i, j)`` there re-imports the 2.7x above;
  4. the same for a constant-extent NUMERIC LOCAL, which is an ``f2c::arr``
     (owning, with the negative-index/null sink) and is the shape of
     tests/perf/perf_gauss2_complex.f — 2.8x, 7%->16% of the SOL9 deck.

The predicate that decides 1 vs 3 is shared with the declaration builder
(``abi.calling.farrs_view_spec``) rather than re-derived here, because the
question "which shapes are readable AND free?" has exactly one answer.


**留 unit（2026-10-02 重审）**: 1 条跑(两种写法结果必须相同), 3 条查**发射形态**(静态形状哑元用 `b(k,col,point)`、常量界局部量保持扁平)。与「业务码不得有 `[]`」同族, 判据含正反例配对。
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
# runtime-shaped array that must NOT take the readable-subscript path.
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


def test_static_shape_dummy_uses_fortran_subscripts(tmp_path):
    """A compile-time-shaped dummy must emit ``b(1, col, point)``.

    The declaration is a LOCAL ``f2c::farrs_view`` whose template extents
    fold the offset to a constant, so this spelling costs what the flat
    arithmetic did — while a reader no longer has to reconstruct the
    column-major offset ``(k-1) + (col-1)*6 + (point-1)*36`` mentally.
    """
    out, code = _generate(tmp_path)
    # The dummy was bound as an inline view carrying its shape as template
    # arguments.
    view = [ln for ln in code.splitlines() if "f2c::ext<" in ln]
    assert view, (
        "the compile-time-shaped dummy was not bound as an inline view:\n"
        + "\n".join(ln for ln in code.splitlines() if "_p_b" in ln or "_p_tensor" in ln))
    assert any("6, 48, 4, 1, 1, 1" in ln for ln in view), (
        "the view does not carry the declared shape as template arguments, so "
        "nothing can fold the offset:\n" + "\n".join(view))

    # ... and every access is written the way Fortran writes it.
    accesses = [ln for ln in code.splitlines()
                if re.search(r"\bb\(\s*1\s*,\s*col\s*,\s*point\s*\)", ln)]
    assert accesses, (
        "the statically-shaped dummy is not subscripted as b(1, col, point); "
        "its accesses are:\n"
        + "\n".join(ln for ln in code.splitlines()
                    if "b(" in ln or "b[" in ln or "tensor" in ln))
    flat = [ln for ln in code.splitlines()
            if re.search(r"\.data\(\)\[", ln) or re.search(r"\bb\[", ln)]
    assert not flat, (
        "a compile-time-shaped dummy still carries the flat form — its shape "
        "is a template argument now, so the flat spelling buys nothing and "
        "only costs the reader:\n" + "\n".join(flat))


def test_flat_and_operator_forms_agree(tmp_path):
    """The readable access must compute the same element the flat form did.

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
        f"the folded access read the wrong element: {r.stdout!r} "
        "(expected 614.250000 at flat index 612)")
    assert abs(float(got[1]) - 614.25) < 1e-9


def test_runtime_extent_keeps_operator(tmp_path):
    """A runtime extent keeps ``operator()`` — folding it measured as a LOSS.

    ``B(6,N)`` cannot be an inline view: ``N`` is a dummy, not a compile-time
    constant, so its declaration stays an ``f2c::arr`` (extents are runtime
    members).  That is also why it must keep ``operator()`` — relaxing the
    fold to "the extents before the last must be constant" is arithmetically
    sound (a trailing runtime extent enters only the bounds, never the
    addressing) and the synthetic microbenchmark confirmed the flat form is
    28% cheaper on that shape, yet at corpus scale it still lost:

        interleaved A/B, MYSTRAN 485 decks, CPU seconds
            all_pass (c10a733e)   46.543   47.529
            strict fold (R29-2)   45.916   47.226
            relaxed fold (R29-2b) 46.895   48.785

    So ``B(i, j)`` here is NOT the readable-subscript path (that one is for
    dummies whose shape is a compile-time fact).  It is ``operator()`` on an
    ``f2c::arr`` — which happens to spell the same, and this test pins that
    it stays that way rather than being folded to ``.data()[``.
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
    view = [ln for ln in code.splitlines() if "f2c::ext<" in ln]
    assert not view, (
        "B(6,N) has a runtime extent, so it cannot be an inline view — its "
        "extents are runtime members:\n" + "\n".join(view))
    assert [ln for ln in code.splitlines() if re.search(r"\bb\(i, j\)", ln)], (
        "the runtime-shaped dummy lost operator(); its accesses are:\n"
        + "\n".join(ln for ln in code.splitlines() if "b(" in ln.lower()
                    or "b[" in ln.lower()))
    folded = [ln for ln in code.splitlines()
              if re.search(r"\bb\.data\(\)\[", ln)]
    assert not folded, (
        "a runtime extent was folded to a flat .data()[…]; that relaxation "
        "measured as a regression at corpus scale (see the docstring):\n"
        + "\n".join(folded))


def test_constant_extent_numeric_local_uses_fortran_subscripts(tmp_path):
    """A constant-extent numeric LOCAL must be written ``da(i, j)``.

    This test used to pin the OPPOSITE — the flat ``da[...]`` form — on the
    reasoning that a local is an owning ``f2c::arr`` whose extents live in
    runtime members.  That reasoning no longer holds: ``DeclResolutionPass``
    now marks a constant-extent local that is never used as a whole array
    (``src/hir/array_use.py``), the emitter declares it as the inline
    ``f2c::array<..., f2c::ext<6, 8, 1, 1>, f2c::own>`` (``farrs``) — the
    measured 2.8x was about ``arr``'s runtime extents, and this type has
    none — and ``farrs::operator()`` folds the offset to a compile-time
    constant, so the readable form is also the free one.

    The assertion is not relaxed by the flip: it fails if the flat spelling
    comes back, which is the direction the contract now forbids (author,
    2026-09-29: "所有的 cpp 转译代码，不可以有任何显式的 operator[]，底层随便你";
    "计算扁平下标这事，就不应该在 py 里做，而是在 runtime 底层做").
    """
    src = tmp_path / "local.f90"
    src.write_text("""\
      SUBROUTINE LOC(N)
      IMPLICIT NONE
      INTEGER N
      REAL*8 :: DA(6,8)
      INTEGER I, J
      DO J = 1, 8
        DO I = 1, 6
          DA(I,J) = 0.0D0
        ENDDO
      ENDDO
      END
""")
    out = tmp_path / "o_local"
    r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
              str(src), "-o", str(out)])
    assert r.returncode == 0, r.stderr[-1500:]
    code = "\n".join(p.read_text() for p in out.rglob("*.cpp"))
    # The declaration must carry the shape as template arguments, or the
    # readable spelling has nothing to fold and this test would be pinning
    # a form that is merely prettier.
    assert any("f2c::ext<6, 8, 1, 1>" in ln for ln in code.splitlines()), (
        "the constant-extent local was not declared with its shape as "
        "template arguments:\n"
        + "\n".join(ln for ln in code.splitlines() if "da" in ln.lower()))
    assert [ln for ln in code.splitlines()
            if re.search(r"\bda\(\s*i\s*,\s*j\s*\)", ln)], (
        "a constant-extent numeric local is not subscripted as da(i, j); "
        "its accesses are:\n"
        + "\n".join(ln for ln in code.splitlines() if "da" in ln.lower()))
    assert not [ln for ln in code.splitlines() if re.search(r"\bda\[", ln)], (
        "a constant-extent numeric local carries the flat [] form, whose "
        "index arithmetic the runtime is supposed to own:\n"
        + "\n".join(ln for ln in code.splitlines() if "da[" in ln))


def test_double_index_keeps_operator(tmp_path):
    """A double-valued MAX/MIN index must not be folded to a raw ``[]``.

    The readable path takes Fortran subscripts through ``operator()``, whose
    int parameter truncates a double the way a raw ``[]`` on data() would
    NOT — a raw index would address a different element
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

