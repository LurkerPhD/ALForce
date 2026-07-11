C main.f — EXTERNAL + CALL for all intrinsic-shadowing names,
C PLUS intrinsic Fortran I/O statements forming a complete cycle.
C deepf2c must distinguish CALL (user subroutine) from
C the corresponding Fortran statement (intrinsic I/O).
      PROGRAM GAP_CALL_VS_STMT
      EXTERNAL WRITE, READ, OPEN, CLOSE
      EXTERNAL REWIND, BACKSPACE, ENDFILE
      EXTERNAL PRINT, FLUSH, PAUSE
      INTEGER X
      X = 42

C     === Intrinsic I/O cycle ===
      OPEN  (1, FILE='_testio.tmp', STATUS='UNKNOWN')
      WRITE (1, '(I2)') X
      REWIND (1)
      READ  (1, '(I2)') X
      CLOSE (1, STATUS='DELETE')

C     === Custom subroutine calls ===
      CALL WRITE (6, X, 1, 0)
      CALL READ  (6, X, 1, 0, 0)
      CALL OPEN  (6, X, 1, 0)
      CALL CLOSE (6, X, 1, 0)
      CALL REWIND(6)
      CALL BACKSPACE(6)
      CALL ENDFILE(6)
      CALL PRINT(0)
      CALL FLUSH(0)
      CALL PAUSE(0)

      PRINT *, 'PASS: gap_call_vs_stmt'
      END
