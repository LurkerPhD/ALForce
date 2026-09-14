"""A local array passed to an INTENT(OUT) dummy need not be zero-initialized.

R28-7.  Fortran's INTENT(OUT) contract (F2018 15.5.2.5) makes the actual
argument's prior value **undefined** on entry — a legal callee must assign
every element it later reads.  gfortran exploits this: the caller's
temporary is plain malloc'd memory, never zeroed.  deepf2c instead
constructs ``f2c::arr`` whose owning constructors ``setZero()`` — which
g++ lowers to a calloc — so every such temporary pays a zero-fill the
Fortran reference never performs.

Measured (callgrind, MYSTRAN's heaviest deck, mitc_covariant_strain_
direct_interpolation_): the C++ side spends **1.23B instructions in
calloc (3,956,041 calls)** where the Fortran binary spends **0.18B in
malloc (3,956,040 calls)** — identical call counts, a 6.8x instruction
difference per call, purely from the zero-fill.  This is the single
largest allocator excess in the corpus.

The fix is end-to-end:
  * ``f2c::arr`` gains a ``f2c::no_init`` tag constructor that allocates
    without initializing (mirroring malloc + Fortran UB semantics).
  * lowering marks a local array ``uninitialized`` when every use of it
    — before any read the analysis can see — is as an actual bound to an
    ``INTENT(OUT)`` dummy, or a whole-array assignment.  Both forms
    fully define the array under Fortran rules, so the zero-fill can
    only be observed by a program whose behavior is undefined.
  * The default constructors keep zero-initializing: everything not
    provably defined stays exactly as deterministic as today.

This test pins the three pieces:

1. the runtime tag exists and does not zero (an ``arr`` built with it
   reads back garbage-or-anything — we only assert it compiles and does
   not touch the bytes; determinism is NOT promised);
2. lowering emits the tag for an INTENT(OUT)-actual local (the generated
   text must contain ``f2c::no_init`` on that declaration);
3. lowering does NOT emit it for an ordinary local that is read without
   a covering definition — the default zero-fill must survive there.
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


# ── Case A: local passed as INTENT(OUT) actual — no_init applies ──
CASE_OUT = """\
      SUBROUTINE OUTER(X, Y)
      IMPLICIT NONE
      REAL*8 X, Y
      REAL*8 W(4)
      CALL FILL(W)            ! W is INTENT(OUT) actual: fully defined by callee
      Y = W(1) + W(2) + W(3) + W(4)
      X = Y
      END
      SUBROUTINE FILL(W)
      IMPLICIT NONE
      REAL*8 W(4)
      INTEGER I
      DO I = 1, 4
        W(I) = REAL(I)
      ENDDO
      END
"""

# ── Case B: local read before any definition — no_init must NOT apply ──
CASE_READ = """\
      SUBROUTINE OUTER(X, Y)
      IMPLICIT NONE
      REAL*8 X, Y
      REAL*8 W(4)
      INTEGER I
      Y = 0.0
      DO I = 1, 4
        Y = Y + W(I)          ! reads before any write: undefined in Fortran
      ENDDO
      X = Y
      END
"""


def _generate(src_text: str, tmp: Path, tag: str):
    f = tmp / f"{tag}.f"
    f.write_text(src_text)
    out = tmp / f"out_{tag}"
    r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
              str(f), "-o", str(out)])
    assert r.returncode == 0, r.stderr[-2000:]
    cpps = list(out.rglob("*.cpp"))
    assert cpps, f"no .cpp emitted for {tag}"
    return "\n".join(p.read_text() for p in cpps)


def test_no_init_tag_exists_in_runtime(tmp_path):
    """f2c::no_init must exist and construct an arr without zeroing.

    The tag constructor's contract is allocation-only.  We assert the
    mechanism the way the consumer sees it: constructing with the tag and
    then writing/reading every element yields the written values (the
    tag must not corrupt anything) — and the generated .cpp path in
    tests 2/3 is where the no-zeroing property actually matters.
    """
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
        "f2c::no_init tag constructor missing from array_v2.h "
        f"(arr<T>(f2c::no_init, dims...)):\n{r.stderr[:1500]}")
    r = _run([str(tmp_path / "probe")])
    assert r.returncode == 0, "the no_init constructor corrupted the array"


def test_intent_out_actual_uses_no_init(tmp_path):
    """A local whose only pre-read use is an INTENT(OUT) actual gets the tag.

    gfortran passes uninitialized memory for such actuals (F2018: the
    actual becomes undefined on entry); zero-filling it is work the
    reference never does.  The generated declaration must carry
    f2c::no_init.
    """
    code = _generate(CASE_OUT, tmp_path, "out")
    decls = [ln for ln in code.splitlines()
             if "f2c::arr" in ln and " w(" in ln.replace("w (", "w(")]
    assert decls, "the local W was not emitted as an arr declaration"
    assert any("f2c::no_init" in ln for ln in decls), (
        "local W is only used as an INTENT(OUT) actual before its first "
        "read, but its declaration was emitted zero-initialized:\n"
        + "\n".join(decls))


def test_read_before_definition_keeps_zero_init(tmp_path):
    """A local read before any definition must stay zero-initialized.

    Reading an undefined local is UB in Fortran — but the C++ side has
    always been deterministic here, and that determinism is load-bearing
    for byte-identical output on programs that (illegally) rely on it.
    Only the provably-defined shapes may drop the zero-fill.
    """
    code = _generate(CASE_READ, tmp_path, "read")
    decls = [ln for ln in code.splitlines()
             if "f2c::arr" in ln and " w(" in ln.replace("w (", "w(")]
    assert decls, "the local W was not emitted as an arr declaration"
    assert all("f2c::no_init" not in ln for ln in decls), (
        "local W is read before any definition; emitting f2c::no_init "
        "would make the generated code's output depend on heap garbage:\n"
        + "\n".join(decls))
