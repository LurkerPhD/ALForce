C Source: NASTRAN/mds/read.f (line 1) — subroutine named after Fortran keyword READ
C Pattern: keyword_identifier — Fortran keyword as subroutine name
C ifort:     OK (prints: READ called)
C deepf2c:   FAIL (parse: Expected subroutine name at line 9, col 18: 'READ')
      PROGRAM GAP_KEYWORD_READ
      CALL READ(1)
      END
      SUBROUTINE READ(UNIT)
      INTEGER UNIT
      PRINT *, 'READ called'
      END
