! gap_internal_own_use_var_ido_write_variant — external (unconverted) module
! defining explicit-shape arrays (t1m/t1t) imported ONLY by the CONTAINS
! child's own USE statement, plus a scalar (marker) imported ONLY by the host.
! The module stays native Fortran in the mixed build.
module gap_iow_vmod
  implicit none
  integer :: marker
  real(8) :: t1m(3,3)
  real(8) :: t1t(2,2)
end module gap_iow_vmod
