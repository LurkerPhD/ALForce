! gap_module_array_col_section — USE-imported external-module EXPLICIT-SHAPE
! 2D array used as the LHS of a column-section assignment:
!
!   DIRECTOR(:,GP) = MIDSURFACE_NORMAL(:,GP)
!
! Source: benchmarks/MYSTRAN/Source/EMG/EMG4/MITC_INITIALIZE.f90 (line 135)
!   USE MITC_STUF, ONLY : DIRECTOR, ...
!   REAL(DOUBLE) :: DIRECTOR(3,MELGP)      (module variable, explicit shape)
! Prod cycle: MITC_INITIALIZE  Failure: BUILD_FAIL
!
! alforce emits the module array header as a bare C array
!   extern f2c_r8 F2C_ABI_MODULE(mitc_stuf, director)[3 * 8];
! but lowers the column-section assignment `DIRECTOR(:,GP) = ...` to
!   director.col(gp) = ...
! A bare C array has no `.col()` member → C++ compile error:
!   error: request for member 'col' in 'director', which is of non-class type
!   'double [24]'
!
! mod.f90 stays native Fortran (not in f2c_convert.txt), mirroring
! MITC_STUF being an unconverted stem in the MYSTRAN mixed build; sub.f90 is
! the converted unit that references the module array.
module gap_director_mod
  implicit none
  integer, parameter :: dbl = 8
  integer, parameter :: melgp = 4
  real(dbl) :: director(3, melgp)
end module gap_director_mod
