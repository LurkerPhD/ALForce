! gap_allocate_zero_size — native consumer of the allocated arrays.
!
! Receives J_CRS as an explicit-shape dummy whose bound depends on another
! dummy (NTERMS) — the same shape as MATADD_SSS's J_C(NTERM_C).  With
! -fcheck=point (part of MYSTRAN's -fcheck=all), gfortran checks the
! actual argument's allocation state at the call site: with the
! alforce-converted GAP_ALLOC_CRS, J_CRS stays unallocated (resize(0) is
! a no-op failure), so this call aborts with
!   "Allocatable actual argument 'j_crs' is not allocated"
! — the exact runtime error SPARSE_MGG.f90 hits in the MYSTRAN mixed build
! (105_one_statsub.bdf, CRASHED).  (No SIZE() of the zero-size argument is
! printed: its value is compiler/unit-dependent — 0 in one translation
! unit, garbage across units — so the diff output stays deterministic.)

      SUBROUTINE GAP_USE_CRS ( NTERMS, J_CRS )

      IMPLICIT NONE

      INTEGER, INTENT(IN)  :: NTERMS
      INTEGER, INTENT(IN)  :: J_CRS(NTERMS)

      WRITE(*,'(A)') 'J_CRS received OK'

      END SUBROUTINE GAP_USE_CRS
