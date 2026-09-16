"""A PARAMETER built from the numeric MODEL inquiry intrinsics must survive.

Source: the Reference BLAS norm/rotation family — ``snrm2``, ``dnrm2``,
``scnrm2``, ``dznrm2``, ``srotg``, ``drotg`` … and LAPACK's own
``la_constants`` module.  Every one of them opens with Blue's scaling
constants::

    integer, parameter :: wp = kind(1.d0)
    real(wp), parameter :: tsml = real(radix(0._wp), wp)**ceiling( &
        (minexponent(0._wp) - 1) * 0.5_wp)
    real(wp), parameter :: sbig = real(radix(0._wp), wp)**( - ceiling( &
        (maxexponent(0._wp) + digits(0._wp) - 1) * 0.5_wp))

and the converted C++ declared none of them::

    build_lapack/curr/src_overlay/BLAS/SRC/snrm2.cpp:51: error:
      'tbig' was not declared in this scope; did you mean 'abig'?

The intrinsic TABLE already knew these names (``RADIX`` →
``f2c::model_radix`` and friends, ``src/intrinsics.py``), and the runtime
already had the helpers — the piece that was missing was the FOLD.  A
constant expression's arithmetic is evaluated at compile time, so
``minexponent(0._wp) - 1`` is a plain integer -1022, not a runtime
subtraction; the fold only understood operands that rendered as numeric
literals, so the moment an operand rendered as a helper CALL
(``f2c::model_minexponent(0.)``) every operator above it returned None, the
initializer rendered empty, and ``param_collect_pass`` drops an entry with
no initializer — taking the declaration with it.

The failure is at COMPILE time, so a text assertion would only pin the
symptom; this case converts the fixture with the real pipeline, compiles
the generated C++ with g++, and compares the RESULT against gfortran.  The
comparison is exact rather than approximate because these are scaling
constants: a wrong value silently rescales every norm the routine computes
(it makes ``x/0`` or ``x*inf`` at exactly the magnitudes the routine exists
to handle), which is the failure mode the differential run catches and a
"does it compile" check does not.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

# The comment naming the constant keeps the shape faithful to the corpus:
# all four exponent forms (integer and negated, ceiling and floor) and both
# widths, because the fold has to reach a value at whichever width the
# declaration asked for.
PROG = """\
program p
  implicit none
  integer, parameter :: sp = kind(1.e0)
  integer, parameter :: dp = kind(1.d0)
  real(sp), parameter :: stsml = real(radix(0._sp), sp)**ceiling( &
      (minexponent(0._sp) - 1) * 0.5_sp)
  real(sp), parameter :: stbig = real(radix(0._sp), sp)**floor( &
      (maxexponent(0._sp) - digits(0._sp) + 1) * 0.5_sp)
  real(sp), parameter :: sssml = real(radix(0._sp), sp)**( - floor( &
      (minexponent(0._sp) - digits(0._sp)) * 0.5_sp))
  real(sp), parameter :: ssbig = real(radix(0._sp), sp)**( - ceiling( &
      (maxexponent(0._sp) + digits(0._sp) - 1) * 0.5_sp))
  real(dp), parameter :: dtsml = real(radix(0._dp), dp)**ceiling( &
      (minexponent(0._dp) - 1) * 0.5_dp)
  real(dp), parameter :: dtbig = real(radix(0._dp), dp)**floor( &
      (maxexponent(0._dp) - digits(0._dp) + 1) * 0.5_dp)
  real(dp), parameter :: dssml = real(radix(0._dp), dp)**( - floor( &
      (minexponent(0._dp) - digits(0._dp)) * 0.5_dp))
  real(dp), parameter :: dsbig = real(radix(0._dp), dp)**( - ceiling( &
      (maxexponent(0._dp) + digits(0._dp) - 1) * 0.5_dp))
  print '(A,ES24.17)', 'stsml ', stsml
  print '(A,ES24.17)', 'stbig ', stbig
  print '(A,ES24.17)', 'sssml ', sssml
  print '(A,ES24.17)', 'ssbig ', ssbig
  print '(A,ES24.17)', 'dtsml ', dtsml
  print '(A,ES24.17)', 'dtbig ', dtbig
  print '(A,ES24.17)', 'dssml ', dssml
  print '(A,ES24.17)', 'dsbig ', dsbig
end program
"""


def _run(cmd, **kw):
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    kw.setdefault("timeout", 300)
    return subprocess.run(cmd, **kw)


@pytest.mark.skipif(
    shutil.which("gfortran") is None or shutil.which("g++") is None,
    reason="gfortran and g++ are both required to pin the reference side")
def test_model_inquiry_parameter_compiles_and_agrees_with_gfortran(tmp_path):
    """Blue's scaling constants must fold to what gfortran folds them to."""
    f = tmp_path / "modelparam.f90"
    f.write_text(PROG)

    ref_exe = tmp_path / "ref_modelparam"
    r = _run(["gfortran", "-o", str(ref_exe), str(f)])
    assert r.returncode == 0, (
        f"gfortran rejected the fixture:\n{r.stderr[:1500]}")

    out = tmp_path / "out_modelparam"
    _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
          str(f), "-o", str(out)])
    cpp = list(out.glob("*.cpp"))
    assert cpp, "no .cpp emitted for the MODEL-inquiry fixture"

    exe = tmp_path / "gen_modelparam"
    r = _run(["g++", "-std=c++17", "-O1", "-I", str(out),
              "-I", str(out / "runtime")] + [str(p) for p in cpp] +
             ["-o", str(exe), "-lpthread"])
    assert r.returncode == 0, (
        "the generated C++ for a MODEL-inquiry PARAMETER did not compile — "
        "the constant's initializer folded to nothing, so the declaration "
        "was dropped and its references have no declaration:\n"
        + r.stderr[:2000])

    ref = _run([str(ref_exe)], cwd=str(tmp_path))
    got = _run([str(exe)], cwd=str(tmp_path))
    assert got.returncode == 0, (
        f"the generated program crashed:\n{got.stderr[:800]}")
    assert got.stdout == ref.stdout, (
        "the MODEL-inquiry scaling constants differ from gfortran's — a "
        "wrong value here silently rescales every norm the routine computes\n"
        f"  gfortran  : {ref.stdout.strip()!r}\n"
        f"  generated : {got.stdout.strip()!r}")


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
