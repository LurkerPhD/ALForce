! gap_derived_alloc_component_uninit — derived-type array ALLOCATE must leave
! the element's ALLOCATABLE component in the unallocated state.
!
! Source: benchmarks/MYSTRAN/Source/UTIL/ALLOCATE_MODEL_STUF.f90
! Prod cycle: UTIL/ALLOCATE_MODEL_STUF   Failure: CRASHED 103_three_subcases.bdf
!   ALLOCATE(EIG_PARAMS(LSUB),STAT=IERR) is lowered to
!   `ierr = eig_params.resize(lsub);` — fortran_array::_resize_impl allocates
!   the element block with std::malloc and never zeroes the per-element
!   ALLOCATABLE component descriptors.  Native gfortran ALLOCATE writes the
!   unallocated marker (data=NULL) into each component descriptor; malloc
!   leaves whatever bytes were in the reused heap block.  When the block is
!   larger than glibc's 1032-byte tcache limit (EIG_PARAMS: 3*440=1320),
!   resize() reuses a dirty smallbin block verbatim and the component's data
!   field reads as garbage (non-NULL).  LINK4 then sees
!   `f2c::allocated(eig_params(cur_isub).eigen_val)` == TRUE and calls
!   deallocate() -> free(garbage pointer) -> SIGSEGV.
!
! Fortran:   PASS (ALLOCATED() reports FALSE after derived-type ALLOCATE)
! deepf2c:   FAIL (ALLOCATED() reports TRUE on the garbage descriptor)
!
! Only sub.f90 is converted; mod.f90 + driver.f90 stay native Fortran,
! mirroring MODEL_STUF.f03 staying native while ALLOCATE_MODEL_STUF is
! converted.
MODULE GAP_DERIVED_ALLOC_MOD
  IMPLICIT NONE
  INTEGER, PARAMETER :: DBL = 8
  TYPE T
     REAL(DBL) :: CRIT
     REAL(DBL), ALLOCATABLE :: A(:)
  END TYPE T
  TYPE(T), ALLOCATABLE :: ARR(:)
END MODULE GAP_DERIVED_ALLOC_MOD
