C Source: NASTRAN/mds/write.f (line 1) — subroutine named after Fortran keyword WRITE
C Pattern: keyword_identifier — Fortran keyword as subroutine name
C ifort:     OK (prints: WRITE called)
C deepf2c:   FAIL (parse: Expected subroutine name at line 9, col 18: 'WRITE')
      PROGRAM GAP_KEYWORD_WRITE
      CALL WRITE(1)
      END
      SUBROUTINE WRITE(UNIT)
      INTEGER UNIT
      PRINT *, 'WRITE called'
      END
