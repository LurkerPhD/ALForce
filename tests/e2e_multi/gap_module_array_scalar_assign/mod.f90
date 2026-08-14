! gap_module_array_scalar_assign — whole-array assignment of a scalar to a
! USE-imported external-module ALLOCATABLE array lowers to `array = scalar`
! (invalid C++), instead of a fill loop.
!
! This module stays native Fortran (not in f2c_convert.txt), mirroring
! MODEL_STUF being an unconverted stem in the MYSTRAN mixed build.
module gap_array_mod
  implicit none
  integer, parameter :: dbl = 8
  real(dbl), allocatable :: dt(:,:)
  real(dbl), allocatable :: press(:,:)
end module gap_array_mod
