"""An EN edit descriptor is engineering notation, not scaled E.

R27-5 root cause (c), last group (191 of the matrix's 366 cells).  The
parser emitted the right marker (``\\x01N<w>.<d>,0``) but
``fortran_marker_to_string`` fed both 'S' and 'N' to ``fortran_e_format``
with scale 1 — i.e. EN was implemented as ES, and an engineering formatter
did not exist at all::

    EN12.4 on 12.345   gfortran " 12.3450E+00"   was "  1.2345E+01"
    EN12.4 on 1234.5   gfortran "  1.2345E+03"   was "  1.2345E+03"  (coincidence)
    EN8.1  on 12.345   gfortran "12.3E+00"       was " 1.2E+01"

Engineering notation puts the exponent at the largest multiple of 3 not
exceeding the value's decimal exponent, so the significand's integer part
has 1..3 digits and there are exactly d digits after the point — that is
``int_digits + d`` significant digits, not E/ES's ``d + 1``.

Two further subtleties gfortran shows, both asserted below: a ZERO keeps a
single integer digit (``EN12.4`` on 0.0 is ``0.0000E+00``, not three), and
a three-digit exponent drops the ``E`` (``EN15.6`` on a subnormal is
``14.821969-324``).
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

ROOT = Path(__file__).resolve().parents[2]

# (value expression, format) — one WRITE each so a mismatch names the case.
# ``O``/``ZR`` produce Inf/NaN as runtime values (a folded literal is
# rejected by gfortran).
CASES = [
    ("0.0D0", "(EN12.4)"),
    ("0.0D0", "(EN9.4)"),
    ("0.0D0", "(EN15.10)"),
    ("-0.0D0", "(EN12.4)"),
    ("12.345D0", "(EN12.4)"),
    ("12.345D0", "(EN15.4)"),
    ("12.345D0", "(EN8.1)"),
    ("12.345D0", "(EN9.1)"),
    ("1234.5D0", "(EN12.4)"),
    ("1234.5D0", "(EN15.6)"),
    ("123456.0D0", "(EN15.4)"),
    ("0.012345D0", "(EN12.4)"),
    ("0.00012345D0", "(EN15.6)"),
    ("-12.345D0", "(EN12.4)"),
    ("-1234.5D0", "(EN15.6)"),
    ("9.99995D0", "(EN12.4)"),
    ("1.0D0", "(EN12.4)"),
    ("100.0D0", "(EN12.4)"),
    # Ends of the range: no pow() may be involved, and a 3-digit exponent
    # loses the letter.
    ("1.0D308", "(EN15.10)"),
    ("1.0D-308", "(EN15.10)"),
    ("1.5D-323", "(EN15.6)"),
    ("5.0D-324", "(EN15.6)"),
    ("O/ZR", "(EN12.4)"),
    ("ZR/ZR", "(EN12.4)"),
]

PROG = """\
PROGRAM GAPEN
  DOUBLE PRECISION O, ZR
  CHARACTER(LEN=40) S
  O = 1.0D0
  ZR = 0.0D0
""" + "".join(
    f"  WRITE(S,'{f}') {v}\n  PRINT '(A)', '<{i}|'//S//'|>'\n"
    for i, (v, f) in enumerate(CASES)) + "END\n"


def _run(cmd, **kw):
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    kw.setdefault("timeout", 300)
    return subprocess.run(cmd, **kw)


def test_en_descriptor_matches_gfortran(tmp_path):
    """Every EN case must be exactly gfortran's field."""
    f = tmp_path / "en.f90"
    f.write_text(PROG)
    ref_exe = tmp_path / "ref_en"
    r = _run(["gfortran", "-o", str(ref_exe), str(f)])
    assert r.returncode == 0, f"gfortran rejected the fixture:\n{r.stderr[:1500]}"
    out = tmp_path / "out_en"
    _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
          str(f), "-o", str(out)])
    cpp = list(out.glob("*.cpp"))
    assert cpp, "no .cpp emitted"
    exe = tmp_path / "gen_en"
    r = _run(["g++", "-std=c++17", "-O1", "-I", str(out),
              "-I", str(out / "runtime")] + [str(p) for p in cpp] +
             ["-o", str(exe), "-lpthread"])
    assert r.returncode == 0, f"generated C++ did not compile:\n{r.stderr[:1500]}"

    ref = _run([str(ref_exe)], cwd=str(tmp_path)).stdout.splitlines()
    got = _run([str(exe)], cwd=str(tmp_path)).stdout.splitlines()
    assert len(ref) == len(got) == len(CASES), (
        f"expected {len(CASES)} lines, gfortran {len(ref)}, generated {len(got)}")
    bad = [f"  {CASES[i][0]:>12s} {CASES[i][1]:<12s} "
           f"gfortran {ref[i].strip()!r} generated {got[i].strip()!r}"
           for i in range(len(CASES)) if ref[i] != got[i]]
    assert not bad, ("EN edit descriptor differs from gfortran:\n"
                     + "\n".join(bad))


# ── Aw on a CHARACTER value wider than the field ─────────────────────
#
# Fortran's A edit descriptor is width-based: it writes the LEFTMOST w
# characters when the value is longer than the field, and right-justifies
# only when the field is wider.  A CHARACTER literal lowers to const char*
# and took the "A format for non-string types" arm, which memcpy'd the
# POINTER (sizeof(const char*) == 8) and never truncated — so A2 on
# 'ABCDEFGHIJ' printed all ten characters.  Covered for a literal and for a
# variable, because they take different overloads.
A_CASES = [
    ("'ABCDEFGHIJ'", "(A2)"),
    ("'ABCDEFGHIJ'", "(A4)"),
    ("'ABCDEFGHIJ'", "(A10)"),
    ("'ABCDEFGHIJ'", "(A12)"),
    ("'AB'", "(A2)"),
    ("'AB'", "(A4)"),
    ("V", "(A2)"),
    ("V", "(A4)"),
    ("V", "(A10)"),
    ("V", "(A12)"),
]

A_PROG = """\
PROGRAM GAPAW
  CHARACTER(LEN=12) V
  CHARACTER(LEN=40) S
  V = 'ABCDEFGHIJ'
""" + "".join(
    f"  WRITE(S,'{f}') {v}\n  PRINT '(A)', '<{i}|'//S//'|>'\n"
    for i, (v, f) in enumerate(A_CASES)) + "END\n"


def test_a_descriptor_width_matches_gfortran(tmp_path):
    """Aw must take the leftmost w characters when the value is longer."""
    f = tmp_path / "aw.f90"
    f.write_text(A_PROG)
    ref_exe = tmp_path / "ref_aw"
    r = _run(["gfortran", "-o", str(ref_exe), str(f)])
    assert r.returncode == 0, f"gfortran rejected the fixture:\n{r.stderr[:1500]}"
    out = tmp_path / "out_aw"
    _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
          str(f), "-o", str(out)])
    cpp = list(out.glob("*.cpp"))
    assert cpp, "no .cpp emitted"
    exe = tmp_path / "gen_aw"
    r = _run(["g++", "-std=c++17", "-O1", "-I", str(out),
              "-I", str(out / "runtime")] + [str(p) for p in cpp] +
             ["-o", str(exe), "-lpthread"])
    assert r.returncode == 0, f"generated C++ did not compile:\n{r.stderr[:1500]}"
    ref = _run([str(ref_exe)], cwd=str(tmp_path)).stdout.splitlines()
    got = _run([str(exe)], cwd=str(tmp_path)).stdout.splitlines()
    assert len(ref) == len(got) == len(A_CASES), (
        f"expected {len(A_CASES)} lines, gfortran {len(ref)}, generated {len(got)}")
    bad = [f"  {A_CASES[i][0]:>16s} {A_CASES[i][1]:<8s} "
           f"gfortran {ref[i].strip()!r} generated {got[i].strip()!r}"
           for i in range(len(A_CASES)) if ref[i] != got[i]]
    assert not bad, ("A edit descriptor differs from gfortran:\n" + "\n".join(bad))
