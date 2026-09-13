"""List-directed REAL output: one digit too many, and -0.0 loses its sign.

R26-14 (🔴), pre-existing — the all_pass archive's write.h has it too.

Three independent shapes, all in the list-directed formatters.

**REAL*4 E-branch values carry one digit too many.**  The E branch prints
``snprintf("%.*e", SigDigits, val)`` — SigDigits digits AFTER the point, so
SigDigits+1 significant digits.  For REAL*8 (SigDigits = 16) gfortran agrees
and 17 significant digits is right; for REAL*4 (SigDigits = 9) gfortran wants
9 significant digits, i.e. 8 after the point::

    R = 1.0E-3    gfortran " r4 e1  1.00000005E-03"
                  generated " r4 e1  1.000000047E-03"

The F branch ALREADY has an explicit ``if constexpr (SigDigits > 9)`` split for
exactly this reason; the E branch never got it.

**Zero carries one digit too many for REAL*4.**  The zero branch prints
``"%.*f"`` with SigDigits fraction digits — right for REAL*8 (16), one too many
for REAL*4 (gfortran: 8)::

    R = 0.0       gfortran " r4 z   0.00000000"    generated "...0.000000000"

**Zero never consults the sign bit**, in either precision::

    R = -0.0      gfortran "-0.00000000"      generated " 0.000000000"
    D = -0.0D0    gfortran "-0.0000000000000000"  generated " 0.0000000000000000"

REAL*8's zero DIGIT COUNT is already correct; only its sign is wrong, so a fix
must not move that count.

Reachability: the E branch is taken when ``|v| < 0.1`` or ``|v| >= 10^7``.
Neither corpus trips any of these — which is why it survived — but all three
are ordinary list-directed output.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

ROOT = Path(__file__).resolve().parents[2]

# One PRINT each; values reached through variables so the constants are not
# folded differently from gfortran's own.
CASES = [
    ("r4 e1", "R = 1.0E-3"),
    ("r4 e2", "R = 1.0E-5"),
    ("r4 f1", "R = 123456.0"),
    ("r4 z", "R = 0.0"),
    ("r4 nz", "R = -0.0"),
    ("r8 e1", "D = 1.0D-3"),
    ("r8 z", "D = 0.0D0"),
    ("r8 nz", "D = -0.0D0"),
]

PROG = ("PROGRAM GAPLDPREC\n  REAL :: R\n  DOUBLE PRECISION :: D\n"
        + "\n".join(f"  {stmt}; PRINT *, '{tag}', {stmt.split('=')[0].strip()}"
                    for tag, stmt in CASES)
        + "\nEND\n")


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
    return (_run([str(ref_exe)], cwd=str(tmp)),
            _run([str(exe)], cwd=str(tmp)))


def test_list_directed_real_precision_and_signed_zero(tmp_path):
    """List-directed REAL must match gfortran's digits and keep -0.0's sign."""
    ref, got = _both(PROG, tmp_path, "ldprec")
    assert got.returncode == 0, f"generated program failed: {got.stderr[:400]}"
    ref_lines = ref.stdout.splitlines()
    got_lines = got.stdout.splitlines()
    assert len(ref_lines) == len(got_lines) == len(CASES), (
        f"expected {len(CASES)} lines, gfortran {len(ref_lines)}, "
        f"generated {len(got_lines)}")
    bad = [f"  {CASES[i][0]:<8s} {CASES[i][1]:<16s}\n"
           f"      gfortran  {ref_lines[i]!r}\n"
           f"      generated {got_lines[i]!r}"
           for i in range(len(CASES)) if ref_lines[i] != got_lines[i]]
    assert not bad, ("list-directed REAL differs from gfortran:\n"
                     + "\n".join(bad))
