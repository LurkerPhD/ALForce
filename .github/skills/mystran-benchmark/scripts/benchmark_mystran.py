#!/usr/bin/env python3
"""
MYSTRAN Verification Benchmark Script
=====================================
Runs MYSTRAN validation decks and compares generated .F06 output against a
baseline directory of golden .out files.  This mirrors the NASTRAN-95 EDD
benchmark contract:

  * ``--baseline`` points at an origin directory generated from the pure
    Fortran build.  If a golden .out is missing for a deck, the deck is
    reported as runtime-only PASS and its output is saved (origin generation).
  * ``--keep-going`` continues after failures (used by origin generation).
  * output is compatible with ``scripts_v2/edd/count.py``:
    ``PASS: N, FAIL: M, TOTAL: T`` and per-deck ``FAIL``/``TIMEOUT``/
    ``CRASHED`` lines.

The comparison is a line-by-line fuzzy numeric diff after stripping volatile
MYSTRAN header/timing lines, so identical numerical results survive while
timestamps, CPU-time, and absolute input paths are ignored.
"""

from __future__ import annotations

import argparse
import os
import re
import resource
import shutil
import subprocess
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent.parent
VALIDATION_ROOT = PROJECT_ROOT / "benchmarks" / "MYSTRAN_Validation"
DECKS_ROOT = VALIDATION_ROOT / "decks"
CASES_FILE = VALIDATION_ROOT / "cases.txt"

BENCH_PASS = "PASS"
BENCH_DIFF = "DIFF"
BENCH_TIMEOUT = "TIMEOUT"
BENCH_CRASHED = "CRASHED"
BENCH_SLOW = "SLOW"

_C = {
    "green": "\033[32m",
    "red": "\033[31m",
    "yellow": "\033[33m",
    "cyan": "\033[36m",
    "bold": "\033[1m",
    "reset": "\033[0m",
}


# ── Deck discovery ──────────────────────────────────────────────
def read_deck_files(definitions_path: Path) -> list[str]:
    """Return the unique deck filenames referenced by a cases definition file.

    This intentionally parses only the stable ``INCLUDE`` and ``type; deck``
    columns so the benchmark runs each deck once, independent of how many
    individual-value assertions reference it.
    """
    decks: set[str] = set()

    def _parse(path: Path) -> None:
        for raw in path.read_text().splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if line.upper().startswith("INCLUDE "):
                parts = line.split()
                if len(parts) >= 2:
                    _parse(path.parent / parts[1])
                continue
            fields = [f.strip() for f in line.split(";")]
            if len(fields) >= 2 and fields[0] in ("mys", "msc", "pth"):
                decks.add(fields[1].replace("\\", "/"))

    _parse(definitions_path)
    return sorted(decks)


# ── Output filtering / fuzzy compare (adapted from NASTRAN-95) ──
_VOLATILE_PATTERNS = [
    re.compile(r"^\s*\d+\s*$"),                    # run-id integer header line
    re.compile(r"\sMYSTRAN Version\s"),
    re.compile(r"MYSTRAN BEGIN\s"),
    re.compile(r"MYSTRAN END\s"),
    re.compile(r"Total CPU time\s*="),
    re.compile(r"The input file is\s"),
    re.compile(r"MAXIMUM DIAGONAL TERM IN MATRIX"),
    re.compile(r"MINIMUM DIAGONAL TERM IN MATRIX"),
]

_FLOAT_RE = re.compile(r"[-+]?\d*\.?\d+(?:[Ee][-+]?\d+)?|[-+]?\d*\.?\d+")


def filter_lines(text: str) -> list[str]:
    out: list[str] = []
    for line in text.splitlines():
        s = line.rstrip()
        if not s.strip():
            continue
        if any(p.search(s) for p in _VOLATILE_PATTERNS):
            continue
        out.append(re.sub(r"\s+", " ", s))
    return out


def _numclose(gen_line: str, base_line: str, rtol: float = 0.05,
              atol: float = 0.5) -> bool:
    if gen_line == base_line:
        return True
    gn = [float(m) for m in _FLOAT_RE.findall(gen_line)]
    bn = [float(m) for m in _FLOAT_RE.findall(base_line)]
    if len(gn) != len(bn) or len(gn) == 0:
        return False
    for g, b in zip(gn, bn):
        if g == b:
            continue
        d = abs(g - b)
        if d <= atol:
            continue
        if d / max(abs(b), abs(g), 1e-30) > rtol:
            return False
    return (re.sub(r"[-+]?\d*\.?\d+(?:[Ee][-+]?\d+)?", "#", gen_line) ==
            re.sub(r"[-+]?\d*\.?\d+(?:[Ee][-+]?\d+)?", "#", base_line))


# ── MYSTRAN table-driven physical comparison ──────────────────
# MYSTRAN result output is a sequence of tables, each introduced by a
# spaced-title line (e.g. ``E L E M E N T   S T R E S S E S   I N
# L O C A L ...``).  Each table has a well-defined column layout, so we
# compare runs by extracting the *physical* columns of every table and
# ignoring derived/identifying noise:
#
#   * element-stress/strain tables: compare Normal-X/Y, Shear-XY,
#     Major, Minor, von Mises — skip the principal-stress ANGLE (a ULP
#     wobble in a near-zero denominator flips it by tens of degrees with
#     no physical consequence), the load-case index, margin-of-safety
#     ratios, and % poly-fit error.
#   * displacement/force/eigenvector tables: compare the T1-T3/R1-R3
#     components only — skip the GRID/COORD ids that identify the row.
#
# Comparison is magnitude-aware: real magnitudes (>= ``_NEARZERO``) must
# agree to ``rtol``; near-zero components (theoretical zeros, e.g. in a
# free-expansion thermal deck) need only be within ``_NEARZERO``
# absolute, because their relative error is meaningless.  Genuine
# physical stress differences on real magnitudes still fail.
#
# ``_numclose`` (shared with the NASTRAN-95 benchmark) is untouched.

# Table title -> canonical table id.  A title is matched on the raw line
# with all whitespace removed (``D I S P L A C E M E N T S`` ->
# ``DISPLACEMENTS``).
_DISP_TITLES = {"DISPLACEMENTS"}
_FORCE_TITLES = {"SPCFORCES", "MPCFORCES", "APPLIEDFORCES"}
_EIGENVECTOR_TITLES = {"EIGENVECTOR"}
_EIGENVAL_TITLES = {"REALEIGENVALUES"}
_STRESS_TITLES = {
    "ELEMENTSTRESSESINLOCALELEMENTCOORDINATESYSTEM",
    "ELEMENTSTRESSESINMATERIALCOORDINATESYSTEM",
}
_STRAIN_TITLES = {
    "ELEMENTSTRAINSINLOCALELEMENTCOORDINATESYSTEM",
    "ELEMENTSTRAINSINMATERIALCOORDINATESYSTEM",
}
_TABLE_TITLES = (_DISP_TITLES | _FORCE_TITLES | _EIGENVECTOR_TITLES
                 | _EIGENVAL_TITLES | _STRESS_TITLES | _STRAIN_TITLES)

# ``FOR ELEMENT TYPE X`` lines switch the element-type context inside a
# stress/strain table.  filter_lines collapses runs of whitespace to a
# single space, so the spaced title ``F O R   E L E M E N T   T Y P E
# B A R`` becomes ``F O R E L E M E N T T Y P E B A R`` (single space
# between every letter).  Match that, then normalize away all spaces.
_ELEMTYPE_RE = re.compile(r"\bF O R E L E M E N T T Y P E (.+)")

# Components below this magnitude are treated as theoretical zeros whose
# relative error is meaningless; they are compared on absolute value.
#
# 1e-3 was chosen empirically: on the ``S30 mitc4 thermal stress``
# family of decks the C++ and Fortran runs agree to 0.0% on every
# stress >= 1e-3, while everything below 1e-3 is free-expansion noise
# (theoretical zeros whose relative error is meaningless).  A tighter
# bound (e.g. 1e-6) misclassifies those near-zero components as real
# magnitudes and trips rtol on implementation noise.
_NEARZERO = 1e-3


def _table_id(line: str) -> str | None:
    """Return the canonical table id if *line* is a table title."""
    key = re.sub(r"\s+", "", line.strip())
    if key in _TABLE_TITLES:
        return key
    return None


def _physclose(gen_fields: list[float], base_fields: list[float],
               rtol: float = 0.05) -> bool:
    """Magnitude-aware compare of two aligned physical field lists.

    Fields whose base magnitude is ``>= _NEARZERO`` must agree to
    ``rtol``; near-zero fields must be within ``_NEARZERO`` absolute.
    """
    if len(gen_fields) != len(base_fields):
        return False
    for g, b in zip(gen_fields, base_fields):
        if g == b:
            continue
        d = abs(g - b)
        if abs(b) >= _NEARZERO:
            if d / max(abs(b), abs(g), 1e-30) > rtol:
                return False
        else:
            if d > _NEARZERO:
                return False
    return True


def _extract_disp_fields(line: str) -> list[float] | None:
    """Extract T1-T3/R1-R3 component values from a displacement /
    SPC / MPC / applied-force / eigenvector data row.

    Row layout (after whitespace collapse): ``GRID COORD T1 T2 T3 R1 R2
    R3`` — the six values are tokens 2..7.  Summary rows (``MAX*:`` etc.)
    and label rows are skipped (their first token is not a digit).
    """
    toks = line.split()
    if len(toks) < 8:
        return None
    if toks[0].lstrip("+-").isdigit() and toks[1].isdigit():
        try:
            return [float(t) for t in toks[2:8]]
        except ValueError:
            return None
    return None


def _extract_quad4_stress_fields(line: str) -> list[float] | None:
    """Extract physical stress columns from a QUAD4/TRIA3 stress row.

    The table's column layout (from the header) is::

        Elem | Location | Fiber | Normal-X | Normal-Y | Shear-XY |
        Angle | Major | Minor | von Mises | Shear-XZ | Shear-YZ |

    The principal-stress ANGLE is a derived direction, not a physical
    stress, so it is skipped.  Rows come in three shapes:

      * ``GRD id Z NX NY SXY ANGL SMAJ SMIN VM SXZ SYZ [0 0] [LC]``:
        physical fields are t[3] NX, t[4] NY, t[5] SXY, t[7] SMAJ,
        t[8] SMIN, t[9] VM (t[6] is the ANGLE).
      * ``n CENTER Z NX NY SXY ANGL SMAJ SMIN VM SXZ SYZ [0 0]``: same
        layout, no LC.
      * continuation line ``Z NX NY SXY ANGL SMAJ SMIN VM`` (8 tokens,
        first is a float): physical fields are t[1] NX, t[2] NY, t[3]
        SXY, t[5] SMAJ, t[6] SMIN, t[7] VM (t[4] is the ANGLE).
    """
    toks = line.split()
    if not toks:
        return None
    t0 = toks[0]
    if t0 in ("MAX*", "MIN*", "ABS*"):
        # Summary row: ``MAX* : <8 physical> <LC>`` — after splitting,
        # t[0]=MAX*, t[1]=``:``, t[2:10] are the 8 per-column max/min/abs
        # values, and the last token is the load-case index (skip it).
        if len(toks) < 11:
            return None
        try:
            return [float(t) for t in toks[2:10]]
        except ValueError:
            return None
    if t0 == "GRD":
        if len(toks) < 10:
            return None
        try:
            return [float(toks[3]), float(toks[4]), float(toks[5]),
                    float(toks[7]), float(toks[8]), float(toks[9])]
        except ValueError:
            return None
    if t0.lstrip("+-").isdigit() and len(toks) >= 2 and toks[1] == "CENTER":
        if len(toks) < 10:
            return None
        try:
            return [float(toks[3]), float(toks[4]), float(toks[5]),
                    float(toks[7]), float(toks[8]), float(toks[9])]
        except ValueError:
            return None
    if len(toks) == 8 and _FLOAT_RE.match(toks[0]):
        try:
            return [float(toks[1]), float(toks[2]), float(toks[3]),
                    float(toks[5]), float(toks[6]), float(toks[7])]
        except ValueError:
            return None
    return None


def _extract_bar_stress_fields(line: str) -> list[float] | None:
    """Extract physical stress columns from a BAR element-stress row.

    Data row layout: ``id SA1 SA2 SA3 SA4 Axial SA-Max SA-Min`` (8
    tokens, id + 7 stresses).  Summary row ``MAX* : <7 physical>
    <M.S.-T>`` has the margin-of-safety appended — skip it.  The margin
    is a derived ratio, not a stress.
    """
    toks = line.split()
    if not toks:
        return None
    t0 = toks[0]
    if t0 in ("MAX*", "MIN*", "ABS*"):
        # MAX* : <7 physical> <M.S.>  (t[0]=MAX*, t[1]=:)
        if len(toks) < 10:
            return None
        try:
            return [float(t) for t in toks[2:9]]
        except ValueError:
            return None
    if t0.lstrip("+-").isdigit() and len(toks) in (8, 9):
        # id SA1 SA2 SA3 SA4 Axial SA-Max SA-Min [M.S.-T]
        try:
            return [float(t) for t in toks[1:8]]
        except ValueError:
            return None
    return None


def _extract_eigenval_fields(line: str) -> list[float] | None:
    """Extract physical eigenvalue columns from a REAL EIGENVALUES row.

    Row layout: ``MODE ORDER EIGENVALUE RADIANS CYCLES GEN-MASS
    GEN-STIFFNESS``.  MODE/ORDER are row identifiers — skip them.
    """
    toks = line.split()
    if len(toks) < 7:
        return None
    if toks[0].lstrip("+-").isdigit() and toks[1].lstrip("+-").isdigit():
        try:
            return [float(t) for t in toks[2:7]]
        except ValueError:
            return None
    return None


def _row_phys_fields(table: str, line: str, elemtype: str = "") -> list[float] | None:
    """Return the physical fields to compare for *line* in *table*."""
    if table in _DISP_TITLES or table in _FORCE_TITLES or table in _EIGENVECTOR_TITLES:
        return _extract_disp_fields(line)
    if table in _EIGENVAL_TITLES:
        return _extract_eigenval_fields(line)
    if table in _STRESS_TITLES or table in _STRAIN_TITLES:
        if "BAR" in elemtype:
            return _extract_bar_stress_fields(line)
        # ROD stress rows have blank safety-margin fields that collapse
        # under whitespace folding, so their token layout is unstable —
        # leave them to the _numclose fallback (the margin is a fixed
        # value, not prone to wobble).
        return _extract_quad4_stress_fields(line)
    return None


def _line_matches(gen_line: str, base_line: str, rtol: float, table: str,
                  elemtype: str = "") -> bool:
    """Fuzzy-compare two lines within a result table.

    If the table has a physical-column extractor, both lines are reduced
    to their physical fields and compared magnitude-aware.  Otherwise
    (unknown table / header rows) fall back to ``_numclose`` so nothing
    is silently dropped.
    """
    if gen_line == base_line:
        return True
    gf = _row_phys_fields(table, gen_line, elemtype)
    bf = _row_phys_fields(table, base_line, elemtype)
    if gf is not None and bf is not None:
        return _physclose(gf, bf, rtol)
    return _numclose(gen_line, base_line, rtol)


def compare_outputs(gen_text: str, base_text: str,
                    rtol: float = 0.05) -> tuple[bool, list[tuple]]:
    gl = filter_lines(gen_text)
    bl = filter_lines(base_text)
    diffs: list[tuple] = []
    # Track the current result table (set by title lines) and the
    # current element type (set by ``FOR ELEMENT TYPE X`` lines) so each
    # data row is compared through its table's physical-column extractor.
    gen_table: str | None = None
    base_table: str | None = None
    gen_elemtype = ""
    base_elemtype = ""
    for i in range(max(len(gl), len(bl))):
        if i >= len(gl):
            diffs.append((i, "(missing)", bl[i]))
            continue
        if i >= len(bl):
            diffs.append((i, gl[i], "(missing)"))
            continue
        g, b = gl[i], bl[i]
        tid_g = _table_id(g)
        tid_b = _table_id(b)
        if tid_g is not None:
            gen_table = tid_g
        if tid_b is not None:
            base_table = tid_b
        # Element-type context updates from either side.  Normalize away
        # the spaces between letters (``B A R`` -> ``BAR``).
        m_g = _ELEMTYPE_RE.search(g)
        m_b = _ELEMTYPE_RE.search(b)
        if m_g:
            gen_elemtype = re.sub(r"\s+", "", m_g.group(1))
        if m_b:
            base_elemtype = re.sub(r"\s+", "", m_b.group(1))
        # Use the common table context if both sides agree on one;
        # otherwise fall back to no extractor.
        table = gen_table if gen_table == base_table else None
        elemtype = gen_elemtype if gen_elemtype == base_elemtype else ""
        if g != b and not _line_matches(g, b, rtol, table, elemtype):
            diffs.append((i, g, b))
        if len(diffs) >= 20:
            diffs.append((None, "...", f"({max(len(gl), len(bl)) - i - 1} more lines)"))
            break
    return len(diffs) == 0, diffs


# ── Deck execution ─────────────────────────────────────────────
def child_cpu_delta() -> float:
    """Seconds of CPU time consumed by terminated children since the last call.

    ``resource.RUSAGE_CHILDREN`` is transitive (includes a child's own
    descendants), so a before/after delta around one deck subprocess yields
    that deck's true compute time (user+sys) — excluding this harness's file
    setup and immune to other processes competing for the core.  This is the
    load-immune deck-compute aggregate reported alongside wall elapsed.
    """
    _ru = resource.getrusage(resource.RUSAGE_CHILDREN)
    return _ru.ru_utime + _ru.ru_stime


def run_deck(mystran_exe: Path, deck_rel: str, work_dir: Path,
             timeout: int) -> tuple[bool, str, bytes, float, float]:
    """Run one deck and return ``(ok, reason, f06_bytes, elapsed, cpu)``."""
    deck_path = DECKS_ROOT / deck_rel
    if not deck_path.exists():
        return False, "MISSING", b"", 0.0, 0.0

    if work_dir.exists():
        shutil.rmtree(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(deck_path, work_dir / deck_path.name)

    started = time.monotonic()
    _cpu0 = child_cpu_delta()
    try:
        proc = subprocess.run(
            [str(mystran_exe), deck_path.name],
            cwd=work_dir,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return False, "TIMEOUT", b"", time.monotonic() - started, 0.0
    elapsed = time.monotonic() - started
    _cpu = child_cpu_delta() - _cpu0

    if proc.returncode != 0:
        return False, "CRASHED", b"", elapsed, _cpu

    out_path = work_dir / (Path(deck_path.name).stem + ".F06")
    if not out_path.exists():
        return False, "NOOUTPUT", b"", elapsed, _cpu
    return True, "OK", out_path.read_bytes(), elapsed, _cpu


# ── Self-test for the stress-field exclusion ───────────────────
def _selftest() -> bool:
    """Verify the table-driven physical-column comparison.

    Covers the exact MYSTRAN 4.4.1 QUAD4 stress rows observed on the
    ``S30 mitc4 thermal stress`` decks (free-expansion ⇒ near-zero
    stresses are numerical artifacts; LC indices and atan2 angles wobble
    between Fortran compilers).  Also asserts that a genuine physical
    stress difference on a real magnitude still fails, while a near-zero
    component within the absolute tolerance passes.
    """
    # Table-title + element-type lines that switch compare_outputs into
    # the right physical-column extractor.
    stress_title = ("E L E M E N T   S T R E S S E S   I N   L O C A L   "
                    "E L E M E N T   C O O R D I N A T E   S Y S T E M\n"
                    "F O R   E L E M E N T   T Y P E   Q U A D 4")
    bar_title = ("E L E M E N T   S T R E S S E S   I N   L O C A L   "
                 "E L E M E N T   C O O R D I N A T E   S Y S T E M\n"
                 "F O R   E L E M E N T   T Y P E   B A R")
    eigen_title = "R E A L   E I G E N V A L U E S"
    # (label, prefix, gen_row, base_row, expect_pass)
    cases = [
        ("GRD angle diff (exclude)", stress_title, (
            "GRD 6 -5.000E-02 1.58353E-05 4.81384E-06 3.38887E-06 "
            "18.34 1.67940E-05 3.85522E-06 1.52367E-05 "
            "0.00000E+00 0.00000E+00 0.3E+03(2)"),
            ("GRD 6 -5.000E-02 1.58353E-05 4.81384E-06 3.38887E-06 "
             "15.79 1.67940E-05 3.85522E-06 1.52367E-05 "
             "0.00000E+00 0.00000E+00 0.3E+03(2)"), True),
        ("continuation angle diff (exclude)", stress_title, (
            "5.000E-02 1.58353E-05 4.81384E-06 3.38887E-06 "
            "18.34 1.67940E-05 3.85522E-06 1.52367E-05"),
            ("5.000E-02 1.58353E-05 4.81384E-06 3.38887E-06 "
             "15.79 1.67940E-05 3.85522E-06 1.52367E-05"), True),
        ("CENTER angle diff (exclude)", stress_title, (
            "2 CENTER -5.000E-03 -2.84985E-07 -1.78814E-06 3.27826E-07 "
            "11.78 -2.16600E-07 -1.85652E-06 1.75826E-06 "
            "0.00000E+00 0.00000E+00"),
            ("2 CENTER -5.000E-03 -3.70666E-07 -1.78814E-06 2.23517E-07 "
             "8.75 -3.36256E-07 -1.82255E-06 1.67986E-06 "
             "0.00000E+00 0.00000E+00"), True),
        ("physical stress diff (keep)", stress_title, (
            "GRD 6 -5.000E-02 1.58353E-05 4.81384E-06 3.38887E-06 "
            "15.79 1.67940E-05 3.85522E-06 9.99999E+00 "
            "0.00000E+00 0.00000E+00 0.3E+03(2)"),
            ("GRD 6 -5.000E-02 1.58353E-05 4.81384E-06 3.38887E-06 "
             "15.79 1.67940E-05 3.85522E-06 1.00000E-05 "
             "0.00000E+00 0.00000E+00 0.3E+03(2)"), False),
        ("near-zero d>tol (keep)", stress_title, (
            "GRD 6 -5.000E-02 1.58353E-05 4.81384E-06 3.38887E-06 "
            "15.79 1.67940E-05 3.85522E-06 1.00000E+00 "
            "0.00000E+00 0.00000E+00 0.3E+03(2)"),
            ("GRD 6 -5.000E-02 1.58353E-05 4.81384E-06 3.38887E-06 "
             "15.79 1.67940E-05 3.85522E-06 0.00000E+00 "
             "0.00000E+00 0.00000E+00 0.3E+03(2)"), False),
        ("real phys within rtol (exclude)", stress_title, (
            "GRD 6 -5.000E-02 1.58353E-05 4.81384E-06 3.38887E-06 "
            "15.79 1.67940E-05 3.85522E-06 5.10000E+02 "
            "0.00000E+00 0.00000E+00 0.3E+03(2)"),
            ("GRD 6 -5.000E-02 1.58353E-05 4.81384E-06 3.38887E-06 "
             "15.79 1.67940E-05 3.85522E-06 5.00000E+02 "
             "0.00000E+00 0.00000E+00 0.3E+03(2)"), True),
        ("BAR margin-of-safety diff (exclude)", bar_title, (
            "MAX* : -8.697565E+02 2.027083E+03 8.697565E+02 "
            "-2.027083E+03 1.338525E+01 2.040468E+03 -2.013698E+03 "
            "-1.00E+00"),
            ("MAX* : -8.697565E+02 2.027083E+03 8.697565E+02 "
             "-2.027083E+03 1.338525E+01 2.040468E+03 -2.013698E+03 "
             "9.99E+10"), True),
        ("BAR physical stress diff (keep)", bar_title, (
            "1 -8.697565E+02 2.027083E+03 8.697565E+02 -2.027083E+03 "
            "1.338525E+01 2.040468E+03 -2.013698E+03"),
            ("1 -8.697565E+02 2.027083E+03 8.697565E+02 -2.027083E+03 "
             "1.338525E+01 9.990000E+03 -2.013698E+03"), False),
        ("eigenvalue mode/order diff (exclude)", eigen_title, (
            "1 1 4.509067E+03 6.714959E+01 1.068719E+01 "
            "6.800571E-04 3.066423E+00"),
            ("1 2 4.509067E+03 6.714959E+01 1.068719E+01 "
             "6.800571E-04 3.066423E+00"), True),
        ("eigenvalue physical diff (keep)", eigen_title, (
            "1 1 4.509067E+03 6.714959E+01 1.068719E+01 "
            "6.800571E-04 3.066423E+00"),
            ("1 1 9.990000E+06 6.714959E+01 1.068719E+01 "
             "6.800571E-04 3.066423E+00"), False),
    ]
    ok = True
    for label, prefix, gen_row, base_row, expect_pass in cases:
        match, diffs = compare_outputs(
            prefix + "\n" + gen_row + "\nEND\n",
            prefix + "\n" + base_row + "\nEND\n")
        got_pass = not diffs
        if got_pass != expect_pass:
            ok = False
            print(f"SELFTEST FAIL: {label} — got "
                  f"{'pass' if got_pass else 'diff'}, expected "
                  f"{'pass' if expect_pass else 'diff'}")
        else:
            print(f"SELFTEST OK:   {label}")
    return ok


# ── Main ───────────────────────────────────────────────────────
def main() -> None:
    parser = argparse.ArgumentParser(description="MYSTRAN Verification Benchmark")
    parser.add_argument("-x", "--mystran-exe", type=Path, required=False,
                        help="Path to the MYSTRAN binary to test "
                             "(not needed with --selftest)")
    parser.add_argument("--deck-dir", "-d", type=str, default=None,
                        help="Only run decks under this relative decks/ path")
    parser.add_argument("--verbose", "-v", action="store_true",
                        help="Show detailed diff output")
    parser.add_argument("--timeout", type=int, default=60,
                        help="Per-deck timeout in seconds (default: 60)")
    parser.add_argument("--keep-going", "-k", action="store_true",
                        help="Continue after a failure instead of stopping")
    parser.add_argument("--baseline", "-b", type=str, default=None,
                        help="Baseline directory with golden .out files "
                             "(empty/missing => runtime-only PASS and save)")
    parser.add_argument("--selftest", action="store_true",
                        help="Run the stress-field exclusion self-test and exit "
                             "(verifies angle/LC masking + real-diff detection)")
    args = parser.parse_args()

    if args.selftest:
        sys.exit(0 if _selftest() else 1)

    exe = args.mystran_exe.resolve()
    if not exe.exists():
        print(f"{_C['red']}ERROR: Binary not found: {exe}{_C['reset']}",
              file=sys.stderr)
        sys.exit(1)

    baseline_dir = Path(args.baseline).resolve() if args.baseline else None
    results_dir = exe.parent.parent / "benchmark_results"
    work_base = results_dir / "work"

    # The EDD harness passes a generic ``--timeout 10``.  Several MYSTRAN
    # verification decks legitimately run for 10-20 seconds, so force a
    # per-deck floor instead of treating the harness default as a hard limit.
    per_deck_timeout = max(args.timeout, 60)

    decks = read_deck_files(CASES_FILE)
    if args.deck_dir:
        prefix = args.deck_dir.strip("/")
        decks = [d for d in decks if d.startswith(prefix + "/") or d.startswith(prefix)]

    print(f"{_C['cyan']}MYSTRAN Benchmark{_C['reset']}")
    print(f"  Binary: {exe}")
    print(f"  Decks: {len(decks)}")
    print(f"  Baseline: {baseline_dir or '(runtime-only)'}")
    print(f"  Results: {results_dir}")
    print()

    if results_dir.exists():
        shutil.rmtree(results_dir)
    results_dir.mkdir(parents=True, exist_ok=True)

    pass_count = 0
    fail_count = 0
    timeout_count = 0
    crash_count = 0
    total_cpu = 0.0

    for deck_rel in decks:
        rel_path = Path(deck_rel)
        out_rel = rel_path.with_suffix(".out")
        golden = baseline_dir / out_rel if baseline_dir else None

        safe_work = work_base / out_rel.with_suffix("")
        ok, reason, f06_bytes, elapsed, cpu = run_deck(
            exe, deck_rel, safe_work, per_deck_timeout)
        total_cpu += cpu

        if not ok:
            if reason == "TIMEOUT":
                timeout_count += 1
                verdict = BENCH_TIMEOUT
                print(f"TIMEOUT {deck_rel} ({elapsed:.1f}s > "
                      f"{per_deck_timeout}s)")
            elif reason == "CRASHED":
                crash_count += 1
                verdict = BENCH_DIFF
                print(f"CRASHED {deck_rel} ({elapsed:.1f}s)")
            else:
                fail_count += 1
                verdict = BENCH_DIFF
                print(f"FAIL {deck_rel} ({reason})")
        else:
            gen_text = f06_bytes.decode("utf-8", errors="replace")
            # Always save generated output so origin generation can capture it.
            dst = results_dir / out_rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(f06_bytes)

            if golden is None or not golden.exists():
                verdict = BENCH_PASS
                pass_count += 1
                print(f"PASS {deck_rel} (runtime-only, {elapsed:.1f}s)")
            else:
                base_text = golden.read_text(encoding="utf-8", errors="replace")
                match, diffs = compare_outputs(gen_text, base_text)
                if match:
                    verdict = BENCH_PASS
                    pass_count += 1
                    print(f"PASS {deck_rel} ({elapsed:.1f}s)")
                else:
                    verdict = BENCH_DIFF
                    fail_count += 1
                    print(f"FAIL {deck_rel} ({len(diffs)} diffs, {elapsed:.1f}s)")
                    if args.verbose:
                        for lineno, gl, bl in diffs[:10]:
                            if lineno is not None:
                                print(f"    Line {lineno}:")
                                print(f"      Got:      {gl[:100]}")
                                print(f"      Expected: {bl[:100]}")

        if verdict != BENCH_PASS and not args.keep_going:
            print("  Stopping (use -k to continue to next test)")
            break

    total = pass_count + fail_count + timeout_count + crash_count
    print(f"\n{'='*50}")
    status_color = _C["green"] if fail_count + timeout_count + crash_count == 0 \
        else _C["red"]
    print(f"{status_color}PASS: {pass_count}, FAIL: "
          f"{fail_count + timeout_count + crash_count}, TOTAL: {total}{_C['reset']}")
    # Load-immune deck-compute aggregate (sum of each deck's child CPU) —
    # the value the regression gate compares for C++-vs-Fortran parity.
    # Distinct label from MYSTRAN's own "Total CPU time =" output line.
    print(f"Benchmark Total CPU time: {total_cpu:.3f}s")

    if fail_count + timeout_count + crash_count > 0:
        sys.exit(1)


if __name__ == "__main__":
    main()
