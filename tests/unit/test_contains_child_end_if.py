"""``END IF`` inside a CONTAINS child must not end the enclosing unit.

Source: `benchmarks/lapack/BLAS/TESTING/zblat1.f` (and its 11 siblings).  Its
last unit is ``ZB1NRM2``, which carries an internal function in a CONTAINS
section, and that internal function contains an ``IF`` block::

      SUBROUTINE ZB1NRM2( N, INCX, THRESH )      ! zblat1.f:878
      ...
      RETURN
      CONTAINS
      DOUBLE PRECISION FUNCTION DXVALS( XX, K )  ! zblat1.f:1090
      ...
      IF( K.EQ.1 ) THEN
         X = -Z
      ELSE IF( K.EQ.2 ) THEN
         X = Z
      ELSE IF( K.EQ.3 ) THEN
         X = Z / Z
      END IF                                     ! <-- parsed as the unit's END
      DXVALS = X
      RETURN
      END
      END

``_parse_unit_end`` matched the bare ``END`` keyword and then swallowed
whatever keyword followed it as if it were ``PROGRAM``/``SUBROUTINE``/...
— so ``END IF`` ended ``DXVALS`` (and the CONTAINS section with it).  The
statements after it (``DXVALS = X``, ``RETURN``) were left over and were parsed
as a NEW top-level unit, which the emitter names ``MAIN__``:

    zblat1.cpp:1385: error: redefinition of 'void MAIN__()'
    zblat1.cpp:1389: error: return-statement with a value, in function
      returning 'void' [-fpermissive]
    zblat1.cpp:1399: error: redefinition of 'int main(int, char**)'

— 12 lines across zblat1/dblat1 (x2 for the ILP64 variants).  Note the leaked
body declares ``f2c_r4`` where the source says DOUBLE PRECISION: the whole
unit was mis-parsed, not merely duplicated.

The fixture is built so a fix that merely special-cased the outer file would
not pass: it is a minimal PROGRAM + FUNCTION + CONTAINS child with one plain
``IF`` block, which reproduces the second ``MAIN__`` on its own.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

# A CONTAINS child whose body holds one IF block.  The `END IF` is the trigger.
PROG = """\
      PROGRAM P
      DOUBLE PRECISION D
      DOUBLE PRECISION OUTER
      EXTERNAL OUTER
      D = OUTER( 2 )
      WRITE(*,'(F8.2)') D
      END
      DOUBLE PRECISION FUNCTION OUTER( K )
      INTEGER K
      OUTER = INNER( K )
      RETURN
      CONTAINS
      DOUBLE PRECISION FUNCTION INNER( KK )
      INTEGER KK
      DOUBLE PRECISION X, Z
      Z = 5.0D0
      IF ( KK.EQ.1 ) THEN
         X = -Z
      ELSE IF ( KK.EQ.2 ) THEN
         X = Z
      END IF
      INNER = X
      RETURN
      END
      END
"""


def _run(cmd, **kw):
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    kw.setdefault("timeout", 300)
    return subprocess.run(cmd, **kw)


@pytest.mark.skipif(shutil.which("gfortran") is None or shutil.which("g++") is None,
                    reason="gfortran pins the reference and g++ compiles the output")
def test_end_if_in_a_contains_child_does_not_end_the_unit(tmp_path):
    """The generated unit must define MAIN__ once and print gfortran's answer."""
    f = tmp_path / "t.f"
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
                 + (r.stdout or "")[-1200:] + (r.stderr or "")[-400:])
    text = cpp[0].read_text()

    # The structural assertion first: it names the defect even when the
    # generated file happens to compile (a differently-broken emitter could
    # emit the leaked body under some other name and still link).
    assert len(re.findall(r"\bvoid MAIN__\(\)", text)) == 1, (
        "the unit defines MAIN__ more than once — an `END IF` inside a "
        "CONTAINS child was taken for the unit's own END, so the statements "
        "after it leaked out as a second top-level program:\n"
        + "\n".join(ln for ln in text.splitlines()
                    if "MAIN__" in ln or "int main" in ln))

    exe = tmp_path / "gen"
    r = _run(["g++", "-std=c++17", "-O1", "-I", str(out),
              "-I", str(out / "runtime"), "-o", str(exe)]
             + [str(p) for p in cpp])
    assert r.returncode == 0, (
        "the generated C++ did not compile:\n" + r.stderr[:2000])

    got = _run([str(exe)]).stdout
    assert got.split() == expected.split(), (
        f"printed {got.split()!r} where gfortran printed {expected.split()!r}")


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
