C Source: NASTRAN/mds/rewind.f (line 1) — subroutine named after Fortran keyword REWIND
C Pattern: keyword_identifier — Fortran keyword as subroutine name
C ifort:     OK (prints: REWIND called)
C alforce:   FAIL (parse: Expected subroutine name at line 9, col 18: 'REWIND')
      PROGRAM GAP_KEYWORD_REWIND
      CALL REWIND(1)
      END
      SUBROUTINE REWIND(UNIT)
      INTEGER UNIT
      PRINT *, 'REWIND called'
      END
