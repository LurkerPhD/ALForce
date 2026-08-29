! gap_internal_own_use_var_ido_write — external (unconverted) module defining
! explicit-shape arrays that are imported ONLY by an internal (CONTAINS)
! subroutine's own USE statement.  The module stays native Fortran in the
! mixed build, mirroring MODEL_STUF.f03 in the MYSTRAN pipeline.
module gap_iow_mod
  implicit none
  integer :: marker
  real(8) :: t1m(3,3)
  real(8) :: t1t(2,2)
end module gap_iow_mod
