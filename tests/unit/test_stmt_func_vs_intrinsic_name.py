"""A name is a procedure, not a variable, when THIS unit defines it as one.

Round-24.  Two opposite failures on the same axis, and the fix must satisfy
both at once:

  * **F-8b (the regression this pins).**  ``gap_xfldef.f`` (a real NASTRAN-95
    stem, ``mis/xfldef.f``) defines Fortran statement functions ``AND(I,J)``
    and ``OR(I,J)``.  ``AND`` and ``OR`` are also Fortran INTRINSIC names —
    they live in ``src.intrinsics.INTRINSIC_NAMES``.  Round 24 added an
    ``INTRINSIC_NAMES`` filter to stop a *blanket* name read from minting a
    variable for the intrinsic ``PRESENT`` (which had produced
    ``f2c_r4 present_ = {0};`` shadowing ``present_()`` — 36 CPP_BUILD_FAIL).
    The filter is name-keyed, so it also dropped ``AND``: the name was then
    absent from ``func_call_names``, ``_type_undeclared_vars`` minted
    ``f2c_i4 and_ = {0};``, and the emitter's statement-function lambda
    ``auto and_ = [&](...)`` collided with it::

        error: redefinition of 'and_'

    Measured: 4 CPP_BUILD_FAIL (one per config) in the full e2e, and the stem
    PASSes at ``7f2d0d85`` — so this was a regression introduced by round 24,
    not a pre-existing defect.  ``tests/e2e_single/gap_xfldef.f`` is the
    fixture and it is NOT blacklisted.

  * **The blacklist line to avoid.**  The obvious repair — "if the unit
    defines the name, keep it" — implemented as *"drop the ``INTRINSIC_NAMES``
    filter entirely"* reintroduces ``present_`` for a call to the INTRINSIC
    ``PRESENT``.  A name-keyed filter and a name-keyed exempter are the same
    mistake with opposite signs; both are blind to which of the two the source
    actually means.

The discriminator is the one the front end already records: ``HirSymbol``
carries ``is_stmt_func`` (set by StatementFunctionPass for exactly this
construct), and a name DEFINED as a procedure in this unit is not a variable —
whatever the name is called.  The unit's own definitions decide, not the
spelling.


**留 unit（2026-10-02 重审）**: 五条全部 `import src`(查 intrinsic 表、符号表里语句函数的记录、隐式变量是否被铸造)。
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.hir.nodes import HirAssignment, HirArrayRef, HirFunctionCall, HirSymbol  # noqa: E402
from src.intrinsics import INTRINSIC_NAMES  # noqa: E402


# ── the two names this round collided over ───────────────────────────────

def test_and_and_or_are_in_the_intrinsic_table():
    """Pins the collision: these are intrinsic names AND the fixture's
    statement-function names.  If either left the table this test's premise
    changes and the regression below would stop being exercised."""
    assert "AND" in INTRINSIC_NAMES and "OR" in INTRINSIC_NAMES
    assert "PRESENT" in INTRINSIC_NAMES


def test_symbol_records_the_statement_function_definition():
    """The authority the fix reads must exist and be set for this shape."""
    import dataclasses
    names = {f.name for f in dataclasses.fields(HirSymbol)}
    assert "is_stmt_func" in names, (
        "HirSymbol.is_stmt_func is the only record that a name is DEFINED as "
        "a procedure in this unit; without it the discriminator has to be "
        "name-keyed again")
    assert "stmt_func_params" in names


# ── the behaviour, through the real pass ─────────────────────────────────

def _run_pass_on(src: str, tmp_path: Path):
    """Run the REAL pipeline on *src* and return the emitted C++.

    A hand-built HIR would not catch this: the defect is a *name* flowing
    from collection through `func_call_names` into typing and then into the
    emitter, so the test has to run the whole chain.
    """
    import subprocess
    f = tmp_path / "u.f"
    f.write_text(src)
    out = tmp_path / "out"
    r = subprocess.run(
        [sys.executable,
         str(Path(__file__).resolve().parents[2] / "scripts_v2" / "run_pipeline.py"),
         str(f), "-o", str(out)],
        capture_output=True, text=True, timeout=300)
    cpp = list(out.glob("*.cpp"))
    assert cpp, f"no .cpp emitted (rc={r.returncode})\n{r.stdout[-2000:]}\n{r.stderr[-2000:]}"
    return cpp[0].read_text()


XLDEF = """\
      PROGRAM GAP_WH_XFDEF
      IMPLICIT INTEGER (A-Z)
      EXTERNAL ANDF, ORF
      INTEGER ANDF, ORF
      AND(I,J) = ANDF(I,J)
      OR(I,J) = ORF(I,J)
      A = AND(1, 0)
      B = OR(0, 1)
      PRINT *, 'A=', A, 'B=', B
      END

      INTEGER FUNCTION ANDF(X, Y)
      INTEGER X, Y
      ANDF = X * Y
      END

      INTEGER FUNCTION ORF(X, Y)
      INTEGER X, Y
      ORF = X * Y
      END
"""


def test_statement_function_named_like_an_intrinsic_is_not_a_variable(tmp_path):
    """``gap_xfldef``: the unit DEFINES AND/OR, so they are procedures.

    Red before the fix: ``f2c_i4 and_ = {0};`` is emitted alongside
    ``auto and_ = [...]`` and the file does not compile.
    """
    cpp = _run_pass_on(XLDEF, tmp_path)
    # The lambda is the statement function; a variable of the same name is
    # the defect.  Accept a declaration only if no lambda of that name exists.
    for nm in ("and_", "or_"):
        has_lambda = f"auto {nm} = [&]" in cpp
        assert has_lambda, f"statement function {nm} was not emitted:\n{cpp}"
        # a plain declaration of the same identifier in the same scope
        bad = f"f2c_i4 {nm} = {{0}};"
        assert bad not in cpp, (
            f"{bad!r} collides with the statement function lambda of the same "
            f"name — the unit DEFINES {nm.upper()}, so it is a procedure, not "
            f"an implicitly typed variable:\n{cpp}")


DEFINED_NEVER_CALLED = """\
      PROGRAM GAP_WH_AND_UNUSED
      IMPLICIT INTEGER (A-Z)
      EXTERNAL ANDF
      INTEGER ANDF
      AND(I,J) = ANDF(I,J)
      B = ANDF(2, 3)
      PRINT *, 'B=', B
      END

      INTEGER FUNCTION ANDF(X, Y)
      INTEGER X, Y
      ANDF = X * Y
      END
"""


def test_a_statement_function_that_is_never_called_is_still_a_procedure(tmp_path):
    """The name is DEFINED, so it is a procedure — whether or not it is called.

    This is the case the call-name collection does NOT cover: ``_collect_from_expr``
    adds a name to ``func_call_names`` only when it sees a CALL *node*, so a
    statement function that the unit defines and never calls is absent from
    that set and ``_type_undeclared_vars`` mints ``f2c_i4 and_ = {0};`` — which
    then collides with the emitter's own lambda.  Measured, and confirmed
    PRE-EXISTING (the same output comes from 7f2d0d85, the all_pass baseline),
    so this is not a round-24 regression: the round-24 work only made it
    reachable to fix.

    Real corpora do not contain the shape (every statement function in
    MYSTRAN/NASTRAN is called somewhere, so ``func_call_names`` covers it —
    verified by scanning both generated trees for a declaration colliding with
    a statement-function lambda: zero hits).  It is a legal-Fortran defect with
    no corpus coverage, which is exactly the kind a unit test has to hold.
    """
    cpp = _run_pass_on(DEFINED_NEVER_CALLED, tmp_path)
    assert "auto and_ = [&]" in cpp, f"the lambda was not emitted:\n{cpp}"
    assert "f2c_i4 and_ = {0};" not in cpp, (
        "the unit defines AND as a statement function and never calls it, so "
        "no call node put it in func_call_names — but it is still a procedure, "
        "and minting a variable for it collides with the lambda:\n" + cpp)


INTRINSIC_CALL = """\
      SUBROUTINE SHOW(X, Y)
      INTEGER X, Y
      OPTIONAL Y
      LOGICAL F
      F = PRESENT(Y)
      PRINT *, F, X
      END
"""


def test_a_true_intrinsic_call_still_mints_no_variable(tmp_path):
    """The other side of the axis, and the reason a name-keyed filter was
    there: a call to the real intrinsic PRESENT must NOT produce a variable
    (which shadowed ``present_()`` for 36 CPP_BUILD_FAIL in round 24).

    The fixture is deliberately a VALID program — ``PRESENT`` takes an
    optional dummy, so the earlier ``F = PRESENT(1)`` form is not legal
    Fortran and would have passed this test vacuously (the pipeline mints no
    variable for a program it cannot lower anyway).  Verified legal by
    ``gfortran -c``.
    """
    cpp = _run_pass_on(INTRINSIC_CALL, tmp_path)
    assert "present_(y)" in cpp, (
        f"the PRESENT call did not lower to the intrinsic's own function, so "
        f"this test would be vacuous:\n{cpp}")
    assert "present_ = {0}" not in cpp and "f2c_r4 present_" not in cpp, (
        f"a call to the intrinsic PRESENT minted a variable that shadows the "
        f"intrinsic's own C++ function:\n{cpp}")
