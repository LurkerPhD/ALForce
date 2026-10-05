! gap_allocate_zero_size — the converted target.
!
! Simplified ALLOCATE_SCR_CRS_MAT.f90: allocate I_CRS(NROWS+1) and the two
! NTERMS-sized arrays J_CRS/CRS.  The main program calls this with
! NTERMS == 0, exactly like SPARSE_MGG.f90's CALL ALLOCATE_SCR_CRS_MAT
! ('CRS1', NDOFG, NTERM_CRS1, ...) when the scratch matrix has no terms.
! This file is the one alforce converts to C++ in the mixed build; the
! module and both callers stay native Fortran.

      SUBROUTINE GAP_ALLOC_CRS ( NROWS, NTERMS )

      USE GAP_ALLOC_MOD

      IMPLICIT NONE

      INTEGER, INTENT(IN)       :: NROWS             ! Number of rows
      INTEGER, INTENT(IN)       :: NTERMS            ! Number of nonzero terms

      INTEGER                   :: I                 ! DO loop index
      INTEGER                   :: IERR              ! STAT from ALLOCATE

      ALLOCATE (I_CRS(NROWS+1),STAT=IERR)
      IF (IERR == 0) THEN
         DO I=1,NROWS+1
            I_CRS(I) = 1
         ENDDO
      ENDIF

      ALLOCATE (J_CRS(NTERMS),STAT=IERR)
      IF (IERR == 0) THEN
         DO I=1,NTERMS
            J_CRS(I) = 0
         ENDDO
      ENDIF

      ALLOCATE (CRS(NTERMS),STAT=IERR)
      IF (IERR == 0) THEN
         DO I=1,NTERMS
            CRS(I) = 0.0D0
         ENDDO
      ENDIF

      RETURN

      END SUBROUTINE GAP_ALLOC_CRS
