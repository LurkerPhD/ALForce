C rdr.f — 对应 NASTRAN DSREAD: READ(22, REC=2, IOSTAT=IST)
C BUFF(8) 与 writ.f 同步: rec2 = [101..108], 校验 BUFF(1)=101, BUFF(8)=108.
      SUBROUTINE RDR
      INTEGER BUFF(8), IST, I
      DO I = 1, 8
          BUFF(I) = 0
      END DO
      READ (22, REC=2, ERR=900, IOSTAT=IST) BUFF
      IF (IST .EQ. 0) THEN
          IF (BUFF(1) .EQ. 101 .AND. BUFF(8) .EQ. 108) THEN
              PRINT *, 'PASS: rec2 read ok'
          ELSE
              PRINT *, 'FAIL: ist=', IST, ' buf1=', BUFF(1),
     &                 ' buf8=', BUFF(8)
          END IF
      ELSE
          PRINT *, 'FAIL: ist=', IST
      END IF
      RETURN
  900 CONTINUE
      PRINT *, 'FAIL: err label ist=', IST
      RETURN
      END
