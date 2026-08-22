! Minimal module: an allocatable module array (rank-1), mirroring
! SPARSE_MATRICES.I2_GOA in the failing MYSTRAN stem.
module mod_alloc_arr
  implicit none
  integer(4), allocatable :: iarr(:)
end module mod_alloc_arr
