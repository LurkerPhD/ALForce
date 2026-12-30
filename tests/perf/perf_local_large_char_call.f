C PERF_REPRO: Hot callee declaring a large local CHARACTER(8196) buffer.
C Mirrors OpenFAST's ErrMsgLen = 8196 (CHARACTER(8196) :: ErrMsg2) pattern,
C where error message buffers are declared in hot procedures and only written
C on cold error paths.
C Before P1 (b097a88fc), fstring<N>'s default constructor zero-filled all 8196
C bytes on every call (8 KiB memset per call under standard F90 automatic stack
C semantics).  After P1 (40393db67), fstring<N>() = default skips the memset
C unless --finit-local-zero is explicitly requested.
C Note: scripts_v2/test_perf.py passes --fno-automatic --finit-local-zero,
C which makes non-RECURSIVE locals static.  Compare both test_perf.py AND
C modern F90 default flags (without --fno-automatic --finit-local-zero).
      PROGRAM PERF_LOCAL_LARGE_CHAR_CALL
      IMPLICIT NONE
      INTEGER, PARAMETER :: NREP = 15000000
      REAL(8) :: X, Y
      INTEGER :: I, FLAG

      Y = 1.0D0
      DO I = 1, NREP
        X = 1.0D-6 * DBLE(MOD(I, 97) + 1)
        FLAG = 1
        IF (I == NREP) FLAG = -1
        CALL WORK_WITH_ERRMSG(X, Y, FLAG)
      END DO

      PRINT '(F18.6)', Y
      END PROGRAM PERF_LOCAL_LARGE_CHAR_CALL

      SUBROUTINE WORK_WITH_ERRMSG(X, Y, FLAG)
      IMPLICIT NONE
      REAL(8), INTENT(IN) :: X
      REAL(8), INTENT(INOUT) :: Y
      INTEGER, INTENT(IN) :: FLAG
      CHARACTER(8196) :: ERRMSG2
      IF (FLAG < 0) THEN
        ERRMSG2 = 'UNEXPECTED ERROR'
        Y = Y + DBLE(LEN_TRIM(ERRMSG2))
      ELSE
        Y = Y + X * 0.9999999D0 + 1.0D-7
      END IF
      END SUBROUTINE WORK_WITH_ERRMSG
