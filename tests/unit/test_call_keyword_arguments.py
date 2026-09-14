"""CALL keyword arguments must be matched to the dummy, not passed positionally.

Round-25 audit, finding F5 (🔴).  ``parse_call`` runs ``parse_expression()``
per argument, so ``C=3`` becomes a ``BinaryOp("=", C, 3)`` appended in
position and the keyword is never recorded — ``Call`` has no keyword channel.
Measured with a module procedure (the only legal way to use keywords — an
external procedure needs an explicit interface, and gfortran rejects the
keyword form without one)::

    CALL SHOW(1, C=3, B=2)      ! SUBROUTINE SHOW(A, B, C)
    gfortran  : 1 2 3
    generated : 1 3 2

The values ARE swapped, so this is a silent wrong answer, not a lost one.

Zero corpus coverage: neither MYSTRAN nor NASTRAN-95 uses keyword arguments,
so nothing in the e2e/gate can catch it.  That is why the test builds the
program and compares stdout against gfortran rather than asserting on the
emitted text alone.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

ROOT = Path(__file__).resolve().parents[2]

PROG = """\
      MODULE MK
      CONTAINS
      SUBROUTINE SHOW(A, B, C)
      INTEGER A, B, C
      WRITE(*,*) A, B, C
      END SUBROUTINE SHOW
      END MODULE MK

      PROGRAM GAPKW
      USE MK
      CALL SHOW(1, C=3, B=2)
      END
"""

MIXED = """\
      MODULE MKM
      CONTAINS
      SUBROUTINE SHOW2(A, B, C, D)
      INTEGER A, B, C, D
      WRITE(*,*) A, B, C, D
      END SUBROUTINE SHOW2
      END MODULE MKM

      PROGRAM GAPKW3
      USE MKM
      CALL SHOW2(1, D=4, B=2, C=3)
      END
"""


def _run(cmd, **kw):
    import subprocess
    return subprocess.run(cmd, capture_output=True, text=True, timeout=300, **kw)


def _reference(src_text: str, tmp: Path, tag: str) -> str:
    import shutil
    if not shutil.which("gfortran"):
        return ""
    src = tmp / f"{tag}.f90"
    src.write_text(src_text)
    exe = tmp / f"ref_{tag}"
    if _run(["gfortran", str(src), "-o", str(exe)]).returncode != 0:
        return ""
    return _run([str(exe)], cwd=str(tmp)).stdout


def _generated(src_text: str, tmp: Path, tag: str) -> str:
    f = tmp / f"{tag}.f90"
    f.write_text(src_text)
    out = tmp / f"out_{tag}"
    _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
          str(f), "-o", str(out)])
    cpp = list(out.glob("*.cpp"))
    assert cpp, f"no .cpp emitted for {tag}"
    exe = tmp / f"gen_{tag}"
    r = _run(["g++", "-std=c++17", "-O1", "-I", str(out),
              "-I", str(out / "runtime")] + [str(p) for p in cpp] +
             ["-o", str(exe), "-lpthread"])
    assert r.returncode == 0, f"generated C++ did not compile:\n{r.stderr[:1500]}"
    return _run([str(exe)], cwd=str(tmp)).stdout


def test_keyword_arguments_are_matched_to_the_dummy(tmp_path):
    """``CALL SHOW(1, C=3, B=2)`` must print ``1 2 3``, not ``1 3 2``."""
    ref = _reference(PROG, tmp_path, "kw")
    assert ref, "gfortran unavailable or rejects the fixture"
    got = _generated(PROG, tmp_path, "kw")
    assert got == ref, (
        "CALL keyword arguments were passed positionally\n"
        f"  gfortran  : {ref!r}\n  generated : {got!r}")


def test_keyword_and_positional_arguments_mix(tmp_path):
    """Positional before keywords, and keywords out of order."""
    ref = _reference(MIXED, tmp_path, "mix")
    assert ref, "gfortran unavailable or rejects the fixture"
    got = _generated(MIXED, tmp_path, "mix")
    assert got == ref, (
        "mixed positional/keyword arguments were mis-ordered\n"
        f"  gfortran  : {ref!r}\n  generated : {got!r}")


# ── Round-26 audit, R26-1 ────────────────────────────────────────────
# A keyword may NOT skip over an unbound dummy: the omitted middle dummy
# is an OPTIONAL one, and the ABI slot for it must stay a nullptr IN ITS
# POSITION.  The round-25 resolver dropped the keyword binding when it
# saw the gap (correctly refusing to compact), but the call then went out
# with the keyword's value still in its positional slot — so
# `CALL SHOW(1, 2, D=4)` emitted show(1, 2, 4, nullptr): the 4 binds C
# and the required D gets nullptr.  Measured: exit 139 (SIGSEGV), where
# gfortran prints A=1 B=2 Cpr=F D=4.
OPT_SKIP = """\
      MODULE MKO
      CONTAINS
      SUBROUTINE SHOW(A, B, C, D)
      INTEGER, INTENT(IN) :: A, B, D
      INTEGER, OPTIONAL, INTENT(IN) :: C
      WRITE(*,'("A=",I0," B=",I0," Cpr=",L1," D=",I0)') A, B, PRESENT(C), D
      END SUBROUTINE SHOW
      END MODULE MKO

      PROGRAM GAPKWOPT
      USE MKO
      CALL SHOW(1, 2, D=4)
      END
"""


def test_keyword_does_not_skip_an_unbound_optional_dummy(tmp_path):
    """``CALL SHOW(1, 2, D=4)`` (C omitted) must bind D=4, not C=4."""
    ref = _reference(OPT_SKIP, tmp_path, "optskip")
    assert ref, "gfortran unavailable or rejects the fixture"
    got = _generated(OPT_SKIP, tmp_path, "optskip")
    assert got == ref, (
        "a keyword skipped an unbound OPTIONAL dummy and the values shifted\n"
        f"  gfortran  : {ref!r}\n  generated : {got!r}")
