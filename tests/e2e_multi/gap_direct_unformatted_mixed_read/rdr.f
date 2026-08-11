C rdr.f — 对应 NASTRAN DSREAD: READ(22, REC=2, IOSTAT=IST)
      SUBROUTINE RDR
      INTEGER BUFF(16), IST, I
      DO I = 1, 16
          BUFF(I) = 0
      END DO
      READ (22, REC=2, ERR=900, IOSTAT=IST) BUFF
      IF (IST .EQ. 0) THEN
          IF (BUFF(1) .EQ. 101 .AND. BUFF(16) .EQ. 116) THEN
              PRINT *, 'PASS: rec2 read ok'
          ELSE
              PRINT *, 'FAIL: ist=', IST, ' buf1=', BUFF(1),
     &                 ' buf16=', BUFF(16)
          END IF
      ELSE
          PRINT *, 'FAIL: ist=', IST
      END IF
      RETURN
  900 CONTINUE
      PRINT *, 'FAIL: err label ist=', IST
      RETURN
      END
