! gap_module_array_col_section — converted unit.
!
! Source: benchmarks/MYSTRAN/Source/EMG/EMG4/MITC_INITIALIZE.f90
!   DIRECTOR(:,GP) = MIDSURFACE_NORMAL(:,GP)
!   (DIRECTOR is a USE-imported external-module EXPLICIT-SHAPE 2D array,
!    MIDSURFACE_NORMAL is a local array)
! Prod cycle: MITC_INITIALIZE  Failure: BUILD_FAIL
!   error: request for member 'col' in 'director', which is of non-class
!   type 'double [24]'
!
! Root cause: lowering a column-section assignment whose LHS is a
! USE-imported external-module explicit-shape array emits
! `director.col(gp) = ...` (the f2c::arr member path), but the external
! module array is emitted as a bare C array `f2c_r8 [3 * melgp]` in the
! generated header — bare C arrays have no `.col()` member, so g++ rejects
! it.  Local arrays (f2c::arr) take the same `.col()` path and compile
! fine, which is why a single-file reproduction passes.
subroutine set_directors()
  use gap_director_mod, only: director, melgp, dbl
  implicit none
  real(dbl) :: midsurface_normal(3, melgp)
  integer :: gp
  do gp = 1, melgp
    midsurface_normal(1, gp) = 1.0d0 * gp
    midsurface_normal(2, gp) = 2.0d0 * gp
    midsurface_normal(3, gp) = 3.0d0 * gp
  end do
  do gp = 1, melgp
    director(:, gp) = midsurface_normal(:, gp)
  end do
end subroutine set_directors
