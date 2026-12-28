"""Correctness and codegen-structure guard for 3-vector slice accumulation.

Provenance:
- Corpus: benchmark/035-dftbplus/dftbplus/src/dftbp/dftb/hybridxc.F90
  (``addCamGradientsNeighbour_gamma``, L5514, L5571, L5630).
- Companion runtime performance benchmark: ``tests/perf/perf_slice_vec_accum.f``
  (run via ``python3 scripts_v2/test_perf.py perf_slice_vec_accum``).

This unit test verifies numerical parity against gfortran and checks that
generated C++ keeps the 1D slice accumulation on the in-place/lazy path
rather than materializing eager temporary arrays.
"""

from __future__ import annotations

import math
import re
import shutil
import subprocess
from pathlib import Path

from alforce.passes.infrastructure import PassContext
from alforce.passes.pipeline_def import create_full_pipeline
from tests.unit._helpers import parse_file_entry

REPO_ROOT = Path(__file__).resolve().parents[2]
RUNTIME_INCLUDE = REPO_ROOT / "src" / "alforce"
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
  do iter = 1, 1000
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


def _run_exe(exe: Path) -> str:
    proc = subprocess.run(
        [str(exe)],
        capture_output=True,
        text=True,
        timeout=RUN_TIMEOUT_S,
        check=False,
    )
    assert proc.returncode == 0, f"{exe.name} exited {proc.returncode}: {proc.stderr}"
    return proc.stdout


def test_slice_vector_accumulation_correctness_and_no_eager_binop(tmp_path: Path) -> None:
    """3-vector slice accumulation preserves numerical parity without eager _arr_binop."""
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
    assert res.ok, list(res.diagnostics.errors())
    emitted = ctx._emitted[str(fsrc)]
    cpp_src = emitted["cpp"]
    assert "_arr_binop" not in cpp_src

    cpp_path = out_dir / f"{stem}.cpp"
    hdr_path = out_dir / f"{stem}.h"
    cpp_path.write_text(cpp_src, encoding="utf-8")
    hdr_path.write_text(emitted["h"], encoding="utf-8")

    fort_exe = tmp_path / f"{stem}_fort"
    cpp_exe = tmp_path / f"{stem}_cpp"
    f_build = subprocess.run(
        [gfortran, "-O2", f"-J{mod_dir}", str(fsrc), "-o", str(fort_exe)],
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

    fort_val = _extract_value(_run_exe(fort_exe), "sumG")
    cpp_val = _extract_value(_run_exe(cpp_exe), "sumG")
    assert math.isclose(cpp_val, fort_val, rel_tol=1e-9, abs_tol=1e-9), (
        f"numerical mismatch: cpp={cpp_val} vs fort={fort_val}"
    )
