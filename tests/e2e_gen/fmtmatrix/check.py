"""Score the format matrix: generated output must equal gfortran's, cell by cell.

Run by ctest as this test's judgement.  The fixture and the case list both
come from :mod:`tests.e2e_gen.fmtmatrix.gen` — the matrix the fixture
contains and the matrix scored here are the same object, so a cell cannot
be exercised without being scored or scored without being exercised.

The fixture is one program whose cases are grouped into SUBROUTINEs (the
generator does that to bound the compilation unit — see
``CASES_PER_SUBROUTINE``).  The grouping is invisible here: the subroutines
run in order and print the GLOBAL case index, so the whole program's stdout
is line ``i`` = ``CASES[i]``, exactly as when the cases were one long body.
A divergence still names its cell by its position in the matrix.

The check is an e2e by necessity: gfortran IS the oracle.  Any other judge
would have to be a hand-written expectation per cell, which is the shape
this matrix exists to avoid (see the generator's docstring).
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

# check.py lives at tests/e2e_gen/<test>/check.py, so the repo root — the
# directory that makes `tests` importable as a package — is THREE levels up,
# not two.  (Two was right while the checker sat at tests/e2e_gen/; moving it
# into its own test directory silently broke this import until it was caught.)
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from tests.e2e_gen.fmtmatrix.gen import CASES  # noqa: E402

# ── The divergence list ─────────────────────────────────────────────
#
# Measured 2026-09-13 against gfortran, first full run of the matrix: 378 of
# 4952 cells differed.  They were NOT 378 independent defects — they
# clustered into a handful of root causes, which is the point of a cross
# product:
#
#   EN 196  ``EN`` engineering format unimplemented, fell through to the E
#           path (``EN12.4`` on 12.345 gave ``1.2345E+01``; gfortran gives
#           ``12.3450E+00``).
#   F   86  field overflow: gfortran asterisk-fills a value that does not fit
#           its field (``F8.10`` on 0.0 -> ``********``) and drops the
#           leading zero when that is enough to fit (``F8.6`` on -0.0 ->
#           ``-.000000``); the generated code wrote the digits regardless.
#   G   68  the same overflow rule, plus the ``.000`` compact form G uses for
#           zero.
#   PE  14  the same overflow rule under a scale factor.
#   ES   5  ``ES`` lost the leading zero of the significand (``.0000E+00``
#           where gfortran gives ``0.0000E+00``) — which is also what made it
#           look like it fitted when it did not.
#   L    6  a LOGICAL in an L field emitted the raw byte (0x01 / 0x00)
#           instead of ``T`` / ``F``.
#   A    2  ``A`` did not honour the field width for a CHARACTER longer than
#           the field (``A2`` on 'ABCDEFGHIJ' must give ``AB``).
#   I    1  field overflow again, for an INTEGER.
#
# EMPTY IS THE GOAL, and the gfortran column is empty — all 15650 cells agree.
# Entries are removed only by fixing the divergence, never by trimming the
# matrix.  The check enforces BOTH directions, so this cannot rot: an entry
# that starts passing fails until it is deleted, and a new divergence fails
# until it is recorded.
#
# Per compiler, because the reference IS the compiler: a cell where ifort and
# gfortran differ is not a defect in either, and only one of them can be the
# oracle a given run compares against (`--fc`).  A flat list would either
# fail every ifort run or hide real gfortran defects.
KNOWN_DIVERGENCES: dict[str, set] = {
    'gfortran': set(),
    # G with a CARRYING significand and d = 5: ifort and gfortran disagree on
    # how many fraction digits the rounded value gets.
    #
    #     V = 9.99995D0   G12.5   ifort " 10.0000"   gfortran "  10.000"
    #     V = 9.99995D0   G15.5   ifort "    10.0000" gfortran "     10.000"
    #
    # Only d = 5: d = 4 agrees on both compilers despite also carrying, and so
    # does d = 6 (which does not carry at all).  That is what makes this a
    # rule rather than a rounding difference, and the rule is NOT yet
    # derived — a candidate model ("ifort does not re-read the exponent after
    # the carry") was measured against a 130-case G sweep and predicted only
    # 16 of them, so it is wrong.  Registered rather than guessed at; the
    # check fails the moment these start passing, which is the signal to
    # delete them.
    'ifort': {
        ('(G10.5)', 'midpoint_carry'), ('(G12.5)', 'midpoint_carry'),
        ('(G15.5)', 'midpoint_carry'), ('(G20.5)', 'midpoint_carry'),
        ('(G25.5)', 'midpoint_carry'),
        ('(G12.5)', 'neg_carry'), ('(G15.5)', 'neg_carry'),
        ('(G20.5)', 'neg_carry'), ('(G25.5)', 'neg_carry'),
        ('(G10.5)', 'carry_fraction'), ('(G12.5)', 'carry_fraction'),
        ('(G15.5)', 'carry_fraction'), ('(G20.5)', 'carry_fraction'),
        ('(G25.5)', 'carry_fraction'),
    },
}


def _run(cmd, **kw):
    kw.setdefault('capture_output', True)
    kw.setdefault('text', True)
    kw.setdefault('timeout', 900)
    return subprocess.run(cmd, **kw)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--src', required=True,
                    help='the generated fixture (.f90)')
    ap.add_argument('--ref-exe', required=True,
                    help='the gfortran reference executable')
    ap.add_argument('--cpp-exe', required=True,
                    help='the alforce-generated executable')
    ap.add_argument('--fc', default='gfortran',
                    help='the compiler the reference was built with; selects '
                         'which XFAIL column applies (a cell where the two '
                         'compilers differ is not a defect in either)')
    args = ap.parse_args(argv)
    xfail = KNOWN_DIVERGENCES.get(args.fc, set())

    src = Path(args.src)
    ref_exe, cpp_exe = Path(args.ref_exe), Path(args.cpp_exe)

    # The fixture must be what this checker scores.  If the build system
    # handed us a stale .f90 (a regeneration that did not fire), the line
    # count would still match CASES while the cells differ — catch it here
    # rather than reporting a phantom divergence.
    src_files = [src] + sorted(src.parent.glob(f'{src.stem}_s*.f90'))
    lines_of_src = sum(
        len([ln for ln in f.read_text().splitlines() if ln.startswith('  WRITE(')])
        for f in src_files
    )
    if lines_of_src != len(CASES):
        print(f'FIXTURE/MATRIX MISMATCH: {src} has {lines_of_src} WRITE '
              f'statements, the matrix has {len(CASES)} cells.  The fixture '
              f'is stale — it was not regenerated from '
              f'tests/e2e_gen/fmtmatrix/gen.py.',
              file=sys.stderr)
        return 2

    ref_run = _run([str(ref_exe)])
    if ref_run.returncode != 0:
        print(f'gfortran reference exited {ref_run.returncode}:\n'
              f'{ref_run.stderr[:2000]}', file=sys.stderr)
        return 2
    got_run = _run([str(cpp_exe)])
    if got_run.returncode != 0:
        print(f'generated C++ exited {got_run.returncode}:\n'
              f'{got_run.stderr[:2000]}', file=sys.stderr)
        return 2

    ref = ref_run.stdout.splitlines()
    got = got_run.stdout.splitlines()
    if not (len(ref) == len(got) == len(CASES)):
        print(f'expected {len(CASES)} lines, gfortran produced {len(ref)}, '
              f'generated produced {len(got)}', file=sys.stderr)
        return 2

    diverging = set()
    for i, (_dn, _vc, fmt, _lit, _axis) in enumerate(CASES):
        if ref[i] != got[i]:
            diverging.add((fmt, _vc))

    newly = diverging - xfail
    stale = xfail - diverging
    report = []
    if newly:
        report.append(f'{len(newly)} NEW divergence(s) not in the XFAIL list:')
        for fmt, vc in sorted(newly)[:20]:
            report.append(f'    {vc:<16s} {fmt}')
    if stale:
        report.append(f'{len(stale)} STALE XFAIL entr(ies) — they now pass, '
                      'remove them (that is the point of the list):')
        for fmt, vc in sorted(stale)[:20]:
            report.append(f'    {vc:<16s} {fmt}')
    if report:
        print('\n'.join(report), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
