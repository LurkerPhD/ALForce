! gap_allocate_zero_size — main program (mirrors SPARSE_MGG.f90's role).
!
! Allocates the scratch arrays with NTERMS == 0 (the CRS1 scratch matrix of
! 105_one_statsub.bdf has no nonzero terms), self-checks ALLOCATED/SIZE,
! then hands the ALLOCATABLE J_CRS to a native consumer whose explicit-shape
! dummy bound depends on NTERMS.  The explicit INTERFACE (SPARSE_MGG sees
! the same signature via its USE_IFs module) plus -fcheck=point (part of
! MYSTRAN's -fcheck=all) makes gfortran check the actual argument's
! allocation state at the call site — the check that fires in the MYSTRAN
! mixed build.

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

      CALL GAP_USE_CRS ( NTERMS, J_CRS )

      WRITE(*,'(A)') 'USE OK'

      END PROGRAM GAP_ALLOC_MAIN
