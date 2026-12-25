C PERF_REPRO: sequential unformatted WRITE/READ loop (MYSTRAN matrix I/O).
C Origin: MYSTRAN ESP / SPARSE_KGG / WRITE_MATRIX_1 write and read back
C hundreds of thousands of (INTEGER, INTEGER, DOUBLE PRECISION) records
C via unformatted sequential WRITE(unit) / READ(unit) inside tight loops.
C Every statement acquires/releases UnitManager's recursive_mutex ~20 times
C and appends to std::vector<unsigned char> unf_buf via _M_range_insert.
      PROGRAM PERF_UNFORMATTED_WRITE_LOOP
      IMPLICIT NONE
      INTEGER, PARAMETER :: NITER = 500000
      INTEGER :: I, J, I2, J2, IOS
      DOUBLE PRECISION :: VAL, VAL2, SUMVAL, EXPECTED
      OPEN(UNIT=20, STATUS='SCRATCH', FORM='UNFORMATTED',
     1     ACCESS='SEQUENTIAL')
      DO I = 1, NITER
        J = MOD(I, 97) + 1
        VAL = DBLE(I) * 0.25D0
        WRITE(20) I, J, VAL
      ENDDO
      REWIND(20)
      SUMVAL = 0.0D0
      EXPECTED = 0.0D0
      DO I = 1, NITER
        READ(20, IOSTAT=IOS) I2, J2, VAL2
        IF (IOS /= 0) THEN
          PRINT *, 'READ FAIL', I, IOS
          STOP 1
        ENDIF
        J = MOD(I, 97) + 1
        IF (I2 /= I .OR. J2 /= J) THEN
          PRINT *, 'DATA MISMATCH', I, I2, J, J2
          STOP 1
        ENDIF
        SUMVAL = SUMVAL + VAL2
        EXPECTED = EXPECTED + DBLE(I) * 0.25D0
      ENDDO
      CLOSE(20)
      IF (ABS(SUMVAL - EXPECTED) > 1.0D-6 * EXPECTED) THEN
        PRINT *, 'CHECKSUM MISMATCH', SUMVAL, EXPECTED
        STOP 1
      ENDIF
      END PROGRAM PERF_UNFORMATTED_WRITE_LOOP
