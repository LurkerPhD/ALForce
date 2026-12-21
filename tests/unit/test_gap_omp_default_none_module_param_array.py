"""OpenMP ``default(none)`` referencing a cross-file module PARAMETER array.

Provenance:
  - benchmark/028-tblite/tblite/src/tblite/integral/native/integrals.f90
    (``public :: maxl, msao, smap, sdim``;
    ``integer, parameter :: msao(0:maxl) = [1, 3, 5, 7, 9, 11, 13]``;
    ``integer, parameter :: smap(0:maxl) = [0, 1, 4, 9, 16, 25, 36]``)
  - benchmark/028-tblite/tblite/src/tblite/xtb/h0.f90
    (USE-imports ``msao`` and ``smap`` from another translation unit)
  - build_tblite/f2c_log/baseline.log (BUILD_FAIL):
    ``integrals.cpp:338:85: error: '__tblite_integral_native_integrals_MOD_msao' not specified in enclosing 'parallel'``
    ``integrals.cpp:418:83: error: '__tblite_integral_native_integrals_MOD_smap' not specified in enclosing 'parallel'``

Observed failure:
  A Fortran module PARAMETER array is a named constant (F2018 8.5.13), not a
  variable, so OpenMP ``default(none)`` never lists it in a data-sharing clause
  (gfortran accepts the source).  Because the array is also referenced from
  another file, it is excluded from ``local_mod_param_array_eids`` and emitted
  as a non-const module-mangled global
  (``f2c::array<...> F2C_ABI_MODULE(mod, name) = ...;``).
  ``omp_constant_names_for_scope`` in ``src/alforce/lowering/bound_omp.py``
  skips module-mangled names outside ``local_mod_param_array_eids`` (and stores
  plain lowercased names rather than the ``F2C_ABI_MODULE(...)`` reference base
  returned by ``collect_cpp_reference_bases``), so ``g++ -fopenmp`` rejects the
  generated translation unit with ``not specified in enclosing 'parallel'``.

The test converts the minimal two-file module + consumer pair and compiles the
defining module's emitted C++ with ``g++ -std=c++17 -fopenmp -c``; it fails
today and passes once cross-file module PARAMETER arrays are either made
immutable/predetermined or properly accounted for in ``default(none)`` regions.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline

REPO_ROOT = Path(__file__).resolve().parents[2]

_MOD_SOURCE = """\
module gap_omp_mod_param_arr
  implicit none
  private
  public :: tbl, fill_with_tbl

  integer, parameter :: tbl(0:2) = [1, 3, 5]
contains
  subroutine fill_with_tbl(a, n)
    integer, intent(in) :: n
    integer, intent(inout) :: a(n)
    integer :: i
    !$omp parallel do default(none) shared(a, n) private(i)
    do i = 1, n
      a(i) = a(i) + tbl(mod(i - 1, 3))
    end do
    !$omp end parallel do
  end subroutine fill_with_tbl
end module gap_omp_mod_param_arr
"""

_USE_SOURCE = """\
subroutine use_gap_omp_mod_param_arr(k, v)
  use gap_omp_mod_param_arr, only : tbl
  implicit none
  integer, intent(in) :: k
  integer, intent(out) :: v
  v = tbl(k)
end subroutine use_gap_omp_mod_param_arr
"""


def test_default_none_parallel_do_with_module_param_array(tmp_path: Path) -> None:
    mod_source = tmp_path / "gap_omp_mod_param_arr.f90"
    use_source = tmp_path / "gap_omp_mod_param_arr_use.f90"
    mod_source.write_text(_MOD_SOURCE)
    use_source.write_text(_USE_SOURCE)

    fortran_mod = subprocess.run(
        [
            "gfortran", "-fopenmp", "-J", str(tmp_path), "-c", str(mod_source),
            "-o", str(tmp_path / "gap_omp_mod_param_arr_ref.o"),
        ],
        capture_output=True, text=True,
    )
    assert fortran_mod.returncode == 0, fortran_mod.stderr

    fortran_use = subprocess.run(
        [
            "gfortran", "-fopenmp", "-J", str(tmp_path), "-I", str(tmp_path),
            "-c", str(use_source),
            "-o", str(tmp_path / "gap_omp_mod_param_arr_use_ref.o"),
        ],
        capture_output=True, text=True,
    )
    assert fortran_use.returncode == 0, fortran_use.stderr

    ctx, result, _ = _run_bound_pipeline(mod_source, extra_sources=[use_source])
    assert result.ok, [d.message for d in result.diagnostics.errors()]
    emitted = ctx._emitted[str(mod_source)]
    (tmp_path / "gap_omp_mod_param_arr.h").write_text(emitted["h"])
    cpp = tmp_path / "gap_omp_mod_param_arr.cpp"
    cpp.write_text(emitted["cpp"])
    assert "#pragma omp parallel for default(none)" in emitted["cpp"]
    check = subprocess.run(
        [
            "g++", "-std=c++17", "-fopenmp",
            "-DF2C_COMPILER_GFORTRAN", "-DF2C_ABI_GFORTRAN", "-DF2C_FC_GFORTRAN",
            "-c", f"-I{tmp_path}", f"-I{REPO_ROOT / 'src' / 'alforce'}",
            str(cpp), "-o", str(tmp_path / "gap_omp_mod_param_arr.o"),
        ],
        capture_output=True, text=True,
    )
    assert check.returncode == 0, check.stderr
