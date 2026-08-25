! gap_allocate_zero_size_variant — native consumer of the allocated arrays.
!
! Receives J_CRS as an explicit-shape dummy whose bound depends on another
! dummy (NTERMS) — with -fcheck=point gfortran checks the actual argument's
! allocation state at the call site, aborting with
! "Allocatable actual argument 'j_crs' is not allocated" if the converted
! GAP_ALLOC_CRS left J_CRS unallocated.

      SUBROUTINE GAP_USE_CRS ( NTERMS, J_CRS )

      IMPLICIT NONE

      INTEGER, INTENT(IN)  :: NTERMS
      INTEGER, INTENT(IN)  :: J_CRS(NTERMS)

      WRITE(*,'(A)') 'J_CRS received OK'

      END SUBROUTINE GAP_USE_CRS
