"""A self-contained driver must not include another file's same-named callee.

Source: `benchmarks/lapack/BLAS/TESTING/zblat3.f` — and its 23 siblings
(`sblat1`, `dblat2`, `cblat3`, … plus every `_64` mirror).  Each BLAS test
driver is SELF-CONTAINED: it carries its own auxiliary routines *inside the
same source file*:

    PROGRAM ZBLAT3
    ...
      SUBROUTINE CHKXER( SRNAMT, INFOT, NOUT, LERR, OK )    ! line 3701
      SUBROUTINE XERBLA( SRNAME, INFO )                     ! line 3740

`TESTING/LIN/` ships a *different* `CHKXER` with a coincidentally identical
signature.  The converted caller included that other one's header anyway, so
one translation unit held two declarations of the symbol — both ending in the
same trailing hidden-length default argument:

    zblat3.h:21: error: default argument given for parameter 6 of
      'chkxer_(void*, ..., f2c_i4)' [-fpermissive]
    TESTING/LIN/chkxer.h:9: note: previous declaration

C++ allows a default argument in only one declaration of a function in a
given scope ([dcl.fct.default]/4), which makes this an error rather than a
harmless repeat.

The mechanism is `CrossFileIncludePass`: it resolves a call target through
`func_def_file`.  That map used to hold a **single** file per name (first
wins) — which cannot express "two files define this name" — so a name this
file defines ITSELF was treated as cross-file whenever the other definition
happened to win the map.  It now keeps every defining file and the pass
skips the whole branch for a name the calling file defines, so this test
pins the caller-local rule; `test_name_may_have_several_definers.py` pins
the representation that rule needs.

The fixture reproduces the shape rather than the instance: a driver that
defines and calls its own CHKXER, plus a same-signature CHKXER in a sibling
subtree — the arrangement, not `zblat3.f`.  Compilation is the assertion,
because the defect IS a compile error and a text assertion on the include
list would pass for a fix that merely moved the second declaration elsewhere.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]

# The driver: PROGRAM plus its own CHKXER in the SAME file, called from the
# program body.  The assumed-length CHARACTER dummy is what gives both
# definitions a trailing hidden-length parameter to disagree about.
DRIVER = """\
      PROGRAM DRIVER
      IMPLICIT NONE
      LOGICAL LERR, OK
      INTEGER INFOT, NOUT
      NOUT = 6
      CALL CHKXER( 'DGEMM', 1, NOUT, LERR, OK )
      IF( OK ) PRINT *, 'DRIVER OK'
      END

      SUBROUTINE CHKXER( SRNAMT, INFOT, NOUT, LERR, OK )
      IMPLICIT NONE
      LOGICAL            LERR, OK
      CHARACTER*(*)      SRNAMT
      INTEGER            INFOT, NOUT
      LERR = .TRUE.
      IF( SRNAMT.NE.'DGEMM' ) OK = .FALSE.
      RETURN
      END
"""

# A different file, in a sibling subtree, defining a same-named procedure with
# the same signature.  Without the driver's own definition there is nothing to
# collide with — which is why the driver above must define it too.
OTHER = """\
      SUBROUTINE CHKXER( SRNAMT, INFOT, NOUT, LERR, OK )
      IMPLICIT NONE
      LOGICAL            LERR, OK
      CHARACTER*(*)      SRNAMT
      INTEGER            INFOT, NOUT
      LERR = .TRUE.
      IF( SRNAMT.NE.'DTRSV' ) OK = .FALSE.
      RETURN
      END
"""


def _run(cmd, **kw):
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    kw.setdefault("timeout", 300)
    return subprocess.run(cmd, **kw)


def test_a_self_contained_driver_does_not_include_a_twin_callee(tmp_path):
    """留在 unit —— 判据是「每个 TU **各自**编得过」, 而链接会因**无关原因**失败
    (两个真定义), 语料里它们本来就在不同可执行文件里。codegen_check 不编译
    (convert-only), 表达不了"编得过"。只有 unit 能转译多文件后逐个 fsyntax-only。"""
    """A driver's own callee must not pull in a same-named twin's header."""
    src = tmp_path / "src"
    (src / "BLAS" / "TESTING").mkdir(parents=True)
    (src / "TESTING" / "LIN").mkdir(parents=True)
    (src / "BLAS" / "TESTING" / "driver.f").write_text(DRIVER)
    (src / "TESTING" / "LIN" / "chkxer.f").write_text(OTHER)

    out = tmp_path / "out"
    r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
              str(src), "-o", str(out)])
    cpp = list(out.glob("**/*.cpp"))
    assert cpp, (
        "no .cpp emitted for the twin-callee fixture:\n"
        + (r.stdout or "")[-1500:] + (r.stderr or "")[-500:])

    # Compile each generated unit on its own, NOT linked together.  In the
    # corpus the two CHKXERs belong to different EXECUTABLES (the BLAS test
    # drivers and the TESTING/LIN ones are separate binaries), so they never
    # meet at link time; what matters is that the driver's own translation
    # unit — which includes the twin's header — compiles.  The defect is a
    # declaration conflict inside one TU, so `-fsyntax-only` per file is the
    # faithful check, and linking would fail for an unrelated reason (two
    # genuine definitions of the same procedure, which the real build never
    # puts in one binary).
    for c in cpp:
        r = _run(["g++", "-std=c++17", "-O1", "-I", str(out),
                  "-I", str(out / "runtime"), "-fsyntax-only", str(c)])
        assert r.returncode == 0, (
            f"the generated C++ did not compile ({c.name}) — a driver that "
            "defines its own CHKXER must not also include a same-named "
            "procedure's header from another file, or the symbol gets two "
            "declarations (and two default arguments, which C++ forbids):\n"
            + r.stderr[:2500])


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
