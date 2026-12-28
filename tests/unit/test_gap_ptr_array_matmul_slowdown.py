"""Correctness and codegen-structure guard for pointer-array matmul in internal subroutines.

Provenance:
- Corpus: benchmark/035-dftbplus/dftbplus/src/dftbp/dftb/hybridxc.F90
  (``addCamHamiltonianNeighbour_real``, L1821-2058).
- Companion runtime performance benchmark: ``tests/perf/perf_ptr_array_matmul.f``
  (run via ``python3 scripts_v2/test_perf.py perf_ptr_array_matmul``).

This unit test verifies numerical parity against gfortran and asserts the
emitted C++ passes ranked ``f2c::ptr_array<f2c_r8, 2>&`` operands directly
to ``f2c::matmul`` via ``f2c::matmul_operand<2>`` (avoiding per-call
``to_arr_ranked`` materialization in the generated call site).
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
program gap_ptr_array_matmul_slowdown
  implicit none
  integer, parameter :: dp = kind(1.0d0)
  integer, parameter :: mOrb = 4, nAtom = 4
  real(dp), target :: bufA(mOrb*mOrb), bufB(mOrb*mOrb), bufP(mOrb*mOrb)
  real(dp), pointer :: pA(:,:), pB(:,:), pP(:,:)
  real(dp), allocatable, target :: H(:,:)
  real(dp) :: gammaTot
  integer :: i, iter, niter, iAt, iNg, m0, n0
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
  do iAt = 1, nAtom
    do iNg = 0, nAtom
      iPair(iNg, iAt) = ((iAt - 1) * (nAtom + 1) + iNg) * mOrb * mOrb
    end do
  end do
  allocate(H(nAtom*mOrb, nAtom*mOrb), source=0.0d0)
  gammaTot = 0.5d0
  niter = 500

  do iter = 1, niter
    iAt = mod(iter, nAtom) + 1
    iNg = mod(iter / nAtom, nAtom + 1)
    m0 = mod(iter, nAtom) * mOrb + 1
    n0 = mod(iter + 1, nAtom) * mOrb + 1
    descM = [m0, m0 + mOrb - 1, mOrb]
    descN = [n0, n0 + mOrb - 1, mOrb]
    call copyOverlapBlock(iAt, iNg, mOrb, mOrb, bufA, pA)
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
    real(dp), dimension(:), target, intent(out) :: localBlock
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


def test_ptr_array_matmul_internal_subroutine_correctness_and_fast_lowering(tmp_path: Path) -> None:
    """Pointer-array matmul in internal subroutines preserves parity and ranked fast path."""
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
    assert res.ok, list(res.diagnostics.errors())
    emitted = ctx._emitted[str(fsrc)]
    cpp_src = emitted["cpp"]

    # Codegen-structure guard: internal subroutines must take ranked ptr_array<f2c_r8, 2>&
    # directly (no void* descriptor repacking or explicit to_arr_ranked call in generated C++).
    assert "f2c::ptr_array<f2c_r8, 2>&" in cpp_src
    assert "to_arr_ranked" not in cpp_src
    assert "store_desc_from_ptr_array" not in cpp_src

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

    fort_val = _extract_value(_run_exe(fort_exe), "sumH")
    cpp_val = _extract_value(_run_exe(cpp_exe), "sumH")
    assert math.isclose(cpp_val, fort_val, rel_tol=1e-9, abs_tol=1e-9), (
        f"numerical mismatch: cpp={cpp_val} vs fort={fort_val}"
    )
