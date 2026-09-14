"""F editing also edits a non-finite value as a character string.

Round-26 follow-up, R26-11 (🔴).  Same shape as R26-10, different code path:
``Gw.d`` and ``Ew.d`` go through ``fortran_marker_to_string``, but a plain
``Fw.d`` is a printf conversion built in ``_write_fortran_real``, so R26-10's
fix did not reach it.  Measured::

    WRITE(S,'(F12.4)') 1.0D0/0.0D0   gfortran "    Infinity"   gen "         inf"
    WRITE(S,'(F12.4)') -1.0D0/0.0D0  gfortran "   -Infinity"   gen "        -inf"
    WRITE(S,'(F12.4)') 1.0D0/0.0D0*0 gfortran "         NaN"   gen "        -nan"

The NaN case is not cosmetic — glibc prints ``-nan`` for a NaN whose sign bit
is set, and gfortran prints ``NaN`` for both, so the generated output carries a
minus sign gfortran never emits.  (The F test uses a NaN reached through a
runtime computation, not a folded literal, so the value is genuinely a
NaN-with-sign-bit and the divergence is the formatter's, not constant
folding's.)

gfortran's rule is the one R26-10 already implements for E/D/G:
right-justified character string, sign first, ``'Infinity'`` if the field holds
it, else ``'Inf'`` if the field holds that, else asterisks.  For F the width in
play is the field width ``w`` itself::

    F12.4 inf -> "    Infinity"    F8.4 -> "Infinity"    F7.4 -> "    Inf"
    F4.4  inf -> " Inf"            F3.4 -> "Inf"         F2.4 -> "**"
    F4.4 -inf -> "-Inf"            F3.4 -> "***"
    F12.4 nan -> "         NaN"    F4.4 -> " NaN"        F3.4 -> "NaN"

Unlike E (which clamps at d >= 1), F's width is free, so the width the value
is written with is the one checked.

ES and EN editing already agree with gfortran on non-finite values (they route
through the marker path), and Z editing is unaffected; they are pinned here so
a later change cannot silently move them.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

ROOT = Path(__file__).resolve().parents[2]

# One WRITE each so a mismatch names the case.  Values are computed at run
# time (never folded), so both sides format a genuine inf/nan.
CASES = [
    ("Z", "(F12.4)"),
    ("Z", "(F10.4)"),
    ("Z", "(F8.4)"),
    ("Z", "(F7.4)"),
    ("Z", "(F4.4)"),
    ("Z", "(F3.4)"),
    ("Z", "(F2.4)"),
    ("W", "(F12.4)"),
    ("W", "(F4.4)"),
    ("W", "(F3.4)"),
    ("N", "(F12.4)"),
    ("N", "(F4.4)"),
    ("N", "(F3.4)"),
    ("N", "(F2.4)"),
    # Already correct through the marker path — pinned against regression.
    ("Z", "(ES12.4)"),
    ("Z", "(EN12.4)"),
    ("N", "(ES12.4)"),
    ("N", "(EN12.4)"),
]

PROG = """\
PROGRAM GAPFINF
  DOUBLE PRECISION :: O, ZR, Z, W, N
  CHARACTER(LEN=40) S
  O = 1.0D0
  ZR = 0.0D0
  Z = O/ZR
  W = -Z
  N = Z*ZR
""" + "".join(
    f"  WRITE(S,'{f}') {v}\n  PRINT '(A)', '<{i}|'//S//'|>'\n"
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


def test_f_descriptor_edits_non_finite_as_a_string(tmp_path):
    """A non-finite value in an F field must match gfortran."""
    ref, got = _both(PROG, tmp_path, "finf")
    ref_lines = ref.splitlines()
    got_lines = got.splitlines()
    assert len(ref_lines) == len(got_lines) == len(CASES), (
        f"expected {len(CASES)} lines, gfortran {len(ref_lines)}, "
        f"generated {len(got_lines)}")
    bad = [f"  {CASES[i][0]:>2s} {CASES[i][1]:<10s} "
           f"gfortran {ref_lines[i].strip()!r} "
           f"generated {got_lines[i].strip()!r}"
           for i in range(len(CASES)) if ref_lines[i] != got_lines[i]]
    assert not bad, ("non-finite in an F field differs from gfortran:\n"
                     + "\n".join(bad))
