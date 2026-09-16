"""A COMMON character member must be comparable with a CHARACTER dummy.

Source: `benchmarks/lapack/TESTING/EIG/xerbla.f`, built into every `xeigtst*`
and `xdmdeigtst*` binary (and its `_64` mirrors).  It holds its expected
subroutine name in a COMMON block and compares the caller's name against it:

    CHARACTER*(*)      SRNAME
    CHARACTER*32       SRNAMT
    COMMON             / SRNAMC / SRNAMT
    ...
    IF( SRNAME.NE.SRNAMT ) THEN

The converted C++ declared both sides correctly and then could not compare
them:

    xerbla_64.cpp:37: error: no match for 'operator!=' (operand types are
      'f2c::fstring<0>' and 'f2c::common_ref<f2c::fstring<32> >')

The two rendered types are both right — an assumed-length dummy is a
`fstring_view` and a COMMON member is a `common_ref<...>` wrapper — but the
comparison has no candidate.  `common_ref<T>` exposes its value through
`operator T&()`, and C++ does NOT consider a user-defined conversion when
deducing template arguments, so `fstring_view::operator!=(const fstring<M>&)`
cannot deduce `M` from a `common_ref<fstring<32>>`.  The built-in operators do
not apply to class types.  So no candidate exists at all.

The runtime already handles this exact limitation elsewhere and documents why
(see the `common_ref<T>` overload sections in `src/runtime/common.h`: "without
these, pow_int(common_ref<T>, int) would deduce T=common_ref<T> and fail").
Comparison was simply the case that had no overload yet.

Compiled AND run against gfortran, because the dangling half of this defect is
a silent one: a comparison that resolved to the wrong operand (say, ignoring
the COMMON member and comparing a dummy with itself) would compile and quietly
change XERBLA's verdict on every failing LAPACK test.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

# The comparison drives the printed verdict, so the output distinguishes a
# correct implementation from a comparison that always answers the same way.
# Both the "names match" and "names differ" paths are exercised, and the
# COMMON member is set through a second entry point so the wrapped value is
# genuinely read (not optimised to a constant).
PROG = """\
      SUBROUTINE CHK( SRNAME, INFO )
      IMPLICIT NONE
      CHARACTER*(*)      SRNAME
      INTEGER            INFO
      LOGICAL            LERR, OK
      CHARACTER*32       SRNAMT
      INTEGER            INFOT, NOUT
      COMMON             / INFOC / INFOT, NOUT, OK, LERR
      COMMON             / SRNAMC / SRNAMT
      LERR = .TRUE.
      OK = .TRUE.
      IF( SRNAME.NE.SRNAMT ) THEN
         PRINT *, 'NAME MISMATCH'
         OK = .FALSE.
      ELSE
         PRINT *, 'NAME MATCHES'
      END IF
      IF( INFO.NE.INFOT ) PRINT *, 'INFO MISMATCH'
      END

      PROGRAM TXERBLA
      IMPLICIT NONE
      CHARACTER*32       SRNAMT
      INTEGER            INFOT, NOUT
      LOGICAL            OK, LERR
      COMMON             / INFOC / INFOT, NOUT, OK, LERR
      COMMON             / SRNAMC / SRNAMT
      INFOT = 7
      SRNAMT = 'DGEMM'
      CALL CHK( 'DGEMM', 7 )
      CALL CHK( 'DTRSV', 7 )
      CALL CHK( 'DGEMM', 9 )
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
def test_a_common_character_member_compares_with_a_dummy(tmp_path):
    """``SRNAME.NE.SRNAMT`` across COMMON must compile and answer correctly."""
    f = tmp_path / "xerbla.f"
    f.write_text(PROG)

    ref_exe = tmp_path / "ref_xerbla"
    r = _run(["gfortran", "-o", str(ref_exe), str(f)])
    assert r.returncode == 0, (
        f"gfortran rejected the fixture:\n{r.stderr[:1500]}")

    out = tmp_path / "out_xerbla"
    _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
          str(f), "-o", str(out)])
    cpp = list(out.glob("*.cpp"))
    assert cpp, "no .cpp emitted for the COMMON-CHARACTER fixture"

    exe = tmp_path / "gen_xerbla"
    r = _run(["g++", "-std=c++17", "-O1", "-I", str(out),
              "-I", str(out / "runtime")] + [str(p) for p in cpp] +
             ["-o", str(exe), "-lpthread"])
    assert r.returncode == 0, (
        "the generated C++ did not compile — a COMMON CHARACTER member is a "
        "common_ref<> wrapper, and template argument deduction does not see "
        "its `operator T&()`, so a comparison against it needs its own "
        "overload (as pow_int and the bit intrinsics already have):\n"
        + r.stderr[:2000])

    ref = _run([str(ref_exe)], cwd=str(tmp_path))
    got = _run([str(exe)], cwd=str(tmp_path))
    assert got.returncode == 0, (
        f"the generated program crashed:\n{got.stderr[:800]}")

    def _lines(text):
        return [ln.strip() for ln in text.splitlines() if ln.strip()]

    assert _lines(got.stdout) == _lines(ref.stdout), (
        "the COMMON CHARACTER comparison disagrees with gfortran — a "
        "comparison that resolved to the wrong operand still compiles, so "
        "only the answer tells them apart\n"
        f"  gfortran  : {ref.stdout.strip()!r}\n"
        f"  generated : {got.stdout.strip()!r}")


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
