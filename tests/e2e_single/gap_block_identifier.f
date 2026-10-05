C Source: NASTRAN/mis/fbs1.f (line 31) — BLOCK used as array name
C Pattern: keyword_identifier — 'BLOCK' is a Fortran keyword but also used as array
C ifort:     OK (prints: 5)
C alforce:   FAIL (parse: Expected BLOCK DATA at line 7, col 7: 'BLOCK')
      PROGRAM GAP_BLOCK_IDENTIFIER
      INTEGER BLOCK(10)
      BLOCK(1) = 5
      PRINT *, BLOCK(1)
      END
