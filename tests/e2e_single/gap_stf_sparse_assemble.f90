! NEEDS_FNO_AUTOMATIC
!
! gap: sparse stiffness assembly hot loop with a derived-type linked-list
! sparse structure and a CONTAINS internal subroutine (MYSTRAN ESP pattern).
!
! Source: benchmarks/MYSTRAN/Source/LK1/L1E/ESP.f90 (subr ESP).  ESP merges
! each element stiffness matrix KE into the global sparse structure STF:
! kgg_rows/kgg_cols double loop + stfpnt0 linked-list insertion per row
! (ESP.f90 lines 263-412), then writes the whole STF3 array to a SCRATCH
! file and reads it back to reallocate it to the exact size (lines 492-508).
!
! Prod cycle: edd-loop stem LK1/L1E/ESP.f90  Failure: TIMEOUT
! (vic/10/NAS S30 mitc8 Raasch hook.bdf 60.1s > 60s).  MYSTRAN is built with
! -fno-automatic, so the conversion hoists every local to file-scope static
! storage; this test reproduces that structure (NEEDS_FNO_AUTOMATIC) and is
! invoked twice to check the static locals keep working across calls.
      PROGRAM GAP_STF_SPARSE_ASSEMBLE
      CALL ESP_LIKE
      CALL ESP_LIKE
      END

      SUBROUTINE ESP_LIKE
      IMPLICIT NONE
      INTEGER, PARAMETER :: NDOFG = 12000
      INTEGER, PARAMETER :: NELE = 100000
      INTEGER, PARAMETER :: ELDOF = 24
      INTEGER, PARAMETER :: LTERM_MAX = 5000000
      INTEGER :: STFKEY(NDOFG)
      TYPE :: STF3_TYPE
        INTEGER :: COL_1
        INTEGER :: COL_2
        REAL(8) :: COL_3
      END TYPE
      TYPE(STF3_TYPE) :: STF3(LTERM_MAX)
      INTEGER :: NTERM, I, J, K, IS, ISS, KSTART, IOCHK
      INTEGER :: EDOF(ELDOF)
      INTEGER :: KGG_ROW, KGG_COL, KGG_ROWJ, IDUM
      REAL(8) :: KE(ELDOF,ELDOF), SUMV
      NTERM = 0
      DO I=1,NDOFG
        STFKEY(I) = 0
      ENDDO
      DO I=1,NELE
        DO J=1,ELDOF
          EDOF(J) = MOD((I-1)*ELDOF + J - 1, NDOFG) + 1
          DO K=1,ELDOF
            KE(J,K) = DBLE(MOD(J*K + I, 7)) * 0.1D0
          ENDDO
        ENDDO
        CALL INSERT_ELEM
      ENDDO
! ESP writes the whole STF3 array to a SCRATCH file and reads it back so it
! can reallocate STF3 to exactly NTERM terms (ESP.f90 lines 492-508).
      OPEN(99, STATUS='SCRATCH', FORM='UNFORMATTED', POSITION='REWIND', &
           ACTION='READWRITE', IOSTAT=IOCHK)
      IF (IOCHK /= 0) THEN
        WRITE(*,*) 'OPEN FAIL', IOCHK
        STOP
      ENDIF
      REWIND(99)
      DO I=1,NTERM
        WRITE(99) STF3(I)
      ENDDO
      REWIND(99)
      DO I=1,NTERM
        READ(99, IOSTAT=IOCHK) STF3(I)
        IF (IOCHK /= 0) THEN
          WRITE(*,*) 'READ FAIL', IOCHK, I
          STOP
        ENDIF
      ENDDO
      CLOSE(99)
      SUMV = 0.0D0
      DO I=1,NDOFG
        IS = STFKEY(I)
        DO WHILE (IS /= 0)
          SUMV = SUMV + STF3(IS)%COL_3
          IS = STF3(IS)%COL_2
        ENDDO
      ENDDO
      WRITE(*,*) 'NTERM =', NTERM, ' SUM =', SUMV
      CONTAINS
      SUBROUTINE INSERT_ELEM
! Merge KE into the sparse STF structure (linked list per row)
      DO J=1,ELDOF
        KGG_ROWJ = EDOF(J)
        KSTART = J
        DO K=KSTART,ELDOF
          KGG_ROW = KGG_ROWJ
          KGG_COL = EDOF(K)
          IF (DABS(KE(J,K)) < 1.0D-12) THEN
            CYCLE
          ENDIF
          IF (KGG_COL < KGG_ROW) THEN
            IDUM = KGG_ROW
            KGG_ROW = KGG_COL
            KGG_COL = IDUM
          ENDIF
          IS = STFKEY(KGG_ROW)
          IF (IS == 0) THEN
            NTERM = NTERM + 1
            STFKEY(KGG_ROW) = NTERM
            STF3(NTERM)%COL_1 = KGG_COL
            STF3(NTERM)%COL_2 = 0
            STF3(NTERM)%COL_3 = KE(J,K)
          ELSE
            DO WHILE (.TRUE.)
              IF (KGG_COL == STF3(IS)%COL_1) THEN
                STF3(IS)%COL_3 = STF3(IS)%COL_3 + KE(J,K)
                EXIT
              ELSE
                ISS = IS
                IS = STF3(IS)%COL_2
                IF (IS == 0) THEN
                  NTERM = NTERM + 1
                  STF3(ISS)%COL_2 = NTERM
                  STF3(NTERM)%COL_2 = 0
                  STF3(NTERM)%COL_1 = KGG_COL
                  STF3(NTERM)%COL_3 = KE(J,K)
                  EXIT
                ENDIF
              ENDIF
            ENDDO
          ENDIF
        ENDDO
      ENDDO
      END SUBROUTINE INSERT_ELEM
      END SUBROUTINE ESP_LIKE
