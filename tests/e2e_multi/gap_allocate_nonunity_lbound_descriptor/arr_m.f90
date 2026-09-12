! gap_allocate_nonunity_lbound_descriptor — a module-level allocatable array.
!
! A module variable is reached across units through the native Fortran
! descriptor ABI, so it lowers to f2c::fortran_array, not f2c::arr — the two
! carry their lower bound in different places and only f2c::arr had a
! set_lbound.  MYSTRAN's ALLOCATE_SPARSE_ALG does
! ``ALLOCATE(LOGICAL_VEC(NROW1:NROW2),STAT=IERR)`` on exactly such a variable.
module arr_m
  implicit none
  logical, allocatable :: lvec(:)
  real(8), allocatable :: rvec(:)
end module arr_m
