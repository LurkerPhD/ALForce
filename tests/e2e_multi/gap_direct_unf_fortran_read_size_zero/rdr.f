      SUBROUTINE RDR
C Corresponds to NASTRAN mds/dsread.f: READ direct unformatted record.
C INQUIRE SIZE exposes the stale-unit symptom: the gfortran runtime
C connection registered by the C++ OPEN sees SIZE=0 even though the
C C++ WRITE flushed 128 bytes to the same path.
      INTEGER BUF(8), ISZ
      INQUIRE (22, SIZE=ISZ)
      PRINT *, 'INQ SIZE=', ISZ
      READ (22, REC=1, IOSTAT=IS) BUF
      IF (IS .NE. 0) THEN
          PRINT *, 'FAIL: err label ist=', IS
      ELSE
          IF (BUF(1) .EQ. 1 .AND. BUF(8) .EQ. 8) THEN
              PRINT *, 'PASS: rec1 read ok'
          ELSE
              PRINT *, 'FAIL: wrong data buf1=', BUF(1)
          END IF
      END IF
      RETURN
      END
