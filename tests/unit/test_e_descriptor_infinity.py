"""An infinite value in an E/D/G field is a character string, not a number.

Round-26 follow-up, R26-10 (🔴).  ``fortran_e_format`` handled NaN and then
went straight to extracting a decimal significand, which for an infinity means
``%.*e`` on inf.  Measured, ``WRITE(S,'(E12.4)')`` on 1/0::

    X = 1.0D0/0.0D0   gfortran "    Infinity"   generated "   0.infE+01"
    X = -1.0D0/0.0D0  gfortran "   -Infinity"   generated "  -0.infE+01"

G's E branch inherits it, so ``(G12.4)`` is wrong the same way, and any
significand-carrying descriptor (D, kP) with it.

gfortran edits infinity exactly as it edits NaN: a right-justified character
string, the sign first, the scale factor ignored, and asterisks when the field
cannot hold it.  The text is ``'Infinity'`` when the field is at least 8 wide
and ``'Inf'`` otherwise, and below 3 the field is all asterisks::

    E12.4 -> "    Infinity"     E9.4 -> " Infinity"     E8.4 -> "Infinity"
    E7.4  -> "    Inf"          E4.4 -> " Inf"          E3.4 -> "Inf"
    E2.4  -> "**"               D12.4 -> "    Infinity"
    E12.4 on -inf -> "   -Infinity"   E4.4 -> "-Inf"    E3.4 -> "***"

NOT in this batch: the same shape in F editing and in list-directed output,
which is a different code path (F is a plain printf conversion, and adding an
isinf/isnan test there costs a branch on the hottest formatted-WRITE path) and
a different fix.  Recorded separately rather than folded in here.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

ROOT = Path(__file__).resolve().parents[2]

# (value expression, format) — one WRITE each so a mismatch names the case.
CASES = [
    ("O/ZR", "(E12.4)"),
    ("O/ZR", "(E9.4)"),
    ("O/ZR", "(E8.4)"),
    ("O/ZR", "(E7.4)"),
    ("O/ZR", "(E4.4)"),
    ("O/ZR", "(E3.4)"),
    ("O/ZR", "(E2.4)"),
    ("O/ZR", "(D12.4)"),
    ("O/ZR", "(G12.4)"),
    ("O/ZR", "(G9.4)"),
    ("O/ZR", "(G8.4)"),
    ("O/ZR", "(1PE12.4)"),
    ("-O/ZR", "(E12.4)"),
    ("-O/ZR", "(E8.4)"),
    ("-O/ZR", "(E4.4)"),
    ("-O/ZR", "(E3.4)"),
    ("-O/ZR", "(G12.4)"),
    # G on a NaN must route to the same character string, not to the F arm
    # (whose snprintf prints libc's "-nan") — the classification reads
    # (int)floor(log10(nan)), an out-of-range conversion.
    ("ZN", "(G12.4)"),
    ("ZN", "(G8.4)"),
    ("ZN", "(G4.4)"),
    ("ZN", "(G3.4)"),
    ("ZN", "(G2.4)"),
    ("-ZN", "(G12.4)"),
]

PROG = """\
PROGRAM GAPINF
  DOUBLE PRECISION :: O, ZR, ZN
  CHARACTER(LEN=40) S
  O = 1.0D0
  ZR = 0.0D0
  ZN = ZR/ZR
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


def test_infinity_is_edited_as_a_string(tmp_path):
    """Infinity in an E/D/G field must match gfortran's character string."""
    ref, got = _both(PROG, tmp_path, "inf")
    ref_lines = ref.splitlines()
    got_lines = got.splitlines()
    assert len(ref_lines) == len(got_lines) == len(CASES), (
        f"expected {len(CASES)} lines, gfortran {len(ref_lines)}, "
        f"generated {len(got_lines)}")
    bad = [f"  {CASES[i][0]:>8s} {CASES[i][1]:<10s} "
           f"gfortran {ref_lines[i].strip()!r} "
           f"generated {got_lines[i].strip()!r}"
           for i in range(len(CASES)) if ref_lines[i] != got_lines[i]]
    assert not bad, ("infinity in an E/D/G field differs from gfortran:\n"
                     + "\n".join(bad))
