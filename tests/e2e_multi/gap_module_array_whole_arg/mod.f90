! gap_module_array_whole_arg — external module defining an ALLOCATABLE
! (deferred-shape) INTEGER array, mirroring SPARSE_MATRICES in the MYSTRAN
! pipeline:
!   INTEGER(LONG), ALLOCATABLE :: I_KLL(:), J_KLL(:), SYM_KLL(:), ...
! This module stays native Fortran (compiled as .f90 in the mixed build) but
! is listed in f2c_convert.txt so the pipeline collects its variables and
! resolves IV's type — mirroring Modules/SPARSE_MATRICES.f90 being in the
! conversion set while its stem stays native.
module gap_arr_mod
  implicit none
  integer, allocatable :: iv(:)
end module gap_arr_mod
