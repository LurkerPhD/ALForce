C gap_double_literal_space.f
C Source: NASTRAN/mis/detck.f (line 66), gpstg.f, gpwg1b.f, etc.
C Pattern: Fortran literal "0.0D0" written as "0. 0D0" with space.
C          Parser splits into "0." and "0D0" — the isolated "0D0"
C          is not a valid token, causing parse failure.
C ifort:     OK
C alforce:   FAIL (parse: Expected DELIMITER ... '0D0'/'0')
      PROGRAM DBL_LIT_SPACE
      REAL X
C "0. 0D0" — double precision zero with space
      IF (X .EQ. 0. 0D0) PRINT *, '0D0 works'
C "0. 0" — same without D exponent
      IF (X .EQ. 0. 0) PRINT *, 'plain zero works'
      END
