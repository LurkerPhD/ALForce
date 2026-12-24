"""OpenMP array reduction over a zero-sized allocatable array crashes (SIGSEGV).

Provenance:
  - benchmark/035-dftbplus/dftbplus/src/dftbp/reks/reksgrad.F90
    (``getSccPcTerms_`` line 4569: ``!$OMP PARALLEL DO ... REDUCTION(+:deriv1,deriv2)``,
    where ``deriv2`` is allocated in ``RTshift`` line 2262 as
    ``allocate(deriv2(3, nAtom, nstHalf))`` with ``nstHalf = nstates * (nstates - 1) / 2``;
    for ``nstates = 1``, ``nstHalf = 0`` so ``deriv2`` has shape ``(3, 14, 0)`` and
    total size 0.  The same pattern appears in ``getLr1stTerms_`` line 4941,
    ``getLr2ndTerms_`` line 5237, and ``getPc2ndTerms_`` line 5429.)
  - build_dftbplus/bisect_logs/143.log (CRASHED: SIGSEGV in
    ``app/dftb+/reks/C6H8_extchrg_periodic_nosave``, exit code 139;
    gdb backtrace at ``reksgrad.cpp:3225`` inside
    ``__dftbp_reks_reksgrad_MOD_getsccpcterms_._omp_fn.0`` with
    ``_f2c_omp_deriv1_1_len = 42``, ``_f2c_omp_deriv2_2_len = 0``,
    ``_f2c_omp_deriv2_2_p = nullptr``, faulting on
    ``movq $0x0, 0x10(%r8,%r11,8)`` at ``si_addr = 0x7ffffffff000``).

Observed failure:
  ``src/alforce/lowering/bound_omp.py`` packs every array reduction variable
  with ``f2c::omp_array_reduction_pack`` into a contiguous ``std::vector`` and
  emits ``reduction(+:_p[0:_len])`` unconditionally.  When the array is
  allocated with zero elements (``size == 0``), GCC 15.2's OpenMP lowering for
  ``reduction(+:p[0:len])`` underflows the zero-length bound and writes zeros
  past the top of the stack (SIGSEGV even with ``OMP_NUM_THREADS=1`` and even
  when ``p`` is non-null).  Both gfortran and ifort run the Fortran program
  cleanly with exit code 0.

The test converts a minimal subroutine with an allocatable array reduction,
compiles the emitted C++ with ``g++ -std=c++17 -O2 -fopenmp``, links a driver,
and calls it with both a non-empty shape (``n=2``, checking the reduced sum)
and a zero-sized shape (``n=0``, reproducing the SIGSEGV today).
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline

REPO_ROOT = Path(__file__).resolve().parents[2]

_SOURCE = """\
subroutine gap_omp_zero_length_array_reduction(n, acc)
  implicit none
  integer, intent(in) :: n
  integer, intent(out) :: acc
  real(8), allocatable :: d(:, :, :)
  integer :: k
  allocate(d(3, 2, n))
  d = 0.0d0
  acc = 0
  !$omp parallel do default(shared) reduction(+:acc, d)
  do k = 1, 5
    acc = acc + k
    if (n > 0) then
      d(1, 1, 1) = d(1, 1, 1) + real(k, 8)
    end if
  end do
  !$omp end parallel do
  if (n > 0) then
    if (abs(d(1, 1, 1) - 15.0d0) > 1.0d-12 .or. abs(d(3, 2, n)) > 1.0d-12) then
      acc = -1
    end if
  end if
  deallocate(d)
end subroutine gap_omp_zero_length_array_reduction
"""

_DRIVER = """\
#include <cstdint>
#include <cstdio>

#include "gap_omp_zero_length_array_reduction.h"

int main() {
    std::int32_t n2 = 2;
    std::int32_t acc2 = -99;
    F2C_ABI_PROC(gap_omp_zero_length_array_reduction)(&n2, &acc2);
    std::printf("n2_acc=%d\\n", static_cast<int>(acc2));
    std::fflush(stdout);

    std::int32_t n0 = 0;
    std::int32_t acc0 = -99;
    F2C_ABI_PROC(gap_omp_zero_length_array_reduction)(&n0, &acc0);
    std::printf("n0_acc=%d\\n", static_cast<int>(acc0));
    std::fflush(stdout);

    return (acc2 == 15 && acc0 == 15) ? 0 : 1;
}
"""


def test_omp_zero_length_array_reduction_runs_cleanly(tmp_path: Path) -> None:
    source = tmp_path / "gap_omp_zero_length_array_reduction.f90"
    source.write_text(_SOURCE)

    fortran_check = subprocess.run(
        [
            "gfortran", "-fopenmp", "-J", str(tmp_path), "-c", str(source),
            "-o", str(tmp_path / "gap_omp_zero_length_array_reduction_ref.o"),
        ],
        capture_output=True, text=True,
    )
    assert fortran_check.returncode == 0, fortran_check.stderr

    ctx, result, _ = _run_bound_pipeline(source)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    emitted = ctx._emitted[str(source)]
    (tmp_path / "gap_omp_zero_length_array_reduction.h").write_text(emitted["h"])
    cpp = tmp_path / "gap_omp_zero_length_array_reduction.cpp"
    cpp.write_text(emitted["cpp"])
    assert "#pragma omp parallel" in emitted["cpp"]

    driver = tmp_path / "driver.cpp"
    driver.write_text(_DRIVER)
    binary = tmp_path / "gap_omp_zero_length_array_reduction_bin"
    compile_check = subprocess.run(
        [
            "g++", "-std=c++17", "-O2", "-fno-strict-aliasing", "-fopenmp",
            "-DF2C_NO_BLAS",
            f"-I{tmp_path}", f"-I{REPO_ROOT / 'src' / 'alforce'}",
            str(cpp), str(driver), "-o", str(binary),
        ],
        capture_output=True, text=True,
    )
    assert compile_check.returncode == 0, compile_check.stderr

    for threads in ("1", "4"):
        env = dict(os.environ)
        env["OMP_NUM_THREADS"] = threads
        run = subprocess.run(
            [str(binary)], capture_output=True, text=True, env=env,
        )
        assert run.returncode == 0, (
            f"threads={threads} rc={run.returncode} "
            f"stdout={run.stdout!r} stderr={run.stderr!r}"
        )
        assert "n2_acc=15" in run.stdout
        assert "n0_acc=15" in run.stdout
