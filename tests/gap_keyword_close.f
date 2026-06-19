C Source: NASTRAN/mds/close.f (line 1) — subroutine named after Fortran keyword CLOSE
C Pattern: keyword_identifier — Fortran keyword as subroutine name
C ifort:     OK (prints: CLOSE called)
C deepf2c:   FAIL (parse: Expected subroutine name at line 9, col 18: 'CLOSE')
      PROGRAM GAP_KEYWORD_CLOSE
      CALL CLOSE(1)
      END
      SUBROUTINE CLOSE(UNIT)
      INTEGER UNIT
      PRINT *, 'CLOSE called'
      END
