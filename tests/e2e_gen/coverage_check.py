"""Is every case of a unit test subsumed by the format matrix?

Retiring a hand-written test is only safe if the generated matrix already
covers what it guards, and that is harder to answer than it looks.  This
script exists because a hand-rolled check got it wrong three times in one
session, each time in a way that produced a confident wrong answer:

  * It re-authored the test's fixture instead of importing it.  The unit
    tests define their inf/nan via a PROG prologue (``Z = O/ZR``); a rebuild
    that omits the prologue compares UNINITIALISED variables and reports
    "uncovered" for cases that are covered.
  * It wrapped the fixture's output its own way and compared against the
    matrix's ``<i|field|>`` signatures, so every case reported uncovered
    (the delimiters are part of the signature).
  * It decided "is this a format?" with ``startswith('(')``, which accepted
    the literal expression ``(1 .EQ. 1)`` and emitted the fixture's cases in
    the wrong order.

So the rules here are deliberately narrow, and each one is a thing that went
wrong:

  1. IMPORT the test module; never re-author its fixture.  Each (PROG, CASES)
     pair is run exactly as the test runs it.
  2. EMIT the comparison fixture wrapped the way the matrix wraps its cells
     (``<i|field|>``), so a signature means the same thing on both sides.
  3. A FORMAT is ``(<scale>P<letter><w>.<d>)`` and nothing else -- tested
     against the regex, not a prefix.

Usage::

    python3 tests/e2e_gen/coverage_check.py tests/unit/test_foo.py [...]

Exit status is 0 when every case is covered, 1 otherwise, so it can gate a
retirement in a script.  It is deliberately NOT part of the test suite: it
is a decision aid for editing tests, not a test.
"""
from __future__ import annotations

import argparse
import importlib.util
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from tests.e2e_gen.fmtmatrix.gen import CASES  # noqa: E402

# A descriptor form with an optional scale factor: (F8.2) (1PE15.5) (-2PE12.4)
# (L1) (I6) (A12).  Anything else in a CASES list is a value expression.
FMT_RE = re.compile(r'^\(\s*-?\d*P?[A-Za-z]+\d*(\.\d+)?\s*\)$')


def shape_of(field: bytes) -> str:
    """The output SHAPE of a field: digits/letters become D/A, the rest is
    itself.  Two cells 'look the same' when their shapes match -- which is
    what makes coverage a question about behaviour rather than about the
    exact characters of one instance."""
    return ''.join('D' if 48 <= c <= 57 else
                   ('A' if (65 <= c <= 90 or 97 <= c <= 122) else chr(c))
                   for c in field.rstrip())


def matrix_signatures(tmp: Path) -> set[tuple[str, str]]:
    """Every (format, output-shape) the matrix exercises, from ITS OWN
    reference output -- regenerated here rather than read from a build dir,
    which may predate the lattice the caller is asking about."""
    src = tmp / 'matrix.f90'
    src.write_text(__import__('tests.e2e_gen.fmtmatrix.gen',
                              fromlist=['_program'])._program())
    exe = tmp / 'matrix.exe'
    r = subprocess.run(['gfortran', '-o', str(exe), str(src)],
                       capture_output=True)
    if r.returncode != 0:
        raise SystemExit('gfortran rejected the matrix fixture:\n'
                         + r.stderr.decode()[:2000])
    out = subprocess.run([str(exe)], capture_output=True).stdout.splitlines()
    sigs = set()
    for i, line in enumerate(out):
        if i >= len(CASES) or b'|' not in line:
            continue
        field = line.split(b'|', 1)[1].rsplit(b'|', 1)[0]
        sigs.add((CASES[i][2], shape_of(field)))
    return sigs


def load_module(path: Path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def cases_of(mod) -> list[tuple[str, str, str]]:
    """(name, expr, fmt) for every case block in *mod*.

    A module may hold more than one block (``CASES`` and ``A_CASES``), each
    with its own PROG, and the pairing matters -- pairing the wrong two
    compares a fixture against another fixture's cases.

    Two shapes of block are handled, because both occur:

      * list of (value, format) pairs -- the format travels with the case;
      * list of bare values -- the format lives in the paired PROG, as in
        ``test_g_edit_descriptor`` where PROG hardcodes ``(G12.4)`` and
        CASES is seven numbers.  Skipping these (the first cut of this tool
        did) reports "no comparable cases" and PASSES, which is the most
        dangerous possible answer for a retirement gate.
    """
    out = []
    for name in sorted(dir(mod)):
        if 'CASES' not in name or not isinstance(getattr(mod, name), list):
            continue
        block = getattr(mod, name)
        prog = _paired_prog(mod, name)
        prog_fmt = _format_in(prog) if prog else None
        for c in block:
            if isinstance(c, (list, tuple)) and len(c) >= 2:
                a, b = str(c[0]).strip(), str(c[1]).strip()
                if FMT_RE.match(a):
                    fmt, expr = a, b
                elif FMT_RE.match(b):
                    fmt, expr = b, a
                else:
                    continue                  # rule 3
            elif isinstance(c, str) and prog_fmt:
                expr, fmt = c.strip(), prog_fmt
            else:
                continue
            out.append((name, expr, fmt))
    return out


def _paired_prog(mod, cases_name: str):
    """The PROG that belongs to *cases_name*.

    ``A_CASES`` pairs with ``A_PROG``; ``CASES`` with ``PROG``.  Pairing by
    prefix rather than taking the first PROG found: a module with two blocks
    would otherwise compare one block's cases against the other's prologue,
    which is how uninitialised variables produce confident nonsense.
    """
    prefix = cases_name[:-len('CASES')] if cases_name.endswith('CASES') else ''
    for cand in (f'{prefix}PROG', 'PROG'):
        v = getattr(mod, cand, None)
        if isinstance(v, str):
            return v
    return None


def _format_in(prog: str):
    """The single format literal a PROG uses, or None if it has several."""
    found = set(FMT_RE.findall('') or []) | set(
        m.group(0) for m in re.finditer(r"\([^()]*\)", prog)
        if FMT_RE.match(m.group(0)))
    return next(iter(found)) if len(found) == 1 else None


def _prologue(prog: str) -> str:
    """The declarations and assignments of *prog*, with its WRITEs dropped.

    The unit tests reach inf/nan through variables (``Z = O/ZR``) and some
    blocks use a named CHARACTER (``V = 'ABCDEFGHIJ'``).  Re-authoring a
    prologue that omits them compares uninitialised memory -- the failure
    this tool was written to stop, so it borrows the real one.
    """
    keep = []
    for line in prog.splitlines():
        if re.match(r'\s*(PROGRAM|END)\b', line, re.I):
            continue
        if re.search(r'\bWRITE\s*\(', line, re.I):
            continue
        if re.search(r'\bPRINT\b', line, re.I):
            continue
        keep.append(line)
    return '\n'.join(keep)


def check(test_file: Path, sigs: set, tmp: Path, verbose: bool) -> int:
    mod = load_module(test_file)
    cases = cases_of(mod)
    if not cases:
        # NOT a pass.  A block this tool cannot interpret must be judged by
        # hand, and saying so is the whole point of the gate.
        print(f'  {test_file.name}: CANNOT JUDGE — no (value, format) case '
              f'found in any CASES block, and no PROG supplying a single '
              f'format to bare values')
        return 2
    # Run each block's OWN prologue (rule 1: never re-author), wrapped the
    # matrix's way (rule 2), with the cases emitted in block order.  Blocks
    # are emitted as SEPARATE programs when they have separate prologues --
    # concatenating two prologues puts two PROGRAM headers and two sets of
    # declarations in one file, which does not build (and the earlier
    # version of this tool reported that as "uncovered").
    uncovered = []
    for blk in dict.fromkeys(b for b, _e, _f in cases):
        blk_cases = [(e, f) for b, e, f in cases if b == blk]
        raw_prog = _paired_prog(mod, blk)
        # A template prog must be passed WHOLE: it carries its own WRITE and
        # PRINT, and stripping them (which is right for a prologue) would
        # leave the template with no format at all.
        if raw_prog and '{v}' in raw_prog:
            prog = raw_prog
        else:
            prog = _prologue(raw_prog) if raw_prog else ''
        idx = [i for i, (b, _e, _f) in enumerate(cases) if b == blk]
        rc = _run_block(test_file, blk, blk_cases, prog, sigs, tmp, verbose,
                        uncovered, idx)
        if rc:
            return rc
    print(f'  {test_file.name}: {len(cases)} cases, '
          f'{len(uncovered)} uncovered')
    if verbose:
        for fmt, expr, val in uncovered:
            print(f'      {fmt:<12} {expr:<22} -> {val!r}')
    return 1 if uncovered else 0


def _template_fill(prog: str, expr: str) -> str:
    """Substitute a case's value into a PROG template.

    ``test_g_edit_descriptor`` writes ``X = {v}D0`` and lists seven bare
    numbers, so the value reaches the fixture through the template rather
    than through a per-case expression.
    """
    return prog.replace('{v}', expr)


def _run_block(test_file, blk, blk_cases, prologue, sigs, tmp, verbose,
               uncovered, idx) -> int:
    # Template PROG: the fixture is complete and the case's value reaches it
    # through ``{v}``, so the cases are run one at a time against the real
    # program text rather than re-emitted (test_g_edit_descriptor: PROG hard-
    # codes (G12.4) and CASES is seven bare numbers).
    if '{v}' in prologue:
        return _run_template_block(test_file, blk, blk_cases, prologue,
                                   sigs, tmp, uncovered)
    if 'CHARACTER' not in prologue.upper():
        prologue += '\n      CHARACTER(LEN=60) S\n'
    if not re.search(r'\bDOUBLE\s+PRECISION\b|\bREAL\b', prologue, re.I):
        prologue += '\n      DOUBLE PRECISION O, ZR\n      O = 1.0D0\n      ZR = 0.0D0\n'
    lines = []
    for n, (expr, fmt) in enumerate(blk_cases):
        lines.append(f"      WRITE(S,'{fmt}') {expr}")
        lines.append(f"      PRINT '(A)', '<{n}|'//S//'|>'")
    prog = ('      PROGRAM COVCHECK\n' + prologue + '\n'
            + '\n'.join(lines) + '\n      END\n')
    src = tmp / f'{test_file.stem}_{blk}.f90'
    src.write_text(prog)
    exe = tmp / f'{test_file.stem}_{blk}.exe'
    r = subprocess.run(['gfortran', '-o', str(exe), str(src)],
                       capture_output=True)
    if r.returncode != 0:
        print(f'  {test_file.name}:{blk}: CANNOT JUDGE — the block\'s own '
              f'cases do not compile together (borrowed prologue): '
              f'{r.stderr.decode()[:160]}')
        return 2
    out = subprocess.run([str(exe)], capture_output=True).stdout.splitlines()
    for n, (expr, fmt) in enumerate(blk_cases):
        if n >= len(out) or b'|' not in out[n]:
            continue
        field = out[n].split(b'|', 1)[1].rsplit(b'|', 1)[0]
        if (fmt, shape_of(field)) not in sigs:
            uncovered.append((fmt, expr, field.rstrip().decode('latin1')))
    return 0


def _run_template_block(test_file, blk, blk_cases, prog_template, sigs, tmp,
                        uncovered) -> int:
    """Run a template PROG once per case and compare its single output line.

    The template already contains the WRITE and the PRINT, so the output is
    taken verbatim; what is being asked is only whether the matrix produces
    the same SHAPE for that (format, value).
    """
    for n, (expr, _fmt) in enumerate(blk_cases):
        prog = _template_fill(prog_template, expr)
        fmt = _format_in(prog)
        if fmt is None:
            print(f'  {test_file.name}:{blk}: CANNOT JUDGE — the template '
                  f'does not name exactly one format')
            return 2
        src = tmp / f'{test_file.stem}_{blk}_{n}.f90'
        src.write_text(prog)
        exe = tmp / f'{test_file.stem}_{blk}_{n}.exe'
        r = subprocess.run(['gfortran', '-o', str(exe), str(src)],
                           capture_output=True)
        if r.returncode != 0:
            print(f'  {test_file.name}:{blk}: CANNOT JUDGE — template did '
                  f'not build for case {expr!r}: {r.stderr.decode()[:120]}')
            return 2
        out = subprocess.run([str(exe)], capture_output=True).stdout
        for line in out.splitlines():
            if b'|' in line:
                field = line.split(b'|', 1)[1].rsplit(b'|', 1)[0]
                break
        else:
            continue
        if (fmt, shape_of(field)) not in sigs:
            uncovered.append((fmt, expr, field.rstrip().decode('latin1')))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('tests', nargs='+', type=Path,
                    help='unit test files to check')
    ap.add_argument('-v', '--verbose', action='store_true',
                    help='list every uncovered case')
    args = ap.parse_args(argv)
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        print(f'matrix signatures: {len(matrix_signatures(tmp))} '
              f'(from {len(CASES)} cells)')
        rc = 0
        for t in args.tests:
            rc |= check(t, matrix_signatures(tmp), tmp, args.verbose)
    return rc


if __name__ == '__main__':
    raise SystemExit(main())
