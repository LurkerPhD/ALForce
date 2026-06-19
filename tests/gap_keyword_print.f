C Source: NASTRAN/mis/print.f (line 1) — subroutine named after Fortran keyword PRINT
C Pattern: keyword_identifier — Fortran keyword as subroutine name
C ifort:     OK (prints: PRINT called)
C deepf2c:   FAIL (parse: Expected subroutine name at line 9, col 18: 'PRINT')
      PROGRAM GAP_KEYWORD_PRINT
      CALL PRINT(1)
      END
      SUBROUTINE PRINT(N)
      INTEGER N
      PRINT *, 'PRINT called'
      END
