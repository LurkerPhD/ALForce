"""Under ``-fno-automatic``, a CONTAINS child's own locals need static storage.

``-fno-automatic`` means every local object of a procedure has static storage
— that is the whole meaning of the flag, and gfortran implements it that way
(verified: a contained subroutine's ``REAL(8) :: TMP(3)`` lands in ``.bss``
as ``tmp.3``).  An internal subprogram is a procedure in its own right, so
this covers its locals too.

deepf2c already models that at the HIR level:
``save_param_pass._mark_fno_automatic_save`` marks every unit-local ``is_save``
and ``_scan_hir`` recurses through ``HirUnit.contains``, so the child's
symbols are marked.  But the emitted C++ for a CONTAINS child is a LAMBDA, and
the literal-extent arrays declared inside it were still emitted as plain
function-locals — constructed and destroyed on every CALL, one heap
allocation each for data gfortran never allocates at all.

Source: MYSTRAN ``Source/EMG/EMG4/MITC4_COVARIANT_STRAIN_DIRECT_INTERPOLATION.f90``,
whose ``ADD_TERM_M`` / ``ADD_TERM_B`` (both CONTAINS children) declare
``REAL(DOUBLE) :: DUMDRS(3)`` / ``DUMA(3)`` / ``DUMB(3)``.  On the deck
``S30 mitc4 thermal strain free diamond cylinder`` those three accounted for
734,397 of the converted program's 10,082,189 allocations, and 1.72% of its
instructions (measured by hand-patching the generated code; alternating A/B,
three rounds, all -1.72%).

WHY THIS IS A FORM ASSERTION AND NOT AN OUTPUT ASSERTION: both sides print the
same thing (the arrays are re-initialised inside the loop), so an
output-comparing e2e case passes either way — this defect is invisible to it.
The storage IS the observable, so the assertion is on the emitted
declaration, and gfortran's ``.bss`` placement is the reference for what the
correct form is.

The array is indexed through a WHOLE-ARRAY assignment inside the loop
(``TMP = ...``), which is why it must stay an owning ``arr`` and cannot become
the inline-storage ``farrs``; the point here is only that its STORAGE is
static, exactly as gfortran's is.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

PROG = """\
      SUBROUTINE DRIVER(K)
      IMPLICIT NONE
      INTEGER K, I, IT
      K = 0
      DO IT = 1, 3
        CALL GAP_TERM(K, 1)
      ENDDO
      CONTAINS
      SUBROUTINE GAP_TERM(K, WHICH)
      IMPLICIT NONE
      INTEGER K, WHICH, I
      REAL*8 TMP(3)
      REAL*8 ACC(3)
      ACC = 0.0D0
      DO I = 1, 3
        TMP = DBLE(I) * DBLE(WHICH)
        ACC = ACC + TMP
      ENDDO
      K = K + INT(ACC(1)) + INT(ACC(3))
      END SUBROUTINE GAP_TERM
      END SUBROUTINE DRIVER
"""


def _run(cmd, **kw):
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    kw.setdefault("timeout", 300)
    return subprocess.run(cmd, **kw)


@pytest.mark.skipif(
    shutil.which("gfortran") is None or shutil.which("g++") is None,
    reason="gfortran and g++ are both required to pin the reference side")
def test_fno_automatic_gives_a_contains_childs_locals_static_storage(tmp_path):
    """The contained local arrays must be ``static``, like gfortran's."""
    f = tmp_path / "contains_static.f"
    f.write_text(PROG)

    # Reference: gfortran puts them in .bss under -fno-automatic.  If it ever
    # stopped doing that, this test's premise would be wrong, so assert it.
    obj = tmp_path / "ref.o"
    r = _run(["gfortran", "-O2", "-fno-automatic", "-c", str(f), "-o", str(obj)])
    assert r.returncode == 0, f"gfortran rejected the fixture:\n{r.stderr[:800]}"
    syms = _run(["nm", "-S", str(obj)]).stdout
    for name in ("tmp", "acc"):
        assert re.search(rf"\b[bd] {name}\.\d+", syms), (
            "gfortran did not place the contained local in .bss — the premise "
            f"of this test (that -fno-automatic does that) no longer holds:\n{syms}")

    out = tmp_path / "out"
    r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
              str(f), "--fno-automatic", "-o", str(out)])
    cpp = list(out.glob("*.cpp"))
    assert cpp, f"no .cpp emitted:\n{r.stdout[-1500:]}\n{r.stderr[-1500:]}"
    text = cpp[0].read_text()

    emitted = [ln.strip() for ln in text.splitlines()
               if re.search(r"f2c::array<[^>]*>\s+(tmp|acc)\b", ln)]
    assert emitted, (
        "the contained local arrays were not declared at all — the fixture no "
        f"longer exercises the path:\n{text[:2000]}")
    bad = [ln for ln in emitted if not ln.startswith("static ")]
    assert not bad, (
        "-fno-automatic gives a procedure's locals static storage, and a "
        "CONTAINS child is a procedure: its literal-extent arrays must be "
        "emitted `static` (gfortran places them in .bss; deepf2c built and "
        "destroyed them on every call).\n"
        f"  not static: {bad}")
