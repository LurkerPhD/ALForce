"""The format differential matrix, and the R27-4 convergence XFAIL list.

The code-review spec's convergence criterion (4.2) is:

    every finding of an audit round falls into class (c), AND the
    differential matrix's XFAIL list is empty.

Neither half was decidable: ``docs/`` and ``tests/`` contained no XFAIL list
file, and the per-descriptor fixtures (``test_e_edit_descriptor.py``,
``test_g_edit_descriptor.py``, ``test_f_descriptor_nonfinite.py``,
``test_e_descriptor_infinity.py``, ``test_format_modifiers.py``) each
hand-list their own ``CASES``.  A hand-listed case set is the same shape as
the defect it is meant to catch: a descriptor form or a value class that
nobody thought of is silently not covered, and the fixture reports green.
That is exactly how R26-2/8/9/10/11/12/13/14 all passed e2e.

This file supplies both halves:

* ``DESCRIPTOR_FORMS`` is the single authority for the edit-descriptor
  vocabulary, and ``VALUE_CLASSES`` the authority for the value classes the
  spec names (zero / negative zero / normal / subnormal / extreme / midpoint
  / carry boundary / Inf / NaN).  ``CASES`` is the CROSS PRODUCT, computed —
  not listed.
* ``KNOWN_DIVERGENCES`` is the XFAIL list: the cases measured to differ from
  gfortran today.  It is checked in BOTH directions, so it cannot rot:
  a listed case that starts passing fails the test (the entry is stale and
  must be removed), and an unlisted case that fails also fails the test
  (a new divergence must be recorded).  Emptying it is the convergence
  goal; it is driven to empty by fixing (c) findings, never by editing it.

Test cost: one gfortran + one pipeline + one g++ build for the whole matrix,
because every case is one WRITE to an internal CHARACTER buffer and the
output is compared line by line, so a mismatch names its own case.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

ROOT = Path(__file__).resolve().parents[2]


# ── Authority 1: the edit-descriptor vocabulary ─────────────────────
#
# Each entry is (name, format template, value-class set it applies to).
# A descriptor is listed with the Fortran form that carries its mandatory
# width and digit count; ``w``/``d`` are substituted per case.  Real-valued
# descriptors take the real value classes; integer/character ones take the
# integer/character classes.
#
# Only forms gfortran itself accepts are listed — a form the reference
# rejects has no reference to compare against (the Ew.0 note in
# test_e_edit_descriptor.py is the same rule).
DESCRIPTOR_FORMS = [
    # (name, template, axis)
    ("E",  "(E{w}.{d})",      "real"),
    ("D",  "(D{w}.{d})",      "real"),
    ("F",  "(F{w}.{d})",      "real"),
    ("G",  "(G{w}.{d})",      "real"),
    ("ES", "(ES{w}.{d})",     "real"),
    ("EN", "(EN{w}.{d})",     "real"),
    ("1PE", "(1PE{w}.{d})",   "real"),
    ("2PE", "(2PE{w}.{d})",   "real"),
    ("-1PE", "(-1PE{w}.{d})", "real"),
    ("I",  "(I{w})",          "integer"),
    ("L",  "(L{w})",          "logical"),
    ("A",  "(A{w})",          "character"),
]

# Width / digit lattice.  Small widths are where the field-overflow and
# compact-form rules live, which is where R26-2/8/9 hid.
WIDTHS_REAL = [8, 9, 10, 12, 15, 20, 25]
DIGITS = [1, 2, 4, 6, 10]


# ── Authority 2: the value classes ──────────────────────────────────
#
# The spec names these classes explicitly.  They are declared here once and
# referenced by name from the XFAIL list, so a list entry cannot name a
# class that does not exist (a stale name is worse than a missing one: it
# lets a completeness check pass for the wrong reason).
# A value class is a Fortran EXPRESSION, written inline in the WRITE.  Inf
# and NaN must go through variables: gfortran constant-folds a literal
# ``1.0D0/0.0D0`` and rejects the program ("Division by zero"), so the
# fixture would fail to build and prove nothing.  ``O`` and ``ZR`` are
# declared and assigned in the prologue for exactly that reason.
REAL_VALUES = {
    "zero":        "0.0D0",
    "negzero":     "-0.0D0",
    "normal":      "12.345D0",
    "normal_small": "0.012345D0",
    "midpoint":    "1234.5D0",
    "midpoint_carry": "9.99995D0",
    "subnormal":   "1.5D-323",
    "extreme_hi":  "1.0D308",
    "extreme_lo":  "1.0D-308",
    "inf":         "O/ZR",
    "neginf":      "-O/ZR",
    "nan":         "ZR/ZR",
    "neg_normal":  "-12.345D0",
    "one":         "1.0D0",
    "hundred":     "100.0D0",
    "tiny_round":  "0.5D-323",
}

INT_VALUES = {
    "i_zero": "0", "i_one": "1", "i_neg": "-7", "i_big": "123456",
}
LOGICAL_VALUES = {
    "l_true": ".TRUE.", "l_false": ".FALSE.",
}
CHAR_VALUES = {
    "c_short": "'AB'", "c_long": "'ABCDEFGHIJ'",
}


def _scale_factor(dname: str) -> int:
    """The ``k`` of a ``kPE`` descriptor name (0 for the plain forms)."""
    if dname.endswith("PE"):
        head = dname[:-2]
        return int(head) if head else 0
    return 0


def _gfortran_has_a_reference(dname: str, d: int) -> bool:
    """Whether gfortran produces a result for this case at all.

    A differential matrix may only contain cells the reference accepts: a
    form gfortran rejects has no reference to compare against, so including
    it makes the fixture abort and proves nothing about the product.  This
    is the same rule as the ``Ew.0`` exclusion documented in
    ``test_e_edit_descriptor.py``.

    Measured 2026-09-13, ``WRITE(S,'(kPE20.d)')``::

        k = +1/+2   d >= 1     ok
        k = -1      d = 1      ABORT   d >= 2  ok
        k = -2      d <= 2     ABORT   d >= 3  ok
        k = -3      d <= 3     ABORT   d >= 4  ok

    i.e. a negative scale factor needs ``d > |k|``.  gfortran's message is
    "Scale factor out of range in format specifier 'E' or 'D'".
    """
    if d < 1:
        return False
    k = _scale_factor(dname)
    return not (k < 0 and d <= -k)


def _build_cases():
    """The full cross product, computed from the two authorities."""
    cases = []
    for dname, tmpl, axis in DESCRIPTOR_FORMS:
        if axis == "real":
            for vclass, expr in REAL_VALUES.items():
                for w in WIDTHS_REAL:
                    for d in DIGITS:
                        if not _gfortran_has_a_reference(dname, d):
                            continue
                        cases.append((dname, vclass, tmpl.format(w=w, d=d),
                                      expr, "real"))
        elif axis == "integer":
            for vclass, expr in INT_VALUES.items():
                for w in (3, 6, 12):
                    cases.append((dname, vclass, tmpl.format(w=w), expr, "integer"))
        elif axis == "logical":
            for vclass, expr in LOGICAL_VALUES.items():
                for w in (1, 2, 4):
                    cases.append((dname, vclass, tmpl.format(w=w), expr, "logical"))
        else:
            for vclass, expr in CHAR_VALUES.items():
                for w in (2, 4, 12):
                    cases.append((dname, vclass, tmpl.format(w=w), expr, "character"))
    return cases


CASES = _build_cases()


# ── The XFAIL list ──────────────────────────────────────────────────
#
# Measured 2026-09-13 against gfortran, first full run of the matrix: 378 of
# 4952 cells differ.  They are NOT 378 independent defects — they cluster
# into a handful of root causes, which is the point of a cross product:
#
#   EN 196  ``EN`` engineering format is unimplemented and falls through to
#           the E path (``EN12.4`` on 12.345 gives ``1.2345E+01`` where
#           gfortran gives ``12.3450E+00``).
#   F   86  field overflow: gfortran asterisk-fills a value that does not fit
#           its field (``F8.10`` on 0.0 -> ``********``) and drops the leading
#           zero when that is enough to fit (``F8.6`` on -0.0 -> ``-.000000``);
#           the generated code writes the digits regardless, overflowing the
#           field.
#   G   68  same overflow rule, plus the ``.000`` compact form G uses for zero.
#   PE  14  same overflow rule under a scale factor.
#   ES   5  ``ES`` loses the leading zero of the significand (``.0000E+00``
#           where gfortran gives ``0.0000E+00``) — and that is also what makes
#           it look like it fits when it does not.
#   L    6  a LOGICAL in an L field emits the raw byte (0x01 / 0x00) instead
#           of ``T`` / ``F``.
#   A    2  ``A`` does not honour the field width for a CHARACTER longer than
#           the field (``A2`` on 'ABCDEFGHIJ' must give ``AB``, not the whole
#           string).
#   I    1  field overflow again, for an INTEGER.
#
# EMPTY IS THE GOAL.  Entries are removed only by fixing the divergence —
# never by trimming the matrix.  The check in the test enforces BOTH
# directions, so this cannot rot: an entry that starts passing fails the run
# until it is deleted, and a new divergence fails until it is recorded.
KNOWN_DIVERGENCES: set = {
    ("(1PE10.4)", "negzero"),
    ("(1PE12.6)", "negzero"),
    ("(1PE15.10)", "zero"),
    ("(1PE8.2)", "negzero"),
    ("(1PE9.4)", "zero"),
    ("(2PE15.10)", "extreme_hi"),
    ("(2PE15.10)", "extreme_lo"),
    ("(2PE15.10)", "hundred"),
    ("(2PE15.10)", "one"),
    ("(2PE9.4)", "extreme_hi"),
    ("(2PE9.4)", "extreme_lo"),
    ("(2PE9.4)", "hundred"),
    ("(2PE9.4)", "midpoint_carry"),
    ("(2PE9.4)", "one"),
    ("(A2)", "c_long"),
    ("(A4)", "c_long"),
    ("(EN10.1)", "extreme_hi"),
    ("(EN10.1)", "extreme_lo"),
    ("(EN10.1)", "hundred"),
    ("(EN10.1)", "midpoint_carry"),
    ("(EN10.1)", "neg_normal"),
    ("(EN10.1)", "normal"),
    ("(EN10.1)", "normal_small"),
    ("(EN10.1)", "subnormal"),
    ("(EN10.2)", "extreme_hi"),
    ("(EN10.2)", "extreme_lo"),
    ("(EN10.2)", "hundred"),
    ("(EN10.2)", "midpoint_carry"),
    ("(EN10.2)", "neg_normal"),
    ("(EN10.2)", "normal"),
    ("(EN10.2)", "normal_small"),
    ("(EN10.2)", "subnormal"),
    ("(EN10.4)", "extreme_hi"),
    ("(EN10.4)", "extreme_lo"),
    ("(EN10.4)", "hundred"),
    ("(EN10.4)", "midpoint_carry"),
    ("(EN10.4)", "negzero"),
    ("(EN10.4)", "normal"),
    ("(EN10.4)", "normal_small"),
    ("(EN10.4)", "subnormal"),
    ("(EN12.1)", "extreme_hi"),
    ("(EN12.1)", "extreme_lo"),
    ("(EN12.1)", "hundred"),
    ("(EN12.1)", "midpoint_carry"),
    ("(EN12.1)", "neg_normal"),
    ("(EN12.1)", "normal"),
    ("(EN12.1)", "normal_small"),
    ("(EN12.1)", "subnormal"),
    ("(EN12.2)", "extreme_hi"),
    ("(EN12.2)", "extreme_lo"),
    ("(EN12.2)", "hundred"),
    ("(EN12.2)", "midpoint_carry"),
    ("(EN12.2)", "neg_normal"),
    ("(EN12.2)", "normal"),
    ("(EN12.2)", "normal_small"),
    ("(EN12.2)", "subnormal"),
    ("(EN12.4)", "extreme_hi"),
    ("(EN12.4)", "extreme_lo"),
    ("(EN12.4)", "hundred"),
    ("(EN12.4)", "midpoint_carry"),
    ("(EN12.4)", "neg_normal"),
    ("(EN12.4)", "normal"),
    ("(EN12.4)", "normal_small"),
    ("(EN12.4)", "subnormal"),
    ("(EN12.6)", "extreme_hi"),
    ("(EN12.6)", "extreme_lo"),
    ("(EN12.6)", "hundred"),
    ("(EN12.6)", "negzero"),
    ("(EN12.6)", "normal"),
    ("(EN12.6)", "normal_small"),
    ("(EN12.6)", "subnormal"),
    ("(EN15.1)", "extreme_hi"),
    ("(EN15.1)", "extreme_lo"),
    ("(EN15.1)", "hundred"),
    ("(EN15.1)", "midpoint_carry"),
    ("(EN15.1)", "neg_normal"),
    ("(EN15.1)", "normal"),
    ("(EN15.1)", "normal_small"),
    ("(EN15.1)", "subnormal"),
    ("(EN15.10)", "zero"),
    ("(EN15.2)", "extreme_hi"),
    ("(EN15.2)", "extreme_lo"),
    ("(EN15.2)", "hundred"),
    ("(EN15.2)", "midpoint_carry"),
    ("(EN15.2)", "neg_normal"),
    ("(EN15.2)", "normal"),
    ("(EN15.2)", "normal_small"),
    ("(EN15.2)", "subnormal"),
    ("(EN15.4)", "extreme_hi"),
    ("(EN15.4)", "extreme_lo"),
    ("(EN15.4)", "hundred"),
    ("(EN15.4)", "midpoint_carry"),
    ("(EN15.4)", "neg_normal"),
    ("(EN15.4)", "normal"),
    ("(EN15.4)", "normal_small"),
    ("(EN15.4)", "subnormal"),
    ("(EN15.6)", "extreme_hi"),
    ("(EN15.6)", "extreme_lo"),
    ("(EN15.6)", "hundred"),
    ("(EN15.6)", "neg_normal"),
    ("(EN15.6)", "normal"),
    ("(EN15.6)", "normal_small"),
    ("(EN15.6)", "subnormal"),
    ("(EN20.1)", "extreme_hi"),
    ("(EN20.1)", "extreme_lo"),
    ("(EN20.1)", "hundred"),
    ("(EN20.1)", "midpoint_carry"),
    ("(EN20.1)", "neg_normal"),
    ("(EN20.1)", "normal"),
    ("(EN20.1)", "normal_small"),
    ("(EN20.1)", "subnormal"),
    ("(EN20.10)", "extreme_hi"),
    ("(EN20.10)", "extreme_lo"),
    ("(EN20.10)", "hundred"),
    ("(EN20.10)", "neg_normal"),
    ("(EN20.10)", "normal"),
    ("(EN20.10)", "normal_small"),
    ("(EN20.10)", "subnormal"),
    ("(EN20.2)", "extreme_hi"),
    ("(EN20.2)", "extreme_lo"),
    ("(EN20.2)", "hundred"),
    ("(EN20.2)", "midpoint_carry"),
    ("(EN20.2)", "neg_normal"),
    ("(EN20.2)", "normal"),
    ("(EN20.2)", "normal_small"),
    ("(EN20.2)", "subnormal"),
    ("(EN20.4)", "extreme_hi"),
    ("(EN20.4)", "extreme_lo"),
    ("(EN20.4)", "hundred"),
    ("(EN20.4)", "midpoint_carry"),
    ("(EN20.4)", "neg_normal"),
    ("(EN20.4)", "normal"),
    ("(EN20.4)", "normal_small"),
    ("(EN20.4)", "subnormal"),
    ("(EN20.6)", "extreme_hi"),
    ("(EN20.6)", "extreme_lo"),
    ("(EN20.6)", "hundred"),
    ("(EN20.6)", "neg_normal"),
    ("(EN20.6)", "normal"),
    ("(EN20.6)", "normal_small"),
    ("(EN20.6)", "subnormal"),
    ("(EN25.1)", "extreme_hi"),
    ("(EN25.1)", "extreme_lo"),
    ("(EN25.1)", "hundred"),
    ("(EN25.1)", "midpoint_carry"),
    ("(EN25.1)", "neg_normal"),
    ("(EN25.1)", "normal"),
    ("(EN25.1)", "normal_small"),
    ("(EN25.1)", "subnormal"),
    ("(EN25.10)", "extreme_hi"),
    ("(EN25.10)", "extreme_lo"),
    ("(EN25.10)", "hundred"),
    ("(EN25.10)", "neg_normal"),
    ("(EN25.10)", "normal"),
    ("(EN25.10)", "normal_small"),
    ("(EN25.10)", "subnormal"),
    ("(EN25.2)", "extreme_hi"),
    ("(EN25.2)", "extreme_lo"),
    ("(EN25.2)", "hundred"),
    ("(EN25.2)", "midpoint_carry"),
    ("(EN25.2)", "neg_normal"),
    ("(EN25.2)", "normal"),
    ("(EN25.2)", "normal_small"),
    ("(EN25.2)", "subnormal"),
    ("(EN25.4)", "extreme_hi"),
    ("(EN25.4)", "extreme_lo"),
    ("(EN25.4)", "hundred"),
    ("(EN25.4)", "midpoint_carry"),
    ("(EN25.4)", "neg_normal"),
    ("(EN25.4)", "normal"),
    ("(EN25.4)", "normal_small"),
    ("(EN25.4)", "subnormal"),
    ("(EN25.6)", "extreme_hi"),
    ("(EN25.6)", "extreme_lo"),
    ("(EN25.6)", "hundred"),
    ("(EN25.6)", "neg_normal"),
    ("(EN25.6)", "normal"),
    ("(EN25.6)", "normal_small"),
    ("(EN25.6)", "subnormal"),
    ("(EN8.1)", "extreme_hi"),
    ("(EN8.1)", "extreme_lo"),
    ("(EN8.1)", "hundred"),
    ("(EN8.1)", "midpoint_carry"),
    ("(EN8.1)", "neg_normal"),
    ("(EN8.1)", "normal"),
    ("(EN8.1)", "normal_small"),
    ("(EN8.1)", "subnormal"),
    ("(EN8.2)", "extreme_hi"),
    ("(EN8.2)", "extreme_lo"),
    ("(EN8.2)", "hundred"),
    ("(EN8.2)", "midpoint_carry"),
    ("(EN8.2)", "negzero"),
    ("(EN8.2)", "normal"),
    ("(EN8.2)", "normal_small"),
    ("(EN8.2)", "subnormal"),
    ("(EN9.1)", "extreme_hi"),
    ("(EN9.1)", "extreme_lo"),
    ("(EN9.1)", "hundred"),
    ("(EN9.1)", "midpoint_carry"),
    ("(EN9.1)", "neg_normal"),
    ("(EN9.1)", "normal"),
    ("(EN9.1)", "normal_small"),
    ("(EN9.1)", "subnormal"),
    ("(EN9.2)", "extreme_hi"),
    ("(EN9.2)", "extreme_lo"),
    ("(EN9.2)", "hundred"),
    ("(EN9.2)", "midpoint_carry"),
    ("(EN9.2)", "neg_normal"),
    ("(EN9.2)", "normal"),
    ("(EN9.2)", "normal_small"),
    ("(EN9.2)", "subnormal"),
    ("(EN9.4)", "zero"),
    ("(ES10.4)", "negzero"),
    ("(ES12.6)", "negzero"),
    ("(ES15.10)", "zero"),
    ("(ES8.2)", "negzero"),
    ("(ES9.4)", "zero"),
    ("(F10.1)", "extreme_hi"),
    ("(F10.10)", "extreme_hi"),
    ("(F10.10)", "extreme_lo"),
    ("(F10.10)", "hundred"),
    ("(F10.10)", "midpoint"),
    ("(F10.10)", "midpoint_carry"),
    ("(F10.10)", "neg_normal"),
    ("(F10.10)", "negzero"),
    ("(F10.10)", "normal"),
    ("(F10.10)", "normal_small"),
    ("(F10.10)", "one"),
    ("(F10.10)", "subnormal"),
    ("(F10.10)", "tiny_round"),
    ("(F10.10)", "zero"),
    ("(F10.2)", "extreme_hi"),
    ("(F10.4)", "extreme_hi"),
    ("(F10.6)", "extreme_hi"),
    ("(F10.6)", "midpoint"),
    ("(F12.1)", "extreme_hi"),
    ("(F12.10)", "extreme_hi"),
    ("(F12.10)", "hundred"),
    ("(F12.10)", "midpoint"),
    ("(F12.10)", "neg_normal"),
    ("(F12.10)", "negzero"),
    ("(F12.10)", "normal"),
    ("(F12.2)", "extreme_hi"),
    ("(F12.4)", "extreme_hi"),
    ("(F12.6)", "extreme_hi"),
    ("(F15.1)", "extreme_hi"),
    ("(F15.10)", "extreme_hi"),
    ("(F15.2)", "extreme_hi"),
    ("(F15.4)", "extreme_hi"),
    ("(F15.6)", "extreme_hi"),
    ("(F20.1)", "extreme_hi"),
    ("(F20.10)", "extreme_hi"),
    ("(F20.2)", "extreme_hi"),
    ("(F20.4)", "extreme_hi"),
    ("(F20.6)", "extreme_hi"),
    ("(F25.1)", "extreme_hi"),
    ("(F25.10)", "extreme_hi"),
    ("(F25.2)", "extreme_hi"),
    ("(F25.4)", "extreme_hi"),
    ("(F25.6)", "extreme_hi"),
    ("(F8.1)", "extreme_hi"),
    ("(F8.10)", "extreme_hi"),
    ("(F8.10)", "extreme_lo"),
    ("(F8.10)", "hundred"),
    ("(F8.10)", "midpoint"),
    ("(F8.10)", "midpoint_carry"),
    ("(F8.10)", "neg_normal"),
    ("(F8.10)", "negzero"),
    ("(F8.10)", "normal"),
    ("(F8.10)", "normal_small"),
    ("(F8.10)", "one"),
    ("(F8.10)", "subnormal"),
    ("(F8.10)", "tiny_round"),
    ("(F8.10)", "zero"),
    ("(F8.2)", "extreme_hi"),
    ("(F8.4)", "extreme_hi"),
    ("(F8.4)", "midpoint"),
    ("(F8.6)", "extreme_hi"),
    ("(F8.6)", "hundred"),
    ("(F8.6)", "midpoint"),
    ("(F8.6)", "neg_normal"),
    ("(F8.6)", "negzero"),
    ("(F8.6)", "normal"),
    ("(F9.1)", "extreme_hi"),
    ("(F9.10)", "extreme_hi"),
    ("(F9.10)", "extreme_lo"),
    ("(F9.10)", "hundred"),
    ("(F9.10)", "midpoint"),
    ("(F9.10)", "midpoint_carry"),
    ("(F9.10)", "neg_normal"),
    ("(F9.10)", "negzero"),
    ("(F9.10)", "normal"),
    ("(F9.10)", "normal_small"),
    ("(F9.10)", "one"),
    ("(F9.10)", "subnormal"),
    ("(F9.10)", "tiny_round"),
    ("(F9.10)", "zero"),
    ("(F9.2)", "extreme_hi"),
    ("(F9.4)", "extreme_hi"),
    ("(F9.6)", "extreme_hi"),
    ("(F9.6)", "hundred"),
    ("(F9.6)", "midpoint"),
    ("(F9.6)", "neg_normal"),
    ("(G10.10)", "hundred"),
    ("(G10.10)", "midpoint"),
    ("(G10.10)", "midpoint_carry"),
    ("(G10.10)", "neg_normal"),
    ("(G10.10)", "negzero"),
    ("(G10.10)", "normal"),
    ("(G10.10)", "one"),
    ("(G10.10)", "zero"),
    ("(G10.6)", "hundred"),
    ("(G10.6)", "midpoint"),
    ("(G10.6)", "midpoint_carry"),
    ("(G10.6)", "neg_normal"),
    ("(G10.6)", "negzero"),
    ("(G10.6)", "normal"),
    ("(G10.6)", "one"),
    ("(G10.6)", "zero"),
    ("(G12.10)", "hundred"),
    ("(G12.10)", "midpoint"),
    ("(G12.10)", "midpoint_carry"),
    ("(G12.10)", "neg_normal"),
    ("(G12.10)", "negzero"),
    ("(G12.10)", "normal"),
    ("(G12.10)", "one"),
    ("(G12.10)", "zero"),
    ("(G15.10)", "neg_normal"),
    ("(G15.10)", "negzero"),
    ("(G8.10)", "hundred"),
    ("(G8.10)", "midpoint"),
    ("(G8.10)", "midpoint_carry"),
    ("(G8.10)", "neg_normal"),
    ("(G8.10)", "negzero"),
    ("(G8.10)", "normal"),
    ("(G8.10)", "one"),
    ("(G8.10)", "zero"),
    ("(G8.4)", "hundred"),
    ("(G8.4)", "midpoint"),
    ("(G8.4)", "midpoint_carry"),
    ("(G8.4)", "neg_normal"),
    ("(G8.4)", "negzero"),
    ("(G8.4)", "normal"),
    ("(G8.4)", "one"),
    ("(G8.4)", "zero"),
    ("(G8.6)", "hundred"),
    ("(G8.6)", "midpoint"),
    ("(G8.6)", "midpoint_carry"),
    ("(G8.6)", "neg_normal"),
    ("(G8.6)", "negzero"),
    ("(G8.6)", "normal"),
    ("(G8.6)", "one"),
    ("(G8.6)", "zero"),
    ("(G9.10)", "hundred"),
    ("(G9.10)", "midpoint"),
    ("(G9.10)", "midpoint_carry"),
    ("(G9.10)", "neg_normal"),
    ("(G9.10)", "negzero"),
    ("(G9.10)", "normal"),
    ("(G9.10)", "one"),
    ("(G9.10)", "zero"),
    ("(G9.4)", "neg_normal"),
    ("(G9.4)", "negzero"),
    ("(G9.6)", "hundred"),
    ("(G9.6)", "midpoint"),
    ("(G9.6)", "midpoint_carry"),
    ("(G9.6)", "neg_normal"),
    ("(G9.6)", "negzero"),
    ("(G9.6)", "normal"),
    ("(G9.6)", "one"),
    ("(G9.6)", "zero"),
    ("(I3)", "i_big"),
    ("(L1)", "l_false"),
    ("(L1)", "l_true"),
    ("(L2)", "l_false"),
    ("(L2)", "l_true"),
    ("(L4)", "l_false"),
    ("(L4)", "l_true"),
}


PROG_HEADER = """\
PROGRAM FMTMATRIX
  INTEGER I
  CHARACTER(LEN=60) S
  DOUBLE PRECISION O, ZR
  O = 1.0D0
  ZR = 0.0D0
"""


def _program() -> str:
    """The fixture: one internal WRITE per case, printed with its index.

    Each value class is written as an inline expression, so no per-class
    variable is needed and the declaration/executable ordering question does
    not arise.  ``O`` and ``ZR`` exist only so the Inf/NaN classes are
    runtime arithmetic rather than a folded literal gfortran would reject.
    """
    body = []
    for i, (_dn, _vc, fmt, expr, _axis) in enumerate(CASES):
        body.append(f"  WRITE(S,'{fmt}') {expr}\n"
                    f"  PRINT '(A)', '<{i}|'//S//'|>'\n")
    return PROG_HEADER + "".join(body) + "END\n"


def _run(cmd, **kw):
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    kw.setdefault("timeout", 900)
    return subprocess.run(cmd, **kw)



def test_format_matrix_matches_gfortran(tmp_path):
    """Every descriptor x value-class cell: generated output == gfortran.

    The known-divergence list is checked in both directions, so it cannot
    become a stale hand-list: an entry that starts passing fails here, and a
    new divergence fails here until it is recorded.
    """
    src = tmp_path / "fmtmatrix.f90"
    src.write_text(_program())

    ref_exe = tmp_path / "ref_fmtmatrix"
    r = _run(["gfortran", "-o", str(ref_exe), str(src)])
    assert r.returncode == 0, (
        "gfortran rejected the generated fixture — the fixture itself is "
        f"wrong, not the product:\n{r.stderr[:2000]}")

    out = tmp_path / "out_fmtmatrix"
    _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
          str(src), "-o", str(out)])
    cpp = list(out.glob("*.cpp"))
    assert cpp, "no .cpp emitted"
    exe = tmp_path / "gen_fmtmatrix"
    r = _run(["g++", "-std=c++17", "-O1", "-I", str(out),
              "-I", str(out / "runtime")] + [str(p) for p in cpp] +
             ["-o", str(exe), "-lpthread"])
    assert r.returncode == 0, f"generated C++ did not compile:\n{r.stderr[:2000]}"

    ref = _run([str(ref_exe)], cwd=str(tmp_path)).stdout.splitlines()
    got = _run([str(exe)], cwd=str(tmp_path)).stdout.splitlines()
    assert len(ref) == len(got) == len(CASES), (
        f"expected {len(CASES)} lines, gfortran {len(ref)}, generated {len(got)}")

    diverging = set()
    for i, (_dn, _vc, fmt, _lit, _axis) in enumerate(CASES):
        if ref[i] != got[i]:
            diverging.add((fmt, _vc))

    newly = diverging - KNOWN_DIVERGENCES
    stale = KNOWN_DIVERGENCES - diverging
    report = []
    if newly:
        report.append(f"{len(newly)} NEW divergence(s) not in the XFAIL list:")
        for fmt, vc in sorted(newly)[:20]:
            report.append(f"    {vc:<16s} {fmt}")
    if stale:
        report.append(f"{len(stale)} STALE XFAIL entr(ies) — they now pass, "
                      "remove them (that is the point of the list):")
        for fmt, vc in sorted(stale)[:20]:
            report.append(f"    {vc:<16s} {fmt}")
    assert not report, "\n".join(report)
