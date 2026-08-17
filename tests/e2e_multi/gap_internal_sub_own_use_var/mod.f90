! gap_internal_sub_own_use_var — external (unconverted) module defining a
! module variable that is imported ONLY by an internal (CONTAINS) subroutine's
! own USE statement, never by the host.  The module stays native Fortran in
! the mixed build, mirroring IOUNT1.f90 in the MYSTRAN pipeline.
module gap_iuse_mod
  implicit none
  integer :: marker
  integer :: wrt_flag(5)
end module gap_iuse_mod
