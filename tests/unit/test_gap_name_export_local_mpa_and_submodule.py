"""Unified file-scope naming authority for NameExportPlanPass, Submodule, local_mod_param_array, and OpenMP (#27).

Verifies that ``NameExportPlanPass`` is the single authority for file-scope
``static`` global names (single-TU module PARAMETER arrays and SUBMODULE
variables), preventing:
  1. Same-file C++ redefinition when two modules define identically named
     single-TU PARAMETER arrays (including C-library colliding names).
  2. Same-file C++ redefinition when two submodules define identically named
     submodule-scope variables.
  3. OpenMP ``default(none)`` classification mismatches for single-TU
     ``local_mod_param_array`` and ``SUBMODULE`` entities whose names require
     ``safe_ident`` escaping (covering ``bound_omp.py:1498``).
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from tests.unit.test_bound_pipeline_gate import _run_bound_pipeline

REPO_ROOT = Path(__file__).resolve().parents[2]

_TWO_MOD_LOCAL_MPA_SRC = """\
module m_mpa_one
  implicit none
  private
  public :: get_one
  integer, parameter :: fadd(2) = [10, 20]
contains
  integer function get_one(i)
    integer, intent(in) :: i
    get_one = fadd(i)
  end function get_one
end module m_mpa_one

module m_mpa_two
  implicit none
  private
  public :: get_two
  integer, parameter :: fadd(2) = [30, 40]
contains
  integer function get_two(i)
    integer, intent(in) :: i
    get_two = fadd(i)
  end function get_two
end module m_mpa_two

program test_two_mpa
  use m_mpa_one, only: get_one
  use m_mpa_two, only: get_two
  implicit none
  if (get_one(1) + get_two(2) /= 50) stop 1
end program test_two_mpa
"""

_TWO_SUBMOD_SAME_VAR_SRC = """\
module m_submod_host
  implicit none
  interface
    module integer function sub_one()
    end function sub_one
    module integer function sub_two()
    end function sub_two
  end interface
end module m_submod_host

submodule (m_submod_host) sm_one
  implicit none
  integer :: fadd = 11
contains
  module integer function sub_one()
    sub_one = fadd
  end function sub_one
end submodule sm_one

submodule (m_submod_host) sm_two
  implicit none
  integer :: fadd = 22
contains
  module integer function sub_two()
    sub_two = fadd
  end function sub_two
end submodule sm_two

program test_two_submod
  use m_submod_host
  implicit none
  if (sub_one() + sub_two() /= 33) stop 1
end program test_two_submod
"""

_OMP_LOCAL_MPA_AND_SUBMOD_SRC = """\
module m_omp_local_mpa
  implicit none
  private
  public :: run_local_mpa, run_submod_omp
  integer, parameter :: fadd(0:2) = [2, 4, 6]
  interface
    module subroutine run_submod_omp(n, acc)
      integer, intent(in) :: n
      integer, intent(out) :: acc
    end subroutine run_submod_omp
  end interface
contains
  subroutine run_local_mpa(a, n)
    integer, intent(in) :: n
    integer, intent(inout) :: a(n)
    integer :: i
    !$omp parallel do default(none) shared(a, n) private(i)
    do i = 1, n
      a(i) = a(i) + fadd(mod(i - 1, 3))
    end do
    !$omp end parallel do
  end subroutine run_local_mpa
end module m_omp_local_mpa

submodule (m_omp_local_mpa) sm_omp_child
  implicit none
  integer, parameter :: fsub(0:2) = [1, 3, 5]
contains
  module subroutine run_submod_omp(n, acc)
    integer, intent(in) :: n
    integer, intent(out) :: acc
    integer :: i, tmp
    tmp = 0
    !$omp parallel do default(none) shared(n) private(i) reduction(+:tmp)
    do i = 1, n
      tmp = tmp + fsub(mod(i - 1, 3))
    end do
    !$omp end parallel do
    acc = tmp
  end subroutine run_submod_omp
end submodule sm_omp_child
"""


def _compile_cxx(tmp_path: Path, stem: str, emitted: dict[str, str], *, omp: bool = False) -> None:
    hdr = tmp_path / f"{stem}.h"
    cpp = tmp_path / f"{stem}.cpp"
    hdr.write_text(emitted["h"], encoding="utf-8")
    cpp.write_text(emitted["cpp"], encoding="utf-8")
    cmd = [
        "g++", "-std=c++17",
        *(["-fopenmp"] if omp else []),
        "-DF2C_COMPILER_GFORTRAN", "-DF2C_ABI_GFORTRAN", "-DF2C_FC_GFORTRAN",
        "-c", f"-iquote{tmp_path}", f"-I{REPO_ROOT / 'src' / 'alforce'}",
        str(cpp), "-o", str(tmp_path / f"{stem}.o"),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    assert res.returncode == 0, f"{res.stderr}\n--- CPP ---\n{emitted['cpp']}"


def test_two_modules_same_file_local_mpa_no_redefinition(tmp_path: Path) -> None:
    src = tmp_path / "two_mpa.f90"
    src.write_text(_TWO_MOD_LOCAL_MPA_SRC, encoding="utf-8")
    ref = subprocess.run(
        ["gfortran", "-J", str(tmp_path), str(src), "-o", str(tmp_path / "ref")],
        capture_output=True, text=True,
    )
    assert ref.returncode == 0, ref.stderr
    assert subprocess.run([str(tmp_path / "ref")], check=False).returncode == 0

    ctx, res, _ = _run_bound_pipeline(src)
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    _compile_cxx(tmp_path, "two_mpa", ctx._emitted[str(src)])


def test_two_submodules_same_file_static_vars_no_redefinition(tmp_path: Path) -> None:
    src = tmp_path / "two_submod.f90"
    src.write_text(_TWO_SUBMOD_SAME_VAR_SRC, encoding="utf-8")
    ref = subprocess.run(
        ["gfortran", "-J", str(tmp_path), str(src), "-o", str(tmp_path / "ref")],
        capture_output=True, text=True,
    )
    assert ref.returncode == 0, ref.stderr
    assert subprocess.run([str(tmp_path / "ref")], check=False).returncode == 0

    ctx, res, _ = _run_bound_pipeline(src)
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    _compile_cxx(tmp_path, "two_submod", ctx._emitted[str(src)])


def test_omp_default_none_local_mpa_and_submodule_clib_names(tmp_path: Path) -> None:
    src = tmp_path / "omp_mpa_submod.f90"
    src.write_text(_OMP_LOCAL_MPA_AND_SUBMOD_SRC, encoding="utf-8")
    ref = subprocess.run(
        ["gfortran", "-fopenmp", "-J", str(tmp_path), "-c", str(src), "-o", str(tmp_path / "ref.o")],
        capture_output=True, text=True,
    )
    assert ref.returncode == 0, ref.stderr

    ctx, res, _ = _run_bound_pipeline(src)
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    emitted = ctx._emitted[str(src)]
    assert "#pragma omp parallel for default(none)" in emitted["cpp"]
    _compile_cxx(tmp_path, "omp_mpa_submod", emitted, omp=True)


def test_module_var_sharing_name_with_derived_component_stays_exported(tmp_path: Path) -> None:
    """A derived-type component's module_name=='' NamePlan must not make a same-named module variable static (#27)."""
    mod_src = tmp_path / "m_comp_shadow.f90"
    use_src = tmp_path / "use_comp_shadow.f90"
    mod_src.write_text(
        """\
module m_comp_shadow
  implicit none
  type :: holder_t
    real(8), allocatable :: eigen_vec(:, :)
  end type holder_t
  type(holder_t), allocatable :: holders(:)
  real(8), allocatable :: eigen_vec(:, :)
end module m_comp_shadow
""",
        encoding="utf-8",
    )
    use_src.write_text(
        """\
subroutine fill_shadow(n)
  use m_comp_shadow
  implicit none
  integer, intent(in) :: n
  allocate(eigen_vec(n, n), holders(1))
  allocate(holders(1)%eigen_vec(n, n))
  eigen_vec(1, 1) = 42.0d0
  holders(1)%eigen_vec(1, 1) = eigen_vec(1, 1)
end subroutine fill_shadow
""",
        encoding="utf-8",
    )
    ctx, res, _ = _run_bound_pipeline(mod_src, extra_sources=[use_src])
    assert res.ok, [d.message for d in res.diagnostics.errors()]
    mod_emitted = ctx._emitted[str(mod_src)]
    use_emitted = ctx._emitted[str(use_src)]
    assert "F2C_ABI_MODULE(m_comp_shadow, eigen_vec)" in mod_emitted["h"], mod_emitted["h"]
    (tmp_path / "m_comp_shadow.h").write_text(mod_emitted["h"], encoding="utf-8")
    _compile_cxx(tmp_path, "use_comp_shadow", use_emitted)
