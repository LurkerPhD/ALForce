! gap_use_only_external_parameter — external module defining a PARAMETER
! (compile-time) constant.  This module is NOT converted (stays native
! Fortran), mirroring how the production module CONSTANTS_1 stays TODO while
! EMG/EXPAND_MASS_DOFS.f90 is converted to C++.
!
! A Fortran PARAMETER constant is inlined at every use site and emits NO
! link-time symbol, so any C++ `extern f2c_r8 zero_` reference is an
! undefined reference at link time.
module gap_param_mod
  implicit none
  real(8), parameter :: zero = 0.0d0
end module gap_param_mod
