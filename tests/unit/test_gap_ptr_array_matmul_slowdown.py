"""Minimal performance reproduction for pointer-array matmul slowdown.

Provenance:
- Corpus: benchmark/035-dftbplus/dftbplus/src/dftbp/dftb/hybridxc.F90
  (``addCamHamiltonianNeighbour_real``, L1821-2058).
- Failure: build_dftbplus/bisect_logs/155.log — switching ``hybridxc`` from
  native Fortran (154.log: PASS 434/434, 1270.0s total) to C++ timed out
  ``app/dftb+/hybrid/periodic/Benzene-gamma-neigh-spin-force`` at 300s
  (origin_release: 38.72s total, SCC 33.35s, Post-SCC 5.36s; curr: SCC 212.8s
  [6.4x], Post-SCC >87s [>16x]).

Mechanism (measured with ``perf record`` under ``OMP_NUM_THREADS=1``):
- ``addCamHamiltonianNeighbour_real`` passes rank-2 ``real(dp), pointer``
  dummies into internal subroutines (``copyOverlapBlock``, ``transposeBlock``,
  ``copyDensityBlock``, ``updateHamiltonianBlock``) and updates blocks via
  ``pHmn(:,:) = pHmn - gammaTot * matmul(matmul(pSma, pPab), pSbn)``.
- alforce emits ``void*``-taking lambdas with ``f2c::ptr_array_dummy_arg`` /
  ``ptr_array_dummy_scope`` and calls ``to_arr_ranked<2>()`` on every pointer
  argument to ``matmul``.
- In ``src/alforce/runtime/fortran_string.h`` (``ptr_array::to_arr_ranked``),
  every call constructs a zero-filled ``arr<T, 2>`` via
  ``_small_buffer::resize`` and copies elements one by one through
  ``flat_elem(i)``, which checks all 7 stride slots and asserts on every
  iteration instead of taking a contiguous uninitialized copy path.
- ``perf`` top symbols match between ``Benzene-gamma-neigh-spin-force`` and
  this minimal repro: ``ptr_array<double, 2>::to_arr_ranked<2>()`` (29.9% /
  39.1%), ``updatehamiltonianblock`` lambda (20.2% / 17.3%),
  ``_small_buffer<double, 16>::resize`` (8.6% / 6.0%), and
  ``store_desc_from_ptr_array`` (3.5% / 3.6%).

The ratio threshold (3.0x) is intentionally conservative — well below the
~20x slowdown measured on this micro-repro and the 6.4x SCC slowdown on the
full DFTB+ benchmark — without asserting the full-corpus 1.1x target.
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
program gap_ptr_array_matmul_slowdown
  implicit none
  integer, parameter :: dp = kind(1.0d0)
  integer, parameter :: mOrb = 4, nAtom = 4
  real(dp), target :: bufA(mOrb*mOrb), bufB(mOrb*mOrb), bufP(mOrb*mOrb)
  real(dp), pointer :: pA(:,:), pB(:,:), pP(:,:)
  real(dp), allocatable, target :: H(:,:)
  real(dp) :: gammaTot
  integer :: i, iter, niter
  integer :: descM(3), descN(3)
  integer :: iPair(0:nAtom, nAtom)
  real(dp) :: overSparse(nAtom*(nAtom+1)*mOrb*mOrb)
  real(dp) :: tmpDRho(nAtom*mOrb, nAtom*mOrb)

  do i = 1, size(overSparse)
    overSparse(i) = 0.01d0 * mod(i, 17)
  end do
  do i = 1, nAtom*mOrb
    tmpDRho(:, i) = 0.02d0 * mod(i, 13)
  end do
  iPair = 0
  allocate(H(nAtom*mOrb, nAtom*mOrb), source=0.0d0)
  gammaTot = 0.5d0
  descM = [1, 4, 4]
  descN = [5, 8, 4]
  niter = 2000000

  do iter = 1, niter
    call copyOverlapBlock(1, 0, 4, 4, bufA, pA)
    call transposeBlock(pA, bufB, pB)
    call copyDensityBlock(descM, descN, bufP, pP)
    call updateHamiltonianBlock(descM, descN, pA, pB, pP)
  end do
  print *, 'sumH =', sum(H)
contains
  pure subroutine copyOverlapBlock(iAt, iNeigh, nAt, nNg, localBlock, pLocalBlock)
    integer, intent(in) :: iAt, iNeigh, nAt, nNg
    real(dp), dimension(:), target, intent(inout) :: localBlock
    real(dp), dimension(:,:), pointer, intent(out) :: pLocalBlock
    integer :: ind
    ind = iPair(iNeigh, iAt) + 1
    localBlock(1:nNg*nAt) = overSparse(ind:ind+nNg*nAt-1)
    pLocalBlock(1:nNg, 1:nAt) => localBlock(1:nNg*nAt)
  end subroutine copyOverlapBlock

  pure subroutine copyDensityBlock(desc1, desc2, localBlock, pLocalBlock)
    integer, intent(in) :: desc1(3), desc2(3)
    real(dp), dimension(:), target, intent(inout) :: localBlock
    real(dp), dimension(:,:), pointer, intent(out) :: pLocalBlock
    pLocalBlock(1:desc1(3), 1:desc2(3)) => localBlock(1:desc1(3)*desc2(3))
    pLocalBlock(:,:) = tmpDRho(desc1(1):desc1(2), desc2(1):desc2(2))
  end subroutine copyDensityBlock

  pure subroutine transposeBlock(orig, localBlock, pLocalBlock)
    real(dp), intent(in) :: orig(:,:)
    real(dp), dimension(:), target, intent(out) :: localBlock
    real(dp), dimension(:,:), pointer, intent(out) :: pLocalBlock
    pLocalBlock(1:size(orig,2), 1:size(orig,1)) => localBlock(1:size(orig))
    pLocalBlock = transpose(orig)
  end subroutine transposeBlock

  subroutine updateHamiltonianBlock(dM, dN, pSma, pSbn, pPab)
    integer, intent(in) :: dM(3), dN(3)
    real(dp), dimension(:,:), pointer, intent(in) :: pSma, pSbn, pPab
    real(dp), dimension(:,:), pointer :: pHmn
    pHmn => H(dM(1):dM(2), dN(1):dN(2))
    pHmn(:,:) = pHmn - gammaTot * matmul(matmul(pSma, pPab), pSbn)
  end subroutine updateHamiltonianBlock
end program gap_ptr_array_matmul_slowdown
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


def test_ptr_array_matmul_internal_subroutine_not_excessively_slow(tmp_path: Path) -> None:
    """Internal-subroutine pointer-array matmul must not suffer a >3x C++/Fortran slowdown."""
    gfortran = shutil.which("gfortran")
    gxx = shutil.which("g++")
    assert gfortran is not None, "gfortran not found"
    assert gxx is not None, "g++ not found"

    stem = "gap_ptr_array_matmul_slowdown"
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

    fort_val = _extract_value(fort_out, "sumH")
    cpp_val = _extract_value(cpp_out, "sumH")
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
