! gap_module_allocate_resize_bare — native-Fortran module (mirrors
! OUTPUT4_MATRICES) declaring deferred-shape (ALLOCATABLE) REAL arrays that the
! converted subroutine ALLOCATEs.  deepf2c lowers the ALLOCATE statement's
! target to a bare identifier ``otm_elfe.resize(...)`` instead of the mangled
! ``F2C_ABI_MODULE(gap_out4_mod, otm_elfe).resize(...)`` → BUILD_FAIL.
module gap_out4_mod
  implicit none
  real(8), allocatable :: otm_elfe(:,:)
  real(8), allocatable :: otm_elfn(:,:)
  real(8), allocatable :: otm_stre(:,:)
  real(8), allocatable :: otm_strn(:,:)
  character(132), allocatable :: txt_elfe(:)
end module gap_out4_mod
