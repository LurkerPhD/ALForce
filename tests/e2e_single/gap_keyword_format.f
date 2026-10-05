C Source: NASTRAN/mis/format.f (line 1) — subroutine named after Fortran keyword FORMAT
C Pattern: keyword_identifier — Fortran keyword as subroutine name
C ifort:     OK (prints: FORMAT called)
C alforce:   FAIL (parse: Expected subroutine name at line 9, col 18: 'FORMAT')
      PROGRAM GAP_KEYWORD_FORMAT
      CALL FORMAT(1)
      END
      SUBROUTINE FORMAT(N)
      INTEGER N
      PRINT *, 'FORMAT called'
      END
