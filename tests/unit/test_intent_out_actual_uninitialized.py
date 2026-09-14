"""Local-array initialization must follow the reference build's
-finit-local-zero flag, not deepf2c's own policy.

R28-7.  gfortran does NOT zero local arrays by default: -finit-local-zero
is an opt-in code-generation flag (gfortran manual, Code-Gen Options),
and with it off, a local array is plain uninitialized memory — verified
empirically by handing the same stack slot to two callees (the second
reads the first's garbage: 7.77/15.54/... on a dirty stack).  deepf2c
instead zero-filled every owning arr constructor (setZero, which g++
lowers to calloc), paying 1.23B instructions per deck where the Fortran
reference pays 0.18B for the identical 3,956,041 allocation calls.

The rule this implements (user directive, 2026-09-14): a flag that
changes gfortran's code generation (-fno-automatic, -finit-local-zero)
must change ours the same way.  deepf2c does not defend what the Fortran
compiler does not defend — reading an undefined local is UB in Fortran
too, and the corpus (485 MYSTRAN decks, byte-compared) reads none.

Behavior:
* flag OFF (gfortran default) → owning arr constructors do not zero;
  reading before writing is UB exactly as in Fortran.
* flag ON (--finit-local-zero) → locals zero-init, mirroring gfortran's
  flag (INTEGER/REAL/COMPLEX to zero).

The DATA-initializer constructor keeps zero-filling regardless: Fortran
DATA static-init semantics (unlisted elements stay zero) is DEFINED
behavior, not flag-dependent.

Pinned here: (1) the runtime no_init tag exists; (2) default (flag-off)
conversion produces non-zeroing declarations — red today, since the
constructors still setZero; (3) --finit-local-zero keeps zeroing; (4)
DATA semantics survives in both modes.
"""

from __future__ import annotations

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


# A local array passed to an INTENT(OUT) dummy then read — legal Fortran
# (the callee defines it).  Its declaration must not zero-fill when the
# reference build runs without -finit-local-zero.
CASE = """\
      PROGRAM P
      REAL*8 X, Y
      X = 0.0
      Y = 0.0
      CALL OUTER(X, Y)
      WRITE(*, '(F8.2)') Y
      END
      SUBROUTINE OUTER(X, Y)
      IMPLICIT NONE
      REAL*8 X, Y
      REAL*8 W(4)
      CALL FILL(W)
      Y = W(1) + W(2) + W(3) + W(4)
      X = Y
      END
      SUBROUTINE FILL(W)
      IMPLICIT NONE
      REAL*8, INTENT(OUT) :: W(4)
      INTEGER I
      DO I = 1, 4
        W(I) = REAL(I)
      ENDDO
      END
"""


def _generate(tmp: Path, tag: str, extra_args: list = ()) -> str:
    f = tmp / f"{tag}.f"
    f.write_text(CASE)
    out = tmp / f"out_{tag}"
    r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
              str(f), "-o", str(out), *extra_args])
    assert r.returncode == 0, r.stderr[-2000:]
    cpps = list(out.rglob("*.cpp"))
    assert cpps, f"no .cpp emitted for {tag}"
    return "\n".join(p.read_text() for p in cpps)


def _w_decls(code: str) -> list:
    """The OWNING local W declaration lines (the dummy view has _p_w)."""
    return [ln for ln in code.splitlines()
            if "f2c::arr" in ln and " w(" in ln.replace("w (", "w(")
            and "_p_w" not in ln]


def test_no_init_tag_exists_in_runtime(tmp_path):
    """f2c::no_init must construct an arr without corrupting element access."""
    probe = tmp_path / "probe.cpp"
    probe.write_text("""\
#define F2C_COMPILER_GFORTRAN
#define F2C_ABI_GFORTRAN
#define F2C_FC_GFORTRAN
#include "runtime/common.h"
#include <cassert>
int main() {
    f2c::arr<double, 1> a(f2c::no_init, 4);
    for (int i = 1; i <= 4; ++i) a(i) = 3.0 * i;
    double s = 0; for (int i = 1; i <= 4; ++i) s += a(i);
    assert(s == 30.0);
    return 0;
}
""")
    r = _run(["g++", "-std=c++17", "-O1", "-I", str(ROOT / "src"),
              str(probe), "-o", str(tmp_path / "probe")])
    assert r.returncode == 0, (
        "f2c::no_init tag constructor missing from array_v2.h:\n"
        f"{r.stderr[:1500]}")
    r = _run([str(tmp_path / "probe")])
    assert r.returncode == 0, "the no_init constructor corrupted the array"


def test_default_conversion_does_not_zero_locals(tmp_path):
    """Flag off (gfortran default): owning arr declarations must not zero.

    gfortran passes uninitialized memory; matching it is the only
    behavior-faithful choice, and the corpus (485 decks byte-compared)
    contains no read of an undefined local.  RED today: the constructors
    still setZero.
    """
    code = _generate(tmp_path, "dflt")
    decls = _w_decls(code)
    assert decls, "the local W was not emitted as an owning arr declaration"
    assert all("no_init" in ln for ln in decls), (
        "default conversion zero-fills local arrays (no no_init tag), but "
        "the reference build runs gfortran WITHOUT -finit-local-zero — "
        "locals are uninitialized there.  The zero-fill is 1.23B "
        "instructions/deck the reference never spends:\n"
        + "\n".join(decls))


def test_finit_local_zero_zeroes_locals(tmp_path):
    """--finit-local-zero: locals zero-init, mirroring the gfortran flag."""
    code = _generate(tmp_path, "flz", ["--finit-local-zero"])
    decls = _w_decls(code)
    assert decls, "the local W was not emitted as an owning arr declaration"
    assert not any("f2c::no_init" in ln for ln in decls), (
        "--finit-local-zero must restore zero-initialization "
        "(gfortran -finit-local-zero semantics), but the declaration is "
        "uninitialized:\n" + "\n".join(decls))


def test_data_initializer_still_zeroes(tmp_path):
    tmp = tmp_path
    """DATA semantics is defined Fortran behavior, never flag-dependent.

    A DATA value list fills in column-major order and unmentioned
    elements stay zero.  The generated program's OUTPUT must reflect
    that (V = 7 8 0 0) in the default (no -finit-local-zero) mode.
    """
    src = tmp / "data.f"
    src.write_text("""\
      PROGRAM PD
      INTEGER V(4)
      DATA V / 7, 8 /
      WRITE(*, '(4I3)') V
      END
""")
    out = tmp / "out_data"
    r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
              str(src), "-o", str(out)])
    assert r.returncode == 0, r.stderr[-1500:]
    cpps = list(out.rglob("*.cpp"))
    assert cpps, "no .cpp emitted"
    gfortran_ref = tmp / "ref_data"
    r = _run(["gfortran", "-o", str(gfortran_ref), str(src)])
    assert r.returncode == 0, f"gfortran rejected the fixture:\n{r.stderr[:800]}"
    ref = _run([str(gfortran_ref)], cwd=tmp).stdout.strip()
    exe = tmp / "gen_data"
    r = _run(["g++", "-std=c++17", "-O1", "-I", str(out),
              "-I", str(out / "runtime")] + [str(p) for p in cpps] +
             ["-o", str(exe), "-lpthread"])
    assert r.returncode == 0, f"generated C++ did not compile:\n{r.stderr[:800]}"
    got = _run([str(exe)], cwd=tmp).stdout.strip()
    assert got == ref, (
        "DATA unlisted-elements-stay-zero semantics changed: "
        f"gfortran {ref!r} vs generated {got!r}")
