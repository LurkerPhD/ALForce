"""The format differential matrix: the fixture, generated.

This module is the SINGLE AUTHORITY for the descriptor x value-class cross
product, and it emits the Fortran program that exercises every cell.  It is
imported by the checker and, separately, RUN by CMake to produce the fixture
inside the build tree — one definition, two consumers, so the matrix the
checker scores cannot drift from the matrix the fixture contains.  It emits
the cases as several SUBROUTINEs rather than one long program body for
reasons that have nothing to do with coverage; see CASES_PER_SUBROUTINE.

Why the fixture is generated rather than checked in:

  * A hand-listed case set is the same shape as the defect it is meant to
    catch.  A descriptor form or a value class that nobody thought of is
    silently not covered, and the fixture reports green — which is how
    R26-2/8/9/10/11/12/13/14 all passed e2e.  ``CASES`` is the CROSS PRODUCT,
    computed from the two authorities below, not written out.

Why it lives outside ``tests/unit``:

  * The check is an e2e: gfortran compiles the fixture, alforce converts the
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
from pathlib import Path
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
    ("3PE", "(3PE{w}.{d})",   "real"),
    ("-1PE", "(-1PE{w}.{d})", "real"),
    ("-2PE", "(-2PE{w}.{d})", "real"),
    ("I",  "(I{w})",          "integer"),
    ("L",  "(L{w})",          "logical"),
    ("A",  "(A{w})",          "character"),
]

# Width / digit lattice.  Small widths are where the field-overflow and
# compact-form rules live, which is where R26-2/8/9 hid.
#
# The narrow widths 2..7 are not decoration: the "Infinity"/"Inf"/asterisk
# ladder for a non-finite value in an F field is decided ENTIRELY there
# (F7.4 -> "    Inf", F4.4 -> " Inf", F3.4 -> "Inf", F2.4 -> "**"), and a
# lattice starting at 8 cannot reach any of those cells.  They were covered
# by hand-written unit tests until this matrix subsumed them; the closure
# below is what let those tests be retired rather than left as the only
# guard.  Measured against the unit tests' own case lists: 32 of their
# formats were outside this lattice.
WIDTHS_REAL = [2, 3, 4, 5, 7, 8, 9, 10, 12, 15, 20, 25]
# d=5 was the other half of that gap: the kP unit cases pin (1PE15.5),
# (2PE15.5), (3PE15.5) and (-2PE15.5) specifically.
DIGITS = [1, 2, 4, 5, 6, 10]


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
    # The five classes below close the gaps left when the format unit tests
    # were folded into this matrix (task: retire them without losing
    # coverage).  Each is a BEHAVIOUR the matrix had no instance of, not a
    # different spelling of one it had:
    #   * carry under a NEGATIVE sign (the matrix only had +9.99995, and the
    #     sign interacts with the carry: "-.9999" vs "-1.000" field widths)
    #   * a NEGATIVE extreme (only extreme_hi was positive)
    #   * an integer part wider than 3 digits (largest was 100.0)
    #   * a non-terminating decimal, which is what exercises the digit-string
    #     rounding rather than a short exact value
    #   * a second subnormal, at a different exponent from 1.5D-323
    "neg_carry":   "-9.99995D0",
    "extreme_neg": "-1.0D308",
    "big_int":     "1234567.0D0",
    "irrational":  "3.14159265358979D0",
    "subnormal_lo": "5.0D-324",
    # Rounding-carry at the OTHER scale, and the fraction side of the
    # midpoint question.  Each was an instance in the E-descriptor unit test
    # whose output SHAPE is not reproduced by any class above -- measured,
    # they are not the same behaviour in different units:
    #   * 0.999995 carries into a new decade from BELOW 1, where 9.99995
    #     carries from below 10; the exponent and the digit count both move.
    #   * 0.12345 / 0.12355 sit either side of an exact decimal midpoint with
    #     a leading fraction, which 0.012345 does not exercise.
    #   * 1235.5 is the same midpoint question one decade up from 1234.5.
    #   * -6.02D23 is a large NEGATIVE exponent with a short significand.
    "carry_fraction": "0.999995D0",
    "lead_mid_lo": "0.12345D0",
    "lead_mid_hi": "0.12355D0",
    "midpoint_up": "1235.5D0",
    "neg_sci":     "-6.02D23",
    "short_frac":  "1.2345D0",
}

INT_VALUES = {
    "i_zero": "0", "i_one": "1", "i_neg": "-7", "i_big": "123456",
}
LOGICAL_VALUES = {
    "l_true": ".TRUE.", "l_false": ".FALSE.",
}
CHAR_VALUES = {
    "c_short": "'AB'", "c_long": "'ABCDEFGHIJ'",
    # Exactly the width of the widest A field in the lattice (A12).  The
    # two classes above are strictly shorter or longer, so neither reaches
    # the boundary where the value fills its field exactly -- no padding,
    # no truncation -- which is the case a retired A-descriptor unit test
    # pinned with a 12-character variable.  Found by comparing that test's
    # own output shapes against every matrix cell.
    "c_exact": "'ABCDEFGHIJKL'",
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

    Measured 2026-09-15 by sweeping ``kPE12.d`` over k in +-1..+-5 and
    d in 1..6 on gfortran, compiling AND running each (a rejection is a
    RUNTIME abort, not a compile error, so a compile-only probe would call
    every one of them acceptable)::

        k = +1  d >= 1        k = -1  d >= 2
        k = +2  d >= 1        k = -2  d >= 3
        k = +3  d >= 2        k = -3  d >= 4
        k = +4  d >= 3        k = -4  d >= 5
        k = +5  d >= 4

    i.e. symmetric in |k|, one looser on the positive side:
    ``d >= max(1, k - 1)`` for k > 0 and ``d >= |k| + 1`` for k < 0.
    gfortran's message is "Scale factor out of range in format specifier
    'E' or 'D'".

    The negative half was the only half implemented here, which held while
    DESCRIPTOR_FORMS listed no positive k above 2 (max(1, k-1) is 1 for both
    k=1 and k=2, so those never needed the rule).  Adding 3PE would have
    emitted a fixture that aborts mid-run — the failure the sweep was run to
    pin down.
    """
    if d < 1:
        return False
    k = _scale_factor(dname)
    if k < 0:
        return d >= -k + 1
    if k > 0:
        return d >= max(1, k - 1)
    return True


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
                for w in (1, 2, 4, 10):
                    cases.append((dname, vclass, tmpl.format(w=w), expr, "logical"))
        else:
            for vclass, expr in CHAR_VALUES.items():
                for w in (2, 4, 10, 12):
                    cases.append((dname, vclass, tmpl.format(w=w), expr, "character"))
    return cases


CASES = _build_cases()


# ── The compilation-unit budget ─────────────────────────────────────
#
# The matrix is emitted as N Fortran SUBROUTINES under one PROGRAM, not as
# one long program body.
#
# Why: alforce turns one Fortran PROGRAM into ONE C++ function, and g++'s
# per-function work (SSA, alias analysis, exception edges, register
# allocation) is superlinear in that function's statement count.  At the size
# this matrix had when the split was made (4952 cases), one program body
# became a 9915-line MAIN__() and cc1plus peaked at 13-20 GB under -O3 — the
# kernel OOM reports are a floor, those runs were killed.  Four configs
# compile in PARALLEL, so that was 4 x 13-20 GB on a 58 GB machine, which
# OOMed repeatedly because there was no memory cgroup.  The same code split
# into subroutines, measured at -O3:
#
#     one 9915-line function      13200-20070 MB   8:44
#     9 functions (~550 max)           1575 MB   1:29
#
# Byte-identical output, same total object size — the cost is per-FUNCTION,
# not per-statement.  Subroutines rather than separate programs because the
# rest of the framework keys on ONE artifact set per test (runner looks for
# `f2c_<name>_<fc>` and `gen/<name>/f2c_<name>_cpp`); one source file keeps
# that contract intact, and the reference, conversion and judgement all stay
# single.  So the rule is about the unit, never about coverage: CAP the cases
# per SUBROUTINE, and let the matrix grow without bound.  A shape test that
# wants more cells emits more subroutines, never a longer one.
#
# 600 is the measured-safe end of the run above (551 cases/subroutine peaked
# at 1575 MB); it leaves ~10x headroom under a 16 GB per-config budget.  The
# matrix has since grown past that measurement (the width, digit, descriptor
# and value-class lattices were widened to subsume the hand-written format
# tests), which raises the SUBROUTINE COUNT and not the unit size — exactly
# what this budget is for.
CASES_PER_SUBROUTINE = 600


def n_parts(total: int | None = None,
            per: int = CASES_PER_SUBROUTINE) -> int:
    """How many SUBROUTINEs the matrix is emitted as."""
    total = len(CASES) if total is None else total
    return max(1, -(-total // per))


def _slice_of(part: int, parts: int) -> tuple[list, int]:
    """The cases of *part*, and the GLOBAL index of the part's first case.

    Contiguous and order-preserving by construction: the parts run in order,
    so concatenating their output reproduces the whole matrix's output
    exactly.  That is what lets the checker keep comparing line ``i`` against
    ``CASES[i]`` with its loop untouched — a split that reordered or
    interleaved would silently mis-attribute every divergence.
    """
    total = len(CASES)
    per = -(-total // parts)          # ceil, so per <= CASES_PER_SUBROUTINE
    start = part * per
    return CASES[start:start + per], start


PROG_HEADER = """\
PROGRAM FMTMATRIX
  INTEGER I
"""

# Each subroutine needs its own locals: S is the internal-WRITE buffer and
# O/ZR exist only so the Inf/NaN classes are runtime arithmetic rather than a
# folded literal gfortran would reject.  Same declarations the single-program
# fixture had, repeated per subroutine because a Fortran subroutine does not
# see the caller's locals.
SUB_HEADER = """\
  CHARACTER(LEN=60) S
  DOUBLE PRECISION O, ZR
  O = 1.0D0
  ZR = 0.0D0
"""


def _subroutine_text(k: int, parts: int) -> str:
    cases, start = _slice_of(k, parts)
    out = [f"  SUBROUTINE PART_{k}\n", SUB_HEADER]
    for i, (_dn, _vc, fmt, expr, _axis) in enumerate(cases):
        out.append(f"  WRITE(S,'{fmt}') {expr}\n"
                   f"  PRINT '(A)', '<{start + i}|'//S//'|>'\n")
    out.append("  END\n")
    return "".join(out)


def _program() -> str:
    """The fixture: one internal WRITE per case, printed with its index.

    The cases are grouped into subroutines purely to bound the COMPILATION
    UNIT (see CASES_PER_SUBROUTINE) — the matrix, its order and its coverage
    are exactly what they were as a single body.  The printed index is the
    GLOBAL case index, so a divergence still names its cell by its position
    in ``CASES``.
    """
    parts = n_parts()
    out = [PROG_HEADER]
    for k in range(parts):
        out.append(f"  CALL PART_{k}\n")
    out.append("  END\n")
    for k in range(parts):
        out.append(_subroutine_text(k, parts))
    return "".join(out)


def _write_sharded(out_path: Path, shards: int) -> None:
    """Write ``out_path`` (main PROGRAM) and ``shards`` sibling ``_s<n>`` files."""
    parts = n_parts()
    main_lines = [PROG_HEADER]
    for k in range(parts):
        main_lines.append(f"  CALL PART_{k}\n")
    main_lines.append("  END\n")
    out_path.write_text("".join(main_lines))

    for s in range(shards):
        lo = (s * parts) // shards
        hi = ((s + 1) * parts) // shards
        shard_path = out_path.with_name(f"{out_path.stem}_s{s}{out_path.suffix}")
        if lo < hi:
            body = "".join(_subroutine_text(k, parts) for k in range(lo, hi))
        else:
            body = f"  ! empty shard {s}\n"
        shard_path.write_text(body)


def main(argv: list[str] | None = None) -> int:
    """Write the fixture to ``--out``, or to stdout."""
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('-o', '--out', default=None,
                    help='write here (default: stdout)')
    ap.add_argument('--shards', type=int, default=0,
                    help='if > 0, split subroutines into N sibling *_s<k>.f90 files')
    args = ap.parse_args(argv)
    if args.shards > 0:
        if not args.out:
            ap.error('--shards requires --out')
        _write_sharded(Path(args.out), args.shards)
        return 0
    text = _program()
    if args.out:
        with open(args.out, 'w') as fh:
            fh.write(text)
    else:
        sys.stdout.write(text)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
