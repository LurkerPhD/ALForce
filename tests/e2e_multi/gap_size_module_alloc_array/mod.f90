! gap_size_module_alloc_array — external module defining an ALLOCATABLE
! (deferred-shape) DOUBLE PRECISION array, mirroring COL_VECS in the MYSTRAN
! pipeline:
!   REAL(DOUBLE), ALLOCATABLE :: UG_COL(:)
! This module stays native Fortran (compiled as .f90 in the mixed build) but
! is listed in f2c_convert.txt so the pipeline collects its variables and
! resolves the array's type — mirroring Modules/COL_VECS.f90 being in the
! conversion set while its stem stays native.
module gap_size_mod
  implicit none
  double precision, allocatable :: arr(:)
end module gap_size_mod
