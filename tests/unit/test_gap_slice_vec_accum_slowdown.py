"""Minimal performance reproduction for 3-vector slice accumulation slowdown.

Provenance:
- Corpus: benchmark/035-dftbplus/dftbplus/src/dftbp/dftb/hybridxc.F90
  (``addCamGradientsNeighbour_gamma``, L5514, L5571, L5630).
- Failure: build_dftbplus/bisect_logs/155.log — switching ``hybridxc`` from
  native Fortran to C++ timed out
  ``app/dftb+/hybrid/periodic/Benzene-gamma-neigh-spin-force`` at 300s
  (Post-SCC took >87s vs 5.36s in origin_release, >16x slower; on
  ``Acene-gamma-neigh-force-lc``, Post-SCC went from <0.01s to 0.18-0.19s,
  52.6% of total runtime).

Mechanism (measured with ``perf record`` under ``OMP_NUM_THREADS=1``):
- Inside the 6-deep loop of ``addCamGradientsNeighbour_gamma``, DFTB+ updates a
  3-component gradient vector via:
  ``tmpGradients(:, iAtK) = tmpGradients(:, iAtK) + dPmkGammaTotSam * dPab * SbnPrimeKequalsN(beta, kk, :)``
- alforce emits:
  ``grad(f2c::sec::all, k) = grad(f2c::sec::all, k) + c1 * c2 * sprime(b, a, f2c::sec::all);``
- Instead of evaluating the 3-element accumulation in place with scalar loads
  and stores, the generated C++ builds temporary ``slice_view`` / ``_ew_wrap``
  / ``arr<double, 1>`` objects and calls ``_small_buffer::resize`` /
  ``_arr_binop`` on every inner-loop iteration (~43x slower than gfortran on
  this minimal repro: 2.15s vs 0.05s at 5M outer iterations).

The ratio threshold (3.0x) is intentionally conservative — well below the
~43x slowdown measured on this micro-repro and the >16x Post-SCC slowdown on
the full DFTB+ benchmark — without asserting the full-corpus 1.1x target.
"""

from __future__ import annotations

import math
import re
import shutil
import subprocess
import time
from pathlib import Path

from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_file_entry

REPO_ROOT = Path(__file__).resolve().parents[2]
RUNTIME_INCLUDE = REPO_ROOT / "src" / "alforce"
ABAB_PAIRS = 3
MAX_CPP_TO_FORT_RATIO = 3.0
RUN_TIMEOUT_S = 60

FORTRAN_SRC = """\
program gap_slice_vec_accum_slowdown
  implicit none
  integer, parameter :: dp = kind(1.0d0)
  integer, parameter :: nAtom = 4, mOrb = 4
  real(dp), allocatable :: grad(:,:)
  real(dp) :: Sprime(mOrb, mOrb, 3)
  real(dp) :: c1, c2
  integer :: iter, a, b, k

  allocate(grad(3, nAtom), source=0.0d0)
  do k = 1, 3
    do b = 1, mOrb
      do a = 1, mOrb
        Sprime(a, b, k) = 0.001d0 * (a + 2*b + 3*k)
      end do
    end do
  end do
  c1 = 0.25d0
  c2 = 0.75d0
  do iter = 1, 5000000
    do a = 1, mOrb
      do b = 1, mOrb
        k = mod(iter + a + b, nAtom) + 1
        grad(:, k) = grad(:, k) + c1 * c2 * Sprime(b, a, :)
      end do
    end do
  end do
  print *, 'sumG =', sum(grad)
end program gap_slice_vec_accum_slowdown
"""


def _extract_value(stdout: str, label: str) -> float:
    match = re.search(rf"{re.escape(label)}\s*=\s*([+-]?\d+(?:\.\d+)?(?:[eEdD][+-]?\d+)?)", stdout)
    assert match is not None, f"missing {label!r} in output: {stdout!r}"
    return float(match.group(1).replace("D", "E").replace("d", "e"))


def _time_exec(exe: Path) -> tuple[float, str]:
    t0 = time.perf_counter()
    proc = subprocess.run(
        [str(exe)],
        capture_output=True,
        text=True,
        timeout=RUN_TIMEOUT_S,
        check=False,
    )
    elapsed = time.perf_counter() - t0
    assert proc.returncode == 0, f"{exe.name} exited {proc.returncode}: {proc.stderr}"
    return elapsed, proc.stdout


def test_slice_vector_accumulation_not_excessively_slow(tmp_path: Path) -> None:
    """3-vector slice accumulation must not suffer a >3x C++/Fortran slowdown."""
    gfortran = shutil.which("gfortran")
    gxx = shutil.which("g++")
    assert gfortran is not None, "gfortran not found"
    assert gxx is not None, "g++ not found"

    stem = "gap_slice_vec_accum_slowdown"
    fsrc = tmp_path / f"{stem}.f90"
    out_dir = tmp_path / "cpp_out"
    mod_dir = tmp_path / "mod"
    out_dir.mkdir()
    mod_dir.mkdir()
    fsrc.write_text(FORTRAN_SRC, encoding="utf-8")

    parsed = parse_file_entry({"id": stem, "path": str(fsrc), "flags": {}}, [str(tmp_path)], "gfortran")
    assert parsed["status"] == "ok", parsed.get("errors")
    ctx = PassContext.from_config({
        "int_width": 4,
        "real_width": 4,
        "name_suffix": "_",
        "fortran_compiler": "gfortran",
        "saveall": False,
    })
    res = create_full_pipeline().run(ctx, {"step": "parse", "files": [parsed]}, fail_fast=False)
    assert res.ok, res.diagnostics.errors()
    emitted = ctx._emitted[str(fsrc)]
    cpp_path = out_dir / f"{stem}.cpp"
    hdr_path = out_dir / f"{stem}.h"
    cpp_path.write_text(emitted["cpp"], encoding="utf-8")
    hdr_path.write_text(emitted["h"], encoding="utf-8")

    fort_exe = tmp_path / f"{stem}_fort"
    cpp_exe = tmp_path / f"{stem}_cpp"
    f_build = subprocess.run(
        [gfortran, "-O2", "-funroll-all-loops", "-falign-functions=64", f"-J{mod_dir}", str(fsrc), "-o", str(fort_exe)],
        capture_output=True,
        text=True,
        timeout=RUN_TIMEOUT_S,
        check=False,
    )
    assert f_build.returncode == 0, f"gfortran build failed: {f_build.stderr}"

    c_build = subprocess.run(
        [
            gxx,
            "-O2",
            "-funroll-all-loops",
            "-falign-functions=64",
            "-DF2C_NO_BLAS",
            "-std=c++17",
            "-fno-strict-aliasing",
            "-DF2C_COMPILER_GFORTRAN",
            "-DF2C_ABI_GFORTRAN",
            "-DF2C_FC_GFORTRAN",
            f"-I{RUNTIME_INCLUDE}",
            "-iquote",
            str(out_dir),
            str(cpp_path),
            "-o",
            str(cpp_exe),
            "-lm",
        ],
        capture_output=True,
        text=True,
        timeout=RUN_TIMEOUT_S,
        check=False,
    )
    assert c_build.returncode == 0, f"g++ build failed: {c_build.stderr}"

    fort_times: list[float] = []
    cpp_times: list[float] = []
    fort_out = ""
    cpp_out = ""
    for _ in range(ABAB_PAIRS):
        ft, fort_out = _time_exec(fort_exe)
        ct, cpp_out = _time_exec(cpp_exe)
        fort_times.append(ft)
        cpp_times.append(ct)
        ct2, cpp_out = _time_exec(cpp_exe)
        ft2, fort_out = _time_exec(fort_exe)
        cpp_times.append(ct2)
        fort_times.append(ft2)

    fort_val = _extract_value(fort_out, "sumG")
    cpp_val = _extract_value(cpp_out, "sumG")
    assert math.isclose(cpp_val, fort_val, rel_tol=1e-9, abs_tol=1e-9), (
        f"numerical mismatch: cpp={cpp_val} vs fort={fort_val}"
    )

    fort_min = min(fort_times)
    cpp_min = min(cpp_times)
    ratio = cpp_min / max(fort_min, 1e-9)
    assert ratio <= MAX_CPP_TO_FORT_RATIO, (
        f"C++/Fortran slowdown ratio {ratio:.2f}x exceeds {MAX_CPP_TO_FORT_RATIO:.1f}x "
        f"(fort_min={fort_min:.4f}s, cpp_min={cpp_min:.4f}s)"
    )
