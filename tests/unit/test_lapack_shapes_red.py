"""Red tests: the Fortran SHAPES LAPACK's test drivers use.

Each test below is a **shape**, not an instance.  The third corpus found
these by failing to compile 498 of its translation units; every one is
reproduced here from a minimal ten-to-twenty-line program, so a fix is
verified against the construct and not against ``dchkbb.f``.  A shape that
is pinned by a file name stops guarding the moment the next corpus spells
the same construct slightly differently — the count then grows by
directory instead of by defect.

Why these live in ``tests/unit/``: the pre-commit hook runs only
``scripts_v2/tests/``, so a red test here can be committed while the fix
is pending (the same arrangement ``test_local_array_no_heap`` uses).
``xfail(strict=True)`` makes each one a contract: the fix must unmark it,
and a shape that starts passing while still marked fails the suite, so a
fix cannot land silently.

**What these tests are and are not.**  They are not the correctness gate —
that is e2e against a golden.  They cover the class of defect that shows up
as a *compile* error or as a symbol that resolves to the wrong declaration,
which a minimal fixture reproduces faithfully because the defect lives in
the construct.  A shape whose defect lives in the *layout* of a whole file
list (which header lands in which directory, what ``#include`` a driver
writes) is NOT reproducible this way — a fixture of three files exercises a
code path the real build never takes and will XPASS while the corpus still
fails.  Two of the three tests below were validated by compiling the
reproduction with the same flags the corpus build uses; the third names its
mechanism in the ``reason`` and is expected to be replaced if a fix lands
that it cannot see.

Measured on the LAPACK all-C++ build (498 failing translation units,
1604 error lines), grouped by shape:

=============================================  ======  ============
shape                                          sites   this file
=============================================  ======  ============
computed GO TO over an ARRAY element              64   item 1
multi-line (continued) PARAMETER                  91   item 2
bare EXTERNAL name colliding with a module       288   item 3
  procedure of the same name
ASSUMED-LENGTH dummy's hidden length arg         144   NOT filed
=============================================  ======  ============

Shape 4 is listed but deliberately unfiled: 144 errors read
``'_f2c_len_subnam_safe' was not declared``, and every one of them is in
``cpp_candidates/*_64_sources/`` — a tree the in-flight ``find_bad_apples``
run is still rewriting.  Converting the same source (a ``_64`` mirror of
``alaerh.f``) with the current emitters yields ``_f2c_len_subnam`` in the
signature, i.e. the correct name, so what the log shows is an artifact of a
mid-write tree, not a defect in the emitter.  Filing it would have produced
a red test that can never go green.

The counts are error lines from one build, not distinct programs: 91
``sml``/``big``/``safmin`` references across the corpus are all the SAME
declaration in ``la_constants.f90``, which is exactly why the shapes — not
the symbols — are the unit of work.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

GFORTRAN = subprocess.run(["which", "gfortran"], capture_output=True,
                          text=True).stdout.strip() or None
pytestmark = pytest.mark.skipif(GFORTRAN is None, reason="gfortran not available")


def _run_pipeline(tmp_path: Path, files: dict[str, str]) -> dict[str, str]:
    """Convert a whole tree with the real pipeline; return the generated files.

    The real pipeline, not a unit-level pass invocation: every shape here
    spans parser → lowering → emitter, and a hand-built HIR would test the
    part that already works.  A tree rather than a single file because the
    defect is in how two sources resolve to one symbol.
    """
    root = tmp_path / "src"
    sources = []
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        if p.suffix.lower() in (".f", ".f77", ".f90", ".f95"):
            sources.append(p)

    # The fixture must itself be legal Fortran — exactly what LAPACK has.  A
    # fixture that will not compile names a shape that does not exist, and
    # the test would prove nothing about the corpus.  All sources in ONE
    # invocation: the module fixtures need each other's `.mod`, and a
    # per-file loop would fail on that rather than on anything real.
    if GFORTRAN and sources:
        obj = tmp_path / "fixture_objs"
        obj.mkdir(exist_ok=True)
        r = subprocess.run([GFORTRAN, "-c", "-J", str(obj), *map(str, sources)],
                           capture_output=True, text=True, cwd=obj)
        assert r.returncode == 0, (
            "the fixture is not legal Fortran, so the shape it names does "
            f"not exist and the test proves nothing:\n{r.stderr[:1200]}")

    out = tmp_path / "out"
    r = subprocess.run(
        [sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
         "--to-step", "transpile", "--fc", "gfortran",
         "--output-dir", str(out), "--force", str(root)],
        capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2000:]
    produced = {p.relative_to(out).as_posix(): p.read_text()
                for p in list(out.rglob("*.cpp")) + list(out.rglob("*.h"))}
    assert produced, f"no output produced\n{r.stdout[-1500:]}"
    return produced


# ── shape 1: a computed GO TO whose selector is an array element ──
# ``GO TO (l1, l2, l3) KMAGN(JTYPE)`` — the selector is the JTYPE-th
# element.  LAPACK's test drivers all dispatch this way (`KMAGN(JTYPE)`,
# `ISAVE(1)`), while the library uses scalars (`JUMP`, `ISPEC`, `K`), which
# is why MYSTRAN and NASTRAN-95 never showed it.
_SELECTOR_ARRAY = """\
      SUBROUTINE SEL(KMAGN, JTYPE, R)
      INTEGER JTYPE, KMAGN(3)
      REAL R
      GO TO ( 10, 20, 30 )KMAGN( JTYPE )
   10 R = 1.0
      GO TO 40
   20 R = 2.0
      GO TO 40
   30 R = 3.0
   40 CONTINUE
      RETURN
      END
"""


def test_computed_goto_selector_keeps_its_subscript(tmp_path):
    """The switch must select on the element, not the array.

    Observed in the real corpus (64 sites): `slacn2.f:183`
    ``GO TO ( 20, 40, 70, 110, 140 )ISAVE( 1 )`` → ``switch (isave)``, and
    `dchkbb.f:550` ``GO TO ( 40, 50, 60 )KMAGN( JTYPE )`` →
    ``switch (kmagn)``.  ``switch`` needs an integer, so where the dropped
    subscript leaves an array the code does not compile
    ("switch quantity not an integer", 116 error lines); where it leaves a
    scalar the same lowering is correct, which is what isolates the defect
    to the subscript.

    FIXED: the parser's computed-GOTO branch consumed ONE token for the
    selector (``Identifier(name=...)``), so a subscripted or call selector
    lost everything after its first name.  It now parses the selector as the
    F2018 11.1.8.2 integer EXPRESSION it is, which keeps the subscript — and
    the same change fixed the ``GO TO (...) ABS( MODE )`` family that failed
    conversion outright (see
    tests/unit/test_gap_computed_goto_selector_expression.py).
    """
    produced = _run_pipeline(tmp_path, {"shape.f90": _SELECTOR_ARRAY})
    cpp = "\n".join(produced.values())
    assert "switch (kmagn[" in cpp or "switch (kmagn(" in cpp, (
        "the selector's subscript is gone:\n"
        + "\n".join(ln for ln in cpp.splitlines() if "switch" in ln))


# ── shape 2: a PARAMETER whose initializer is continued ───────────
# LAPACK writes its numeric limits this way (`la_constants.f90`,
# `slamch`), and the whole family — smlnum, bignum, safmin, safmax,
# tsml, tbig — is ONE declaration shape.
_PARAMETER_CONTINUED = """\
      SUBROUTINE P(R)
      INTEGER, PARAMETER :: WP = KIND(1.E0)
      REAL(WP), PARAMETER :: SAFMIN = REAL(RADIX(0._WP),WP)**MAX( &
         MINEXPONENT(0._WP)-1, &
         1-MAXEXPONENT(0._WP) &
      )
      REAL R
      R = SAFMIN
      RETURN
      END
"""


def test_continued_parameter_initializer_is_emitted(tmp_path):
    """A continued PARAMETER must be declared, like a single-line one.

    A minimal pair proves the continuation is the variable: in the fixture
    ``WP`` (one line) declares, ``SAFMIN`` (continued) does not.  The
    emitted code then references an undeclared name — 91 error lines in the
    real build, all of them this one shape.

    The continuation was never the cause: the initializer's arithmetic
    could not be folded once an operand rendered as a call
    (``REAL(RADIX(0._WP),WP)``, ``MINEXPONENT(0._WP)``), so the whole
    initializer rendered empty and the PARAMETER was dropped.  The
    single-line sibling survived only because its ``KIND(1.E0)`` needs no
    arithmetic.  See tests/unit/test_param_model_inquiry_fold.py, which pins
    the folded values against gfortran at both widths.
    """
    produced = _run_pipeline(tmp_path, {"shape.f90": _PARAMETER_CONTINUED})
    cpp = "\n".join(produced.values())
    assert "safmin =" in cpp, (
        "the continued PARAMETER was dropped — `safmin` is referenced but "
        "never declared:\n" + cpp)
    # The single-line sibling must keep working, or the test is measuring
    # something other than the continuation.
    assert "wp =" in cpp, "the single-line PARAMETER stopped being emitted"


# ── shape 3: a bare EXTERNAL name that collides with a module procedure ──
# LAPACK ships TWO sources defining a procedure named SISNAN:
#   SRC/sisnan.f     — a plain external, mangled `sisnan`
#   SRC/la_xisnan.F90 — module LA_XISNAN's module procedure, mangled
#                       `__la_xisnan_MOD_sisnan`
# A caller with no USE (all the test drivers: `cgbt02.f:180` says
# ``EXTERNAL LSAME, SCASUM, SISNAN, SLAMCH``) resolves the CALL to the
# module spelling and the INCLUDE to the plain external's header.  The two
# resolutions disagree and the call has no declaration.
#
# This is the largest single class in the LAPACK build (288 error lines) and
# it was verified end to end: the fixture below, with the headers laid out
# the way the driver lays them out, fails with the corpus's own message —
# `error: '__la_xisnan_MOD_sisnan' was not declared in this scope`.
_COLLIDING_EXTERNAL = {
    "SRC/sisnan.f": """\
      LOGICAL FUNCTION SISNAN( SIN )
      IMPLICIT NONE
      REAL, INTENT(IN) :: SIN
      LOGICAL SLAISNAN
      EXTERNAL SLAISNAN
      SISNAN = SLAISNAN(SIN,SIN)
      RETURN
      END
""",
    "SRC/la_constants.f90": """\
module LA_CONSTANTS
   integer, parameter :: sp = kind(1.e0)
end module LA_CONSTANTS
""",
    # The module that supplies the *other* SISNAN.  Dropping this file makes
    # the shape disappear and the caller resolve correctly, which is what
    # isolates the defect to the collision rather than to EXTERNAL itself.
    "SRC/la_xisnan.F90": """\
module LA_XISNAN
   interface LA_ISNAN
   module procedure SISNAN
   end interface
contains
   logical function SISNAN( x )
   use LA_CONSTANTS, only: wp=>sp
   real(wp) :: x
   sisnan = SLAISNAN(x,x)
   contains
   logical function SLAISNAN( x, y )
   use LA_CONSTANTS, only: wp=>sp
   real(wp) :: x, y
   SLAISNAN = ( x.ne.y )
   end function SLAISNAN
   end function SISNAN
end module LA_XISNAN
""",
    "TESTING/LIN/usenan.f": """\
      LOGICAL FUNCTION USENAN( TEMP )
      IMPLICIT NONE
      REAL, INTENT(IN) :: TEMP
      LOGICAL SISNAN
      EXTERNAL SISNAN
      USENAN = SISNAN( TEMP )
      RETURN
      END
""",
}


@pytest.mark.xfail(
    strict=True,
    reason="unfixed: a bare EXTERNAL name that a module procedure elsewhere "
           "also uses resolves two ways — the call site picks the module "
           "spelling (`__la_xisnan_MOD_sisnan`) while the include picks the "
           "plain external's header (`SRC/sisnan.h`), so the call has no "
           "declaration. 288 error lines, the largest single class.")
def test_bare_external_colliding_with_a_module_procedure_resolves(tmp_path):
    """The spelling the caller emits must be the spelling some header declares.

    Not "the call must resolve to X": which of the two SISNANs LAPACK means
    is a separate question.  What is pinned here is that the two resolutions
    agree, because a caller that emits a symbol no included header declares
    cannot compile regardless of which definition was intended.
    """
    produced = _run_pipeline(tmp_path, _COLLIDING_EXTERNAL)

    caller = next((t for k, t in produced.items() if k.endswith("usenan.cpp")), None)
    assert caller, f"the caller was not generated: {sorted(produced)}"

    # The symbol the caller actually calls, verbatim as the macro spells it —
    # `F2C_ABI_MODULE(la_xisnan, sisnan)` or `F2C_ABI_PROC(sisnan)`.  Anchored
    # to the callee's name: an unanchored match finds the caller's OWN
    # definition first, which is declared by its own header and always
    # resolves, making the test pass while the corpus fails.
    call = re.search(r"F2C_ABI_(?:MODULE|PROC)\([^)]*\bsisnan\b\)(?=\s*\()",
                     caller, re.IGNORECASE)
    assert call, f"no call to SISNAN was emitted:\n{caller}"
    symbol = call.group(0)

    # The declaration has to be visible AT THE CALL SITE: the symbol must be
    # declared by a header the caller actually includes.  That a header
    # exists somewhere in the tree is not enough — the real corpus generates
    # `SRC/la_xisnan.h`, which declares this very symbol, and still fails,
    # because the caller includes `SRC/sisnan.h` instead.
    included = {Path(m).name
                for m in re.findall(r'#include\s+"([^"]+)"', caller)}
    visible = {k: t for k, t in produced.items()
               if k.endswith(".h") and Path(k).name in included}
    assert visible, (
        f"the caller includes {sorted(included)}, none of which were "
        f"generated ({sorted(produced)})")
    assert any(symbol in t for t in visible.values()), (
        f"the caller calls `{symbol}` but none of the headers it includes "
        f"({sorted(visible)}) declares it — the call site and the include "
        "disagree. Headers that DO declare it: "
        f"{sorted(k for k, t in produced.items() if k.endswith('.h') and symbol in t)}")
