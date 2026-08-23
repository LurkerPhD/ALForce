C gap_intent_in_forward_extproc — Fortran driver (not converted).
C Calls CALLER (converted to C++), which forwards its INTENT(IN) dummy N to
C the external procedure CALC from a CONTAINS internal subprogram.
      PROGRAM GAPDRV
      INTEGER :: N, RES
      N = 7
      CALL CALLER ( N, RES )
      IF ( RES .EQ. 7 ) THEN
         PRINT *, 'GAP OK'
      ELSE
         PRINT *, 'GAP FAIL: RES =', RES
      ENDIF
      END
