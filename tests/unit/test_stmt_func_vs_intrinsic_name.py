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

**2026-10-11 迁移**: 三条**驱动真实管线、断言发射文本**的用例 (AND/OR 被调用、
AND 定义但从不调用、真正的 PRESENT 调用) 已迁到 ``tests/codegen_check/``：
``statement_function_named_like_an_intrinsic.f``、
``statement_function_never_called_is_still_a_procedure.f``、
``intrinsic_call_mints_no_shadowing_variable.f90``。
留在 unit 的是两条**查 src/ Python 对象**的断言: 内建表里确实有 AND/OR/PRESENT,
以及 ``HirSymbol`` 确实暴露 ``is_stmt_func`` / ``stmt_func_params``。
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.hir.nodes import HirSymbol  # noqa: E402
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
