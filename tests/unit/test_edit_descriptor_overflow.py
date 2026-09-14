"""A field that cannot hold the edited value is asterisk-filled.

R27-5 root cause (c), first half.  gfortran's overflow rule, measured:

    natural form fits in w          -> right-justify it
    does not fit, and the significand is "0.ddd" (k <= 0)
                                    -> try the COMPACT form (drop the
                                       leading zero): ".0000E+00"
    does not fit, and there is no such leading zero
                                    -> the whole field becomes '*'

The generated code took the compact form whenever it looked like it might
fit, using two criteria that are both too weak:

* the ZERO branch tested ``before == 1``, and ``before = max(1, k)`` is 1
  for every ``k <= 1`` — so ``1PE`` (k=1) was allowed to compact, and
  ``ES``/``EN`` inherit that path (they are fed scale 1);
* the NONZERO branch tested ``mant_str[dot_pos - 1] == '0'``, which is also
  true for ``"10.000"`` (k=2) — there the '0' is a significant digit, not a
  leading zero.

Measured mismatches this produces::

    ES9.4   on 0.0   gfortran "*********"   generated ".0000E+00"
    ES15.10 on 0.0   gfortran "***************"
                                            generated ".0000000000E+00"
    1PE9.4  on 0.0   gfortran "*********"   generated ".0000E+00"
    2PE9.4  on 1.0   gfortran "*********"   generated "1.0000E-01"

The compact form is legal only when the significand really is ``0.ddd``,
i.e. when the scale factor is not positive.  Every case below is one the
differential matrix flags; the fixture asserts them against gfortran
directly so it does not depend on the matrix's XFAIL bookkeeping.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

ROOT = Path(__file__).resolve().parents[2]

# (value literal, format) — one WRITE each so a mismatch names the case.
CASES = [
    # k <= 0: the compact form IS legal and gfortran uses it.
    ("0.0D0", "(E9.4)"),
    ("0.0D0", "(D9.4)"),
    ("1.0D0", "(E9.4)"),
    ("1.0D0", "(D9.4)"),
    # k >= 1: no leading zero to drop — overflow goes straight to asterisks.
    ("0.0D0", "(1PE9.4)"),
    ("0.0D0", "(1PE15.10)"),
    ("0.0D0", "(2PE9.4)"),
    ("1.0D0", "(1PE8.4)"),
    ("1.0D0", "(2PE9.4)"),
    ("12.345D0", "(2PE9.4)"),
    ("9.99995D0", "(2PE9.4)"),
    ("100.0D0", "(2PE9.4)"),
    ("1.0D308", "(2PE9.4)"),
    ("1.0D308", "(2PE15.10)"),
    # ES/EN: significand is d.ddd, so also no leading zero.
    ("0.0D0", "(ES9.4)"),
    ("0.0D0", "(ES15.10)"),
    ("-0.0D0", "(ES8.2)"),
    ("-0.0D0", "(ES10.4)"),
    ("1.0D0", "(ES9.4)"),
    # Negative k: compact IS legal, and the natural form must still be
    # preferred when it fits.
    ("0.0D0", "(-1PE12.4)"),
    ("1.0D0", "(-1PE12.4)"),
    # A rounded CARRY into a new decade must NOT be compacted.  The
    # significand becomes "10.00" here, whose '0' before the point is a
    # SIGNIFICANT digit: dropping it yields "1.00" — a different number,
    # not a narrower spelling of the same one.  gfortran asterisk-fills.
    ("9.99995D0", "(G8.4)"),
    ("9.99995D0", "(G12.4)"),
    ("99.9995D0", "(G8.4)"),
    ("100.0D0", "(G8.4)"),
    ("100.0D0", "(G10.6)"),
    ("100.0D0", "(F9.6)"),
]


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


def test_edit_descriptor_overflow_matches_gfortran(tmp_path):
    """Every case must be exactly gfortran's field, asterisks included."""
    prog = ("PROGRAM GAPOVF\n  CHARACTER(LEN=40) S\n" + "".join(
        f"  WRITE(S,'{f}') {v}\n  PRINT '(A)', '<{i}|'//S//'|>'\n"
        for i, (v, f) in enumerate(CASES)) + "END\n")
    ref, got = _both(prog, tmp_path, "ovf")
    ref_lines, got_lines = ref.splitlines(), got.splitlines()
    assert len(ref_lines) == len(got_lines) == len(CASES), (
        f"expected {len(CASES)} lines, gfortran {len(ref_lines)}, "
        f"generated {len(got_lines)}")
    bad = [f"  {CASES[i][0]:>10s} {CASES[i][1]:<12s} "
           f"gfortran {ref_lines[i].strip()!r} "
           f"generated {got_lines[i].strip()!r}"
           for i in range(len(CASES)) if ref_lines[i] != got_lines[i]]
    assert not bad, ("edit-descriptor overflow differs from gfortran:\n"
                     + "\n".join(bad))
