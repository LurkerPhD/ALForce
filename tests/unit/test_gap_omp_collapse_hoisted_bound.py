"""OpenMP ``collapse(N)`` loop with non-trivial inner upper bounds (``_do_end_*``).

Provenance:
  - benchmark/027-dftd4/dftd4/src/dftd4/numdiff.f90:
    ``!$omp parallel do collapse(4) schedule(static) default(none) ...`` where
    loops iterate ``1, mol%nat``, emitting ``f2c_i4 _do_end_2; _do_end_2 = mol->nat;``
    as intervening code inside the collapsed loop nest.
  - g++ error:
    ``error: variable '_do_end_2' used in end test is bound in intervening code``
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline

REPO_ROOT = Path(__file__).resolve().parents[2]

_SOURCE = """\
program gap_omp_collapse_bound
  implicit none
  type :: mol_t
    integer :: nat = 2
  end type mol_t
  type(mol_t) :: mol
  integer :: a(3, 2, 3, 2)
  integer :: jat, jx, iat, ix, total

  a = 0
  !$omp parallel do collapse(4) schedule(static) default(none) shared(mol, a) private(jat, jx, iat, ix)
  do jat = 1, mol%nat
    do jx = 1, 3
      do iat = 1, mol%nat
        do ix = 1, 3
          a(ix, iat, jx, jat) = 1
        end do
      end do
    end do
  end do
  !$omp end parallel do

  total = sum(a)
  if (total /= 36) error stop 1
  print *, "OK", total
end program gap_omp_collapse_bound
"""


def test_omp_collapse_hoists_inner_loop_bounds(tmp_path: Path) -> None:
    source = tmp_path / "gap_omp_collapse.f90"
    source.write_text(_SOURCE)

    fortran_check = subprocess.run(
        [
            "gfortran", "-fopenmp", "-c", str(source),
            "-o", str(tmp_path / "gap_omp_collapse_ref.o"),
        ],
        capture_output=True, text=True,
    )
    assert fortran_check.returncode == 0, fortran_check.stderr

    ctx, result, _ = _run_bound_pipeline(source)
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    emitted = ctx._emitted[str(source)]
    (tmp_path / "gap_omp_collapse.h").write_text(emitted["h"])
    cpp = tmp_path / "gap_omp_collapse.cpp"
    cpp.write_text(emitted["cpp"])
    exe = tmp_path / "gap_omp_collapse.exe"
    check = subprocess.run(
        [
            "g++", "-std=c++17", "-fopenmp",
            f"-I{tmp_path}", f"-I{REPO_ROOT / 'src' / 'alforce'}",
            str(cpp), "-o", str(exe),
        ],
        capture_output=True, text=True,
    )
    assert check.returncode == 0, check.stderr
    run = subprocess.run([str(exe)], capture_output=True, text=True)
    assert run.returncode == 0, run.stdout + run.stderr
