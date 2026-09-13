"""List-directed output of a non-finite REAL must not abort the program.

Round-26 follow-up, R26-12 (🔴).  The three list-directed real formatters
handled NaN and then fell through to the exponent handling, which does::

    std::snprintf(fmt_buf, sizeof(fmt_buf), "%.*e", SigDigits, val);
    std::string e_str(fmt_buf);          // an infinity gives "inf"
    auto epos = e_str.find('e');         //  -> std::string::npos
    int e_val = std::stoi(e_str.substr(epos + 1));

`"%.*e"` on an infinity produces no exponent at all, so `substr(npos + 1)`
(which is `substr(0)`) is `"inf"` and `std::stoi` throws
`std::invalid_argument` out of the WRITE — an uncaught exception, so the
program ABORTS:

    PRINT *, 'r8  inf', 1.0D0/0.0D0
    terminate called after throwing an instance of 'std::invalid_argument'
      what():  stoi
    (SIGABRT)

This is not a formatter divergence, it is a crash, and it sits on the ordinary
list-directed path.  The formatters now answer non-finite values with the same
right-justified character string every numeric edit descriptor uses
(`fortran_nonfinite_text`), which is what gfortran prints::

    PRINT *, 1.0D0/0.0D0   gfortran "Infinity"   generated "inf" + abort
    PRINT *, -1.0D0/0.0D0  gfortran "-Infinity"  generated abort
    PRINT *, 1.0D0/0.0D0*0 gfortran "NaN"        (already right)

NOT in this batch: `+Infinity` for an infinite DOUBLE PRECISION still answers
`inf`.  That is a SECOND, independent defect in the same area and predates the
crash fix — `print_list_value`'s f2c_r8 arm has `if (std::isinf(dval) &&
dval > 0)` with a comment about `HUGE(long double)` that has been dead since
f2c_r8 became an alias for `double` (`common.h:66`), so a positive infinity is
formatted as a long double and printed lowercase `"inf"` while the negative
one falls through to the correct `fortran_list_real`.  Recorded as R26-13 with
its own red test rather than folded in here, so the two fixes stay separable.

The fixture reaches `-inf` through a VARIABLE because the emitter rewrites
`-(x/0.0)` to `f2c::write(6), "r8 -inf", -(d)` only for a variable; with an
inline operand it emits a different shape that the emitter, not the runtime,
owns.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

ROOT = Path(__file__).resolve().parents[2]

PROG = """\
PROGRAM GAPLDINF
  REAL :: R, O
  DOUBLE PRECISION :: D, OD
  O = 1.0
  OD = 1.0D0
  R = O/0.0
  D = OD/0.0D0
  PRINT *, 'r4 inf', R
  PRINT *, 'r4 -inf', -R
  PRINT *, 'r8 inf', D
  PRINT *, 'r8 -inf', -D
  R = R*0.0
  D = D*0.0D0
  PRINT *, 'r4 nan', R
  PRINT *, 'r8 nan', D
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
    return (_run([str(ref_exe)], cwd=str(tmp)),
            _run([str(exe)], cwd=str(tmp)))


def test_list_directed_non_finite_does_not_abort(tmp_path):
    """A non-finite value in list-directed output is a string, not a crash."""
    ref, got = _both(PROG, tmp_path, "ldinf")
    assert got.returncode == 0, (
        "list-directed WRITE of a non-finite REAL aborted the program\n"
        f"  exit code : {got.returncode} (SIGABRT is -6)\n"
        f"  stderr    : {got.stderr.strip()[:500]}")
    assert got.stdout == ref.stdout, (
        "list-directed non-finite output differs from gfortran\n"
        f"  gfortran  :\n{ref.stdout}"
        f"  generated :\n{got.stdout}")
