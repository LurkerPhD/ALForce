"""The format differential matrix: the fixture, generated.

This module is the SINGLE AUTHORITY for the descriptor x value-class cross
product, and it emits the Fortran program that exercises every cell.  It is
imported by the checker and, separately, RUN by CMake to produce the fixture
inside the build tree — one definition, two consumers, so the matrix the
checker scores cannot drift from the matrix the fixture contains.

Why the fixture is generated rather than checked in:

  * A hand-listed case set is the same shape as the defect it is meant to
    catch.  A descriptor form or a value class that nobody thought of is
    silently not covered, and the fixture reports green — which is how
    R26-2/8/9/10/11/12/13/14 all passed e2e.  ``CASES`` is the CROSS PRODUCT,
    computed from the two authorities below, not written out.

Why it lives outside ``tests/unit``:

  * The check is an e2e: gfortran compiles the fixture, deepf2c converts the
    same source, g++ compiles that, and the two programs' output is compared
    line by line.  It was costing 160s of a 4:46 unit run.  As a generated
    e2e it gets the build system's dependency, cache and fingerprint
    machinery instead of re-running on every ``pytest tests/unit``.

This module imports NOTHING from the project, so CMake can list it alone in
``DEPENDS`` and be right: a change to it is the only change that can alter
the emitted program.  (The build's ``F2C_PIPELINE_DEPS`` covers ``src/``
separately, for the converter side.)
"""
from __future__ import annotations

import argparse
import sys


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


def main(argv: list[str] | None = None) -> int:
    """Write the fixture to ``--out``, or to stdout."""
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('-o', '--out', default=None,
                    help='write here (default: stdout)')
    args = ap.parse_args(argv)
    text = _program()
    if args.out:
        with open(args.out, 'w') as fh:
            fh.write(text)
    else:
        sys.stdout.write(text)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
