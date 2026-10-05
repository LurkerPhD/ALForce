C Source: NASTRAN/mds/open.f (line 1) — subroutine named after Fortran keyword OPEN
C Pattern: keyword_identifier — Fortran keyword as subroutine name
C ifort:     OK (prints: OPEN called)
C alforce:   FAIL (parse: Expected subroutine name at line 9, col 18: 'OPEN')
      PROGRAM GAP_KEYWORD_OPEN
      CALL OPEN(1)
      END
      SUBROUTINE OPEN(UNIT)
      INTEGER UNIT
      PRINT *, 'OPEN called'
      END
