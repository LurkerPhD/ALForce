! gap_allocate_zero_size — ALLOCATE of a size-0 allocatable module array.
!
! Mirror of MYSTRAN UTIL/ALLOCATE_SCR_CRS_MAT.f90 calling
! ALLOCATE(J_CRS1(NTERMS)) with NTERMS == 0 (105_one_statsub.bdf: the CRS1
! scratch matrix has no nonzero terms, NTERM_CRS1 = 0).  gfortran's ALLOCATE
! of a size-0 allocatable is legal and leaves the array ALLOCATED (verified:
! STAT=0, ALLOCATED=T, SIZE=0).  alforce lowers ALLOCATE(arr(0)) on a
! native-Fortran descriptor to fortran_array::resize(0), whose
! _resize_impl bails on `total <= 0` (returns 1, descriptor untouched) —
! so the array stays NOT allocated on the Fortran side, and passing it as
! an allocatable actual argument aborts with
!   "Allocatable actual argument 'j_crs' is not allocated".
!
! Fortran:   PASS (prints the four allocated= lines + J_CRS passed size)
! alforce:   FAIL (J_CRS/CRS stay unallocated; gfortran runtime error when
!            the native consumer receives J_CRS by allocatable argument)

      MODULE GAP_ALLOC_MOD

      IMPLICIT NONE

      SAVE

      INTEGER, ALLOCATABLE      :: I_CRS(:)         ! Row indicators (size NROWS+1)
      INTEGER, ALLOCATABLE      :: J_CRS(:)         ! Col numbers     (size NTERMS)
      REAL(8), ALLOCATABLE      :: CRS(:)           ! Values          (size NTERMS)

      END MODULE GAP_ALLOC_MOD
