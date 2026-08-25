! gap_allocate_zero_size_variant — main program.
!
! Calls the converted GAP_ALLOC_CRS with NROWS=12, NTERMS=0, self-checks
! ALLOCATED on all four arrays (including the rank-2 CRS2(NROWS,0)), then
! hands the ALLOCATABLE J_CRS to the native consumer.

      PROGRAM GAP_ALLOC_MAIN

      USE GAP_ALLOC_MOD

      IMPLICIT NONE

      INTERFACE
         SUBROUTINE GAP_USE_CRS ( NTERMS, J_CRS )
           INTEGER, INTENT(IN) :: NTERMS
           INTEGER, INTENT(IN) :: J_CRS(NTERMS)
         END SUBROUTINE GAP_USE_CRS
      END INTERFACE

      INTEGER                   :: NROWS
      INTEGER                   :: NTERMS

      NROWS = 12
      NTERMS = 0

      CALL GAP_ALLOC_CRS ( NROWS, NTERMS )

      WRITE(*,'(A,L1)') 'I_CRS allocated=', ALLOCATED(I_CRS)
      WRITE(*,'(A,I0)') 'I_CRS size=', SIZE(I_CRS)
      WRITE(*,'(A,L1)') 'J_CRS allocated=', ALLOCATED(J_CRS)
      WRITE(*,'(A,L1)') 'CRS allocated=', ALLOCATED(CRS)
      WRITE(*,'(A,L1)') 'CRS2 allocated=', ALLOCATED(CRS2)

      CALL GAP_USE_CRS ( NTERMS, J_CRS )

      WRITE(*,'(A)') 'USE OK'

      END PROGRAM GAP_ALLOC_MAIN
