! gap_use_only_external_alloc_array — external (unconverted) module defining
! an ALLOCATABLE (deferred-shape) array.  This module stays native Fortran,
! mirroring how MODEL_STUF.f03 (which declares INTEGER(LONG), ALLOCATABLE ::
! EDAT(:), EPNT(:), ...) stays native while ELMDAT1.f90 is converted to C++.
module gap_ext_alloc_mod
  implicit none
  integer, allocatable :: edat(:)
end module gap_ext_alloc_mod
