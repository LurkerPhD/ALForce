! sub.f90 — mirrors EIG_LANCZOS_ARPACK.f03's NCV determination loop.
!
! Root cause: a bare `use m_iount` (no ONLY list) makes deepf2c's external-
! module resolution import EVERY module member including PRIVATE ones
! (src/passes/module_use_pass.py `_use_imports_name` returns True for a bare
! USE and `_collect_external_module_vars` never filters PRIVATE visibility).
! The local INTEGER :: I then fails to shadow the imported module member, so
! `ncv = i * nev` lowers to `ncv = f2c::imul(F2C_ABI_MODULE(m_iount, i), nev)`
! — the native-Fortran module's PRIVATE i is 0 → NCV = 0 → MYSTRAN
! "ERROR 9777: UNABLE TO DETERMINE KRYLOV SUBSPACE SIZE NCV" (deck
! 103_one_subcase.bdf, 21 diffs).  Fortran resolves `i` to the local loop
! variable → NCV = 28.
subroutine calc_ncv
  use m_iount
  implicit none
  integer :: i, nev, ncv, min_ncv, max_ncv
  nev = 7
  min_ncv = nev + 2
  max_ncv = 30 - 2
  ncv = 0
  do i = 4, 2, -1
    ncv = i * nev
    if (ncv >= min_ncv .and. ncv <= max_ncv) exit
  end do
  write(*, *) 'NCV=', ncv
end subroutine calc_ncv
