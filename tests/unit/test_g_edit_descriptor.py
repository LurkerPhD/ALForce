"""The G edit descriptor must classify by significant digits, like gfortran.

Round-26 audit, R26-2 (🔴).  ``fortran_g_format`` chose between F and E
editing by MAGNITUDE (``10^-d <= |v| < 10^d``) and then formatted F-style
with ``decimals - 1`` fraction digits.  F2018 13.10.5 classifies by the
exponent of the value ROUNDED TO d SIGNIFICANT DIGITS:

    let e be that exponent; if 0 <= e < d use F with (d - 1 - e) fraction
    digits right-justified in w-4 followed by 4 blanks; otherwise use E
    with d fraction digits.

Measured, ``X = 12.345``::

    WRITE(S,'(G12.4)') X
    gfortran  : "   12.35    "     (e=1 -> 4-1-1 = 2 fraction digits)
    generated : "  12.345    "     (magnitude branch, decimals-1 = 3)

and the classification itself is wrong for small values: 0.012345 takes
the F branch where gfortran takes E (``0.1235E-01``).

The project's own fixture ``gap_internal_write_array_idx_expr`` uses
``G8.1`` with values whose E-form happens to be what both sides emit, so
it passes by accident and cannot catch this.  No other test uses G.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

ROOT = Path(__file__).resolve().parents[2]

# One WRITE per value, so a mismatch names the offending case.
#
# These all take G's F branch (0 <= e <= d), which is what R26-2 is about:
# the old magnitude rule printed d-1 = 3 fraction digits regardless of e
# ("12.345") where gfortran prints d-e digits ("12.35").
#
# Deliberately NOT here: values that take the E branch (e > d, e.g.
# 0.012345).  G's E branch delegates to fortran_e_format, which has its own
# PRE-EXISTING significand-rounding error — plain `WRITE(S,'(E12.4)')` on
# 0.012345 already gives 0.1234E-01 where gfortran gives 0.1235E-01, with no
# G involved.  That is a separate defect (recorded as R26-9) and would
# conflate two fixes in one test.
CASES = ["1.2345", "12.345", "123.456", "1234.567", "-12.345", "1.0", "0.0"]

PROG = """\
      PROGRAM GAPGFMT
      DOUBLE PRECISION X
      CHARACTER(LEN=20) S
      X = {v}D0
      WRITE(S,'(G12.4)') X
      PRINT '(">",A,"<")', S
      END
"""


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


def test_g_descriptor_matches_gfortran(tmp_path):
    """Every Gw.d value must format exactly as gfortran formats it."""
    bad = []
    for i, v in enumerate(CASES):
        ref, got = _both(PROG.format(v=v), tmp_path, f"g{i}")
        if ref != got:
            bad.append(f"  G12.4 on {v}: gfortran {ref.strip()!r} "
                       f"generated {got.strip()!r}")
    assert not bad, "G edit descriptor differs from gfortran:\n" + "\n".join(bad)
