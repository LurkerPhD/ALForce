"""The E/D edit descriptor must round its significand like gfortran.

Round-26 follow-up, R26-9 (🔴).  ``fortran_e_format`` computed its mantissa
by dividing the value by a power of ten and then printing THAT with
``snprintf("%.*f")``::

    double dec_exp = std::floor(std::log10(absv));
    double n_mant  = val / std::pow(10.0, dec_exp + 1.0);
    std::snprintf(buf, sizeof(buf), "%.*f", effective_decimals, n_mant);

Two things follow.  The division moves the rounding away from the midpoint
of the *original* value, so exact decimal midpoints round the wrong way; and
``std::pow(10.0, e)`` overflows/underflows at the ends of the exponent range,
so the mantissa collapses to 0 or 0.5.  Measured, ``WRITE(S,'(E12.4)')``::

    X = 0.012345D0   gfortran 0.1235E-01      generated 0.1234E-01
    X = 1234.5D0     gfortran 0.1234E+04      generated 0.1235E+04
    X = 5.0D-324     gfortran 0.4941-323      generated 0.5000-323
    X = 1.0D308      gfortran 0.1000+309      generated 0.0000+309

The scale-factor paths (``kP``) share the old mantissa logic and are wrong
in the same way — ``-1PE15.5`` on 1234.5 gives ``0.01235E+05`` where gfortran
gives ``0.01234E+05``, and a carry gives ``0.10000E+02`` against gfortran's
``0.01000E+03`` (same numeric value, different presentation).

G's E branch delegates here (``fortran_g_format``), so ``(G12.4)`` on
0.012345 is wrong for the same reason — see test_g_edit_descriptor.py.

The rounding is done by the C library's own ``%.*e``, which is correctly
rounded to the requested number of significant digits; the Fortran framing
(``0.dddd``, the ``kP`` point position, the exponent convention) is applied
to those digits afterwards.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

ROOT = Path(__file__).resolve().parents[2]

# (value literal, format) — one WRITE each so a mismatch names the case.
# Deliberately no ``Ew.0``: gfortran aborts at runtime on d=0 ("Scale factor
# out of range"), so there is no reference to compare against.
CASES = [
    # Ordinary magnitudes, the shapes the old code already got right.
    ("12.345D0", "(E12.4)"),
    ("-12.345D0", "(E12.4)"),
    ("0.0D0", "(E12.4)"),
    ("1.0D0", "(E12.4)"),
    # Exact decimal midpoints: the division moved the rounding.
    ("1234.5D0", "(E12.4)"),
    ("1235.5D0", "(E12.4)"),
    ("0.012345D0", "(E12.4)"),
    ("0.12345D0", "(E12.4)"),
    ("0.12355D0", "(E12.4)"),
    ("1234567.0D0", "(E12.4)"),
    # Rounding carries into a new decade.
    ("9.99995D0", "(E12.4)"),
    ("0.999995D0", "(E12.4)"),
    ("-9.99995D0", "(E12.4)"),
    # The ends of the exponent range: std::pow(10, e) overflows to inf at
    # e = 309 and underflows past the denormals, collapsing the mantissa.
    ("5.0D-324", "(E12.4)"),
    ("1.5D-323", "(E12.4)"),
    ("1.0D308", "(E12.4)"),
    ("-1.0D308", "(E12.4)"),
    ("1.0D-308", "(E12.4)"),
    # Other widths / digit counts.
    ("1234.5D0", "(E15.6)"),
    ("3.14159265358979D0", "(E20.10)"),
    ("2.718281828459045D0", "(E25.15)"),
    ("1234.5D0", "(E13.1)"),
    ("1234.5D0", "(E17.2)"),
    ("0.012345D0", "(E18.9)"),
    # The D descriptor is the same editing with a different exponent letter.
    ("1.2345D0", "(D12.4)"),
    ("1234.5D0", "(D15.6)"),
    ("0.012345D0", "(D20.8)"),
    # kP: k digits before the point, exponent reduced by k.
    ("1234.5D0", "(1PE15.5)"),
    ("1234.5D0", "(2PE15.5)"),
    ("1234.5D0", "(3PE15.5)"),
    ("1234.5D0", "(-1PE15.5)"),
    ("1234.5D0", "(-2PE15.5)"),
    ("0.012345D0", "(1PE15.5)"),
    ("0.012345D0", "(-1PE15.5)"),
    ("-6.02D23", "(1PE15.5)"),
    # kP with a rounding carry: the point position and exponent must both
    # follow the carry (gfortran 0.01000E+03, not 0.10000E+02).
    ("9.99995D0", "(1PE15.5)"),
    ("9.99995D0", "(-1PE15.5)"),
    ("1234.5D0", "(-1PE12.4)"),
    ("1234.5D0", "(1PE12.4)"),
    # Zero under kP: the decimal point moves on zero too — max(1, k) zeros
    # before it and d+1-max(1, k) after, exponent +00 throughout.
    ("0.0D0", "(2PE12.4)"),
    ("0.0D0", "(3PE15.6)"),
    ("0.0D0", "(-1PE12.4)"),
    ("-0.0D0", "(2PE12.4)"),
    # Field-width overflow: the compact form drops the leading zero only for
    # the "0.xxx" shapes; a kP >= 1 significand goes to asterisks.
    ("0.0D0", "(E9.4)"),
    ("0.0D0", "(E8.4)"),
    ("0.0D0", "(2PE9.4)"),
    ("12.345D0", "(E9.4)"),
    ("12.345D0", "(E10.4)"),
]

PROG = """\
PROGRAM GAPEFMT
  DOUBLE PRECISION X
  CHARACTER(LEN=40) S
""" + "".join(
    f"  X = {v}\n  WRITE(S,'{f}') X\n  PRINT '(A)', '<{i}|'//S//'|>'\n"
    for i, (v, f) in enumerate(CASES)
) + "END\n"


def _run(cmd, **kw):
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    kw.setdefault("timeout", 300)
    return subprocess.run(cmd, **kw)


def _both(src_text: str, tmp: Path, tag: str):
    f = tmp / f"{tag}.f90"
    f.write_text(src_text)
    ref_exe = tmp / f"ref_{tag}"
    r = _run(["gfortran", "-o", str(ref_exe), str(f)])
    assert r.returncode == 0, f"gfortran rejected the fixture:\n{r.stderr[:1500]}"
    out = tmp / f"out_{tag}"
    _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
          str(f), "-o", str(out)])
    cpp = list(out.glob("*.cpp"))
    assert cpp, f"no .cpp emitted for {tag}"
    exe = tmp / f"gen_{tag}"
    r = _run(["g++", "-std=c++17", "-O1", "-I", str(out),
              "-I", str(out / "runtime")] + [str(p) for p in cpp] +
             ["-o", str(exe), "-lpthread"])
    assert r.returncode == 0, f"generated C++ did not compile:\n{r.stderr[:1500]}"
    return (_run([str(ref_exe)], cwd=str(tmp)).stdout,
            _run([str(exe)], cwd=str(tmp)).stdout)


def test_e_descriptor_rounds_like_gfortran(tmp_path):
    """Every Ew.d / Dw.d / kPEw.d value must format exactly as gfortran."""
    ref, got = _both(PROG, tmp_path, "efmt")
    ref_lines = ref.splitlines()
    got_lines = got.splitlines()
    assert len(ref_lines) == len(got_lines) == len(CASES), (
        f"expected {len(CASES)} lines, gfortran {len(ref_lines)}, "
        f"generated {len(got_lines)}")
    bad = [f"  {CASES[i][0]:>20s} {CASES[i][1]:<10s} "
           f"gfortran {ref_lines[i].strip()!r} "
           f"generated {got_lines[i].strip()!r}"
           for i in range(len(CASES)) if ref_lines[i] != got_lines[i]]
    assert not bad, ("E/D edit descriptor differs from gfortran:\n"
                     + "\n".join(bad))
