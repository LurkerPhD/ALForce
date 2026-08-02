C Source: NASTRAN/mis/endsys.f (line 43) — COMMON block name with spaces
C Pattern: spaced_identifier — Fortran ignores spaces: 'L15 L8' == 'L15L8'
C ifort:     OK (prints: 1 2 3)
C deepf2c:   FAIL (parse: Expected OPERATOR at line 5, col 19: 'L8')
      PROGRAM GAP_COMMON_SPACED_NAME
      COMMON /L15 L8/ L15, L8, L13
      L15 = 1
      L8 = 2
      L13 = 3
      PRINT *, L15, L8, L13
      END
