! gap_module_param_intrinsic_value_use_variant — DISCRIMINATING variant of
! gap_module_param_intrinsic_value_use.  See CMakeLists.txt for the axis.
module vparams_mod
  implicit none
  ! The same inquiry declared under BOTH classes: an inquiry asks about its
  ! OWN argument, so these must agree whichever type stores them.
  integer, parameter :: nbase = precision(1.0) + 6
  integer, parameter :: pbase = precision(1.0)
  real,    parameter :: rbase = precision(1.0)
  integer, parameter :: rbase_i = int(rbase)
  ! A literal that carries a kind of its OWN, stored in a declaration of the
  ! other width: the literal decides.  ``1.0d0`` is DOUBLE PRECISION in every
  ! build, so dbl_digits is 53 whatever the flags say; ``1.0`` is the build's
  ! default REAL, so sp_digits tracks the build (24 in i4, 53 in i8).
  integer, parameter :: dbl_digits = digits(1.0d0)
  integer, parameter :: sp_digits = digits(1.0)
end module vparams_mod
