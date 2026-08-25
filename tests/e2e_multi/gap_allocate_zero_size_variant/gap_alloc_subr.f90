! gap_allocate_zero_size_variant — the converted target.
!
! ALLOCATE sizes are run-time expressions that evaluate to 0 (NROWS-NROWS,
! 2*NTERMS with NTERMS==0) or a zero second extent (CRS2(NROWS,0)).  A
! lowering-side literal/constant-0 special case (proxy) never matches these;
! the descriptor resize must accept total == 0.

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

      ALLOCATE (J_CRS(NROWS-NROWS),STAT=IERR)
      IF (IERR == 0) THEN
         DO I=1,NROWS-NROWS
            J_CRS(I) = 0
         ENDDO
      ENDIF

      ALLOCATE (CRS(2*NTERMS),STAT=IERR)
      IF (IERR == 0) THEN
         DO I=1,2*NTERMS
            CRS(I) = 0.0D0
         ENDDO
      ENDIF

      ALLOCATE (CRS2(NROWS,0),STAT=IERR)

      RETURN

      END SUBROUTINE GAP_ALLOC_CRS
